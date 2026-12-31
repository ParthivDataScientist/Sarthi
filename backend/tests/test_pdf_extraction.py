"""Comprehensive tests for SAARTHI's PDF Extraction Engine (digital, scanned, hybrid, tables, security, upload & URL)."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import fitz  # PyMuPDF
import httpx
import pytest
import respx

from app.config import Settings
from app.extraction.adapters.article import ArticleExtractionAdapter
from app.extraction.dedup import DedupDecision, DedupDecisionKind, ExistingDocumentRecord
from app.extraction.errors import ExtractionError, ExtractionErrorCode
from app.extraction.fetcher import ArticleFetcher
from app.extraction.models import (
    CanonicalDocument,
    DocumentType,
    ElementType,
    ExtractionStatus,
    ExtractPdfOptions,
    PdfProfile,
    ProvenanceSource,
)
from app.extraction.pdf import (
    OcrPageResult,
    PdfExtractionAdapter,
    PdfFetcher,
    PdfOcrEngine,
    analyze_page,
    parse_pdf_date,
    validate_pdf_bytes,
)
from app.extraction.service import ExtractionService
from app.extraction.storage import RawSnapshotStore
from app.observability import ExtractionMetrics


# ---------------------------------------------------------------------------
# In-memory PDF fixture builders (powered by PyMuPDF)
# ---------------------------------------------------------------------------

def _make_digital_article_pdf() -> bytes:
    doc = fitz.open()
    doc.set_metadata(
        {
            "title": "Global Bromine Market Outlook 2027",
            "author": "Priya Nair, David Chen",
            "subject": "Quarterly specialty chemicals capacity and supply analysis.",
            "keywords": "bromine, chemicals, supply chain",
            "creator": "SAARTHI Research Desk",
            "creationDate": "D:20261201103000Z",
        }
    )
    page = doc.new_page()
    page.insert_text((50, 70), "Global Bromine Market Outlook 2027", fontsize=18)
    page.insert_textbox(
        fitz.Rect(50, 105, 550, 260),
        "Global bromine supply tightened significantly during the fourth quarter due to planned maintenance "
        "shutdowns across two coastal production hubs. Downstream flame-retardant and agrochemical manufacturers "
        "increased safety stock allocations ahead of the winter cycle, supporting modest spot price firmness "
        "throughout European and Asian chemical distribution terminals.",
        fontsize=11,
    )
    page.insert_textbox(
        fitz.Rect(50, 270, 550, 380),
        "Analysts project utilization rates to normalize early in the first quarter as inspection milestones "
        "conclude and logistics turnaround times ease across major maritime export corridors.",
        fontsize=11,
    )
    data = doc.tobytes()
    doc.close()
    return data


def _make_report_pdf_with_table() -> bytes:
    doc = fitz.open()
    doc.set_metadata({"title": "Annual Specialty Chemical Report", "author": "Research Team"})

    p1 = doc.new_page()
    p1.insert_text((50, 60), "Executive Summary", fontsize=16)
    p1.insert_text(
        (50, 100),
        "This report evaluates industrial bromine recovery efficiency, regional export volumes, and capital "
        "expenditure plans across specialty chemical facilities operating throughout the fiscal year. "
        "Production reliability improved markedly across continuous oxidation units.",
        fontsize=11,
    )
    p1.insert_text((50, 165), "Methodology", fontsize=14)
    p1.insert_text(
        (50, 195),
        "Facility utilization figures were compiled from quarterly plant disclosures, maritime port manifests, "
        "and verified engineering benchmarks covering twenty-four commercial sites worldwide.",
        fontsize=11,
    )

    # Draw a crisp bordered table for pdfplumber
    x0, y0, col_w, row_h = 50, 250, 160, 28
    rows = [
        ("Region", "Capacity (kt)", "Growth (%)"),
        ("Asia Pacific", "145", "6.2"),
        ("Europe", "88", "3.1"),
    ]
    for r_idx, row in enumerate(rows):
        for c_idx, cell in enumerate(row):
            rect = fitz.Rect(x0 + c_idx * col_w, y0 + r_idx * row_h, x0 + (c_idx + 1) * col_w, y0 + (r_idx + 1) * row_h)
            p1.draw_rect(rect, color=(0, 0, 0), width=1)
            p1.insert_text((rect.x0 + 8, rect.y0 + 18), cell, fontsize=10)

    p2 = doc.new_page()
    p2.insert_text((50, 60), "References", fontsize=14)
    p2.insert_text(
        (50, 95),
        "1. Industrial Halogen Survey 2026. Global Chemical Engineering Institute. "
        "2. Maritime Export Terminal Review Q4 2026. Port Logistics Council.",
        fontsize=11,
    )
    p2.insert_text((50, 150), "Appendix", fontsize=14)
    p2.insert_text((50, 180), "Detailed facility conversion assumptions and historical quarterly baselines.", fontsize=11)

    data = doc.tobytes()
    doc.close()
    return data


def _make_blank_image_bytes() -> bytes:
    """Create a tiny valid PNG image using PyMuPDF Pixmap."""
    pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 100, 100), False)
    pix.clear_with(255)
    return pix.tobytes("png")


def _make_scanned_pdf() -> bytes:
    doc = fitz.open()
    doc.set_metadata({"title": "Scanned Quarterly Report", "author": "Operations Desk", "subject": "Q4 scan"})
    page = doc.new_page()
    page.insert_image(fitz.Rect(20, 20, 500, 700), stream=_make_blank_image_bytes())
    data = doc.tobytes()
    doc.close()
    return data


def _make_hybrid_pdf() -> bytes:
    doc = fitz.open()
    doc.set_metadata({"title": "Hybrid Chemical Report", "author": "Operations Desk", "subject": "Mixed digital/scan"})
    p1 = doc.new_page()
    p1.insert_text((50, 70), "Digital First Page", fontsize=16)
    p1.insert_textbox(
        fitz.Rect(50, 105, 550, 260),
        "This first page contains a complete digital text layer with sufficient characters so that OCR "
        "is never invoked unnecessarily on native PDF content, saving CPU time and preserving accuracy "
        "across large industrial reports and technical documents.",
        fontsize=11,
    )
    p2 = doc.new_page()
    p2.insert_image(fitz.Rect(20, 20, 500, 700), stream=_make_blank_image_bytes())
    data = doc.tobytes()
    doc.close()
    return data


def _make_encrypted_pdf() -> bytes:
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((50, 70), "Secret document")
    data = doc.tobytes(encryption=fitz.PDF_ENCRYPT_AES_256, user_pw="secret123", owner_pw="owner123")
    doc.close()
    return data


class _FakeOcrEngine(PdfOcrEngine):
    def __init__(self, texts_by_page: dict[int, str], fail_pages: set[int] | None = None) -> None:
        super().__init__()
        self.called_pages: list[int] = []
        self._texts = texts_by_page
        self._fail = fail_pages or set()

    def ocr_page(self, page: Any, *, page_no: int) -> OcrPageResult:
        self.called_pages.append(page_no)
        if page_no in self._fail:
            return OcrPageResult(page_no=page_no, text="", succeeded=False, error="ocr_timeout")
        txt = self._texts.get(page_no, "")
        return OcrPageResult(page_no=page_no, text=txt, succeeded=bool(txt))


class _MemoryRepo:
    def __init__(self) -> None:
        self.docs: dict[str, CanonicalDocument] = {}
        self.by_url: dict[str, str] = {}
        self.by_hash: dict[str, str] = {}
        self.jobs: dict[int, dict[str, Any]] = {}
        self._next_job = 1

    def create_or_get_job(self, *, url: str, idempotency_key: str, options: dict[str, Any], kind: str | None = None):
        jid = self._next_job
        self._next_job += 1
        job = {
            "id": jid,
            "kind": kind or "extract_article",
            "status": "queued",
            "payload": {"url": url, "options": options},
            "attempts": 0,
            "max_attempts": 5,
            "last_error_code": None,
            "created_at": datetime.now(timezone.utc),
            "finished_at": None,
        }
        self.jobs[jid] = job
        return job

    def claim_specific_job(self, job_id: int):
        j = self.jobs[job_id]
        j["status"] = "running"
        j["attempts"] += 1
        return j, "tok"

    def finish_job(self, job_id: int, token: str, *, error_code: str | None = None):
        j = self.jobs[job_id]
        j["status"] = "failed" if error_code else "succeeded"
        j["last_error_code"] = error_code
        j["finished_at"] = datetime.now(timezone.utc)
        return j

    def update_job_result_meta(self, job_id: int, *, document_id, version_no, extraction_status) -> None:
        self.jobs[job_id]["payload"].update(
            {"document_id": document_id, "version_no": version_no, "extraction_status": extraction_status}
        )

    def get_or_create_processing_version(self) -> str:
        return "pv-pdf"

    def find_existing_by_url(self, canonical_url: str) -> ExistingDocumentRecord | None:
        did = self.by_url.get(canonical_url)
        if not did:
            return None
        d = self.docs[did]
        return ExistingDocumentRecord(did, d.source.canonical_url, d.extraction.version_no or 1, d.extraction.content_sha256)

    def find_existing_by_hash(self, content_sha256: str, *, exclude_document_id: str | None = None):
        did = self.by_hash.get(content_sha256)
        if not did or did == exclude_document_id:
            return None
        d = self.docs[did]
        return ExistingDocumentRecord(did, d.source.canonical_url, d.extraction.version_no or 1, d.extraction.content_sha256)

    def persist_document(self, *, doc: CanonicalDocument, decision: DedupDecision, raw_object_key: str, job_id, processing_version_id, license_code):
        assert raw_object_key.endswith(".pdf")
        if decision.kind == DedupDecisionKind.EXACT_DUPLICATE and decision.existing_document_id:
            doc.document_id = decision.existing_document_id
            doc.extraction.status = ExtractionStatus.DUPLICATE
            doc.extraction.version_no = decision.next_version_no
            return doc
        if decision.kind == DedupDecisionKind.SYNDICATED_COPY:
            doc.extraction.duplicate_of_document_id = decision.duplicate_of_document_id
        doc.extraction.version_no = decision.next_version_no
        self.docs[doc.document_id] = doc
        self.by_url[doc.source.canonical_url] = doc.document_id
        if doc.extraction.content_sha256:
            self.by_hash[doc.extraction.content_sha256] = doc.document_id
        return doc


# ---------------------------------------------------------------------------
# Phase 1: Core validation, metadata, digital PDF
# ---------------------------------------------------------------------------

def test_parse_pdf_date_variants() -> None:
    dt = parse_pdf_date("D:20261201103000Z")
    assert dt is not None and dt.year == 2026 and dt.month == 12 and dt.day == 1
    dt_tz = parse_pdf_date("D:20261201103000+05'30'")
    assert dt_tz is not None and dt_tz.hour == 5
    assert parse_pdf_date("not-a-date") is None


def test_digital_article_pdf_skips_ocr_and_extracts_metadata() -> None:
    settings = Settings(allow_private_ips=True, pdf_ocr_enabled=True)
    fake_ocr = _FakeOcrEngine({})
    adapter = PdfExtractionAdapter(settings, ocr_engine=fake_ocr)
    doc = adapter.extract_from_bytes(
        source_url="https://example.org/reports/bromine-2027.pdf",
        raw_bytes=_make_digital_article_pdf(),
        extract_tables=False,
    )

    assert doc.document_type == DocumentType.PDF
    assert doc.metadata.title == "Global Bromine Market Outlook 2027"
    assert doc.metadata.author == ["Priya Nair", "David Chen"]
    assert doc.metadata.field_sources["title"] == ProvenanceSource.PDF_METADATA
    assert doc.metadata.published_at is not None and doc.metadata.published_at.year == 2026
    assert "flame-retardant" in doc.content.full_text
    assert any(el.type == ElementType.HEADING for el in doc.content.elements)
    assert all(el.attributes.get("page_no") == 1 for el in doc.content.elements)
    assert fake_ocr.called_pages == []  # Zero unnecessary OCR!
    assert doc.extraction.method == "pymupdf"
    assert doc.extraction.status == ExtractionStatus.SUCCESS


# ---------------------------------------------------------------------------
# Phase 3: Research report + tables, scanned PDF, hybrid PDF, partial failure
# ---------------------------------------------------------------------------

def test_research_report_pdf_detects_profile_and_extracts_tables() -> None:
    settings = Settings(allow_private_ips=True, pdf_table_extraction_enabled=True)
    adapter = PdfExtractionAdapter(settings, ocr_engine=_FakeOcrEngine({}))
    doc = adapter.extract_from_bytes(
        source_url="https://example.org/annual-report.pdf",
        raw_bytes=_make_report_pdf_with_table(),
        profile=PdfProfile.AUTO,
    )

    assert doc.document_type == DocumentType.RESEARCH_PAPER
    assert doc.metadata.structured_metadata["pdf"]["page_count"] == 2
    tables = [el for el in doc.content.elements if el.type == ElementType.TABLE]
    assert len(tables) >= 1
    assert "Asia Pacific" in (tables[0].text or "")
    assert tables[0].attributes.get("page_no") == 1
    assert doc.extraction.status == ExtractionStatus.SUCCESS


def test_scanned_pdf_triggers_ocr() -> None:
    ocr_text = (
        "Scanned quarterly chemical production report confirming steady industrial output across coastal "
        "bromine extraction units and balanced contract deliveries throughout the entire fourth quarter "
        "despite seasonal maintenance schedules and maritime port congestion across export hubs. "
        "Downstream flame-retardant buyers secured multi-month allocations while regional plant utilization "
        "remained near historical averages across all operating facilities."
    )
    fake_ocr = _FakeOcrEngine({1: ocr_text})
    adapter = PdfExtractionAdapter(Settings(allow_private_ips=True), ocr_engine=fake_ocr)
    doc = adapter.extract_from_bytes(
        source_url="https://example.org/scanned.pdf",
        raw_bytes=_make_scanned_pdf(),
        extract_tables=False,
    )
    assert fake_ocr.called_pages == [1]
    assert doc.extraction.method == "pymupdf_ocr"
    assert "coastal bromine extraction units" in doc.content.full_text
    assert doc.extraction.status == ExtractionStatus.SUCCESS


def test_hybrid_pdf_runs_selective_ocr_only_on_scanned_page() -> None:
    ocr_text = (
        "Second scanned page extracted selectively via Tesseract OCR with details regarding specialty "
        "chemical capacity expansions, regulatory compliance timelines, and regional inventory resilience."
    )
    fake_ocr = _FakeOcrEngine({2: ocr_text})
    adapter = PdfExtractionAdapter(Settings(allow_private_ips=True), ocr_engine=fake_ocr)
    doc = adapter.extract_from_bytes(
        source_url="https://example.org/hybrid.pdf",
        raw_bytes=_make_hybrid_pdf(),
        extract_tables=False,
    )
    # Page 1 is digital -> OCR MUST only run on page 2!
    assert fake_ocr.called_pages == [2]
    assert doc.extraction.method == "pymupdf_hybrid"
    assert "Digital First Page" in doc.content.full_text
    assert "extracted selectively via Tesseract OCR" in doc.content.full_text
    assert doc.extraction.status == ExtractionStatus.SUCCESS


def test_partial_ocr_failure_preserves_digital_pages_with_partial_status() -> None:
    fake_ocr = _FakeOcrEngine({}, fail_pages={2})
    adapter = PdfExtractionAdapter(Settings(allow_private_ips=True), ocr_engine=fake_ocr)
    doc = adapter.extract_from_bytes(
        source_url="https://example.org/partial-hybrid.pdf",
        raw_bytes=_make_hybrid_pdf(),
        extract_tables=False,
    )
    assert doc.extraction.status == ExtractionStatus.PARTIAL
    assert doc.metadata.structured_metadata["pdf"]["failed_pages"] == 1
    assert "Digital First Page" in doc.content.full_text


def test_table_extraction_failure_still_succeeds_with_warning(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.extraction.pdf.adapter.extract_pdf_tables",
        lambda raw_bytes, page_numbers=None: ([], ["table_extraction_failed: simulated"]),
    )
    adapter = PdfExtractionAdapter(Settings(allow_private_ips=True), ocr_engine=_FakeOcrEngine({}))
    doc = adapter.extract_from_bytes(
        source_url="https://example.org/table-warn.pdf",
        raw_bytes=_make_digital_article_pdf(),
        extract_tables=True,
    )
    assert doc.extraction.status == ExtractionStatus.SUCCESS
    assert "table_extraction_failed: simulated" in doc.metadata.structured_metadata["pdf"]["warnings"]


# ---------------------------------------------------------------------------
# Phase 4: Security guards (corrupted, encrypted, invalid, oversized, max pages)
# ---------------------------------------------------------------------------

def test_pdf_security_rejects_invalid_empty_oversized() -> None:
    with pytest.raises(ExtractionError) as e_empty:
        validate_pdf_bytes(b"", max_bytes=1024)
    assert e_empty.value.details.get("reason") == "empty_pdf"

    with pytest.raises(ExtractionError) as e_sig:
        validate_pdf_bytes(b"<html>not a pdf</html>", max_bytes=1024)
    assert e_sig.value.details.get("reason") == "invalid_pdf_signature"

    with pytest.raises(ExtractionError) as e_big:
        validate_pdf_bytes(b"%PDF-1.7" + b"0" * 2048, max_bytes=1024)
    assert e_big.value.details.get("reason") == "oversized_pdf"


def test_pdf_parser_rejects_corrupted_encrypted_and_max_pages() -> None:
    adapter = PdfExtractionAdapter(Settings(allow_private_ips=True))

    with pytest.raises(ExtractionError) as e_corr:
        adapter.extract_from_bytes(source_url="https://x.org/bad.pdf", raw_bytes=b"%PDF-1.7 corrupted garbage")
    assert e_corr.value.details.get("reason") == "corrupted_pdf"

    with pytest.raises(ExtractionError) as e_enc:
        adapter.extract_from_bytes(source_url="https://x.org/enc.pdf", raw_bytes=_make_encrypted_pdf())
    assert e_enc.value.details.get("reason") == "encrypted_pdf"

    tiny_adapter = PdfExtractionAdapter(Settings(allow_private_ips=True, pdf_max_pages=1))
    with pytest.raises(ExtractionError) as e_pages:
        tiny_adapter.extract_from_bytes(source_url="https://x.org/2p.pdf", raw_bytes=_make_report_pdf_with_table())
    assert e_pages.value.details.get("reason") == "max_pages_exceeded"


# ---------------------------------------------------------------------------
# Phase 2 & 4: Service URL + Upload sharing single pipeline & dedup
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
@respx.mock
async def test_service_pdf_url_and_upload_share_pipeline_without_db_binary(tmp_path: Path) -> None:
    pdf_bytes = _make_digital_article_pdf()
    settings = Settings(allow_private_ips=True, http_max_retries=0, pdf_table_extraction_enabled=False)
    url = "https://docs.example.org/bromine-2027.pdf"
    respx.get(url).mock(
        return_value=httpx.Response(200, headers={"content-type": "application/pdf"}, content=pdf_bytes)
    )

    repo = _MemoryRepo()
    pdf_fetcher = PdfFetcher(settings)
    article_fetcher = ArticleFetcher(settings)
    try:
        service = ExtractionService(
            settings=settings,
            adapter=ArticleExtractionAdapter(settings, article_fetcher),
            repository=repo,  # type: ignore[arg-type]
            snapshot_store=RawSnapshotStore(tmp_path),
            metrics=ExtractionMetrics(),
            pdf_fetcher=pdf_fetcher,
            pdf_adapter=PdfExtractionAdapter(settings, ocr_engine=_FakeOcrEngine({})),
        )

        # 1. URL ingestion
        j_url = service.enqueue_pdf_url(url, ExtractPdfOptions(sync=True))
        r_url = await service.run_pdf_job(j_url["id"])
        assert r_url.status == "succeeded"
        assert r_url.extraction_status == ExtractionStatus.SUCCESS
        assert r_url.document is not None and r_url.document.document_type == DocumentType.PDF

        # 2. Direct upload (must NOT store binary PDF in job payload!)
        j_up = service.enqueue_pdf_upload(filename="bromine-2027.pdf", raw_bytes=pdf_bytes, options=ExtractPdfOptions(sync=True))
        payload_str = str(j_up["payload"])
        assert "%PDF-" not in payload_str
        assert "raw_object_key" in j_up["payload"]["options"]
        raw_key = j_up["payload"]["options"]["raw_object_key"]
        assert raw_key.endswith(".pdf") and (tmp_path / raw_key).exists()

        # Upload of identical content hash is persisted cleanly via existing dedup as SYNDICATED_COPY
        r_up = await service.run_pdf_job(j_up["id"])
        assert r_up.status == "succeeded"
        assert r_up.document is not None
        assert r_up.document.extraction.duplicate_of_document_id == r_url.document_id
    finally:
        await pdf_fetcher.aclose()
        await article_fetcher.aclose()
