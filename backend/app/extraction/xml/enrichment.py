"""Publisher-agnostic RSS content classification and automatic article enrichment.

Preserves original RSS signals untouched while enriching eligible article links
using SAARTHI's existing ArticleExtractionAdapter with bounded concurrency.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import urlsplit

from app.config import Settings
from app.extraction.adapters.article import ArticleExtractionAdapter
from app.extraction.dedup import DuplicateDetector
from app.extraction.errors import ExtractionError, ExtractionErrorCode
from app.extraction.models import (
    CanonicalDocument,
    EnrichmentInfo,
    EnrichmentStatus,
    ExtractionStatus,
)
from app.extraction.url_security import normalize_url

logger = logging.getLogger(__name__)

_VIDEO_PATH_SEGMENTS: frozenset[str] = frozenset({"video", "videos", "watch", "av", "tv", "reel", "reels", "episode", "episodes", "player", "clip", "clips"})
_AUDIO_PATH_SEGMENTS: frozenset[str] = frozenset({"audio", "podcast", "podcasts", "radio", "listen", "sounds", "broadcast"})
_PROMO_PATH_SEGMENTS: frozenset[str] = frozenset({"promo", "promotional", "sponsored", "advertisement", "ad", "partner-content"})
_PROMO_TAGS: frozenset[str] = frozenset({"sponsored", "promotion", "promotional", "advertisement", "partner content", "advertorial"})
_VIDEO_TAGS: frozenset[str] = frozenset({"video", "videos", "watch"})
_AUDIO_TAGS: frozenset[str] = frozenset({"audio", "podcast", "podcasts", "radio"})
_NON_HTML_EXTENSIONS: tuple[str, ...] = (".mp3", ".mp4", ".wav", ".m4a", ".mov", ".avi", ".webm", ".ogg", ".pdf", ".zip")

_VIDEO_JSONLD_TYPES: frozenset[str] = frozenset({"videoobject", "tvepisode", "tvseries", "movie"})
_AUDIO_JSONLD_TYPES: frozenset[str] = frozenset({"audioobject", "radioepisode", "podcastepisode", "musicrecording"})


def detect_media_from_page_metadata(article_doc: CanonicalDocument) -> str | None:
    """Return 'video' or 'audio' when OpenGraph or JSON-LD identifies a media landing page."""
    structured = article_doc.metadata.structured_metadata or {}

    # 1. OpenGraph og:type
    og = structured.get("opengraph")
    if isinstance(og, dict):
        og_type = og.get("og:type")
        og_types = [str(og_type).lower()] if isinstance(og_type, str) else [str(v).lower() for v in og_type or []]
        for t in og_types:
            if t.startswith("video"):
                return "video"
            if t.startswith("music") or t.startswith("audio"):
                return "audio"

    # 2. JSON-LD @type
    ld = structured.get("json_ld")
    if isinstance(ld, dict):
        raw_type = ld.get("@type", "")
        types = [str(t).lower() for t in raw_type] if isinstance(raw_type, list) else [str(raw_type).lower()]
        for t in types:
            if t in _VIDEO_JSONLD_TYPES:
                return "video"
            if t in _AUDIO_JSONLD_TYPES:
                return "audio"

    return None


@dataclass(slots=True)
class ClassificationResult:
    """Outcome of classifying whether an RSS entry links to an enrichable HTML article."""

    content_class: str
    eligible: bool
    target_url: str | None
    reason: str


def _extract_feed_contract(doc: CanonicalDocument) -> tuple[str | None, str | None, list[dict], list[dict]]:
    """Read the shared enrichment inputs from any feed adapter without coupling to RSS-only fields."""
    structured = doc.metadata.structured_metadata or {}
    rss_meta = structured.get("rss") or {}
    atom_meta = structured.get("atom") or {}
    raw_link = rss_meta.get("link") or atom_meta.get("link") or doc.source.canonical_url
    feed_url = rss_meta.get("feed_url") or atom_meta.get("feed_url") or doc.source.source_url
    enclosures = rss_meta.get("enclosures") or atom_meta.get("enclosures") or []
    media_items = rss_meta.get("media") or atom_meta.get("media") or []
    return raw_link, feed_url, enclosures, media_items


def classify_rss_item(doc: CanonicalDocument) -> ClassificationResult:
    """Classify a feed item generically without publisher-specific hardcoding."""
    raw_link, feed_url, enclosures, media_items = _extract_feed_contract(doc)

    if not raw_link or not str(raw_link).strip().lower().startswith(("http://", "https://")):
        return ClassificationResult(
            content_class="non_http",
            eligible=False,
            target_url=None,
            reason="missing_or_invalid_http_link",
        )

    target_url = normalize_url(str(raw_link).strip())
    parsed = urlsplit(target_url)
    path_lower = (parsed.path or "").lower()
    segments = {seg for seg in path_lower.split("/") if seg}
    tags_lower = {t.strip().lower() for t in doc.metadata.tags if t}

    # Check direct non-HTML media file extensions
    if path_lower.endswith(_NON_HTML_EXTENSIONS):
        if path_lower.endswith((".mp4", ".mov", ".avi", ".webm")):
            return ClassificationResult("video", False, target_url, "video_file_extension")
        if path_lower.endswith((".mp3", ".wav", ".m4a", ".ogg")):
            return ClassificationResult("audio", False, target_url, "audio_file_extension")
        return ClassificationResult("non_article", False, target_url, "non_html_extension")

    # Check enclosures and MRSS media metadata
    for enc in enclosures:
        mime = str(enc.get("type") or "").lower()
        if mime.startswith("video/"):
            return ClassificationResult("video", False, target_url, "video_enclosure")
        if mime.startswith("audio/"):
            return ClassificationResult("audio", False, target_url, "audio_enclosure")

    for m in media_items:
        # Thumbnails accompany normal news articles, so only check primary media:content entries.
        if m.get("kind") != "content":
            continue
        mime = str(m.get("type") or "").lower()
        medium = str(m.get("medium") or "").lower()
        if medium == "video" or mime.startswith("video/"):
            return ClassificationResult("video", False, target_url, "mrss_video_content")
        if medium == "audio" or mime.startswith("audio/"):
            return ClassificationResult("audio", False, target_url, "mrss_audio_content")

    # Check URL path segments and tags/categories
    if segments & _PROMO_PATH_SEGMENTS or tags_lower & _PROMO_TAGS:
        return ClassificationResult("promotional", False, target_url, "promotional_signal")
    if segments & _VIDEO_PATH_SEGMENTS or tags_lower & _VIDEO_TAGS:
        return ClassificationResult("video", False, target_url, "video_url_or_tag")
    if segments & _AUDIO_PATH_SEGMENTS or tags_lower & _AUDIO_TAGS:
        return ClassificationResult("audio", False, target_url, "audio_url_or_tag")

    # Avoid enriching the bare feed URL itself when an item lacked an absolute link.
    if feed_url and normalize_url(str(feed_url)) == target_url:
        return ClassificationResult("non_http", False, None, "item_link_same_as_feed_url")

    return ClassificationResult("article", True, target_url, "eligible_article_link")


def set_enrichment_info(doc: CanonicalDocument, info: EnrichmentInfo) -> None:
    """Attach enrichment state inside structured_metadata without mutating RSS content."""
    doc.metadata.structured_metadata["enrichment"] = info.model_dump(mode="json")


def get_enrichment_info(doc: CanonicalDocument) -> EnrichmentInfo | None:
    raw = doc.metadata.structured_metadata.get("enrichment")
    if not raw or not isinstance(raw, dict):
        return None
    try:
        return EnrichmentInfo.model_validate(raw)
    except Exception:
        return None


async def enrich_single_rss_item(
    *,
    rss_doc: CanonicalDocument,
    article_adapter: ArticleExtractionAdapter,
    repository,
    snapshot_store,
    settings: Settings,
    processing_version_id: str,
    license_code: str,
    job_id: int | None = None,
    force_retry: bool = False,
) -> EnrichmentInfo:
    """Enrich one RSS item via the existing ArticleExtractionAdapter.

    Never raises for enrichment failures and never modifies the original RSS title/description.
    """
    classification = classify_rss_item(rss_doc)
    now = datetime.now(timezone.utc)

    if not classification.eligible or not classification.target_url:
        info = EnrichmentInfo(
            status=EnrichmentStatus.NOT_APPLICABLE,
            content_class=classification.content_class,
            target_url=classification.target_url,
            attempts=0,
            error_message=classification.reason,
        )
        set_enrichment_info(rss_doc, info)
        if hasattr(repository, "update_extraction_output"):
            repository.update_extraction_output(rss_doc.document_id, rss_doc)
        return info

    target_url = classification.target_url
    prev = get_enrichment_info(rss_doc)
    prev_attempts = prev.attempts if prev else 0

    # Skip re-fetching if this RSS item is already successfully enriched (unless forced).
    if not force_retry and prev and prev.status in (EnrichmentStatus.SUCCEEDED, EnrichmentStatus.PARTIAL) and prev.enriched_document_id:
        return prev

    # Check if the linked article has already been extracted & stored as a document.
    if not force_retry:
        existing_article = repository.find_existing_by_url(target_url)
        if existing_article is not None and existing_article.document_id != rss_doc.document_id:
            existing_doc = repository.get_document(existing_article.document_id) if hasattr(repository, "get_document") else None
            if existing_doc is not None and existing_doc.document_type.value == "article" and existing_doc.extraction.status in (
                ExtractionStatus.SUCCESS,
                ExtractionStatus.PARTIAL,
            ):
                status = (
                    EnrichmentStatus.SUCCEEDED
                    if existing_doc.extraction.status == ExtractionStatus.SUCCESS
                    else EnrichmentStatus.PARTIAL
                )
                info = EnrichmentInfo(
                    status=status,
                    content_class=classification.content_class,
                    target_url=target_url,
                    enriched_document_id=existing_doc.document_id,
                    enriched_version_no=existing_doc.extraction.version_no,
                    attempts=prev_attempts,
                    enriched_at=now,
                    reused_existing=True,
                )
                set_enrichment_info(rss_doc, info)
                if hasattr(repository, "update_extraction_output"):
                    repository.update_extraction_output(rss_doc.document_id, rss_doc)
                return info

    # Invoke the existing ArticleExtractionAdapter (reuses SSRF, retries, Playwright, normalizer, validator).
    try:
        article_doc, raw_bytes = await article_adapter.extract_with_raw(target_url)
        raw_key = snapshot_store.save(
            domain=article_doc.source.domain,
            raw_sha256=article_doc.extraction.raw_sha256 or uuid.uuid4().hex,
            raw_bytes=raw_bytes,
            extension="html",
        )

        if article_doc.extraction.status == ExtractionStatus.FAILED:
            info = EnrichmentInfo(
                status=EnrichmentStatus.FAILED,
                content_class=classification.content_class,
                target_url=target_url,
                attempts=prev_attempts + 1,
                error_code=ExtractionErrorCode.INSUFFICIENT_CONTENT.value,
                error_message="Linked webpage content did not meet minimum article threshold.",
                enriched_at=now,
            )
        elif (page_media_class := detect_media_from_page_metadata(article_doc)) is not None:
            info = EnrichmentInfo(
                status=EnrichmentStatus.NOT_APPLICABLE,
                content_class=page_media_class,
                target_url=target_url,
                attempts=prev_attempts + 1,
                error_message="post_fetch_media_metadata",
                enriched_at=now,
            )
        else:
            existing_by_url = repository.find_existing_by_url(article_doc.source.canonical_url)
            existing_by_hash = repository.find_existing_by_hash(
                article_doc.extraction.content_sha256 or "",
                exclude_document_id=existing_by_url.document_id if existing_by_url else None,
            )
            decision = DuplicateDetector.decide(
                existing_by_url=existing_by_url,
                existing_by_hash=existing_by_hash,
                content_sha256=article_doc.extraction.content_sha256 or "",
            )
            persisted = repository.persist_document(
                doc=article_doc,
                decision=decision,
                raw_object_key=raw_key,
                job_id=job_id,
                processing_version_id=processing_version_id,
                license_code=license_code,
            )
            mapped_status = (
                EnrichmentStatus.SUCCEEDED
                if persisted.extraction.status in (ExtractionStatus.SUCCESS, ExtractionStatus.DUPLICATE)
                else EnrichmentStatus.PARTIAL
            )
            info = EnrichmentInfo(
                status=mapped_status,
                content_class=classification.content_class,
                target_url=target_url,
                enriched_document_id=persisted.document_id,
                enriched_version_no=persisted.extraction.version_no,
                attempts=prev_attempts + 1,
                enriched_at=now,
                reused_existing=persisted.extraction.status == ExtractionStatus.DUPLICATE,
            )

    except ExtractionError as exc:
        logger.warning(
            "RSS article enrichment failed; preserving original RSS signal",
            extra={"rss_document_id": rss_doc.document_id, "target_url": target_url, "error_code": exc.code.value},
        )
        info = EnrichmentInfo(
            status=EnrichmentStatus.FAILED,
            content_class=classification.content_class,
            target_url=target_url,
            attempts=prev_attempts + 1,
            error_code=exc.code.value,
            error_message=exc.message,
            enriched_at=now,
        )
    except Exception as exc:
        logger.exception(
            "Unexpected error during RSS article enrichment; preserving original RSS signal",
            extra={"rss_document_id": rss_doc.document_id, "target_url": target_url},
        )
        info = EnrichmentInfo(
            status=EnrichmentStatus.FAILED,
            content_class=classification.content_class,
            target_url=target_url,
            attempts=prev_attempts + 1,
            error_code=ExtractionErrorCode.EXTRACTION_FAILED.value,
            error_message=str(exc),
            enriched_at=now,
        )

    set_enrichment_info(rss_doc, info)
    if hasattr(repository, "update_extraction_output"):
        repository.update_extraction_output(rss_doc.document_id, rss_doc)
    return info


async def enrich_rss_batch(
    *,
    rss_docs: list[CanonicalDocument],
    article_adapter: ArticleExtractionAdapter,
    repository,
    snapshot_store,
    settings: Settings,
    processing_version_id: str,
    license_code: str,
    job_id: int | None = None,
) -> list[EnrichmentInfo]:
    """Enrich multiple RSS items with bounded concurrency."""
    semaphore = asyncio.Semaphore(settings.rss_enrichment_concurrency)
    capped_docs = rss_docs[: settings.rss_enrichment_max_items]

    async def _bounded(doc: CanonicalDocument) -> EnrichmentInfo:
        async with semaphore:
            return await enrich_single_rss_item(
                rss_doc=doc,
                article_adapter=article_adapter,
                repository=repository,
                snapshot_store=snapshot_store,
                settings=settings,
                processing_version_id=processing_version_id,
                license_code=license_code,
                job_id=job_id,
            )

    results = await asyncio.gather(*(_bounded(d) for d in capped_docs))
    return list(results)
