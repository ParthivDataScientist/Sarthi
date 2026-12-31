"""Unit tests for Phase 3 (Atom 1.0), Phase 4 (JATS XML), and Phase 5 (Generic XML)."""

from __future__ import annotations

import httpx
import pytest
import respx

from app.config import Settings
from app.extraction.errors import ExtractionError, ExtractionErrorCode
from app.extraction.models import DocumentType, ElementType, ExtractionStatus, ProvenanceSource
from app.extraction.xml import XmlFetcher, XmlFormat
from app.extraction.xml.adapters import (
    AtomExtractionAdapter,
    GenericXmlAdapter,
    GenericXmlConfig,
    JatsExtractionAdapter,
)

SAMPLE_ATOM_FEED = """<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xml:lang="en">
  <title>Specialty Chemicals Atom Feed</title>
  <subtitle>Research and supply updates</subtitle>
  <id>urn:uuid:saarthi-atom-feed-1</id>
  <updated>2026-12-02T12:00:00Z</updated>
  <link rel="self" href="https://atom.example.com/feed.xml" />
  <link rel="alternate" type="text/html" href="https://atom.example.com/" />

  <entry>
    <title>Lithium Carbonate Refining Throughput Rises</title>
    <id>urn:uuid:entry-1</id>
    <link rel="self" href="https://atom.example.com/entries/1.xml" />
    <link rel="alternate" type="text/html" href="https://atom.example.com/articles/lithium-refining?utm_source=atom" />
    <published>2026-12-01T10:00:00Z</published>
    <updated>2026-12-02T08:15:00Z</updated>
    <author><name>Ananya Rao</name></author>
    <author><name>Mark Lin</name></author>
    <category term="lithium" label="Lithium" />
    <category term="refining" />
    <summary>Short summary of lithium refining output.</summary>
    <content type="html"><![CDATA[
      <h2>Refining Capacity Update</h2>
      <p>Global lithium carbonate refining plants increased average throughput during November after commissioning new evaporation and purification modules across two industrial corridors.</p>
      <p>Battery-grade conversion efficiency improved steadily, helping stabilize contract deliveries to cathode manufacturers preparing for early next-year production schedules.</p>
    ]]></content>
  </entry>

  <entry>
    <title>Soda Ash Export Volumes Steady</title>
    <id>https://atom.example.com/articles/soda-ash-exports</id>
    <updated>not-a-valid-date</updated>
    <author><name>Market Desk</name></author>
    <summary>Soda ash export shipments remained steady across key Mediterranean and Asian maritime hubs as glass manufacturing demand matched seasonal expectations and port congestion eased.</summary>
  </entry>

  <entry>
    <title>Empty Entry</title>
    <id>urn:uuid:entry-empty</id>
    <link rel="alternate" href="https://atom.example.com/articles/empty" />
  </entry>
</feed>
"""

SAMPLE_JATS_ARTICLE = """<?xml version="1.0" encoding="UTF-8"?>
<article xmlns:xlink="http://www.w3.org/1999/xlink" article-type="research-article" xml:lang="en">
  <front>
    <journal-meta>
      <journal-title-group>
        <journal-title>Journal of Industrial Chemistry</journal-title>
      </journal-title-group>
    </journal-meta>
    <article-meta>
      <article-id pub-id-type="doi">10.1234/jic.2026.0042</article-id>
      <title-group>
        <article-title>Catalytic Optimization of Bromine Recovery in Brine Streams</article-title>
      </title-group>
      <contrib-group>
        <contrib contrib-type="author">
          <name>
            <surname>Patel</surname>
            <given-names>Meera</given-names>
          </name>
        </contrib>
        <contrib contrib-type="author">
          <string-name>Dr. Kenji Sato</string-name>
        </contrib>
      </contrib-group>
      <aff id="aff1">Department of Chemical Engineering, Institute of Process Science</aff>
      <pub-date pub-type="epub">
        <day>15</day>
        <month>11</month>
        <year>2026</year>
      </pub-date>
      <kwd-group>
        <kwd>bromine recovery</kwd>
        <kwd>catalysis</kwd>
      </kwd-group>
      <abstract>
        <p>This study evaluates continuous catalytic oxidation for improving bromine recovery from low-concentration industrial brine streams while reducing energy intensity and downstream waste.</p>
      </abstract>
    </article-meta>
  </front>
  <body>
    <sec id="s1">
      <title>Introduction</title>
      <p>Efficient halogen recovery from natural and byproduct brines is essential for sustainable flame-retardant and pharmaceutical intermediate manufacturing.</p>
      <sec id="s1-1">
        <title>Process Background</title>
        <p>Conventional steaming-out processes require elevated thermal inputs and strict corrosion controls to maintain reliable separation efficiency.</p>
      </sec>
    </sec>
    <sec id="s2">
      <title>Results</title>
      <p>Pilot reactor trials demonstrated consistent recovery gains across three feed concentration regimes.</p>
      <table-wrap id="tab1">
        <label>Table 1</label>
        <caption><p>Bromine recovery yield by temperature.</p></caption>
        <table>
          <thead><tr><th>Temperature (C)</th><th>Yield (%)</th></tr></thead>
          <tbody>
            <tr><td>65</td><td>89.4</td></tr>
            <tr><td>80</td><td>94.2</td></tr>
          </tbody>
        </table>
      </table-wrap>
      <fig id="fig1">
        <label>Figure 1</label>
        <caption><p>Yield curve across continuous reactor residence times.</p></caption>
        <graphic xlink:href="fig1-yield.png" />
      </fig>
    </sec>
  </body>
  <back>
    <ref-list>
      <ref id="r1">
        <label>1</label>
        <mixed-citation>Smith A. Advances in Halogen Recovery. Chem Eng J. 2024. <pub-id pub-id-type="doi">10.1000/ref1</pub-id></mixed-citation>
      </ref>
    </ref-list>
  </back>
</article>
"""

