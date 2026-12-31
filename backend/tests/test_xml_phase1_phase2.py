"""Unit and security tests for Phase 1 (XML foundation/security/detector) and Phase 2 (RSS 2.0)."""

from __future__ import annotations

import httpx
import pytest
import respx

from app.config import Settings
from app.extraction.errors import ExtractionError, ExtractionErrorCode
from app.extraction.models import DocumentType, ElementType, ExtractionStatus, ProvenanceSource
from app.extraction.xml import (
    XmlFetcher,
    XmlFormat,
    XmlParser,
    detect_xml_format,
    is_allowed_xml_content_type,
)
from app.extraction.xml.adapters.rss import RssExtractionAdapter, parse_rss_datetime

SAMPLE_RSS_FEED = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"
     xmlns:content="http://purl.org/rss/1.0/modules/content/"
     xmlns:dc="http://purl.org/dc/elements/1.1/">
  <channel>
    <title>Chemical Industry Wire</title>
    <link>https://feeds.example.com/</link>
    <description>Daily updates on global specialty chemical markets.</description>
    <language>en-us</language>
    <item>
      <title>Bromine Producers Expand Coastal Capacity</title>
      <link>https://feeds.example.com/news/bromine-capacity?utm_source=rss</link>
      <guid isPermaLink="true">https://feeds.example.com/news/bromine-capacity</guid>
      <pubDate>Tue, 01 Dec 2026 09:30:00 GMT</pubDate>
      <dc:creator>Priya Nair</dc:creator>
      <category>Bromine</category>
      <category>Capacity</category>
      <enclosure url="https://feeds.example.com/media/bromine.mp3" type="audio/mpeg" length="12345" />
      <description><![CDATA[<p>Short summary of the bromine capacity expansion announcement.</p>]]></description>
      <content:encoded><![CDATA[
        <h2>Expansion Overview</h2>
        <p>Major coastal producers announced a phased expansion of bromine extraction facilities to meet rising flame-retardant and agrochemical demand across Asian and European industrial markets.</p>
        <p>Capital expenditure commitments are expected to support reliable contract supply throughout the next manufacturing cycle, improving inventory resilience for downstream specialty chemical buyers.</p>
        <ul>
          <li>Phase one increases annual output by 12,000 metric tons.</li>
          <li>Environmental compliance upgrades are included in the rollout.</li>
        </ul>
      ]]></content:encoded>
    </item>
    <item>
      <title>Caustic Soda Spot Market Update</title>
      <link>https://feeds.example.com/news/caustic-soda-update</link>
      <guid isPermaLink="false">item-caustic-2026-12-02</guid>
      <pubDate>not-a-valid-date</pubDate>
      <author>editor@example.com</author>
      <description>Caustic soda spot prices stabilized across major port hubs during the first week of December as regional chlor-alkali plants maintained steady operating rates and downstream alumina demand remained balanced.</description>
    </item>
    <item>
      <title>Empty Body Notice</title>
      <link>https://feeds.example.com/news/empty-notice</link>
      <guid>item-empty-1</guid>
    </item>
  </channel>
</rss>
"""

SAMPLE_ATOM_FEED = """<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>SAARTHI Atom Test</title>
  <entry>
    <title>Test Entry</title>
    <id>urn:uuid:1234</id>
  </entry>
</feed>
"""

SAMPLE_SITEMAP = """<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url><loc>https://example.com/article-1</loc></url>
</urlset>
"""

SAMPLE_SITEMAP_INDEX = """<?xml version="1.0" encoding="UTF-8"?>
<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <sitemap><loc>https://example.com/sitemap-news.xml</loc></sitemap>
</sitemapindex>
"""

SAMPLE_JATS = """<?xml version="1.0" encoding="UTF-8"?>
<article article-type="research-article">
  <front><article-meta><title-group><article-title>Sample JATS</article-title></title-group></article-meta></front>
  <body><sec><title>Intro</title><p>Text</p></sec></body>
</article>
"""

SAMPLE_GENERIC = """<?xml version="1.0" encoding="UTF-8"?>
<catalog xmlns:x="urn:example:catalog">
  <item id="1"><name>Widget</name></item>
