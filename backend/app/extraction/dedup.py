"""Duplicate and version-change detection decision logic."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class DedupDecisionKind(str, Enum):
    NEW_DOCUMENT = "new_document"
    EXACT_DUPLICATE = "exact_duplicate"
    UPDATED_VERSION = "updated_version"
    SYNDICATED_COPY = "syndicated_copy"


@dataclass(slots=True)
class ExistingDocumentRecord:
    document_id: str
    canonical_url: str
    current_version_no: int | None
    current_clean_sha256: str | None


@dataclass(slots=True)
class DedupDecision:
    kind: DedupDecisionKind
    existing_document_id: str | None = None
    duplicate_of_document_id: str | None = None
    next_version_no: int = 1


class DuplicateDetector:
    """Determines whether an extracted article is new, identical, updated, or syndicated.

    Rules:
    1. Same canonical_url + same clean_sha256 -> EXACT_DUPLICATE (skip new version).
    2. Same canonical_url + different clean_sha256 -> UPDATED_VERSION (preserve old, append v+1).
    3. Different canonical_url + matching clean_sha256 on another publisher -> SYNDICATED_COPY
       (still stored for provenance with duplicate_of_document_id set, never deleted).
    4. Otherwise -> NEW_DOCUMENT.
    """

    @staticmethod
    def decide(
        *,
        existing_by_url: ExistingDocumentRecord | None,
        existing_by_hash: ExistingDocumentRecord | None,
        content_sha256: str,
    ) -> DedupDecision:
        if existing_by_url is not None:
            if existing_by_url.current_clean_sha256 == content_sha256:
                return DedupDecision(
                    kind=DedupDecisionKind.EXACT_DUPLICATE,
                    existing_document_id=existing_by_url.document_id,
                    next_version_no=existing_by_url.current_version_no or 1,
                )
            return DedupDecision(
                kind=DedupDecisionKind.UPDATED_VERSION,
                existing_document_id=existing_by_url.document_id,
                next_version_no=(existing_by_url.current_version_no or 0) + 1,
            )

        if existing_by_hash is not None:
            return DedupDecision(
                kind=DedupDecisionKind.SYNDICATED_COPY,
                duplicate_of_document_id=existing_by_hash.document_id,
                next_version_no=1,
            )

        return DedupDecision(kind=DedupDecisionKind.NEW_DOCUMENT, next_version_no=1)
