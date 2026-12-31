"""PyMuPDF document loader with encryption, corruption, and page-count safety guards."""

from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

from app.extraction.errors import ExtractionError, ExtractionErrorCode
from app.extraction.pdf.security import validate_pdf_bytes


class PdfParser:
    """Safely opens and closes PDF documents via PyMuPDF (fitz)."""

    def __init__(self, *, max_bytes: int = 25 * 1024 * 1024, max_pages: int = 300) -> None:
        self._max_bytes = max_bytes
        self._max_pages = max_pages

    @contextmanager
    def open_document(self, raw_bytes: bytes) -> Iterator:
        validate_pdf_bytes(raw_bytes, max_bytes=self._max_bytes)

        try:
            import fitz  # PyMuPDF
        except ImportError as exc:
            raise ExtractionError(
                ExtractionErrorCode.EXTRACTION_FAILED,
                "PyMuPDF (pymupdf) is not installed.",
                retryable=False,
            ) from exc

        try:
            doc = fitz.open(stream=raw_bytes, filetype="pdf")
        except Exception as exc:
            raise ExtractionError(
                ExtractionErrorCode.PARSING_ERROR,
                f"Corrupted or unreadable PDF: {exc}",
                retryable=False,
                details={"reason": "corrupted_pdf"},
            ) from exc

        try:
            if doc.is_encrypted:
                # Attempt empty-password unlock (many public PDFs set permissions with no user password).
                unlocked = False
                try:
                    unlocked = bool(doc.authenticate(""))
                except Exception:
                    unlocked = False
                if not unlocked:
                    raise ExtractionError(
                        ExtractionErrorCode.PARSING_ERROR,
                        "Encrypted password-protected PDF is not supported.",
                        retryable=False,
                        details={"reason": "encrypted_pdf"},
                    )

            page_count = doc.page_count
            if page_count <= 0:
                raise ExtractionError(
                    ExtractionErrorCode.PARSING_ERROR,
                    "PDF contains zero pages.",
                    retryable=False,
                    details={"reason": "empty_pdf_pages"},
                )
            if page_count > self._max_pages:
                raise ExtractionError(
                    ExtractionErrorCode.PARSING_ERROR,
                    f"PDF page count ({page_count}) exceeds maximum allowed limit ({self._max_pages}).",
                    retryable=False,
                    details={"reason": "max_pages_exceeded", "page_count": page_count, "max_pages": self._max_pages},
                )

            yield doc
        finally:
            doc.close()
