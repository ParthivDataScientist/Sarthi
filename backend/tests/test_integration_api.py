"""Integration tests against the live PostgreSQL saarthi database with mocked HTTP."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from app.config import Settings
from app.db import Database
from app.main import create_app


@pytest.fixture
def test_settings(tmp_path: Path) -> Settings:
    return Settings(
        env="test",
        database_url="postgresql://postgres@localhost:5433/saarthi",
        raw_storage_dir=tmp_path / "raw",
        allow_private_ips=True,
        playwright_enabled=False,
        default_license_code="open_government",
    )


def _cleanup_domain(db: Database, domain: str) -> None:
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute("delete from global.documents where canonical_url like %s", (f"%{domain}%",))
            cur.execute("delete from global.sources where homepage_url like %s", (f"%{domain}%",))
            cur.execute("delete from ops.jobs where payload->>'url' like %s", (f"%{domain}%",))
        conn.commit()


@respx.mock
def test_end_to_end_extract_dedup_update_and_elements(test_settings: Settings, sample_html: str, updated_html: str) -> None:
    url = "https://integration-test.example.org/news/bromine-q4"
    alt_url = "https://integration-test-copy.example.org/syndicated/bromine-q4"

    # Initial response
    route = respx.get(url).mock(return_value=httpx.Response(200, headers={"content-type": "text/html"}, text=sample_html))
    respx.get(alt_url).mock(return_value=httpx.Response(200, headers={"content-type": "text/html"}, text=sample_html.replace(
        "https://news.example.com/markets/bromine-supply-q4?utm_source=rss", alt_url
    )))

    # Normalize canonical link in sample_html to stay inside test domain
    html_v1 = sample_html.replace("https://news.example.com/markets/bromine-supply-q4?utm_source=rss", url)
    html_v2 = updated_html.replace("https://news.example.com/markets/bromine-supply-q4?utm_source=rss", url)
    route.mock(return_value=httpx.Response(200, headers={"content-type": "text/html"}, text=html_v1))

    app = create_app(test_settings)
    with TestClient(app) as client:
        _cleanup_domain(app.state.db, "integration-test")
        try:
            # 1. Health check
            h = client.get("/health")
            assert h.status_code == 200 and h.json()["database"] is True

            # 2. First extraction -> NEW_DOCUMENT, SUCCESS
            r1 = client.post("/api/v1/extract/article", json={"url": url, "options": {"sync": True}})
            assert r1.status_code == 200, r1.text
            j1 = r1.json()
            assert j1["status"] == "succeeded"
            assert j1["extraction_status"] == "SUCCESS"
            doc_id = j1["document_id"]
            assert doc_id and j1["version_no"] == 1

            # 3. GET document & elements
            d = client.get(f"/api/v1/documents/{doc_id}")
            assert d.status_code == 200
            assert d.json()["metadata"]["title"] == "Global Bromine Supply Tightens in Q4"

            elems = client.get(f"/api/v1/documents/{doc_id}/elements")
            assert elems.status_code == 200
            assert elems.json()["element_count"] >= 3

            # 4. GET job status
            st = client.get(f"/api/v1/extract/status/{j1['job_id']}")
            assert st.status_code == 200 and st.json()["status"] == "succeeded"

            # 5. Re-extract identical content -> DUPLICATE
            r_dup = client.post("/api/v1/extract/article", json={"url": url, "options": {"sync": True, "force_refresh": True}})
            assert r_dup.status_code == 200
            assert r_dup.json()["extraction_status"] == "DUPLICATE"
            assert r_dup.json()["document_id"] == doc_id

            # 6. Extract updated article -> version 2 preserved alongside version 1
            route.mock(return_value=httpx.Response(200, headers={"content-type": "text/html"}, text=html_v2))
            r_upd = client.post("/api/v1/extract/article", json={"url": url, "options": {"sync": True, "force_refresh": True}})
            assert r_upd.status_code == 200
            assert r_upd.json()["document_id"] == doc_id
            assert r_upd.json()["version_no"] == 2

            # 7. Extract syndicated copy from another domain -> kept with duplicate_of_document_id
            r_syn = client.post("/api/v1/extract/article", json={"url": alt_url, "options": {"sync": True}})
            assert r_syn.status_code == 200
            assert r_syn.json()["document_id"] != doc_id
            assert r_syn.json()["document"]["extraction"]["duplicate_of_document_id"] == doc_id

            # 8. Metrics endpoint
            m = client.get("/api/v1/metrics")
            assert m.status_code == 200 and m.json()["total_requests"] >= 4
        finally:
            _cleanup_domain(app.state.db, "integration-test")
