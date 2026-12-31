"""Configurable generic XML extraction adapter.

Preserves XML namespaces, nested elements, attributes, repeated elements,
text nodes, CDATA, and mixed content without silently discarding unknown fields.
"""

from __future__ import annotations

from dataclasses import dataclass, field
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
from app.extraction.xml.adapters.rss import parse_rss_datetime
from app.extraction.xml.parser import ParsedXml, XmlParser
from app.extraction.xml.security import XmlFetcher, element_namespace, local_name


@dataclass(slots=True)
class GenericXmlConfig:
    """Optional field-mapping rules for custom XML schemas."""

    document_type: DocumentType = DocumentType.WEBPAGE
    title_tags: tuple[str, ...] = ("title", "headline", "name")
    description_tags: tuple[str, ...] = ("description", "summary", "abstract", "excerpt")
    author_tags: tuple[str, ...] = ("author", "creator", "byline")
    date_tags: tuple[str, ...] = ("published", "pubDate", "date", "updated", "created")
    tag_tags: tuple[str, ...] = ("category", "tag", "keyword")
    preserve_attributes: bool = True
    max_elements_emitted: int = 500


def _mixed_content_text(node: etree._Element) -> str:
    """Collect direct text and child tail text in reading order for mixed-content nodes."""
    parts: list[str] = []
    if node.text and node.text.strip():
        parts.append(node.text.strip())
    for child in node:
        if not isinstance(child.tag, str):
            continue
        inner = "".join(child.itertext()).strip()
        if inner:
            parts.append(inner)
        if child.tail and child.tail.strip():
            parts.append(child.tail.strip())
    return _clean_text(" ".join(parts))


def _element_to_dict(node: etree._Element, *, preserve_attributes: bool = True) -> dict[str, Any]:
    """Losslessly convert an XML element to a dict preserving repeated nodes, attributes, and mixed content."""
    tag_local = local_name(node.tag)
    ns = element_namespace(node.tag)
    out: dict[str, Any] = {"tag": tag_local}
    if ns:
        out["namespace"] = ns
    if preserve_attributes and node.attrib:
        out["attributes"] = {str(k): str(v) for k, v in node.attrib.items()}

    children_list = [c for c in node if isinstance(c.tag, str)]
    if not children_list:
        text = (node.text or "").strip()
        if text:
            out["text"] = text
        return out

    # Preserve ordered mixed-content segments when both text/tail and elements are present.
    has_mixed = bool((node.text or "").strip()) or any((c.tail or "").strip() for c in children_list)
    if has_mixed:
        segments: list[dict[str, Any]] = []
        if node.text and node.text.strip():
            segments.append({"type": "text", "value": node.text.strip()})
        for child in children_list:
            segments.append({"type": "element", "value": _element_to_dict(child, preserve_attributes=preserve_attributes)})
            if child.tail and child.tail.strip():
                segments.append({"type": "text", "value": child.tail.strip()})
        out["mixed_content"] = segments
        return out

    grouped: dict[str, Any] = {}
    for child in children_list:
        key = local_name(child.tag)
        val = _element_to_dict(child, preserve_attributes=preserve_attributes)
        if key in grouped:
            if not isinstance(grouped[key], list):
                grouped[key] = [grouped[key]]
            grouped[key].append(val)
        else:
            grouped[key] = val
    out["children"] = grouped
    return out


def _find_first_texts(root: etree._Element, local_names: tuple[str, ...]) -> list[str]:
    targets = {n.lower() for n in local_names}
    found: list[str] = []
    seen: set[str] = set()
    for node in root.iter():
        if not isinstance(node.tag, str):
            continue
        if local_name(node.tag).lower() in targets:
            txt = _mixed_content_text(node)
            if txt and txt.lower() not in seen:
                seen.add(txt.lower())
                found.append(txt)
    return found


