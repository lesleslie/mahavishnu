---
name: relevance-copular-density
status: wired
date: 2026-12-01
last_reviewed: 2026-12-01
owner: mahavishnu core
role: canonical
---

# Feature: relevance-copular-density

**Owner:** mahavishnu core
**Created:** 2026-12-01
**Last updated:** 2026-12-01
**Repo(s):** ~/Projects/mahavishnu

## Decision

- **2026-12-01:** the RELEVANCE metric counted only six glossary
  verbs, so it measured glossary phrasing rather than relevance, and on
  the labelled corpus it took two distinct values. A monotone rescale
  cannot add discrimination to a two-valued signal, so the detector
  changed rather than the scale: the metric now counts unrestricted
  copular assertions (noun + any verb + DT/PRP + NN/JJ) and rescales
  against a stated anchor. Correlation with the human labels went
  0.625 → 0.798. Shipped in `c5d27c1d9`; plan
  `docs/plans/.archive/2026-12-01-relevance-copular-density.md`.

## State — pick one

- [x] **built** (code merged, no callers wired)
- [x] **wired** (entry-point exists; integration contract executed end-to-end)
- [ ] **adopted** (in active use by ≥1 user/workflow/agent)

Adoption is not claimed: the metric is published in every ingestion
report, but no one has yet acted on a relevance reading, and the
calibration rests on a corpus too small to act on.

## Wiring checklist

- [x] Entry point registered (CLI command / MCP tool / FastAPI route / handler)
- [x] Trigger path identified (who calls this, and from where)
- [x] Returns / state updates land in expected destination
- [x] End-to-end smoke check documented (one command that proves it works)
- [x] Observability hook in place (log/metric/trace)
- [x] Rollback signal defined

## Built (yes/no)

yes — `c5d27c1d9`.

## Wired (yes/no)

yes.

- **Entry points**: `mahavishnu/ingesters/quality_scorer.py` —
  `score_relevance()`, called from `ContentQualityScorer.score()`.
- **Trigger path**: `ContentIngester._score_quality()` →
  `ContentQualityScorer.score()` → `score_relevance()`; reached from
  `ContentIngester.ingest_url` and `ContentIngester.ingest_file`, i.e.
  `mahavishnu ingest url` and `mahavishnu ingest file`.
- **Integration point**: the `quality.metrics.relevance` key of the
  Akosha metadata for the ingested content, and of
  `IngestionResult.metadata["quality"]`.
- **End-to-end check**:
  `python scripts/measure-quality-signals.py` — prints the per-dimension
  correlation against the labelled corpus. Measured 2026-12-01:
  relevance r = 0.798 (n = 10).
- **Observability**: the `content_scored` structured log line, which
  carries the relevance score alongside the overall score.
- **Rollback signal**: ordinary prose scoring materially above zero
  again — the property that failed before this change and is asserted
  by `tests/unit/test_quality_scorer_relevance.py`.

## Blocker

The labelled corpus holds **ten** samples against the spec's own v0.1
target of 40–50, with one annotator and therefore no inter-annotator
agreement. A correlation measured on ten points is a direction, not a
calibration. `data/ml/CORPUS_STATE.md` records the corpus state, the
label distributions and the path for adding a sample.

## Next action

Label 30–40 more samples, spread across the rubric's bands, and
re-measure. Owner: Les, no date — the labelling is his judgement, not
a mechanical step. Path: `data/ml/CORPUS_STATE.md`.

## Related

- Plan: `docs/plans/.archive/2026-12-01-relevance-copular-density.md`
- Integration contract: the phase blocks in that plan
- Audit evidence: `python scripts/audit_orphans.py` — no orphans in
  `mahavishnu/ingesters/quality_scorer.py`

## Session-Buddy

- Reflection ID: `01a231df8b8e73d3aa507d91385734c5`
- Saved at: 2026-12-01
