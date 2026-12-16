import logging
import math
from typing import Any, Dict, List, Optional
from app.config import get_settings
from app.database import get_db_connection
from app.embeddings import get_embedding

logger = logging.getLogger("rag_service.retrieval")

# Optional in-memory mock store for testing without live PostgreSQL
_MOCK_CHUNKS: List[Dict[str, Any]] = []


def register_mock_chunk(chunk: Dict[str, Any]):
    """Registers an in-memory chunk for test isolation."""
    _MOCK_CHUNKS.append(chunk)


def upsert_mock_chunk(chunk: Dict[str, Any]):
    """
    Inserts or updates an in-memory chunk keyed by (project_id, source_type, source_id, chunk_index)
    so duplicate ingestion remains idempotent.
    """
    key = (
        chunk.get("project_id"),
        chunk.get("source_type"),
        chunk.get("source_id"),
        chunk.get("chunk_index", 0),
    )
    for idx, existing in enumerate(_MOCK_CHUNKS):
        existing_key = (
            existing.get("project_id"),
            existing.get("source_type"),
            existing.get("source_id"),
            existing.get("chunk_index", 0),
        )
        if existing_key == key:
            _MOCK_CHUNKS[idx] = {**existing, **chunk}
            return
    _MOCK_CHUNKS.append(chunk)


def prune_mock_chunks(project_id: int, source_type: str, source_id: int, max_chunk_index: int):
    """Removes stale mock chunks whose chunk_index >= max_chunk_index for the same source."""
    _MOCK_CHUNKS[:] = [
        c for c in _MOCK_CHUNKS
        if not (
            c.get("project_id") == project_id
            and c.get("source_type") == source_type
            and c.get("source_id") == source_id
            and c.get("chunk_index", 0) >= max_chunk_index
        )
    ]


def get_mock_chunks() -> List[Dict[str, Any]]:
    """Returns a copy of the in-memory mock chunk store."""
    return list(_MOCK_CHUNKS)


def clear_mock_chunks():
    """Clears in-memory test chunks."""
    _MOCK_CHUNKS.clear()


def _cosine_similarity(vec_a: List[float], vec_b: List[float]) -> float:
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    dot = sum(a * b for a, b in zip(vec_a, vec_b))
    norm_a = math.sqrt(sum(a * a for a in vec_a))
    norm_b = math.sqrt(sum(b * b for b in vec_b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


def retrieve_relevant_chunks(
    question: str,
    project_id: int,
    top_k: Optional[int] = None
) -> List[Dict[str, Any]]:
    """
    Retrieves the top-k relevant document chunks for a project using pgvector cosine similarity.
    Enforces strict project_id isolation in the SQL query.
    """
    settings = get_settings()
    k = top_k if top_k is not None else settings.top_k

    # Generate query embedding
    query_vector = get_embedding(question)

    # 1. First check if in-memory test chunks exist (useful for mock/unit tests)
    if _MOCK_CHUNKS:
        project_chunks = [c for c in _MOCK_CHUNKS if c.get("project_id") == project_id]
        has_embeddings = any(c.get("embedding") for c in project_chunks)
        if has_embeddings:
            scored = []
            for chunk in project_chunks:
                emb = chunk.get("embedding")
                sim = _cosine_similarity(query_vector, emb) if emb else 0.0
                scored.append((sim, chunk))
            scored.sort(key=lambda item: item[0], reverse=True)
            return [item[1] for item in scored[:k]]
        return project_chunks[:k]

    # 2. Query PostgreSQL pgvector with parameterized SQL
    try:
        conn = get_db_connection()
        with conn.cursor() as cur:
            # Check if document_chunks table exists
            cur.execute("""
                SELECT EXISTS (
                    SELECT FROM information_schema.tables 
                    WHERE table_name = 'document_chunks'
                );
            """)
            table_exists = cur.fetchone()["exists"]
            if not table_exists:
                logger.warning("Table 'document_chunks' does not exist yet in database.")
                conn.close()
                return []

            # Parameterized cosine similarity query strictly bounded to project_id
            vector_str = "[" + ",".join(str(v) for v in query_vector) + "]"
            sql = """
                SELECT 
                    id,
                    project_id,
                    source_type,
                    source_id,
                    author,
                    created_at,
                    content,
                    chunk_index,
                    1 - (embedding <=> %s::vector) AS similarity
                FROM document_chunks
                WHERE project_id = %s
                ORDER BY embedding <=> %s::vector ASC
                LIMIT %s;
            """
            cur.execute(sql, (vector_str, project_id, vector_str, k))
            rows = cur.fetchall()

        conn.close()
        return [dict(r) for r in rows]

    except Exception as e:
        logger.warning(f"Vector retrieval query failed ({e}); returning empty context.")
        return []
