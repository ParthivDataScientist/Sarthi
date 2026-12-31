"""Format-specific XML extraction adapters."""

from app.extraction.xml.adapters.atom import (
    AtomExtractionAdapter,
    AtomFeedMeta,
    AtomFeedResult,
    AtomItemError,
)
from app.extraction.xml.adapters.generic import GenericXmlAdapter, GenericXmlConfig
from app.extraction.xml.adapters.jats import JatsExtractionAdapter
from app.extraction.xml.adapters.rss import (
    RssChannel,
    RssEnclosure,
    RssExtractionAdapter,
    RssFeedResult,
    RssItemError,
)

__all__ = [
    "AtomExtractionAdapter",
    "AtomFeedMeta",
    "AtomFeedResult",
    "AtomItemError",
    "GenericXmlAdapter",
    "GenericXmlConfig",
    "JatsExtractionAdapter",
    "RssChannel",
    "RssEnclosure",
    "RssExtractionAdapter",
    "RssFeedResult",
    "RssItemError",
]
