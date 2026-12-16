import hashlib
import logging
from typing import Any, Dict, List, Optional, Tuple
from app.chunking import SUPPORTED_SOURCE_TYPES, chunk_entity
from app.database import get_db_connection
from app.embeddings import get_embedding
from app.retrieval import prune_mock_chunks, upsert_mock_chunk
from app.schemas import DocumentChunkCreate

logger = logging.getLogger("rag_service.ingestion")


def compute_content_hash(content: str) -> str:
    """Computes a deterministic SHA-256 digest for chunk content."""
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def upsert_chunks(
    chunks: List[DocumentChunkCreate],
    conn=None,
    use_mock: bool = False
) -> Dict[str, Any]:
    """
    Idempotently inserts or updates document chunks keyed by
    (project_id, source_type, source_id, chunk_index) and prunes stale extra chunks.
    """
    if not chunks:
        return {"chunks_upserted": 0}

    grouped: Dict[Tuple[int, str, int], int] = {}
    prepared: List[Tuple[DocumentChunkCreate, str, List[float]]] = []

    for chunk in chunks:
        embedding = chunk.embedding
        if embedding is None:
            embedding = get_embedding(chunk.content, task_type="retrieval_document")
        content_hash = compute_content_hash(chunk.content)
        prepared.append((chunk, content_hash, embedding))
        key = (chunk.project_id, chunk.source_type, chunk.source_id)
        grouped[key] = max(grouped.get(key, 0), chunk.chunk_index + 1)

    if use_mock:
        for chunk, content_hash, embedding in prepared:
            upsert_mock_chunk({
                "project_id": chunk.project_id,
                "source_type": chunk.source_type,
                "source_id": chunk.source_id,
                "author": chunk.author,
                "created_at": chunk.created_at,
                "content": chunk.content,
                "content_hash": content_hash,
                "chunk_index": chunk.chunk_index,
                "embedding": embedding,
            })
        for (project_id, source_type, source_id), max_count in grouped.items():
            prune_mock_chunks(project_id, source_type, source_id, max_count)
        return {"chunks_upserted": len(prepared)}

    owns_conn = conn is None
    if owns_conn:
        conn = get_db_connection()

    upsert_sql = """
        INSERT INTO document_chunks (
            project_id, source_type, source_id, chunk_index,
            author, created_at, content, content_hash, embedding, updated_at
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::vector, NOW())
        ON CONFLICT (project_id, source_type, source_id, chunk_index)
        DO UPDATE SET
            author = EXCLUDED.author,
            created_at = EXCLUDED.created_at,
            content = EXCLUDED.content,
            content_hash = EXCLUDED.content_hash,
            embedding = EXCLUDED.embedding,
            updated_at = NOW();
    """
    prune_sql = """
        DELETE FROM document_chunks
        WHERE project_id = %s
          AND source_type = %s
          AND source_id = %s
          AND chunk_index >= %s;
    """

    try:
        with conn.cursor() as cur:
            for chunk, content_hash, embedding in prepared:
                vector_str = "[" + ",".join(str(v) for v in embedding) + "]"
                cur.execute(
                    upsert_sql,
                    (
                        chunk.project_id,
                        chunk.source_type,
                        chunk.source_id,
                        chunk.chunk_index,
                        chunk.author,
                        chunk.created_at,
                        chunk.content,
                        content_hash,
                        vector_str,
                    ),
                )
            for (project_id, source_type, source_id), max_count in grouped.items():
                cur.execute(prune_sql, (project_id, source_type, source_id, max_count))
        if owns_conn:
            conn.commit()
    except Exception:
        if owns_conn:
            conn.rollback()
        raise
    finally:
        if owns_conn:
            conn.close()

    return {"chunks_upserted": len(prepared)}


def ingest_entity(
    source_type: str,
    record: Dict[str, Any],
    conn=None,
    use_mock: bool = False
) -> Dict[str, Any]:
    """Chunks a single entity record and upserts all generated chunks."""
    chunks = chunk_entity(source_type, record)
    result = upsert_chunks(chunks, conn=conn, use_mock=use_mock)
    return {
        "source_type": source_type,
        "source_id": chunks[0].source_id if chunks else int(record.get("id", 0)),
        "project_id": chunks[0].project_id if chunks else int(record.get("project_id", 0)),
        "chunks_upserted": result["chunks_upserted"],
    }


