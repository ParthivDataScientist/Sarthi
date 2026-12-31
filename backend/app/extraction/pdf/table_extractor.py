"""Selective PDF table extraction using pdfplumber.

Failures are captured as warnings so primary text extraction still succeeds.
"""

from __future__ import annotations

import io
import logging
from typing import Any

from app.extraction.html.extractor import _clean_text
from app.extraction.models import ElementType
from app.extraction.pdf.text_extractor import RawPdfElement

logger = logging.getLogger(__name__)


def extract_pdf_tables(
    raw_bytes: bytes,
    *,
    page_numbers: list[int] | None = None,
) -> tuple[list[RawPdfElement], list[str]]:
    """Extract structured tables from selected (1-indexed) PDF pages.

    Returns (table_elements, warnings). Never raises for table-level failures.
    """
    warnings: list[str] = []
    elements: list[RawPdfElement] = []

    try:
        import pdfplumber
    except ImportError:
        return [], ["pdfplumber_unavailable"]

    target_set = set(page_numbers) if page_numbers is not None else None
    try:
        with pdfplumber.open(io.BytesIO(raw_bytes)) as pdf:
            for idx, page in enumerate(pdf.pages, start=1):
                if target_set is not None and idx not in target_set:
                    continue
                try:
                    tables = page.extract_tables() or []
                except Exception as exc:
                    warnings.append(f"table_extraction_failed_page_{idx}: {exc}")
                    continue

                for t_idx, table in enumerate(tables, start=1):
                    if not table:
                        continue
                    rows: list[str] = []
                    for row in table:
                        if not row:
                            continue
                        cells = [_clean_text(str(cell or "")) for cell in row]
                        if any(cells):
                            rows.append(" | ".join(cells))
                    table_text = "\n".join(rows).strip()
                    if table_text:
                        elements.append(
                            RawPdfElement(
                                page_no=idx,
                                element_type=ElementType.TABLE,
                                text=table_text,
                                attributes={
                                    "page_no": idx,
                                    "table_index": t_idx,
                                    "row_count": len(rows),
                                    "source": "pdfplumber",
                                },
                            )
                        )
    except Exception as exc:
        logger.warning("pdfplumber failed to inspect PDF tables", extra={"error": str(exc)})
        warnings.append(f"table_extraction_failed: {exc}")

    return elements, warnings
