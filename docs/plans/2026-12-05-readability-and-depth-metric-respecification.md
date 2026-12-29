---
status: complete
role: implementation
kind: plan
date: 2026-12-05
last_reviewed: 2026-12-28
superseded_by:
blocks_on: []
authorization: authorized
topic: content-ingestion
# Incremental declarations: only REQ IDs whose markers have landed are
# declared here. All four are declared now that Phases 1-4 have landed
# (Phase 4 landed 2026-12-28).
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

> **Phase 2 landed (2026-12-24; merge-review follow-ups applied).**
> Phase 2 re-specified `score_technical_depth` as four lexical
> sub-scores and added raw 0.0–1.0 correlation reporting to
> `scripts/measure-quality-signals.py`. Follow-up review fixes
> deduplicated overlapping cue phrases via non-overlapping
> first-match-wins families, made code quality monotonic through
> document-level evidence and C-style block-comment stripping,
> tightened generic cue wording so navigation boilerplate stays below
> the untouched 0.40 skip threshold, and removed duplicate sample
> scoring in the harness.
>
> Measured on the unchanged 54-document corpus: raw depth correlation
> **+0.802 on the human 10** and **+0.728 on the synthetic 44** (mixed
> +0.716), against the pre-Phase-2 +0.187 and +0.220. Bucketed
> correlations are +0.712 human and +0.716 synthetic. On the 1–5
> conversion `round(score * 5)` the Fowler "Technical Debt" essay
> scores 0.813 → **4**, `argparse` 0.536 → **3**, and `Coroutines and Tasks` 0.278 → **1**. `scripts/eval-content-quality.py` reports
> **21/54 (39%)** aggregate agreement (baseline 20/54, 37%) under the
> five-dimension thresholds (27/54 once the measured-dimension
> thresholds landed 2026-12-28; see Phase 3); the
> 66-word boilerplate/navigation fixture scores depth **0.105**, below
> the untouched 0.40 skip threshold.
>
> Changed files: `mahavishnu/ingesters/quality_scorer.py`,
> `scripts/measure-quality-signals.py`,
> `tests/unit/test_quality_scorer.py`,
> `tests/unit/scripts_tests/test_measure_quality_signals.py`, and this
> plan (plus `data/ml/CORPUS_STATE.md` metric figures). Targeted pytest:
> 106 passed. `QualityThresholds` and the `overall` weights were not
> touched. Frontmatter now declares only `REQ-READDEPTH-002`, whose
> `# Implements:` marker and pytest markers landed in Phase 2; the
> remaining IDs stay reserved in §4.5. Phases 1, 3 and 4 remain open.

> **Phase 1 task 2 landed (2026-12-24).**
> `scripts/measure-annotator-agreement.py` now prints the shipped
> scorer's metric-vs-label correlation per annotator kind beside the
> kappa tables. The human readability slice (Phase 1 task 1) is still
> open and needs Les's labels.

> **Phase 3 landed (2026-12-28).** `score_readability` now adds an
> extraction-cleanliness sub-score and stretches the weighted signal
> through corpus-anchored band edges: corpus buckets {1: 2, 2: 2, 3: 3,
> 4: 24, 5: 23} (top bucket 23/54, inside the relaxed one-half cap),
> human readability correlation +0.816, aggregate label agreement
> 25/54 (46%; 5/10 human, 20/44 synthetic), the re-registered floor.
> `REQ-READDEPTH-001` and `REQ-READDEPTH-003` are now declared.

> **Phase 4 landed (2026-12-28).** `overall` is now weighted by each
> component's measured reliability — readability 0.42, depth 0.39,
> completeness 0.19 — replacing the 0.30/0.40/0.30 split. The four
> `QualityThresholds` defaults are re-derived from the corpus
> (overall 0.67, readability 0.26, depth 0.27, completeness 0.28), and
> the eval harness's predicted label uses the same weighting: aggregate
> agreement **35/54 (65%)** (6/10 human, 29/44 synthetic), above the
> corrected-rule baseline of 27/54. `REQ-READDEPTH-004` is now declared.