def _fetch_entity_rows(cur, source_type: str, project_id: Optional[int] = None) -> List[Dict[str, Any]]:
    filter_clause = "WHERE {col} = %s" if project_id is not None else ""
    params = (project_id,) if project_id is not None else ()

    if source_type == "DecisionNote":
        sql = f"""
            SELECT dn.id, r.project_id, dn.task_id, t.title AS task_title,
                   dn.what, dn.why, u.full_name AS author, dn.created_at
            FROM decision_note dn
            JOIN subtasks t ON t.id = dn.task_id
            JOIN requirements r ON r.id = t.requirement_id
            JOIN users u ON u.id = dn.user_id
            {filter_clause.format(col='r.project_id')}
            ORDER BY dn.id;
        """
    elif source_type == "Task":
        sql = f"""
            SELECT t.id, r.project_id, t.title, t.description, t.priority, t.status,
                   t.effort_points, t.estimated_hours, t.status_changed_at, t.created_at,
                   r.title AS requirement_title, s.objective AS sprint_objective,
                   u.full_name AS assignee_name
            FROM subtasks t
            JOIN requirements r ON r.id = t.requirement_id
            LEFT JOIN users u ON u.id = t.assigned_user_id
            LEFT JOIN sprints s ON s.id = t.sprint_id
            {filter_clause.format(col='r.project_id')}
            ORDER BY t.id;
        """
    elif source_type == "TaskStatusHistory":
        sql = f"""
            SELECT h.id, r.project_id, h.task_id, t.title AS task_title,
                   h.from_status, h.to_status, h.changed_at,
                   u.full_name AS changed_by_name
            FROM task_status_history h
            JOIN subtasks t ON t.id = h.task_id
            JOIN requirements r ON r.id = t.requirement_id
            LEFT JOIN users u ON u.id = h.changed_by_user_id
            {filter_clause.format(col='r.project_id')}
            ORDER BY h.id;
        """
    elif source_type == "AiInsight":
        where_sql = "WHERE COALESCE(ai.project_id, s.project_id) = %s" if project_id is not None else "WHERE COALESCE(ai.project_id, s.project_id) IS NOT NULL"
        sql = f"""
            SELECT ai.id, COALESCE(ai.project_id, s.project_id) AS project_id,
                   ai.insight_type, ai.risk_level, ai.sprint_health_score,
                   ai.confidence_score, ai.explanation, ai.bottlenecks_json,
                   ai.automated_standup_summary, ai.sprint_id,
                   s.objective AS sprint_objective, ai.created_at
            FROM ai_insights ai
            LEFT JOIN sprints s ON s.id = ai.sprint_id
            {where_sql}
            ORDER BY ai.id;
        """
    elif source_type == "Sprint":
        sql = f"""
            SELECT s.id, s.project_id, s.objective, s.start_date, s.end_date,
                   s.planned_points, s.sprint_status, s.created_at,
                   p.name AS project_name
            FROM sprints s
            JOIN projects p ON p.id = s.project_id
            {filter_clause.format(col='s.project_id')}
            ORDER BY s.id;
        """
    else:
        raise ValueError(f"Unsupported source_type: {source_type}")

    cur.execute(sql, params)
    return [dict(row) for row in cur.fetchall()]


def run_initial_ingestion(
    project_id: Optional[int] = None,
    conn=None,
    use_mock: bool = False
) -> Dict[str, Any]:
    """
    Reads all existing project artifacts from PostgreSQL across the 5 supported entity types,
    converts them to narrative chunks, and performs idempotent pgvector upserts.
    """
    owns_conn = conn is None
    if owns_conn:
        conn = get_db_connection()

    summary: Dict[str, Any] = {
        "project_id": project_id,
        "entities_processed": {},
        "total_chunks_upserted": 0,
    }

    try:
        all_chunks: List[DocumentChunkCreate] = []
        with conn.cursor() as cur:
            for source_type in SUPPORTED_SOURCE_TYPES:
                rows = _fetch_entity_rows(cur, source_type, project_id=project_id)
                summary["entities_processed"][source_type] = len(rows)
                for row in rows:
                    all_chunks.extend(chunk_entity(source_type, row))

        upsert_result = upsert_chunks(all_chunks, conn=conn, use_mock=use_mock)
        summary["total_chunks_upserted"] = upsert_result["chunks_upserted"]
        if owns_conn:
            conn.commit()
    except Exception:
        if owns_conn:
            conn.rollback()
        raise
    finally:
        if owns_conn:
            conn.close()

    return summary
