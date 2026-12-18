---
status: complete
role: implementation
date: 2026-12-01
last_reviewed: 2026-12-18
superseded_by:
blocks_on: []
topic: content-quality
requirements:
  - id: REQ-EVALHARNESS-001
    title: "The evaluation harness scores relevance with the shipped metric, not with a placeholder"
  - id: REQ-EVALHARNESS-002
    title: "A dimension nothing measures is reported as unmeasured, never as a constant"
  - id: REQ-EVALHARNESS-003
    title: "The harness's aggregate label is computed from the dimensions that were measured"
  - id: REQ-EVALHARNESS-004
    title: "The harness runs the dataset checks the dataset spec names it for"
---

# The Evaluation Harness Must Measure The Shipped Scorer

**Goal:** the repo's named evaluation tool measures the scorer the
product actually runs, so its agreement figures describe the product.

**Success signal:** the harness's relevance column carries the shipped
metric's value, and a dimension with no producer is blank rather than a
constant.

## 1. Outcome

`scripts/eval-content-quality.py` scores every sample with
`ContentQualityScorer` and reports the dimensions that scorer measures.
`accuracy` is reported as unmeasured, because nothing produces it — the
decision recorded in the technical-precision plan. The aggregate label
is computed from the dimensions that were measured, and the harness
says which ones those were.

## 2. Goals

1. The harness's numbers are the product's numbers.
2. A dimension with no producer is visibly absent, not silently
   constant.
3. The aggregate label is computed from measured dimensions only.
4. The harness does the dataset checks the dataset spec names it for.

## 3. Non-Goals

1. **Implementing accuracy.** Whether a claim is factually right needs a
   fact-checking service or a human judgement. See the
   technical-precision plan.
2. **Adding a dimension to the corpus.** The corpus has no code-labelled
   dimension; that is a labelling task, and it is recorded in
   `data/ml/CORPUS_STATE.md`.
3. **Merging the two harnesses.**
   `scripts/eval-content-quality.py` validates and summarises the
   dataset and compares labels; `scripts/measure-quality-signals.py`
   reports the per-dimension correlation. Those are different jobs, and
   the dataset spec and the rubric already name each for its own.

## 4. Current Findings

Read from source on 2026-12-01.

- `scripts/eval-content-quality.py` defines five stub scorers
  (`score_readability`, `score_depth`, `score_completeness`,
  `score_accuracy`, `score_relevance`), each of which returns the
  constant `3` with a `# TODO: Replace stub with real scoring logic`
  marker.
- `run_automated_scoring` uses the real `ContentQualityScorer` for
  readability, technical depth and completeness — and then calls its
  own `score_relevance(content, title)` stub for relevance and its own
  `score_accuracy(content)` stub for accuracy, even in the path where
  the real scorer is loaded. The comment on line 473 says so:
  "Accuracy and relevance remain stub".
- The relevance metric shipped on 2026-12-01
  (`score_relevance`, calibrated against the labelled corpus at
  r = 0.798) is therefore **not** what the harness measures. The
  relevance plan's own observability line claims the harness reads it:
  "the `relevance` metric score in the report, read by
  `scripts/eval-content-quality.py`". That claim is false.
- The stub's TODO list for relevance names an approach that was never
  taken — keyword matching against target vocabulary, embedding
  similarity, topic modelling — and does not mention the approach the
  scorer actually uses.
- The aggregate label is the mean of all five automated dimensions, two
  of which are the constant 3. Every sample's mean therefore carries
  the same `+0.6` from a dimension nothing measured, and the
  "Agreement" figure at the end of the run is computed on that basis.
- The `accuracy` dimension is recorded as **not produced** in
  `docs/ml/CONTENT_QUALITY_EVAL_RUBRIC.md`, which is the same decision
  this change applies to the harness: a dimension with no producer
  cannot be reported as a number.