</catalog>
"""


# ---------------------------------------------------------------------------
# Phase 1: Security & Parser
# ---------------------------------------------------------------------------

def test_xml_blocks_xxe_payload() -> None:
    xxe = b"""<?xml version="1.0"?>
    <!DOCTYPE foo [ <!ENTITY xxe SYSTEM "file:///etc/passwd"> ]>
    <rss version="2.0"><channel><title>&xxe;</title></channel></rss>"""
    parser = XmlParser()
    with pytest.raises(ExtractionError) as exc:
        parser.parse(xxe)
    assert exc.value.code == ExtractionErrorCode.PARSING_ERROR
    assert exc.value.details.get("reason") == "forbidden_xml_declaration"


def test_xml_blocks_external_dtd() -> None:
    dtd = b"""<?xml version="1.0"?>
    <!DOCTYPE rss SYSTEM "http://evil.example/external.dtd">
    <rss version="2.0"><channel><title>Bad</title></channel></rss>"""
    parser = XmlParser()
    with pytest.raises(ExtractionError) as exc:
        parser.parse(dtd)
    assert exc.value.code == ExtractionErrorCode.PARSING_ERROR
    assert exc.value.details.get("reason") == "forbidden_xml_declaration"


def test_xml_blocks_billion_laughs() -> None:
    bomb = b"""<?xml version="1.0"?>
    <!DOCTYPE lolz [
      <!ENTITY lol "lol">
      <!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;">
    ]>
    <root>&lol2;</root>"""
    parser = XmlParser()
    with pytest.raises(ExtractionError) as exc:
        parser.parse(bomb)
    assert exc.value.code == ExtractionErrorCode.PARSING_ERROR
    assert exc.value.details.get("reason") == "forbidden_xml_declaration"


def test_xml_allows_doctype_text_inside_cdata() -> None:
    xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel><title>Tech</title>
      <item><title>Security Note</title>
        <description><![CDATA[Never accept <!DOCTYPE foo SYSTEM "x"> in untrusted XML.]]></description>
      </item>
    </channel></rss>"""
    parsed = XmlParser().parse(xml)
    assert parsed.root_tag == "rss"


