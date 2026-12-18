---
status: complete
role: implementation
date: 2026-12-01
last_reviewed: 2026-12-18
superseded_by:
blocks_on: []
topic: content-ingestion
requirements:
  - id: REQ-INGESTQ-001
    title: "Every ingested document is scored and the report travels with the content"
  - id: REQ-INGESTQ-002
    title: "Quality scoring never stops content being ingested"
  - id: REQ-INGESTQ-003
    title: "No content is rejected on the strength of its quality score"
  - id: REQ-INGESTQ-004
    title: "An ingestion run reports how the quality of what it ingested has moved"
---

# Score Content On Ingestion, And Reject Nothing

**Goal:** The content quality scorer runs during ingestion, so the
metrics it produces describe the content that actually entered the
knowledge base.

**Success signal:** an ingested document's report is readable from the
ingestion result and from the content's metadata in Akosha.

## 1. Outcome

`ContentIngester.ingest_url` and `ContentIngester.ingest_file` score
the content they ingest. The report travels with the content — into
the Akosha metadata and into the `IngestionResult` — so an operator can
see what was measured without re-running anything.

Nothing is rejected on the strength of the score.

## 2. Goals

1. Every ingested document carries its quality report.
2. A deployment without the optional scoring dependency still ingests.
3. No content is dropped, held back, or delayed by its score.

## 3. Non-Goals

1. **Gating ingestion on a threshold.** The overall score's weights
   and the 0.70 flag threshold are calibrated against ten labelled
   samples. Rejecting content on that basis would drop good content on
   no evidence. Gating becomes a settings change once the corpus is at
   the spec's own v0.1 size.
2. **A new `ingestion.quality_threshold` setting.** There is no
   `ingestion` settings group today — the CLAUDE.md and the ingestion
   documentation both show one, and neither exists in the code. Adding a
   setting that nothing reads is the same defect in a new place.
3. **Scoring the chunks.** The report describes the document; the
   knowledge base stores chunks. Scoring per chunk is a different
   question.
4. **The ACCURACY metric.** It has no producer yet; see the
   technical-precision plan.

## 4. Current Findings

Read from source on 2026-12-01.

- `ContentIngester.ingest_url` (`mahavishnu/ingesters/content_ingester.py`)
  fetches, chunks, embeds, writes the file, stores in Akosha, indexes in
  Crackerjack, and tracks in Session-Buddy. There is no scoring step.
- `ContentIngester.ingest_file` has the same shape.
- `ContentQualityScorer` has **no production caller**. The only
  non-test reference is `scripts/eval-content-quality.py`, an offline
  evaluation harness. So the metrics the scorer produces describe
  nothing that was actually ingested.
- `score_relevance` raises `RuntimeError` when `textblob` is absent.
  `textblob` lives in the optional `content-ingest` dependency group,
  so a deployment without that group must still ingest.
- The Akosha metadata dict is free-form, so the report fits there
  without a schema change.

## 4.5 Requirements

- **REQ-INGESTQ-001** — every ingested document is scored, and the
  report travels with the content into Akosha metadata and into the
  `IngestionResult`.
- **REQ-INGESTQ-002** — scoring is best-effort: a missing optional
  dependency, or any scoring failure, leaves ingestion untouched.
- **REQ-INGESTQ-003** — no content is rejected, held, or delayed on the
  strength of its score.
- **REQ-INGESTQ-004** — the run reports the drift of the scores it
  produced: the distribution of what it ingested, and, against a
  baseline the operator supplies, whether that distribution has
  moved.

## 5. Implementation Phases

### Phase 1: The ingester scores what it ingests

**Goal:** both ingestion paths carry a quality report.

**Tasks:**

1. Write the failing tests: an ingested document's result carries the
   report; the Akosha metadata carries it; a scorer that raises leaves
   the ingestion successful with no report.
2. Add the scorer to the ingester and a `_score_quality` helper that
   returns a compact, serialisable report — or `None` when the score
   could not be produced.
3. Call it from both ingestion paths and attach the report to the
   Akosha metadata and the `IngestionResult`.

