"""JATS XML scholarly article extraction adapter.

Preserves logical reading order across abstract, nested sections, headings,
paragraphs, lists, quotes, tables, figures/captions, and references.
Emits CanonicalDocument with DocumentType.RESEARCH_PAPER and ProvenanceSource.JATS.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from lxml import etree

from app.config import Settings
from app.extraction.errors import ExtractionError, ExtractionErrorCode
from app.extraction.html.extractor import ExtractedArticle, _clean_text
from app.extraction.language import LanguageDetector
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


def _element_text(el: etree._Element | None) -> str:
    if el is None:
        return ""
    return _clean_text("".join(el.itertext()))


def _iter_by_local(root: etree._Element, target_local: str):
    target = target_local.lower()
    for node in root.iter():
        if isinstance(node.tag, str) and local_name(node.tag).lower() == target:
            yield node


def _find_first_local(root: etree._Element, target_local: str) -> etree._Element | None:
    return next(_iter_by_local(root, target_local), None)


def _find_direct_local(node: etree._Element, target_local: str) -> etree._Element | None:
    target = target_local.lower()
    for child in node:
        if isinstance(child.tag, str) and local_name(child.tag).lower() == target:
            return child
    return None


def _parse_jats_pub_date(article_meta: etree._Element | None) -> datetime | None:
    if article_meta is None:
        return None
    pub_dates = [c for c in article_meta if isinstance(c.tag, str) and local_name(c.tag).lower() == "pub-date"]
    # Prefer epub / ppub if present
    pub_dates.sort(key=lambda el: 0 if (el.attrib.get("pub-type") in ("epub", "ppub", "collection")) else 1)
    for pd in pub_dates:
        year_el = _find_direct_local(pd, "year")
        if year_el is None:
            continue
        year_txt = _element_text(year_el)
        if not year_txt.isdigit():
            continue
        year = int(year_txt)
        month_txt = _element_text(_find_direct_local(pd, "month"))
        day_txt = _element_text(_find_direct_local(pd, "day"))
        month = int(month_txt) if month_txt.isdigit() and 1 <= int(month_txt) <= 12 else 1
        day = int(day_txt) if day_txt.isdigit() and 1 <= int(day_txt) <= 31 else 1
        try:
            return datetime(year, month, day, tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def _extract_authors_and_affiliations(
    article_meta: etree._Element | None,
) -> tuple[list[str], list[dict[str, Any]]]:
    if article_meta is None:
        return [], []

    aff_map: dict[str, str] = {}
    affiliations: list[dict[str, Any]] = []
    for aff in _iter_by_local(article_meta, "aff"):
        aff_id = (aff.attrib.get("id") or "").strip() or None
        text = _element_text(aff)
        if text:
            entry = {"id": aff_id, "text": text}
            affiliations.append(entry)
            if aff_id:
                aff_map[aff_id] = text

    authors: list[str] = []
    seen: set[str] = set()
    for contrib in _iter_by_local(article_meta, "contrib"):
        ctype = (contrib.attrib.get("contrib-type") or "author").strip().lower()
        if ctype != "author":
            continue
        name_el = _find_first_local(contrib, "name")
        full_name = ""
        if name_el is not None:
            given = _element_text(_find_direct_local(name_el, "given-names"))
            surname = _element_text(_find_direct_local(name_el, "surname"))
            full_name = " ".join(p for p in (given, surname) if p).strip()
        if not full_name:
            string_name = _find_first_local(contrib, "string-name")
            full_name = _element_text(string_name)
        if not full_name:
            collab = _find_first_local(contrib, "collab")
            full_name = _element_text(collab)
        if full_name and full_name.lower() not in seen:
            seen.add(full_name.lower())
            authors.append(full_name)

    return authors, affiliations


def _extract_table_text(table_wrap: etree._Element) -> str:
    rows: list[str] = []
    table_el = _find_first_local(table_wrap, "table")
    if table_el is not None:
        for tr in _iter_by_local(table_el, "tr"):
            cells = [
                _element_text(c)
                for c in tr
                if isinstance(c.tag, str) and local_name(c.tag).lower() in ("th", "td")
            ]
            line = " | ".join(c for c in cells if c)
            if line:
                rows.append(line)
    return "\n".join(rows)


def _extract_references(back: etree._Element | None) -> list[dict[str, Any]]:
    if back is None:
        return []
    refs: list[dict[str, Any]] = []
    for ref in _iter_by_local(back, "ref"):
        ref_id = (ref.attrib.get("id") or "").strip() or None
        label = _element_text(_find_direct_local(ref, "label")) or None
        doi: str | None = None
        for pub_id in _iter_by_local(ref, "pub-id"):
            if (pub_id.attrib.get("pub-id-type") or "").lower() == "doi":
                doi = _element_text(pub_id) or None
                if doi:
                    break
        citation_el = _find_first_local(ref, "mixed-citation")
        if citation_el is None:
            citation_el = _find_first_local(ref, "element-citation")
        if citation_el is None:
            citation_el = ref
        citation_text = _element_text(citation_el)
        if citation_text:
            refs.append({"id": ref_id, "label": label, "doi": doi, "text": citation_text})
    return refs


class JatsExtractionAdapter:
    """Extracts JATS XML research articles preserving document reading order."""

    document_type = DocumentType.RESEARCH_PAPER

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

    async def extract_article(self, url: str) -> CanonicalDocument:
        if self._fetcher is None:
            raise ExtractionError(
                ExtractionErrorCode.EXTRACTION_FAILED,
                "XmlFetcher is required to fetch JATS XML URLs.",
                retryable=False,
            )
        fetch_result = await self._fetcher.fetch_httpx(url)
        return self.extract_from_bytes(
            source_url=fetch_result.final_url,
            raw_bytes=fetch_result.raw_bytes,
            content_type=fetch_result.content_type,
        )

    def extract_from_bytes(
        self,
        *,
        source_url: str,
        raw_bytes: bytes,
        content_type: str | None = None,
    ) -> CanonicalDocument:
        parsed = self._xml_parser.parse(raw_bytes)
        return self.extract_from_parsed(source_url=source_url, parsed=parsed, content_type=content_type)

    def extract_from_parsed(
        self,
        *,
        source_url: str,
        parsed: ParsedXml,
        content_type: str | None = None,
    ) -> CanonicalDocument:
        detection = detect_xml_format(parsed, content_type=content_type)
        if detection.xml_format != XmlFormat.JATS:
            raise ExtractionError(
                ExtractionErrorCode.PARSING_ERROR,
                f"Expected JATS XML article, detected '{detection.xml_format.value}'.",
                retryable=False,
                details={"reason": "unexpected_xml_format", "detected_format": detection.xml_format.value},
            )

        root = parsed.root
        front = _find_direct_local(root, "front")
        body = _find_direct_local(root, "body")
        back = _find_direct_local(root, "back")

        journal_meta = _find_first_local(front, "journal-meta") if front is not None else None
        article_meta = _find_first_local(front, "article-meta") if front is not None else None

        article_title = _element_text(_find_first_local(article_meta, "article-title")) if article_meta is not None else ""
        journal_title = _element_text(_find_first_local(journal_meta, "journal-title")) if journal_meta is not None else ""

        doi: str | None = None
        if article_meta is not None:
            for aid in _iter_by_local(article_meta, "article-id"):
                if (aid.attrib.get("pub-id-type") or "").lower() == "doi":
                    doi = _element_text(aid) or None
                    if doi:
                        break

        authors, affiliations = _extract_authors_and_affiliations(article_meta)
        published_at = _parse_jats_pub_date(article_meta)

        keywords: list[str] = []
        seen_kw: set[str] = set()
        if article_meta is not None:
            for kwd in _iter_by_local(article_meta, "kwd"):
                kw = _element_text(kwd)
                if kw and kw.lower() not in seen_kw:
                    seen_kw.add(kw.lower())
                    keywords.append(kw)

        # Ordered elements: abstract first, then body recursively, preserving logical order.
        elements: list[ContentElement] = []
        order = 1

        def _append(
            el_type: ElementType,
            text: str,
            *,
            heading_level: int | None = None,
            attributes: dict[str, Any] | None = None,
        ) -> None:
            nonlocal order
            if not text and el_type != ElementType.IMAGE:
                return
            elements.append(
                ContentElement(
                    element_id=f"el-{order}",
                    type=el_type,
                    text=text,
                    order=order,
                    heading_level=heading_level,
                    attributes=attributes or {},
                )
            )
            order += 1

        abstract_text: str | None = None
        if article_meta is not None:
            abstract_el = _find_first_local(article_meta, "abstract")
            if abstract_el is not None:
                abstract_text = _element_text(abstract_el) or None
                if abstract_text:
                    _append(ElementType.HEADING, "Abstract", heading_level=2, attributes={"role": "abstract"})
                    self._walk_container(abstract_el, level=2, append=_append, section_path=["abstract"])

        if body is not None:
            self._walk_container(body, level=1, append=_append, section_path=[])

        references = _extract_references(back)

        full_text = _clean_text(
            "\n\n".join(el.text for el in elements if el.text)
        )
        if not full_text and abstract_text:
            full_text = abstract_text

        raw_lang = (
            root.attrib.get("{http://www.w3.org/XML/1998/namespace}lang")
            or root.attrib.get("xml:lang")
            or ""
        ).strip()
        language = raw_lang.split("-")[0].lower() if raw_lang else None
        if language and not (language.isalpha() and 2 <= len(language) <= 3):
            language = None

        field_sources: dict[str, ProvenanceSource] = {}
        if article_title:
            field_sources["title"] = ProvenanceSource.JATS
        if abstract_text:
            field_sources["description"] = ProvenanceSource.JATS
        if authors:
            field_sources["author"] = ProvenanceSource.JATS
        if published_at is not None:
            field_sources["published_at"] = ProvenanceSource.JATS
        if keywords:
            field_sources["tags"] = ProvenanceSource.JATS
        if journal_title:
            field_sources["publisher"] = ProvenanceSource.JATS
        if language:
            field_sources["language"] = ProvenanceSource.JATS

        jats_meta: dict[str, Any] = {
            "article_type": root.attrib.get("article-type"),
            "journal_title": journal_title or None,
            "doi": doi,
            "affiliations": affiliations,
            "reference_count": len(references),
            "references": references,
        }

        metadata = ArticleMetadata(
            title=article_title or None,
            description=abstract_text,
            author=authors,
            published_at=published_at,
            language=language,
            tags=keywords,
            field_sources=field_sources,
            structured_metadata={"jats": jats_meta},
        )
        extracted = ExtractedArticle(full_text=full_text, elements=elements, method="jats_xml")

        doc = self._normalizer.normalize(
            source_url=source_url,
            final_url=source_url,
            canonical_hint=source_url,
            publisher=journal_title or None,
            metadata=metadata,
            extracted=extracted,
            raw_bytes=parsed.raw_bytes,
            fetch_stage="httpx",
            document_type=DocumentType.RESEARCH_PAPER,
        )
        return self._validator.validate(doc)

    def _walk_container(
        self,
        container: etree._Element,
        *,
        level: int,
        append,
        section_path: list[str],
    ) -> None:
        for child in container:
            if not isinstance(child.tag, str):
                continue
            tag = local_name(child.tag).lower()

            if tag == "sec":
                sec_id = (child.attrib.get("id") or "").strip() or None
                sec_title_el = _find_direct_local(child, "title")
                sec_title = _element_text(sec_title_el) if sec_title_el is not None else ""
                next_level = max(1, min(6, level + 1))
                next_path = [*section_path, sec_title or sec_id or "section"]
                if sec_title:
                    append(
                        ElementType.HEADING,
                        sec_title,
                        heading_level=next_level,
                        attributes={"section_id": sec_id, "section_path": next_path},
                    )
                self._walk_container(child, level=next_level, append=append, section_path=next_path)

            elif tag == "title":
                # Handled by parent <sec>; ignore if already emitted at section start.
                continue

            elif tag == "p":
                text = _element_text(child)
                if text:
                    append(
                        ElementType.PARAGRAPH,
                        text,
                        attributes={"section_path": list(section_path)} if section_path else {},
                    )

            elif tag == "list":
                for li in _iter_by_local(child, "list-item"):
                    text = _element_text(li)
                    if text:
                        append(
                            ElementType.LIST_ITEM,
                            text,
                            attributes={"section_path": list(section_path)} if section_path else {},
                        )

            elif tag == "disp-quote":
                text = _element_text(child)
                if text:
                    append(
                        ElementType.QUOTE,
                        text,
                        attributes={"section_path": list(section_path)} if section_path else {},
                    )

            elif tag == "table-wrap":
                tid = (child.attrib.get("id") or "").strip() or None
                label = _element_text(_find_direct_local(child, "label")) or None
                caption = _element_text(_find_direct_local(child, "caption")) or None
                table_text = _extract_table_text(child)
                if caption:
                    append(
                        ElementType.CAPTION,
                        f"{label}: {caption}" if label else caption,
                        attributes={"table_id": tid, "role": "table_caption"},
                    )
                if table_text:
                    append(
                        ElementType.TABLE,
                        table_text,
                        attributes={"table_id": tid, "label": label, "caption": caption},
                    )

            elif tag == "fig":
                fid = (child.attrib.get("id") or "").strip() or None
                label = _element_text(_find_direct_local(child, "label")) or None
                caption = _element_text(_find_direct_local(child, "caption")) or None
                cap_text = f"{label}: {caption}" if (label and caption) else (caption or label or "")
                graphic = _find_first_local(child, "graphic")
                href = None
                if graphic is not None:
                    href = (
                        graphic.attrib.get("{http://www.w3.org/1999/xlink}href")
                        or graphic.attrib.get("xlink:href")
                        or graphic.attrib.get("href")
                    )
                append(
                    ElementType.IMAGE,
                    cap_text,
                    attributes={"fig_id": fid, "label": label, "caption": caption, "href": href},
                )
                if cap_text:
                    append(
                        ElementType.CAPTION,
                        cap_text,
                        attributes={"fig_id": fid, "role": "figure_caption"},
                    )

            elif tag in ("code", "preformat"):
                text = _element_text(child)
                if text:
                    append(ElementType.CODE, text)

            else:
                # Recurse into unrecognized structural wrappers so no content is silently dropped.
                self._walk_container(child, level=level, append=append, section_path=section_path)
