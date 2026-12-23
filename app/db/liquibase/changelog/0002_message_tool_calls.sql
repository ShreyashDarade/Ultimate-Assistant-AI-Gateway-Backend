--liquibase formatted sql

--changeset gateway:0002-message-tool-calls
ALTER TABLE messages ADD COLUMN tool_calls JSON;
--rollback ALTER TABLE messages DROP COLUMN tool_calls;

--changeset gateway:0002-message-order
--comment: now() is the same for a whole transaction, which left a question and its answer with equal times and no fixed order
ALTER TABLE messages ALTER COLUMN created_at SET DEFAULT clock_timestamp();
--rollback ALTER TABLE messages ALTER COLUMN created_at SET DEFAULT now();
