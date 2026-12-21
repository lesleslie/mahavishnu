---
name: ingestion-quality-scoring
status: wired
date: 2026-12-01
last_reviewed: 2026-12-01
owner: mahavishnu core
role: canonical
---

# Feature: ingestion-quality-scoring

**Owner:** mahavishnu core
**Created:** 2026-12-01
**Last updated:** 2026-12-01
**Repo(s):** ~/Projects/mahavishnu

## Decision

- **2026-12-01:** `ContentQualityScorer` had **no production caller** —
  the metrics it produced described nothing that had been ingested.
  Every ingested document is now scored, and the report travels with
  the content into the Akosha metadata and into the `IngestionResult`.
  **Nothing is rejected on the strength of the score**: the weights are
  calibrated against ten labelled samples, which is a direction and not
  a calibration, so gating would drop good content on no evidence.
  Shipped in `c5d27c1d9`; plan
  `docs/plans/.archive/2026-12-01-ingestion-quality-scoring-wiring.md`.
- **2026-12-01:** the scorer's history and drift API had no consumer.
  The ingester holds one scorer for its whole run, so its history
  covers every document that run ingested — which makes the batch the
  natural place to read the drift. `batch_ingest_urls` reports it and
  `mahavishnu ingest batch` prints it, with `--baseline-mean` and
  `--baseline-variance` to turn it into a verdict. Shipped in
  `4c8c8906`; plan Phase 3 of the same plan.

## State — pick one

- [x] **built** (code merged, no callers wired)
- [x] **wired** (entry-point exists; integration contract executed end-to-end)
- [ ] **adopted** (in active use by ≥1 user/workflow/agent)

Adoption is not claimed: the scoring runs on every ingestion, but the
reports and the drift summary have not yet been read by an operator
deciding anything with them.

## Wiring checklist

- [x] Entry point registered (CLI command / MCP tool / FastAPI route / handler)
- [x] Trigger path identified (who calls this, and from where)
- [x] Returns / state updates land in expected destination
- [x] End-to-end smoke check documented (one command that proves it works)
- [x] Observability hook in place (log/metric/trace)
- [x] Rollback signal defined

## Built (yes/no)

yes — `c5d27c1d9` (scoring during ingestion), `4c8c8906` (the drift
report).

## Wired (yes/no)

yes.

- **Entry points**: `mahavishnu/ingesters/content_ingester.py` —
  `_score_quality()`, `get_quality_drift()`;
  `mahavishnu/ingestion_cli.py` — `_print_quality_drift()`, reached by
  `mahavishnu ingest batch`.
- **Trigger path**: `ContentIngester.ingest_url` and
  `ContentIngester.ingest_file` → `_score_quality()`;
  `ContentIngester.batch_ingest_urls` → `get_quality_drift()`;
  `mahavishnu ingest batch` → `_print_quality_drift()`.
- **Integration point**: the `quality` key of the Akosha metadata for
  the ingested content and of `IngestionResult.metadata`; the batch
  summary on the terminal; the `batch_ingest_quality_drift` log line.
- **End-to-end check**:
  `pytest tests/unit/test_content_ingester.py::TestQualityScoringWiring tests/unit/test_content_ingester.py::TestQualityDrift tests/unit/test_ingestion_cli.py`
  — the report travels with the content, the drift counts every document
  the run scored, and the CLI prints it. A mutation that reports a fixed
  count fails the batch test.
- **Observability**: the `content_scored` log line (score, source,
  relevance) and the `batch_ingest_quality_drift` log line (documents
  scored, their mean).
- **Rollback signal**: a successful ingestion with no `content_scored`
  log line, or a batch summary with no drift section.

## Blocker

None for the wiring. Scoring is best-effort by design: a missing
optional dependency (`textblob`, in the `content-ingest` group) leaves
the report `None` and the ingestion successful, so the
`quality_scoring_unavailable` warning is the signal that a deployment
is missing the optional group.

## Next action

Ingest a real batch and read the drift summary end to end, then decide
whether the distribution is worth a threshold. Owner: mahavishnu core,
by 2026-12-08.

## Related

- Plan: `docs/plans/.archive/2026-12-01-ingestion-quality-scoring-wiring.md`
- Integration contract: the phase blocks in that plan
- Audit evidence: `python scripts/audit_orphans.py` — no orphans in
  `mahavishnu/ingesters/content_ingester.py` or
  `mahavishnu/ingesters/quality_scorer.py`

## Session-Buddy

- Reflection ID: `01a231dfd73d76b6b698956769b776d4`
- Saved at: 2026-12-01
