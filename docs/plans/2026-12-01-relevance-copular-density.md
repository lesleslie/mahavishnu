---
status: complete
role: implementation
date: 2026-12-01
last_reviewed: 2026-12-18
superseded_by:
blocks_on: []
topic: content-quality
requirements:
  - id: REQ-RELEVANCE-001
    title: "The relevance metric measures assertion density on a scale that spans real documents"
  - id: REQ-RELEVANCE-002
    title: "The relevance metric's calibration is measured against the labelled corpus"
  - id: REQ-RELEVANCE-003
    title: "The labelled corpus loads as JSONL and can be grown"
---

# Relevance Measures Assertions, Not Glossary Phrasing

**Goal:** The relevance metric returns a number that means something on
a real document, and the number is measured rather than asserted.

**Success signal:** a labelled reference document scores high and a
labelled navigation or marketing page scores low, on the corpus the
repo already ships.

## 1. Outcome

`score_relevance` returns a 0.0–1.0 score that spans the range real
documents occupy. Today it returns 0.06–0.08 for a good document and
0.00 for everything else, so the report reads "0.10 — poorly relevant"
for the official Python documentation.

## 2. Goals

1. The score spreads across the corpus instead of collapsing to a
   constant.
2. The score's correlation with the human labels is measured, and the
   measurement is reproducible from a committed tool.
3. The labelled corpus loads as JSONL and can be grown.

## 3. Non-Goals

1. **Weighting RELEVANCE into `overall`.** The weights and the 0.70
   flag threshold are calibrated against the corpus; re-weighting
   without re-running that evaluation moves every score on no
   evidence. The metric is reported, and it produces a suggestion.
2. **Truth verification.** That is the ACCURACY metric's job, and it
   is not lexical.
3. **A learned scorer.** The corpus is nine usable samples with one
   annotator. Training on it would fit noise.

## 4. Current Findings

### 4.1 The metric collapses on real documents

Measured on the nine usable samples of
`data/ml/content-quality-samples.jsonl` (2026-12-01):

| signal | correlation with the human labels | distinct values |
|---|---|---|
| shipped definitional density | 0.625 | 4 |
| **copular assertion density** | **0.786** | **7** |
| proper-noun density | -0.568 | 9 |
| identifier density | 0.439 | 7 |
| polarity | -0.426 | 9 |
| marketing-word density | -0.396 | 3 |
| technical depth (the existing metric) | 0.338 | 9 |

The shipped signal takes two values across the whole corpus: 0.00 for
six samples and 0.06–0.08 for three. **No monotone rescale can add
discrimination to a two-valued signal** — a rescale changes the scale,
not the shape. So the count itself has to change.

### 4.2 Why the count was two-valued

The shipped detector counts a definition only when a noun is followed
by one of six verbs (`is`, `are`, `means`, `refers`, `denotes`,
`describes`) and then a determiner and a noun or adjective. That is
*glossary phrasing*. Real reference prose asserts things about its
nouns far more often with other verbs — "the cache stores entries",
"the worker returns a result" — and almost never with the six.

Measured per sample, copular assertions per 100 words against the human
label:

| label | shipped (glossary verbs) | unrestricted copulas |
|---|---|---|
| 5 | 0.301, 0.394, 0.000, 0.310 | 0.602, 0.787, 0.752, 0.929 |
| 4 | 0.000, 0.000, 0.000 | 0.000, 0.851, 0.495 |
| 3 | 0.000 | 0.000 |
| 2 | 0.000 | 0.000 |

The unrestricted form separates the two lowest-labelled documents from
the rest, and it is continuous where the glossary form was binary.

### 4.3 It is not the technical-depth metric wearing another name

Correlation between the new signal and the existing
`score_technical_depth` is **0.165** — the two measure different
things, so RELEVANCE stays a distinct signal.

### 4.4 The corpus is damaged and thin

- `data/ml/content-quality-samples.jsonl` has ten lines; **line 10 is
  corrupt** — double-encoded mojibake with NUL bytes — so the file does
  not parse as JSONL. Nine lines load.
- The accuracy labels span only {3, 4, 5}. The rubric's hard accuracy
  cell ("outdated tutorials, wrong code") is unrepresented.
- Nine samples with one annotator is a fifth of the spec's own v0.1
  target of 40–50.

### 4.5 A correction to an earlier measurement

