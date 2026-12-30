"""HTML parser helper using BeautifulSoup + lxml."""

from __future__ import annotations

from dataclasses import dataclass

from bs4 import BeautifulSoup

from app.extraction.errors import ExtractionError, ExtractionErrorCode

NOISE_TAGS: tuple[str, ...] = ("script", "style", "noscript", "svg", "iframe", "form")


@dataclass(slots=True)
class ParsedHtml:
    """Parsed HTML document retaining raw soup (for metadata) and cleaned soup (for content)."""

    raw_html: str
    raw_soup: BeautifulSoup
    clean_soup: BeautifulSoup
    canonical_link: str | None
    html_lang: str | None
    needs_js_rendering: bool


class ArticleParser:
    """Parses raw HTML into BeautifulSoup trees and detects likely JS-rendered shells."""

    def parse(self, html: str) -> ParsedHtml:
        if not html or not html.strip():
            raise ExtractionError(
                ExtractionErrorCode.PARSING_ERROR,
                "Received empty HTML response.",
                retryable=False,
            )

        try:
            raw_soup = BeautifulSoup(html, "lxml")
            clean_soup = BeautifulSoup(html, "lxml")
        except Exception as exc:
            raise ExtractionError(
                ExtractionErrorCode.PARSING_ERROR,
                f"Failed to parse HTML: {exc}",
                retryable=False,
            ) from exc

        for tag in clean_soup.find_all(NOISE_TAGS):
            tag.decompose()

        canonical_tag = raw_soup.find("link", rel=lambda v: v and "canonical" in (v if isinstance(v, list) else [v]))
        canonical_link = canonical_tag.get("href").strip() if canonical_tag and canonical_tag.get("href") else None

        html_tag = raw_soup.find("html")
        html_lang = html_tag.get("lang").strip() if html_tag and html_tag.get("lang") else None

        needs_js = self._detect_js_shell(raw_soup, clean_soup)
        return ParsedHtml(
            raw_html=html,
            raw_soup=raw_soup,
            clean_soup=clean_soup,
            canonical_link=canonical_link,
            html_lang=html_lang,
            needs_js_rendering=needs_js,
        )

    @staticmethod
    def _detect_js_shell(raw_soup: BeautifulSoup, clean_soup: BeautifulSoup) -> bool:
        """Heuristic indicating whether a page is likely an unrendered SPA shell."""
        body_text = clean_soup.body.get_text(" ", strip=True) if clean_soup.body else ""
        if len(body_text) >= 250:
            return False
        script_count = len(raw_soup.find_all("script"))
        has_root = bool(raw_soup.find(id=lambda i: i in ("root", "app", "__next", "__nuxt")))
        return script_count >= 3 and (has_root or len(body_text) < 120)
