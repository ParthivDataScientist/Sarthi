"""Article extraction adapter implementing ExtractionAdapter."""

from __future__ import annotations

import logging
from typing import Any

from app.config import Settings
from app.extraction.base import ExtractionAdapter
from app.extraction.errors import ExtractionError
from app.extraction.html.extractor import ArticleExtractor
from app.extraction.fetcher import ArticleFetcher, FetchResult
from app.extraction.language import LanguageDetector
from app.extraction.html.metadata import MetadataExtractor
from app.extraction.models import CanonicalDocument, DocumentType
from app.extraction.normalizer import DocumentNormalizer
from app.extraction.html.parser import ArticleParser
from app.extraction.validator import DocumentValidator
from app.observability import ExtractionMetrics

logger = logging.getLogger(__name__)


class ArticleExtractionAdapter(ExtractionAdapter):
    """End-to-end article adapter: fetch -> parse -> extract -> metadata -> normalize -> validate."""

    document_type = DocumentType.ARTICLE

    def __init__(
        self,
        settings: Settings,
        fetcher: ArticleFetcher,
        metrics: ExtractionMetrics | None = None,
    ) -> None:
        self._settings = settings
        self._fetcher = fetcher
        self._parser = ArticleParser()
        self._extractor = ArticleExtractor()
        self._metadata = MetadataExtractor()
        self._normalizer = DocumentNormalizer(LanguageDetector(settings.language_detector))
        self._validator = DocumentValidator(settings)
        self._metrics = metrics

    async def extract(
        self,
        source_url: str,
        *,
        options: dict[str, Any] | None = None,
    ) -> CanonicalDocument:
        doc, _raw_bytes = await self.extract_with_raw(source_url, options=options)
        return doc

    async def extract_with_raw(
        self,
        source_url: str,
        *,
        options: dict[str, Any] | None = None,
    ) -> tuple[CanonicalDocument, bytes]:
        opts = options or {}
        allow_pw = bool(opts.get("allow_playwright_fallback", self._settings.playwright_enabled))

        # Stage 1: HTTPX fetch
        fetch_result = await self._fetcher.fetch_httpx(source_url)
        if self._metrics:
            self._metrics.record_http_fetch(fetch_result.duration_ms)

        parsed, doc = self._process_fetch_result(source_url, fetch_result)

        # Stage 2: Optional Playwright fallback when JS shell or insufficient text detected
        should_fallback = allow_pw and self._settings.playwright_enabled and (
            parsed.needs_js_rendering
            or len(doc.content.full_text) < self._settings.playwright_min_text_chars
        )
        if should_fallback:
            logger.info(
                "Activating Playwright fallback",
                extra={"url": source_url, "fetch_stage": "playwright"},
            )
            if self._metrics:
                self._metrics.record_playwright_fallback()
            try:
                pw_result = await self._fetcher.fetch_playwright(source_url)
                pw_parsed, pw_doc = self._process_fetch_result(source_url, pw_result)
                # Keep whichever result extracted more substantive article text
                if len(pw_doc.content.full_text) > len(doc.content.full_text):
                    fetch_result = pw_result
                    doc = pw_doc
            except ExtractionError as exc:
                # Preserve Stage 1 result if fallback fails (record error in logs only)
                logger.warning(
                    "Playwright fallback failed; keeping HTTPX result",
                    extra={"url": source_url, "error_code": exc.code.value},
                )

        return doc, fetch_result.raw_bytes

    def _process_fetch_result(self, source_url: str, fetch_result: FetchResult):
        parsed = self._parser.parse(fetch_result.html)
        extracted = self._extractor.extract(parsed.raw_html, parsed.clean_soup, fetch_result.final_url)
        metadata, publisher, canonical_from_meta = self._metadata.extract(
            parsed.raw_html,
            parsed.raw_soup,
            fetch_result.final_url,
            trafilatura_meta=extracted.trafilatura_meta,
        )
        canonical_hint = parsed.canonical_link or canonical_from_meta
        doc = self._normalizer.normalize(
            source_url=source_url,
            final_url=fetch_result.final_url,
            canonical_hint=canonical_hint,
            publisher=publisher,
            metadata=metadata,
            extracted=extracted,
            raw_bytes=fetch_result.raw_bytes,
            fetch_stage=fetch_result.fetch_stage,
        )
        doc = self._validator.validate(doc)
        return parsed, doc
