"""Tests for RSS-specific validation, classification, MRSS media, and automatic article enrichment."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

from app.config import Settings
from app.extraction.adapters.article import ArticleExtractionAdapter
from app.extraction.dedup import DedupDecision, DedupDecisionKind, ExistingDocumentRecord
from app.extraction.fetcher import ArticleFetcher
from app.extraction.models import (
    ArticleMetadata,
    CanonicalDocument,
    DocumentContent,
    DocumentType,
    EnrichmentStatus,
    ExtractionInfo,
    ExtractionStatus,
    ExtractXmlOptions,
    SourceInfo,
)
from app.extraction.service import ExtractionService
from app.extraction.storage import RawSnapshotStore
from app.extraction.url_security import normalize_url
from app.extraction.validator import DocumentValidator
from app.extraction.xml import XmlFetcher
from app.extraction.xml.adapters.rss import RssExtractionAdapter
from app.extraction.xml.enrichment import classify_rss_item, enrich_single_rss_item
from app.observability import ExtractionMetrics

MIXED_RSS_FEED = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:media="http://search.yahoo.com/mrss/">
  <channel>
    <title>Industry Signal Feed</title>
    <link>https://news.example.org/</link>
    <description>Global industrial news signals.</description>
    <language>en-gb</language>
    <item>
      <title>Company announces a major expansion</title>
      <description>The company plans to expand manufacturing capacity.</description>
      <link>https://news.example.org/story/expansion?at_campaign=rss&amp;at_medium=RSS</link>
      <guid>guid-expansion-1</guid>
      <pubDate>Wed, 30 Dec 2026 10:00:00 GMT</pubDate>
      <media:thumbnail url="https://news.example.org/thumbs/exp.jpg" width="400" height="225" />
    </item>
    <item>
      <title>Watch: New plant tour highlights</title>
      <description>Short video walkthrough of the coastal facility.</description>
      <link>https://news.example.org/videos/plant-tour</link>
      <guid>guid-video-1</guid>
      <media:content url="https://news.example.org/media/tour.mp4" medium="video" type="video/mp4" />
    </item>
    <item>
      <title>Partner Spotlight: Summit Registration</title>
      <description>Register now for the upcoming trade summit.</description>
      <link>https://news.example.org/sponsored/summit-2027</link>
      <guid>guid-promo-1</guid>
      <category>Sponsored</category>
    </item>
    <item>
      <title>Unreachable partner bulletin</title>
      <description>Short summary preserved even if the webpage fails.</description>
      <link>https://news.example.org/story/broken-link</link>
      <guid>guid-broken-1</guid>
    </item>
  </channel>
</rss>
"""


