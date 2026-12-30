"""Structured error categories for the Unified Extraction Engine."""

from __future__ import annotations

from enum import Enum
from typing import Any


class ExtractionErrorCode(str, Enum):
    """Canonical error codes recorded in API responses, logs, and ops.jobs.last_error_code."""

    INVALID_URL = "INVALID_URL"
    NETWORK_ERROR = "NETWORK_ERROR"
    HTTP_ERROR = "HTTP_ERROR"
    UNSUPPORTED_CONTENT_TYPE = "UNSUPPORTED_CONTENT_TYPE"
    FETCH_TIMEOUT = "FETCH_TIMEOUT"
    PARSING_ERROR = "PARSING_ERROR"
    EXTRACTION_FAILED = "EXTRACTION_FAILED"
    INSUFFICIENT_CONTENT = "INSUFFICIENT_CONTENT"
    DUPLICATE_DOCUMENT = "DUPLICATE_DOCUMENT"
    DATABASE_ERROR = "DATABASE_ERROR"
    BROWSER_RENDERING_ERROR = "BROWSER_RENDERING_ERROR"


# Errors where retrying the job later may succeed.
RETRYABLE_ERROR_CODES: frozenset[ExtractionErrorCode] = frozenset(
    {
        ExtractionErrorCode.NETWORK_ERROR,
        ExtractionErrorCode.FETCH_TIMEOUT,
        ExtractionErrorCode.BROWSER_RENDERING_ERROR,
        ExtractionErrorCode.DATABASE_ERROR,
    }
)


class ExtractionError(Exception):
    """Typed domain exception carrying an ExtractionErrorCode and safe details."""

    def __init__(
        self,
        code: ExtractionErrorCode,
        message: str,
        *,
        http_status: int | None = None,
        retryable: bool | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status
        self.retryable = (
            retryable if retryable is not None else code in RETRYABLE_ERROR_CODES
        )
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        """Serialize error safely for API responses and structured logs."""
        payload: dict[str, Any] = {
            "code": self.code.value,
            "message": self.message,
            "retryable": self.retryable,
        }
        if self.http_status is not None:
            payload["http_status"] = self.http_status
        if self.details:
            payload["details"] = self.details
        return payload
