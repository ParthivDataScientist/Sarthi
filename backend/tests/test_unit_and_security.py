"""Unit and security tests for URL validation, metadata, parsing, normalization, dedup, and validation."""

from __future__ import annotations

import httpx
import pytest
import respx

from app.config import Settings
from app.extraction.adapters.article import ArticleExtractionAdapter
from app.extraction.dedup import DedupDecisionKind, DuplicateDetector, ExistingDocumentRecord
from app.extraction.errors import ExtractionError, ExtractionErrorCode
from app.extraction.html.extractor import ArticleExtractor
from app.extraction.fetcher import ArticleFetcher
from app.extraction.language import LanguageDetector
from app.extraction.html.metadata import MetadataExtractor
from app.extraction.models import ElementType, ExtractionStatus, ProvenanceSource
from app.extraction.normalizer import DocumentNormalizer, compute_content_sha256
from app.extraction.html.parser import ArticleParser
from app.extraction.url_security import extract_domain, normalize_url, validate_url
from app.extraction.validator import DocumentValidator


# ---------------------------------------------------------------------------
# URL Validation & SSRF Security
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "bad_url",
    [
        "ftp://example.com/file",
        "file:///etc/passwd",
        "javascript:alert(1)",
        "http://localhost/admin",
        "http://127.0.0.1:8080/secret",
        "http://10.0.0.1/internal",
        "http://172.16.5.4/internal",
        "http://192.168.1.1/router",
        "http://169.254.169.254/latest/meta-data/",
        "http://metadata.google.internal/computeMetadata/v1/",
        "http://user:pass@example.com/article",
        "not-a-url",
    ],
)
def test_ssrf_and_invalid_urls_blocked(bad_url: str) -> None:
    with pytest.raises(ExtractionError) as exc:
        validate_url(bad_url, allow_private_ips=False)
    assert exc.value.code == ExtractionErrorCode.INVALID_URL


def test_normalize_url_strips_tracking_and_fragment() -> None:
    raw = "HTTPS://Example.COM:443/markets/news/?utm_source=x&b=2&a=1&fbclid=abc#section"
    assert normalize_url(raw) == "https://example.com/markets/news?a=1&b=2"
    assert extract_domain("https://www.example.com/news") == "example.com"


# ---------------------------------------------------------------------------
# Parsing, Metadata Priority, Extraction, Normalization, Validation
# ---------------------------------------------------------------------------

def test_parser_metadata_and_elements(sample_html: str) -> None:
    parser = ArticleParser()
    parsed = parser.parse(sample_html)
    assert not parsed.needs_js_rendering
    assert parsed.canonical_link is not None

    extractor = ArticleExtractor()
    extracted = extractor.extract(parsed.raw_html, parsed.clean_soup, "https://news.example.com/markets/bromine-supply-q4")
    assert "Global bromine supply has tightened" in extracted.full_text
    assert "Login" not in extracted.full_text
    assert "All rights reserved" not in extracted.full_text
    assert any(el.type == ElementType.HEADING for el in extracted.elements)
    assert any(el.type == ElementType.PARAGRAPH for el in extracted.elements)
    assert any(el.type == ElementType.IMAGE and el.attributes.get("caption") for el in extracted.elements)

    meta_ext = MetadataExtractor()
    meta, publisher, _canon = meta_ext.extract(
        parsed.raw_html,
        parsed.raw_soup,
        "https://news.example.com/markets/bromine-supply-q4",
        trafilatura_meta=extracted.trafilatura_meta,
    )
    assert meta.title == "Global Bromine Supply Tightens in Q4"
    assert meta.field_sources["title"] == ProvenanceSource.JSON_LD
    assert meta.author == ["Priya Nair", "David Chen"]
    assert meta.language == "en"
    assert publisher == "Chemical Market Daily"
    assert "bromine" in meta.tags


