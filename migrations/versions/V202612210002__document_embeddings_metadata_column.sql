-- V202612210002__document_embeddings_metadata_column.sql
-- Forward-only. No downgrade. Recovery is a follow-up forward migration if needed.
-- Pre-1.0 zero backcompat per feedback-no-backwards-compat-pre-1.0.
--
-- Add the metadata column that mahavishnu/core/repositories/embeddings.py
-- upserts and selects on search.document_embeddings. Neither the initial
-- schema (V202604021200) nor the widening migration (V202612210001) defines
-- it, so a live PostgreSQL write fails with undefined_column.
--
-- Owning plan: docs/plans/2026-11-19-fleet-standardisation.md (fleet follow-up).
--
-- NOT NULL DEFAULT '{}'::jsonb keeps rows written without metadata valid:
-- hybrid_search's raw upsert omits the column, while the repository always
-- binds a dict.
--
-- Idempotent: ADD COLUMN IF NOT EXISTS and COMMENT ON COLUMN are safe to
-- re-run.

BEGIN;

ALTER TABLE search.document_embeddings
    ADD COLUMN IF NOT EXISTS metadata JSONB NOT NULL DEFAULT '{}'::jsonb;

COMMENT ON COLUMN search.document_embeddings.metadata IS
    'Arbitrary JSON metadata attached to the embedding';

COMMIT;