SAMPLE_GENERIC_XML = """<?xml version="1.0" encoding="UTF-8"?>
<report xmlns:m="urn:saarthi:meta" version="1.2">
  <m:title>Quarterly Specialty Chemical Trade Brief</m:title>
  <m:author>Trade Research Team</m:author>
  <m:date>2026-12-01T00:00:00Z</m:date>
  <custom_metric unit="percent">14.5</custom_metric>
  <tags>
    <category>exports</category>
    <category>chemicals</category>
  </tags>
  <notes><![CDATA[Raw feed notes with <brackets> preserved accurately.]]></notes>
  <summary>Exports rose sharply with <highlight>bromine derivatives</highlight> leading quarterly volume growth across regional ports.</summary>
  <item sku="A1">Industrial grade bromine drums shipped to Antwerp port terminal.</item>
  <item sku="B2">Refined caustic soda flakes dispatched for alumina processing facilities.</item>
</report>
"""


# ---------------------------------------------------------------------------
# Phase 3: Atom 1.0
# ---------------------------------------------------------------------------

def test_atom_extraction_namespaces_content_and_fallback() -> None:
    settings = Settings(allow_private_ips=True, playwright_enabled=False)
    adapter = AtomExtractionAdapter(settings)
    result = adapter.extract_from_bytes(
        feed_url="https://atom.example.com/feed.xml",
        raw_bytes=SAMPLE_ATOM_FEED.encode("utf-8"),
        content_type="application/atom+xml",
    )

    assert result.feed.title == "Specialty Chemicals Atom Feed"
    assert result.feed.subtitle == "Research and supply updates"
    assert result.feed.link == "https://atom.example.com/"
    assert result.total_items == 3
    assert result.succeeded_count == 3
    assert result.failed_count == 0

    # Entry 1: alternate HTML link preferred over self, content preferred over summary
    e1 = result.documents[0]
    assert e1.document_type == DocumentType.RSS_ITEM
    assert e1.source.canonical_url == "https://atom.example.com/articles/lithium-refining"
    assert e1.metadata.title == "Lithium Carbonate Refining Throughput Rises"
    assert e1.metadata.author == ["Ananya Rao", "Mark Lin"]
    assert e1.metadata.tags == ["lithium", "refining"]
    assert e1.metadata.published_at is not None
    assert e1.metadata.updated_at is not None
    assert e1.metadata.field_sources["title"] == ProvenanceSource.ATOM
    assert e1.metadata.structured_metadata["atom"]["content_source"] == "content"
    assert "lithium carbonate refining plants" in e1.content.full_text.lower()
    assert any(el.type == ElementType.HEADING for el in e1.content.elements)
    assert e1.extraction.status == ExtractionStatus.SUCCESS

    # Entry 2: summary fallback + invalid date tolerated
    e2 = result.documents[1]
    assert e2.source.canonical_url == "https://atom.example.com/articles/soda-ash-exports"
    assert e2.metadata.updated_at is None
    assert e2.metadata.structured_metadata["atom"]["raw_updated"] == "not-a-valid-date"
    assert e2.metadata.structured_metadata["atom"]["content_source"] == "summary"
    assert "Soda ash export shipments" in e2.content.full_text

    # Entry 3: missing body but has title + link -> preserved as PARTIAL RSS signal
    e3 = result.documents[2]
    assert e3.extraction.status == ExtractionStatus.PARTIAL


@pytest.mark.asyncio
@respx.mock
async def test_atom_extract_feed_single_request() -> None:
    settings = Settings(allow_private_ips=True, http_max_retries=0)
    url = "https://atom.example.com/feed.xml"
    route = respx.get(url).mock(
        return_value=httpx.Response(200, headers={"content-type": "application/atom+xml"}, text=SAMPLE_ATOM_FEED)
    )
    fetcher = XmlFetcher(settings)
    try:
        res = await AtomExtractionAdapter(settings, fetcher=fetcher).extract_feed(url)
        assert route.call_count == 1
        assert len(res.documents) == 3
    finally:
        await fetcher.aclose()


