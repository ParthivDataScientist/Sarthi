"""Secure XML parser built on lxml with size, depth, encoding, and XXE protections."""

from __future__ import annotations

from dataclasses import dataclass, field

from lxml import etree

from app.config import Settings
from app.extraction.errors import ExtractionError, ExtractionErrorCode
from app.extraction.xml.security import (
    build_secure_xml_parser,
    element_namespace,
    local_name,
    validate_xml_bytes,
    validate_xml_tree_limits,
)


@dataclass(slots=True)
class ParsedXml:
    """Securely parsed XML document tree and structural metadata."""

    root: etree._Element
    raw_bytes: bytes
    raw_text: str
    encoding: str
    root_tag: str
    root_namespace: str | None
    namespaces: dict[str, str] = field(default_factory=dict)
    element_count: int = 0
    max_depth: int = 0


class XmlParser:
    """Parses raw XML bytes or strings using a hardened lxml parser."""

    def __init__(
        self,
        *,
        max_bytes: int = 5 * 1024 * 1024,
        max_depth: int = 64,
        max_elements: int = 50_000,
    ) -> None:
        self._max_bytes = max_bytes
        self._max_depth = max_depth
        self._max_elements = max_elements

    @classmethod
    def from_settings(cls, settings: Settings) -> XmlParser:
        return cls(
            max_bytes=settings.xml_max_bytes,
            max_depth=settings.xml_max_depth,
            max_elements=settings.xml_max_elements,
        )

    def parse(self, data: bytes | str) -> ParsedXml:
        if isinstance(data, str):
            raw_bytes = data.encode("utf-8", errors="replace")
        elif isinstance(data, (bytes, bytearray)):
            raw_bytes = bytes(data)
        else:
            raise ExtractionError(
                ExtractionErrorCode.PARSING_ERROR,
                "XML input must be bytes or str.",
                retryable=False,
                details={"reason": "invalid_input_type"},
            )

        declared_encoding = validate_xml_bytes(raw_bytes, max_bytes=self._max_bytes)

        # Strip UTF-8 BOM if present so lxml parses declarations cleanly.
        parse_bytes = raw_bytes[3:] if raw_bytes.startswith(b"\xef\xbb\xbf") else raw_bytes
        parser = build_secure_xml_parser(encoding=declared_encoding)

        try:
            root = etree.fromstring(parse_bytes, parser=parser)
        except etree.XMLSyntaxError as exc:
            raise ExtractionError(
                ExtractionErrorCode.PARSING_ERROR,
                f"Malformed XML: {exc}",
                retryable=False,
                details={"reason": "malformed_xml"},
            ) from exc
        except Exception as exc:
            raise ExtractionError(
                ExtractionErrorCode.PARSING_ERROR,
                f"Failed to parse XML: {exc}",
                retryable=False,
                details={"reason": "xml_parse_error"},
            ) from exc

        element_count, max_depth = validate_xml_tree_limits(
            root,
            max_depth=self._max_depth,
            max_elements=self._max_elements,
        )

        # Collect declared prefix -> URI mappings (excluding None default key)
        nsmap: dict[str, str] = {
            prefix: uri for prefix, uri in (root.nsmap or {}).items() if prefix and uri
        }
        effective_encoding = declared_encoding or "utf-8"
        raw_text = raw_bytes.decode(effective_encoding, errors="replace")

        return ParsedXml(
            root=root,
            raw_bytes=raw_bytes,
            raw_text=raw_text,
            encoding=effective_encoding,
            root_tag=local_name(root.tag).lower(),
            root_namespace=element_namespace(root.tag),
            namespaces=nsmap,
            element_count=element_count,
            max_depth=max_depth,
        )
