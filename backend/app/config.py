"""Environment-driven configuration for SAARTHI Unified Extraction Engine."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables (SAARTHI_ prefix)."""

    model_config = SettingsConfigDict(
        env_prefix="SAARTHI_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    env: Literal["development", "staging", "production", "test"] = "development"
    log_level: str = "INFO"

    # Database (reuses existing SAARTHI PostgreSQL instance)
    database_url: str = "postgresql://postgres@localhost:5433/saarthi"
    db_pool_min: int = 1
    db_pool_max: int = 10

    # Source defaults (must match core.license_policies rows with allows_global=true)
    default_license_code: str = "open_government"
    default_source_kind: Literal["news", "government", "regulator", "industry_report", "company"] = "news"
    default_trust_tier: int = Field(default=2, ge=1, le=3)

    # Local raw HTML snapshot storage (swap with S3/GCS client in production)
    raw_storage_dir: Path = Path("./data/raw")

    # Stage 1: HTTPX fetching
    http_connect_timeout_seconds: float = Field(default=10.0, gt=0)
    http_read_timeout_seconds: float = Field(default=20.0, gt=0)
    http_max_redirects: int = Field(default=5, ge=0, le=10)
    http_max_response_bytes: int = Field(default=5 * 1024 * 1024, gt=1024)
    http_user_agent: str = "SAARTHI-Extractor/1.0 (+https://saarthi.local/bot)"
    http_max_retries: int = Field(default=2, ge=0, le=5)

    # Stage 2: Playwright fallback
    playwright_enabled: bool = True
    playwright_timeout_ms: int = Field(default=25_000, gt=1000)
    playwright_min_text_chars: int = Field(default=250, ge=0)

    # Validation thresholds
    min_content_chars: int = Field(default=120, ge=1)
    min_full_content_chars: int = Field(default=300, ge=1)
    max_job_attempts: int = Field(default=5, ge=1, le=10)

    # Language detection
    language_detector: Literal["py3langid", "fasttext"] = "py3langid"

    # XML extraction security & limits
    xml_max_bytes: int = Field(default=5 * 1024 * 1024, gt=1024)
    xml_max_depth: int = Field(default=64, ge=4, le=256)
    xml_max_elements: int = Field(default=50_000, ge=100)
    xml_max_items_per_feed: int = Field(default=500, ge=1)

    # RSS automatic article enrichment
    rss_enrichment_enabled: bool = True
    rss_enrichment_concurrency: int = Field(default=3, ge=1, le=20)
    rss_enrichment_max_items: int = Field(default=50, ge=1, le=500)

    # PDF extraction & selective OCR
    pdf_max_bytes: int = Field(default=25 * 1024 * 1024, gt=1024)
    pdf_max_pages: int = Field(default=300, ge=1, le=2000)
    pdf_min_page_chars: int = Field(default=40, ge=0)
    pdf_ocr_enabled: bool = True
    pdf_ocr_dpi: int = Field(default=200, ge=72, le=400)
    pdf_ocr_timeout_seconds: int = Field(default=30, ge=5, le=300)
    pdf_ocr_language: str = "eng"
    pdf_tesseract_cmd: str | None = None
    pdf_table_extraction_enabled: bool = True

    # Security: allow private/loopback IPs only in automated tests with explicit override
    allow_private_ips: bool = False

    # Extraction recipe version recorded in ops.processing_versions
    extractor_code_version: str = "1.0.0"
    canonical_schema_version: str = "article-canonical-1.0"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()