def test_atom_adapter_rejects_wrong_format() -> None:
    adapter = AtomExtractionAdapter(Settings(allow_private_ips=True))
    with pytest.raises(ExtractionError) as exc:
        adapter.extract_from_bytes(
            feed_url="https://example.com/jats.xml",
            raw_bytes=SAMPLE_JATS_ARTICLE.encode("utf-8"),
        )
    assert exc.value.code == ExtractionErrorCode.PARSING_ERROR
    assert exc.value.details.get("detected_format") == XmlFormat.JATS.value


# ---------------------------------------------------------------------------
# Phase 4: JATS XML
# ---------------------------------------------------------------------------

def test_jats_extraction_preserves_structure_order_and_metadata() -> None:
    settings = Settings(allow_private_ips=True, playwright_enabled=False)
    doc = JatsExtractionAdapter(settings).extract_from_bytes(
        source_url="https://journals.example.org/articles/jic-2026-0042.xml",
        raw_bytes=SAMPLE_JATS_ARTICLE.encode("utf-8"),
        content_type="application/xml",
    )

    assert doc.document_type == DocumentType.RESEARCH_PAPER
    assert doc.metadata.title == "Catalytic Optimization of Bromine Recovery in Brine Streams"
    assert doc.source.publisher == "Journal of Industrial Chemistry"
    assert doc.metadata.author == ["Meera Patel", "Dr. Kenji Sato"]
    assert doc.metadata.published_at is not None and doc.metadata.published_at.year == 2026
    assert doc.metadata.tags == ["bromine recovery", "catalysis"]
    assert doc.metadata.field_sources["title"] == ProvenanceSource.JATS

    jats = doc.metadata.structured_metadata["jats"]
    assert jats["doi"] == "10.1234/jic.2026.0042"
    assert jats["journal_title"] == "Journal of Industrial Chemistry"
    assert len(jats["affiliations"]) == 1
    assert jats["reference_count"] == 1
    assert jats["references"][0]["doi"] == "10.1000/ref1"

    # Logical reading order preserved
    types = [el.type for el in doc.content.elements]
    assert ElementType.HEADING in types
    assert ElementType.PARAGRAPH in types
    assert ElementType.TABLE in types
    assert ElementType.IMAGE in types
    assert ElementType.CAPTION in types

    headings = [el.text for el in doc.content.elements if el.type == ElementType.HEADING]
    assert headings == ["Abstract", "Introduction", "Process Background", "Results"]
    table_el = next(el for el in doc.content.elements if el.type == ElementType.TABLE)
    assert "94.2" in (table_el.text or "")
    fig_el = next(el for el in doc.content.elements if el.type == ElementType.IMAGE)
    assert fig_el.attributes.get("href") == "fig1-yield.png"
    assert doc.extraction.status == ExtractionStatus.SUCCESS


# ---------------------------------------------------------------------------
# Phase 5: Generic XML
# ---------------------------------------------------------------------------

def test_generic_xml_preserves_namespaces_attributes_repeated_cdata_and_mixed_content() -> None:
    settings = Settings(allow_private_ips=True, playwright_enabled=False)
    adapter = GenericXmlAdapter(settings, config=GenericXmlConfig(document_type=DocumentType.WEBPAGE))
    doc = adapter.extract_from_bytes(
        source_url="https://data.example.org/reports/q4-trade.xml",
        raw_bytes=SAMPLE_GENERIC_XML.encode("utf-8"),
        content_type="application/xml",
    )

    assert doc.document_type == DocumentType.WEBPAGE
    assert doc.metadata.title == "Quarterly Specialty Chemical Trade Brief"
    assert doc.metadata.author == ["Trade Research Team"]
    assert doc.metadata.published_at is not None
    assert doc.metadata.tags == ["exports", "chemicals"]
    assert doc.metadata.field_sources["title"] == ProvenanceSource.XML

    xml_meta = doc.metadata.structured_metadata["xml"]
    assert xml_meta["namespaces"]["m"] == "urn:saarthi:meta"

    # Unknown fields are NOT discarded — preserved in tree
    children = xml_meta["tree"]["children"]
    assert children["custom_metric"]["text"] == "14.5"
    assert children["custom_metric"]["attributes"]["unit"] == "percent"

    # Repeated <item> elements preserved as a list
    assert isinstance(children["item"], list) and len(children["item"]) == 2
    assert children["item"][0]["attributes"]["sku"] == "A1"
    assert children["item"][1]["attributes"]["sku"] == "B2"

    # CDATA preserved accurately
    assert "<brackets>" in children["notes"]["text"]

    # Mixed content preserved in reading order
    assert "mixed_content" in children["summary"]
    assert "Exports rose sharply with bromine derivatives leading quarterly volume growth" in doc.content.full_text
