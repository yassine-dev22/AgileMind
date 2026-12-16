import pytest
from app.chunking import (
    SUPPORTED_SOURCE_TYPES,
    chunk_ai_insight,
    chunk_decision_note,
    chunk_entity,
    chunk_sprint,
    chunk_task,
    chunk_task_status_history,
    split_text_into_chunks,
)


def test_supported_source_types_cover_all_five_entities():
    assert set(SUPPORTED_SOURCE_TYPES) == {
        "DecisionNote",
        "Task",
        "TaskStatusHistory",
        "AiInsight",
        "Sprint",
    }


def test_chunk_decision_note_preserves_metadata_and_prose():
    chunks = chunk_decision_note({
        "id": 14,
        "project_id": 3,
        "task_id": 42,
        "task_title": "JWT Refresh Token",
        "what": "Adopted stateless JWT with 24h expiry",
        "why": "Avoids sticky sessions across Kubernetes pods",
        "author": "Yassine Safar",
        "created_at": "2026-10-14T10:00:00",
    })
    assert len(chunks) == 1
    c = chunks[0]
    assert c.project_id == 3
    assert c.source_type == "DecisionNote"
    assert c.source_id == 14
    assert c.author == "Yassine Safar"
    assert c.created_at == "2026-10-14T10:00:00"
    assert c.chunk_index == 0
    assert "Task #42 (JWT Refresh Token)" in c.content
    assert "Adopted stateless JWT with 24h expiry" in c.content
    assert "Avoids sticky sessions across Kubernetes pods" in c.content


def test_chunk_task_preserves_metadata_and_details():
    chunks = chunk_task({
        "id": 101,
        "project_id": 5,
        "title": "Configure pgvector extension",
        "description": "Enable IVFFlat cosine index on document_chunks.",
        "priority": "HIGH",
        "status": "IN_PROGRESS",
        "effort_points": 5,
        "estimated_hours": 8,
        "requirement_title": "RAG Persistence",
        "sprint_objective": "Sprint 1 AI Foundation",
        "assignee_name": "Saaf Ayyoub",
        "status_changed_at": "2026-11-10T09:15:00",
    })
    assert len(chunks) == 1
    c = chunks[0]
    assert c.source_type == "Task"
    assert c.source_id == 101
    assert c.project_id == 5
    assert c.author == "Saaf Ayyoub"
    assert "Configure pgvector extension" in c.content
    assert "IN_PROGRESS" in c.content
    assert "5 story points" in c.content


def test_chunk_task_status_history_formats_transition():
    chunks = chunk_task_status_history({
        "id": 77,
        "project_id": 2,
        "task_id": 9,
        "task_title": "Login review",
        "from_status": "TODO",
        "to_status": "IN_PROGRESS",
        "changed_by_name": "Mansour Bouihat",
        "changed_at": "2026-10-20T14:30:00",
    })
    assert len(chunks) == 1
    c = chunks[0]
    assert c.source_type == "TaskStatusHistory"
    assert c.source_id == 77
    assert c.project_id == 2
    assert c.author == "Mansour Bouihat"
    assert "moved from TODO to IN_PROGRESS" in c.content


def test_chunk_ai_insight_formats_diagnostics():
    chunks = chunk_ai_insight({
        "id": 31,
        "project_id": 4,
        "sprint_id": 8,
        "sprint_objective": "Cloud Readiness",
        "insight_type": "RISK_ALERT",
        "risk_level": "HIGH",
        "sprint_health_score": 48,
        "confidence_score": 92,
        "explanation": "Two tasks in review exceed 48h threshold.",
        "automated_standup_summary": "Team focused on unblocking PR #10.",
        "created_at": "2026-11-01T08:00:00",
    })
    assert len(chunks) == 1
    c = chunks[0]
    assert c.source_type == "AiInsight"
    assert c.source_id == 31
    assert c.project_id == 4
    assert "Sprint Health Score 48/100" in c.content
    assert "Two tasks in review exceed 48h threshold." in c.content


def test_chunk_sprint_formats_lifecycle():
    chunks = chunk_sprint({
        "id": 12,
        "project_id": 7,
        "project_name": "AgileMind Core",
        "objective": "Deliver RAG Co-Pilot & n8n Diagnostics",
        "sprint_status": "DONE",
        "start_date": "2026-10-01",
        "end_date": "2026-10-15",
        "planned_points": 34,
    })
    assert len(chunks) == 1
    c = chunks[0]
    assert c.source_type == "Sprint"
    assert c.source_id == 12
    assert c.project_id == 7
    assert "Deliver RAG Co-Pilot & n8n Diagnostics" in c.content
    assert "Status: DONE" in c.content
    assert "Planned points: 34" in c.content


def test_long_text_splits_into_overlapping_indexed_chunks():
    long_rationale = " ".join(["architecture decision security audit"] * 80)
    chunks = chunk_decision_note(
        {
            "id": 99,
            "project_id": 1,
            "task_id": 5,
            "what": "Long ADR",
            "why": long_rationale,
            "author": "Yassine",
        },
        chunk_size=300,
        chunk_overlap=50,
    )
    assert len(chunks) > 2
    assert [c.chunk_index for c in chunks] == list(range(len(chunks)))
    assert all(c.project_id == 1 and c.source_id == 99 for c in chunks)


def test_split_text_empty_returns_empty_list():
    assert split_text_into_chunks("   ") == []


def test_unsupported_entity_type_raises_value_error():
    with pytest.raises(ValueError, match="Unsupported source_type"):
        chunk_entity("UnknownEntity", {"id": 1, "project_id": 1})