- The dataset spec's Validation Script section names two checks the
  harness does not perform: "Flag samples where dimension scores don't
  match the aggregate label" and "Detect potential annotation errors
  (e.g., all-5s without justification)". Neither exists. Both matter
  more now than they did: the corpus is about to grow by thirty to
  forty hand-labelled samples, and these are the checks that catch a
  labelling slip.
- The dataset spec's Relationships table names
  `mahavishnu/ingesters/quality_evaluator.py` as the quality evaluator.
  **That file does not exist** — the scorer is
  `mahavishnu/ingesters/quality_scorer.py`.

## 4.5 Requirements

- **REQ-EVALHARNESS-001** — relevance is scored by the shipped
  `ContentQualityScorer`, so the harness's relevance column is the
  product's relevance column.
- **REQ-EVALHARNESS-002** — a dimension with no producer is reported
  as unmeasured, never as a constant.
- **REQ-EVALHARNESS-003** — the predicted aggregate label is the mean
  of the dimensions that were measured, and the harness names them.
- **REQ-EVALHARNESS-004** — the harness flags samples whose dimension
  scores disagree with their aggregate label, and samples whose scores
  are all perfect with no justification for them.

## 5. Implementation Phases

### Phase 1: The harness measures what the product measures

**Goal:** the harness's scores come from the shipped scorer, and
nothing it cannot measure is reported as a number.

**Tasks:**

1. Write the failing tests: relevance comes from the scorer; accuracy
   is unmeasured; the aggregate label comes from the measured
   dimensions; the stub scorers are gone.
2. Delete the five stub scorers and `SCORE_FUNCS` — they are dead
   code that produces constants, and the shipped scorer replaces all
   four of them.
3. Extract `automated_scores(sample, scorer)` and
   `predicted_label(scores)` so the behaviour is testable without
   capturing printed tables.
4. Report the unmeasured dimension as `-`, and name the measured
   dimensions in the output.

**Exit criteria:** the new tests fail against the current code with the
expected assertion, then pass; a mutation that substitutes the
constant `3` for the scorer's relevance makes them fail again.

#### Integration Contract ← REQUIRED for every deliverable in this phase

- **Triggered from**: `python scripts/eval-content-quality.py` — the
  dataset spec names this script as the validation script, and the
  rubric names it as the conversion point between the 0–1 scale and
  the 1–5 scale.
- **Returns to / updates**: the harness's per-sample table, its
  agreement figure, and the "Automated Scoring" section header, which
  names which dimensions were measured.
- **Demonstrable by**:
  `pytest tests/unit/scripts_tests/test_eval_content_quality.py`
- **Rollback signal**: a relevance column that shows the same value
  for every sample — that is the constant, and it is what a stub
  looks like from the outside.
- **Observability added**: the measured-dimension list in the
  harness's header, and the unmeasured dimensions marked `-`.
- **Fulfils**: REQ-EVALHARNESS-001, REQ-EVALHARNESS-002,
  REQ-EVALHARNESS-003

### Phase 2: The harness runs the checks the spec names it for

**Goal:** the dataset spec's Validation Script section describes two
checks the harness does not perform. They exist now.

**Tasks:**

1. Write the failing tests: a sample whose dimension scores disagree
   with its aggregate label is flagged; a consistent sample is not; an
   all-5s sample with no note is flagged; one with a note is not; and
   the committed corpus passes both checks.
2. Add `flag_label_mismatches` and `flag_missing_justification`, and
   print their findings under a "Dataset checks" heading.
3. Route both through one threshold definition — `label_for_mean` —
   so the human label, the predicted label and the check cannot drift
   apart.

**Exit criteria:** the new tests fail against the current code with the
expected assertion, then pass; the committed corpus reports no issues.

#### Integration Contract ← REQUIRED for every deliverable in this phase

- **Triggered from**: `python scripts/eval-content-quality.py` — the
  dataset spec names this script as the validation script and names
  these two checks.
- **Returns to / updates**: the "Dataset checks" section of the
  harness output, which lists the offending sample ids.
