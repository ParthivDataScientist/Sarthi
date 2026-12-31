"""Orchestration service connecting job queue, adapter, dedup, storage, and DB."""

from __future__ import annotations

import logging
import time
import uuid

from app.config import Settings
from app.extraction.adapters.article import ArticleExtractionAdapter
from app.extraction.dedup import DedupDecision, DedupDecisionKind, DuplicateDetector
from app.extraction.errors import ExtractionError, ExtractionErrorCode
from app.extraction.models import (
    CanonicalDocument,
    DocumentElementsResponse,
    EnrichmentStatus,
    ExtractArticleOptions,
    ExtractJobResponse,
    ExtractionStatus,
    ExtractPdfOptions,
    ExtractXmlOptions,
    ExtractXmlResponse,
    PdfProfile,
    XmlBatchItemSummary,
)
from app.extraction.normalizer import compute_sha256_bytes
from app.extraction.pdf.adapter import PdfExtractionAdapter
from app.extraction.pdf.security import PdfFetcher, validate_pdf_bytes
from app.extraction.repository import DocumentRepository
from app.extraction.storage import RawSnapshotStore
from app.extraction.url_security import extract_domain, normalize_url, validate_url
from app.extraction.xml.adapters import (
    AtomExtractionAdapter,
    GenericXmlAdapter,
    JatsExtractionAdapter,
    RssExtractionAdapter,
)
from app.extraction.xml.detector import XmlFormat, detect_xml_format
from app.extraction.xml.enrichment import enrich_rss_batch, enrich_single_rss_item, get_enrichment_info
from app.extraction.xml.parser import XmlParser
from app.extraction.xml.security import XmlFetcher
from app.extraction.xml.sitemap import SitemapDiscoverer
from app.observability import ExtractionMetrics

logger = logging.getLogger(__name__)