class _MemoryRepo:
    def __init__(self) -> None:
        self.docs: dict[str, CanonicalDocument] = {}
        self.versions: dict[str, list[CanonicalDocument]] = {}
        self.by_url: dict[str, str] = {}
        self.by_guid: dict[str, str] = {}
        self.jobs: dict[int, dict[str, Any]] = {}
        self._next_job = 1

    def create_or_get_job(self, *, url: str, idempotency_key: str, options: dict[str, Any], kind: str | None = None):
        jid = self._next_job
        self._next_job += 1
        job = {
            "id": jid,
            "kind": kind or "extract_article",
            "status": "queued",
            "payload": {"url": url, "options": options},
            "attempts": 0,
            "max_attempts": 5,
            "last_error_code": None,
            "created_at": datetime.now(timezone.utc),
            "finished_at": None,
        }
        self.jobs[jid] = job
        return job

    def claim_specific_job(self, job_id: int):
        j = self.jobs[job_id]
        j["status"] = "running"
        j["attempts"] += 1
        return j, "tok"

    def finish_job(self, job_id: int, token: str, *, error_code: str | None = None):
        j = self.jobs[job_id]
        j["status"] = "failed" if error_code else "succeeded"
        j["last_error_code"] = error_code
        j["finished_at"] = datetime.now(timezone.utc)
        return j

    def get_or_create_processing_version(self) -> str:
        return "pv-test"

    def find_existing_by_url(self, canonical_url: str) -> ExistingDocumentRecord | None:
        did = self.by_url.get(canonical_url)
        if not did:
            return None
        d = self.docs[did]
        return ExistingDocumentRecord(did, d.source.canonical_url, d.extraction.version_no or 1, d.extraction.content_sha256)

    def find_existing_by_rss_guid(self, guid: str) -> ExistingDocumentRecord | None:
        did = self.by_guid.get(guid)
        if not did:
            return None
        d = self.docs[did]
        return ExistingDocumentRecord(did, d.source.canonical_url, d.extraction.version_no or 1, d.extraction.content_sha256)

    def get_rss_item_state(self, document_id: str) -> dict[str, Any] | None:
        vers = self.versions.get(document_id) or []
        rss_vers = [v for v in vers if v.document_type == DocumentType.RSS_ITEM]
        has_article = any(
            v.document_type == DocumentType.ARTICLE
            and v.extraction.status in (ExtractionStatus.SUCCESS, ExtractionStatus.PARTIAL)
            for v in vers
        )
        if not rss_vers and not has_article:
            return None
        latest_rss = rss_vers[-1] if rss_vers else None
        return {
            "rss_version_no": latest_rss.extraction.version_no if latest_rss else None,
            "rss_clean_sha256": latest_rss.extraction.content_sha256 if latest_rss else None,
            "enrichment": latest_rss.metadata.structured_metadata.get("enrichment") if latest_rss else None,
            "has_article_version": has_article,
        }

    def find_existing_by_hash(self, content_sha256: str, *, exclude_document_id: str | None = None):
        return None

    def get_document(self, document_id: str) -> CanonicalDocument | None:
        return self.docs.get(document_id)

    def update_extraction_output(self, document_id: str, doc: CanonicalDocument) -> None:
        vers = self.versions.get(document_id) or []
        for idx, v in enumerate(vers):
            if v.document_type == DocumentType.RSS_ITEM:
                vers[idx] = doc.model_copy(deep=True)
        if self.docs.get(document_id) and self.docs[document_id].document_type == DocumentType.RSS_ITEM:
            self.docs[document_id] = doc

    def persist_document(
        self,
        *,
        doc: CanonicalDocument,
        decision: DedupDecision,
        raw_object_key: str,
        job_id: int | None,
        processing_version_id: str,
        license_code: str,
    ) -> CanonicalDocument:
        if decision.kind == DedupDecisionKind.EXACT_DUPLICATE and decision.existing_document_id:
            doc.document_id = decision.existing_document_id
            doc.extraction.status = ExtractionStatus.DUPLICATE
            doc.extraction.version_no = decision.next_version_no
            return doc
        if decision.kind == DedupDecisionKind.UPDATED_VERSION and decision.existing_document_id:
            doc.document_id = decision.existing_document_id
        doc.extraction.version_no = decision.next_version_no
        self.docs[doc.document_id] = doc
        self.versions.setdefault(doc.document_id, []).append(doc.model_copy(deep=True))
        self.by_url[doc.source.canonical_url] = doc.document_id
        guid = (doc.metadata.structured_metadata.get("rss") or {}).get("guid")
        if guid:
            self.by_guid[str(guid)] = doc.document_id
        return doc


# ---------------------------------------------------------------------------
# RSS Validation vs HTML Validation
# ---------------------------------------------------------------------------

def test_rss_short_description_preserved_while_html_threshold_unchanged() -> None:
    settings = Settings(allow_private_ips=True, min_content_chars=120, min_full_content_chars=300)
    validator = DocumentValidator(settings)

    short_text = "The company plans to expand manufacturing capacity."
    rss_doc = CanonicalDocument(
        document_id="rss-1",
        document_type=DocumentType.RSS_ITEM,
        source=SourceInfo(
            source_url="https://news.example.org/rss.xml",
            canonical_url="https://news.example.org/story/1",
            domain="news.example.org",
        ),
        metadata=ArticleMetadata(title="Expansion Announced", description=short_text),
        content=DocumentContent(full_text=short_text),
        extraction=ExtractionInfo(method="rss2", status=ExtractionStatus.PARTIAL),
    )
    assert validator.validate(rss_doc).extraction.status == ExtractionStatus.PARTIAL

    html_doc = rss_doc.model_copy(deep=True)
    html_doc.document_type = DocumentType.ARTICLE
    assert validator.validate(html_doc).extraction.status == ExtractionStatus.FAILED


