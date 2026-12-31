"""FastAPI application for SAARTHI Unified Extraction Engine (Article Extraction)."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any

from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, Request, Response, UploadFile, status
from fastapi.responses import JSONResponse

from app.config import Settings, get_settings
from app.db import Database
from app.extraction.adapters.article import ArticleExtractionAdapter
from app.extraction.errors import ExtractionError
from app.extraction.fetcher import ArticleFetcher
from app.extraction.models import (
    CanonicalDocument,
    DocumentElementsResponse,
    ExtractArticleRequest,
    ExtractJobResponse,
    ExtractPdfOptions,
    ExtractPdfRequest,
    ExtractXmlRequest,
    ExtractXmlResponse,
    PdfProfile,
)
from app.extraction.pdf.adapter import PdfExtractionAdapter
from app.extraction.pdf.security import PdfFetcher
from app.extraction.repository import DocumentRepository
from app.extraction.service import ExtractionService
from app.extraction.storage import RawSnapshotStore
from app.extraction.xml.security import XmlFetcher
from app.observability import ExtractionMetrics, configure_logging


def create_app(
    settings: Settings | None = None,
    *,
    db: Database | None = None,
    fetcher: ArticleFetcher | None = None,
    xml_fetcher: XmlFetcher | None = None,
    pdf_fetcher: PdfFetcher | None = None,
) -> FastAPI:
    cfg = settings or get_settings()
    configure_logging(cfg.log_level)

    database = db or Database(cfg.database_url, min_size=cfg.db_pool_min, max_size=cfg.db_pool_max)
    metrics = ExtractionMetrics()
    article_fetcher = fetcher or ArticleFetcher(cfg)
    feed_xml_fetcher = xml_fetcher or XmlFetcher(cfg)
    doc_pdf_fetcher = pdf_fetcher or PdfFetcher(cfg)
    adapter = ArticleExtractionAdapter(cfg, article_fetcher, metrics=metrics)
    repository = DocumentRepository(database, cfg)
    snapshot_store = RawSnapshotStore(cfg.raw_storage_dir)
    service = ExtractionService(
        settings=cfg,
        adapter=adapter,
        repository=repository,
        snapshot_store=snapshot_store,
        metrics=metrics,
        xml_fetcher=feed_xml_fetcher,
        pdf_fetcher=doc_pdf_fetcher,
        pdf_adapter=PdfExtractionAdapter(cfg),
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        database.open()
        try:
            yield
        finally:
            await article_fetcher.aclose()
            await feed_xml_fetcher.aclose()
            await doc_pdf_fetcher.aclose()
            database.close()

    app = FastAPI(
        title="SAARTHI Unified Extraction Engine",
        version=cfg.extractor_code_version,
        description="Industry-independent article extraction service feeding SAARTHI's PostgreSQL knowledge base.",
        lifespan=lifespan,
    )

    app.state.settings = cfg
    app.state.db = database
    app.state.metrics = metrics
    app.state.service = service

    @app.exception_handler(ExtractionError)
    async def extraction_error_handler(_request: Request, exc: ExtractionError) -> JSONResponse:
        status_code = status.HTTP_400_BAD_REQUEST
        if exc.code.value == "DATABASE_ERROR":
            status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        elif exc.code.value in ("NETWORK_ERROR", "FETCH_TIMEOUT", "BROWSER_RENDERING_ERROR"):
            status_code = status.HTTP_502_BAD_GATEWAY
        return JSONResponse(status_code=status_code, content={"error": exc.to_dict()})

    @app.get("/health", tags=["system"])
    def health() -> dict[str, Any]:
        db_ok = database.ping()
        return {"status": "ok" if db_ok else "degraded", "database": db_ok}

    @app.get("/api/v1/metrics", tags=["system"])
    def get_metrics() -> dict[str, Any]:
        return metrics.snapshot()

    @app.post(
        "/api/v1/extract/article",
        response_model=ExtractJobResponse,
        tags=["extraction"],
    )
    async def extract_article(
        body: ExtractArticleRequest,
        background_tasks: BackgroundTasks,
        response: Response,
    ) -> ExtractJobResponse:
        job = service.enqueue_article(str(body.url), body.options)
        job_id = int(job["id"])

        if body.options.sync:
            result = await service.run_job(job_id)
            response.status_code = status.HTTP_200_OK
            return result

        background_tasks.add_task(service.run_job, job_id)
        response.status_code = status.HTTP_202_ACCEPTED
        return service.get_job_status(job_id) or ExtractJobResponse(
            job_id=job_id,
            status=job["status"],
            kind=job["kind"],
            url=str(body.url),
            attempts=job["attempts"],
            max_attempts=job["max_attempts"],
            created_at=job["created_at"],
            finished_at=job.get("finished_at"),
        )

    @app.post(
        "/api/v1/extract/xml",
        response_model=ExtractXmlResponse,
        tags=["extraction"],
    )
    async def extract_xml(
        body: ExtractXmlRequest,
        background_tasks: BackgroundTasks,
        response: Response,
    ) -> ExtractXmlResponse:
        job = service.enqueue_xml(str(body.url), body.options)
        job_id = int(job["id"])

        if body.options.sync:
            result = await service.run_xml_job(job_id)
            response.status_code = status.HTTP_200_OK
            return result

        background_tasks.add_task(service.run_xml_job, job_id)
        response.status_code = status.HTTP_202_ACCEPTED
        return ExtractXmlResponse(
            job_id=job_id,
            status=job["status"],
            kind=job["kind"],
            url=str(body.url),
            attempts=job["attempts"],
            max_attempts=job["max_attempts"],
            created_at=job["created_at"],
            finished_at=job.get("finished_at"),
        )

    @app.post(
        "/api/v1/extract/rss",
        response_model=ExtractXmlResponse,
        deprecated=True,
        tags=["extraction"],
    )
    async def extract_rss(
        body: ExtractXmlRequest,
        background_tasks: BackgroundTasks,
        response: Response,
    ) -> ExtractXmlResponse:
        return await extract_xml(body, background_tasks, response)

    @app.post(
        "/api/v1/extract/rss/{document_id}/enrich",
        tags=["extraction"],
    )
    async def retry_rss_enrichment(document_id: str) -> dict[str, Any]:
        result = await service.retry_rss_enrichment(document_id)
        if result is None:
            raise HTTPException(status_code=404, detail=f"Document {document_id} not found.")
        return result

    @app.post(
        "/api/v1/extract/pdf",
        response_model=ExtractJobResponse,
        tags=["extraction"],
    )
    async def extract_pdf_url(
        body: ExtractPdfRequest,
        background_tasks: BackgroundTasks,
        response: Response,
    ) -> ExtractJobResponse:
        job = service.enqueue_pdf_url(str(body.url), body.options)
        job_id = int(job["id"])

        if body.options.sync:
            result = await service.run_pdf_job(job_id)
            response.status_code = status.HTTP_200_OK
            return result

        background_tasks.add_task(service.run_pdf_job, job_id)
        response.status_code = status.HTTP_202_ACCEPTED
        return service.get_job_status(job_id) or ExtractJobResponse(
            job_id=job_id,
            status=job["status"],
            kind=job["kind"],
            url=str(body.url),
            attempts=job["attempts"],
            max_attempts=job["max_attempts"],
            created_at=job["created_at"],
            finished_at=job.get("finished_at"),
        )

    @app.post(
        "/api/v1/extract/pdf/upload",
        response_model=ExtractJobResponse,
        tags=["extraction"],
    )
    async def extract_pdf_upload(
        background_tasks: BackgroundTasks,
        response: Response,
        file: UploadFile = File(...),
        profile: PdfProfile = Form(PdfProfile.AUTO),
        enable_ocr: bool | None = Form(None),
        extract_tables: bool | None = Form(None),
        force_refresh: bool = Form(False),
        license_code: str | None = Form(None),
        sync: bool = Form(True),
    ) -> ExtractJobResponse:
        raw_bytes = await file.read(cfg.pdf_max_bytes + 1)
        options = ExtractPdfOptions(
            profile=profile,
            enable_ocr=enable_ocr,
            extract_tables=extract_tables,
            force_refresh=force_refresh,
            license_code=license_code,
            sync=sync,
        )
        job = service.enqueue_pdf_upload(
            filename=file.filename or "document.pdf",
            raw_bytes=raw_bytes,
            options=options,
        )
        job_id = int(job["id"])

        if sync:
            result = await service.run_pdf_job(job_id)
            response.status_code = status.HTTP_200_OK
            return result

        background_tasks.add_task(service.run_pdf_job, job_id)
        response.status_code = status.HTTP_202_ACCEPTED
        return service.get_job_status(job_id) or ExtractJobResponse(
            job_id=job_id,
            status=job["status"],
            kind=job["kind"],
            url=(job.get("payload") or {}).get("url"),
            attempts=job["attempts"],
            max_attempts=job["max_attempts"],
            created_at=job["created_at"],
            finished_at=job.get("finished_at"),
        )

    @app.get(
        "/api/v1/extract/status/{job_id}",
        response_model=ExtractJobResponse,
        tags=["extraction"],
    )
    def extract_status(job_id: int) -> ExtractJobResponse:
        result = service.get_job_status(job_id)
        if result is None:
            raise HTTPException(status_code=404, detail=f"Job {job_id} not found.")
        return result

    @app.post(
        "/api/v1/extract/retry/{job_id}",
        response_model=ExtractJobResponse,
        status_code=status.HTTP_202_ACCEPTED,
        tags=["extraction"],
    )
    def retry_job(job_id: int, background_tasks: BackgroundTasks) -> ExtractJobResponse:
        existing = service.get_job_status(job_id)
        if existing is None:
            raise HTTPException(status_code=404, detail=f"Job {job_id} not found.")
        if existing.status != "dead":
            raise HTTPException(
                status_code=409,
                detail=f"Job {job_id} has status '{existing.status}'. Only dead jobs can be manually retried.",
            )
        requeued = service.requeue_failed_job(job_id)
        if requeued is None:
            raise HTTPException(status_code=409, detail=f"Job {job_id} could not be requeued.")
        background_tasks.add_task(service.run_job, job_id)
        return service.get_job_status(job_id) or existing

    @app.get(
        "/api/v1/documents/{document_id}",
        response_model=CanonicalDocument,
        tags=["documents"],
    )
    def get_document(document_id: str) -> CanonicalDocument:
        doc = service.get_document(document_id)
        if doc is None:
            raise HTTPException(status_code=404, detail=f"Document {document_id} not found.")
        return doc

    @app.get(
        "/api/v1/documents/{document_id}/elements",
        response_model=DocumentElementsResponse,
        tags=["documents"],
    )
    def get_document_elements(document_id: str) -> DocumentElementsResponse:
        elems = service.get_document_elements(document_id)
        if elems is None:
            raise HTTPException(status_code=404, detail=f"Document {document_id} not found.")
        return elems

    return app


app = create_app()
