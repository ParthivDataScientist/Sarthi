"""Main article content extraction using Trafilatura + ordered BeautifulSoup elements."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urljoin
from xml.etree import ElementTree as ET

import trafilatura
from bs4 import BeautifulSoup, Tag

from app.extraction.models import ContentElement, ElementType, ImageAsset

WHITESPACE_RE = re.compile(r"[ \t\r\f\v]+")
NEWLINES_RE = re.compile(r"\n{3,}")


def _clean_text(text: str) -> str:
    lines = [WHITESPACE_RE.sub(" ", line).strip() for line in text.splitlines()]
    joined = "\n".join(line for line in lines if line)
    return NEWLINES_RE.sub("\n\n", joined).strip()


@dataclass(slots=True)
class ExtractedArticle:
    """Raw extracted article content and structured elements before normalization."""

    full_text: str
    elements: list[ContentElement] = field(default_factory=list)
    images: list[ImageAsset] = field(default_factory=list)
    trafilatura_meta: dict[str, Any] = field(default_factory=dict)
    method: str = "trafilatura"


class ArticleExtractor:
    """Extracts main article text, ordered elements, and images without navigation noise."""

    def extract(self, raw_html: str, clean_soup: BeautifulSoup, base_url: str) -> ExtractedArticle:
        trafilatura_meta: dict[str, Any] = {}
        elements: list[ContentElement] = []
        images: list[ImageAsset] = []
        full_text = ""
        method = "trafilatura"

        # 1. Primary extraction with Trafilatura JSON (gives clean text + metadata).
        try:
            traf_json = trafilatura.extract(
                raw_html,
                url=base_url,
                output_format="json",
                with_metadata=True,
                include_comments=False,
                include_tables=True,
                include_images=False,
                favor_precision=False,
            )
            if traf_json:
                data = json.loads(traf_json)
                full_text = _clean_text(str(data.get("text") or ""))
                trafilatura_meta = {
                    k: data.get(k)
                    for k in ("title", "description", "author", "date", "sitename", "tags", "categories", "language")
                    if data.get(k)
                }
        except Exception:
            full_text = ""

        # 2. Extract ordered structural elements from Trafilatura XML (best boilerplate removal).
        try:
            traf_xml = trafilatura.extract(
                raw_html,
                url=base_url,
                output_format="xml",
                include_comments=False,
                include_tables=True,
                include_formatting=True,
            )
            if traf_xml:
                elements = self._elements_from_trafilatura_xml(traf_xml)
        except Exception:
            elements = []

        # 3. Extract images + captions from the main article container in BeautifulSoup.
        main_container = self._find_main_container(clean_soup)
        if main_container is not None:
            images = self._extract_images(main_container, base_url)

        # 4. Custom BeautifulSoup fallback if Trafilatura yielded insufficient text or elements.
        if len(full_text) < 100 or not elements:
            fallback_elements = self._elements_from_soup(main_container or clean_soup.body, base_url)
            fallback_text = _clean_text(
                "\n\n".join(el.text for el in fallback_elements if el.text and el.type != ElementType.IMAGE)
            )
            if len(fallback_text) > len(full_text):
                full_text = fallback_text
                elements = fallback_elements
                method = "custom_parser"
            elif not elements and fallback_elements:
                elements = fallback_elements

        # Ensure full_text is populated if elements exist
        if not full_text and elements:
            full_text = _clean_text(
                "\n\n".join(el.text for el in elements if el.text and el.type != ElementType.IMAGE)
            )

        # Append image elements with captions at the end if not already captured
        existing_img_urls = {
            str(el.attributes.get("url")) for el in elements if el.type == ElementType.IMAGE and el.attributes.get("url")
        }
        next_order = len(elements) + 1
        for img in images:
            if img.url not in existing_img_urls:
                elements.append(
                    ContentElement(
                        element_id=f"el-{next_order}",
                        type=ElementType.IMAGE,
                        text=img.caption or img.alt,
                        order=next_order,
                        attributes={"url": img.url, "alt": img.alt, "caption": img.caption},
                    )
                )
                next_order += 1

        return ExtractedArticle(
            full_text=full_text,
            elements=elements,
            images=images,
            trafilatura_meta=trafilatura_meta,
            method=method,
        )

    @staticmethod
    def _elements_from_trafilatura_xml(xml_text: str) -> list[ContentElement]:
        elements: list[ContentElement] = []
        root = ET.fromstring(xml_text)
        main = root.find("main")
        container = main if main is not None else root

        order = 1
        for node in container.iter():
            tag = node.tag.lower()
            if tag == "head":
                text = _clean_text("".join(node.itertext()))
                if text:
                    rend = (node.attrib.get("rend") or "h2").lower()
                    level = int(rend[1]) if len(rend) == 2 and rend[0] == "h" and rend[1].isdigit() else 2
                    level = max(1, min(6, level))
                    elements.append(
                        ContentElement(
                            element_id=f"el-{order}",
                            type=ElementType.HEADING,
                            text=text,
                            order=order,
                            heading_level=level,
                        )
                    )
                    order += 1
            elif tag == "p":
                text = _clean_text("".join(node.itertext()))
                if text:
                    elements.append(
                        ContentElement(
                            element_id=f"el-{order}",
                            type=ElementType.PARAGRAPH,
                            text=text,
                            order=order,
                        )
                    )
                    order += 1
            elif tag == "item":
                text = _clean_text("".join(node.itertext()))
                if text:
                    elements.append(
                        ContentElement(
                            element_id=f"el-{order}",
                            type=ElementType.LIST_ITEM,
                            text=text,
                            order=order,
                        )
                    )
                    order += 1
            elif tag == "quote":
                text = _clean_text("".join(node.itertext()))
                if text:
                    elements.append(
                        ContentElement(
                            element_id=f"el-{order}",
                            type=ElementType.QUOTE,
                            text=text,
                            order=order,
                        )
                    )
                    order += 1
            elif tag == "table":
                text = _clean_text(" ".join(t.strip() for t in node.itertext() if t.strip()))
                if text:
                    elements.append(
                        ContentElement(
                            element_id=f"el-{order}",
                            type=ElementType.TABLE,
                            text=text,
                            order=order,
                        )
                    )
                    order += 1
        return elements

    @staticmethod
    def _find_main_container(soup: BeautifulSoup) -> Tag | None:
        # Remove obvious chrome tags before locating main content.
        for candidate_sel in ("article", "main", '[role="main"]', ".article-body", ".post-content", "#content"):
            found = soup.select_one(candidate_sel)
            if isinstance(found, Tag):
                return found
        return soup.body if isinstance(soup.body, Tag) else None

    @staticmethod
    def _elements_from_soup(container: Tag | None, base_url: str) -> list[ContentElement]:
        if container is None:
            return []
        elements: list[ContentElement] = []
        skip_parents = {"nav", "header", "footer", "aside"}
        order = 1

        for node in container.find_all(["h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "blockquote", "figure"]):
            if any(p.name in skip_parents for p in node.parents if isinstance(p, Tag)):
                continue
            tag = node.name.lower()
            if tag.startswith("h") and len(tag) == 2 and tag[1].isdigit():
                text = _clean_text(node.get_text(" ", strip=True))
                if text:
                    elements.append(
                        ContentElement(
                            element_id=f"el-{order}",
                            type=ElementType.HEADING,
                            text=text,
                            order=order,
                            heading_level=int(tag[1]),
                        )
                    )
                    order += 1
            elif tag == "p":
                if node.find_parent("blockquote"):
                    continue
                text = _clean_text(node.get_text(" ", strip=True))
                if text:
                    elements.append(
                        ContentElement(element_id=f"el-{order}", type=ElementType.PARAGRAPH, text=text, order=order)
                    )
                    order += 1
            elif tag == "li":
                text = _clean_text(node.get_text(" ", strip=True))
                if text:
                    elements.append(
                        ContentElement(element_id=f"el-{order}", type=ElementType.LIST_ITEM, text=text, order=order)
                    )
                    order += 1
            elif tag == "blockquote":
                text = _clean_text(node.get_text(" ", strip=True))
                if text:
                    elements.append(
                        ContentElement(element_id=f"el-{order}", type=ElementType.QUOTE, text=text, order=order)
                    )
                    order += 1
            elif tag == "figure":
                img = node.find("img")
                cap = node.find("figcaption")
                if img and img.get("src"):
                    img_url = urljoin(base_url, str(img["src"]).strip())
                    alt = str(img.get("alt") or "").strip() or None
                    caption = _clean_text(cap.get_text(" ", strip=True)) if cap else None
                    elements.append(
                        ContentElement(
                            element_id=f"el-{order}",
                            type=ElementType.IMAGE,
                            text=caption or alt,
                            order=order,
                            attributes={"url": img_url, "alt": alt, "caption": caption},
                        )
                    )
                    order += 1
        return elements

    @staticmethod
    def _extract_images(container: Tag, base_url: str) -> list[ImageAsset]:
        seen: set[str] = set()
        images: list[ImageAsset] = []
        skip_parents = {"nav", "header", "footer", "aside"}

        for img in container.find_all("img"):
            if any(p.name in skip_parents for p in img.parents if isinstance(p, Tag)):
                continue
            src = img.get("src") or img.get("data-src")
            if not src or str(src).startswith("data:"):
                continue
            url = urljoin(base_url, str(src).strip())
            if url in seen:
                continue
            seen.add(url)
            alt = str(img.get("alt") or "").strip() or None
            caption: str | None = None
            fig = img.find_parent("figure")
            if fig:
                fc = fig.find("figcaption")
                if fc:
                    caption = _clean_text(fc.get_text(" ", strip=True)) or None
            images.append(ImageAsset(url=url, alt=alt, caption=caption))
        return images
