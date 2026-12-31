"""RSS 2.0 feed parser and extraction adapter.

Converts each RSS <item> into an independent CanonicalDocument (DocumentType.RSS_ITEM),
reusing SAARTHI's existing DocumentNormalizer, DocumentValidator, and element extraction.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any

from bs4 import BeautifulSoup
from lxml import etree

from app.config import Settings
from app.extraction.errors import ExtractionError, ExtractionErrorCode
from app.extraction.html.extractor import ArticleExtractor, ExtractedArticle, _clean_text
from app.extraction.language import LanguageDetector
from app.extraction.html.metadata import _parse_datetime
from app.extraction.models import (
    ArticleMetadata,
    CanonicalDocument,
    ContentElement,
    DocumentType,
    ElementType,
    ProvenanceSource,
)
from app.extraction.normalizer import DocumentNormalizer
from app.extraction.validator import DocumentValidator
from app.extraction.xml.detector import XmlFormat, detect_xml_format
from app.extraction.xml.parser import ParsedXml, XmlParser
from app.extraction.xml.security import XmlFetcher, local_name

logger = logging.getLogger(__name__)

CONTENT_NS = "http://purl.org/rss/1.0/modules/content/"
DC_NS = "http://purl.org/dc/elements/1.1/"
MEDIA_NS = "http://search.yahoo.com/mrss/"

_HTML_TAG_RE = re.compile(r"<[a-zA-Z][^>]*>")


@dataclass(slots=True)
class RssChannel:
    """Channel-level metadata extracted from an RSS 2.0 feed."""

    title: str | None = None
    description: str | None = None
    link: str | None = None
    language: str | None = None


@dataclass(slots=True)
class RssEnclosure:
    """Media enclosure attached to an RSS item."""

    url: str
    mime_type: str | None = None
    length: int | None = None


@dataclass(slots=True)
class RssItemError:
    """Error recorded for a single failed RSS item without discarding the rest of the feed."""

    item_index: int
    item_link: str | None
    guid: str | None
    error_code: str
    message: str


@dataclass(slots=True)
class RssFeedResult:
    """Structured result of extracting an RSS 2.0 feed."""

    feed_url: str
    channel: RssChannel
    documents: list[CanonicalDocument] = field(default_factory=list)
    item_errors: list[RssItemError] = field(default_factory=list)
    raw_bytes: bytes = b""
    total_items: int = 0
    succeeded_count: int = 0
    failed_count: int = 0


def _child_text(node: etree._Element, target_local: str, *, namespace: str | None = None) -> str | None:
    """Return stripped text of the first direct child matching local name (and optional namespace)."""
    for child in node:
        if not isinstance(child.tag, str):
            continue
        if local_name(child.tag).lower() != target_local.lower():
            continue
        if namespace is not None and not child.tag.startswith(f"{{{namespace}}}"):
            continue
        text = "".join(child.itertext()).strip()
        if text:
            return text
    return None


def _children_texts(node: etree._Element, target_local: str, *, namespace: str | None = None) -> list[str]:
    """Return deduplicated stripped text values for repeated child elements."""
    out: list[str] = []
    seen: set[str] = set()
    for child in node:
        if not isinstance(child.tag, str):
            continue
        if local_name(child.tag).lower() != target_local.lower():
            continue
        if namespace is not None and not child.tag.startswith(f"{{{namespace}}}"):
            continue
        text = "".join(child.itertext()).strip()
        if text and text.lower() not in seen:
            seen.add(text.lower())
            out.append(text)
    return out


def parse_rss_datetime(raw: str | None) -> datetime | None:
    """Parse RFC 2822 or ISO 8601 RSS publication timestamps safely into UTC."""
    if not raw or not raw.strip():
        return None
    text = raw.strip()
    try:
        dt = parsedate_to_datetime(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except (TypeError, ValueError, IndexError):
        pass
    return _parse_datetime(text)


def _extract_body_content(raw_body: str | None, base_url: str) -> tuple[str, list[ContentElement]]:
    """Extract clean text and ordered elements from plain text or HTML-encoded RSS body."""
    if not raw_body or not raw_body.strip():
        return "", []

    text = raw_body.strip()
    if _HTML_TAG_RE.search(text):
        soup = BeautifulSoup(text, "lxml")
        for noise in soup.find_all(("script", "style", "noscript", "iframe")):
            noise.decompose()
        container = soup.body if soup.body is not None else soup
        elements = ArticleExtractor._elements_from_soup(container, base_url)
        if elements:
            full_text = _clean_text(
                "\n\n".join(el.text for el in elements if el.text and el.type != ElementType.IMAGE)
            )
            if full_text:
                return full_text, elements

        plain = _clean_text(container.get_text("\n", strip=True))
        if plain:
            return plain, [
                ContentElement(
                    element_id="el-1",
                    type=ElementType.PARAGRAPH,
                    text=plain,
                    order=1,
                )
            ]
        return "", []

    cleaned = _clean_text(text)
    if not cleaned:
        return "", []
    paragraphs = [p.strip() for p in cleaned.split("\n\n") if p.strip()]
    elements = [
        ContentElement(
            element_id=f"el-{idx}",
            type=ElementType.PARAGRAPH,
            text=p,
            order=idx,
        )
        for idx, p in enumerate(paragraphs, start=1)
    ]
    return cleaned, elements


def _extract_enclosures(item_el: etree._Element) -> list[RssEnclosure]:
    enclosures: list[RssEnclosure] = []
    for child in item_el:
        if not isinstance(child.tag, str) or local_name(child.tag).lower() != "enclosure":
            continue
        url = (child.attrib.get("url") or "").strip()
        if not url:
            continue
        mime_type = (child.attrib.get("type") or "").strip() or None
        raw_len = (child.attrib.get("length") or "").strip()
        length = int(raw_len) if raw_len.isdigit() else None
        enclosures.append(RssEnclosure(url=url, mime_type=mime_type, length=length))
    return enclosures


def _extract_media(item_el: etree._Element) -> list[dict[str, Any]]:
    """Extract MRSS <media:content> and <media:thumbnail> metadata."""
    media: list[dict[str, Any]] = []
    for child in item_el:
        if not isinstance(child.tag, str):
            continue
        lname = local_name(child.tag).lower()
        if lname not in ("content", "thumbnail"):
            continue
        if not child.tag.startswith(f"{{{MEDIA_NS}}}"):
            continue
        url = (child.attrib.get("url") or "").strip()
        if not url:
            continue
        entry: dict[str, Any] = {"kind": lname, "url": url}
        for attr in ("type", "medium", "width", "height", "duration"):
            val = (child.attrib.get(attr) or "").strip()
            if val:
                entry[attr] = val
        media.append(entry)
    return media


def _extract_content_encoded(item_el: etree._Element) -> str | None:
    """Extract <content:encoded> by namespace URI, falling back to local name 'encoded'."""
    val = _child_text(item_el, "encoded", namespace=CONTENT_NS)
    if val:
        return val
    return _child_text(item_el, "encoded")


def _extract_item_authors(item_el: etree._Element) -> list[str]:
    authors = _children_texts(item_el, "author")
    if not authors:
        authors = _children_texts(item_el, "creator", namespace=DC_NS)
    if not authors:
        authors = _children_texts(item_el, "creator")
    return authors


def _is_valid_http_url(value: str | None) -> bool:
    return bool(value and value.strip().lower().startswith(("http://", "https://")))


class RssExtractionAdapter:
    """Extracts RSS 2.0 feeds into independent CanonicalDocument items."""

    document_type = DocumentType.RSS_ITEM

    def __init__(
        self,
        settings: Settings,
        *,
        fetcher: XmlFetcher | None = None,
        xml_parser: XmlParser | None = None,
        normalizer: DocumentNormalizer | None = None,
        validator: DocumentValidator | None = None,
    ) -> None:
        self._settings = settings
        self._fetcher = fetcher
        self._xml_parser = xml_parser or XmlParser.from_settings(settings)
        self._normalizer = normalizer or DocumentNormalizer(LanguageDetector(settings.language_detector))
        self._validator = validator or DocumentValidator(settings)

    async def extract_feed(self, feed_url: str) -> RssFeedResult:
        """Fetch an RSS 2.0 feed once and extract all items as independent canonical documents."""
        if self._fetcher is None:
            raise ExtractionError(
                ExtractionErrorCode.EXTRACTION_FAILED,
                "XmlFetcher is required to fetch RSS feed URLs.",
                retryable=False,
            )
        fetch_result = await self._fetcher.fetch_httpx(feed_url)
        return self.extract_from_bytes(
            feed_url=fetch_result.final_url,
            raw_bytes=fetch_result.raw_bytes,
            content_type=fetch_result.content_type,
        )

    def extract_from_bytes(
        self,
        *,
        feed_url: str,
        raw_bytes: bytes,
        content_type: str | None = None,
    ) -> RssFeedResult:
        parsed = self._xml_parser.parse(raw_bytes)
        return self.extract_from_parsed(feed_url=feed_url, parsed=parsed, content_type=content_type)

    def extract_from_parsed(
        self,
        *,
        feed_url: str,
        parsed: ParsedXml,
        content_type: str | None = None,
    ) -> RssFeedResult:
        detection = detect_xml_format(parsed, content_type=content_type)
        if detection.xml_format != XmlFormat.RSS2:
            raise ExtractionError(
                ExtractionErrorCode.PARSING_ERROR,
                f"Expected RSS 2.0 feed, detected '{detection.xml_format.value}'.",
                retryable=False,
                details={"reason": "unexpected_xml_format", "detected_format": detection.xml_format.value},
            )

        channel_el = next(
            (c for c in parsed.root if isinstance(c.tag, str) and local_name(c.tag).lower() == "channel"),
            None,
        )
        if channel_el is None:
            raise ExtractionError(
                ExtractionErrorCode.PARSING_ERROR,
                "RSS 2.0 feed is missing required <channel> element.",
                retryable=False,
                details={"reason": "missing_rss_channel"},
            )

        raw_channel_lang = _child_text(channel_el, "language")
        channel_lang = raw_channel_lang.split("-")[0].lower() if raw_channel_lang else None
        if channel_lang and not (channel_lang.isalpha() and 2 <= len(channel_lang) <= 3):
            channel_lang = None

        channel = RssChannel(
            title=_child_text(channel_el, "title"),
            description=_child_text(channel_el, "description"),
            link=_child_text(channel_el, "link"),
            language=channel_lang,
        )

        item_elements = [
            c for c in channel_el if isinstance(c.tag, str) and local_name(c.tag).lower() == "item"
        ][: self._settings.xml_max_items_per_feed]

        result = RssFeedResult(
            feed_url=feed_url,
            channel=channel,
            raw_bytes=parsed.raw_bytes,
            total_items=len(item_elements),
        )

        for idx, item_el in enumerate(item_elements):
            item_link = _child_text(item_el, "link")
            guid_el = next(
                (c for c in item_el if isinstance(c.tag, str) and local_name(c.tag).lower() == "guid"),
                None,
            )
            guid = "".join(guid_el.itertext()).strip() if guid_el is not None else None
            guid_is_permalink = (guid_el.attrib.get("isPermaLink", "true").lower() == "true") if guid_el is not None else False

            try:
                doc = self._extract_item(
                    idx=idx,
                    item_el=item_el,
                    item_link=item_link,
                    guid=guid,
                    guid_is_permalink=guid_is_permalink,
                    feed_url=feed_url,
                    channel=channel,
                )
                result.documents.append(doc)
                result.succeeded_count += 1
            except Exception as exc:
                err_code = (
                    exc.code.value
                    if isinstance(exc, ExtractionError)
                    else ExtractionErrorCode.EXTRACTION_FAILED.value
                )
                result.item_errors.append(
                    RssItemError(
                        item_index=idx,
                        item_link=item_link,
                        guid=guid,
                        error_code=err_code,
                        message=str(exc),
                    )
                )
                result.failed_count += 1
                logger.warning(
                    "Failed to extract RSS item",
                    extra={"feed_url": feed_url, "item_index": idx, "error_code": err_code},
                )

        return result

    def _extract_item(
        self,
        *,
        idx: int,
        item_el: etree._Element,
        item_link: str | None,
        guid: str | None,
        guid_is_permalink: bool,
        feed_url: str,
        channel: RssChannel,
    ) -> CanonicalDocument:
        title = _child_text(item_el, "title")
        description_raw = _child_text(item_el, "description")
        content_encoded = _extract_content_encoded(item_el)
        pub_date_raw = _child_text(item_el, "pubDate")
        published_at = parse_rss_datetime(pub_date_raw)
        authors = _extract_item_authors(item_el)
        categories = _children_texts(item_el, "category")
        enclosures = _extract_enclosures(item_el)
        media = _extract_media(item_el)

        # Determine best canonical URL hint for this item.
        canonical_hint: str | None = None
        if _is_valid_http_url(item_link):
            canonical_hint = item_link
        elif guid_is_permalink and _is_valid_http_url(guid):
            canonical_hint = guid
        elif _is_valid_http_url(channel.link):
            canonical_hint = channel.link
        else:
            canonical_hint = feed_url

        # Prefer content:encoded over description for article body.
        if content_encoded:
            body_source = "content:encoded"
            body_raw = content_encoded
        else:
            body_source = "description"
            body_raw = description_raw

        full_text, elements = _extract_body_content(body_raw, canonical_hint)
        clean_desc: str | None = None
        if description_raw:
            clean_desc, _ = _extract_body_content(description_raw, canonical_hint)
            if not clean_desc:
                clean_desc = None

        field_sources: dict[str, ProvenanceSource] = {}
        if title:
            field_sources["title"] = ProvenanceSource.RSS
        if clean_desc:
            field_sources["description"] = ProvenanceSource.RSS
        if authors:
            field_sources["author"] = ProvenanceSource.RSS
        if published_at is not None:
            field_sources["published_at"] = ProvenanceSource.RSS
        if categories:
            field_sources["tags"] = ProvenanceSource.RSS
        if channel.language:
            field_sources["language"] = ProvenanceSource.RSS
        if channel.title:
            field_sources["publisher"] = ProvenanceSource.RSS

        rss_meta: dict[str, Any] = {
            "item_index": idx,
            "feed_url": feed_url,
            "link": item_link,
            "content_source": body_source if body_raw else None,
            "channel_title": channel.title,
            "channel_description": channel.description,
            "channel_link": channel.link,
        }
        if guid:
            rss_meta["guid"] = guid
            rss_meta["guid_is_permalink"] = guid_is_permalink
        if pub_date_raw and published_at is None:
            rss_meta["raw_pub_date"] = pub_date_raw
        if enclosures:
            rss_meta["enclosures"] = [
                {"url": e.url, "type": e.mime_type, "length": e.length} for e in enclosures
            ]
        if media:
            rss_meta["media"] = media

        metadata = ArticleMetadata(
            title=title,
            description=clean_desc,
            author=authors,
            published_at=published_at,
            language=channel.language,
            tags=categories,
            field_sources=field_sources,
            structured_metadata={"rss": rss_meta},
        )

        extracted = ExtractedArticle(
            full_text=full_text,
            elements=elements,
            method="rss2",
        )

        # Hash raw item XML bytes independently so each item has its own raw_sha256.
        item_raw_bytes = etree.tostring(item_el, encoding="utf-8", xml_declaration=False)

        doc = self._normalizer.normalize(
            source_url=feed_url,
            final_url=canonical_hint,
            canonical_hint=canonical_hint,
            publisher=channel.title,
            metadata=metadata,
            extracted=extracted,
            raw_bytes=item_raw_bytes,
            fetch_stage="httpx",
            document_type=DocumentType.RSS_ITEM,
        )
        return self._validator.validate(doc)
