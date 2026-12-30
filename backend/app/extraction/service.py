"""Orchestration service connecting job queue, adapter, dedup, storage, and DB."""

from __future__ import annotations

import logging
import time
import uuid

from app.config import Settings
from app.extraction.adapters.article import ArticleExtractionAdapter
from app.extraction.dedup import DuplicateDetector
from app.extraction.errors import ExtractionError, ExtractionErrorCode
from app.extraction.models import (
    CanonicalDocument,
    DocumentElementsResponse,
    ExtractArticleOptions,
    ExtractJobResponse,
    ExtractionStatus,
)
from app.extraction.repository import DocumentRepository
from app.extraction.storage import RawSnapshotStore
from app.extraction.url_security import normalize_url, validate_url
from app.observability import ExtractionMetrics

logger = logging.getLogger(__name__)


class ExtractionService:
    """High-level service used by FastAPI routes and background tasks."""

    def __init__(
        self,
        *,
        settings: Settings,
        adapter: ArticleExtractionAdapter,
        repository: DocumentRepository,
        snapshot_store: RawSnapshotStore,
        metrics: ExtractionMetrics,
    ) -> None:
        self._settings = settings
        self._adapter = adapter
        self._repo = repository
        self._snapshots = snapshot_store
        self._metrics = metrics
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
