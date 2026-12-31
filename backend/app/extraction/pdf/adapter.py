"""Unified PDF extraction adapter supporting digital, scanned, and hybrid PDFs.

Both PDF URL ingestion and direct file uploads flow through this single pipeline:
validate -> open (PyMuPDF) -> per-page analyze -> native text / selective OCR ->
selective table extraction (pdfplumber) -> profile mapping -> CanonicalDocument.
"""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import unquote, urlsplit

from app.config import Settings
from app.extraction.errors import ExtractionError, ExtractionErrorCode
from app.extraction.html.extractor import ExtractedArticle, _clean_text
from app.extraction.language import LanguageDetector
from app.extraction.models import (
    CanonicalDocument,
    ContentElement,
    DocumentType,
    ElementType,
    ExtractionStatus,
    PdfProfile,
    ProvenanceSource,
)
from app.extraction.normalizer import DocumentNormalizer
from app.extraction.pdf.analyzer import PageAnalysis, analyze_page
from app.extraction.pdf.metadata import extract_pdf_metadata
from app.extraction.pdf.ocr import PdfOcrEngine
from app.extraction.pdf.parser import PdfParser
from app.extraction.pdf.table_extractor import extract_pdf_tables
from app.extraction.pdf.text_extractor import RawPdfElement, extract_page_native_text
from app.extraction.validator import DocumentValidator

logger = logging.getLogger(__name__)


def _title_from_source(source_ref: str) -> str | None:
    path = urlsplit(source_ref).path.strip("/") or source_ref.strip("/")
    if not path:
        return None
    slug = unquote(path.split("/")[-1])
    if slug.lower().endswith(".pdf"):
        slug = slug[:-4]
    cleaned = slug.replace("-", " ").replace("_", " ").strip()
    return cleaned.title() if cleaned else None


def _detect_profile(
    requested: PdfProfile,
    *,
    page_count: int,
    elements: list[RawPdfElement],
    table_count: int,
) -> DocumentType:
    if requested == PdfProfile.RESEARCH_PAPER:
        return DocumentType.RESEARCH_PAPER
    if requested == PdfProfile.ARTICLE:
        return DocumentType.PDF

    headings = {(el.text or "").rstrip(":").lower() for el in elements if el.element_type == ElementType.HEADING}
    research_markers = {"abstract", "executive summary", "methodology", "methods", "references", "appendix", "appendices"}
    if page_count >= 10 or table_count >= 2 or len(headings & research_markers) >= 2:
        return DocumentType.RESEARCH_PAPER
    return DocumentType.PDF


