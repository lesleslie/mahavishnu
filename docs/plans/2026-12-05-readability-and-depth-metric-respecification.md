---
status: active
role: implementation
kind: plan
date: 2026-12-05
last_reviewed: 2026-12-21
superseded_by:
blocks_on: []
topic: content-ingestion
requirements:
  - id: REQ-READDEPTH-001
    title: "Readability is measured against labels that track readability"
  - id: REQ-READDEPTH-002
    title: "Technical depth measures the rubric's depth, not a document's tutorial shape"
  - id: REQ-READDEPTH-003
    title: "The two metrics are re-calibrated against the labelled corpus"
  - id: REQ-READDEPTH-004
    title: "The overall weighting reflects each metric's measured reliability"
---

# Readability and Technical Depth Metric Re-specification

**Goal:** make `score_readability` and `score_technical_depth` measure
what `docs/ml/CONTENT_QUALITY_EVAL_RUBRIC.md` says they measure, and
re-weight the overall score so it stops leaning hardest on the metric
that measures least like its name.

**Success signal:** each metric's correlation against its own annotator
kind clears a stated floor, and the corpus's worst-ranked-by-label
document is no longer ranked last by the metric.

**Not a quick fix.** Two independent designs, each needing a labelled
slice, a re-specification against the rubric, and a re-calibration
against the corpus. See §4 for the measurements that establish this.

## 1. Outcome

1. `score_technical_depth` ranks the Fowler "Technical Debt" essay at
   depth ≥ 4 and the `argparse` API reference at depth ≤ 3. Today it
   does the opposite: 1 and 4.
2. `score_readability` is measured against labels that carry signal,
   and the metric's operating band spans the 1–5 scale instead of
   crowding its top.
3. `ContentQualityScorer.score()`'s `overall` weighting is restated
   from the measured reliability of each component, and the thresholds
   are re-derived from the corpus rather than inherited.

## 2. Goals

1. Fix the metric that is wrong (depth), and find out which side is
   wrong on readability before touching the readability code.
2. Keep both metrics lexical and deterministic — no LLM in the
   scoring path, no network at runtime.
3. Re-derive the `overall` weights and the flag thresholds from the
   corpus, and record the evidence for each.

## 3. Non-Goals

- **Accuracy.** `QualityMetric.ACCURACY` stays unimplemented. Whether
  a claim is factually right is not a lexical question.
- **A code-labelled dimension.** `technical_precision` needs its own
  calibration and has none; that is a separate plan.
- **Weighting `relevance` into `overall`.** Unchanged by this plan.
- **Rewriting the corpus's labels.** The corpus is the ground truth
  this plan measures against; if a label is wrong, the fix is a
  correction with evidence, not a quiet re-score.
- **Adding an LLM judge.** A metric that needs a model at scoring time
  is not a metric the ingestion pipeline can depend on.

## 4. Current Findings

All figures below are reproducible from
`data/ml/content-quality-samples.jsonl` with
`scripts/measure-quality-signals.py` and
`scripts/measure-annotator-agreement.py`. The correlations are Pearson
between the metric's raw 0–1 score and the annotator's 1–5 label.

### 4.1 Depth: the diagnosis is right, and the metric is at fault

Both annotator kinds see the same near-zero correlation with depth,
and they agree with each other:

| Dimension | human 10 | synthetic 44 | all 54 |
|---|---|---|---|
| completeness | +0.332 | +0.406 | +0.469 |
| **depth** | **+0.187** | **+0.220** | **+0.224** |
| readability | +0.626 | −0.085 | +0.185 |

Completeness is measured well by both kinds, so the harness works.
Depth is measured badly by both kinds, which is the signature of a
mis-specified metric rather than a noisy label.

The mechanism is visible in the code.
`score_technical_depth` weights `_score_code_examples` (0.30) and
`_score_api_coverage` (0.30) — 60% of the score is "the document has
code blocks" and "the document contains `word(`". Eighteen of the
corpus's 54 documents score 0.0 on the first of those.

The rubric defines depth as *"how thoroughly the content explores its
topic beyond surface-level treatment"*, with band 3 being *"describes
the what and how but rarely the why"* and band 5 being *"explains why,
not just what … includes edge cases, trade-offs, performance
implications, comparisons to alternatives"*. Neither code-block
presence nor parenthesised identifiers is on that list.

