--liquibase formatted sql

--changeset gateway:0001-users
CREATE TABLE users (
    id                 UUID PRIMARY KEY,
    email              VARCHAR(255) NOT NULL,
    hashed_password    VARCHAR(255) NOT NULL,
    is_active          BOOLEAN NOT NULL,
    role               VARCHAR(20) NOT NULL,
    tier               VARCHAR(20) NOT NULL,
    monthly_budget_usd NUMERIC(12, 2),
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at         TIMESTAMPTZ
);
CREATE UNIQUE INDEX ix_users_email ON users (email);
--rollback DROP TABLE users;

--changeset gateway:0001-api-keys
CREATE TABLE api_keys (
    id            UUID PRIMARY KEY,
    user_id       UUID NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    provider      VARCHAR(50) NOT NULL,
    label         VARCHAR(100) NOT NULL,
    encrypted_key VARCHAR(500) NOT NULL,
    last4         VARCHAR(4) NOT NULL,
    is_valid      BOOLEAN NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at    TIMESTAMPTZ
);
CREATE INDEX ix_api_keys_user_id ON api_keys (user_id);
--rollback DROP TABLE api_keys;

--changeset gateway:0001-conversations
CREATE TABLE conversations (
    id         UUID PRIMARY KEY,
    user_id    UUID NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    title      VARCHAR(255) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ
);
CREATE INDEX ix_conversations_user_id ON conversations (user_id);
--rollback DROP TABLE conversations;

--changeset gateway:0001-files
CREATE TABLE files (
    id          UUID PRIMARY KEY,
    user_id     UUID NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    storage_key VARCHAR(500) NOT NULL,
    filename    VARCHAR(255) NOT NULL,
    mime_type   VARCHAR(100) NOT NULL,
    size_bytes  BIGINT NOT NULL,
    parsed_text TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ
);
CREATE INDEX ix_files_user_id ON files (user_id);
--rollback DROP TABLE files;

--changeset gateway:0001-messages
CREATE TABLE messages (
    id              UUID PRIMARY KEY,
    conversation_id UUID NOT NULL REFERENCES conversations (id) ON DELETE CASCADE,
    role            VARCHAR(20) NOT NULL,
    content         TEXT NOT NULL,
    modality        VARCHAR(20) NOT NULL,
    model_used      VARCHAR(100),
    provider_used   VARCHAR(50),
    input_tokens    INTEGER,
    output_tokens   INTEGER,
    file_id         UUID REFERENCES files (id),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ
);
CREATE INDEX ix_messages_conversation_id ON messages (conversation_id);
--rollback DROP TABLE messages;

--changeset gateway:0001-usage
CREATE TABLE usage (
    id                 UUID PRIMARY KEY,
    user_id            UUID NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    provider           VARCHAR(50) NOT NULL,
    model              VARCHAR(100) NOT NULL,
    input_tokens       INTEGER NOT NULL,
    output_tokens      INTEGER NOT NULL,
    cost               NUMERIC(12, 6) NOT NULL,
    estimated_cost_usd NUMERIC(12, 8) NOT NULL,
    latency_ms         INTEGER NOT NULL,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at         TIMESTAMPTZ
);
CREATE INDEX ix_usage_user_id ON usage (user_id);
CREATE INDEX ix_usage_user_created ON usage (user_id, created_at);
CREATE INDEX ix_usage_provider_model ON usage (provider, model);
--rollback DROP TABLE usage;

--changeset gateway:0001-audit-logs
CREATE TABLE audit_logs (
    id            UUID PRIMARY KEY,
    user_id       UUID REFERENCES users (id) ON DELETE SET NULL,
    action        VARCHAR(50) NOT NULL,
    ip_address    VARCHAR(45),
    user_agent    VARCHAR(500),
    metadata_json JSON,
    details       TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at    TIMESTAMPTZ
);
CREATE INDEX ix_audit_logs_user_id ON audit_logs (user_id);
CREATE INDEX ix_audit_logs_action ON audit_logs (action);
--rollback DROP TABLE audit_logs;