def test_xml_allows_safe_public_jats_doctype_without_loading_dtd() -> None:
    xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <!DOCTYPE article PUBLIC "-//NLM//DTD JATS (Z39.96) Article Authoring DTD v1.4 20241031//EN" "JATS-articleauthoring1-4.dtd">
    <article article-type="research-article" dtd-version="1.4">
      <front><article-meta><title-group><article-title>Sample JATS</article-title></title-group></article-meta></front>
      <body><sec><title>Intro</title><p>Body text.</p></sec></body>
    </article>"""
    parsed = XmlParser().parse(xml)
    assert parsed.root_tag == "article"


def test_xml_blocks_oversized_payload() -> None:
    parser = XmlParser(max_bytes=512)
    xml = b"<root>" + (b"a" * 1024) + b"</root>"
    with pytest.raises(ExtractionError) as exc:
        parser.parse(xml)
    assert exc.value.code == ExtractionErrorCode.PARSING_ERROR
    assert exc.value.details.get("reason") == "oversized_xml"


def test_xml_blocks_excessive_nesting() -> None:
    parser = XmlParser(max_depth=10)
    xml = (b"<a>" * 15) + b"x" + (b"</a>" * 15)
    with pytest.raises(ExtractionError) as exc:
        parser.parse(xml)
    assert exc.value.code == ExtractionErrorCode.PARSING_ERROR
    assert exc.value.details.get("reason") == "max_depth_exceeded"


def test_xml_blocks_excessive_elements() -> None:
    parser = XmlParser(max_elements=10)
    xml = b"<root>" + (b"<n/>" * 20) + b"</root>"
    with pytest.raises(ExtractionError) as exc:
        parser.parse(xml)
    assert exc.value.code == ExtractionErrorCode.PARSING_ERROR
    assert exc.value.details.get("reason") == "max_elements_exceeded"


def test_xml_blocks_malformed_and_empty() -> None:
    parser = XmlParser()
    for bad in (b"", b"   \n  ", b"<root><unclosed></root>"):
        with pytest.raises(ExtractionError) as exc:
            parser.parse(bad)
        assert exc.value.code == ExtractionErrorCode.PARSING_ERROR


def test_xml_blocks_unsupported_encoding() -> None:
    xml = b'<?xml version="1.0" encoding="utf-99"?><root>hello</root>'
    with pytest.raises(ExtractionError) as exc:
        XmlParser().parse(xml)
    assert exc.value.code == ExtractionErrorCode.PARSING_ERROR
    assert exc.value.details.get("reason") == "unsupported_encoding"


# ---------------------------------------------------------------------------
# Phase 1: Content-Type validation & XmlFetcher
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "header,expected",
    [
        ("application/xml", True),
        ("text/xml; charset=utf-8", True),
        ("application/rss+xml", True),
        ("application/atom+xml", True),
        ("application/vnd.custom+xml", True),
        ("text/html", False),
        ("application/pdf", False),
        ("application/xhtml+xml", False),
        ("image/svg+xml", False),
    ],
)
def test_xml_content_type_validation(header: str, expected: bool) -> None:
    allowed, _media = is_allowed_xml_content_type(header)
    assert allowed is expected


@pytest.mark.asyncio
@respx.mock
async def test_xml_fetcher_rejects_html_and_accepts_rss() -> None:
    settings = Settings(allow_private_ips=True, http_max_retries=0)
    html_url = "https://feeds.example.com/page.xml"
    rss_url = "https://feeds.example.com/rss.xml"
    respx.get(html_url).mock(return_value=httpx.Response(200, headers={"content-type": "text/html"}, text="<html></html>"))
    respx.get(rss_url).mock(
        return_value=httpx.Response(200, headers={"content-type": "application/rss+xml"}, text=SAMPLE_RSS_FEED)
    )
    fetcher = XmlFetcher(settings)
    try:
        with pytest.raises(ExtractionError) as exc:
            await fetcher.fetch_httpx(html_url)
        assert exc.value.code == ExtractionErrorCode.UNSUPPORTED_CONTENT_TYPE

        res = await fetcher.fetch_httpx(rss_url)
        assert res.content_type == "application/rss+xml"
        assert b"<rss" in res.raw_bytes
    finally:
        await fetcher.aclose()


# ---------------------------------------------------------------------------
# Phase 1: Format detection
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "xml_text,content_type,expected_format",
    [
        (SAMPLE_RSS_FEED, "application/rss+xml", XmlFormat.RSS2),
        (SAMPLE_ATOM_FEED, "application/atom+xml", XmlFormat.ATOM),
        (SAMPLE_SITEMAP, "application/xml", XmlFormat.SITEMAP),
        (SAMPLE_SITEMAP_INDEX, "application/xml", XmlFormat.SITEMAP_INDEX),
        (SAMPLE_JATS, "application/xml", XmlFormat.JATS),
        (SAMPLE_GENERIC, "text/xml", XmlFormat.GENERIC_XML),
    ],
)
def test_xml_format_detection(xml_text: str, content_type: str, expected_format: XmlFormat) -> None:
    parsed = XmlParser().parse(xml_text)
    detection = detect_xml_format(parsed, content_type=content_type)
    assert detection.xml_format == expected_format


# ---------------------------------------------------------------------------
# Phase 2: RSS 2.0 extraction
# ---------------------------------------------------------------------------

def test_parse_rss_datetime_variants() -> None:
    dt_rfc = parse_rss_datetime("Tue, 01 Dec 2026 09:30:00 GMT")
    assert dt_rfc is not None and dt_rfc.year == 2026 and dt_rfc.month == 12
    dt_iso = parse_rss_datetime("2026-12-01T09:30:00Z")
    assert dt_iso is not None and dt_iso.day == 1
    assert parse_rss_datetime("invalid-date") is None
    assert parse_rss_datetime(None) is None


def test_rss_extraction_content_encoded_fallback_and_metadata() -> None:
    settings = Settings(allow_private_ips=True, playwright_enabled=False)
    adapter = RssExtractionAdapter(settings)
    result = adapter.extract_from_bytes(
        feed_url="https://feeds.example.com/rss.xml",
        raw_bytes=SAMPLE_RSS_FEED.encode("utf-8"),
        content_type="application/rss+xml",
    )

    assert result.channel.title == "Chemical Industry Wire"
    assert result.channel.description == "Daily updates on global specialty chemical markets."
    assert result.channel.link == "https://feeds.example.com/"
    assert result.total_items == 3
    assert result.succeeded_count == 3
    assert result.failed_count == 0

    # Item 1: prefers content:encoded over description
    doc1 = result.documents[0]
    assert doc1.document_type == DocumentType.RSS_ITEM
    assert doc1.source.canonical_url == "https://feeds.example.com/news/bromine-capacity"
    assert doc1.source.publisher == "Chemical Industry Wire"
    assert doc1.metadata.title == "Bromine Producers Expand Coastal Capacity"
    assert doc1.metadata.author == ["Priya Nair"]
    assert doc1.metadata.published_at is not None
    assert doc1.metadata.tags == ["Bromine", "Capacity"]
    assert doc1.metadata.field_sources["title"] == ProvenanceSource.RSS
    assert doc1.metadata.structured_metadata["rss"]["content_source"] == "content:encoded"
    assert doc1.metadata.structured_metadata["rss"]["enclosures"][0]["url"] == "https://feeds.example.com/media/bromine.mp3"
    assert "phased expansion of bromine extraction facilities" in doc1.content.full_text
    assert any(el.type == ElementType.HEADING for el in doc1.content.elements)
    assert any(el.type == ElementType.LIST_ITEM for el in doc1.content.elements)
    assert doc1.extraction.status == ExtractionStatus.SUCCESS

    # Item 2: falls back to description, handles invalid pubDate gracefully
    doc2 = result.documents[1]
    assert doc2.document_type == DocumentType.RSS_ITEM
    assert doc2.metadata.published_at is None
    assert doc2.metadata.structured_metadata["rss"]["raw_pub_date"] == "not-a-valid-date"
    assert doc2.metadata.structured_metadata["rss"]["content_source"] == "description"
    assert "Caustic soda spot prices stabilized" in doc2.content.full_text
    assert doc2.metadata.author == ["editor@example.com"]
    assert doc2.extraction.status in (ExtractionStatus.PARTIAL, ExtractionStatus.SUCCESS)

    # Item 3: missing body but has title + link -> preserved as PARTIAL RSS signal
    doc3 = result.documents[2]
    assert doc3.extraction.status == ExtractionStatus.PARTIAL
    assert "empty_content" in (doc3.extraction.quality.issues if doc3.extraction.quality else [])


@pytest.mark.asyncio
@respx.mock
async def test_rss_extract_feed_single_http_request() -> None:
    settings = Settings(allow_private_ips=True, http_max_retries=0)
    feed_url = "https://feeds.example.com/rss.xml"
    route = respx.get(feed_url).mock(
        return_value=httpx.Response(200, headers={"content-type": "application/rss+xml"}, text=SAMPLE_RSS_FEED)
    )
    fetcher = XmlFetcher(settings)
    try:
        adapter = RssExtractionAdapter(settings, fetcher=fetcher)
        result = await adapter.extract_feed(feed_url)
        assert route.call_count == 1
        assert len(result.documents) == 3
        assert result.documents[0].document_type == DocumentType.RSS_ITEM
    finally:
        await fetcher.aclose()


def test_rss_adapter_rejects_non_rss_format() -> None:
    adapter = RssExtractionAdapter(Settings(allow_private_ips=True))
    with pytest.raises(ExtractionError) as exc:
        adapter.extract_from_bytes(
            feed_url="https://example.com/sitemap.xml",
            raw_bytes=SAMPLE_SITEMAP.encode("utf-8"),
        )
    assert exc.value.code == ExtractionErrorCode.PARSING_ERROR
    assert exc.value.details.get("detected_format") == XmlFormat.SITEMAP.value
