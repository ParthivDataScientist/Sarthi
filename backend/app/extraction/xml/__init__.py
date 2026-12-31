"""Secure XML extraction foundation for SAARTHI Unified Extraction Engine."""

from app.extraction.xml.detector import XmlDetectionResult, XmlFormat, detect_xml_format
from app.extraction.xml.parser import ParsedXml, XmlParser
from app.extraction.xml.security import (
    ALLOWED_XML_CONTENT_TYPES,
    DEFAULT_XML_ACCEPT_HEADER,
    XmlFetcher,
    build_secure_xml_parser,
    element_namespace,
    is_allowed_xml_content_type,
    local_name,
)

from app.extraction.xml.sitemap import (
    SitemapDiscoverer,
    SitemapDiscoveryResult,
    SitemapUrlEntry,
)

__all__ = [
    "ALLOWED_XML_CONTENT_TYPES",
    "DEFAULT_XML_ACCEPT_HEADER",
    "ParsedXml",
    "SitemapDiscoverer",
    "SitemapDiscoveryResult",
    "SitemapUrlEntry",
    "XmlDetectionResult",
    "XmlFetcher",
    "XmlFormat",
    "XmlParser",
    "build_secure_xml_parser",
    "detect_xml_format",
    "element_namespace",
    "is_allowed_xml_content_type",
    "local_name",
]
