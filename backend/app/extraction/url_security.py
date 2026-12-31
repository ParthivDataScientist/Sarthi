"""URL validation, normalization, and SSRF protection."""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

from app.extraction.errors import ExtractionError, ExtractionErrorCode

ALLOWED_SCHEMES: frozenset[str] = frozenset({"http", "https"})

# Well-known cloud metadata hostnames and IPs blocked explicitly.
BLOCKED_HOSTNAMES: frozenset[str] = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "metadata.google.internal",
        "metadata",
        "169.254.169.254",
        "100.100.100.200",
    }
)

# Tracking parameters stripped during canonical URL normalization.
TRACKING_PARAM_PREFIXES: tuple[str, ...] = ("utm_", "ga_", "mc_", "at_", "fbclid", "gclid", "ref_src")
TRACKING_PARAMS: frozenset[str] = frozenset(
    {"fbclid", "gclid", "dclid", "msclkid", "yclid", "twclid", "igshid", "spm", "_hsenc", "_hsmi"}
)


def _is_blocked_ip(ip_str: str) -> bool:
    """Return True if the IP is loopback, private, link-local, reserved, or multicast."""
    ip = ipaddress.ip_address(ip_str)
    # Unwrap IPv4-mapped IPv6 addresses (e.g. ::ffff:127.0.0.1)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_url(url: str, *, allow_private_ips: bool = False) -> str:
    """Validate URL syntax, scheme, and SSRF constraints. Returns trimmed URL."""
    if not url or not isinstance(url, str):
        raise ExtractionError(ExtractionErrorCode.INVALID_URL, "URL must be a non-empty string.")

    cleaned = url.strip()
    if len(cleaned) > 2000:
        raise ExtractionError(
            ExtractionErrorCode.INVALID_URL,
            "URL exceeds maximum supported length (2000 characters).",
        )

    parts = urlsplit(cleaned)
    scheme = parts.scheme.lower()
    if scheme not in ALLOWED_SCHEMES:
        raise ExtractionError(
            ExtractionErrorCode.INVALID_URL,
            f"Unsupported URL scheme '{scheme}'. Only http and https are allowed.",
        )

    if not parts.hostname:
        raise ExtractionError(ExtractionErrorCode.INVALID_URL, "URL is missing a hostname.")

    if parts.username is not None or parts.password is not None:
        raise ExtractionError(
            ExtractionErrorCode.INVALID_URL,
            "URLs containing embedded credentials are not allowed.",
        )

    hostname = parts.hostname.lower().rstrip(".")
    if not allow_private_ips:
        if hostname in BLOCKED_HOSTNAMES or hostname.endswith(".local") or hostname.endswith(".internal"):
            raise ExtractionError(
                ExtractionErrorCode.INVALID_URL,
                f"Access to host '{hostname}' is blocked by security policy.",
            )

        # If hostname is a literal IP, check it directly before DNS lookup.
        try:
            if _is_blocked_ip(hostname):
                raise ExtractionError(
                    ExtractionErrorCode.INVALID_URL,
                    f"Access to private or reserved IP '{hostname}' is blocked.",
                )
        except ValueError:
            # Not a literal IP; resolve via DNS and inspect every returned address.
            try:
                infos = socket.getaddrinfo(hostname, parts.port or (443 if scheme == "https" else 80), type=socket.SOCK_STREAM)
            except socket.gaierror as exc:
                raise ExtractionError(
                    ExtractionErrorCode.NETWORK_ERROR,
                    f"DNS resolution failed for host '{hostname}'.",
                    details={"hostname": hostname},
                ) from exc

            if not infos:
                raise ExtractionError(
                    ExtractionErrorCode.NETWORK_ERROR,
                    f"No IP addresses resolved for host '{hostname}'.",
                )

            for info in infos:
                ip_addr = info[4][0]
                if _is_blocked_ip(ip_addr):
                    raise ExtractionError(
                        ExtractionErrorCode.INVALID_URL,
                        f"Host '{hostname}' resolves to a blocked private/reserved IP address.",
                    )

    return cleaned


def normalize_url(url: str, *, base_url: str | None = None) -> str:
    """Produce a normalized canonical URL (lowercased scheme/host, no fragment/tracking params)."""
    resolved = urljoin(base_url, url.strip()) if base_url else url.strip()
    parts = urlsplit(resolved)
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower().rstrip(".")
    port = parts.port
    if (scheme == "http" and port == 80) or (scheme == "https" and port == 443):
        port = None
    netloc = f"{host}:{port}" if port else host

    # Normalize path: collapse trailing slash except root
    path = parts.path or "/"
    if len(path) > 1 and path.endswith("/"):
        path = path.rstrip("/")

    # Strip tracking query parameters and sort the remainder deterministically
    query_items = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=False)
        if k.lower() not in TRACKING_PARAMS
        and not any(k.lower().startswith(p) for p in TRACKING_PARAM_PREFIXES)
    ]
    query_items.sort()
    query = urlencode(query_items, doseq=True)

    return urlunsplit((scheme, netloc, path, query, ""))


def extract_domain(url: str) -> str:
    """Return normalized domain without leading 'www.'."""
    host = (urlsplit(url).hostname or "").lower().rstrip(".")
    return host[4:] if host.startswith("www.") else host
