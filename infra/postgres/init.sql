-- Enable pgvector extension for dense vector similarity search
CREATE EXTENSION IF NOT EXISTS vector;

-- Semantic Memory: Runbook chunks with hybrid search (dense vector + full-text tsvector)
CREATE TABLE IF NOT EXISTS runbook_chunks (
    chunk_id      TEXT PRIMARY KEY,
    runbook_name  TEXT NOT NULL,
    section       TEXT NOT NULL,
    content       TEXT NOT NULL,
    services      TEXT[] NOT NULL DEFAULT '{}',
    alerts        TEXT[] NOT NULL DEFAULT '{}',
    search_tsv    tsvector GENERATED ALWAYS AS (
        to_tsvector(
            'english',
            coalesce(runbook_name, '') || ' ' ||
            coalesce(section, '') || ' ' ||
            coalesce(content, '')
        )
    ) STORED,
    embedding     vector(384) NOT NULL,
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- GIN index for fast keyword / full-text search
CREATE INDEX IF NOT EXISTS idx_runbook_chunks_tsv
    ON runbook_chunks USING GIN (search_tsv);

-- HNSW index for fast approximate nearest-neighbor cosine search
CREATE INDEX IF NOT EXISTS idx_runbook_chunks_embedding_hnsw
    ON runbook_chunks USING hnsw (embedding vector_cosine_ops);

-- Semantic Memory: Service dependency graph & known operational quirks
CREATE TABLE IF NOT EXISTS service_graph (
    service_name  TEXT PRIMARY KEY,
    protocol      TEXT NOT NULL,
    runtime       TEXT NOT NULL,
    callers       TEXT[] NOT NULL DEFAULT '{}',
    callees       TEXT[] NOT NULL DEFAULT '{}',
    key_metrics   TEXT[] NOT NULL DEFAULT '{}',
    quirks        TEXT[] NOT NULL DEFAULT '{}',
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Episodic Memory: Past solved dev incidents embedded by symptom summary
-- Guardrail: NEVER seed from eval-slice or held-out scenarios.
CREATE TABLE IF NOT EXISTS episodic_incidents (
    scenario_id              TEXT PRIMARY KEY,
    fault_type               TEXT NOT NULL,
    root_cause_service       TEXT,
    fault_category           TEXT NOT NULL,
    remediation_action       TEXT NOT NULL,
    symptom_summary          TEXT NOT NULL,
    discriminating_evidence  TEXT NOT NULL,
    red_herring_trap         TEXT NOT NULL DEFAULT '',
    embedding                vector(384) NOT NULL,
    updated_at               TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_episodic_incidents_embedding_hnsw
    ON episodic_incidents USING hnsw (embedding vector_cosine_ops);
