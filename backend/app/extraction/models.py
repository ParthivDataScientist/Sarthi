"""Canonical Pydantic models for SAARTHI Unified Extraction Engine.

Designed as an adapter-neutral contract so future PDF, research paper, RSS,
and API adapters can emit the same document structure.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl


class DocumentType(str, Enum):
    ARTICLE = "article"
    PDF = "pdf"
    RESEARCH_PAPER = "research_paper"
    RSS_ITEM = "rss_item"
    WEBPAGE = "webpage"


class ExtractionStatus(str, Enum):
    SUCCESS = "SUCCESS"
    PARTIAL = "PARTIAL"
    FAILED = "FAILED"
    DUPLICATE = "DUPLICATE"
    REQUIRES_REVIEW = "REQUIRES_REVIEW"


class ElementType(str, Enum):
    HEADING = "heading"
    PARAGRAPH = "paragraph"
    LIST = "list"
    LIST_ITEM = "list_item"
    QUOTE = "quote"
    TABLE = "table"
    IMAGE = "image"
    CAPTION = "caption"
    CODE = "code"


class ProvenanceSource(str, Enum):
    """Distinguishes publisher-provided metadata from extractor-inferred values."""

    JSON_LD = "json_ld"
    OPENGRAPH = "opengraph"
    HTML_META = "html_meta"
    TRAFILATURA = "trafilatura"
    CUSTOM_PARSER = "custom_parser"
    INFERRED = "inferred"


class SourceInfo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_url: str
    canonical_url: str
    domain: str
    publisher: str | None = None
    retrieved_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class ArticleMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = None
    description: str | None = None
    author: list[str] = Field(default_factory=list)
    published_at: datetime | None = None
    updated_at: datetime | None = None
    language: str | None = None
    tags: list[str] = Field(default_factory=list)
    # Tracks where each populated field originated (never fabricated).
    field_sources: dict[str, ProvenanceSource] = Field(default_factory=dict)
    structured_metadata: dict[str, Any] = Field(default_factory=dict)


class ContentElement(BaseModel):
    model_config = ConfigDict(extra="forbid")

    element_id: str
    type: ElementType
    text: str | None = None
    order: int = Field(ge=1)
    heading_level: int | None = Field(default=None, ge=1, le=6)
    attributes: dict[str, Any] = Field(default_factory=dict)


class ImageAsset(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str
    alt: str | None = None
    caption: str | None = None


class DocumentContent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full_text: str = ""
    elements: list[ContentElement] = Field(default_factory=list)
    images: list[ImageAsset] = Field(default_factory=list)


class QualityBreakdown(BaseModel):
    """Transparent, rule-based quality score (0.0 to 1.0).

    Components (sum of max weights = 1.00):
    - title_present: 0.20
    - body_length:   0.45 (scales linearly from min_content_chars to 1500+ chars)
    - structure:     0.15 (headings/paragraphs/elements diversity)
    - metadata:      0.20 (author, published_at, description, language)
    """

    model_config = ConfigDict(extra="forbid")

    total: float = Field(ge=0.0, le=1.0)
    title_score: float = Field(ge=0.0, le=0.20)
    body_length_score: float = Field(ge=0.0, le=0.45)
    structure_score: float = Field(ge=0.0, le=0.15)
    metadata_score: float = Field(ge=0.0, le=0.20)
    char_count: int = Field(ge=0)
    word_count: int = Field(ge=0)
    metadata_completeness: float = Field(ge=0.0, le=1.0)
    issues: list[str] = Field(default_factory=list)


class ExtractionInfo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    method: str
    fetch_stage: Literal["httpx", "playwright"] = "httpx"
    status: ExtractionStatus
    extracted_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    quality_score: float | None = Field(default=None, ge=0.0, le=1.0)
    quality: QualityBreakdown | None = None
    content_sha256: str | None = None
    raw_sha256: str | None = None
    duplicate_of_document_id: str | None = None
    is_new_version: bool = False
    version_no: int | None = None
    error_code: str | None = None
    error_message: str | None = None


class CanonicalDocument(BaseModel):
    """Unified document contract produced by all SAARTHI extraction adapters."""

    model_config = ConfigDict(extra="forbid")

    document_id: str
    document_type: DocumentType = DocumentType.ARTICLE
    source: SourceInfo
    metadata: ArticleMetadata
    content: DocumentContent
    extraction: ExtractionInfo


# ---------------------------------------------------------------------------
# API Request / Response schemas
# ---------------------------------------------------------------------------

class ExtractArticleOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    allow_playwright_fallback: bool = True
    force_refresh: bool = False
    license_code: str | None = None
    sync: bool = Field(
        default=True,
        description="When true, executes inline and returns the completed result. When false, queues in ops.jobs and returns 202.",
    )


class ExtractArticleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: HttpUrl
    options: ExtractArticleOptions = Field(default_factory=ExtractArticleOptions)


class ExtractJobResponse(BaseModel):
    job_id: int
    status: str
    kind: str
    url: str | None = None
    document_id: str | None = None
    version_no: int | None = None
    extraction_status: ExtractionStatus | None = None
    attempts: int
    max_attempts: int
    last_error_code: str | None = None
    created_at: datetime
    finished_at: datetime | None = None
    document: CanonicalDocument | None = None


class DocumentElementsResponse(BaseModel):
    document_id: str
    document_version_id: str
    version_no: int
    element_count: int
    elements: list[ContentElement]
