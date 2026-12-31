"""PostgreSQL repository reusing SAARTHI's existing global.* and ops.* tables."""

from __future__ import annotations

import json
import secrets
from typing import Any

from psycopg.types.json import Jsonb

from app.config import Settings
from app.db import Database
from app.extraction.dedup import DedupDecision, DedupDecisionKind, ExistingDocumentRecord
from app.extraction.errors import ExtractionError, ExtractionErrorCode
from app.extraction.models import (
    ArticleMetadata,
    CanonicalDocument,
    ContentElement,
    DocumentContent,
    DocumentElementsResponse,
    DocumentType,
    ElementType,
    ExtractionInfo,
    ExtractionStatus,
    SourceInfo,
)
from app.extraction.url_security import extract_domain


class DocumentRepository:
    """Persists extraction jobs, processing runs, documents, versions, and elements."""

    JOB_KIND = "extract_article"

    def __init__(self, db: Database, settings: Settings) -> None:
        self._db = db
        self._settings = settings

    # ------------------------------------------------------------------
    # Jobs (reuses ops.jobs)
    # ------------------------------------------------------------------

    def create_or_get_job(
        self,
        *,
        url: str,
        idempotency_key: str,
        options: dict[str, Any],
        kind: str | None = None,
    ) -> dict[str, Any]:
        job_kind = kind or self.JOB_KIND
        payload = {"url": url, "options": options}
        try:
            with self._db.connection() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        insert into ops.jobs (tenant_id, kind, payload, idempotency_key, max_attempts)
                        values (null, %s, %s, %s, %s)
                        on conflict (tenant_id, kind, idempotency_key)
                        do update set payload = ops.jobs.payload
                        returning *
                        """,
                        (job_kind, Jsonb(payload), idempotency_key, self._settings.max_job_attempts),
                    )
                    row = cur.fetchone()
                conn.commit()
                return dict(row)
        except Exception as exc:
            raise ExtractionError(
                ExtractionErrorCode.DATABASE_ERROR,
                f"Failed to enqueue extraction job: {exc}",
            ) from exc

    def claim_specific_job(self, job_id: int) -> tuple[dict[str, Any], str]:
        token = secrets.token_urlsafe(16)
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    update ops.jobs
                    set status = 'running',
                        attempts = attempts + 1,
                        lease_token = %s,
                        leased_until = now() + interval '5 minutes'
                    where id = %s
                      and status in ('queued', 'running')
                    returning *
                    """,
                    (token, job_id),
                )
                row = cur.fetchone()
            conn.commit()
            if not row:
                raise ExtractionError(
                    ExtractionErrorCode.DATABASE_ERROR,
                    f"Job {job_id} could not be claimed.",
                    retryable=False,
                )
            return dict(row), token

    def finish_job(self, job_id: int, token: str, *, error_code: str | None = None) -> dict[str, Any] | None:
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("select ops.finish_job(%s, %s, %s) as ok", (job_id, token, error_code))
                _ = cur.fetchone()
                cur.execute("select * from ops.jobs where id = %s", (job_id,))
                row = cur.fetchone()
            conn.commit()
            return dict(row) if row else None

    def get_job(self, job_id: int) -> dict[str, Any] | None:
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("select * from ops.jobs where id = %s", (job_id,))
                row = cur.fetchone()
                return dict(row) if row else None

    def requeue_job(self, job_id: int) -> dict[str, Any] | None:
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    update ops.jobs
                    set status = 'queued',
                        attempts = 0,
                        run_after = now(),
                        lease_token = null,
                        leased_until = null,
                        last_error_code = null,
                        finished_at = null
                    where id = %s
                      and kind = %s
                      and status = 'dead'
                    returning *
                    """,
                    (job_id, self.JOB_KIND),
                )
                row = cur.fetchone()
            conn.commit()
            return dict(row) if row else None

    def update_job_result_meta(self, job_id: int, *, document_id: str | None, version_no: int | None, extraction_status: str) -> None:
        """Store non-sensitive result pointers (ids/status only) in ops.jobs.payload."""
        patch = {
            "document_id": document_id,
            "version_no": version_no,
            "extraction_status": extraction_status,
        }
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    update ops.jobs
                    set payload = payload || %s::jsonb
                    where id = %s
                    """,
                    (json.dumps(patch), job_id),
                )
            conn.commit()

    # ------------------------------------------------------------------
    # Processing version & run provenance (reuses ops.processing_*)
    # ------------------------------------------------------------------

    def get_or_create_processing_version(self) -> str:
        config = {
            "playwright_enabled": self._settings.playwright_enabled,
            "language_detector": self._settings.language_detector,
        }
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    insert into ops.processing_versions (stage_code, code_version, provider, model_name, config)
                    values ('extract_text', %s, 'saarthi', 'trafilatura', %s)
                    on conflict (stage_code, code_version, provider, model_name, prompt_version, prompt_sha256, config, ontology_version)
                    do update set code_version = excluded.code_version
                    returning id
                    """,
                    (self._settings.extractor_code_version, Jsonb(config)),
                )
                row = cur.fetchone()
            conn.commit()
            return str(row["id"])

    # ------------------------------------------------------------------
    # Deduplication lookups
    # ------------------------------------------------------------------

    def find_existing_by_url(self, canonical_url: str) -> ExistingDocumentRecord | None:
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    select d.id, d.canonical_url, v.version_no, v.clean_sha256
                    from global.documents d
                    left join global.document_versions v
                      on v.document_id = d.id and v.is_current
                    where d.canonical_url = %s
                    limit 1
                    """,
                    (canonical_url,),
                )
                row = cur.fetchone()
                if not row:
                    return None
                return ExistingDocumentRecord(
                    document_id=str(row["id"]),
                    canonical_url=row["canonical_url"],
                    current_version_no=row["version_no"],
                    current_clean_sha256=row["clean_sha256"],
                )

    def find_existing_by_rss_guid(self, guid: str) -> ExistingDocumentRecord | None:
        """Look up an existing RSS document by its original <guid> value."""
        if not guid or not guid.strip():
            return None
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    select d.id, d.canonical_url, v.version_no, v.clean_sha256
                    from global.extraction_outputs eo
                    join global.document_versions v on v.run_id = eo.run_id
                    join global.documents d on d.id = v.document_id
                    where eo.output->'metadata'->'structured_metadata'->'rss'->>'guid' = %s
                    order by v.fetched_at asc
                    limit 1
                    """,
                    (guid.strip(),),
                )
                row = cur.fetchone()
                if not row:
                    return None
                return ExistingDocumentRecord(
                    document_id=str(row["id"]),
                    canonical_url=row["canonical_url"],
                    current_version_no=row["version_no"],
                    current_clean_sha256=row["clean_sha256"],
                )

    def get_rss_item_state(self, document_id: str) -> dict[str, Any] | None:
        """Return latest stored RSS version metadata and whether an enriched article version exists."""
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    select v.version_no,
                           v.clean_sha256,
                           eo.output->'metadata'->'structured_metadata'->'enrichment' as enrichment
                    from global.document_versions v
                    join global.extraction_outputs eo on eo.run_id = v.run_id
                    where v.document_id = %s
                      and eo.output->>'document_type' = 'rss_item'
                    order by v.version_no desc
                    limit 1
                    """,
                    (document_id,),
                )
                rss_row = cur.fetchone()

                cur.execute(
                    """
                    select exists (
                        select 1
                        from global.document_versions v
                        join global.extraction_outputs eo on eo.run_id = v.run_id
                        where v.document_id = %s
                          and eo.output->>'document_type' = 'article'
                          and eo.output->'extraction'->>'status' in ('SUCCESS', 'PARTIAL')
                    ) as has_article
                    """,
                    (document_id,),
                )
                has_article = bool((cur.fetchone() or {}).get("has_article"))

                if not rss_row and not has_article:
                    return None
                return {
                    "rss_version_no": rss_row["version_no"] if rss_row else None,
                    "rss_clean_sha256": rss_row["clean_sha256"] if rss_row else None,
                    "enrichment": rss_row["enrichment"] if rss_row else None,
                    "has_article_version": has_article,
                }

    def update_extraction_output(self, document_id: str, doc: CanonicalDocument) -> None:
        """Persist updated canonical JSON metadata (e.g. enrichment status) without altering clean_text."""
        envelope = doc.model_dump(mode="json")
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    update global.extraction_outputs eo
                    set output = %s
                    from global.document_versions v
                    where eo.run_id = v.run_id
                      and v.document_id = %s
                      and eo.output->>'document_type' = 'rss_item'
                    """,
                    (Jsonb(envelope), document_id),
                )
            conn.commit()

    def find_existing_by_hash(self, content_sha256: str, *, exclude_document_id: str | None = None) -> ExistingDocumentRecord | None:
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                if exclude_document_id:
                    cur.execute(
                        """
                        select d.id, d.canonical_url, v.version_no, v.clean_sha256
                        from global.document_versions v
                        join global.documents d on d.id = v.document_id
                        where v.clean_sha256 = %s
                          and d.id <> %s
                          and d.duplicate_of_document_id is null
                        order by v.fetched_at asc
                        limit 1
                        """,
                        (content_sha256, exclude_document_id),
                    )
                else:
                    cur.execute(
                        """
                        select d.id, d.canonical_url, v.version_no, v.clean_sha256
                        from global.document_versions v
                        join global.documents d on d.id = v.document_id
                        where v.clean_sha256 = %s
                          and d.duplicate_of_document_id is null
                        order by v.fetched_at asc
                        limit 1
                        """,
                        (content_sha256,),
                    )
                row = cur.fetchone()
                if not row:
                    return None
                return ExistingDocumentRecord(
                    document_id=str(row["id"]),
                    canonical_url=row["canonical_url"],
                    current_version_no=row["version_no"],
                    current_clean_sha256=row["clean_sha256"],
                )

    # ------------------------------------------------------------------
    # Persist canonical document (source -> document -> version -> elements -> extraction_outputs)
    # ------------------------------------------------------------------

    def persist_document(
        self,
        *,
        doc: CanonicalDocument,
        decision: DedupDecision,
        raw_object_key: str,
        job_id: int | None,
        processing_version_id: str,
        license_code: str,
    ) -> CanonicalDocument:
        """Persist extracted article respecting existing global.* constraints and licences."""
        domain = doc.source.domain or extract_domain(doc.source.canonical_url)
        homepage_url = f"https://{domain}"
        source_name = doc.source.publisher or domain

        try:
            with self._db.connection() as conn:
                with conn.cursor() as cur:
                    # Validate license policy allows global storage
                    cur.execute(
                        """
                        select code, allows_global, allows_full_text
                        from core.license_policies
                        where code = %s
                        """,
                        (license_code,),
                    )
                    policy = cur.fetchone()
                    if not policy or not policy["allows_global"]:
                        raise ExtractionError(
                            ExtractionErrorCode.DATABASE_ERROR,
                            f"License policy '{license_code}' does not permit global storage.",
                            retryable=False,
                        )
                    allows_full_text: bool = bool(policy["allows_full_text"])

                    # 1. Upsert source by homepage_url
                    cur.execute(
                        """
                        insert into global.sources (name, kind, homepage_url, license_code, trust_tier)
                        values (%s, %s, %s, %s, %s)
                        on conflict (homepage_url) do update
                        set name = coalesce(nullif(global.sources.name, ''), excluded.name)
                        returning id, license_code
                        """,
                        (
                            source_name,
                            self._settings.default_source_kind,
                            homepage_url,
                            license_code,
                            self._settings.default_trust_tier,
                        ),
                    )
                    source_row = cur.fetchone()
                    source_id = source_row["id"]

                    # 2. Exact duplicate: keep existing document/version unchanged
                    if decision.kind == DedupDecisionKind.EXACT_DUPLICATE and decision.existing_document_id:
                        doc.document_id = decision.existing_document_id
                        doc.extraction.status = ExtractionStatus.DUPLICATE
                        doc.extraction.duplicate_of_document_id = decision.existing_document_id
                        doc.extraction.is_new_version = False
                        doc.extraction.version_no = decision.next_version_no
                        conn.commit()
                        return doc

                    # 3. Create or reuse global.documents row
                    if decision.kind == DedupDecisionKind.UPDATED_VERSION and decision.existing_document_id:
                        document_id = decision.existing_document_id
                        cur.execute(
                            "update global.document_versions set is_current = false where document_id = %s and is_current",
                            (document_id,),
                        )
                        is_new_version = True
                    else:
                        dup_of = (
                            decision.duplicate_of_document_id
                            if decision.kind == DedupDecisionKind.SYNDICATED_COPY
                            else None
                        )
                        cur.execute(
                            """
                            insert into global.documents
                              (source_id, canonical_url, license_code, allows_global, allows_full_text, duplicate_of_document_id, first_published_at)
                            values (%s, %s, %s, true, %s, %s, %s)
                            returning id
                            """,
                            (
                                source_id,
                                doc.source.canonical_url,
                                license_code,
                                allows_full_text,
                                dup_of,
                                doc.metadata.published_at,
                            ),
                        )
                        document_id = str(cur.fetchone()["id"])
                        is_new_version = decision.kind == DedupDecisionKind.NEW_DOCUMENT or decision.kind == DedupDecisionKind.SYNDICATED_COPY
                        if dup_of:
                            doc.extraction.duplicate_of_document_id = dup_of

                    # 4. Create ops.processing_runs record (idempotency guard)
                    raw_sha = doc.extraction.raw_sha256 or ("0" * 64)
                    clean_sha = doc.extraction.content_sha256 or ("0" * 64)
                    cur.execute(
                        """
                        insert into ops.processing_runs
                          (tenant_id, job_id, processing_version_id, input_kind, input_id, input_sha256, status, finished_at)
                        values (null, %s, %s, 'document', %s, %s, 'succeeded', now())
                        on conflict do nothing
                        returning id
                        """,
                        (job_id, processing_version_id, document_id, clean_sha),
                    )
                    run_row = cur.fetchone()
                    if run_row:
                        run_id = run_row["id"]
                    else:
                        cur.execute(
                            """
                            select id from ops.processing_runs
                            where tenant_id is null and processing_version_id = %s and input_id = %s and input_sha256 = %s
                            limit 1
                            """,
                            (processing_version_id, document_id, clean_sha),
                        )
                        existing_run = cur.fetchone()
                        run_id = existing_run["id"] if existing_run else None

                    # 5. Insert global.document_versions (append-only; respects allows_full_text CHECK)
                    lang_code = (doc.metadata.language or "en")[:3].lower()
                    if not (lang_code.isalpha() and 2 <= len(lang_code) <= 3):
                        lang_code = "en"
                    title = (doc.metadata.title or doc.source.canonical_url)[:1000]
                    clean_text_to_store = doc.content.full_text if allows_full_text else None

                    cur.execute(
                        """
                        insert into global.document_versions
                          (document_id, allows_full_text, version_no, is_current, title, language_code,
                           raw_object_key, raw_sha256, clean_text, clean_sha256, published_at, fetched_at, run_id)
                        values (%s, %s, %s, true, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        returning id
                        """,
                        (
                            document_id,
                            allows_full_text,
                            decision.next_version_no,
                            title,
                            lang_code,
                            raw_object_key,
                            raw_sha,
                            clean_text_to_store,
                            clean_sha,
                            doc.metadata.published_at,
                            doc.source.retrieved_at,
                            run_id,
                        ),
                    )
                    version_id = str(cur.fetchone()["id"])

                    # 6. Insert ordered structural elements (only when full text is allowed)
                    if allows_full_text and doc.content.elements:
                        elem_rows = [
                            (
                                version_id,
                                idx,
                                el.type.value,
                                el.heading_level if el.type == ElementType.HEADING else None,
                                el.text,
                                Jsonb(el.attributes),
                            )
                            for idx, el in enumerate(doc.content.elements)
                        ]
                        cur.executemany(
                            """
                            insert into global.document_elements
                              (document_version_id, seq, element_type, heading_level, text_content, attributes)
                            values (%s, %s, %s, %s, %s, %s)
                            """,
                            elem_rows,
                        )

                    # 7. Store canonical JSON envelope in global.extraction_outputs
                    doc.document_id = document_id
                    doc.extraction.is_new_version = is_new_version
                    doc.extraction.version_no = decision.next_version_no
                    if run_id is not None:
                        envelope = doc.model_dump(mode="json")
                        if not allows_full_text:
                            envelope["content"]["full_text"] = ""
                            envelope["content"]["elements"] = []
                        cur.execute(
                            """
                            insert into global.extraction_outputs (run_id, schema_version, output, is_valid)
                            values (%s, %s, %s, %s)
                            on conflict (run_id) do nothing
                            """,
                            (
                                run_id,
                                self._settings.canonical_schema_version,
                                Jsonb(envelope),
                                doc.extraction.status in (ExtractionStatus.SUCCESS, ExtractionStatus.PARTIAL),
                            ),
                        )

                conn.commit()
                return doc
        except ExtractionError:
            raise
        except Exception as exc:
            raise ExtractionError(
                ExtractionErrorCode.DATABASE_ERROR,
                f"Failed to persist extracted document: {exc}",
            ) from exc

    # ------------------------------------------------------------------
    # Read endpoints
    # ------------------------------------------------------------------

    def get_document(self, document_id: str) -> CanonicalDocument | None:
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    select d.id, d.canonical_url, d.duplicate_of_document_id, d.allows_full_text,
                           s.name as publisher,
                           v.id as version_id, v.version_no, v.title, v.language_code,
                           v.raw_sha256, v.clean_text, v.clean_sha256, v.published_at, v.fetched_at,
                           eo.output as extraction_output
                    from global.documents d
                    join global.sources s on s.id = d.source_id
                    join global.document_versions v on v.document_id = d.id and v.is_current
                    left join global.extraction_outputs eo on eo.run_id = v.run_id
                    where d.id = %s
                    """,
                    (document_id,),
                )
                row = cur.fetchone()
                if not row:
                    return None

                if row["extraction_output"]:
                    doc = CanonicalDocument.model_validate(row["extraction_output"])
                    doc.document_id = str(row["id"])
                    doc.extraction.version_no = row["version_no"]
                    if row["duplicate_of_document_id"]:
                        doc.extraction.duplicate_of_document_id = str(row["duplicate_of_document_id"])
                    return doc

                return CanonicalDocument(
                    document_id=str(row["id"]),
                    document_type=DocumentType.ARTICLE,
                    source=SourceInfo(
                        source_url=row["canonical_url"],
                        canonical_url=row["canonical_url"],
                        domain=extract_domain(row["canonical_url"]),
                        publisher=row["publisher"],
                        retrieved_at=row["fetched_at"],
                    ),
                    metadata=ArticleMetadata(
                        title=row["title"],
                        published_at=row["published_at"],
                        language=row["language_code"],
                    ),
                    content=DocumentContent(full_text=row["clean_text"] or ""),
                    extraction=ExtractionInfo(
                        method="trafilatura",
                        status=ExtractionStatus.SUCCESS if row["clean_text"] else ExtractionStatus.PARTIAL,
                        extracted_at=row["fetched_at"],
                        raw_sha256=row["raw_sha256"],
                        content_sha256=row["clean_sha256"],
                        version_no=row["version_no"],
                        duplicate_of_document_id=str(row["duplicate_of_document_id"])
                        if row["duplicate_of_document_id"]
                        else None,
                    ),
                )

    def get_document_elements(self, document_id: str) -> DocumentElementsResponse | None:
        with self._db.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    select v.id as version_id, v.version_no
                    from global.document_versions v
                    where v.document_id = %s and v.is_current
                    """,
                    (document_id,),
                )
                ver = cur.fetchone()
                if not ver:
                    return None

                cur.execute(
                    """
                    select id, seq, element_type, heading_level, text_content, attributes
                    from global.document_elements
                    where document_version_id = %s
                    order by seq asc
                    """,
                    (ver["version_id"],),
                )
                rows = cur.fetchall()
                elements = [
                    ContentElement(
                        element_id=str(r["id"]),
                        type=ElementType(r["element_type"]),
                        text=r["text_content"],
                        order=r["seq"] + 1,
                        heading_level=r["heading_level"],
                        attributes=r["attributes"] or {},
                    )
                    for r in rows
                ]
                return DocumentElementsResponse(
                    document_id=document_id,
                    document_version_id=str(ver["version_id"]),
                    version_no=ver["version_no"],
                    element_count=len(elements),
                    elements=elements,
                )
