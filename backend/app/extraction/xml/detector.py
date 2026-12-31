"""Format detection for XML documents combining HTTP Content-Type and XML structure."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from app.extraction.xml.parser import ParsedXml
from app.extraction.xml.security import local_name

ATOM_NS = "http://www.w3.org/2005/Atom"
SITEMAP_NS = "http://www.sitemaps.org/schemas/sitemap/0.9"
SITEMAP_NS_HTTP_ALT = "https://www.sitemaps.org/schemas/sitemap/0.9"


class XmlFormat(str, Enum):
    RSS2 = "rss2"
    ATOM = "atom"
    JATS = "jats"
    SITEMAP = "sitemap"
    SITEMAP_INDEX = "sitemap_index"
    GENERIC_XML = "generic_xml"
    UNKNOWN = "unknown"


@dataclass(slots=True)
class XmlDetectionResult:
    """Outcome of classifying a parsed XML document."""

    xml_format: XmlFormat
    confidence: float
    reason: str
    root_tag: str
    root_namespace: str | None
    content_type: str | None = None


def detect_xml_format(
    parsed: ParsedXml,
    *,
    content_type: str | None = None,
) -> XmlDetectionResult:
    """Detect XML format using root element, namespace, structural children, and Content-Type."""
    root = parsed.root
    tag = parsed.root_tag
    ns = (parsed.root_namespace or "").strip()
    media_type = content_type.split(";", 1)[0].strip().lower() if content_type else None
    child_tags = {local_name(c.tag).lower() for c in root if isinstance(c.tag, str)}

    # 1. Sitemap / Sitemap Index (URL discovery resource, never a document/article)
    if tag == "urlset" and (ns in (SITEMAP_NS, SITEMAP_NS_HTTP_ALT) or "url" in child_tags):
        return XmlDetectionResult(
            xml_format=XmlFormat.SITEMAP,
            confidence=1.0 if ns in (SITEMAP_NS, SITEMAP_NS_HTTP_ALT) else 0.85,
            reason="root_urlset",
            root_tag=tag,
            root_namespace=parsed.root_namespace,
            content_type=media_type,
        )

    if tag == "sitemapindex" and (ns in (SITEMAP_NS, SITEMAP_NS_HTTP_ALT) or "sitemap" in child_tags):
        return XmlDetectionResult(
            xml_format=XmlFormat.SITEMAP_INDEX,
            confidence=1.0 if ns in (SITEMAP_NS, SITEMAP_NS_HTTP_ALT) else 0.85,
            reason="root_sitemapindex",
            root_tag=tag,
            root_namespace=parsed.root_namespace,
            content_type=media_type,
        )

    # 2. RSS 2.0
    if tag == "rss" and "channel" in child_tags:
        version = (root.attrib.get("version") or "").strip()
        confidence = 1.0 if version.startswith("2") or media_type == "application/rss+xml" else 0.9
        return XmlDetectionResult(
            xml_format=XmlFormat.RSS2,
            confidence=confidence,
            reason=f"root_rss_version_{version or 'unspecified'}",
            root_tag=tag,
            root_namespace=parsed.root_namespace,
            content_type=media_type,
        )

    # 3. Atom 1.0
    if tag == "feed" and (ns == ATOM_NS or media_type == "application/atom+xml" or "entry" in child_tags):
        confidence = 1.0 if ns == ATOM_NS else 0.85
        return XmlDetectionResult(
            xml_format=XmlFormat.ATOM,
            confidence=confidence,
            reason="atom_ns" if ns == ATOM_NS else "root_feed_structure",
            root_tag=tag,
            root_namespace=parsed.root_namespace,
            content_type=media_type,
        )

    # 4. JATS scholarly article XML
    if tag == "article" and ("front" in child_tags or "body" in child_tags or "back" in child_tags):
        has_jats_marker = bool(
            root.attrib.get("article-type")
            or "jats" in (ns.lower())
            or "front" in child_tags
            and "body" in child_tags
        )
        confidence = 0.95 if has_jats_marker else 0.8
        return XmlDetectionResult(
            xml_format=XmlFormat.JATS,
            confidence=confidence,
            reason="root_article_with_jats_sections",
            root_tag=tag,
            root_namespace=parsed.root_namespace,
            content_type=media_type,
        )

    # 5. Generic XML fallback (never silently discard)
    if tag:
        return XmlDetectionResult(
            xml_format=XmlFormat.GENERIC_XML,
            confidence=0.6,
            reason="generic_xml_root",
            root_tag=tag,
            root_namespace=parsed.root_namespace,
            content_type=media_type,
        )

    return XmlDetectionResult(
        xml_format=XmlFormat.UNKNOWN,
        confidence=0.0,
        reason="unrecognized_xml",
        root_tag=tag,
        root_namespace=parsed.root_namespace,
        content_type=media_type,
    )