def test_tracking_prefix_at_stripped_from_canonical_url() -> None:
    raw = "https://news.example.org/story/expansion?at_campaign=rss&at_medium=RSS&keep=1"
    assert normalize_url(raw) == "https://news.example.org/story/expansion?keep=1"


# ---------------------------------------------------------------------------
# Content Classification & MRSS Media
# ---------------------------------------------------------------------------

def test_rss_classification_and_mrss_media_extraction() -> None:
    settings = Settings(allow_private_ips=True, playwright_enabled=False)
    res = RssExtractionAdapter(settings).extract_from_bytes(
        feed_url="https://news.example.org/rss.xml",
        raw_bytes=MIXED_RSS_FEED.encode("utf-8"),
        content_type="application/rss+xml",
    )
    assert len(res.documents) == 4

    c_article = classify_rss_item(res.documents[0])
    assert c_article.content_class == "article" and c_article.eligible is True
    assert res.documents[0].metadata.structured_metadata["rss"]["media"][0]["kind"] == "thumbnail"

    c_video = classify_rss_item(res.documents[1])
    assert c_video.content_class == "video" and c_video.eligible is False

    c_promo = classify_rss_item(res.documents[2])
    assert c_promo.content_class == "promotional" and c_promo.eligible is False


# ---------------------------------------------------------------------------
# End-to-End RSS + Automatic Article Enrichment
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
@respx.mock
async def test_service_rss_auto_enrichment_preserves_original_signals(tmp_path: Path, sample_html: str) -> None:
    settings = Settings(
        allow_private_ips=True,
        playwright_enabled=False,
        http_max_retries=0,
        rss_enrichment_enabled=True,
        rss_enrichment_concurrency=2,
    )
    feed_url = "https://news.example.org/rss.xml"
    exp_url = "https://news.example.org/story/expansion"
    broken_url = "https://news.example.org/story/broken-link"

    respx.get(feed_url).mock(
        return_value=httpx.Response(200, headers={"content-type": "application/rss+xml"}, text=MIXED_RSS_FEED)
    )
    article_route = respx.get(exp_url).mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "text/html"},
            text=sample_html.replace("https://news.example.com/markets/bromine-supply-q4?utm_source=rss", exp_url),
        )
    )
    respx.get(broken_url).mock(return_value=httpx.Response(500, headers={"content-type": "text/html"}, text="err"))

    repo = _MemoryRepo()
    xml_fetcher = XmlFetcher(settings)
    article_fetcher = ArticleFetcher(settings)
    try:
        service = ExtractionService(
            settings=settings,
            adapter=ArticleExtractionAdapter(settings, article_fetcher),
            repository=repo,  # type: ignore[arg-type]
            snapshot_store=RawSnapshotStore(tmp_path),
            metrics=ExtractionMetrics(),
            xml_fetcher=xml_fetcher,
        )
        job = service.enqueue_xml(feed_url, ExtractXmlOptions(sync=True))
        resp = await service.run_xml_job(job["id"])

        assert resp.status == "succeeded"
        assert resp.processed_count == 4
        assert resp.succeeded_count == 4
        assert resp.failed_count == 0
        assert resp.enrichment_succeeded_count == 1
        assert resp.enrichment_failed_count == 1
        assert resp.enrichment_not_applicable_count == 2
        assert article_route.call_count == 1

        # Verify broken-link RSS item stayed valid & retained original description
        broken_summary = next(i for i in resp.items if i.canonical_url == broken_url)
        assert broken_summary.status == ExtractionStatus.PARTIAL
        assert broken_summary.enrichment_status == EnrichmentStatus.FAILED
        broken_doc = repo.get_document(broken_summary.document_id or "")
        assert broken_doc is not None
        assert broken_doc.metadata.description == "Short summary preserved even if the webpage fails."

        # Retry enrichment after the broken page recovers
        respx.get(broken_url).mock(
            return_value=httpx.Response(
                200,
                headers={"content-type": "text/html"},
                text=sample_html.replace("https://news.example.com/markets/bromine-supply-q4?utm_source=rss", broken_url),
            )
        )
        retry_res = await service.retry_rss_enrichment(broken_summary.document_id or "")
        assert retry_res is not None
        assert retry_res["enrichment"]["status"] == EnrichmentStatus.SUCCEEDED.value
    finally:
        await xml_fetcher.aclose()
        await article_fetcher.aclose()


