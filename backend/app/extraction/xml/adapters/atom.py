"""Atom 1.0 feed parser and extraction adapter.

Converts each Atom <entry> into an independent CanonicalDocument (DocumentType.RSS_ITEM),
supporting Atom namespaces, alternate links, xhtml/html/text content, and partial failures.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from lxml import etree

from app.config import Settings
from app.extraction.errors import ExtractionError, ExtractionErrorCode
from app.extraction.html.extractor import ExtractedArticle, _clean_text
from app.extraction.language import LanguageDetector
from app.extraction.models import (
    ArticleMetadata,
    CanonicalDocument,
    DocumentType,
    ProvenanceSource,
)
from app.extraction.normalizer import DocumentNormalizer
from app.extraction.validator import DocumentValidator
from app.extraction.xml.adapters.rss import (
    _extract_body_content,
    _is_valid_http_url,
    parse_rss_datetime,
)
from app.extraction.xml.detector import ATOM_NS, XmlFormat, detect_xml_format
from app.extraction.xml.parser import ParsedXml, XmlParser
from app.extraction.xml.security import XmlFetcher, local_name

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class AtomFeedMeta:
    """Feed-level metadata extracted from an Atom 1.0 <feed>."""

    title: str | None = None
    subtitle: str | None = None
    feed_id: str | None = None
    updated: datetime | None = None
    link: str | None = None
    language: str | None = None


@dataclass(slots=True)
class AtomItemError:
    """Error recorded for a single failed Atom entry without discarding valid entries."""

    entry_index: int
    entry_id: str | None
    entry_link: str | None
    error_code: str
    message: str


@dataclass(slots=True)
class AtomFeedResult:
    """Structured result of extracting an Atom 1.0 feed."""

    feed_url: str
    feed: AtomFeedMeta
    documents: list[CanonicalDocument] = field(default_factory=list)
    item_errors: list[AtomItemError] = field(default_factory=list)
    raw_bytes: bytes = b""
    total_items: int = 0
    succeeded_count: int = 0
    failed_count: int = 0


def _find_child(node: etree._Element, target_local: str) -> etree._Element | None:
    """Return first direct child matching local name, preferring the Atom namespace."""
    fallback: etree._Element | None = None
    for child in node:
        if not isinstance(child.tag, str) or local_name(child.tag).lower() != target_local.lower():
            continue
        if child.tag.startswith(f"{{{ATOM_NS}}}"):
            return child
        if fallback is None:
            fallback = child
    return fallback


def _find_children(node: etree._Element, target_local: str) -> list[etree._Element]:
    return [
        child
        for child in node
        if isinstance(child.tag, str) and local_name(child.tag).lower() == target_local.lower()
    ]


def _extract_text_construct(el: etree._Element | None) -> str | None:
    """Extract text/html/xhtml Atom text construct cleanly."""
    if el is None:
        return None
    content_type = (el.attrib.get("type") or "text").strip().lower()
    if content_type in ("xhtml", "application/xhtml+xml"):
        parts = [etree.tostring(child, encoding="unicode", method="html") for child in el]
        if parts:
            return "".join(parts).strip() or None
    text = "".join(el.itertext()).strip()
    return text or None


def _pick_alternate_link(node: etree._Element) -> str | None:
    """Select the preferred alternate URL from Atom <link> elements."""
    links = _find_children(node, "link")
    if not links:
        return None

    alternate_html: str | None = None
    alternate_any: str | None = None
    fallback: str | None = None

    for link in links:
        href = (link.attrib.get("href") or "").strip()
        if not href:
            continue
        rel = (link.attrib.get("rel") or "alternate").strip().lower()
        ltype = (link.attrib.get("type") or "").strip().lower()

        if rel == "alternate":
            if "html" in ltype and alternate_html is None:
                alternate_html = href
            elif alternate_any is None:
                alternate_any = href
        elif rel != "self" and fallback is None:
            fallback = href

    return alternate_html or alternate_any or fallback


def _extract_authors(entry_el: etree._Element) -> list[str]:
    authors: list[str] = []
    seen: set[str] = set()
    for author_el in _find_children(entry_el, "author"):
        name_el = _find_child(author_el, "name")
        raw = "".join(name_el.itertext()).strip() if name_el is not None else "".join(author_el.itertext()).strip()
        if raw and raw.lower() not in seen:
            seen.add(raw.lower())
            authors.append(raw)
    return authors


def _extract_categories(entry_el: etree._Element) -> list[str]:
    categories: list[str] = []
    seen: set[str] = set()
    for cat_el in _find_children(entry_el, "category"):
        val = (
            (cat_el.attrib.get("term") or "").strip()
            or (cat_el.attrib.get("label") or "").strip()
            or "".join(cat_el.itertext()).strip()
        )
        if val and val.lower() not in seen:
            seen.add(val.lower())
            categories.append(val)
    return categories


def _extract_xml_lang(el: etree._Element) -> str | None:
    raw = (
        el.attrib.get("{http://www.w3.org/XML/1998/namespace}lang")
        or el.attrib.get("xml:lang")
        or ""
    ).strip()
    if not raw:
        return None
    code = raw.split("-")[0].lower()
    return code if (code.isalpha() and 2 <= len(code) <= 3) else None


class AtomExtractionAdapter:
    """Extracts Atom 1.0 feeds into independent CanonicalDocument items."""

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

    async def extract_feed(self, feed_url: str) -> AtomFeedResult:
        """Fetch an Atom feed once and extract all entries as independent canonical documents."""
        if self._fetcher is None:
            raise ExtractionError(
                ExtractionErrorCode.EXTRACTION_FAILED,
                "XmlFetcher is required to fetch Atom feed URLs.",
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
    ) -> AtomFeedResult:
        parsed = self._xml_parser.parse(raw_bytes)
        return self.extract_from_parsed(feed_url=feed_url, parsed=parsed, content_type=content_type)

    def extract_from_parsed(
        self,
        *,
        feed_url: str,
        parsed: ParsedXml,
        content_type: str | None = None,
    ) -> AtomFeedResult:
        detection = detect_xml_format(parsed, content_type=content_type)
        if detection.xml_format != XmlFormat.ATOM:
            raise ExtractionError(
                ExtractionErrorCode.PARSING_ERROR,
                f"Expected Atom feed, detected '{detection.xml_format.value}'.",
                retryable=False,
                details={"reason": "unexpected_xml_format", "detected_format": detection.xml_format.value},
            )

        root = parsed.root
        feed_meta = AtomFeedMeta(
            title=_extract_text_construct(_find_child(root, "title")),
            subtitle=_extract_text_construct(_find_child(root, "subtitle")),
            feed_id=_extract_text_construct(_find_child(root, "id")),
            updated=parse_rss_datetime(_extract_text_construct(_find_child(root, "updated"))),
            link=_pick_alternate_link(root),
            language=_extract_xml_lang(root),
        )

        entry_elements = _find_children(root, "entry")[: self._settings.xml_max_items_per_feed]
        result = AtomFeedResult(
            feed_url=feed_url,
            feed=feed_meta,
            raw_bytes=parsed.raw_bytes,
            total_items=len(entry_elements),
        )

        for idx, entry_el in enumerate(entry_elements):
            entry_id = _extract_text_construct(_find_child(entry_el, "id"))
            entry_link = _pick_alternate_link(entry_el)
            try:
                doc = self._extract_entry(
                    idx=idx,
                    entry_el=entry_el,
                    entry_id=entry_id,
                    entry_link=entry_link,
                    feed_url=feed_url,
                    feed_meta=feed_meta,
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
                    AtomItemError(
                        entry_index=idx,
                        entry_id=entry_id,
                        entry_link=entry_link,
                        error_code=err_code,
                        message=str(exc),
                    )
                )
                result.failed_count += 1
                logger.warning(
                    "Failed to extract Atom entry",
                    extra={"feed_url": feed_url, "entry_index": idx, "error_code": err_code},
                )

        return result

    def _extract_entry(
        self,
        *,
        idx: int,
        entry_el: etree._Element,
        entry_id: str | None,
        entry_link: str | None,
        feed_url: str,
        feed_meta: AtomFeedMeta,
    ) -> CanonicalDocument:
        raw_title = _extract_text_construct(_find_child(entry_el, "title"))
        title = _clean_text(raw_title) if raw_title else None
        if raw_title and "<" in raw_title:
            title_text, _ = _extract_body_content(raw_title, entry_link or feed_url)
            title = title_text or title

        summary_raw = _extract_text_construct(_find_child(entry_el, "summary"))
        content_raw = _extract_text_construct(_find_child(entry_el, "content"))
        published_raw = _extract_text_construct(_find_child(entry_el, "published"))
        updated_raw = _extract_text_construct(_find_child(entry_el, "updated"))

        published_at = parse_rss_datetime(published_raw)
        updated_at = parse_rss_datetime(updated_raw)
        authors = _extract_authors(entry_el)
        categories = _extract_categories(entry_el)
        entry_lang = _extract_xml_lang(entry_el) or feed_meta.language

        # Canonical URL selection
        if _is_valid_http_url(entry_link):
            canonical_hint = entry_link
        elif _is_valid_http_url(entry_id):
            canonical_hint = entry_id
        elif _is_valid_http_url(feed_meta.link):
            canonical_hint = feed_meta.link
        else:
            canonical_hint = feed_url

        # Prefer <content> over <summary> for article body.
        if content_raw:
            body_source = "content"
            body_raw = content_raw
        else:
            body_source = "summary"
            body_raw = summary_raw

        full_text, elements = _extract_body_content(body_raw, canonical_hint)
        clean_summary: str | None = None
        if summary_raw:
            clean_summary, _ = _extract_body_content(summary_raw, canonical_hint)
            if not clean_summary:
                clean_summary = None

        field_sources: dict[str, ProvenanceSource] = {}
        if title:
            field_sources["title"] = ProvenanceSource.ATOM
        if clean_summary:
            field_sources["description"] = ProvenanceSource.ATOM
        if authors:
            field_sources["author"] = ProvenanceSource.ATOM
        if published_at is not None:
            field_sources["published_at"] = ProvenanceSource.ATOM
        if updated_at is not None:
            field_sources["updated_at"] = ProvenanceSource.ATOM
        if categories:
            field_sources["tags"] = ProvenanceSource.ATOM
        if entry_lang:
            field_sources["language"] = ProvenanceSource.ATOM
        if feed_meta.title:
            field_sources["publisher"] = ProvenanceSource.ATOM

        atom_meta: dict[str, Any] = {
            "entry_index": idx,
            "feed_url": feed_url,
            "link": entry_link,
            "content_source": body_source if body_raw else None,
            "feed_title": feed_meta.title,
            "feed_subtitle": feed_meta.subtitle,
            "feed_id": feed_meta.feed_id,
            "feed_link": feed_meta.link,
        }
        if entry_id:
            atom_meta["entry_id"] = entry_id
        if published_raw and published_at is None:
            atom_meta["raw_published"] = published_raw
        if updated_raw and updated_at is None:
            atom_meta["raw_updated"] = updated_raw

        metadata = ArticleMetadata(
            title=title,
            description=clean_summary,
            author=authors,
            published_at=published_at,
            updated_at=updated_at,
            language=entry_lang,
            tags=categories,
            field_sources=field_sources,
            structured_metadata={"atom": atom_meta},
        )
        extracted = ExtractedArticle(full_text=full_text, elements=elements, method="atom")
        entry_raw_bytes = etree.tostring(entry_el, encoding="utf-8", xml_declaration=False)

        doc = self._normalizer.normalize(
            source_url=feed_url,
            final_url=canonical_hint,
            canonical_hint=canonical_hint,
            publisher=feed_meta.title,
            metadata=metadata,
            extracted=extracted,
            raw_bytes=entry_raw_bytes,
            fetch_stage="httpx",
            document_type=DocumentType.RSS_ITEM,
        )
        return self._validator.validate(doc)
