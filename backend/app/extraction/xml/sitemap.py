"""Sitemap XML URL discovery helper.

A sitemap is a URL discovery resource, NOT a document/article.
This module extracts URLs and child sitemap references without creating CanonicalDocuments.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from lxml import etree

from app.config import Settings
from app.extraction.errors import ExtractionError, ExtractionErrorCode
from app.extraction.xml.adapters.rss import parse_rss_datetime
from app.extraction.xml.detector import XmlFormat, detect_xml_format
from app.extraction.xml.parser import ParsedXml, XmlParser
from app.extraction.xml.security import XmlFetcher, local_name


@dataclass(slots=True)
class SitemapUrlEntry:
    """Single URL entry extracted from a sitemap <urlset>."""

    loc: str
    lastmod: datetime | None = None
    changefreq: str | None = None
    priority: float | None = None


@dataclass(slots=True)
class SitemapDiscoveryResult:
    """Result of parsing a sitemap or sitemap index XML file."""

    source_url: str
    is_index: bool
    urls: list[SitemapUrlEntry] = field(default_factory=list)
    child_sitemaps: list[SitemapUrlEntry] = field(default_factory=list)
    raw_bytes: bytes = b""


def _child_text(node: etree._Element, target_local: str) -> str | None:
    target = target_local.lower()
    for child in node:
        if isinstance(child.tag, str) and local_name(child.tag).lower() == target:
            text = "".join(child.itertext()).strip()
            if text:
                return text
    return None


def _is_http_url(value: str | None) -> bool:
    return bool(value and value.strip().lower().startswith(("http://", "https://")))


class SitemapDiscoverer:
    """Extracts URL discovery entries from XML sitemaps and sitemap indexes."""

    def __init__(
        self,
        settings: Settings,
        *,
        fetcher: XmlFetcher | None = None,
        xml_parser: XmlParser | None = None,
    ) -> None:
        self._settings = settings
        self._fetcher = fetcher
        self._xml_parser = xml_parser or XmlParser.from_settings(settings)

    async def discover(self, sitemap_url: str) -> SitemapDiscoveryResult:
        if self._fetcher is None:
            raise ExtractionError(
                ExtractionErrorCode.EXTRACTION_FAILED,
                "XmlFetcher is required to fetch sitemap URLs.",
                retryable=False,
            )
        fetch_result = await self._fetcher.fetch_httpx(sitemap_url)
        return self.discover_from_bytes(
            source_url=fetch_result.final_url,
            raw_bytes=fetch_result.raw_bytes,
            content_type=fetch_result.content_type,
        )

    def discover_from_bytes(
        self,
        *,
        source_url: str,
        raw_bytes: bytes,
        content_type: str | None = None,
    ) -> SitemapDiscoveryResult:
        parsed = self._xml_parser.parse(raw_bytes)
        return self.discover_from_parsed(source_url=source_url, parsed=parsed, content_type=content_type)

    def discover_from_parsed(
        self,
        *,
        source_url: str,
        parsed: ParsedXml,
        content_type: str | None = None,
    ) -> SitemapDiscoveryResult:
        detection = detect_xml_format(parsed, content_type=content_type)
        if detection.xml_format not in (XmlFormat.SITEMAP, XmlFormat.SITEMAP_INDEX):
            raise ExtractionError(
                ExtractionErrorCode.PARSING_ERROR,
                f"Expected sitemap or sitemapindex XML, detected '{detection.xml_format.value}'.",
                retryable=False,
                details={"reason": "unexpected_xml_format", "detected_format": detection.xml_format.value},
            )

        is_index = detection.xml_format == XmlFormat.SITEMAP_INDEX
        result = SitemapDiscoveryResult(
            source_url=source_url,
            is_index=is_index,
            raw_bytes=parsed.raw_bytes,
        )

        entry_tag = "sitemap" if is_index else "url"
        for child in parsed.root:
            if not isinstance(child.tag, str) or local_name(child.tag).lower() != entry_tag:
                continue
            loc = _child_text(child, "loc")
            if not _is_http_url(loc):
                continue
            assert loc is not None
            lastmod = parse_rss_datetime(_child_text(child, "lastmod"))
            changefreq = _child_text(child, "changefreq")
            raw_priority = _child_text(child, "priority")
            priority: float | None = None
            if raw_priority:
                try:
                    p = float(raw_priority)
                    if 0.0 <= p <= 1.0:
                        priority = p
                except ValueError:
                    priority = None

            entry = SitemapUrlEntry(
                loc=loc.strip(),
                lastmod=lastmod,
                changefreq=changefreq,
                priority=priority,
            )
            if is_index:
                result.child_sitemaps.append(entry)
            else:
                result.urls.append(entry)

        return result
