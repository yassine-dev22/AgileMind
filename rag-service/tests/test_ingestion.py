from app.ingestion import ingest_entity, upsert_chunks
from app.retrieval import clear_mock_chunks, get_mock_chunks, retrieve_relevant_chunks
from app.schemas import DocumentChunkCreate


def setup_function():
    clear_mock_chunks()


def teardown_function():
    clear_mock_chunks()


def test_duplicate_ingestion_upserts_without_creating_duplicates():
    record_v1 = {
        "id": 50,
        "project_id": 1,
        "task_id": 10,
        "what": "Initial caching strategy",
        "why": "Use in-memory cache for sprints",
        "author": "Yassine",
    }
    res1 = ingest_entity("DecisionNote", record_v1, use_mock=True)
    assert res1["chunks_upserted"] == 1
    assert len(get_mock_chunks()) == 1

    # Re-ingest updated version with the exact same (project_id, source_type, source_id)
    record_v2 = {
        "id": 50,
        "project_id": 1,
        "task_id": 10,
        "what": "Updated caching strategy with Redis",
        "why": "Supports horizontal scaling across replicas",
        "author": "Yassine",
    }
    res2 = ingest_entity("DecisionNote", record_v2, use_mock=True)
    assert res2["chunks_upserted"] == 1

    stored = get_mock_chunks()
    assert len(stored) == 1
    assert "Redis" in stored[0]["content"]


def test_shrinking_document_prunes_stale_chunks():
    upsert_chunks(
        [
            DocumentChunkCreate(
                project_id=2, source_type="Task", source_id=88, chunk_index=0, content="Chunk 0"
            ),
            DocumentChunkCreate(
                project_id=2, source_type="Task", source_id=88, chunk_index=1, content="Chunk 1"
            ),
        ],
        use_mock=True,
    )
    assert len(get_mock_chunks()) == 2

    # Re-ingest with only 1 chunk (chunk_index=0) -> chunk_index=1 must be pruned
    upsert_chunks(
        [
            DocumentChunkCreate(
                project_id=2, source_type="Task", source_id=88, chunk_index=0, content="Shortened Chunk 0"
            ),
        ],
        use_mock=True,
    )
    stored = get_mock_chunks()
    assert len(stored) == 1
    assert stored[0]["content"] == "Shortened Chunk 0"


def test_ingested_entities_are_retrievable_and_project_isolated():
    ingest_entity(
        "DecisionNote",
        {
            "id": 1,
            "project_id": 10,
            "task_id": 3,
            "what": "Database uses pgvector cosine distance",
            "why": "Fast top-k retrieval inside Postgres",
            "author": "Alice",
        },
        use_mock=True,
    )
    ingest_entity(
        "DecisionNote",
        {
            "id": 2,
            "project_id": 20,
            "task_id": 4,
            "what": "Secret billing key rotation",
            "why": "Compliance requirement for Project 20",
            "author": "Bob",
        },
        use_mock=True,
    )

    hits_p10 = retrieve_relevant_chunks("pgvector cosine", project_id=10)
    assert len(hits_p10) == 1
    assert hits_p10[0]["project_id"] == 10
    assert hits_p10[0]["source_id"] == 1

    hits_p20 = retrieve_relevant_chunks("pgvector cosine", project_id=20)
    assert len(hits_p20) == 1
    assert hits_p20[0]["project_id"] == 20
    assert hits_p20[0]["source_id"] == 2
