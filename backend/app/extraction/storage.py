"""Raw HTML/XML snapshot storage (local disk adapter, swappable for S3/GCS)."""

from __future__ import annotations

from pathlib import Path


class RawSnapshotStore:
    """Stores raw fetched bytes keyed by domain and SHA-256."""

    def __init__(self, base_dir: Path) -> None:
        self._base_dir = base_dir

    def save(
        self,
        *,
        domain: str,
        raw_sha256: str,
        raw_bytes: bytes,
        extension: str = "html",
    ) -> str:
        safe_domain = "".join(c if c.isalnum() or c in ".-_" else "_" for c in domain.lower())
        ext = extension.lstrip(".").lower() or "html"
        prefix = "global/articles" if ext == "html" else f"global/{ext}"
        object_key = f"{prefix}/{safe_domain}/{raw_sha256}.{ext}"
        dest = self._base_dir / object_key
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not dest.exists():
            dest.write_bytes(raw_bytes)
        return object_key

    def load(self, object_key: str) -> bytes:
        """Read previously stored raw bytes by object key."""
        dest = (self._base_dir / object_key).resolve()
        base = self._base_dir.resolve()
        if base not in dest.parents:
            raise ValueError(f"Invalid snapshot object key: {object_key}")
        return dest.read_bytes()
