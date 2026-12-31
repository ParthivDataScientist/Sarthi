"""Unit tests for Phase 6 (Sitemap discovery, XML snapshot storage, batch orchestration)."""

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
from app.extraction.errors import ExtractionError, ExtractionErrorCode
from app.extraction.fetcher import ArticleFetcher
from app.extraction.models import CanonicalDocument, DocumentType, ExtractionStatus
from app.extraction.service import ExtractionService
from app.extraction.storage import RawSnapshotStore
from app.extraction.xml import SitemapDiscoverer, XmlFetcher, XmlFormat
from app.observability import ExtractionMetrics

SAMPLE_SITEMAP = """<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url>
    <loc>https://example.com/news/article-1</loc>
    <lastmod>2026-12-01T10:00:00Z</lastmod>
    <changefreq>daily</changefreq>
    <priority>0.8</priority>
  </url>
  <url>
    <loc>https://example.com/news/article-2</loc>
    <lastmod>2026-12-02</lastmod>
  </url>
  <url>
    <loc>ftp://invalid.example.com/ignored</loc>
  </url>
</urlset>
"""

SAMPLE_SITEMAP_INDEX = """<?xml version="1.0" encoding="UTF-8"?>
<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <sitemap>
    <loc>https://example.com/sitemap-news.xml</loc>
    <lastmod>2026-12-02T00:00:00Z</lastmod>
  </sitemap>
  <sitemap>
    <loc>https://example.com/sitemap-research.xml</loc>
  </sitemap>
</sitemapindex>
"""

SAMPLE_BATCH_RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/">
  <channel>
    <title>Batch Feed</title>
    <link>https://batch.example.com/</link>
    <description>Feed for batch testing</description>
    <item>
      <title>First Valid RSS Article</title>
      <link>https://batch.example.com/a1</link>
      <pubDate>Tue, 01 Dec 2026 09:00:00 GMT</pubDate>
      <description>Global industrial bromine producers expanded coastal output capacity during the fourth quarter to satisfy sustained flame-retardant and agrochemical demand across regional markets.</description>
    </item>
    <item>
      <title>Duplicate Valid RSS Article</title>
      <link>https://batch.example.com/dup</link>
      <pubDate>Tue, 01 Dec 2026 10:00:00 GMT</pubDate>
      <description>Caustic soda supply remained well balanced across major export terminals as steady chlor-alkali plant utilization met seasonal downstream alumina processing requirements.</description>
    </item>
    <item>
      <title>Empty Body Item</title>
      <link>https://batch.example.com/empty</link>
    </item>
  </channel>