class PdfExtractionAdapter:
    """Extracts digital, scanned, and hybrid PDFs into a single CanonicalDocument contract."""

    document_type = DocumentType.PDF

    def __init__(
        self,
        settings: Settings,
        *,
        parser: PdfParser | None = None,
        ocr_engine: PdfOcrEngine | None = None,
        normalizer: DocumentNormalizer | None = None,
        validator: DocumentValidator | None = None,
    ) -> None:
        self._settings = settings
        self._parser = parser or PdfParser(
            max_bytes=settings.pdf_max_bytes,
            max_pages=settings.pdf_max_pages,
        )
        self._ocr = ocr_engine or PdfOcrEngine(
            dpi=settings.pdf_ocr_dpi,
            timeout_seconds=settings.pdf_ocr_timeout_seconds,
            language=settings.pdf_ocr_language,
            tesseract_cmd=settings.pdf_tesseract_cmd,
        )
        self._normalizer = normalizer or DocumentNormalizer(LanguageDetector(settings.language_detector))
        self._validator = validator or DocumentValidator(settings)

    def extract_from_bytes(
        self,
        *,
        source_url: str,
        raw_bytes: bytes,
        profile: PdfProfile = PdfProfile.AUTO,
        enable_ocr: bool | None = None,
        extract_tables: bool | None = None,
        filename: str | None = None,
    ) -> CanonicalDocument:
        use_ocr = self._settings.pdf_ocr_enabled if enable_ocr is None else bool(enable_ocr)
        use_tables = self._settings.pdf_table_extraction_enabled if extract_tables is None else bool(extract_tables)

        warnings: list[str] = []
        page_reports: list[dict[str, Any]] = []
        all_raw_elements: list[RawPdfElement] = []
        ocr_pages_attempted = 0
        ocr_pages_succeeded = 0
        failed_pages = 0
        native_pages = 0

        fallback_title = _title_from_source(filename or source_url)

        with self._parser.open_document(raw_bytes) as pdf_doc:
            page_count = pdf_doc.page_count
            metadata, publisher = extract_pdf_metadata(pdf_doc, fallback_title=fallback_title)

            # Collect native text + per-page analysis + selective OCR
            digital_page_numbers: list[int] = []
            for idx in range(page_count):
                page_no = idx + 1
                page = pdf_doc.load_page(idx)
                native_res = extract_page_native_text(page, page_no=page_no)
                analysis: PageAnalysis = analyze_page(
                    page_no=page_no,
                    native_text=native_res.text,
                    image_count=native_res.image_count,
                    min_page_chars=self._settings.pdf_min_page_chars,
                )

                page_method = "native_text"
                page_error: str | None = None
                page_elements: list[RawPdfElement] = native_res.elements

                if analysis.needs_ocr and use_ocr:
                    ocr_pages_attempted += 1
                    ocr_res = self._ocr.ocr_page(page, page_no=page_no)
                    if ocr_res.succeeded and len(ocr_res.text) > len(native_res.text):
                        ocr_pages_succeeded += 1
                        page_method = "ocr"
                        page_elements = [
                            RawPdfElement(
                                page_no=page_no,
                                element_type=ElementType.PARAGRAPH,
                                text=p.strip(),
                                attributes={"page_no": page_no, "source": "pdf_ocr"},
                            )
                            for p in ocr_res.text.split("\n\n")
                            if p.strip()
                        ]
                    elif ocr_res.error:
                        page_error = ocr_res.error
                        warnings.append(f"page_{page_no}_ocr: {ocr_res.error}")
                        if not native_res.text:
                            failed_pages += 1
                            page_method = "failed"
                        else:
                            page_method = "native_fallback"
                elif analysis.needs_ocr and not use_ocr:
                    page_error = "ocr_disabled"
                    warnings.append(f"page_{page_no}: needs_ocr_but_disabled")
                    if not native_res.text:
                        failed_pages += 1
                        page_method = "skipped_needs_ocr"
                else:
                    if native_res.text:
                        native_pages += 1
                        digital_page_numbers.append(page_no)
                    else:
                        page_method = "blank"

                all_raw_elements.extend(page_elements)
                page_reports.append(
                    {
                        "page_no": page_no,
                        "method": page_method,
                        "char_count": sum(len(e.text) for e in page_elements),
                        "image_count": native_res.image_count,
                        "quality_score": analysis.quality_score,
                        "needs_ocr": analysis.needs_ocr,
                        "reason": analysis.reason,
                        "error": page_error,
                    }
                )

        # Selective table extraction on digital pages (never fails the document if pdfplumber errors).
        table_elements: list[RawPdfElement] = []
        if use_tables and digital_page_numbers:
            table_elements, table_warnings = extract_pdf_tables(raw_bytes, page_numbers=digital_page_numbers)
            warnings.extend(table_warnings)

        # Merge text + table elements ordered by page_no (preserving original order within each page).
        merged: list[RawPdfElement] = sorted(
            [*all_raw_elements, *table_elements],
            key=lambda e: (e.page_no, 1 if e.element_type == ElementType.TABLE else 0),
        )

        ordered_elements: list[ContentElement] = [
            ContentElement(
                element_id=f"el-{i}",
                type=el.element_type,
                text=el.text,
                order=i,
                heading_level=el.heading_level,
                attributes=el.attributes,
            )
            for i, el in enumerate(merged, start=1)
        ]

        full_text = _clean_text("\n\n".join(el.text for el in ordered_elements if el.text))

        # Infer title from first heading if metadata lacked one.
        if not metadata.title:
            first_heading = next((el.text for el in ordered_elements if el.type == ElementType.HEADING and el.text), None)
            if first_heading:
                metadata.title = first_heading
                metadata.field_sources["title"] = ProvenanceSource.PDF_TEXT

        doc_type = _detect_profile(
            profile,
            page_count=page_count,
            elements=all_raw_elements,
            table_count=len(table_elements),
        )

        # Record structured PDF extraction report in metadata.
        pdf_meta = metadata.structured_metadata.setdefault("pdf", {})
        pdf_meta.update(
            {
                "profile": doc_type.value,
                "filename": filename,
                "page_count": page_count,
                "native_pages": native_pages,
                "ocr_pages_attempted": ocr_pages_attempted,
                "ocr_pages_succeeded": ocr_pages_succeeded,
                "failed_pages": failed_pages,
                "table_count": len(table_elements),
                "warnings": warnings,
                "pages": page_reports,
            }
        )

        method = (
            "pymupdf_hybrid"
            if (native_pages > 0 and ocr_pages_succeeded > 0)
            else ("pymupdf_ocr" if ocr_pages_succeeded > 0 else "pymupdf")
        )
        extracted = ExtractedArticle(full_text=full_text, elements=ordered_elements, method=method)

        doc = self._normalizer.normalize(
            source_url=source_url,
            final_url=source_url,
            canonical_hint=source_url,
            publisher=publisher,
            metadata=metadata,
            extracted=extracted,
            raw_bytes=raw_bytes,
            fetch_stage="httpx",
            document_type=doc_type,
        )
        doc = self._validator.validate(doc)

        # If some pages failed OCR/extraction while others succeeded, ensure status reflects PARTIAL.
        if failed_pages > 0 and doc.extraction.status == ExtractionStatus.SUCCESS:
            doc.extraction.status = ExtractionStatus.PARTIAL

        return doc
