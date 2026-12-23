--liquibase formatted sql

--changeset gateway:0003-teams
CREATE TABLE teams (
    id                 UUID PRIMARY KEY,
    name               VARCHAR(100) NOT NULL,
    monthly_budget_usd NUMERIC(12, 2),
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at         TIMESTAMPTZ
);
CREATE TABLE team_members (
    team_id    UUID NOT NULL REFERENCES teams (id) ON DELETE CASCADE,
    user_id    UUID NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    role       VARCHAR(20) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ,
    PRIMARY KEY (team_id, user_id)
);
CREATE INDEX ix_team_members_user_id ON team_members (user_id);
--rollback DROP TABLE team_members;
--rollback DROP TABLE teams;

--changeset gateway:0003-gateway-keys
CREATE TABLE gateway_keys (
    id                  UUID PRIMARY KEY,
    user_id             UUID NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    team_id             UUID REFERENCES teams (id) ON DELETE CASCADE,
    name                VARCHAR(100) NOT NULL,
    key_hash            VARCHAR(64) NOT NULL,
    prefix              VARCHAR(16) NOT NULL,
    monthly_budget_usd  NUMERIC(12, 2),
    requests_per_minute INTEGER,
    allowed_models      JSON,
    expires_at          TIMESTAMPTZ,
    revoked_at          TIMESTAMPTZ,
    last_used_at        TIMESTAMPTZ,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at          TIMESTAMPTZ
);
CREATE UNIQUE INDEX ix_gateway_keys_key_hash ON gateway_keys (key_hash);
CREATE INDEX ix_gateway_keys_user_id ON gateway_keys (user_id);
CREATE INDEX ix_gateway_keys_team_id ON gateway_keys (team_id);
--rollback DROP TABLE gateway_keys;

--changeset gateway:0003-usage-attribution
ALTER TABLE usage ADD COLUMN gateway_key_id UUID REFERENCES gateway_keys (id) ON DELETE SET NULL;
-- No foreign key: a deleted team's spend must not turn into its members' personal spend.
ALTER TABLE usage ADD COLUMN team_id UUID;
ALTER TABLE usage ADD COLUMN cached_input_tokens INTEGER NOT NULL DEFAULT 0;
CREATE INDEX ix_usage_gateway_key_created ON usage (gateway_key_id, created_at);
CREATE INDEX ix_usage_team_created ON usage (team_id, created_at);
--rollback ALTER TABLE usage DROP COLUMN cached_input_tokens;
--rollback ALTER TABLE usage DROP COLUMN team_id;
--rollback ALTER TABLE usage DROP COLUMN gateway_key_id;
