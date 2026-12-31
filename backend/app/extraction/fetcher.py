"""Two-stage article fetcher: HTTPX primary + optional Playwright fallback."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urljoin

import httpx

from app.config import Settings
from app.extraction.errors import ExtractionError, ExtractionErrorCode
from app.extraction.url_security import validate_url

logger = logging.getLogger(__name__)

ALLOWED_CONTENT_TYPES: tuple[str, ...] = (
    "text/html",
    "application/xhtml+xml",
)

BLOCKED_RESOURCE_TYPES: frozenset[str] = frozenset({"image", "media", "font", "stylesheet"})


@dataclass(slots=True)
class FetchResult:
    """Outcome of a successful HTML fetch."""

    requested_url: str
    final_url: str
    status_code: int
    content_type: str
    html: str
    raw_bytes: bytes
    fetch_stage: Literal["httpx", "playwright"]
    duration_ms: float


DEFAULT_ACCEPT_HEADER = "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8"


class ArticleFetcher:
    """Fetches article HTML safely with SSRF checks, size limits, and retry logic."""

    def __init__(
        self,
        settings: Settings,
        *,
        client: httpx.AsyncClient | None = None,
        allowed_content_types: tuple[str, ...] = ALLOWED_CONTENT_TYPES,
        accept_header: str = DEFAULT_ACCEPT_HEADER,
        default_content_type: str = "text/html",
    ) -> None:
        self._settings = settings
        self._external_client = client
        self._owned_client: httpx.AsyncClient | None = None
        self._allowed_content_types = allowed_content_types
        self._accept_header = accept_header
        self._default_content_type = default_content_type

    async def _get_client(self) -> httpx.AsyncClient:
        if self._external_client is not None:
            return self._external_client
        if self._owned_client is None or self._owned_client.is_closed:
            timeout = httpx.Timeout(
                connect=self._settings.http_connect_timeout_seconds,
                read=self._settings.http_read_timeout_seconds,
                write=self._settings.http_read_timeout_seconds,
                pool=self._settings.http_connect_timeout_seconds,
            )
            self._owned_client = httpx.AsyncClient(
                timeout=timeout,
                follow_redirects=False,  # Manual redirect loop for SSRF validation on every hop.
                headers={
                    "User-Agent": self._settings.http_user_agent,
                    "Accept": self._accept_header,
                    "Accept-Language": "en-US,en;q=0.8",
                },
            )
        return self._owned_client

    async def aclose(self) -> None:
        if self._owned_client is not None and not self._owned_client.is_closed:
            await self._owned_client.aclose()

    def _validate_content_type(self, content_type_header: str) -> str:
        media_type = content_type_header.split(";", 1)[0].strip().lower()
        if media_type and not any(media_type == allowed for allowed in self._allowed_content_types):
            raise ExtractionError(
                ExtractionErrorCode.UNSUPPORTED_CONTENT_TYPE,
                f"Unsupported content type '{media_type}'. Expected one of {self._allowed_content_types}.",
                retryable=False,
                details={"content_type": media_type},
            )
        return media_type or self._default_content_type

    async def fetch_httpx(self, url: str) -> FetchResult:
        """Stage 1: Fetch HTML via HTTPX with strict redirect SSRF checks and size limit."""
        validate_url(url, allow_private_ips=self._settings.allow_private_ips)
        client = await self._get_client()
        started = time.perf_counter()

        last_error: ExtractionError | None = None
        for attempt in range(self._settings.http_max_retries + 1):
            current_url = url
            try:
                for _hop in range(self._settings.http_max_redirects + 1):
                    validate_url(current_url, allow_private_ips=self._settings.allow_private_ips)
                    async with client.stream("GET", current_url) as response:
                        if response.status_code in (301, 302, 303, 307, 308):
                            location = response.headers.get("location")
                            if not location:
                                raise ExtractionError(
                                    ExtractionErrorCode.HTTP_ERROR,
                                    "Redirect response missing Location header.",
                                    http_status=response.status_code,
                                    retryable=False,
                                )
                            current_url = urljoin(current_url, location)
                            continue

                        if response.status_code >= 400:
                            retryable = response.status_code in (429, 500, 502, 503, 504)
                            raise ExtractionError(
                                ExtractionErrorCode.HTTP_ERROR,
                                f"Target returned HTTP {response.status_code}.",
                                http_status=response.status_code,
                                retryable=retryable,
                            )

                        content_type = self._validate_content_type(
                            response.headers.get("content-type", "")
                        )

                        # Enforce streaming maximum byte limit to prevent memory exhaustion.
                        content_length = response.headers.get("content-length")
                        if content_length and content_length.isdigit():
                            if int(content_length) > self._settings.http_max_response_bytes:
                                raise ExtractionError(
                                    ExtractionErrorCode.HTTP_ERROR,
                                    "Response exceeds maximum allowed size.",
                                    retryable=False,
                                    details={"max_bytes": self._settings.http_max_response_bytes},
                                )

                        chunks: list[bytes] = []
                        total = 0
                        async for chunk in response.aiter_bytes():
                            total += len(chunk)
                            if total > self._settings.http_max_response_bytes:
                                raise ExtractionError(
                                    ExtractionErrorCode.HTTP_ERROR,
                                    "Response body exceeded maximum allowed size while streaming.",
                                    retryable=False,
                                    details={"max_bytes": self._settings.http_max_response_bytes},
                                )
                            chunks.append(chunk)

                        raw_bytes = b"".join(chunks)
                        encoding = response.encoding or "utf-8"
                        html = raw_bytes.decode(encoding, errors="replace")
                        duration_ms = round((time.perf_counter() - started) * 1000, 2)
                        return FetchResult(
                            requested_url=url,
                            final_url=str(response.url),
                            status_code=response.status_code,
                            content_type=content_type,
                            html=html,
                            raw_bytes=raw_bytes,
                            fetch_stage="httpx",
                            duration_ms=duration_ms,
                        )

                raise ExtractionError(
                    ExtractionErrorCode.HTTP_ERROR,
                    f"Exceeded maximum redirects ({self._settings.http_max_redirects}).",
                    retryable=False,
                )

            except httpx.TimeoutException as exc:
                last_error = ExtractionError(
                    ExtractionErrorCode.FETCH_TIMEOUT,
                    f"Timed out fetching URL: {exc.__class__.__name__}",
                    retryable=True,
                )
            except httpx.NetworkError as exc:
                last_error = ExtractionError(
                    ExtractionErrorCode.NETWORK_ERROR,
                    f"Network error fetching URL: {exc.__class__.__name__}",
                    retryable=True,
                )
            except ExtractionError as exc:
                if not exc.retryable or attempt >= self._settings.http_max_retries:
                    raise
                last_error = exc

            if attempt < self._settings.http_max_retries:
                backoff = min(0.5 * (2**attempt), 4.0)
                logger.info("Retrying HTTP fetch", extra={"url": url, "attempt": attempt + 1, "backoff_s": backoff})
                await asyncio.sleep(backoff)

        assert last_error is not None
        raise last_error

    async def fetch_playwright(self, url: str) -> FetchResult:
        """Stage 2: Render JavaScript-heavy pages using Playwright with SSRF route guards."""
        if not self._settings.playwright_enabled:
            raise ExtractionError(
                ExtractionErrorCode.BROWSER_RENDERING_ERROR,
                "Playwright fallback is disabled by configuration.",
                retryable=False,
            )

        validate_url(url, allow_private_ips=self._settings.allow_private_ips)
        started = time.perf_counter()

        try:
            from playwright.async_api import async_playwright
        except ImportError as exc:
            raise ExtractionError(
                ExtractionErrorCode.BROWSER_RENDERING_ERROR,
                "Playwright package is not installed.",
                retryable=False,
            ) from exc

        async def _route_guard(route) -> None:
            req = route.request
            if req.resource_type in BLOCKED_RESOURCE_TYPES:
                await route.abort()
                return
            try:
                validate_url(req.url, allow_private_ips=self._settings.allow_private_ips)
            except ExtractionError:
                await route.abort()
                return
            await route.continue_()

        try:
            async with async_playwright() as p:
                browser = await p.chromium.launch(headless=True)
                try:
                    context = await browser.new_context(
                        user_agent=self._settings.http_user_agent,
                        java_script_enabled=True,
                    )
                    try:
                        page = await context.new_page()
                        await page.route("**/*", _route_guard)
                        response = await page.goto(
                            url,
                            wait_until="domcontentloaded",
                            timeout=self._settings.playwright_timeout_ms,
                        )
                        try:
                            await page.wait_for_load_state("networkidle", timeout=5000)
                        except Exception:
                            # Some pages keep long-polling connections open; domcontentloaded is sufficient.
                            pass

                        final_url = page.url
                        validate_url(final_url, allow_private_ips=self._settings.allow_private_ips)
                        html = await page.content()
                        raw_bytes = html.encode("utf-8", errors="replace")
                        if len(raw_bytes) > self._settings.http_max_response_bytes:
                            raise ExtractionError(
                                ExtractionErrorCode.BROWSER_RENDERING_ERROR,
                                "Rendered HTML exceeded maximum allowed size.",
                                retryable=False,
                            )

                        status_code = response.status if response is not None else 200
                        duration_ms = round((time.perf_counter() - started) * 1000, 2)
                        return FetchResult(
                            requested_url=url,
                            final_url=final_url,
                            status_code=status_code,
                            content_type="text/html",
                            html=html,
                            raw_bytes=raw_bytes,
                            fetch_stage="playwright",
                            duration_ms=duration_ms,
                        )
                    finally:
                        await context.close()
                finally:
                    await browser.close()
        except ExtractionError:
            raise
        except Exception as exc:
            raise ExtractionError(
                ExtractionErrorCode.BROWSER_RENDERING_ERROR,
                f"Playwright rendering failed: {exc}",
                retryable=True,
            ) from exc