def test_normalizer_and_validator_success(sample_html: str) -> None:
    settings = Settings(allow_private_ips=True, playwright_enabled=False)
    parser = ArticleParser()
    parsed = parser.parse(sample_html)
    extracted = ArticleExtractor().extract(parsed.raw_html, parsed.clean_soup, "https://news.example.com/a")
    meta, pub, canon = MetadataExtractor().extract(
        parsed.raw_html, parsed.raw_soup, "https://news.example.com/a", trafilatura_meta=extracted.trafilatura_meta
    )
    doc = DocumentNormalizer(LanguageDetector("py3langid")).normalize(
        source_url="https://news.example.com/a?utm_source=test",
        final_url="https://news.example.com/a",
        canonical_hint=parsed.canonical_link or canon,
        publisher=pub,
        metadata=meta,
        extracted=extracted,
        raw_bytes=sample_html.encode("utf-8"),
        fetch_stage="httpx",
    )
    doc = DocumentValidator(settings).validate(doc)
    assert doc.extraction.status == ExtractionStatus.SUCCESS
    assert doc.extraction.quality_score is not None and doc.extraction.quality_score > 0.7
    assert doc.source.canonical_url == "https://news.example.com/markets/bromine-supply-q4"
    assert doc.extraction.content_sha256 == compute_content_sha256(doc.content.full_text)


def test_content_hash_ignores_whitespace_variance() -> None:
    h1 = compute_content_sha256("Hello   world.\n\nNew   line.")
    h2 = compute_content_sha256("hello world. new line.")
    assert h1 == h2


def test_dedup_decisions() -> None:
    existing = ExistingDocumentRecord("doc-1", "https://ex.com/a", 1, "hash-a")
    assert DuplicateDetector.decide(existing_by_url=None, existing_by_hash=None, content_sha256="hash-a").kind == DedupDecisionKind.NEW_DOCUMENT
    assert DuplicateDetector.decide(existing_by_url=existing, existing_by_hash=existing, content_sha256="hash-a").kind == DedupDecisionKind.EXACT_DUPLICATE
    upd = DuplicateDetector.decide(existing_by_url=existing, existing_by_hash=None, content_sha256="hash-b")
    assert upd.kind == DedupDecisionKind.UPDATED_VERSION and upd.next_version_no == 2
    syn = DuplicateDetector.decide(existing_by_url=None, existing_by_hash=existing, content_sha256="hash-a")
    assert syn.kind == DedupDecisionKind.SYNDICATED_COPY and syn.duplicate_of_document_id == "doc-1"


# ---------------------------------------------------------------------------
# Fetcher: content-type, size limit, redirect SSRF guard, Playwright fallback
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
@respx.mock
async def test_fetcher_rejects_non_html_content_type() -> None:
    settings = Settings(allow_private_ips=True, http_max_retries=0)
    url = "https://news.example.com/file.pdf"
    respx.get(url).mock(return_value=httpx.Response(200, headers={"content-type": "application/pdf"}, content=b"%PDF-1.4"))
    fetcher = ArticleFetcher(settings)
    try:
        with pytest.raises(ExtractionError) as exc:
            await fetcher.fetch_httpx(url)
        assert exc.value.code == ExtractionErrorCode.UNSUPPORTED_CONTENT_TYPE
    finally:
        await fetcher.aclose()


@pytest.mark.asyncio
@respx.mock
async def test_fetcher_blocks_oversized_response() -> None:
    settings = Settings(allow_private_ips=True, http_max_response_bytes=2048, http_max_retries=0)
    url = "https://news.example.com/huge"
    respx.get(url).mock(return_value=httpx.Response(200, headers={"content-type": "text/html"}, content=b"x" * 5000))
    fetcher = ArticleFetcher(settings)
    try:
        with pytest.raises(ExtractionError) as exc:
            await fetcher.fetch_httpx(url)
        assert exc.value.code == ExtractionErrorCode.HTTP_ERROR
    finally:
        await fetcher.aclose()