**Exit criteria:** the new tests fail against the current code with
the expected assertion, then pass; ingestion of a document with no
optional scoring dependency still succeeds.

#### Integration Contract ← REQUIRED for every deliverable in this phase

- **Triggered from**: `ContentIngester.ingest_url`
  (`mahavishnu/ingesters/content_ingester.py`) and
  `ContentIngester.ingest_file`, both reached from
  `mahavishnu ingest url` and `mahavishnu ingest file`.
- **Returns to / updates**: the `quality` key of the Akosha metadata
  for the ingested content, and the `quality` key of
  `IngestionResult.metadata`.
- **Demonstrable by**:
  `pytest tests/unit/ingesters/test_content_ingester_quality.py`
- **Rollback signal**: a `content_scored` log line missing for a
  successful ingestion — the ingestion log carries the score, so its
  absence is visible; or a `quality_scoring_unavailable` warning on a
  deployment that has the dependency installed.
- **Observability added**: the `content_scored` structured log line,
  carrying the source, the overall score and each metric.
- **Fulfils**: REQ-INGESTQ-001, REQ-INGESTQ-002, REQ-INGESTQ-003

### Phase 2: The documentation tells the truth

**Goal:** the documents describe the pipeline that exists.

**Tasks:**

1. Correct `docs/ingestion/DATA_INGESTION.md`: the CLI commands are
   `ingest url`, `ingest file`, `ingest batch` and `ingest stats` —
   not `ingest web`, `ingest blog` or `ingest book`; and
   `mahavishnu quality evaluate` does not exist.
2. Correct the `ingestion:` settings block shown in that document and
   in the repository CLAUDE.md: there is no `ingestion` settings group,
   and no `quality_threshold` key, in the code or in
   `settings/mahavishnu.yaml`.
3. Correct the CLAUDE.md line that says the quality scorer is "used by
   `ContentIngester.ingest`" — that method does not exist; the ingester
   has `ingest_url` and `ingest_file`.

**Exit criteria**: every command and setting the documents name exists
in the code.

#### Integration Contract ← REQUIRED for every deliverable in this phase

- **Triggered from**: a reader following the ingestion documentation.
- **Returns to / updates**: `docs/ingestion/DATA_INGESTION.md` and the
  repository `CLAUDE.md`.
- **Demonstrable by**:
  `grep -rn "quality evaluate\|ingest web\|ingest blog\|ingest book\|quality_threshold" docs/ CLAUDE.md`
  returning nothing.
- **Rollback signal**: documentation drift is itself the signal — the
  doc-audit sweep.
- **Observability added**: none; documentation-only.
- **Fulfils**: REQ-INGESTQ-001

### Phase 3: The run reports its own drift

**Goal:** an ingestion run says how the quality of what it brought in
has moved, and says so where an operator sees it.

**Tasks:**

1. Write the failing tests: the drift statistics count every document
   the run scored; a baseline turns them into a verdict; the batch logs
   the drift it produced; the CLI prints the distribution and, against
   a baseline, the drift verdict.
2. Add `ContentIngester.get_quality_drift(baseline_mean, baseline_variance)`,
   delegating to the scorer's `get_drift_stats` and `check_drift`.
3. Report the drift from `batch_ingest_urls` — one scorer covers the
   whole run, so the statistics cover the whole batch.
4. Print the distribution from `mahavishnu ingest batch`, with
   `--baseline-mean` and `--baseline-variance` options for the verdict.

**Exit criteria:** the new tests fail against the current code with the
expected assertion, then pass; a mutation that reports a fixed count
makes them fail again; the orphan audit no longer reports the scorer's
history and drift API as having no consumer.

#### Integration Contract ← REQUIRED for every deliverable in this phase

- **Triggered from**: `mahavishnu ingest batch`
  (`mahavishnu/ingestion_cli.py`), and `ContentIngester.batch_ingest_urls`.
- **Returns to / updates**: the batch summary on the terminal, and the
  `batch_ingest_quality_drift` structured log line.
- **Demonstrable by**:
  `pytest tests/unit/test_content_ingester.py::TestQualityDrift tests/unit/test_ingestion_cli.py`