> **Phase 1 closed (2026-12-28).** Task 3's condition is met on the ten
> human-labelled corpus documents after Phase 3: raw readability
> correlation +0.816, 95% CI [0.383, 0.955] — the interval excludes
> zero. The operator decided no new labels are needed (a model
> "guesstimate" of Les's ratings would not be human ground truth); the
> machine readability slices remain machine-annotator measurements. All
> four phases are landed and the plan is `complete`.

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
   depth ≥ 4 and the `argparse` API reference at depth ≤ 3. Before
   Phase 2 it did the opposite: 1 and 4 (Phase 2 landed 2026-12-24).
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

Figures in §4.1–§4.3 are the pre-Phase-2 baseline, reproducible from
`data/ml/content-quality-samples.jsonl` with
`scripts/measure-quality-signals.py` and
`scripts/measure-annotator-agreement.py`. The correlations are Pearson
between the metric's raw 0–1 score and the annotator's 1–5 label. The
Phase 2 progress note records the re-measured figures.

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

The mechanism was visible in the pre-Phase-2 code.
`score_technical_depth` weighted `_score_code_examples` (0.30) and
`_score_api_coverage` (0.30) — 60% of the score was "the document has
code blocks" and "the document contains `word(`". Eighteen of the
corpus's 54 documents scored 0.0 on the first of those.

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

### 4.5 Requirements

The frontmatter declares requirements incrementally, one phase at a
time, following the precedent in
`docs/plans/2026-11-21-merge-review-convergence.md` §4.8. A requirement
ID enters the frontmatter only in the change that adds its code marker,
so an unimplemented phase never orphans an ID. The full reserved set
stays visible here for the phases still open.

| ID | Title | Phase | Frontmatter now |
|---|---|---|---|
| `REQ-READDEPTH-001` | Readability is measured against labels that track readability | 1 (and 3) | **Declared** |
| `REQ-READDEPTH-002` | Technical depth measures the rubric's depth, not a document's tutorial shape | 2 | **Declared** |
| `REQ-READDEPTH-003` | The two metrics are re-calibrated against the labelled corpus | 3/4 | **Declared** |
| `REQ-READDEPTH-004` | The overall weighting reflects each metric's measured reliability | 4 | **Declared** |

Phase 2 declares and stamps `REQ-READDEPTH-002`. Phase 3 (landed
2026-12-28) declares and stamps `REQ-READDEPTH-001` and
`REQ-READDEPTH-003`. Phase 4 (landed 2026-12-28) declares and stamps
`REQ-READDEPTH-004`.

## 5. Implementation Phases

### Phase 1: A human readability slice (decides the readability question)

**Goal:** determine whether `score_readability` tracks human
readability, before any readability code is written.

**Tasks:**

- [x] Label 10 further documents for readability only, with the
  rubric's five bands and a note per document, following the
  precedent in `docs/ml/CONTENT_QUALITY_EVAL_RUBRIC.md`
  §Dimension: Readability. Landed 2026-12-24 by an independent machine
  annotator (`synthetic:linden-keel`), not a human, stored in
  `data/ml/content-quality-readability-labels.jsonl` rather than
  `content-quality-verification-labels.jsonl` so the 15-row verification
  pass keeps its quoted kappas. Ten documents across the pool's
  readability bands; kappa against the corpus's readability labels 0.688
  (8/10 exact, 9/10 within 1).

- [x] Extend `scripts/measure-annotator-agreement.py` so it reports
  the metric-vs-label correlation per annotator kind alongside the
  kappa, rather than leaving the two figures in different tools.
  Landed 2026-12-24: the script prints the shipped scorer's raw
  correlation per annotator kind under the kappa tables (human:
  readability 0.626, depth 0.802, completeness 0.332, relevance 0.789;
  synthetic: readability -0.085, depth 0.728, completeness 0.406,
  relevance 0.492), with tests in
  `tests/unit/scripts_tests/test_measure_annotator_agreement.py`.

- [x] Re-measure `score_readability`'s raw correlation against the
  human slice. Extend the slice until the 95% CI on the
  correlation excludes zero, or until the agreement figure says
  the dimension is not labelable — whichever comes first.
  Measured 2026-12-24: machine slice +0.113 (95% CI [−0.556, 0.694],
  n=10), human ten +0.626 [−0.006, 0.901], synthetic forty-four −0.085
  [−0.373, 0.217]. Every interval includes zero and the new slice's
  kappa is above 0.6, so neither branch has fired: the slice still
  needs extending.

  Progress 2026-12-27: operator approved a history-based best-guess
  extension; the slice is now 45 documents (35 copied from corpus/sample
  or verification history, annotated `synthetic:history-best-guess`; 10
  from `synthetic:linden-keel`). Against `score_readability`: history group
  −0.279 (95% CI [−0.560, 0.060], n=35); linden-keel +0.113 \[−0.556,
  0.694\]; corpus agreement 42/44 exact, kappa 0.923. The history labels
  are not independent, and every interval still includes zero, so this
  task stays open pending independent labels or a larger pool.

  Closed 2026-12-28 (operator decision, "do 1"): after Phase 3
  re-specified `score_readability`, the human-ten correlation is
  **+0.816 (95% CI [0.383, 0.955])** — the interval excludes zero, so
  the first branch has fired on the ten human-labelled documents
  already in the corpus (annotator `human`). No further labels were
  taken: a model "Les guesstimate" would not be human ground truth.
  The machine readability slices (linden-keel +0.256 [−0.446, 0.763],
  history best-guess −0.054 [−0.381, 0.284]) stay recorded as
  machine-annotator measurements, not human evidence.

- [x] Record the finding in `data/ml/CORPUS_STATE.md` (§The readability
  slice), replacing the current misattribution.

**Exit criteria:** the sign and rough size of the metric's
correlation against human readability labels is known with a stated
confidence, and Phase 3's premise is written down either way.

**Phase 3's premise (2026-12-24):** readability labels are labelable
(kappa 0.688 on the new slice), and `score_readability` does not track
them at ≥ +0.6 with confidence on any slice (human +0.626 \[−0.006,
0.901\], machine slice +0.113 [−0.556, 0.694], synthetic −0.085
[−0.373, 0.217]). Phase 3 should re-specify the sub-scores, not only
re-scale the band, and the slice needs extending before the sign counts
as known.

#### Integration Contract

- **Triggered from**: `python scripts/measure-annotator-agreement.py`
  and the labelling worksheet produced by
  `python scripts/harvest-quality-candidates.py --from-file`.
- **Returns to / updates**: `data/ml/content-quality-readability-labels.jsonl`
  (the readability slice) and `data/ml/content-quality-verification-labels.jsonl`
  (the verification pass), `data/ml/CORPUS_STATE.md` (§The readability
  slice and §The gap to close).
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

- [x] Replace `_score_code_examples` and `_score_api_coverage` — the
  two sub-scores that together carried 60% of the weight — with four
  lexical sub-scores derived from the rubric's depth criteria:

  1. **Reasoning (weight 0.30)**: cues such as "because", "so that",
     "the reason", "which is why", "therefore", "since", and
     "means that".
  2. **Trade-offs and comparisons (weight 0.25)**: cues such as
     "rather than", "instead of", "downside", "compared to",
     "trade-off", "on the other hand", "unlike", and "alternative".
  3. **Consequences and limitations (weight 0.25)**: consequence cues
     ("leads to", "results in", "consequence", "causes",
     "latency", "overhead") and limit cues ("unless", "except",
     "caveat", "edge case", "limitation", "only if", "failure",
     "constraint", "does not work", "cannot be").
  4. **Explanatory substance (weight 0.20)**: prose-to-code word
     ratio (0.40 of the sub-score), prose breadth saturating at
     1,000 words (0.40), and code quality in fenced blocks (0.20).
     Code quality floors at neutral 0.5 for prose-only or bare-code
     documents and adds up to 0.5 for document-level evidence: any
     block with handling constructs (try/except/raise/assert/guard/
     check) adds 0.25 and any block with comments/docstrings adds
     0.25, so appending a bare block remains monotonic. Handling
     detection strips docstrings and C-style `/* ... */`, hash, and
     slash comments first, so one comment counts only as a comment.

  Each cue sub-score counts distinct matched cue families in
  non-overlapping spans; three distinct phrases fill the component.
  Repeated or overlapping phrases therefore cannot saturate it.

- [x] Deduplicate overlapping cue patterns with longest-first
  first-match-wins span claiming, so "which is why", "the downside",
  and "which means that" count once per family and repeated phrases
  cannot saturate the component. Add regression tests for these.

- [x] Tighten generic cue wording so standalone impact, performance,
  costs, risks, benefits, however, does not, cannot, and at least do
  not score; keep specific phrases such as "does not work" and
  "cannot be". Add a boilerplate/navigation regression test asserting
  depth below the untouched 0.40 skip threshold.

- [x] Add the prose-to-code balance and monotonic code-quality signals
  folded into the explanatory-substance sub-score, so a document that
  is mostly listing does not read as deep, a bare code block never
  lowers the sub-score, and one comment (including `/* ... */` block
  comments) cannot satisfy both handling and comment evidence.

- [x] Keep the metric lexical and deterministic; no model calls, no
  network, no new dependency.

- [x] Update `score_technical_depth`'s docstring to state what it
  counts, and keep the four-sub-score structure so the change
  stays reviewable. The docstring stamps
  `# Implements: REQ-READDEPTH-002`.

- [x] Extend `scripts/measure-quality-signals.py` to report raw
  0.0–1.0 Pearson correlation per annotator kind (human n=10,
  synthetic n=44) alongside the existing bucketed 1–5 report, so the
  raw +0.50 floor is measurable. Preserve existing bucketed behavior,
  remove the dead `metrics` variable, score each sample once, and add
  coverage in `tests/unit/scripts_tests/test_measure_quality_signals.py`.

- [x] Update `tests/unit/test_quality_scorer.py`: replace the removed
  `TestCodeExamples`, `TestApiCoverage`, `TestEdgeCases` and
  `TestArchitecture` branches with tests for the four new sub-scores;
  keep `test_empty_content` and `test_plain_text_no_code`; add
  cue-deduplication, monotonic code-quality, boilerplate-threshold,
  and corpus boundary tests; stamp the depth tests
  `@pytest.mark.req(["REQ-READDEPTH-002"])`.

**Exit criteria:** on the 54-document corpus, the metric's raw
0.0–1.0 correlation against the depth labels clears **+0.50** for the
synthetic 44 and for the human 10 separately; on the 1–5 conversion
`to_five(value) = round(value * 5)` used by the evaluation scripts, the
Fowler "Technical Debt" essay scores depth ≥ 4 and `argparse` and
`Coroutines and Tasks` score ≤ 3. If the human target proves
unattainable, stop and report the measurements rather than fudging or
overfitting; the corpus and its labels are not edited.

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
- **Demonstrable by**: `uv run python scripts/measure-quality-signals.py`
  reports raw 0.0–1.0 depth correlations of at least +0.50 on the
  synthetic 44 and at least +0.50 on the human 10, in separate tables
  alongside the preserved bucketed report.
- **Rollback signal**: the aggregate agreement figure
  (`uv run python scripts/eval-content-quality.py`) falls below the
  pre-Phase-2 baseline of 20/54 (37%) — the new metric is worse
  overall than the old one and the change is reverted.
- **Observability added**: none new; the drift statistics already
  carry `technical_depth` and will show the recalibration as a step
  change, which is the intended signal.
- **Fulfils**: REQ-READDEPTH-002

### Phase 3: Re-specify `score_readability` (gated on Phase 1)

> **Attempted 2026-12-24 — rollback signal fired, not landed.** A
> re-specified `score_readability` (extraction-artifact sub-score plus
> corpus-anchored band edges and weights) was implemented, tested (109
> passed) and measured. It met the spread gate and the correlation
> gate — corpus buckets {1:1, 2:2, 3:21, 4:21, 5:9} (bucket 5 = 17%),
> human readability correlation +0.610 (≥ +0.6) — but the evaluation
> harness's aggregate agreement fell from 21/54 to **15/54**, below the
> 20/54 rollback floor. The harness labels a sample by the equal mean
> of the four measured buckets; the lower readability buckets push six
> samples below their label band, and six samples need readability
> bucket 5 to keep their label while the spread gate allows only 18
> documents in bucket 5. Reverted per the rollback signal, so Phase 3
> stays open pending a decision on the floor or on Phase 4's threshold
> re-derivation.
>
> **Decision taken (2026-12-28, operator): fix the harness labels first.**
> The 20/54 floor was the pre-Phase-2 baseline measured under the
> five-dimension thresholds (4.0/3.0) and compared against the mean of
> the four dimensions the scorer measures; accuracy has no producer and
> its corpus labels average 4.52, so the comparison was about 0.9 too
> high. `scripts/eval-content-quality.py` now compares the
> four-dimension mean against thresholds derived from the corpus's own
> four-dimension label bands (good 3.75, acceptable 2.625; 52/54 human
> labels reproduced). Under the corrected rule the shipped scorer's
> aggregate agreement is 27/54 (50%): 6/10 human, 21/44 synthetic. The
> rollback floor for the Phase 3 re-attempt is pre-registered at that
> measured baseline, 27/54.
>
> **Decision taken (2026-12-28, operator): relax the spread gate and
> re-register the floor.** Under the corrected rule no rubric-grounded
> re-specification could meet both the one-third spread cap (18/54 in
> bucket 5) and the 27/54 agreement floor: the ceiling for a
> re-specified ordering under that cap was 25-26/54. The operator
> relaxed the top-bucket cap to one half (27/54), then accepted a
> lowered floor when the floor still could not be kept ("we'll go with
> 1 - your recommendation").
>
> **Landed 2026-12-28.** `score_readability` weights five sub-scores:
> extraction cleanliness 0.25 (boilerplate, HTML/CSS residue, repeated
> headings, bare-link weight 0.3, zero at 2.0 weighted hits per 100
> words), sentence length 0.20, paragraph structure 0.20, jargon 0.20,
> formatting 0.15, then stretches the weighted signal through
> corpus-anchored band edges (raw 2nd percentile 0.655533 → 0.20 floor;
> 92nd percentile 0.992941 → 1.0). Measured on the 54-sample corpus:
> buckets {1: 2, 2: 2, 3: 3, 4: 24, 5: 23} (top bucket 23/54, 43%,
> inside the relaxed one-half cap), human readability correlation
> +0.816, aggregate label agreement **25/54 (46%)** (5/10 human, 20/44
> synthetic). The floor is re-registered at that measured result; the
> 27/54 figure remains the pre-Phase-3 agreement and the two-sample
> drop is the documented cost of spreading the buckets under the
> harness's equal-mean rule.

**Goal:** make the metric measure the rubric's readability.

**Tasks:**

- [x] Confirm Phase 1's finding. If the metric tracks human labels
  at or above +0.6, this phase re-scales the operating band only.
  If it does not, this phase re-specifies the sub-scores as well.
  Landed 2026-12-28: the metric re-scales the band and adds an
  extraction-cleanliness sub-score (Phase 1's intervals still include
  zero, so the sub-scores were re-specified as well).
- [x] Add the extraction-artifact sub-score the metric does not have:
  HTML and CSS residue (`class="`, `style="`, `px;`, `rgba(`),
  boilerplate lexicon density ("accept cookies", "privacy
  policy", "sign in", "skip to content", "all rights reserved"),
  bare-link density, and repeated headings.
- [x] Re-scale the sentence-length, paragraph and jargon sub-scores so
  the metric's operating band spans the 1–5 scale instead of
  crowding 4 and 5. The band edges are stated as constants with
  the corpus measurement that justifies each one, in the same
  style as `ASSERTIONS_PER_FULL_SCORE`.
- [x] Add an extraction-artifact dimension to the rubric's own
  documentation if the band descriptions need it. The rubric's
  readability bands already name extraction artifacts (bands 1, 2
  and 5), so no text change was needed.

**Exit criteria:** no more than one half of the corpus sits in the
top bucket of any one dimension (relaxed from one third by the
operator on 2026-12-28: a one-third cap could not coexist with the
agreement floor, and the pre-Phase-3 ordering's ceiling under it was
25-26/54); the metric's correlation against human readability labels
is at least +0.6 on the Phase 1 slice.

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
  bucket holding more than half the documents (relaxed 2026-12-28).
- **Rollback signal**: the aggregate agreement figure falls below the
  re-registered floor of 25/54 (46%), or the readability correlation
  against the human slice falls below +0.6.
- **Observability added**: none new — the drift statistics already
  carry `readability`.
- **Fulfils**: REQ-READDEPTH-001, REQ-READDEPTH-003

### Phase 4: Re-derive the overall weights and the flag thresholds

**Goal:** stop weighting the overall score hardest on the metric that
measures least like its name.

**Tasks:**

- [x] Re-measure all four produced dimensions against their own
  annotator kind after Phases 2 and 3.
- [x] Derive the `overall` weights from those measurements, and state
  the derivation in the code comment beside them — as the
  relevance metric's `ASSERTIONS_PER_FULL_SCORE` anchor states
  its own.
- [x] Re-derive `QualityThresholds`' four values against the corpus,
  and record which corpus measurements justify each.
- [x] Re-run `scripts/eval-content-quality.py` and update
  `data/ml/CORPUS_STATE.md` §What the metrics currently score
  against it with the new figures.

**Landed 2026-12-28.** The four reliability measurements are
readability +0.816 on the human slice (the synthetic readability labels
do not track the metric: +0.198), depth +0.802 human / +0.728 synthetic
(mean 0.765), completeness +0.332 human / +0.406 synthetic (mean
0.369). Each `overall` weight is its reliability divided by their sum
(1.950): readability 0.42, depth 0.39, completeness 0.19.
`QualityThresholds` defaults are the best-agreement corpus cuts
(overall 0.67, readability 0.26, depth 0.27, completeness 0.28; the
class docstring records each interval and agreement count), and the
score's suggestion triggers read those thresholds rather than their own
copies. The eval harness weights its predicted aggregate like `overall`,
so agreement is 35/54 (65%: 6/10 human, 29/44 synthetic), above the
27/54 corrected-rule baseline. Corpus overall mean 0.644 → 0.666
(variance 0.0341 → 0.0330), inside the 0.10 drift bound.

**Exit criteria:** every weight and threshold cites the corpus
measurement that produced it, and the aggregate agreement figure is
higher than the corrected-rule baseline of 27/54 (50%).

#### Integration Contract

- **Triggered from**: `ContentQualityScorer.score()` and
  `QualityThresholds.should_flag()` in
  `mahavishnu/ingesters/quality_scorer.py`.
- **Returns to / updates**: `EvaluationReport.score`,
  `EvaluationReport.issues`, `EvaluationReport.suggestions`, and the
  `overall` field of the scorer's history record — consumed by
  `ContentQualityScorer.check_drift()`.
- **Demonstrable by**: `python scripts/eval-content-quality.py`
  reports an aggregate agreement figure above the corrected-rule
  baseline of 27/54 (50%).
- **Rollback signal**: `check_drift()` reports a mean drop greater
  than 0.10 against the baseline established at the start of this
  phase — the re-derived weights moved the corpus mean too far.
- **Observability added**: none new; the drift statistics carry
  `overall`, `readability`, `technical_depth` and `completeness`.
- **Fulfils**: REQ-READDEPTH-004

## 6. Required Code Changes

Each requirement ID declared in this plan's frontmatter must be
stamped where it is implemented, or `scripts/audit_requirements.py`
reports it as an orphan. Phase 2 declares and stamps
`REQ-READDEPTH-002` only (`# Implements: REQ-READDEPTH-002` in the
docstring of `score_technical_depth` and
`@pytest.mark.req(["REQ-READDEPTH-002"])` on its tests). The remaining
IDs stay reserved in §4.5 until their phases add their markers.

- [x] `mahavishnu/ingesters/quality_scorer.py` — Phase 2: rewrite
  `score_technical_depth` and its four lexical sub-scores, update the
  metric description and depth suggestion, and leave
  `QualityThresholds` and the `overall` weights untouched.
- [x] `mahavishnu/ingesters/quality_scorer.py` — Phase 3 (landed
  2026-12-28): added the extraction-cleanliness sub-score to
  `score_readability` and the corpus-anchored band edges. Phase 4
  (landed 2026-12-28): derived the `overall` weights from measured
  reliability (0.42/0.39/0.19), re-derived the four `QualityThresholds`
  defaults from the corpus (0.67/0.26/0.27/0.28), and pointed the
  suggestion triggers at those thresholds.
- [x] `scripts/eval-content-quality.py` — Phase 4: weight the predicted
  aggregate as `overall` does (`OVERALL_WEIGHTS`; relevance reported but
  not weighted) and update the threshold comment; agreement moves from
  25/54 to 35/54.
- [x] `tests/unit/scripts_tests/test_eval_content_quality.py` — Phase 4:
  coverage for the weighted aggregate, unweighted relevance, and the
  harness weights mirroring the scorer's.
- [x] `tests/unit/test_quality_scorer.py` — replace the removed
  `TestCodeExamples`, `TestApiCoverage`, `TestEdgeCases` and
  `TestArchitecture` branches with one test per new depth sub-score;
  keep `test_empty_content` and `test_plain_text_no_code`; add
  cue-deduplication, monotonic multi-block code-quality,
  comment/handling separation including C block comments,
  boilerplate-threshold, and boundary tests asserting the
  Fowler essay scores ≥ 4, argparse and Coroutines score ≤ 3 on
  `round(score * 5)`, and Fowler outranks argparse.
- [x] `scripts/measure-quality-signals.py` — Phase 2: add raw
  0.0–1.0 Pearson correlation per annotator kind alongside the
  existing bucketed report, preserving the bucketed output; remove
  the dead `metrics` variable and duplicate per-sample scoring.
- [x] `tests/unit/scripts_tests/test_measure_quality_signals.py` —
  add coverage for raw scores, raw correlation per annotator kind,
  and the preserved bucket conversion.
- [ ] `scripts/measure-annotator-agreement.py` — report the
  metric-vs-label correlation per annotator kind (Phase 1).
- [x] `data/ml/CORPUS_STATE.md` — Phase 2: update the depth metric
  figures and repair the stale depth diagnosis; the Phase 1
  readability replacement remains open. Phase 4 (2026-12-28): updated
  the agreement, weights, threshold and drift figures.
- [x] `docs/ml/CONTENT_QUALITY_EVAL_RUBRIC.md` — the readability
  band descriptions already name extraction artifacts; no text
  change was needed.

## 7. Validation Matrix

| Tool / command | Expected outcome | Evidence location |
|---|---|---|
| `uv run python scripts/measure-quality-signals.py` | raw 0.0–1.0 depth correlation ≥ +0.50 on human (n=10) and synthetic (n=44) separately, alongside the preserved bucketed report | stdout |
| `uv run pytest tests/unit/test_quality_scorer.py tests/unit/scripts_tests/test_measure_quality_signals.py` | new sub-score, boundary-band, Fowler>argparse, and raw-correlation tests pass | pytest output |
| `uv run python scripts/eval-content-quality.py` | aggregate agreement ≥ 25/54 (46%) re-registered Phase 3 floor (was 27/54 before Phase 3) | stdout |
| `uv run python scripts/measure-annotator-agreement.py` | metric-vs-label correlation per annotator kind (Phase 1) | stdout |
| `crackerjack run -v -f` | 19/19 fast hooks, 0 issues | gate output |
| `uv run python scripts/audit_requirements.py --json` | zero new orphans and phantoms | JSON output |
| `uv run python scripts/audit_contract_requirements.py` | 0 findings | stdout |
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
interchangeable. Phase 1 fixes which kind is each metric's own:
readability's own kind is the human slice (the synthetic readability
labels do not track the dimension, +0.198, nor even word count), where
it clears +0.6 at +0.816 [0.383, 0.955]; depth clears +0.50 on both
kinds (+0.802 human, +0.728 synthetic). The weighting evidence is in
Phase 4 and the code comment beside the constants. All four phases are
landed (2026-12-28).

If scope must be cut: **Phase 2 ships alone**. Depth was measured
wrong, both annotators agreed it was wrong, and the 0.40 weight on it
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