class ExtractionService:
    """High-level service used by FastAPI routes and background tasks."""

    XML_JOB_KIND = "extract_xml"
    PDF_JOB_KIND = "extract_pdf"

    def __init__(
        self,
        *,
        settings: Settings,
        adapter: ArticleExtractionAdapter,
        repository: DocumentRepository,
        snapshot_store: RawSnapshotStore,
        metrics: ExtractionMetrics,
        xml_fetcher: XmlFetcher | None = None,
        pdf_fetcher: PdfFetcher | None = None,
        pdf_adapter: PdfExtractionAdapter | None = None,
    ) -> None:
        self._settings = settings
        self._adapter = adapter
        self._repo = repository
        self._snapshots = snapshot_store
        self._metrics = metrics
        self._xml_fetcher = xml_fetcher
        self._pdf_fetcher = pdf_fetcher
        self._pdf_adapter = pdf_adapter or PdfExtractionAdapter(settings)
        self._processing_version_id: str | None = None

    def _get_processing_version_id(self) -> str:
        if self._processing_version_id is None:
            self._processing_version_id = self._repo.get_or_create_processing_version()
        return self._processing_version_id

    def enqueue_article(self, url: str, options: ExtractArticleOptions) -> dict:
        validate_url(url, allow_private_ips=self._settings.allow_private_ips)
        normalized = normalize_url(url)
        idem_key = f"{normalized}:{uuid.uuid4().hex}" if options.force_refresh else normalized
        return self._repo.create_or_get_job(
            url=url,
            idempotency_key=idem_key,
            options=options.model_dump(),
        )

    async def run_job(self, job_id: int) -> ExtractJobResponse:
        started = time.perf_counter()
        self._metrics.record_request()
        job, token = self._repo.claim_specific_job(job_id)
        payload = job.get("payload") or {}
        url = str(payload.get("url") or "")
        options = payload.get("options") or {}
        license_code = options.get("license_code") or self._settings.default_license_code

        doc: CanonicalDocument | None = None
        error_code: str | None = None

        try:
            doc, raw_bytes = await self._adapter.extract_with_raw(url, options=options)

            # Save raw snapshot outside DB (maps to object storage in production)
            raw_key = self._snapshots.save(
                domain=doc.source.domain,
                raw_sha256=doc.extraction.raw_sha256 or uuid.uuid4().hex,
                raw_bytes=raw_bytes,
            )

            if doc.extraction.status == ExtractionStatus.FAILED:
                error_code = ExtractionErrorCode.INSUFFICIENT_CONTENT.value
                doc.extraction.error_code = error_code
                doc.extraction.error_message = "Extracted article content did not meet minimum threshold."
            else:
                # Duplicate and update detection
                existing_by_url = self._repo.find_existing_by_url(doc.source.canonical_url)
                existing_by_hash = self._repo.find_existing_by_hash(
                    doc.extraction.content_sha256 or "",
                    exclude_document_id=existing_by_url.document_id if existing_by_url else None,
                )
                decision = DuplicateDetector.decide(
                    existing_by_url=existing_by_url,
                    existing_by_hash=existing_by_hash,
                    content_sha256=doc.extraction.content_sha256 or "",
                )
                doc = self._repo.persist_document(
                    doc=doc,
                    decision=decision,
                    raw_object_key=raw_key,
                    job_id=job_id,
                    processing_version_id=self._get_processing_version_id(),
                    license_code=license_code,
                )
                self._repo.update_job_result_meta(
                    job_id,
                    document_id=doc.document_id,
                    version_no=doc.extraction.version_no,
                    extraction_status=doc.extraction.status.value,
                )

            duration_ms = round((time.perf_counter() - started) * 1000, 2)
            self._metrics.record_outcome(doc.extraction.status.value, duration_ms)
            logger.info(
                "Article extraction finished",
                extra={
                    "job_id": job_id,
                    "url": url,
                    "domain": doc.source.domain,
                    "document_id": doc.document_id,
                    "status": doc.extraction.status.value,
                    "fetch_stage": doc.extraction.fetch_stage,
                    "duration_ms": duration_ms,
                },
            )
            finished = self._repo.finish_job(job_id, token, error_code=error_code) or job
            return self._build_job_response(finished, document=doc)

        except ExtractionError as exc:
            duration_ms = round((time.perf_counter() - started) * 1000, 2)
            if exc.code == ExtractionErrorCode.DATABASE_ERROR:
                self._metrics.record_db_failure()
            self._metrics.record_outcome(ExtractionStatus.FAILED.value, duration_ms)
            logger.warning(
                "Article extraction failed",
                extra={
                    "job_id": job_id,
                    "url": url,
                    "error_code": exc.code.value,
                    "duration_ms": duration_ms,
                },
            )
            finished = self._repo.finish_job(job_id, token, error_code=exc.code.value) or job
            return self._build_job_response(finished, document=None)
        except Exception as exc:
            duration_ms = round((time.perf_counter() - started) * 1000, 2)
            self._metrics.record_outcome(ExtractionStatus.FAILED.value, duration_ms)
            logger.exception(
                "Unexpected error during article extraction",
                extra={"job_id": job_id, "url": url, "duration_ms": duration_ms},
            )
            finished = self._repo.finish_job(job_id, token, error_code=ExtractionErrorCode.EXTRACTION_FAILED.value) or job
            return self._build_job_response(finished, document=None)

    # ------------------------------------------------------------------
    # XML / Feed Batch Orchestration
    # ------------------------------------------------------------------

    def enqueue_xml(self, url: str, options: ExtractXmlOptions) -> dict:
        validate_url(url, allow_private_ips=self._settings.allow_private_ips)
        normalized = normalize_url(url)
        idem_key = f"{normalized}:{uuid.uuid4().hex}" if options.force_refresh else normalized
        return self._repo.create_or_get_job(
            url=url,
            idempotency_key=idem_key,
            options=options.model_dump(),
            kind=self.XML_JOB_KIND,
        )

    async def run_xml_job(self, job_id: int) -> ExtractXmlResponse:
        started = time.perf_counter()
        self._metrics.record_request()
        job, token = self._repo.claim_specific_job(job_id)
        payload = job.get("payload") or {}
        url = str(payload.get("url") or "")
        options = payload.get("options") or {}
        license_code = options.get("license_code") or self._settings.default_license_code

        items: list[XmlBatchItemSummary] = []
        discovered_urls: list[str] = []
        child_sitemaps: list[str] = []
        detected_format: str | None = None
        processed_count = 0
        succeeded_count = 0
        failed_count = 0
        duplicate_count = 0
        enrichment_succeeded_count = 0
        enrichment_partial_count = 0
        enrichment_failed_count = 0
        enrichment_not_applicable_count = 0
        enrichment_skipped_count = 0
        job_error_code: str | None = None
        enrich_articles_opt = options.get("enrich_articles")
        should_enrich = (
            bool(enrich_articles_opt)
            if enrich_articles_opt is not None
            else self._settings.rss_enrichment_enabled
        )

        try:
            if self._xml_fetcher is None:
                raise ExtractionError(
                    ExtractionErrorCode.EXTRACTION_FAILED,
                    "XmlFetcher is not configured on ExtractionService.",
                    retryable=False,
                )

            fetch_result = await self._xml_fetcher.fetch_httpx(url)
            self._metrics.record_http_fetch(fetch_result.duration_ms)

            xml_parser = XmlParser.from_settings(self._settings)
            parsed = xml_parser.parse(fetch_result.raw_bytes)
            detection = detect_xml_format(parsed, content_type=fetch_result.content_type)
            detected_format = detection.xml_format.value

            # Store raw XML snapshot separately from HTML snapshots.
            raw_sha256 = uuid.uuid4().hex
            raw_key = self._snapshots.save(
                domain=extract_domain(fetch_result.final_url),
                raw_sha256=raw_sha256,
                raw_bytes=fetch_result.raw_bytes,
                extension="xml",
            )

            # Sitemap is URL discovery only — never store as document/article.
            if detection.xml_format in (XmlFormat.SITEMAP, XmlFormat.SITEMAP_INDEX):
                sm = SitemapDiscoverer(self._settings, xml_parser=xml_parser).discover_from_parsed(
                    source_url=fetch_result.final_url,
                    parsed=parsed,
                    content_type=fetch_result.content_type,
                )
                discovered_urls = [u.loc for u in sm.urls]
                child_sitemaps = [s.loc for s in sm.child_sitemaps]
                processed_count = len(discovered_urls) + len(child_sitemaps)
                succeeded_count = processed_count

            else:
                docs: list[CanonicalDocument] = []
                if detection.xml_format == XmlFormat.RSS2:
                    feed_res = RssExtractionAdapter(self._settings, xml_parser=xml_parser).extract_from_parsed(
                        feed_url=fetch_result.final_url,
                        parsed=parsed,
                        content_type=fetch_result.content_type,
                    )
                    docs = feed_res.documents
                    for err in feed_res.item_errors:
                        failed_count += 1
                        processed_count += 1
                        items.append(
                            XmlBatchItemSummary(
                                canonical_url=err.item_link,
                                status=ExtractionStatus.FAILED,
                                error_code=err.error_code,
                                error_message=err.message,
                            )
                        )
                elif detection.xml_format == XmlFormat.ATOM:
                    atom_res = AtomExtractionAdapter(self._settings, xml_parser=xml_parser).extract_from_parsed(
                        feed_url=fetch_result.final_url,
                        parsed=parsed,
                        content_type=fetch_result.content_type,
                    )
                    docs = atom_res.documents
                    for err in atom_res.item_errors:
                        failed_count += 1
                        processed_count += 1
                        items.append(
                            XmlBatchItemSummary(
                                canonical_url=err.entry_link,
                                status=ExtractionStatus.FAILED,
                                error_code=err.error_code,
                                error_message=err.message,
                            )
                        )
                elif detection.xml_format == XmlFormat.JATS:
                    docs = [
                        JatsExtractionAdapter(self._settings, xml_parser=xml_parser).extract_from_parsed(
                            source_url=fetch_result.final_url,
                            parsed=parsed,
                            content_type=fetch_result.content_type,
                        )
                    ]
                elif detection.xml_format == XmlFormat.GENERIC_XML:
                    docs = [
                        GenericXmlAdapter(self._settings, xml_parser=xml_parser).extract_from_parsed(
                            source_url=fetch_result.final_url,
                            parsed=parsed,
                            content_type=fetch_result.content_type,
                        )
                    ]
                else:
                    raise ExtractionError(
                        ExtractionErrorCode.PARSING_ERROR,
                        f"Unsupported XML format '{detection.xml_format.value}'.",
                        retryable=False,
                        details={
                            "reason": "unsupported_xml_format",
                            "detected_format": detection.xml_format.value,
                        },
                    )

                # Deduplicate and persist each canonical document independently.
                persisted_rss_docs: list[CanonicalDocument] = []
                item_summary_by_doc_id: dict[str, XmlBatchItemSummary] = {}

                for doc in docs:
                    processed_count += 1
                    if doc.extraction.status == ExtractionStatus.FAILED:
                        failed_count += 1
                        items.append(
                            XmlBatchItemSummary(
                                canonical_url=doc.source.canonical_url,
                                status=ExtractionStatus.FAILED,
                                error_code=ExtractionErrorCode.INSUFFICIENT_CONTENT.value,
                                error_message="Extracted XML item did not meet minimum content threshold.",
                            )
                        )
                        continue

                    try:
                        # Prefer URL lookup; fall back to RSS GUID lookup when available.
                        existing_by_url = self._repo.find_existing_by_url(doc.source.canonical_url)
                        if existing_by_url is None and hasattr(self._repo, "find_existing_by_rss_guid"):
                            rss_guid = (doc.metadata.structured_metadata.get("rss") or {}).get("guid")
                            if rss_guid:
                                existing_by_url = self._repo.find_existing_by_rss_guid(str(rss_guid))

                        existing_by_hash = self._repo.find_existing_by_hash(
                            doc.extraction.content_sha256 or "",
                            exclude_document_id=existing_by_url.document_id if existing_by_url else None,
                        )
                        decision = DuplicateDetector.decide(
                            existing_by_url=existing_by_url,
                            existing_by_hash=existing_by_hash,
                            content_sha256=doc.extraction.content_sha256 or "",
                        )

                        # RSS-aware dedup: compare against existing RSS version & never downgrade an enriched article.
                        if (
                            detection.xml_format in (XmlFormat.RSS2, XmlFormat.ATOM)
                            and existing_by_url is not None
                            and hasattr(self._repo, "get_rss_item_state")
                        ):
                            rss_state = self._repo.get_rss_item_state(existing_by_url.document_id)
                            if rss_state:
                                if (
                                    rss_state.get("has_article_version")
                                    or rss_state.get("rss_clean_sha256") == (doc.extraction.content_sha256 or "")
                                ):
                                    decision = DedupDecision(
                                        kind=DedupDecisionKind.EXACT_DUPLICATE,
                                        existing_document_id=existing_by_url.document_id,
                                        next_version_no=existing_by_url.current_version_no or 1,
                                    )
                                # Hydrate stored enrichment state so duplicate fast-path skips redundant HTTP fetches.
                                stored_enrichment = rss_state.get("enrichment")
                                if isinstance(stored_enrichment, dict):
                                    doc.metadata.structured_metadata["enrichment"] = stored_enrichment

                        persisted = self._repo.persist_document(
                            doc=doc,
                            decision=decision,
                            raw_object_key=raw_key,
                            job_id=job_id,
                            processing_version_id=self._get_processing_version_id(),
                            license_code=license_code,
                        )
                        if persisted.extraction.status == ExtractionStatus.DUPLICATE:
                            duplicate_count += 1
                        else:
                            succeeded_count += 1
                        summary = XmlBatchItemSummary(
                            document_id=persisted.document_id,
                            canonical_url=persisted.source.canonical_url,
                            version_no=persisted.extraction.version_no,
                            status=persisted.extraction.status,
                        )
                        items.append(summary)
                        if detection.xml_format in (XmlFormat.RSS2, XmlFormat.ATOM):
                            persisted_rss_docs.append(persisted)
                            item_summary_by_doc_id[persisted.document_id] = summary
                    except ExtractionError as item_exc:
                        failed_count += 1
                        items.append(
                            XmlBatchItemSummary(
                                canonical_url=doc.source.canonical_url,
                                status=ExtractionStatus.FAILED,
                                error_code=item_exc.code.value,
                                error_message=item_exc.message,
                            )
                        )

                # Stage 2: Automatic bounded-concurrency article enrichment for persisted RSS/Atom items.
                if should_enrich and persisted_rss_docs:
                    enrich_results = await enrich_rss_batch(
                        rss_docs=persisted_rss_docs,
                        article_adapter=self._adapter,
                        repository=self._repo,
                        snapshot_store=self._snapshots,
                        settings=self._settings,
                        processing_version_id=self._get_processing_version_id(),
                        license_code=license_code,
                        job_id=job_id,
                    )
                    for rdoc, einfo in zip(persisted_rss_docs, enrich_results):
                        summary = item_summary_by_doc_id.get(rdoc.document_id)
                        if summary is not None:
                            summary.enrichment_status = einfo.status
                            summary.enriched_document_id = einfo.enriched_document_id
                            summary.content_class = einfo.content_class
                        if einfo.status == EnrichmentStatus.SUCCEEDED:
                            enrichment_succeeded_count += 1
                        elif einfo.status == EnrichmentStatus.PARTIAL:
                            enrichment_partial_count += 1
                        elif einfo.status == EnrichmentStatus.FAILED:
                            enrichment_failed_count += 1
                        elif einfo.status == EnrichmentStatus.NOT_APPLICABLE:
                            enrichment_not_applicable_count += 1
                    if len(persisted_rss_docs) > len(enrich_results):
                        enrichment_skipped_count = len(persisted_rss_docs) - len(enrich_results)
                elif persisted_rss_docs:
                    enrichment_skipped_count = len(persisted_rss_docs)

            duration_ms = round((time.perf_counter() - started) * 1000, 2)
            outcome_label = ExtractionStatus.SUCCESS.value if failed_count == 0 or succeeded_count > 0 or duplicate_count > 0 else ExtractionStatus.FAILED.value
            self._metrics.record_outcome(outcome_label, duration_ms)
            finished = self._repo.finish_job(job_id, token, error_code=job_error_code) or job
            return ExtractXmlResponse(
                job_id=finished["id"],
                status=finished["status"],
                kind=finished["kind"],
                url=url,
                detected_format=detected_format,
                processed_count=processed_count,
                succeeded_count=succeeded_count,
                failed_count=failed_count,
                duplicate_count=duplicate_count,
                enrichment_succeeded_count=enrichment_succeeded_count,
                enrichment_partial_count=enrichment_partial_count,
                enrichment_failed_count=enrichment_failed_count,
                enrichment_not_applicable_count=enrichment_not_applicable_count,
                enrichment_skipped_count=enrichment_skipped_count,
                items=items,
                discovered_urls=discovered_urls,
                child_sitemaps=child_sitemaps,
                attempts=finished["attempts"],
                max_attempts=finished["max_attempts"],
                last_error_code=finished.get("last_error_code"),
                created_at=finished["created_at"],
                finished_at=finished.get("finished_at"),
            )

        except ExtractionError as exc:
            duration_ms = round((time.perf_counter() - started) * 1000, 2)
            if exc.code == ExtractionErrorCode.DATABASE_ERROR:
                self._metrics.record_db_failure()
            self._metrics.record_outcome(ExtractionStatus.FAILED.value, duration_ms)
            logger.warning(
                "XML extraction failed",
                extra={"job_id": job_id, "url": url, "error_code": exc.code.value, "duration_ms": duration_ms},
            )
            finished = self._repo.finish_job(job_id, token, error_code=exc.code.value) or job
            return ExtractXmlResponse(
                job_id=finished["id"],
                status=finished["status"],
                kind=finished["kind"],
                url=url,
                detected_format=detected_format,
                processed_count=processed_count,
                succeeded_count=succeeded_count,
                failed_count=failed_count,
                duplicate_count=duplicate_count,
                items=items,
                discovered_urls=discovered_urls,
                child_sitemaps=child_sitemaps,
                attempts=finished["attempts"],
                max_attempts=finished["max_attempts"],
                last_error_code=finished.get("last_error_code"),
                created_at=finished["created_at"],
                finished_at=finished.get("finished_at"),
            )

    async def retry_rss_enrichment(
        self,
        document_id: str,
        *,
        license_code: str | None = None,
    ) -> dict | None:
        """Retry article enrichment for a single persisted RSS item without re-fetching its feed."""
        doc = self._repo.get_document(document_id)
        if doc is None:
            return None
        info = await enrich_single_rss_item(
            rss_doc=doc,
            article_adapter=self._adapter,
            repository=self._repo,
            snapshot_store=self._snapshots,
            settings=self._settings,
            processing_version_id=self._get_processing_version_id(),
            license_code=license_code or self._settings.default_license_code,
            force_retry=True,
        )
        return {
            "document_id": document_id,
            "rss_status": doc.extraction.status.value,
            "enrichment": info.model_dump(mode="json"),
        }

    # ------------------------------------------------------------------
    # PDF URL & Direct Upload Orchestration (single shared pipeline)
    # ------------------------------------------------------------------

    def enqueue_pdf_url(self, url: str, options: ExtractPdfOptions) -> dict:
        validate_url(url, allow_private_ips=self._settings.allow_private_ips)
        normalized = normalize_url(url)
        idem_key = f"{normalized}:{uuid.uuid4().hex}" if options.force_refresh else normalized
        opts = options.model_dump(mode="json")
        opts["source_kind"] = "url"
        return self._repo.create_or_get_job(
            url=url,
            idempotency_key=idem_key,
            options=opts,
            kind=self.PDF_JOB_KIND,
        )

    def enqueue_pdf_upload(
        self,
        *,
        filename: str,
        raw_bytes: bytes,
        options: ExtractPdfOptions,
    ) -> dict:
        """Validate uploaded PDF bytes, store on disk (never in DB payload), and enqueue job."""
        validate_pdf_bytes(raw_bytes, max_bytes=self._settings.pdf_max_bytes)
        raw_sha256 = compute_sha256_bytes(raw_bytes)
        raw_key = self._snapshots.save(
            domain="upload.local",
            raw_sha256=raw_sha256,
            raw_bytes=raw_bytes,
            extension="pdf",
        )
        safe_name = "".join(c if c.isalnum() or c in ".-_" else "_" for c in (filename or "document.pdf"))[:120]
        synthetic_url = f"https://upload.local/pdf/{raw_sha256}/{safe_name}"
        idem_key = f"{synthetic_url}:{uuid.uuid4().hex}" if options.force_refresh else synthetic_url
        opts = options.model_dump(mode="json")
        opts["source_kind"] = "upload"
        opts["raw_object_key"] = raw_key
        opts["filename"] = filename or "document.pdf"
        opts["raw_sha256"] = raw_sha256
        return self._repo.create_or_get_job(
            url=synthetic_url,
            idempotency_key=idem_key,
            options=opts,
            kind=self.PDF_JOB_KIND,
        )

    async def run_pdf_job(self, job_id: int) -> ExtractJobResponse:
        started = time.perf_counter()
        self._metrics.record_request()
        job, token = self._repo.claim_specific_job(job_id)
        payload = job.get("payload") or {}
        url = str(payload.get("url") or "")
        options = payload.get("options") or {}
        source_kind = options.get("source_kind", "url")
        license_code = options.get("license_code") or self._settings.default_license_code
        raw_profile = options.get("profile") or PdfProfile.AUTO.value
        profile = PdfProfile(raw_profile) if raw_profile in PdfProfile._value2member_map_ else PdfProfile.AUTO

        doc: CanonicalDocument | None = None
        error_code: str | None = None

        try:
            if source_kind == "upload":
                raw_key = str(options.get("raw_object_key") or "")
                if not raw_key:
                    raise ExtractionError(
                        ExtractionErrorCode.PARSING_ERROR,
                        "Uploaded PDF job is missing raw_object_key reference.",
                        retryable=False,
                    )
                raw_bytes = self._snapshots.load(raw_key)
                filename = str(options.get("filename") or "document.pdf")
                source_url = url
            else:
                if self._pdf_fetcher is None:
                    raise ExtractionError(
                        ExtractionErrorCode.EXTRACTION_FAILED,
                        "PdfFetcher is not configured on ExtractionService.",
                        retryable=False,
                    )
                fetch_result = await self._pdf_fetcher.fetch_httpx(url)
                self._metrics.record_http_fetch(fetch_result.duration_ms)
                raw_bytes = fetch_result.raw_bytes
                validate_pdf_bytes(raw_bytes, max_bytes=self._settings.pdf_max_bytes)
                raw_sha256 = compute_sha256_bytes(raw_bytes)
                source_url = fetch_result.final_url
                filename = None
                raw_key = self._snapshots.save(
                    domain=extract_domain(source_url),
                    raw_sha256=raw_sha256,
                    raw_bytes=raw_bytes,
                    extension="pdf",
                )

            doc = self._pdf_adapter.extract_from_bytes(
                source_url=source_url,
                raw_bytes=raw_bytes,
                profile=profile,
                enable_ocr=options.get("enable_ocr"),
                extract_tables=options.get("extract_tables"),
                filename=filename,
            )

            if doc.extraction.status == ExtractionStatus.FAILED:
                error_code = ExtractionErrorCode.INSUFFICIENT_CONTENT.value
                doc.extraction.error_code = error_code
                doc.extraction.error_message = "Extracted PDF content did not meet minimum threshold."
            else:
                existing_by_url = self._repo.find_existing_by_url(doc.source.canonical_url)
                existing_by_hash = self._repo.find_existing_by_hash(
                    doc.extraction.content_sha256 or "",
                    exclude_document_id=existing_by_url.document_id if existing_by_url else None,
                )
                decision = DuplicateDetector.decide(
                    existing_by_url=existing_by_url,
                    existing_by_hash=existing_by_hash,
                    content_sha256=doc.extraction.content_sha256 or "",
                )
                doc = self._repo.persist_document(
                    doc=doc,
                    decision=decision,
                    raw_object_key=raw_key,
                    job_id=job_id,
                    processing_version_id=self._get_processing_version_id(),
                    license_code=license_code,
                )
                if hasattr(self._repo, "update_job_result_meta"):
                    self._repo.update_job_result_meta(
                        job_id,
                        document_id=doc.document_id,
                        version_no=doc.extraction.version_no,
                        extraction_status=doc.extraction.status.value,
                    )

            duration_ms = round((time.perf_counter() - started) * 1000, 2)
            self._metrics.record_outcome(doc.extraction.status.value, duration_ms)
            finished = self._repo.finish_job(job_id, token, error_code=error_code) or job
            return self._build_job_response(finished, document=doc)

        except ExtractionError as exc:
            duration_ms = round((time.perf_counter() - started) * 1000, 2)
            if exc.code == ExtractionErrorCode.DATABASE_ERROR:
                self._metrics.record_db_failure()
            self._metrics.record_outcome(ExtractionStatus.FAILED.value, duration_ms)
            logger.warning(
                "PDF extraction failed",
                extra={"job_id": job_id, "url": url, "error_code": exc.code.value, "duration_ms": duration_ms},
            )
            finished = self._repo.finish_job(job_id, token, error_code=exc.code.value) or job
            return self._build_job_response(finished, document=None)
        except Exception as exc:
            duration_ms = round((time.perf_counter() - started) * 1000, 2)
            self._metrics.record_outcome(ExtractionStatus.FAILED.value, duration_ms)
            logger.exception(
                "Unexpected error during PDF extraction",
                extra={"job_id": job_id, "url": url, "duration_ms": duration_ms},
            )
            finished = self._repo.finish_job(job_id, token, error_code=ExtractionErrorCode.EXTRACTION_FAILED.value) or job
            return self._build_job_response(finished, document=None)

    def get_job_status(self, job_id: int) -> ExtractJobResponse | None:
        job = self._repo.get_job(job_id)
        if not job:
            return None
        doc_id = (job.get("payload") or {}).get("document_id")
        doc = self._repo.get_document(doc_id) if doc_id else None
        return self._build_job_response(job, document=doc)

    def requeue_failed_job(self, job_id: int) -> dict | None:
        return self._repo.requeue_job(job_id)

    def get_document(self, document_id: str) -> CanonicalDocument | None:
        return self._repo.get_document(document_id)

    def get_document_elements(self, document_id: str) -> DocumentElementsResponse | None:
        return self._repo.get_document_elements(document_id)

    @staticmethod
    def _build_job_response(job: dict, *, document: CanonicalDocument | None) -> ExtractJobResponse:
        payload = job.get("payload") or {}
        raw_status = payload.get("extraction_status")
        ext_status = ExtractionStatus(raw_status) if raw_status in ExtractionStatus._value2member_map_ else (
            document.extraction.status if document else None
        )
        return ExtractJobResponse(
            job_id=job["id"],
            status=job["status"],
            kind=job["kind"],
            url=payload.get("url"),
            document_id=payload.get("document_id") or (document.document_id if document else None),
            version_no=payload.get("version_no") or (document.extraction.version_no if document else None),
            extraction_status=ext_status,
            attempts=job["attempts"],
            max_attempts=job["max_attempts"],
            last_error_code=job.get("last_error_code"),
            created_at=job["created_at"],
            finished_at=job.get("finished_at"),
            document=document,
        )
