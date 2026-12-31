"""PDF extraction engine for SAARTHI Unified Extraction Engine."""

from app.extraction.pdf.adapter import PdfExtractionAdapter
from app.extraction.pdf.analyzer import PageAnalysis, analyze_page
from app.extraction.pdf.metadata import extract_pdf_metadata, parse_pdf_date
from app.extraction.pdf.ocr import OcrPageResult, PdfOcrEngine
from app.extraction.pdf.parser import PdfParser
from app.extraction.pdf.security import ALLOWED_PDF_CONTENT_TYPES, PdfFetcher, validate_pdf_bytes
from app.extraction.pdf.table_extractor import extract_pdf_tables
from app.extraction.pdf.text_extractor import PageTextResult, extract_page_native_text

__all__ = [
    "ALLOWED_PDF_CONTENT_TYPES",
    "OcrPageResult",
    "PageAnalysis",
    "PageTextResult",
    "PdfExtractionAdapter",
    "PdfFetcher",
    "PdfOcrEngine",
    "PdfParser",
    "analyze_page",
    "extract_page_native_text",
    "extract_pdf_metadata",
    "extract_pdf_tables",
    "parse_pdf_date",
    "validate_pdf_bytes",
]
