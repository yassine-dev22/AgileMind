-- Enable pgvector extension for AgileMind RAG similarity search
CREATE EXTENSION IF NOT EXISTS vector;

-- Vector store table partitioned by project_id for multi-tenant isolation
CREATE TABLE IF NOT EXISTS document_chunks (
    id BIGSERIAL PRIMARY KEY,
    project_id BIGINT NOT NULL,
    source_type VARCHAR(64) NOT NULL,
    source_id BIGINT NOT NULL,
    chunk_index INTEGER NOT NULL DEFAULT 0,
    author VARCHAR(255),
    created_at VARCHAR(64),
    content TEXT NOT NULL,
    content_hash VARCHAR(64),
    embedding vector(768) NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_document_chunks_source_chunk UNIQUE (project_id, source_type, source_id, chunk_index)
);

-- B-tree indexes for strict project filtering and source idempotent upserts
CREATE INDEX IF NOT EXISTS idx_document_chunks_project_id
    ON document_chunks (project_id);

CREATE INDEX IF NOT EXISTS idx_document_chunks_source
    ON document_chunks (project_id, source_type, source_id);

-- IVFFlat cosine similarity index for top-k RAG retrieval
CREATE INDEX IF NOT EXISTS idx_document_chunks_embedding_ivfflat
    ON document_chunks USING ivfflat (embedding vector_cosine_ops)
    WITH (lists = 100);