- **Demonstrable by**:
  `pytest tests/unit/scripts_tests/test_eval_content_quality.py -k DatasetChecks`
- **Rollback signal**: a corpus that grows and carries a labelling
  slip — a sample whose five dimension scores average 2.0 while its
  label says `good`.
- **Observability added**: the "Dataset checks" section, and the
  `label_for_mean` threshold both paths now share.
- **Fulfils**: REQ-EVALHARNESS-004

### Phase 3: The documents stop describing the stub

**Goal:** no document describes a harness that no longer exists.

**Tasks:**

1. Correct the relevance plan's observability line, which claims the
   harness reads the shipped metric — true after Phase 1, false before.
2. Correct the rubric's sentence about the harness converting between
   the two scales, so it says which dimensions it converts.
3. Add a dated entry to `docs/initiatives/15-content-quality-ml-enhancements.md`'s
   progress log, recording that I15-3 is now properly complete. The
   April entry is history and stays as it was written.
4. Correct the dataset spec's Relationships table, which names
   `mahavishnu/ingesters/quality_evaluator.py` — a file that does not
   exist.

**Exit criteria:** no document names a stub scorer in the harness, and
no document names a file that does not exist.

#### Integration Contract ← REQUIRED for every deliverable in this phase

- **Triggered from**: a reader following the quality documentation.
- **Returns to / updates**: `docs/ml/CONTENT_QUALITY_EVAL_RUBRIC.md`,
  `docs/ml/CONTENT_QUALITY_DATASET_SPEC.md`,
  `docs/initiatives/15-content-quality-ml-enhancements.md`, and
  `docs/plans/2026-12-01-relevance-copular-density.md`.
- **Demonstrable by**:
  `grep -rn "quality_evaluator" docs/` returning nothing, and
  `grep -rn "stub" docs/ml/CONTENT_QUALITY_EVAL_RUBRIC.md` returning
  nothing that describes a harness stub scorer.
- **Rollback signal**: documentation drift is itself the signal.
- **Observability added**: none; documentation-only.
- **Fulfils**: REQ-EVALHARNESS-001

## 6. Required Code Changes

- [x] `scripts/eval-content-quality.py` — the stubs, the scoring extraction, the unmeasured dimension
- [x] `scripts/eval-content-quality.py` — the two dataset checks and the shared threshold
- [x] `tests/unit/scripts_tests/test_eval_content_quality.py` — the new tests
- [x] `docs/ml/CONTENT_QUALITY_EVAL_RUBRIC.md` — the conversion sentence
- [x] `docs/ml/CONTENT_QUALITY_DATASET_SPEC.md` — the evaluator path in the relationships table
- [x] `docs/initiatives/15-content-quality-ml-enhancements.md` — the dated progress-log entry
- [x] `docs/plans/2026-12-01-relevance-copular-density.md` — the observability line

## 7. Validation Matrix

| Tool / command | Expected outcome | Evidence location |
|---|---|---|
| `pytest tests/unit/scripts_tests/test_eval_content_quality.py` | all pass | test output |
| `python scripts/eval-content-quality.py data/ml/content-quality-samples.jsonl` | no constant column; dataset checks report no issues | command output |
| `python scripts/measure-quality-signals.py` | correlations unchanged | command output |
| `crackerjack run -v -f` | 18/18 hooks, 0 issues | gate output |

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| The agreement figure changes | High | It must: the old figure was computed on a constant. The change is reported, not hidden |
| The stubs were load-bearing somewhere else | Low | They are module-local functions in one script, and no test or document imports them |
| The harness now needs the scorer installed | Low | The scorer ships in the repo; the no-scorer path prints why it cannot score |

## 9. Decision Rule

Done when: the harness's relevance column is the shipped metric's
value; no dimension without a producer is reported as a number; the
aggregate label comes from the measured dimensions; the dataset checks
the spec names exist and pass on the committed corpus; the documents
match the code; the gate is green.