The consequence, measured:

| Document | Label depth | Metric depth (1–5) |
|---|---|---|
| Technical Debt (Fowler essay) | **5** | **1** |
| Python — Wikipedia | 3 | 1 |
| Elasticsearch Reference | 2 | 0 |
| argparse — Parser for command-line options | 3 | **4** |
| Coroutines and Tasks — Python 3.13 | 3 | **4** |
| What's New In Python 3.12 | 4 | 4 |
| Async IO in Python | 5 | 4 |

The metric's top five are API references and release notes — the
rubric's own band-3 material. The metric's bottom five include an
essay that explains *why*, which the rubric puts at 5 and the metric
puts at 1.

**The metric measures reference-manual-ness and calls it depth.** The
rubric's code-heavy guidance says the same thing from the other
direction: *"Depth: Does the code include error handling, edge cases,
comments? Or is it a minimal 'hello world'?"* — code **quality**, not
code **presence**.

### 4.2 Readability: the diagnosis in `CORPUS_STATE.md` is misattributed

`data/ml/CORPUS_STATE.md` currently says readability "is not
measurable by this scorer at all" and that there is "no spread to
correlate against". Both halves are wrong, and the second one points
the next person at the wrong code.

The raw score is not degenerate. Across the 44 machine-drafted
documents it spans 0.762–1.000 with **42 distinct values**; the two
*bucketed* values (4 and 5) are an artefact of `round(value * 5)`, the
conversion every figure in this repo is measured against. Pearson on
the raw scores is well defined, and it is what the diagnosis needs to
be based on.

And the raw correlation separates the two annotator kinds cleanly:

| | metric raw vs label | word count vs label |
|---|---|---|
| synthetic 44 | **−0.085** | **+0.189** |
| human 10 | **+0.626** | **+0.862** |

The machine annotator's readability labels barely track word count
(+0.189) and do not track the metric at all (−0.085). The human's
labels track both. The independent verification pass agrees: readability
had the **lowest** kappa of any dimension both ways — 0.149 corpus
against the judges and 0.423 judge against judge, against 0.79–1.00 for
the other four.

**Readability is the dimension annotators most disagree about. The
0.142 correlation is a measurement of the machine annotator, not of the
metric.** Recalibrating `score_readability` against those labels would
be fitting noise.

Two things follow, and they point in opposite directions:

- **Pearson is invariant under linear rescaling.** No monotone or
  affine rescale of the current score can move a −0.085 correlation.
  A rescale is not a candidate fix.
- **The metric may still be wrong.** On the human 10 it correlates
  +0.626, which on n=10 is directionally strong (95% CI roughly
  [0.00, 0.90]) but not conclusive against the 44's [−0.39, +0.21].

The question "is the metric wrong, or are the machine labels wrong?" is
therefore **open**, and Phase 1 exists to close it before any
readability code is written. There is a real prior that the metric is
also wrong: the rubric's readability axis is mostly about *extraction
cleanliness* — band 2 is *"heavy extraction artifacts dominate the text
(nav menus, cookie consent text, CSS class names)"* — and
`score_readability` measures sentence length, paragraph length, jargon
ratio and Markdown formatting. **There is no extraction-artifact signal
in the metric at all.** That gap is real regardless of how Phase 1
resolves.

### 4.3 The weighting leans on the worst metric

`ContentQualityScorer.score()` computes

```
overall = 0.30 * readability + 0.40 * depth + 0.30 * completeness
```

