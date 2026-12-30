# SAARTHI Unified Extraction Engine — Article Extraction Module

Industry-independent article extraction service built with **FastAPI**, **HTTPX**, **Trafilatura**, **BeautifulSoup**, **Extruct**, **Pydantic**, and optional **Playwright** fallback, integrated directly into SAARTHI's existing PostgreSQL database (`global.*` and `ops.*` schemas).

> **Scope:** Article extraction only. AI chunking, embeddings, entity/event extraction, and LLM calls are intentionally excluded from this phase.

## Architecture & Database Reuse

| Logical Entity | Existing SAARTHI Table | Notes |
|---|---|---|
| `sources` | `global.sources` | Reused directly (respects `core.license_policies`) |
| `documents` | `global.documents` | Reused directly (`allows_global=true`, `duplicate_of_document_id`) |
| `document_versions` | `global.document_versions` | Append-only version history; respects `allows_full_text` CHECK constraint |
| `extraction_jobs` | `ops.jobs` | Reused directly (`kind='extract_article'`, `tenant_id=NULL`) + `ops.processing_runs` |
| `document_elements` | `global.document_elements` | New table added by reversible migration `0009_document_elements.sql` |
| Canonical envelope | `global.extraction_outputs` | Reused directly (stores full canonical JSONB per `run_id`) |

## Key Engineering Decisions

- **No duplicate ORM layer:** Uses `psycopg` (v3) + `psycopg_pool` directly against the SQL-first schema so composite FKs, `core.uuid_v7()`, `ops.finish_job()`, `jsonb`, and RLS invariants remain untouched.
- **No Redis/Celery:** Reuses `ops.jobs` as designed in `docs/database-architecture.md`. `POST /api/v1/extract/article` supports both `sync: true` (inline execution) and `sync: false` (FastAPI `BackgroundTasks` returning HTTP `202`).
- **Language detection:** Defaults to pure-Python `py3langid` so Windows installs require no C++ toolchain. Set `SAARTHI_LANGUAGE_DETECTOR=fasttext` in Linux/Docker environments if `fasttext` and `lid.176.bin` are installed.
- **License-aware storage:** For `allows_full_text = false` policies (e.g. `public_web_excerpt`), `global.document_versions.clean_text` is stored as `NULL` and full elements are omitted to comply with DB check constraints.

## Local Setup

```powershell
cd D:\JARVIS\backend
# Copy .env.example to .env and adjust SAARTHI_DATABASE_URL if needed
Copy-Item .env.example .env

# Activate virtual environment
.\.venv\Scripts\Activate.ps1

# Optional: install Chromium for Playwright JS fallback
playwright install chromium

# Start API server
uvicorn app.main:app --reload --port 8000
```

Interactive OpenAPI docs: `http://localhost:8000/docs`

## API Endpoints

| Method | Path | Description |
|---|---|---|
| `GET` | `/health` | Database connectivity check |
| `GET` | `/api/v1/metrics` | Extraction counters & average durations |
| `POST` | `/api/v1/extract/article` | Submit article URL (`options.sync`: `true` or `false`) |
| `GET` | `/api/v1/extract/status/{job_id}` | Check job status (and document once completed) |
| `POST` | `/api/v1/extract/retry/{job_id}` | Manually requeue a `dead` extraction job |
| `GET` | `/api/v1/documents/{document_id}` | Retrieve canonical document |
| `GET` | `/api/v1/documents/{document_id}/elements` | Retrieve ordered structural elements |

## Running Tests

```powershell
cd D:\JARVIS\backend
.\.venv\Scripts\pytest.exe -v
```

## Production Deployment Checklist

- Connect using a least-privilege PostgreSQL role (not `postgres` superuser). Grant `INSERT` on `global.sources` only to `saarthi_curator` or a dedicated source-registration path.
- Swap `RawSnapshotStore` for an S3/GCS client storing untouched HTML snapshots.
- Run behind Gunicorn/Uvicorn workers with a connection pooler (e.g. PgBouncer) and Prometheus/OpenTelemetry metrics scraping.
- Enforce egress firewall rules in addition to application-level SSRF checks.
- Keep `SAARTHI_ALLOW_PRIVATE_IPS=false` in all non-test environments.
- Enable `playwright` inside a sandboxed container with restricted outbound networking and CPU/memory caps.