An earlier measurement reported "specificity density" as the
best-correlating candidate at r = 0.668. That figure was wrong: the
pattern carried `re.IGNORECASE`, so the CamelCase alternative matched
ordinary words like "the" and every candidate scored ~90 per 100
words. Corrected, specificity is r = 0.439. The copular figure of
0.786 above is measured with case-sensitive identifier patterns.

## 4.5 Requirements

- **REQ-RELEVANCE-001** — the relevance metric measures assertion
  density on a scale that spans real documents.
- **REQ-RELEVANCE-002** — the metric's calibration is measured against
  the labelled corpus by a committed tool.
- **REQ-RELEVANCE-003** — the labelled corpus loads as JSONL and can be
  grown.

## 5. Implementation Phases

### Phase 1: The metric measures assertions

**Goal:** `score_relevance` counts copular assertions and expresses
their density against a stated anchor.

**Tasks:**

1. Write the failing tests: a labelled reference document scores
   materially above zero; a navigation page scores near zero; the score
   stays within 0.0–1.0.
2. Replace the glossary-verb detector with a copular-assertion
   detector: a noun, any verb, a determiner or pronoun, and a noun or
   adjective.
3. Express the density against a stated anchor and keep the negativity
   term.
4. Document the anchor and why the glossary-verb restriction was
   wrong.

**Exit criteria:** the new tests fail against the current code with
the expected assertion, then pass; the score is monotone in assertion
density.

#### Integration Contract ← REQUIRED for every deliverable in this phase

- **Triggered from**: `ContentQualityScorer.score`
  (`mahavishnu/ingesters/quality_scorer.py`), which the ingestion
  pipeline and the evaluation harness both call.
- **Returns to / updates**: the `relevance` entry of
  `EvaluationReport.metrics`, and the low-relevance suggestion in
  `EvaluationReport.suggestions`.
- **Demonstrable by**:
  `pytest tests/unit/test_quality_scorer_relevance.py`
- **Rollback signal**: the relevance suggestion firing on documents the
  corpus labels as relevant — visible in the suggestion list of a
  scored report; revert on any occurrence.
- **Observability added**: the `relevance` metric score in the report,
  read by `scripts/eval-content-quality.py`.
- **Fulfils**: REQ-RELEVANCE-001

### Phase 2: The calibration is reproducible

**Goal:** the correlation figures in §4.1 can be re-derived from the
repository rather than quoted from a session.

**Tasks:**

1. Add a tool that scores the corpus, prints the per-dimension
   correlation against the human labels, and names the samples it
   could not load.
2. Have it report the agreement of the aggregate label, which is what
   the harness already prints.

**Exit criteria:** the tool runs, reports the shipped metric's
correlation, and the number matches this plan's table.

#### Integration Contract ← REQUIRED for every deliverable in this phase

- **Triggered from**: `python scripts/measure-quality-signals.py`.
- **Returns to / updates**: stdout — a report, no persisted state.
- **Demonstrable by**: the tool's output showing the shipped metric's
  correlation against the human labels.
- **Rollback signal**: the tool's correlation falling below the figure
  recorded in this plan.
- **Observability added**: none; a diagnostic, labelled as such.
- **Fulfils**: REQ-RELEVANCE-002

### Phase 3: The corpus loads and can grow

**Goal:** the labelled corpus is loadable and the growth path is
recorded.

**Tasks:**

1. Repair the corrupt tenth line.
2. Record the corpus's state — usable samples, label distribution,
   the annotator — so a reader knows what the calibration rests on.
3. Note the path for adding samples, and that new labels need a human
   annotator.

**Exit criteria:** every line of the corpus parses; the state document
states the sample count and the label distribution.

#### Integration Contract ← REQUIRED for every deliverable in this phase

- **Triggered from**: any loader of
  `data/ml/content-quality-samples.jsonl`, including
  `scripts/eval-content-quality.py` and
  `scripts/measure-quality-signals.py`.
- **Returns to / updates**: `data/ml/content-quality-samples.jsonl` and
  `data/ml/CORPUS_STATE.md`.
- **Demonstrable by**: `python scripts/measure-quality-signals.py`
  reporting nine samples loaded and zero skipped.
- **Rollback signal**: the loader reporting a skipped line — the tool
  names every line it could not parse.
- **Observability added**: the tool's count of loaded and skipped
  lines.
- **Fulfils**: REQ-RELEVANCE-003

## 6. Required Code Changes

