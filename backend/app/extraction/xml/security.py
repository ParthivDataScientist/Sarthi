"""XML security controls, safe lxml parser factory, and XML HTTP fetcher."""

from __future__ import annotations

import codecs
import re
from typing import Any

import httpx
from lxml import etree

from app.config import Settings
from app.extraction.errors import ExtractionError, ExtractionErrorCode
from app.extraction.fetcher import ArticleFetcher

ALLOWED_XML_CONTENT_TYPES: tuple[str, ...] = (
    "application/xml",
    "text/xml",
    "application/rss+xml",
    "application/atom+xml",
    "application/rdf+xml",
    "application/jats+xml",
)

# Non-document +xml media types that should not be accepted as XML feeds/articles.
BLOCKED_XML_MEDIA_TYPES: frozenset[str] = frozenset(
    {
        "image/svg+xml",
        "application/xhtml+xml",
    }
)

DEFAULT_XML_ACCEPT_HEADER = (
    "application/rss+xml, application/atom+xml, application/xml;q=0.9, "
    "text/xml;q=0.8, application/rdf+xml;q=0.7"
)

ALLOWED_XML_ENCODINGS: frozenset[str] = frozenset(
    {
        "utf-8",
        "utf8",
        "utf-8-sig",
        "utf-16",
        "utf16",
        "utf-16le",
        "utf-16be",
        "ascii",
        "us-ascii",
        "iso-8859-1",
        "latin-1",
        "latin1",
        "windows-1252",
        "cp1252",
    }
)

_CDATA_RE = re.compile(rb"<!\[CDATA\[.*?\]\]>", re.DOTALL)
_ENTITY_DECL_RE = re.compile(rb"<!\s*ENTITY\b", re.IGNORECASE)
_DOCTYPE_DECL_RE = re.compile(rb"<!\s*DOCTYPE\b[^>]*>", re.IGNORECASE | re.DOTALL)
_DOCTYPE_SAFE_PUBLIC_RE = re.compile(
    rb'<!\s*DOCTYPE\s+[a-zA-Z_][\w:.-]*\s+PUBLIC\s+["\'][^"\']+["\'](?:\s+["\'][^"\']+["\'])?\s*>',
    re.IGNORECASE | re.DOTALL,
)
_XML_DECL_ENCODING_RE = re.compile(
    rb'^\s*(?:\xef\xbb\xbf)?<\?xml[^>]*\bencoding\s*=\s*["\']([^"\']+)["\']',
    re.IGNORECASE,
)


def is_allowed_xml_content_type(content_type_header: str) -> tuple[bool, str]:
    """Validate HTTP Content-Type header for XML documents/feeds."""
    media_type = content_type_header.split(";", 1)[0].strip().lower()
    if not media_type:
        return True, "application/xml"
    if media_type in BLOCKED_XML_MEDIA_TYPES:
        return False, media_type
    if media_type in ALLOWED_XML_CONTENT_TYPES:
        return True, media_type
    if (media_type.startswith("application/") or media_type.startswith("text/")) and media_type.endswith("+xml"):
        return True, media_type
    return False, media_type


def local_name(tag: Any) -> str:
    """Return XML element local name without Clark-notation namespace, or '' for non-elements."""
    if not isinstance(tag, str):
        return ""
    if tag.startswith("{"):
        return tag.split("}", 1)[1]
    return tag


def element_namespace(tag: Any) -> str | None:
    """Return XML element namespace URI from Clark notation, or None if unqualified."""
    if not isinstance(tag, str) or not tag.startswith("{"):
        return None
    return tag[1:].split("}", 1)[0] or None


def build_secure_xml_parser(*, encoding: str | None = None) -> etree.XMLParser:
    """Construct a hardened lxml XMLParser that blocks XXE, DTD loading, and network access."""
    kwargs: dict[str, Any] = {
        "resolve_entities": False,
        "load_dtd": False,
        "no_network": True,
        "huge_tree": False,
        "collect_ids": False,
        "remove_comments": True,
        "recover": False,
    }
    if encoding:
        kwargs["encoding"] = encoding
    return etree.XMLParser(**kwargs)