</rss>
"""


class _FakeRepo:
    """In-memory repository stub verifying batch XML orchestration without requiring live DB."""

    def __init__(self, existing_urls: dict[str, ExistingDocumentRecord] | None = None) -> None:
        self.existing_urls = existing_urls or {}
        self.persisted: list[CanonicalDocument] = []
        self.jobs: dict[int, dict[str, Any]] = {}
        self._next_id = 1

    def create_or_get_job(self, *, url: str, idempotency_key: str, options: dict[str, Any], kind: str | None = None):
        jid = self._next_id
        self._next_id += 1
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
        job = self.jobs[job_id]
        job["status"] = "running"
        job["attempts"] += 1
        return job, "tok"

    def finish_job(self, job_id: int, token: str, *, error_code: str | None = None):
        job = self.jobs[job_id]
        job["status"] = "failed" if error_code else "succeeded"
        job["last_error_code"] = error_code
        job["finished_at"] = datetime.now(timezone.utc)
        return job

    def get_or_create_processing_version(self) -> str:
        return "pv-test"

    def find_existing_by_url(self, canonical_url: str) -> ExistingDocumentRecord | None:
        return self.existing_urls.get(canonical_url)

    def find_existing_by_hash(self, content_sha256: str, *, exclude_document_id: str | None = None):
        return None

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
        assert raw_object_key.endswith(".xml")
        if decision.kind == DedupDecisionKind.EXACT_DUPLICATE and decision.existing_document_id:
            doc.document_id = decision.existing_document_id
            doc.extraction.status = ExtractionStatus.DUPLICATE
            doc.extraction.version_no = decision.next_version_no
            return doc
        doc.extraction.version_no = decision.next_version_no
        self.persisted.append(doc)
        return doc


# ---------------------------------------------------------------------------
# Sitemap discovery & snapshot storage
# ---------------------------------------------------------------------------

def test_sitemap_urlset_and_index_discovery() -> None:
    settings = Settings(allow_private_ips=True)
    disc = SitemapDiscoverer(settings)

    res = disc.discover_from_bytes(source_url="https://example.com/sitemap.xml", raw_bytes=SAMPLE_SITEMAP.encode("utf-8"))
    assert not res.is_index
    assert [u.loc for u in res.urls] == [
        "https://example.com/news/article-1",
        "https://example.com/news/article-2",
    ]
    assert res.urls[0].priority == 0.8
    assert res.urls[0].changefreq == "daily"

    idx = disc.discover_from_bytes(
        source_url="https://example.com/sitemap_index.xml",
        raw_bytes=SAMPLE_SITEMAP_INDEX.encode("utf-8"),
    )
    assert idx.is_index
    assert [s.loc for s in idx.child_sitemaps] == [
        "https://example.com/sitemap-news.xml",
        "https://example.com/sitemap-research.xml",
    ]


def test_sitemap_rejects_rss_feed() -> None:
    disc = SitemapDiscoverer(Settings(allow_private_ips=True))
    with pytest.raises(ExtractionError) as exc:
        disc.discover_from_bytes(source_url="https://batch.example.com/rss.xml", raw_bytes=SAMPLE_BATCH_RSS.encode("utf-8"))
    assert exc.value.code == ExtractionErrorCode.PARSING_ERROR
    assert exc.value.details.get("detected_format") == XmlFormat.RSS2.value


def test_snapshot_store_separates_html_and_xml(tmp_path: Path) -> None:
    store = RawSnapshotStore(tmp_path)
    html_key = store.save(domain="example.com", raw_sha256="abc123", raw_bytes=b"<html></html>")
    xml_key = store.save(domain="example.com", raw_sha256="def456", raw_bytes=b"<rss/>", extension="xml")
    assert html_key == "global/articles/example.com/abc123.html"
    assert xml_key == "global/xml/example.com/def456.xml"
    assert (tmp_path / html_key).exists()
    assert (tmp_path / xml_key).exists()


# ---------------------------------------------------------------------------
# Batch XML Service Orchestration
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
@respx.mock
async def test_service_run_xml_job_rss_batch_counts_and_partial_failure(tmp_path: Path) -> None:
    from app.extraction.normalizer import compute_content_sha256

    dup_text = "Caustic soda supply remained well balanced across major export terminals as steady chlor-alkali plant utilization met seasonal downstream alumina processing requirements."
    dup_rec = ExistingDocumentRecord(
        document_id="doc-existing-dup",
        canonical_url="https://batch.example.com/dup",
        current_version_no=1,
        current_clean_sha256=compute_content_sha256(dup_text),
    )

    settings = Settings(allow_private_ips=True, playwright_enabled=False, http_max_retries=0)
    feed_url = "https://batch.example.com/feed.xml"
    respx.get(feed_url).mock(
        return_value=httpx.Response(200, headers={"content-type": "application/rss+xml"}, text=SAMPLE_BATCH_RSS)
    )

    repo = _FakeRepo(existing_urls={"https://batch.example.com/dup": dup_rec})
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
        from app.extraction.models import ExtractXmlOptions
        job = service.enqueue_xml(feed_url, ExtractXmlOptions(sync=True, enrich_articles=False))
        resp = await service.run_xml_job(job["id"])

        assert resp.status == "succeeded"
        assert resp.detected_format == XmlFormat.RSS2.value
        assert resp.processed_count == 3
        assert resp.succeeded_count == 2
        assert resp.duplicate_count == 1
        assert resp.failed_count == 0
        assert resp.enrichment_skipped_count == 3
        assert len(repo.persisted) == 2
        assert repo.persisted[0].document_type == DocumentType.RSS_ITEM
    finally:
        await xml_fetcher.aclose()
        await article_fetcher.aclose()


@pytest.mark.asyncio
@respx.mock
async def test_service_run_xml_job_sitemap_never_persists_documents(tmp_path: Path) -> None:
    settings = Settings(allow_private_ips=True, playwright_enabled=False, http_max_retries=0)
    sm_url = "https://example.com/sitemap.xml"
    respx.get(sm_url).mock(
        return_value=httpx.Response(200, headers={"content-type": "application/xml"}, text=SAMPLE_SITEMAP)
    )

    repo = _FakeRepo()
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
        from app.extraction.models import ExtractXmlOptions
        job = service.enqueue_xml(sm_url, ExtractXmlOptions(sync=True))
        resp = await service.run_xml_job(job["id"])

        assert resp.status == "succeeded"
        assert resp.detected_format == XmlFormat.SITEMAP.value
        assert len(resp.discovered_urls) == 2
        assert len(repo.persisted) == 0
    finally:
        await xml_fetcher.aclose()
        await article_fetcher.aclose()


@pytest.mark.asyncio
@respx.mock
async def test_service_run_xml_job_distinguishes_feed_level_xxe_error(tmp_path: Path) -> None:
    settings = Settings(allow_private_ips=True, playwright_enabled=False, http_max_retries=0)
    bad_url = "https://evil.example.com/xxe.xml"
    respx.get(bad_url).mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "application/xml"},
            content=b'<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY x SYSTEM "file:///etc/passwd">]><rss>&x;</rss>',
        )
    )

    repo = _FakeRepo()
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
        from app.extraction.models import ExtractXmlOptions
        job = service.enqueue_xml(bad_url, ExtractXmlOptions(sync=True))
        resp = await service.run_xml_job(job["id"])

        assert resp.status == "failed"
        assert resp.last_error_code == ExtractionErrorCode.PARSING_ERROR.value
        assert len(repo.persisted) == 0
    finally:
        await xml_fetcher.aclose()
        await article_fetcher.aclose()


@pytest.mark.asyncio
@respx.mock
async def test_service_run_xml_job_rejects_unknown_format_cleanly(tmp_path: Path, monkeypatch) -> None:
    from app.extraction.models import ExtractXmlOptions
    from app.extraction.xml.detector import XmlDetectionResult

    settings = Settings(allow_private_ips=True, playwright_enabled=False, http_max_retries=0)
    url = "https://example.com/unknown.xml"
    respx.get(url).mock(
        return_value=httpx.Response(200, headers={"content-type": "application/xml"}, text="<mystery>data</mystery>")
    )

    monkeypatch.setattr(
        "app.extraction.service.detect_xml_format",
        lambda parsed, content_type=None: XmlDetectionResult(
            xml_format=XmlFormat.UNKNOWN,
            confidence=0.0,
            reason="unrecognized_xml",
            root_tag=parsed.root_tag,
            root_namespace=parsed.root_namespace,
            content_type=content_type,
        ),
    )

    repo = _FakeRepo()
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
        job = service.enqueue_xml(url, ExtractXmlOptions(sync=True))
        resp = await service.run_xml_job(job["id"])

        assert resp.status == "failed"
        assert resp.detected_format == XmlFormat.UNKNOWN.value
        assert resp.last_error_code == ExtractionErrorCode.PARSING_ERROR.value
        assert len(repo.persisted) == 0
    finally:
        await xml_fetcher.aclose()
        await article_fetcher.aclose()


@pytest.mark.asyncio
@respx.mock
async def test_service_run_xml_job_generic_xml_succeeds(tmp_path: Path) -> None:
    from app.extraction.models import ExtractXmlOptions

    settings = Settings(allow_private_ips=True, playwright_enabled=False, http_max_retries=0)
    url = "https://example.com/catalog.xml"
    xml_body = """<?xml version="1.0" encoding="UTF-8"?>
    <catalog>
      <title>Specialty Chemicals Catalog</title>
      <description>Detailed specification listing for industrial bromine compounds and specialty chemical feedstocks exported across global manufacturing terminals.</description>
    </catalog>"""
    respx.get(url).mock(
        return_value=httpx.Response(200, headers={"content-type": "application/xml"}, text=xml_body)
    )

    repo = _FakeRepo()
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
        job = service.enqueue_xml(url, ExtractXmlOptions(sync=True))
        resp = await service.run_xml_job(job["id"])

        assert resp.status == "succeeded"
        assert resp.detected_format == XmlFormat.GENERIC_XML.value
        assert resp.succeeded_count == 1
        assert len(repo.persisted) == 1
        assert repo.persisted[0].document_type == DocumentType.WEBPAGE
    finally:
        await xml_fetcher.aclose()
        await article_fetcher.aclose()


def test_rss_endpoint_deprecated_in_openapi(tmp_path: Path) -> None:
    from app.main import create_app

    app = create_app(Settings(env="test", raw_storage_dir=tmp_path / "raw", allow_private_ips=True))
    schema = app.openapi()
    assert schema["paths"]["/api/v1/extract/rss"]["post"].get("deprecated") is True
    assert schema["paths"]["/api/v1/extract/xml"]["post"].get("deprecated") is not True
