"""PDF metadata extraction with strict provenance tracking."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from app.extraction.html.metadata import _as_author_list, _as_tag_list
from app.extraction.models import ArticleMetadata, ProvenanceSource

_PDF_DATE_RE = re.compile(
    r"^(?:D:)?(\d{4})(\d{2})?(\d{2})?(\d{2})?(\d{2})?(\d{2})?(Z|[+-]\d{2}'?\d{2}'?)?$"
)


def parse_pdf_date(raw: str | None) -> datetime | None:
    """Parse PDF date strings such as 'D:20261201103000Z' or 'D:20261201103000+05'30'' into UTC."""
    if not raw or not isinstance(raw, str):
        return None
    text = raw.strip()
    m = _PDF_DATE_RE.match(text)
    if not m:
        return None
    year = int(m.group(1))
    month = int(m.group(2) or 1)
    day = int(m.group(3) or 1)
    hour = int(m.group(4) or 0)
    minute = int(m.group(5) or 0)
    second = int(m.group(6) or 0)
    tz_raw = m.group(7)

    tz = timezone.utc
    if tz_raw and tz_raw != "Z":
        sign = 1 if tz_raw[0] == "+" else -1
        digits = tz_raw[1:].replace("'", "")
        if len(digits) >= 2:
            tz_h = int(digits[:2])
            tz_m = int(digits[2:4]) if len(digits) >= 4 else 0
            tz = timezone(timedelta(hours=sign * tz_h, minutes=sign * tz_m))

    try:
        return datetime(year, month, day, hour, minute, second, tzinfo=tz).astimezone(timezone.utc)
    except ValueError:
        return None


def extract_pdf_metadata(
    doc: Any,
    *,
    fallback_title: str | None = None,
) -> tuple[ArticleMetadata, str | None]:
    """Extract metadata and publisher hint from PyMuPDF doc.metadata without fabricating fields."""
    raw = doc.metadata or {}
    field_sources: dict[str, ProvenanceSource] = {}

    title = (str(raw.get("title") or "").strip()) or None
    if title:
        field_sources["title"] = ProvenanceSource.PDF_METADATA
    elif fallback_title:
        title = fallback_title.strip() or None
        if title:
            field_sources["title"] = ProvenanceSource.INFERRED

    description = (str(raw.get("subject") or "").strip()) or None
    if description:
        field_sources["description"] = ProvenanceSource.PDF_METADATA

    raw_author = str(raw.get("author") or "").strip()
    authors = _as_author_list(raw_author) if raw_author else []
    if authors:
        field_sources["author"] = ProvenanceSource.PDF_METADATA

    raw_keywords = str(raw.get("keywords") or "").strip()
    tags = _as_tag_list(raw_keywords) if raw_keywords else []
    if tags:
        field_sources["tags"] = ProvenanceSource.PDF_METADATA

    published_at = parse_pdf_date(raw.get("creationDate"))
    if published_at is not None:
        field_sources["published_at"] = ProvenanceSource.PDF_METADATA

    updated_at = parse_pdf_date(raw.get("modDate"))
    if updated_at is not None:
        field_sources["updated_at"] = ProvenanceSource.PDF_METADATA

    creator = (str(raw.get("creator") or "").strip()) or None
    producer = (str(raw.get("producer") or "").strip()) or None
    publisher = creator or producer or None

    pdf_meta: dict[str, Any] = {
        "page_count": doc.page_count,
        "format": raw.get("format"),
        "creator": creator,
        "producer": producer,
        "encrypted": bool(getattr(doc, "is_encrypted", False)),
    }

    metadata = ArticleMetadata(
        title=title,
        description=description,
        author=authors,
        published_at=published_at,
        updated_at=updated_at,
        tags=tags,
        field_sources=field_sources,
        structured_metadata={"pdf": pdf_meta},
    )
    return metadata, publisher
