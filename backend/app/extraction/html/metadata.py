"""Metadata extraction with strict provenance priority.

Priority order:
1. JSON-LD / Schema.org (via extruct)
2. OpenGraph meta tags
3. Standard HTML meta tags & <title>
4. Trafilatura extracted metadata fallback (when provided)

Never invents missing metadata. Tracks the origin of every populated field.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from urllib.parse import unquote, urlsplit

import extruct
from bs4 import BeautifulSoup

from app.extraction.models import ArticleMetadata, ProvenanceSource
from app.extraction.url_security import extract_domain


def _parse_datetime(raw: Any) -> datetime | None:
    if not raw or not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        # Handle YYYY-MM-DD date-only strings
        try:
            dt = datetime.strptime(text[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _as_author_list(value: Any) -> list[str]:
    if not value:
        return []
    if isinstance(value, str):
        return [a.strip() for a in value.split(",") if a.strip()]
    if isinstance(value, dict):
        name = value.get("name")
        return [str(name).strip()] if name and str(name).strip() else []
    if isinstance(value, list):
        names: list[str] = []
        for item in value:
            names.extend(_as_author_list(item))
        # Deduplicate preserving order
        seen: set[str] = set()
        out: list[str] = []
        for n in names:
            k = n.lower()
            if k not in seen:
                seen.add(k)
                out.append(n)
        return out
    return []


def _as_tag_list(value: Any) -> list[str]:
    if not value:
        return []
    items: list[str] = []
    if isinstance(value, str):
        items = [t.strip() for t in value.split(",") if t.strip()]
    elif isinstance(value, list):
        for v in value:
            if isinstance(v, str) and v.strip():
                items.append(v.strip())
    seen: set[str] = set()
    out: list[str] = []
    for t in items:
        k = t.lower()
        if k not in seen:
            seen.add(k)
            out.append(t)
    return out


def _flatten_jsonld_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    flattened: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        graph = item.get("@graph")
        if isinstance(graph, list):
            flattened.extend([g for g in graph if isinstance(g, dict)])
        flattened.append(item)
    return flattened


def _pick_article_jsonld(items: list[dict[str, Any]]) -> dict[str, Any] | None:
    article_types = {"article", "newsarticle", "blogposting", "report", "scholarlyarticle", "webpage"}
    best: dict[str, Any] | None = None
    for item in _flatten_jsonld_items(items):
        raw_type = item.get("@type", "")
        types = [t.lower() for t in raw_type] if isinstance(raw_type, list) else [str(raw_type).lower()]
        if any(t in article_types for t in types):
            if any(t in {"newsarticle", "article", "blogposting", "scholarlyarticle", "report"} for t in types):
                return item
            if best is None:
                best = item
    return best


def _title_from_url(url: str) -> str | None:
    """Derive a human-readable fallback title from the URL path slug, or None if unavailable."""
    path = urlsplit(url).path.strip("/")
    if not path:
        return None
    slug = unquote(path.split("/")[-1])
    for ext in (".html", ".htm", ".php", ".aspx"):
        if slug.lower().endswith(ext):
            slug = slug[: -len(ext)]
    cleaned = slug.replace("-", " ").replace("_", " ").strip()
    return cleaned.title() if cleaned else None


def _meta_content(soup: BeautifulSoup, *, prop: str | None = None, name: str | None = None) -> str | None:
    attrs: dict[str, str] = {}
    if prop:
        attrs["property"] = prop
    if name:
        attrs["name"] = name
    tag = soup.find("meta", attrs=attrs)
    if tag and tag.get("content"):
        val = str(tag["content"]).strip()
        return val or None
    return None


class MetadataExtractor:
    """Extracts article metadata and publisher name following strict source priority."""

    def extract(
        self,
        raw_html: str,
        soup: BeautifulSoup,
        base_url: str,
        *,
        trafilatura_meta: dict[str, Any] | None = None,
    ) -> tuple[ArticleMetadata, str | None, str | None]:
        """Return (ArticleMetadata, publisher_name, canonical_url_from_meta)."""
        field_sources: dict[str, ProvenanceSource] = {}
        structured: dict[str, Any] = {}

        title: str | None = None
        description: str | None = None
        authors: list[str] = []
        published_at: datetime | None = None
        updated_at: datetime | None = None
        language: str | None = None
        tags: list[str] = []
        publisher: str | None = None
        canonical_from_meta: str | None = None

        # 1. JSON-LD / Schema.org
        try:
            ext = extruct.extract(raw_html, base_url=base_url, syntaxes=["json-ld", "opengraph"], errors="ignore")
        except Exception:
            ext = {"json-ld": [], "opengraph": []}

        jsonld_items = ext.get("json-ld") or []
        article_ld = _pick_article_jsonld(jsonld_items)
        if article_ld:
            structured["json_ld"] = article_ld
            # Title priority 1: JSON-LD headline (JSON-LD name is checked after og:title below)
            if article_ld.get("headline"):
                title = str(article_ld["headline"]).strip()
                field_sources["title"] = ProvenanceSource.JSON_LD

            if article_ld.get("description"):
                description = str(article_ld["description"]).strip()
                field_sources["description"] = ProvenanceSource.JSON_LD

            ld_authors = _as_author_list(article_ld.get("author"))
            if ld_authors:
                authors = ld_authors
                field_sources["author"] = ProvenanceSource.JSON_LD

            pub_dt = _parse_datetime(article_ld.get("datePublished"))
            if pub_dt:
                published_at = pub_dt
                field_sources["published_at"] = ProvenanceSource.JSON_LD

            upd_dt = _parse_datetime(article_ld.get("dateModified"))
            if upd_dt:
                updated_at = upd_dt
                field_sources["updated_at"] = ProvenanceSource.JSON_LD

            if isinstance(article_ld.get("inLanguage"), str) and article_ld["inLanguage"].strip():
                language = article_ld["inLanguage"].strip().split("-")[0].lower()
                field_sources["language"] = ProvenanceSource.JSON_LD

            ld_tags = _as_tag_list(article_ld.get("keywords"))
            if ld_tags:
                tags = ld_tags
                field_sources["tags"] = ProvenanceSource.JSON_LD

            ld_pub = article_ld.get("publisher")
            if isinstance(ld_pub, dict) and ld_pub.get("name"):
                publisher = str(ld_pub["name"]).strip()
                field_sources["publisher"] = ProvenanceSource.JSON_LD
            elif isinstance(ld_pub, str) and ld_pub.strip():
                publisher = ld_pub.strip()
                field_sources["publisher"] = ProvenanceSource.JSON_LD

            if isinstance(article_ld.get("mainEntityOfPage"), dict) and article_ld["mainEntityOfPage"].get("@id"):
                canonical_from_meta = str(article_ld["mainEntityOfPage"]["@id"]).strip()

        # 2. OpenGraph metadata
        og_items = ext.get("opengraph") or []
        og_props: dict[str, list[str]] = {}
        for block in og_items:
            for k, v in block.get("properties", []):
                og_props.setdefault(k.lower(), []).append(str(v).strip())
        if og_props:
            structured["opengraph"] = {k: (v[0] if len(v) == 1 else v) for k, v in og_props.items() if v}

        # Title priority 2: OpenGraph og:title
        if not title and og_props.get("og:title"):
            title = og_props["og:title"][0]
            field_sources["title"] = ProvenanceSource.OPENGRAPH
        # Title priority 3: JSON-LD name
        if not title and article_ld and article_ld.get("name"):
            name_val = str(article_ld["name"]).strip()
            if name_val:
                title = name_val
                field_sources["title"] = ProvenanceSource.JSON_LD
        if not description and og_props.get("og:description"):
            description = og_props["og:description"][0]
            field_sources["description"] = ProvenanceSource.OPENGRAPH
        if not publisher and og_props.get("og:site_name"):
            publisher = og_props["og:site_name"][0]
            field_sources["publisher"] = ProvenanceSource.OPENGRAPH
        if not canonical_from_meta and og_props.get("og:url"):
            canonical_from_meta = og_props["og:url"][0]
        if not published_at:
            dt = _parse_datetime(_meta_content(soup, prop="article:published_time"))
            if dt:
                published_at = dt
                field_sources["published_at"] = ProvenanceSource.OPENGRAPH
        if not updated_at:
            dt = _parse_datetime(_meta_content(soup, prop="article:modified_time"))
            if dt:
                updated_at = dt
                field_sources["updated_at"] = ProvenanceSource.OPENGRAPH
        if not tags:
            article_tags = [t["content"].strip() for t in soup.find_all("meta", attrs={"property": "article:tag"}) if t.get("content")]
            if article_tags:
                tags = _as_tag_list(article_tags)
                field_sources["tags"] = ProvenanceSource.OPENGRAPH

        # Title priority 4: HTML <title> tag
        if not title and soup.title and soup.title.string:
            t = soup.title.string.strip()
            if t:
                title = t
                field_sources["title"] = ProvenanceSource.HTML_META
        # Title priority 5: URL-based fallback (marked as inferred)
        if not title:
            url_title = _title_from_url(base_url)
            if url_title:
                title = url_title
                field_sources["title"] = ProvenanceSource.INFERRED
        if not description:
            desc = _meta_content(soup, name="description")
            if desc:
                description = desc
                field_sources["description"] = ProvenanceSource.HTML_META
        if not authors:
            author_meta = _meta_content(soup, name="author")
            if author_meta:
                authors = _as_author_list(author_meta)
                if authors:
                    field_sources["author"] = ProvenanceSource.HTML_META
        if not tags:
            kw_meta = _meta_content(soup, name="keywords")
            if kw_meta:
                tags = _as_tag_list(kw_meta)
                if tags:
                    field_sources["tags"] = ProvenanceSource.HTML_META
        if not language:
            html_tag = soup.find("html")
            if html_tag and html_tag.get("lang"):
                lang_raw = str(html_tag["lang"]).strip().split("-")[0].lower()
                if len(lang_raw) in (2, 3) and lang_raw.isalpha():
                    language = lang_raw
                    field_sources["language"] = ProvenanceSource.HTML_META

        # 4. Trafilatura metadata fallback
        if trafilatura_meta:
            if not title and trafilatura_meta.get("title"):
                title = str(trafilatura_meta["title"]).strip()
                field_sources["title"] = ProvenanceSource.TRAFILATURA
            if not description and trafilatura_meta.get("description"):
                description = str(trafilatura_meta["description"]).strip()
                field_sources["description"] = ProvenanceSource.TRAFILATURA
            if not authors and trafilatura_meta.get("author"):
                authors = _as_author_list(trafilatura_meta["author"])
                if authors:
                    field_sources["author"] = ProvenanceSource.TRAFILATURA
            if not published_at and trafilatura_meta.get("date"):
                dt = _parse_datetime(str(trafilatura_meta["date"]))
                if dt:
                    published_at = dt
                    field_sources["published_at"] = ProvenanceSource.TRAFILATURA
            if not publisher and trafilatura_meta.get("sitename"):
                publisher = str(trafilatura_meta["sitename"]).strip()
                field_sources["publisher"] = ProvenanceSource.TRAFILATURA
            if not tags and trafilatura_meta.get("tags"):
                tags = _as_tag_list(trafilatura_meta["tags"])
                if tags:
                    field_sources["tags"] = ProvenanceSource.TRAFILATURA

        # Keep publisher null if unavailable rather than fabricating a fake org name.
        metadata = ArticleMetadata(
            title=title or None,
            description=description or None,
            author=authors,
            published_at=published_at,
            updated_at=updated_at,
            language=language or None,
            tags=tags,
            field_sources=field_sources,
            structured_metadata=structured,
        )
        # Note: canonical domain fallback is handled in SourceInfo, not here.
        _ = extract_domain(base_url)
        return metadata, publisher, canonical_from_meta