Depth carries the **heaviest** weight and is the metric measured worst
(r ≈ 0.22, against completeness's 0.47). `QualityThresholds.should_flag`
also skips a document at `technical_depth < 0.40`, so a document is
discarded for low depth on a signal that measures reference-manual-ness.

The weights are not re-derived in Phase 2 — the house precedent
(`docs/plans/2026-11-30-content-quality-relevance-metric.md` §3) is
not to move them without re-running the evaluation. Phase 4 re-derives
them once the two metrics mean what they say.

## 5. Implementation Phases

### Phase 1: A human readability slice (decides the readability question)

**Goal:** determine whether `score_readability` tracks human
readability, before any readability code is written.

**Tasks:**

- [ ] Label 10 further documents for readability only, with the
  rubric's five bands and a note per document, following the
  precedent in `docs/ml/CONTENT_QUALITY_EVAL_RUBRIC.md`
  §Dimension: Readability. Store them in
  `data/ml/content-quality-verification-labels.jsonl` with
  `annotator: "human:<name>"`.
- [ ] Extend `scripts/measure-annotator-agreement.py` so it reports
  the metric-vs-label correlation per annotator kind alongside the
  kappa, rather than leaving the two figures in different tools.
- [ ] Re-measure `score_readability`'s raw correlation against the
  human slice. Extend the slice until the 95% CI on the
  correlation excludes zero, or until the agreement figure says
  the dimension is not labelable — whichever comes first.
- [ ] Record the finding in `data/ml/CORPUS_STATE.md`, replacing the
  current misattribution.

**Exit criteria:** the sign and rough size of the metric's
correlation against human readability labels is known with a stated
confidence, and Phase 3's premise is written down either way.

#### Integration Contract

- **Triggered from**: `python scripts/measure-annotator-agreement.py`
  and the labelling worksheet produced by
  `python scripts/harvest-quality-candidates.py --from-file`.
- **Returns to / updates**: `data/ml/content-quality-verification-labels.jsonl`
  (new records), `data/ml/CORPUS_STATE.md` (§4.2 and §The gap to close).
- **Demonstrable by**: `python scripts/measure-annotator-agreement.py`
  prints the metric-vs-label correlation per annotator kind.
- **Rollback signal**: the human slice's kappa on readability falls
  below 0.6 against the existing judges — the dimension is not
  reliably labelable and Phase 3 is blocked, not attempted.
- **Observability added**: none — this phase adds no runtime code
  path. The measurement is a script the operator runs.
- **Fulfils**: REQ-READDEPTH-001

### Phase 2: Re-specify `score_technical_depth` against the rubric

**Goal:** make the metric measure the rubric's depth.

**Tasks:**

- [ ] Replace `_score_code_examples` and `_score_api_coverage` — the
  two sub-scores that together carry 60% of the weight — with
  sub-scores derived from the rubric's own depth criteria:
  reasoning markers ("because", "so that", "the reason",
  "which is why"), trade-off and comparison ("rather than",
  "instead of", "the downside", "compared to", "on the other
  hand"), consequence ("leads to", "results in", "the impact",
  "performance", "latency", "overhead"), and limitation
  ("unless", "except", "caveat", "edge case", "limitation").
- [ ] Add a prose-to-code ratio sub-score, so a document that is
  mostly listing does not read as deep.
- [ ] Replace code *presence* with code *quality* in the depth signal
  — error handling, comments, docstrings — which is what the
  rubric's code-heavy guidance asks for.
- [ ] Keep the metric lexical and deterministic; no model calls, no
  network, no new dependency.
- [ ] Update `score_technical_depth`'s docstring to state what it
  counts, and keep the four-sub-score structure so the change
  stays reviewable.

**Exit criteria:** on the 54-document corpus, the metric's raw
correlation against the depth labels clears **+0.50** for both
annotator kinds separately; the Fowler essay scores depth ≥ 4;
`argparse` and `Coroutines and Tasks` score ≤ 3.

#### Integration Contract

- **Triggered from**: `ContentQualityScorer.score()` in
  `mahavishnu/ingesters/quality_scorer.py`, reached from
  `mahavishnu/ingesters/content_ingester.py` on every ingested
  document.
- **Returns to / updates**: the `technical_depth` entry of
  `EvaluationReport.metrics` and the `technical_depth` field of the
  scorer's history record — consumed by
  `ContentQualityScorer.get_drift_stats()` and by Akosha metadata
  downstream of the ingester.
- **Demonstrable by**: `python scripts/measure-quality-signals.py`
  reports a depth correlation of at least +0.50 on the synthetic 44
  and at least +0.50 on the human 10, in separate tables.
- **Rollback signal**: the aggregate agreement figure
  (`scripts/eval-content-quality.py`) falls below its current
  20/54 (37%) — the new metric is worse overall than the old one and
  the change is reverted.
- **Observability added**: none new; the drift statistics already
  carry `technical_depth` and will show the recalibration as a step
  change, which is the intended signal.
- **Fulfils**: REQ-READDEPTH-002, REQ-READDEPTH-003

### Phase 3: Re-specify `score_readability` (gated on Phase 1)

**Goal:** make the metric measure the rubric's readability.

**Tasks:**

- [ ] Confirm Phase 1's finding. If the metric tracks human labels
  at or above +0.6, this phase re-scales the operating band only.
  If it does not, this phase re-specifies the sub-scores as well.
- [ ] Add the extraction-artifact sub-score the metric does not have:
  HTML and CSS residue (`class="`, `style="`, `px;`, `rgba(`),
  boilerplate lexicon density ("accept cookies", "privacy
  policy", "sign in", "skip to content", "all rights reserved"),
  bare-link density, and repeated headings.
- [ ] Re-scale the sentence-length, paragraph and jargon sub-scores so
  the metric's operating band spans the 1–5 scale instead of
  crowding 4 and 5. The band edges are stated as constants with
  the corpus measurement that justifies each one, in the same
  style as `ASSERTIONS_PER_FULL_SCORE`.
- [ ] Add an extraction-artifact dimension to the rubric's own
  documentation if the band descriptions need it.

**Exit criteria:** no more than a third of the corpus sits in the
top bucket of any one dimension; the metric's correlation against
human readability labels is at least +0.6 on the Phase 1 slice.

#### Integration Contract

- **Triggered from**: `ContentQualityScorer.score()` in
  `mahavishnu/ingesters/quality_scorer.py`, reached from
  `mahavishnu/ingesters/content_ingester.py`.
- **Returns to / updates**: the `readability` entry of
  `EvaluationReport.metrics`, the `readability` field of the scorer's
  history record, and the `readability_rewrite` threshold in
  `QualityThresholds`.
- **Demonstrable by**: `python scripts/measure-quality-signals.py`
  reports the readability bucket distribution over the corpus with no
  bucket holding more than a third of the documents.
- **Rollback signal**: the aggregate agreement figure falls below
  20/54 (37%), or the readability correlation against the human slice
  falls below the Phase 1 baseline.
- **Observability added**: none new — the drift statistics already
  carry `readability`.
- **Fulfils**: REQ-READDEPTH-001, REQ-READDEPTH-003

### Phase 4: Re-derive the overall weights and the flag thresholds

**Goal:** stop weighting the overall score hardest on the metric that
measures least like its name.

**Tasks:**

- [ ] Re-measure all four produced dimensions against their own
  annotator kind after Phases 2 and 3.
- [ ] Derive the `overall` weights from those measurements, and state
  the derivation in the code comment beside them — as the
  relevance metric's `ASSERTIONS_PER_FULL_SCORE` anchor states
  its own.
- [ ] Re-derive `QualityThresholds`' four values against the corpus,
  and record which corpus measurements justify each.
- [ ] Re-run `scripts/eval-content-quality.py` and update
  `data/ml/CORPUS_STATE.md` §What the metrics currently score
  against it with the new figures.

**Exit criteria:** every weight and threshold cites the corpus
measurement that produced it, and the aggregate agreement figure is
higher than 20/54 (37%).

#### Integration Contract

- **Triggered from**: `ContentQualityScorer.score()` and
  `QualityThresholds.should_flag()` in
  `mahavishnu/ingesters/quality_scorer.py`.
- **Returns to / updates**: `EvaluationReport.score`,
  `EvaluationReport.issues`, `EvaluationReport.suggestions`, and the
  `overall` field of the scorer's history record — consumed by
  `ContentQualityScorer.check_drift()`.
- **Demonstrable by**: `python scripts/eval-content-quality.py`
  reports an aggregate agreement figure above 20/54 (37%).
- **Rollback signal**: `check_drift()` reports a mean drop greater
  than 0.10 against the baseline established at the start of this
  phase — the re-derived weights moved the corpus mean too far.
- **Observability added**: none new; the drift statistics carry
  `overall`, `readability`, `technical_depth` and `completeness`.
- **Fulfils**: REQ-READDEPTH-004

## 6. Required Code Changes

Each requirement ID declared in this plan's frontmatter must be
stamped where it is implemented, or `scripts/audit_requirements.py`
reports it as an orphan: `# Implements: REQ-READDEPTH-002` in the
docstring of `score_technical_depth`, and
`@pytest.mark.req(["REQ-READDEPTH-002"])` on the tests that pin it.

- [ ] `mahavishnu/ingesters/quality_scorer.py` — rewrite
  `score_technical_depth` and its sub-scores (Phase 2); add the
  extraction-artifact sub-score to `score_readability` and
  re-scale its band edges (Phase 3); re-derive the `overall`
  weights and the four `QualityThresholds` values (Phase 4).
- [ ] `tests/unit/ingesters_tests/test_quality_scorer.py` — one test
  per new sub-score; one test per rubric band, asserting a
  document in that band lands in that band; one test asserting
  the Fowler essay outranks the `argparse` reference on depth.
- [ ] `scripts/measure-annotator-agreement.py` — report the
  metric-vs-label correlation per annotator kind (Phase 1).
- [ ] `data/ml/CORPUS_STATE.md` — replace the misattributed
  readability diagnosis; update the metric figures after each
  phase.
- [ ] `docs/ml/CONTENT_QUALITY_EVAL_RUBRIC.md` — record the
  extraction-artifact band if Phase 3 adds one.

## 7. Validation Matrix

| Tool / command | Expected outcome | Evidence location |
|---|---|---|
| `python scripts/measure-quality-signals.py` | depth correlation ≥ +0.50 on each annotator kind, in separate tables | stdout |
| `python scripts/measure-annotator-agreement.py` | metric-vs-label correlation per annotator kind | stdout |
| `python scripts/eval-content-quality.py` | aggregate agreement above 20/54 (37%) | stdout |
| `pytest tests/unit/ingesters_tests/test_quality_scorer.py` | one passing test per rubric band per dimension | pytest output |
| `crackerjack run -v -f` | 19/19 fast hooks, 0 issues | gate output |
| `git diff --stat data/ml/content-quality-samples.jsonl` | empty — the corpus is the ground truth and is not edited | git output |

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| Phase 1 shows the *metric* is wrong, not the labels | medium | Phase 1 is written to answer the question either way; Phase 3 has a branch for each outcome |
| The new depth sub-scores become keyword detectors that game the labels | high | Grade against a corpus where labels and code disagree in both directions; the Fowler and `argparse` pair is the regression test |
| A human slice of 10–15 documents is too small to settle the question | high | The phase's exit criterion is a stated confidence interval, and the slice is extended until it excludes zero or the dimension is declared unlabelable |
| Re-deriving the weights moves every score on the fleet | medium | Phase 4 is last, after both metrics are re-specified; the drift baseline is re-established at the start of the phase |
| The corpus is edited to make the correlations look better | low | The validation matrix diffs the corpus and requires it to be empty; the corpus is the ground truth |

## 9. Decision Rule

This plan is done when **both** metrics clear their floor against
their own annotator kind (§ Phase 2 and Phase 3 exit criteria) **and**
the overall weighting cites the measurement behind each weight. A
metric that clears its floor on one annotator kind but not the other
is not done — the corpus holds both kinds and the two are not
interchangeable.

If scope must be cut: **Phase 2 ships alone**. Depth is measured
wrong, both annotators agree it is wrong, and the 0.40 weight on it
is the largest single mis-weighting in the scorer. Phase 1 and Phase 3
are a pair and can be cut together without leaving a half-answered
question in the corpus state document.

## References

- `docs/ml/CONTENT_QUALITY_EVAL_RUBRIC.md` — the definitions both
  metrics are re-specified against.
- `docs/ml/CONTENT_QUALITY_DATASET_SPEC.md` — the dataset contract.
- `data/ml/CORPUS_STATE.md` — the corpus's current state and the
  measurement figures this plan cites.
- `docs/plans/2026-11-30-content-quality-relevance-metric.md` — the
  precedent for re-specifying a metric against the rubric.
- `docs/plans/.archive/2026-12-01-technical-precision-metric.md` — the
  precedent for a metric with no prior calibration.
- `docs/decisions/wire-up-contract.md` — the policy the Integration
  Contract blocks implement.
