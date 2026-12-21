-- V202612210001__widen_document_embeddings_to_1024.sql
-- Forward-only. No downgrade. Recovery is a follow-up forward migration if needed.
-- Pre-1.0 zero backcompat per feedback-no-backwards-compat-pre-1.0.
--
-- Move search.document_embeddings.embedding from vector(384) to the fleet
-- width vector(1024). pgvector's HNSW index cap is 2000 dimensions, so 1024
-- indexes as plain vector without a halfvec cast expression.
--
-- Owning plan: docs/plans/2026-11-19-fleet-standardisation.md §3.3
-- ("Raise EmbeddingCreate's width bounds" / migration literals carry the width).
--
-- Existing rows carry 384-wide vectors from the retired space. The operator
-- decision for this migration (2026-11-19) is that records may be lost:
-- embeddings are derived data and are rebuilt by the re-embed path, so the
-- stale-width rows are cleared before the column type changes.
--
-- Idempotent: the drop/delete/widen sequence runs only while the live column
-- is not already vector(1024). A re-run therefore preserves current 1024-dim
-- rows and leaves the live HNSW index in place, mirroring the re-run safety
-- of V202609260001's ADD COLUMN IF NOT EXISTS.

BEGIN;

DO $$
DECLARE
    current_type text;
BEGIN
    SELECT format_type(a.atttypid, a.atttypmod)
    INTO current_type
    FROM pg_attribute a
    JOIN pg_class c ON c.oid = a.attrelid
    JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'search'
      AND c.relname = 'document_embeddings'
      AND a.attname = 'embedding'
      AND NOT a.attisdropped;

    IF current_type IS NULL THEN
        RAISE EXCEPTION 'search.document_embeddings.embedding column not found';
    END IF;

    IF current_type <> 'vector(1024)' THEN
        -- The HNSW index depends on the column type; drop it before widening.
        DROP INDEX IF EXISTS search.idx_document_embeddings_hnsw;

        -- Old vectors belong to the legacy space and cannot be cast to
        -- vector(1024).
        DELETE FROM search.document_embeddings;

        EXECUTE 'ALTER TABLE search.document_embeddings ALTER COLUMN embedding TYPE vector(1024)';
    END IF;
END $$;

-- Rebuild the HNSW index for cosine distance at the fleet width. IF NOT EXISTS
-- keeps a re-run a no-op without dropping the live index.
CREATE INDEX IF NOT EXISTS idx_document_embeddings_hnsw
    ON search.document_embeddings
    USING hnsw (embedding vector_cosine_ops);

COMMENT ON TABLE search.document_embeddings IS 'Vector embeddings (1024-dim) for semantic search';

COMMIT;
