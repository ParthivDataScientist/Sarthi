"""Structured logging and extraction metrics."""

from __future__ import annotations

import json
import logging
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


class JsonFormatter(logging.Formatter):
    """Formats log records as single-line JSON without leaking sensitive values."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key in ("job_id", "url", "domain", "status", "error_code", "fetch_stage", "duration_ms", "attempt", "backoff_s", "document_id"):
            val = getattr(record, key, None)
            if val is not None:
                payload[key] = val
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def configure_logging(level: str = "INFO") -> None:
    root = logging.getLogger()
    root.setLevel(level.upper())
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root.handlers = [handler]


@dataclass
class ExtractionMetrics:
    """Thread-safe counters and rolling averages for extraction observability."""

    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    total_requests: int = 0
    succeeded: int = 0
    partial: int = 0
    requires_review: int = 0
    failed: int = 0
    duplicates: int = 0
    playwright_fallbacks: int = 0
    db_failures: int = 0
    _total_extraction_ms: float = 0.0
    _total_http_ms: float = 0.0
    _http_count: int = 0
    _completed_count: int = 0

    def record_request(self) -> None:
        with self._lock:
            self.total_requests += 1

    def record_http_fetch(self, duration_ms: float) -> None:
        with self._lock:
            self._total_http_ms += duration_ms
            self._http_count += 1

    def record_playwright_fallback(self) -> None:
        with self._lock:
            self.playwright_fallbacks += 1

    def record_db_failure(self) -> None:
        with self._lock:
            self.db_failures += 1

    def record_outcome(self, status: str, duration_ms: float) -> None:
        with self._lock:
            self._total_extraction_ms += duration_ms
            self._completed_count += 1
            if status == "SUCCESS":
                self.succeeded += 1
            elif status == "PARTIAL":
                self.partial += 1
            elif status == "REQUIRES_REVIEW":
                self.requires_review += 1
            elif status == "DUPLICATE":
                self.duplicates += 1
            else:
                self.failed += 1

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "total_requests": self.total_requests,
                "succeeded": self.succeeded,
                "partial": self.partial,
                "requires_review": self.requires_review,
                "failed": self.failed,
                "duplicates": self.duplicates,
                "playwright_fallbacks": self.playwright_fallbacks,
                "db_failures": self.db_failures,
                "avg_extraction_duration_ms": round(self._total_extraction_ms / self._completed_count, 2)
                if self._completed_count
                else 0.0,
                "avg_http_fetch_duration_ms": round(self._total_http_ms / self._http_count, 2)
                if self._http_count
                else 0.0,
            }