# ---------------------------------------------------------------------------
# Audit Regression Tests (Fixes 1-4)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
@respx.mock
async def test_repeated_feed_run_preserves_article_version_and_skips_http_refetch(tmp_path: Path, sample_html: str) -> None:
    single_rss = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <title>Test Wire</title><link>https://wire.example.org/</link><description>Wire</description>
      <item>
        <title>Bromine Expansion Story</title>
        <description>Short summary of bromine expansion news.</description>
        <link>https://wire.example.org/news/bromine-expansion</link>
        <guid>guid-bromine-repeat-1</guid>
      </item>
    </channel></rss>"""

    settings = Settings(allow_private_ips=True, playwright_enabled=False, http_max_retries=0, rss_enrichment_enabled=True)
    feed_url = "https://wire.example.org/rss.xml"
    art_url = "https://wire.example.org/news/bromine-expansion"

    respx.get(feed_url).mock(return_value=httpx.Response(200, headers={"content-type": "application/rss+xml"}, text=single_rss))
    art_route = respx.get(art_url).mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "text/html"},
            text=sample_html.replace("https://news.example.com/markets/bromine-supply-q4?utm_source=rss", art_url),
        )
    )

    repo = _MemoryRepo()
    xml_fetcher = XmlFetcher(settings)
    article_fetcher = ArticleFetcher(settings)
    try:
        service = ExtractionService(
            settings=settings,
            adapter=ArticleExtractionAdapter(settings, article_fetcher),
            repository=repo,  # type: ignore[arg-type]
            snapshot_store=RawSnapshotStore(tmp_path),
            metrics=ExtractionMetrics(),
            xml_fetcher=xml_fetcher,
        )
        # First run: v1 rss_item + v2 enriched article
        j1 = service.enqueue_xml(feed_url, ExtractXmlOptions(sync=True))
        r1 = await service.run_xml_job(j1["id"])
        assert r1.succeeded_count == 1
        assert r1.enrichment_succeeded_count == 1
        assert art_route.call_count == 1
        doc_id = r1.items[0].document_id or ""
        assert len(repo.versions[doc_id]) == 2
        assert repo.get_document(doc_id).document_type == DocumentType.ARTICLE

        # Second run: must NOT add v3 rss_item, must NOT downgrade v2 article, must NOT refetch article!
        j2 = service.enqueue_xml(feed_url, ExtractXmlOptions(sync=True, force_refresh=True))
        r2 = await service.run_xml_job(j2["id"])
        assert r2.duplicate_count == 1
        assert r2.succeeded_count == 0
        assert r2.enrichment_succeeded_count == 1
        assert art_route.call_count == 1  # Zero redundant HTTP requests!
        assert len(repo.versions[doc_id]) == 2
        assert repo.get_document(doc_id).document_type == DocumentType.ARTICLE
    finally:
        await xml_fetcher.aclose()
        await article_fetcher.aclose()


def test_generic_media_classification_prefetch_and_postfetch() -> None:
    from app.extraction.xml.enrichment import detect_media_from_page_metadata

    # Pre-fetch: generic episode path blocked without publisher hardcoding
    ep_doc = CanonicalDocument(
        document_id="ep-1",
        document_type=DocumentType.RSS_ITEM,
        source=SourceInfo(source_url="https://media.example.org/rss.xml", canonical_url="https://media.example.org/shows/episode/abc123", domain="media.example.org"),
        metadata=ArticleMetadata(title="Evening Episode", structured_metadata={"rss": {"link": "https://media.example.org/shows/episode/abc123"}}),
        content=DocumentContent(full_text="Watch this episode."),
        extraction=ExtractionInfo(method="rss2", status=ExtractionStatus.PARTIAL),
    )
    ep_class = classify_rss_item(ep_doc)
    assert ep_class.content_class == "video" and ep_class.eligible is False

    # Pre-fetch: ordinary written article stays eligible (no false positive on words like 'show-review')
    news_doc = CanonicalDocument(
        document_id="news-1",
        document_type=DocumentType.RSS_ITEM,
        source=SourceInfo(source_url="https://news.example.org/rss.xml", canonical_url="https://news.example.org/culture/tv-show-review", domain="news.example.org"),
        metadata=ArticleMetadata(title="Review of new drama", structured_metadata={"rss": {"link": "https://news.example.org/culture/tv-show-review"}}),
        content=DocumentContent(full_text="Written review."),
        extraction=ExtractionInfo(method="rss2", status=ExtractionStatus.PARTIAL),
    )
    assert classify_rss_item(news_doc).eligible is True

    # Post-fetch: OpenGraph video.episode detected
    og_video = CanonicalDocument(
        document_id="og-1",
        document_type=DocumentType.ARTICLE,
        source=SourceInfo(source_url="https://x.org/p", canonical_url="https://x.org/p", domain="x.org"),
        metadata=ArticleMetadata(title="Stream", structured_metadata={"opengraph": {"og:type": "video.episode"}}),
        content=DocumentContent(full_text="x" * 400),
        extraction=ExtractionInfo(method="trafilatura", status=ExtractionStatus.SUCCESS),
    )
    assert detect_media_from_page_metadata(og_video) == "video"

    # Post-fetch: JSON-LD PodcastEpisode detected
    ld_audio = og_video.model_copy(deep=True)
    ld_audio.metadata.structured_metadata = {"json_ld": {"@type": "PodcastEpisode"}}
    assert detect_media_from_page_metadata(ld_audio) == "audio"


def test_openapi_documents_independent_rss_and_enrichment_statuses(tmp_path: Path) -> None:
    from app.main import create_app

    app = create_app(Settings(env="test", raw_storage_dir=tmp_path / "raw", allow_private_ips=True))
    props = app.openapi()["components"]["schemas"]["XmlBatchItemSummary"]["properties"]
    assert "independent" in props["status"]["description"].lower()
    assert "independent" in props["enrichment_status"]["description"].lower()


def test_atom_relative_link_marks_enrichment_not_applicable_without_copying_rss_meta() -> None:
    from app.extraction.xml.adapters.atom import AtomExtractionAdapter

    atom_xml = """<?xml version="1.0" encoding="utf-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <title>Sample Atom</title>
      <link rel="alternate" href="/" />
      <entry>
        <title>Entry Without Absolute Link</title>
        <id>tag:example.org,2026:1</id>
        <content>Short documentation example content.</content>
      </entry>
    </feed>"""
    res = AtomExtractionAdapter(Settings(allow_private_ips=True)).extract_from_bytes(
        feed_url="https://docs.example.org/atom.xml",
        raw_bytes=atom_xml.encode("utf-8"),
        content_type="application/atom+xml",
    )
    doc = res.documents[0]
    assert "rss" not in doc.metadata.structured_metadata
    assert doc.metadata.structured_metadata["atom"]["feed_url"] == "https://docs.example.org/atom.xml"
    c = classify_rss_item(doc)
    assert c.eligible is False
    assert c.content_class == "non_http"
