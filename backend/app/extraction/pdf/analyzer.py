"""Per-page PDF quality analyzer deciding whether selective OCR is required."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(slots=True)
class PageAnalysis:
    """Analysis result for a single PDF page (1-indexed)."""

    page_no: int
    char_count: int
    word_count: int
    image_count: int
    alpha_ratio: float
    has_text_layer: bool
    needs_ocr: bool
    reason: str
    quality_score: float


def analyze_page(
    *,
    page_no: int,
    native_text: str,
    image_count: int,
    min_page_chars: int = 40,
) -> PageAnalysis:
    """Evaluate native text quality independently to avoid unnecessary OCR on digital pages."""
    cleaned = (native_text or "").strip()
    char_count = len(cleaned)
    words = cleaned.split() if cleaned else []
    word_count = len(words)

    if char_count == 0:
        alpha_ratio = 0.0
    else:
        alpha_chars = sum(1 for c in cleaned if c.isalpha())
        alpha_ratio = round(alpha_chars / char_count, 4)

    has_text_layer = char_count > 0

    # Decide whether OCR is required:
    # 1. No text at all, or very short text combined with images -> likely scanned.
    # 2. Text exists but contains mostly garbled/replacement glyphs (low alphabetic ratio) -> OCR fallback.
    if char_count == 0 and image_count > 0:
        needs_ocr = True
        reason = "no_text_with_images"
        quality_score = 0.0
    elif char_count < min_page_chars and image_count > 0:
        needs_ocr = True
        reason = "low_text_with_images"
        quality_score = round(min(char_count / max(min_page_chars, 1), 1.0) * 0.4, 4)
    elif char_count >= min_page_chars and alpha_ratio < 0.25 and image_count > 0:
        needs_ocr = True
        reason = "low_alpha_ratio_possible_garbled_layer"
        quality_score = round(alpha_ratio, 4)
    elif char_count == 0:
        needs_ocr = False
        reason = "blank_page"
        quality_score = 0.0
    else:
        needs_ocr = False
        reason = "native_text_sufficient"
        quality_score = round(min(0.6 + min(char_count / 1000.0, 0.4), 1.0), 4)

    return PageAnalysis(
        page_no=page_no,
        char_count=char_count,
        word_count=word_count,
        image_count=image_count,
        alpha_ratio=alpha_ratio,
        has_text_layer=has_text_layer,
        needs_ocr=needs_ocr,
        reason=reason,
        quality_score=quality_score,
    )
