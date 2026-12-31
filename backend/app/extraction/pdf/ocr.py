"""Selective Tesseract OCR engine for scanned or low-text PDF pages."""

from __future__ import annotations

import io
import logging
import shutil
from dataclasses import dataclass
from typing import Any

from app.extraction.html.extractor import _clean_text

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class OcrPageResult:
    """Result of running selective OCR on a single PDF page."""

    page_no: int
    text: str
    confidence: float | None = None
    succeeded: bool = False
    error: str | None = None


class PdfOcrEngine:
    """Runs Tesseract OCR on rendered page pixmaps with strict timeout and graceful degradation."""

    def __init__(
        self,
        *,
        dpi: int = 200,
        timeout_seconds: int = 30,
        language: str = "eng",
        tesseract_cmd: str | None = None,
    ) -> None:
        self._dpi = dpi
        self._timeout_seconds = timeout_seconds
        self._language = language
        self._tesseract_cmd = tesseract_cmd

    def is_available(self) -> bool:
        try:
            import pytesseract  # noqa: F401
            from PIL import Image  # noqa: F401
        except ImportError:
            return False
        cmd = self._tesseract_cmd or shutil.which("tesseract")
        return bool(cmd)

    def ocr_page(self, page: Any, *, page_no: int) -> OcrPageResult:
        """Render a single PyMuPDF page to PNG in memory and run Tesseract OCR with timeout."""
        try:
            import pytesseract
            from PIL import Image
        except ImportError as exc:
            return OcrPageResult(
                page_no=page_no,
                text="",
                succeeded=False,
                error=f"OCR dependencies unavailable: {exc}",
            )

        cmd = self._tesseract_cmd or shutil.which("tesseract")
        if not cmd:
            return OcrPageResult(
                page_no=page_no,
                text="",
                succeeded=False,
                error="Tesseract binary is not installed or not on PATH.",
            )

        pytesseract.pytesseract.tesseract_cmd = cmd
        try:
            pixmap = page.get_pixmap(dpi=self._dpi, colorspace="gray")
            img_bytes = pixmap.tobytes("png")
            with Image.open(io.BytesIO(img_bytes)) as img:
                raw_text = pytesseract.image_to_string(
                    img,
                    lang=self._language,
                    timeout=self._timeout_seconds,
                )
            cleaned = _clean_text(raw_text)
            if not cleaned:
                return OcrPageResult(page_no=page_no, text="", succeeded=False, error="ocr_empty_output")
            return OcrPageResult(page_no=page_no, text=cleaned, succeeded=True)
        except RuntimeError as exc:
            # pytesseract raises RuntimeError on timeout
            return OcrPageResult(page_no=page_no, text="", succeeded=False, error=f"ocr_timeout_or_runtime: {exc}")
        except Exception as exc:
            logger.warning("PDF OCR failed for page", extra={"page_no": page_no, "error": str(exc)})
            return OcrPageResult(page_no=page_no, text="", succeeded=False, error=str(exc))
