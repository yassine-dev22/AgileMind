import pytest
from fastapi.testclient import TestClient
from app.config import get_settings
from app.main import app, get_ingest_use_mock
from app.retrieval import clear_mock_chunks, get_mock_chunks

client = TestClient(app)
VALID_TOKEN = get_settings().rag_service_token


@pytest.fixture(autouse=True)
def mock_ingest_env():
    clear_mock_chunks()
    app.dependency_overrides[get_ingest_use_mock] = lambda: True
    yield
    app.dependency_overrides.clear()
    clear_mock_chunks()


def test_ingest_rejects_missing_or_invalid_token():
    payload = {
        "source_type": "DecisionNote",
        "project_id": 1,
        "source_id": 10,
        "record": {"what": "Use JWT", "why": "Stateless auth"},
    }
    res_missing = client.post("/ingest", json=payload)
    assert res_missing.status_code == 401

    res_bad = client.post(
        "/ingest",
        headers={"X-RAG-Service-Token": "invalid-token"},
        json=payload,
    )
    assert res_bad.status_code == 401


def test_ingest_rejects_unsupported_source_type_and_empty_record():
    res_type = client.post(
        "/ingest",
        headers={"X-RAG-Service-Token": VALID_TOKEN},
        json={
            "source_type": "UserPassword",
            "project_id": 1,
            "source_id": 1,
            "record": {"secret": "abc"},
        },
    )
    assert res_type.status_code == 422

    res_empty = client.post(
        "/ingest",
        headers={"X-RAG-Service-Token": VALID_TOKEN},
        json={
            "source_type": "DecisionNote",
            "project_id": 1,
            "source_id": 1,
            "record": {},
        },
    )
    assert res_empty.status_code == 422


def test_ingest_decision_note_then_query_via_ask_with_citations():
    ingest_res = client.post(
        "/ingest",
        headers={"X-RAG-Service-Token": VALID_TOKEN},
        json={
            "source_type": "DecisionNote",
            "project_id": 7,
            "source_id": 44,
            "record": {
                "task_id": 12,
                "task_title": "API Gateway Setup",
                "what": "Selected NGINX Ingress for Kubernetes traffic routing",
                "why": "Provides single entry point for React, Spring Boot, and FastAPI",
                "author": "Yassine Safar",
                "created_at": "2026-12-16",
            },
        },
    )
    assert ingest_res.status_code == 200
    body = ingest_res.json()
    assert body["status"] == "INGESTED"
    assert body["source_type"] == "DecisionNote"
    assert body["source_id"] == 44
    assert body["project_id"] == 7
    assert body["chunks_upserted"] == 1

    # Query via /ask on project 7 -> must find the newly ingested note
    ask_res = client.post(
        "/ask",
        headers={"X-RAG-Service-Token": VALID_TOKEN},
        json={"question": "Why did we select NGINX Ingress?", "project_id": 7},
    )
    assert ask_res.status_code == 200
    ask_data = ask_res.json()
    assert "NGINX Ingress" in ask_data["answer"]
    assert len(ask_data["citations"]) == 1
    assert ask_data["citations"][0]["source_type"] == "DecisionNote"
    assert ask_data["citations"][0]["source_id"] == 44

    # Query via /ask on another project (8) -> must NOT leak project 7 data
    isolated_res = client.post(
        "/ask",
        headers={"X-RAG-Service-Token": VALID_TOKEN},
        json={"question": "Why did we select NGINX Ingress?", "project_id": 8},
    )
    assert isolated_res.status_code == 200
    assert isolated_res.json()["answer"] == "No relevant project information found for this question."
    assert isolated_res.json()["citations"] == []


def test_ingest_sprint_closure_is_idempotent():
    payload = {
        "source_type": "Sprint",
        "project_id": 3,
        "source_id": 9,
        "record": {
            "project_name": "AgileMind",
            "objective": "Complete pgvector and n8n pipelines",
            "sprint_status": "DONE",
            "start_date": "2026-12-01",
            "end_date": "2026-12-15",
            "planned_points": 21,
        },
    }
    r1 = client.post("/ingest", headers={"X-RAG-Service-Token": VALID_TOKEN}, json=payload)
    r2 = client.post("/ingest", headers={"X-RAG-Service-Token": VALID_TOKEN}, json=payload)
    assert r1.status_code == 200
    assert r2.status_code == 200
    assert len(get_mock_chunks()) == 1