def validate_xml_bytes(raw_bytes: bytes, *, max_bytes: int) -> str | None:
    """Run pre-parse security checks on raw XML bytes. Returns detected declared encoding."""
    if not raw_bytes or not raw_bytes.strip():
        raise ExtractionError(
            ExtractionErrorCode.PARSING_ERROR,
            "Received empty XML payload.",
            retryable=False,
            details={"reason": "empty_xml"},
        )

    if len(raw_bytes) > max_bytes:
        raise ExtractionError(
            ExtractionErrorCode.PARSING_ERROR,
            f"XML payload ({len(raw_bytes)} bytes) exceeds maximum allowed size ({max_bytes} bytes).",
            retryable=False,
            details={"reason": "oversized_xml", "size_bytes": len(raw_bytes), "max_bytes": max_bytes},
        )

    declared_encoding: str | None = None
    # Detect UTF-16 BOM before running byte-level ASCII regexes.
    if raw_bytes.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        declared_encoding = "utf-16"
        try:
            inspect_bytes = raw_bytes.decode("utf-16").encode("utf-8")
        except UnicodeDecodeError as exc:
            raise ExtractionError(
                ExtractionErrorCode.PARSING_ERROR,
                f"Invalid UTF-16 XML encoding: {exc}",
                retryable=False,
                details={"reason": "invalid_encoding"},
            ) from exc
    elif raw_bytes.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        raise ExtractionError(
            ExtractionErrorCode.PARSING_ERROR,
            "Unsupported UTF-32 XML encoding.",
            retryable=False,
            details={"reason": "unsupported_encoding", "encoding": "utf-32"},
        )
    else:
        inspect_bytes = raw_bytes
        if raw_bytes.startswith(codecs.BOM_UTF8):
            declared_encoding = "utf-8"

        match = _XML_DECL_ENCODING_RE.match(raw_bytes[:512])
        if match:
            enc = match.group(1).decode("ascii", errors="ignore").strip().lower()
            if enc not in ALLOWED_XML_ENCODINGS:
                raise ExtractionError(
                    ExtractionErrorCode.PARSING_ERROR,
                    f"Unsupported or unexpected XML encoding '{enc}'.",
                    retryable=False,
                    details={"reason": "unsupported_encoding", "encoding": enc},
                )
            declared_encoding = enc

    # Reject ENTITY declarations and unsafe DOCTYPE declarations outside CDATA sections
    # to block XXE, external SYSTEM DTDs, inline DTD subsets, and Billion Laughs.
    # Standard PUBLIC doctypes without an internal subset (e.g. NLM/JATS scholarly articles)
    # are permitted safely because lxml runs with load_dtd=False, resolve_entities=False, no_network=True.
    scrubbed = _CDATA_RE.sub(b"", inspect_bytes)
    if _ENTITY_DECL_RE.search(scrubbed):
        raise ExtractionError(
            ExtractionErrorCode.PARSING_ERROR,
            "Forbidden XML ENTITY declaration detected and blocked for security.",
            retryable=False,
            details={"reason": "forbidden_xml_declaration", "declaration": "ENTITY"},
        )

    for doctype_match in _DOCTYPE_DECL_RE.finditer(scrubbed):
        decl = doctype_match.group(0)
        if b"[" in decl or not _DOCTYPE_SAFE_PUBLIC_RE.fullmatch(decl):
            raise ExtractionError(
                ExtractionErrorCode.PARSING_ERROR,
                "Forbidden XML DOCTYPE declaration detected and blocked for security.",
                retryable=False,
                details={"reason": "forbidden_xml_declaration", "declaration": "DOCTYPE"},
            )

    return declared_encoding


def validate_xml_tree_limits(
    root: etree._Element,
    *,
    max_depth: int,
    max_elements: int,
) -> tuple[int, int]:
    """Iteratively enforce maximum nesting depth and element count. Returns (element_count, actual_max_depth)."""
    element_count = 0
    actual_max_depth = 0
    stack: list[tuple[etree._Element, int]] = [(root, 1)]

    while stack:
        node, depth = stack.pop()
        if not isinstance(node.tag, str):
            continue

        element_count += 1
        if depth > actual_max_depth:
            actual_max_depth = depth

        if depth > max_depth:
            raise ExtractionError(
                ExtractionErrorCode.PARSING_ERROR,
                f"XML nesting depth exceeds maximum allowed limit ({max_depth}).",
                retryable=False,
                details={"reason": "max_depth_exceeded", "max_depth": max_depth},
            )

        if element_count > max_elements:
            raise ExtractionError(
                ExtractionErrorCode.PARSING_ERROR,
                f"XML element count exceeds maximum allowed limit ({max_elements}).",
                retryable=False,
                details={"reason": "max_elements_exceeded", "max_elements": max_elements},
            )

        for child in node:
            if isinstance(child.tag, str):
                stack.append((child, depth + 1))

    return element_count, actual_max_depth


class XmlFetcher(ArticleFetcher):
    """HTTP fetcher for XML documents/feeds reusing ArticleFetcher SSRF, redirect, retry, and size guards."""

    def __init__(self, settings: Settings, *, client: httpx.AsyncClient | None = None) -> None:
        super().__init__(
            settings,
            client=client,
            allowed_content_types=ALLOWED_XML_CONTENT_TYPES,
            accept_header=DEFAULT_XML_ACCEPT_HEADER,
            default_content_type="application/xml",
        )

    def _validate_content_type(self, content_type_header: str) -> str:
        allowed, media_type = is_allowed_xml_content_type(content_type_header)
        if not allowed:
            raise ExtractionError(
                ExtractionErrorCode.UNSUPPORTED_CONTENT_TYPE,
                f"Unsupported content type '{media_type}'. Expected XML.",
                retryable=False,
                details={"content_type": media_type},
            )
        return media_type