- [x] `mahavishnu/ingesters/quality_scorer.py` — assertion-density detector; stated anchor; `score_relevance` added to `__all__`
- [x] `tests/unit/test_quality_scorer_relevance.py` — new tests
- [x] `scripts/measure-quality-signals.py` — the calibration tool
- [x] `scripts/eval-content-quality.py` — the harness reads the shipped metric (see `docs/plans/2026-12-01-evaluation-harness-real-metrics.md`)
- [x] `data/ml/content-quality-samples.jsonl` — the repaired corpus
- [x] `data/ml/CORPUS_STATE.md` — what the calibration rests on
- [x] `docs/ml/CONTENT_QUALITY_EVAL_RUBRIC.md` — the stale "Relationship to existing code" table
- [x] `.gitignore` — the corpus is re-included

### 6.4 The corpus was never tracked

The corpus lived under `data/`, which the fleet-shared gitignore
excludes wholesale — so `git ls-files data/` returned nothing. The
labelled ground truth every calibration claim rests on was present on
one machine and would not survive a clone, while the dataset spec says
outright that "JSONL files ≤ 1 MB are tracked in git
(human-reviewable)".

`.gitignore` now re-includes `data/ml/` with the same idiom
crackerjack and session-buddy use for their tracked `data/`
subpackages: `!data/` so git descends into the directory, `data/*` to
re-exclude every runtime artefact the fleet rule covered, and
`!data/ml/` for the corpus itself. Verified with `git check-ignore`:
`data/ml/content-quality-samples.jsonl` and `data/ml/CORPUS_STATE.md`
are trackable; `data/health.db`, `data/learning.db`,
`data/metrics/`, `data/warm/` and `data/cold/` remain ignored.

### 6.1 A deviation from the plan's own wording, and why

This plan was written to say "rescale the definitional density". The
measurement in §4.1 showed that a rescale alone cannot work: the
shipped signal takes two values across the corpus, and a monotone
rescale of a two-valued signal is still two-valued. So the *count* had
to change as well as the scale — from "a noun followed by one of six
glossary verbs" to "a noun followed by any verb". The concept is
unchanged (how often the text says something about a noun); the
restriction was the thing that made it useless.

### 6.2 What the tool reports

`scripts/measure-quality-signals.py` on the repaired corpus:

| dimension | correlation |
|---|---|
| relevance | 0.798 |
| completeness | 0.442 |
| readability | 0.440 |
| depth | 0.153 |

RELEVANCE is now the metric that measures what it claims to measure.
The other three are close to uncorrelated at this corpus size. That is
a finding this plan does not act on — fixing three more metrics is a
separate piece of work — but it is recorded here and in
`data/ml/CORPUS_STATE.md` so it is not rediscovered from scratch.

### 6.3 The tenth sample was repaired, not discarded

The tenth line of the corpus is a *deliberately* corrupted export —
its `source` is `corrupted-export.txt` and its tags are `corrupted`,
`encoding-error` — but its `content` held raw control bytes, so the
line was not valid JSON and every loader skipped it. The content is
byte-identical to what was there; only its JSON encoding changed. It
now loads, and it is the corpus's only score-1 sample for accuracy,
which is the band the rubric's "Poor" cell describes.

## 7. Validation Matrix

| Tool / command | Expected outcome | Evidence location |
|---|---|---|
| `pytest tests/unit/test_quality_scorer_relevance.py tests/unit/test_quality_scorer.py` | all pass | test output |
| `python scripts/measure-quality-signals.py` | correlation within 0.05 of the plan's figure | tool output |
| `pytest tests/unit` | no new failures | test output |
| `crackerjack run -v -f` | 18/18 hooks, 0 issues | gate output |

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| The anchor is fitted to nine samples | Certain | The anchor is a stated convention, not a fitted constant, and the tool re-derives the correlation as the corpus grows |
| The suggestion fires on legitimate reference prose | Medium | The measurement shows the false-fire rate falling from four samples in nine to one; the tool reports it |
| The corpus stays too small to calibrate | High | Phase 3 records the gap and the path for closing it; the metric stays reported and unwritten into `overall` |

## 9. Decision Rule

Done when: a labelled reference document scores materially above zero
and a labelled low-relevance document scores near zero; the
calibration is reproducible from a committed tool; the corpus loads.
Not done when the metric is tuned to fit the nine samples it is
measured against — the corpus has to grow for that to be meaningful.
