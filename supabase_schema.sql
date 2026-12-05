-- Optional Reference PostgreSQL Schema for Supabase / Neon.
-- Note: PaperTrack automatically creates all tables on startup via SQLAlchemy (`init_db()`).
-- For private figure storage in Supabase:
--   1. Go to Supabase Dashboard -> Storage -> Create a NEW PRIVATE bucket named `paper-figures`
--      (leave "Public bucket" UNCHECKED so figures are never publicly accessible!).
--   2. Copy SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY, and your Postgres pooler DATABASE_URL
--      into your hosting provider's environment variables.

CREATE TABLE IF NOT EXISTS users (
    id VARCHAR(36) PRIMARY KEY,
    email VARCHAR(255) UNIQUE NOT NULL,
    display_name VARCHAR(120) NOT NULL,
    password_hash VARCHAR(255) NOT NULL,
    role VARCHAR(20) NOT NULL DEFAULT 'member',
    api_token VARCHAR(128) UNIQUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS invite_codes (
    id VARCHAR(36) PRIMARY KEY,
    code VARCHAR(64) UNIQUE NOT NULL,
    label VARCHAR(160) NOT NULL DEFAULT '',
    max_uses INTEGER NOT NULL DEFAULT 1,
    use_count INTEGER NOT NULL DEFAULT 0,
    is_revoked BOOLEAN NOT NULL DEFAULT FALSE,
    expires_at TIMESTAMPTZ,
    created_by VARCHAR(36) NOT NULL REFERENCES users(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS group_keys (
    id VARCHAR(36) PRIMARY KEY,
    name VARCHAR(120) UNIQUE NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    color VARCHAR(24) NOT NULL DEFAULT '#6366f1',
    created_by VARCHAR(36) NOT NULL REFERENCES users(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS papers (
    id VARCHAR(36) PRIMARY KEY,
    title TEXT NOT NULL,
    authors_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    institutions_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    journal VARCHAR(255),
    journal_abbreviation VARCHAR(80),
    published_year INTEGER,
    doi VARCHAR(255),
    arxiv_id VARCHAR(64),
    biorxiv_id VARCHAR(64),
    publication_url TEXT,
    suggested_local_filename VARCHAR(255) NOT NULL DEFAULT '',
    paper_type VARCHAR(32) NOT NULL DEFAULT 'hybrid',
    domain_tags_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    topics_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    reading_status VARCHAR(24) NOT NULL DEFAULT 'to_read',
    ingestion_status VARCHAR(24) NOT NULL DEFAULT 'ready',
    ingestion_message TEXT NOT NULL DEFAULT '',
    has_pdf BOOLEAN NOT NULL DEFAULT FALSE,
    synthesis_json JSONB,
    deep_dives_json JSONB,
    uploaded_by VARCHAR(36) NOT NULL REFERENCES users(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS paper_groups (
    id VARCHAR(36) PRIMARY KEY,
    paper_id VARCHAR(36) NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    group_key_id VARCHAR(36) NOT NULL REFERENCES group_keys(id) ON DELETE CASCADE,
    added_by VARCHAR(36) NOT NULL REFERENCES users(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (paper_id, group_key_id)
);

CREATE TABLE IF NOT EXISTS notes (
    id VARCHAR(36) PRIMARY KEY,
    paper_id VARCHAR(36) NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    user_id VARCHAR(36) NOT NULL REFERENCES users(id),
    title VARCHAR(200) NOT NULL DEFAULT 'Study Notes',
    content_md TEXT NOT NULL DEFAULT '',
    is_shared BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS comments (
    id VARCHAR(36) PRIMARY KEY,
    paper_id VARCHAR(36) NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    parent_id VARCHAR(36) REFERENCES comments(id) ON DELETE CASCADE,
    user_id VARCHAR(36) NOT NULL REFERENCES users(id),
    section_ref VARCHAR(80) NOT NULL DEFAULT 'General',
    quote TEXT,
    body_md TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS highlights (
    id VARCHAR(36) PRIMARY KEY,
    paper_id VARCHAR(36) NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    user_id VARCHAR(36) NOT NULL REFERENCES users(id),
    section_key VARCHAR(80) NOT NULL DEFAULT 'summary',
    quote TEXT NOT NULL,
    color VARCHAR(20) NOT NULL DEFAULT 'yellow',
    note TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS read_progress (
    id VARCHAR(36) PRIMARY KEY,
    paper_id VARCHAR(36) NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    user_id VARCHAR(36) NOT NULL REFERENCES users(id),
    block_key VARCHAR(160) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (paper_id, user_id, block_key)
);

CREATE TABLE IF NOT EXISTS user_paper_statuses (
    id VARCHAR(36) PRIMARY KEY,
    paper_id VARCHAR(36) NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    user_id VARCHAR(36) NOT NULL REFERENCES users(id),
    reading_status VARCHAR(24) NOT NULL DEFAULT 'to_read',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (paper_id, user_id)
);

CREATE TABLE IF NOT EXISTS synthesis_corrections (
    id VARCHAR(36) PRIMARY KEY,
    paper_id VARCHAR(36) NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    user_id VARCHAR(36) NOT NULL REFERENCES users(id),
    field_path VARCHAR(160) NOT NULL,
    original_text TEXT NOT NULL DEFAULT '',
    corrected_text TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (paper_id, field_path)
);

CREATE TABLE IF NOT EXISTS access_rules (
    id VARCHAR(36) PRIMARY KEY,
    scope_type VARCHAR(20) NOT NULL,
    scope_value VARCHAR(200) NOT NULL,
    display_label VARCHAR(200) NOT NULL DEFAULT '',
    is_restricted BOOLEAN NOT NULL DEFAULT TRUE,
    allowed_user_ids_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    updated_by VARCHAR(36) REFERENCES users(id),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (scope_type, scope_value)
);