- **Rollback signal**: a batch summary with no drift section, or a
  `batch_ingest_quality_drift` log line missing for a batch that
  scored documents — the count in the log line is the number of
  documents scored, so a zero there names the defect.
- **Observability added**: the `batch_ingest_quality_drift` structured
  log line, carrying the number of documents scored and their mean.
- **Fulfils**: REQ-INGESTQ-004

## 6. Required Code Changes

- [x] `mahavishnu/ingesters/content_ingester.py` — the scorer, the helper, both call sites
- [x] `tests/unit/test_content_ingester.py` — the new `TestQualityScoringWiring` class
- [x] `mahavishnu/ingesters/quality_scorer.py` — the scorer's history is bounded
- [x] `docs/ingestion/DATA_INGESTION.md` — the commands and settings
- [x] `docs/ingestion/CONTENT_QUALITY_EVALUATION.md` — the commands and metrics
- [x] `docs/architecture/MEMORY_ARCHITECTURE.md` — the settings table
- [x] `CLAUDE.md` — the scorer and the settings block
- [x] `mahavishnu/ingesters/content_ingester.py` — `get_quality_drift`, the batch report
- [x] `mahavishnu/ingestion_cli.py` — the drift section and the baseline options
- [x] `tests/unit/test_content_ingester.py` — the `TestQualityDrift` class
- [x] `tests/unit/test_ingestion_cli.py` — the batch drift tests

### 6.1 The phantom surface was larger than one command

The plan's Phase 2 named four phantom commands in the ingestion
documentation. The sweep found more:

- `mahavishnu ingest web`, `ingest blog` and `ingest book` — the real
  commands are `ingest url`, `ingest file`, `ingest batch` and
  `ingest stats`, and their arguments are **positional**, not
  `--url` / `--path` / `--file` flags.
- `mahavishnu quality analyze-similar`, `quality test-retrieval` and
  `quality coverage-report` — none exists. The `quality` group has
  `check` and `fix` only, and both run Crackerjack's checks over a
  path rather than over ingested content.
- A whole "Metrics Interpretation" section describing a redundancy
  score, a retrieval-quality score and a topic-coverage score, on a
  0–100 scale. None of those is produced by anything.
- An `ingestion:` settings group with `enabled` and `quality_threshold`
  keys, shown in the CLAUDE.md, in the ingestion documentation, and in
  the settings table of `docs/architecture/MEMORY_ARCHITECTURE.md`.
  There is no such group in `MahavishnuSettings` and none in
  `settings/mahavishnu.yaml`.

`docs/CLI_REFERENCE.md` already carried a note saying the
`quality evaluate` command was not real, which is the pattern the
other documents now follow: name what exists, name what does not.

### 6.2 The scorer's history needed a ceiling

The ingester holds one scorer for its whole run so the drift statistics
cover the run. The scorer's history was unbounded, so wiring it into a
long-lived ingester would have grown a list with every document
ingested. `ContentQualityScorer` now takes a `max_history` (1000 by
default) and keeps only the newest entries, with a test for it.

## 7. Validation Matrix

| Tool / command | Expected outcome | Evidence location |
|---|---|---|
| `pytest tests/unit/ingesters/` | all pass | test output |
| `pytest tests/unit` | no new failures | test output |
| `crackerjack run -v -f` | 18/18 hooks, 0 issues | gate output |
| `python scripts/audit_orphans.py` | no new orphans | audit output |

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| Scoring a large document is slow | Medium | The scorer is linear over the text and the tagger dominates; the cost is measured against the ingest itself, which already embeds the text |
| A scoring failure takes ingestion down | Low | Scoring is wrapped: a failure logs and returns `None`, and ingestion continues |
| A low score is read as "bad content" | Medium | The report names the metrics and the issues; the CLAUDE.md and the ingestion doc say the score is an observation and that nothing is rejected on it |

## 9. Decision Rule

Done when: an ingested document's report is readable from the ingestion
result and from its Akosha metadata; ingestion succeeds without the
optional dependency; nothing is rejected on a score; the documents name
only commands and settings that exist.