@pytest.mark.asyncio
@respx.mock
async def test_fetcher_blocks_redirect_to_private_ip() -> None:
    settings = Settings(allow_private_ips=False, http_max_retries=0)
    # Use a direct mock for the public hop redirecting to 127.0.0.1
    url = "https://93.184.216.34/start"
    respx.get(url).mock(return_value=httpx.Response(302, headers={"location": "http://127.0.0.1/secret"}))
    fetcher = ArticleFetcher(settings)
    try:
        with pytest.raises(ExtractionError) as exc:
            await fetcher.fetch_httpx(url)
        assert exc.value.code == ExtractionErrorCode.INVALID_URL
    finally:
        await fetcher.aclose()


@pytest.mark.asyncio
@respx.mock
async def test_js_shell_triggers_playwright_fallback(js_shell_html: str, sample_html: str) -> None:
    settings = Settings(allow_private_ips=True, playwright_enabled=True, playwright_min_text_chars=250)
    url = "https://spa.example.com/article"
    respx.get(url).mock(return_value=httpx.Response(200, headers={"content-type": "text/html"}, text=js_shell_html))

    fetcher = ArticleFetcher(settings)
    called = {"pw": False}

    async def fake_pw(target_url: str):
        called["pw"] = True
        from app.extraction.fetcher import FetchResult
        return FetchResult(
            requested_url=target_url,
            final_url=target_url,
            status_code=200,
            content_type="text/html",
            html=sample_html,
            raw_bytes=sample_html.encode("utf-8"),
            fetch_stage="playwright",
            duration_ms=120.0,
        )

    fetcher.fetch_playwright = fake_pw  # type: ignore[method-assign]
    try:
        adapter = ArticleExtractionAdapter(settings, fetcher)
        doc = await adapter.extract(url)
        assert called["pw"] is True
        assert doc.extraction.fetch_stage == "playwright"
        assert doc.extraction.status == ExtractionStatus.SUCCESS
    finally:
        await fetcher.aclose()


def test_title_extraction_priority_order() -> None:
    meta_ext = MetadataExtractor()
    parser = ArticleParser()
    url = "https://news.example.com/articles/bromine-market-update.html"

    # 1. JSON-LD headline beats og:title, JSON-LD name, and <title>
    html_1 = """<html><head>
      <title>HTML Title</title>
      <meta property="og:title" content="OG Title">
      <script type="application/ld+json">{"@type":"NewsArticle","headline":"LD Headline","name":"LD Name"}</script>
    </head><body></body></html>"""
    m, _, _ = meta_ext.extract(html_1, parser.parse(html_1).raw_soup, url)
    assert m.title == "LD Headline" and m.field_sources["title"] == ProvenanceSource.JSON_LD

    # 2. og:title beats JSON-LD name and <title>
    html_2 = """<html><head>
      <title>HTML Title</title>
      <meta property="og:title" content="OG Title">
      <script type="application/ld+json">{"@type":"NewsArticle","name":"LD Name"}</script>
    </head><body></body></html>"""
    m, _, _ = meta_ext.extract(html_2, parser.parse(html_2).raw_soup, url)
    assert m.title == "OG Title" and m.field_sources["title"] == ProvenanceSource.OPENGRAPH

    # 3. JSON-LD name beats <title>
    html_3 = """<html><head>
      <title>HTML Title</title>
      <script type="application/ld+json">{"@type":"NewsArticle","name":"LD Name"}</script>
    </head><body></body></html>"""
    m, _, _ = meta_ext.extract(html_3, parser.parse(html_3).raw_soup, url)
    assert m.title == "LD Name" and m.field_sources["title"] == ProvenanceSource.JSON_LD

    # 4. HTML <title> beats URL fallback
    html_4 = "<html><head><title>HTML Title</title></head><body></body></html>"
    m, _, _ = meta_ext.extract(html_4, parser.parse(html_4).raw_soup, url)
    assert m.title == "HTML Title" and m.field_sources["title"] == ProvenanceSource.HTML_META

    # 5. URL-based fallback marked as INFERRED
    html_5 = "<html><head></head><body><p>Body without any title metadata.</p></body></html>"
    m, _, _ = meta_ext.extract(html_5, parser.parse(html_5).raw_soup, url)
    assert m.title == "Bromine Market Update" and m.field_sources["title"] == ProvenanceSource.INFERRED