class GenericXmlAdapter:
    """Lossless configurable adapter for arbitrary well-formed XML documents."""

    def __init__(
        self,
        settings: Settings,
        *,
        config: GenericXmlConfig | None = None,
        fetcher: XmlFetcher | None = None,
        xml_parser: XmlParser | None = None,
        normalizer: DocumentNormalizer | None = None,
        validator: DocumentValidator | None = None,
    ) -> None:
        self._settings = settings
        self._config = config or GenericXmlConfig()
        self.document_type = self._config.document_type
        self._fetcher = fetcher
        self._xml_parser = xml_parser or XmlParser.from_settings(settings)
        self._normalizer = normalizer or DocumentNormalizer(LanguageDetector(settings.language_detector))
        self._validator = validator or DocumentValidator(settings)

    async def extract_document(self, url: str) -> CanonicalDocument:
        if self._fetcher is None:
            raise ExtractionError(
                ExtractionErrorCode.EXTRACTION_FAILED,
                "XmlFetcher is required to fetch XML URLs.",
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
        root = parsed.root
        cfg = self._config

        # Build lossless structured tree (preserves unknown fields, repeated elements, attrs, namespaces, mixed content).
        tree = _element_to_dict(root, preserve_attributes=cfg.preserve_attributes)

        # Extract ordered ContentElements from leaf and mixed-content nodes.
        elements: list[ContentElement] = []
        order = 1

        def _walk(node: etree._Element, path: list[str]) -> None:
            nonlocal order
            if order > cfg.max_elements_emitted or not isinstance(node.tag, str):
                return
            tag_local = local_name(node.tag)
            ns = element_namespace(node.tag)
            cur_path = [*path, tag_local]
            children = [c for c in node if isinstance(c.tag, str)]

            attrs: dict[str, Any] = {"tag": tag_local, "path": "/".join(cur_path)}
            if ns:
                attrs["namespace"] = ns
            if cfg.preserve_attributes and node.attrib:
                attrs["xml_attributes"] = {str(k): str(v) for k, v in node.attrib.items()}

            if not children:
                text = _clean_text(node.text or "")
                if text:
                    elements.append(
                        ContentElement(
                            element_id=f"el-{order}",
                            type=ElementType.PARAGRAPH,
                            text=text,
                            order=order,
                            attributes=attrs,
                        )
                    )
                    order += 1
                return

            # Emit mixed content directly if node itself carries text or child tails.
            has_mixed = bool((node.text or "").strip()) or any((c.tail or "").strip() for c in children)
            if has_mixed:
                text = _mixed_content_text(node)
                if text:
                    attrs["mixed_content"] = True
                    elements.append(
                        ContentElement(
                            element_id=f"el-{order}",
                            type=ElementType.PARAGRAPH,
                            text=text,
                            order=order,
                            attributes=attrs,
                        )
                    )
                    order += 1
                return

            for child in children:
                _walk(child, cur_path)

        _walk(root, [])

        full_text = _clean_text("\n\n".join(el.text for el in elements if el.text))

        # Best-effort metadata mapping using configured tag candidates
        titles = _find_first_texts(root, cfg.title_tags)
        descriptions = _find_first_texts(root, cfg.description_tags)
        authors = _find_first_texts(root, cfg.author_tags)
        dates = _find_first_texts(root, cfg.date_tags)
        tags = _find_first_texts(root, cfg.tag_tags)

        title = titles[0] if titles else None
        description = descriptions[0] if descriptions else None
        published_at = None
        for d in dates:
            parsed_dt = parse_rss_datetime(d)
            if parsed_dt is not None:
                published_at = parsed_dt
                break

        field_sources: dict[str, ProvenanceSource] = {}
        if title:
            field_sources["title"] = ProvenanceSource.XML
        if description:
            field_sources["description"] = ProvenanceSource.XML
        if authors:
            field_sources["author"] = ProvenanceSource.XML
        if published_at is not None:
            field_sources["published_at"] = ProvenanceSource.XML
        if tags:
            field_sources["tags"] = ProvenanceSource.XML

        metadata = ArticleMetadata(
            title=title,
            description=description,
            author=authors,
            published_at=published_at,
            tags=tags,
            field_sources=field_sources,
            structured_metadata={
                "xml": {
                    "root_tag": parsed.root_tag,
                    "root_namespace": parsed.root_namespace,
                    "namespaces": parsed.namespaces,
                    "content_type": content_type,
                    "element_count": parsed.element_count,
                    "max_depth": parsed.max_depth,
                    "tree": tree,
                }
            },
        )
        extracted = ExtractedArticle(full_text=full_text, elements=elements, method="generic_xml")

        doc = self._normalizer.normalize(
            source_url=source_url,
            final_url=source_url,
            canonical_hint=source_url,
            publisher=None,
            metadata=metadata,
            extracted=extracted,
            raw_bytes=parsed.raw_bytes,
            fetch_stage="httpx",
            document_type=cfg.document_type,
        )
        return self._validator.validate(doc)
