-- Enable pgvector extension
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

-- 1. Sources Registry
CREATE TABLE IF NOT EXISTS sources (
    source_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name TEXT NOT NULL,
    domain TEXT,
    category TEXT NOT NULL,          -- regulator | research | news | community
    tier TEXT NOT NULL,              -- S | A | B | C
    country TEXT,
    collection_method TEXT NOT NULL, -- api | rss | search
    search_query TEXT,
    frequency TEXT DEFAULT '24h',
    enabled BOOLEAN DEFAULT true,
    last_success_at TIMESTAMPTZ,
    last_attempt_at TIMESTAMPTZ,
    status TEXT DEFAULT 'IDLE',      -- IDLE | RUNNING | FAILED | SUCCESS
    last_error TEXT,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

-- 2. Documents
CREATE TABLE IF NOT EXISTS documents (
    document_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    source_id UUID REFERENCES sources(source_id) ON DELETE SET NULL,
    url TEXT,
    title TEXT,
    publisher TEXT,
    publication_date TIMESTAMPTZ,
    retrieval_date TIMESTAMPTZ DEFAULT NOW(),
    document_type TEXT,              -- pdf | html | api_json
    country TEXT,
    raw_content TEXT,                -- MinIO object key/URI reference
    clean_text TEXT,
    content_hash TEXT,               -- SHA-256 hash of clean_text
    embedding VECTOR(1024),          -- BGE-M3 dense embedding dimension
    relevance_score FLOAT,
    source_tier TEXT,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_documents_source_id ON documents(source_id);
CREATE INDEX IF NOT EXISTS idx_documents_content_hash ON documents(content_hash);
CREATE INDEX IF NOT EXISTS idx_documents_url ON documents(url);
CREATE INDEX IF NOT EXISTS idx_documents_embedding_hnsw ON documents USING hnsw (embedding vector_cosine_ops);

-- 3. Fraud Cases
CREATE TABLE IF NOT EXISTS fraud_cases (
    case_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    fraud_type TEXT NOT NULL,
    mechanism TEXT,
    target TEXT,
    payment_method TEXT,
    indicators JSONB DEFAULT '[]'::jsonb,
    canonical_category TEXT,
    iocs JSONB DEFAULT '{}'::jsonb,
    geography TEXT,
    occurred_date TIMESTAMPTZ,
    extraction_confidence FLOAT,
    needs_review BOOLEAN DEFAULT false,
    schema_version TEXT DEFAULT '1.0',
    embedding VECTOR(1024),          -- BGE-M3 representation for case clustering/search
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_fraud_cases_embedding_hnsw ON fraud_cases USING hnsw (embedding vector_cosine_ops);

-- 4. Fraud Case Links (Evidence Integrity: every case must link to >= 1 doc)
CREATE TABLE IF NOT EXISTS fraud_case_links (
    link_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    case_id UUID NOT NULL REFERENCES fraud_cases(case_id) ON DELETE CASCADE,
    document_id UUID NOT NULL REFERENCES documents(document_id) ON DELETE CASCADE,
    evidence_span TEXT NOT NULL,     -- Verbatim evidence quote from the source document
    extraction_timestamp TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT unique_case_doc_evidence UNIQUE(case_id, document_id, evidence_span)
);

CREATE INDEX IF NOT EXISTS idx_fraud_case_links_case ON fraud_case_links(case_id);
CREATE INDEX IF NOT EXISTS idx_fraud_case_links_doc ON fraud_case_links(document_id);

-- 5. Duplicate Groups
CREATE TABLE IF NOT EXISTS duplicate_groups (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    group_id UUID NOT NULL,
    document_id UUID NOT NULL REFERENCES documents(document_id) ON DELETE CASCADE,
    duplicate_type TEXT NOT NULL,    -- exact | near | same_event
    created_at TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT unique_group_doc UNIQUE(group_id, document_id)
);

CREATE INDEX IF NOT EXISTS idx_duplicate_groups_group ON duplicate_groups(group_id);

-- 6. Collection Runs (Audit and operational monitoring)
CREATE TABLE IF NOT EXISTS collection_runs (
    run_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    source_id UUID NOT NULL REFERENCES sources(source_id) ON DELETE CASCADE,
    started_at TIMESTAMPTZ DEFAULT NOW(),
    ended_at TIMESTAMPTZ,
    discovered INT DEFAULT 0,
    retrieved INT DEFAULT 0,
    relevant INT DEFAULT 0,
    duplicates INT DEFAULT 0,
    new INT DEFAULT 0,
    failures INT DEFAULT 0,
    errors JSONB DEFAULT '[]'::jsonb,
    status TEXT DEFAULT 'RUNNING'    -- RUNNING | COMPLETED | FAILED
);

CREATE INDEX IF NOT EXISTS idx_collection_runs_source ON collection_runs(source_id);

-- 7. Ad-hoc Scan Jobs (Persistent background sweep state)
CREATE TABLE IF NOT EXISTS scan_jobs (
    job_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    mode TEXT NOT NULL,
    query TEXT,
    tier TEXT,
    status TEXT DEFAULT 'RUNNING',
    sources_scanned INT DEFAULT 0,
    discovered INT DEFAULT 0,
    relevant INT DEFAULT 0,
    new INT DEFAULT 0,
    extracted_cases INT DEFAULT 0,
    errors JSONB DEFAULT '[]'::jsonb,
    started_at TIMESTAMPTZ DEFAULT NOW(),
    ended_at TIMESTAMPTZ
);

-- 8. High-Priority Fraud Alert Events
CREATE TABLE IF NOT EXISTS alert_events (
    alert_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    case_id UUID NOT NULL REFERENCES fraud_cases(case_id) ON DELETE CASCADE,
    rule_name TEXT NOT NULL,
    severity TEXT NOT NULL,
    message TEXT NOT NULL,
    dispatched INT DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- 9. Phase 3 Synthetic Adversarial Scenarios
CREATE TABLE IF NOT EXISTS synthetic_scenarios (
    scenario_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    case_id UUID NOT NULL REFERENCES fraud_cases(case_id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    difficulty TEXT DEFAULT 'medium',
    scenario_payload JSONB NOT NULL,
    created_at TIMESTAMPTZ DEFAULT NOW()
);
