"""Raw HTML snapshot storage (local disk adapter, swappable for S3/GCS)."""

from __future__ import annotations

from pathlib import Path


class RawSnapshotStore:
    """Stores raw fetched HTML bytes keyed by domain and SHA-256."""

    def __init__(self, base_dir: Path) -> None:
        self._base_dir = base_dir

    def save(self, *, domain: str, raw_sha256: str, raw_bytes: bytes) -> str:
        safe_domain = "".join(c if c.isalnum() or c in ".-_" else "_" for c in domain.lower())
        object_key = f"global/articles/{safe_domain}/{raw_sha256}.html"
        dest = self._base_dir / object_key
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not dest.exists():
            dest.write_bytes(raw_bytes)
        return object_key
