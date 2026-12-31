"""Native PDF text and structural element extraction via PyMuPDF preserving page numbers."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from app.extraction.html.extractor import _clean_text
from app.extraction.models import ElementType

_NUMBERED_HEADING_RE = re.compile(r"^\d+(?:\.\d+){0,3}\s+[A-Z]")
_SECTION_KEYWORDS: frozenset[str] = frozenset(
    {
        "abstract",
        "executive summary",
        "introduction",
        "background",
        "methodology",
        "methods",
        "results",
        "discussion",
        "conclusion",
        "conclusions",
        "references",
        "bibliography",
        "appendix",
        "appendices",
    }
)


@dataclass(slots=True)
class RawPdfElement:
    """Intermediate element extracted from a specific PDF page before global ordering."""

    page_no: int
    element_type: ElementType
    text: str
    heading_level: int | None = None
    attributes: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class PageTextResult:
    """Native text and structural elements extracted from one PDF page."""

    page_no: int
    text: str
    elements: list[RawPdfElement] = field(default_factory=list)
    image_count: int = 0
    avg_font_size: float = 0.0


def _classify_block_heading(text: str, max_font: float, avg_font: float) -> int | None:
    """Heuristic detecting headings via font size ratio or common scholarly section labels."""
    stripped = text.strip()
    if not stripped or len(stripped) > 160 or "\n" in stripped and len(stripped.splitlines()) > 2:
        return None
    lower = stripped.rstrip(":").lower()
    if lower in _SECTION_KEYWORDS:
        return 2
    if avg_font > 0 and max_font >= avg_font * 1.45 and len(stripped) <= 120:
        return 1
    if avg_font > 0 and max_font >= avg_font * 1.2 and len(stripped) <= 120:
        return 2
    if _NUMBERED_HEADING_RE.match(stripped) and len(stripped) <= 100 and not stripped.endswith("."):
        depth = stripped.split(" ", 1)[0].count(".") + 2
        return max(1, min(6, depth))
    return None


def extract_page_native_text(page: Any, *, page_no: int) -> PageTextResult:
    """Extract native text and ordered paragraph/heading blocks from a PyMuPDF page."""
    image_count = len(page.get_images(full=False))
    page_dict = page.get_text("dict") or {}
    blocks = page_dict.get("blocks") or []

    # Compute average font size across text spans on this page.
    font_sizes: list[float] = []
    for block in blocks:
        if block.get("type") != 0:
            continue
        for line in block.get("lines") or []:
            for span in line.get("spans") or []:
                txt = str(span.get("text") or "").strip()
                sz = float(span.get("size") or 0.0)
                if txt and sz > 0:
                    font_sizes.append(sz)
    avg_font = round(sum(font_sizes) / len(font_sizes), 2) if font_sizes else 0.0

    elements: list[RawPdfElement] = []
    text_parts: list[str] = []

    for block in blocks:
        if block.get("type") != 0:
            continue
        line_texts: list[str] = []
        max_font = 0.0
        for line in block.get("lines") or []:
            spans_text = "".join(str(s.get("text") or "") for s in (line.get("spans") or []))
            if spans_text.strip():
                line_texts.append(spans_text.strip())
            for s in line.get("spans") or []:
                sz = float(s.get("size") or 0.0)
                if sz > max_font:
                    max_font = sz

        block_text = _clean_text(" ".join(line_texts))
        if not block_text:
            continue

        text_parts.append(block_text)
        heading_level = _classify_block_heading(block_text, max_font, avg_font)
        if heading_level is not None:
            elements.append(
                RawPdfElement(
                    page_no=page_no,
                    element_type=ElementType.HEADING,
                    text=block_text,
                    heading_level=heading_level,
                    attributes={"page_no": page_no, "source": "pdf_text"},
                )
            )
        else:
            elements.append(
                RawPdfElement(
                    page_no=page_no,
                    element_type=ElementType.PARAGRAPH,
                    text=block_text,
                    attributes={"page_no": page_no, "source": "pdf_text"},
                )
            )

    full_page_text = _clean_text("\n\n".join(text_parts))
    return PageTextResult(
        page_no=page_no,
        text=full_page_text,
        elements=elements,
        image_count=image_count,
        avg_font_size=avg_font,
    )
