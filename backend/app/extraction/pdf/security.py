"""PDF security guards and HTTP fetcher reusing ArticleFetcher SSRF/redirect/retry protections."""

from __future__ import annotations

import httpx

from app.config import Settings
from app.extraction.errors import ExtractionError, ExtractionErrorCode
from app.extraction.fetcher import ArticleFetcher

PDF_MAGIC_HEADER = b"%PDF-"

ALLOWED_PDF_CONTENT_TYPES: tuple[str, ...] = (
    "application/pdf",
    "application/x-pdf",
    "application/octet-stream",
)

DEFAULT_PDF_ACCEPT_HEADER = "application/pdf,application/x-pdf;q=0.9,*/*;q=0.1"


def validate_pdf_bytes(raw_bytes: bytes, *, max_bytes: int) -> None:
    """Validate non-empty size limit and %PDF- magic signature."""
    if not raw_bytes:
        raise ExtractionError(
            ExtractionErrorCode.PARSING_ERROR,
            "Received empty PDF payload.",
            retryable=False,
            details={"reason": "empty_pdf"},
        )

    if len(raw_bytes) > max_bytes:
        raise ExtractionError(
            ExtractionErrorCode.PARSING_ERROR,
            f"PDF payload ({len(raw_bytes)} bytes) exceeds maximum allowed size ({max_bytes} bytes).",
            retryable=False,
            details={"reason": "oversized_pdf", "size_bytes": len(raw_bytes), "max_bytes": max_bytes},
        )

    # PDF spec allows %PDF- anywhere within the first 1024 bytes.
    header_window = raw_bytes[:1024]
    if PDF_MAGIC_HEADER not in header_window:
        raise ExtractionError(
            ExtractionErrorCode.PARSING_ERROR,
            "Invalid PDF signature: missing '%PDF-' header.",
            retryable=False,
            details={"reason": "invalid_pdf_signature"},
        )


class PdfFetcher(ArticleFetcher):
    """Fetches PDF files safely with SSRF checks, redirect validation, retries, and PDF size limits."""

    def __init__(self, settings: Settings, *, client: httpx.AsyncClient | None = None) -> None:
        # Override max_response_bytes using pdf_max_bytes without mutating caller's Settings object.
        pdf_settings = settings.model_copy(update={"http_max_response_bytes": settings.pdf_max_bytes})
        super().__init__(
            pdf_settings,
            client=client,
            allowed_content_types=ALLOWED_PDF_CONTENT_TYPES,
            accept_header=DEFAULT_PDF_ACCEPT_HEADER,
            default_content_type="application/pdf",
        )

    def _validate_content_type(self, content_type_header: str) -> str:
        media_type = content_type_header.split(";", 1)[0].strip().lower()
        if media_type and media_type not in ALLOWED_PDF_CONTENT_TYPES:
            raise ExtractionError(
                ExtractionErrorCode.UNSUPPORTED_CONTENT_TYPE,
                f"Unsupported content type '{media_type}'. Expected PDF.",
                retryable=False,
                details={"content_type": media_type},
            )
        return media_type or "application/pdf"
