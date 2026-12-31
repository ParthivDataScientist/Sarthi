"""Validation engine and transparent, rule-based quality assessment."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.config import Settings
from app.extraction.models import (
    CanonicalDocument,
    DocumentType,
    ExtractionStatus,
    QualityBreakdown,
)


class DocumentValidator:
    """Validates canonical documents and assigns status + transparent quality breakdown.

    Quality score weights (sum = 1.00):
      - title_score:       0.20 (1.0 if non-empty title present)
      - body_length_score: 0.45 (linearly scaled up to 1500 chars)
      - structure_score:   0.15 (paragraphs, headings, element diversity)
      - metadata_score:    0.20 (0.05 each for author, published_at, description, language)
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def validate(self, doc: CanonicalDocument) -> CanonicalDocument:
        if doc.document_type == DocumentType.RSS_ITEM:
            return self.validate_rss_item(doc)

        issues: list[str] = []

        # URL check
        if not doc.source.canonical_url.startswith(("http://", "https://")):
            issues.append("invalid_canonical_url")

        # Title check
        title_ok = bool(doc.metadata.title and len(doc.metadata.title.strip()) >= 3)
        if not title_ok:
            issues.append("missing_title")
        title_score = 0.20 if title_ok else 0.0

        # Content length check
        text = (doc.content.full_text or "").strip()
        char_count = len(text)
        word_count = len(text.split()) if text else 0
        if char_count == 0:
            issues.append("empty_content")
        elif char_count < self._settings.min_content_chars:
            issues.append("content_below_minimum")
        elif char_count < self._settings.min_full_content_chars:
            issues.append("short_content")

        body_length_score = round(min(char_count / 1500.0, 1.0) * 0.45, 4)

        # Structure check
        el_count = len(doc.content.elements)
        has_heading = any(e.type.value == "heading" for e in doc.content.elements)
        has_paragraph = any(e.type.value == "paragraph" for e in doc.content.elements)
        struct_pts = 0.0
        if el_count >= 1:
            struct_pts += 0.05
        if has_paragraph and el_count >= 3:
            struct_pts += 0.05
        if has_heading:
            struct_pts += 0.05
        structure_score = round(struct_pts, 4)
        if el_count == 0:
            issues.append("no_structured_elements")

        # Timestamp sanity checks (do not accept far-future dates)
        now = datetime.now(timezone.utc)
        max_future = now + timedelta(days=2)
        if doc.metadata.published_at and doc.metadata.published_at > max_future:
            issues.append("future_published_at")
            doc.metadata.published_at = None
        if doc.metadata.updated_at and doc.metadata.updated_at > max_future:
            issues.append("future_updated_at")
            doc.metadata.updated_at = None
        if (
            doc.metadata.published_at
            and doc.metadata.updated_at
            and doc.metadata.updated_at < doc.metadata.published_at
        ):
            issues.append("updated_before_published")

        # Metadata completeness (tracked separately from extraction success)
        meta_flags = [
            bool(doc.metadata.author),
            doc.metadata.published_at is not None,
            bool(doc.metadata.description),
            bool(doc.metadata.language),
        ]
        if not doc.metadata.author:
            issues.append("missing_author")
        if doc.metadata.published_at is None:
            issues.append("missing_published_at")
        if not doc.metadata.description:
            issues.append("missing_description")
        if not doc.metadata.language:
            issues.append("missing_language")

        metadata_completeness = round(sum(meta_flags) / len(meta_flags), 4)
        metadata_score = round(metadata_completeness * 0.20, 4)

        total = round(min(title_score + body_length_score + structure_score + metadata_score, 1.0), 4)

        # Assign status based on extraction success vs metadata completeness.
        if char_count == 0 or char_count < self._settings.min_content_chars:
            status = ExtractionStatus.FAILED
        elif not title_ok:
            status = ExtractionStatus.REQUIRES_REVIEW
        elif char_count < self._settings.min_full_content_chars or metadata_completeness < 0.5:
            status = ExtractionStatus.PARTIAL
        else:
            status = ExtractionStatus.SUCCESS

        doc.extraction.status = status
        doc.extraction.quality_score = total
        doc.extraction.quality = QualityBreakdown(
            total=total,
            title_score=title_score,
            body_length_score=body_length_score,
            structure_score=structure_score,
            metadata_score=metadata_score,
            char_count=char_count,
            word_count=word_count,
            metadata_completeness=metadata_completeness,
            issues=issues,
        )
        return doc

    def validate_rss_item(self, doc: CanonicalDocument) -> CanonicalDocument:
        """Validate RSS/Atom feed items without applying full-article length thresholds.

        Short RSS descriptions are valuable intelligence signals and must be preserved.
        """
        issues: list[str] = []

        url_ok = doc.source.canonical_url.startswith(("http://", "https://"))
        if not url_ok:
            issues.append("invalid_canonical_url")

        title_ok = bool(doc.metadata.title and len(doc.metadata.title.strip()) >= 3)
        if not title_ok:
            issues.append("missing_title")
        title_score = 0.20 if title_ok else 0.0

        text = (doc.content.full_text or "").strip()
        desc = (doc.metadata.description or "").strip()
        char_count = len(text)
        word_count = len(text.split()) if text else 0
        has_meaningful_text = char_count > 0 or len(desc) > 0
        if char_count == 0:
            issues.append("empty_content")

        # Scale gently for RSS summaries while rewarding full content:encoded bodies.
        body_length_score = round(min(char_count / 600.0, 1.0) * 0.45, 4)

        el_count = len(doc.content.elements)
        structure_score = 0.15 if el_count >= 3 else (0.10 if el_count >= 1 else 0.0)
        if el_count == 0:
            issues.append("no_structured_elements")

        # Timestamp sanity checks
        now = datetime.now(timezone.utc)
        max_future = now + timedelta(days=2)
        if doc.metadata.published_at and doc.metadata.published_at > max_future:
            issues.append("future_published_at")
            doc.metadata.published_at = None
        if doc.metadata.updated_at and doc.metadata.updated_at > max_future:
            issues.append("future_updated_at")
            doc.metadata.updated_at = None

        meta_flags = [
            bool(doc.metadata.author),
            doc.metadata.published_at is not None,
            bool(doc.metadata.description),
            bool(doc.metadata.language),
        ]
        if not doc.metadata.author:
            issues.append("missing_author")
        if doc.metadata.published_at is None:
            issues.append("missing_published_at")
        if not doc.metadata.description:
            issues.append("missing_description")
        if not doc.metadata.language:
            issues.append("missing_language")

        metadata_completeness = round(sum(meta_flags) / len(meta_flags), 4)
        metadata_score = round(metadata_completeness * 0.20, 4)
        total = round(min(title_score + body_length_score + structure_score + metadata_score, 1.0), 4)

        # RSS validation decision: preserve short signals!
        if not title_ok and not has_meaningful_text and not url_ok:
            status = ExtractionStatus.FAILED
        elif not title_ok and not has_meaningful_text:
            status = ExtractionStatus.FAILED
        elif char_count == 0:
            # Title + link present, but no body/description -> preserve as PARTIAL signal.
            status = ExtractionStatus.PARTIAL
        elif char_count < self._settings.min_full_content_chars or not title_ok:
            # Short RSS descriptions are valid signals, marked PARTIAL (never FAILED).
            status = ExtractionStatus.PARTIAL
        else:
            status = ExtractionStatus.SUCCESS

        doc.extraction.status = status
        doc.extraction.quality_score = total
        doc.extraction.quality = QualityBreakdown(
            total=total,
            title_score=title_score,
            body_length_score=body_length_score,
            structure_score=structure_score,
            metadata_score=metadata_score,
            char_count=char_count,
            word_count=word_count,
            metadata_completeness=metadata_completeness,
            issues=issues,
        )
        return doc
