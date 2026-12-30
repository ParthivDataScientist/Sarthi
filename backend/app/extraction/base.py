"""Adapter interface for SAARTHI Unified Extraction Engine.

Future adapters (PDF, research paper, RSS/Atom, enterprise API) implement
this contract so the normalization, validation, deduplication, and storage
pipeline remains unchanged.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from app.extraction.models import CanonicalDocument, DocumentType


class ExtractionAdapter(ABC):
    """Abstract contract implemented by every source adapter."""

    document_type: DocumentType

    @abstractmethod
    async def extract(
        self,
        source_url: str,
        *,
        options: dict[str, Any] | None = None,
    ) -> CanonicalDocument:
        """Fetch, parse, normalize, and validate a single source item."""
