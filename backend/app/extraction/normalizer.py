"""Canonical document normalizer and SHA-256 content hasher."""

from __future__ import annotations

import hashlib
import re
import uuid
from datetime import datetime, timezone

from app.extraction.html.extractor import ExtractedArticle
from app.extraction.language import LanguageDetector
from app.extraction.models import (
    ArticleMetadata,
    CanonicalDocument,
    DocumentContent,
    DocumentType,
    ExtractionInfo,
    ExtractionStatus,
    ProvenanceSource,
    SourceInfo,
)
from app.extraction.url_security import extract_domain, normalize_url

WS_COLLAPSE_RE = re.compile(r"\s+")


def compute_sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def normalize_for_hashing(text: str) -> str:
    """Normalize text deterministically so trivial whitespace changes do not alter the hash."""
    return WS_COLLAPSE_RE.sub(" ", (text or "").strip()).lower()


def compute_content_sha256(text: str) -> str:
    return hashlib.sha256(normalize_for_hashing(text).encode("utf-8")).hexdigest()


class DocumentNormalizer:
    """Builds a CanonicalDocument from fetched, parsed, and extracted outputs."""

    def __init__(self, language_detector: LanguageDetector) -> None:
        self._language_detector = language_detector

    def normalize(
        self,
        *,
        source_url: str,
        final_url: str,
        canonical_hint: str | None,
        publisher: str | None,
        metadata: ArticleMetadata,
        extracted: ExtractedArticle,
        raw_bytes: bytes,
        fetch_stage: str,
        document_id: str | None = None,
        document_type: DocumentType = DocumentType.ARTICLE,
    ) -> CanonicalDocument:
        canonical_url = normalize_url(canonical_hint, base_url=final_url) if canonical_hint else normalize_url(final_url)
        domain = extract_domain(canonical_url)

        # Infer language only when publisher metadata did not provide it.
        if not metadata.language and extracted.full_text:
            detected = self._language_detector.detect(extracted.full_text)
            if detected:
                metadata.language = detected
                metadata.field_sources["language"] = ProvenanceSource.INFERRED

        raw_sha256 = compute_sha256_bytes(raw_bytes)
        content_sha256 = compute_content_sha256(extracted.full_text)
        now = datetime.now(timezone.utc)

        return CanonicalDocument(
            document_id=document_id or str(uuid.uuid4()),
            document_type=document_type,
            source=SourceInfo(
                source_url=source_url,
                canonical_url=canonical_url,
                domain=domain,
                publisher=publisher,
                retrieved_at=now,
            ),
            metadata=metadata,
            content=DocumentContent(
                full_text=extracted.full_text,
                elements=extracted.elements,
                images=extracted.images,
            ),
            extraction=ExtractionInfo(
                method=extracted.method,
                fetch_stage="playwright" if fetch_stage == "playwright" else "httpx",
                status=ExtractionStatus.PARTIAL,  # Refined by DocumentValidator
                extracted_at=now,
                raw_sha256=raw_sha256,
                content_sha256=content_sha256,
            ),
        )
