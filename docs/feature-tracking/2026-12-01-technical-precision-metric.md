---
name: technical-precision-metric
status: wired
date: 2026-12-01
last_reviewed: 2026-12-01
owner: mahavishnu core
role: canonical
---

# Feature: technical-precision-metric

**Owner:** mahavishnu core
**Created:** 2026-12-01
**Last updated:** 2026-12-01
**Repo(s):** ~/Projects/mahavishnu

## Decision

- **2026-12-01:** the rubric's ACCURACY dimension is two questions
  wearing one name. Four of its five bands are about code — syntactically
  valid, minor bugs, syntax errors, anti-patterns — and the fifth is
  factual correctness of prose. Only the first is answerable offline by
  a lexical scorer. The mechanical half shipped as
  `technical_precision` (the share of a document's code blocks that
  parse, measured with tree-sitter per declared language);
  `QualityMetric.ACCURACY` stays unimplemented with the reason recorded
  on the enum, so no consumer can read a lexical score as a truth score.
  Shipped in `12766c531`; plan
  `docs/plans/.archive/2026-12-01-technical-precision-metric.md`.
- **2026-12-03:** trafilatura 2.4.0 added "language hints on code
  blocks" to its Markdown output, so the live web path can now supply
  the tag this metric reads. Before that release the extractor returned
  the code but never its language, so `technical_precision` was `None`
  for every page fetched through `web_extract` — the metric was
  measurable only on documents that arrived as Markdown already. The
  measurement did not change; the input did. The hint is narrower than
  it looks: trafilatura reads a `language-*` class or a `lang`
  attribute on the code element itself and does not walk ancestors, so
  Sphinx's `highlight-python` and dev.to's `highlight-*` still yield no
  tag. The harvest script's own converter is broader — it reads
  `highlight-`, `language-` and `lang-` from the code element and its
  ancestors.

## State — pick one

- [x] **built** (code merged, no callers wired)
- [x] **wired** (entry-point exists; integration contract executed end-to-end)
- [ ] **adopted** (in active use by ≥1 user/workflow/agent)

Adoption is not claimed: the metric is published, but no consumer acts
on it, and it is deliberately not weighted into the overall score.

## Wiring checklist

- [x] Entry point registered (CLI command / MCP tool / FastAPI route / handler)
- [x] Trigger path identified (who calls this, and from where)
- [x] Returns / state updates land in expected destination
- [x] End-to-end smoke check documented (one command that proves it works)
- [x] Observability hook in place (log/metric/trace)
- [x] Rollback signal defined

## Built (yes/no)

yes — `12766c531`.

## Wired (yes/no)

yes.

- **Entry points**: `mahavishnu/ingesters/code_precision.py` —
  `score_technical_precision()` and `extract_code_blocks()`, called from
  `ContentQualityScorer.score()`.
- **Trigger path**: `ContentIngester._score_quality()` →
  `ContentQualityScorer.score()` → `score_technical_precision()`;
  reached from `ContentIngester.ingest_url` and
  `ContentIngester.ingest_file`.
- **Integration point**: the `quality.metrics.technical_precision` key of
  the Akosha metadata and of `IngestionResult.metadata["quality"]` —
  present only when the document carries code that can be measured.
- **End-to-end check**: `pytest tests/unit/test_code_precision.py` — 23
  tests. A mutation that treats every block as parsing makes two of
  them fail, so the guard is sensitive.
- **Observability**: the metric appears in the `content_scored` log
  line's metric set and in the ingestion report.
- **Rollback signal**: a metric published on a document that carries no
  code — the report's metric set would vary with the content rather
  than with the code.

## Blocker

The corpus has **no code-labelled dimension**, so the metric cannot be
calibrated against human labels and is therefore never weighted into
the overall score. The label distribution is recorded in
`data/ml/CORPUS_STATE.md`.

## Next action

Add a code-labelled dimension to the corpus, then measure the metric
against it and decide whether it earns a weight. Owner: Les for the
labelling, mahavishnu core for the measurement.

## Related

- Plan: `docs/plans/.archive/2026-12-01-technical-precision-metric.md`
- Integration contract: the phase blocks in that plan
- Audit evidence: `python scripts/audit_orphans.py` — no orphans in
  `mahavishnu/ingesters/code_precision.py`

## Session-Buddy

- Reflection ID: `01a231dfcaa975bf8af7ab4c2b3aa927`
- Saved at: 2026-12-01
