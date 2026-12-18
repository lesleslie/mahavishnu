---
status: complete
role: implementation
date: 2026-12-01
last_reviewed: 2026-12-18
superseded_by:
blocks_on: []
topic: content-quality
requirements:
  - id: REQ-TECHNICAL-001
    title: "The technical precision metric measures the share of a document's code blocks that parse"
  - id: REQ-TECHNICAL-002
    title: "Only code that declares its language is measured"
  - id: REQ-TECHNICAL-003
    title: "The metric is reported only when it is measurable, and never weighted into the overall score"
  - id: REQ-TECHNICAL-004
    title: "Nothing is published under the accuracy name"
---

# Technical Precision — The Mechanical Half Of Accuracy

**Goal:** The scorer measures whether the code a document carries
actually works, and says so under a name that does not overclaim.

**Success signal:** a document with a code sample that does not parse
scores lower on technical precision than one whose code parses.

## 1. Outcome

`ContentQualityScorer` publishes a `technical_precision` metric when the
document carries code that can be parsed. `QualityMetric.ACCURACY`
stays unimplemented, because whether a claim is factually right is not
something a lexical scorer can establish.

## 2. Goals

1. A code block that does not parse is detected, and the document's
   technical precision falls.
2. Nothing is measured that cannot be measured correctly.
3. The report never presents a lexical score as a truth score.

## 3. Non-Goals

1. **Truth verification.** Whether a document's prose is factually
   right needs a fact-checking service or a human judgement.
2. **Best-practice and anti-pattern detection.** The rubric's accuracy
   criteria mention them, and the fleet has the tools for them — ruff,
   semgrep — but they are linting a document's code samples at
   ingestion time, which is a different piece of work with a different
   cost.
3. **Deprecated-API detection.** It needs a deprecation database the
   fleet does not have offline.
4. **Weighting the metric into `overall`.** The corpus has no
   code-labelled samples to calibrate it against.

## 4. Current Findings

Read from source and measured on 2026-12-01.

- The rubric's accuracy dimension
  (`docs/ml/CONTENT_QUALITY_EVAL_RUBRIC.md`) scores 1–5 on "factual
  correctness and technical precision of claims, code, and data". Its
  band descriptions lean on code:

  | Band | What it names |
  |---|---|
  | 5 | "Code examples are syntactically valid and follow best practices" |
  | 3 | "Code may have minor bugs or missing imports" |
  | 2 | "Code examples have syntax errors or wrong API usage" |
  | 1 | "Anti-patterns presented as best practices" |

  Four of the five bands name code, and the one that does not (factual
  correctness) is the one no lexical scorer can reach.

- The rubric's own integration section recommends, in the evaluation
  harness's stub, "Code syntax validation per detected language" as an
  accuracy idea. That is the mechanism this metric implements.

- Tree-sitter 0.26.1 with the Python and Go parsers is already in the
  `treesitter` dependency group, and the fleet's MCP treesitter tools
  already parse code the same way.

- **Language detection is not optional.** Measured on 2026-12-01, a SQL
  block read as Python reports a syntax error that is not there. A
  block with no language tag therefore cannot be parsed safely, so it
  is left alone rather than measured wrongly.

- The corpus has no code-labelled samples: ten human-labelled samples,
  five with `has_code` set, and the accuracy labels span {1, 3, 4, 5}
  with no code-labelled band. There is nothing to calibrate against.

## 4.5 Requirements

- **REQ-TECHNICAL-001** — the metric measures the share of the
  document's measurable code blocks that parse.
- **REQ-TECHNICAL-002** — only code that declares its language is
  measured, because a block read as the wrong language reports errors
  that are not there.
- **REQ-TECHNICAL-003** — the metric is reported only when it is
  measurable, and it is never weighted into the overall score.
- **REQ-TECHNICAL-004** — nothing is published under the accuracy name,
  so no consumer can read a lexical score as a truth score.

## 5. Implementation Phases

### Phase 1: The metric measures whether the code parses

**Goal:** `score_technical_precision` reports the share of the
document's measurable code blocks that parse.

**Tasks:**

1. Write the failing tests: valid code scores 1.0, broken code scores
   0.0, a mix scores the fraction, and a document with no measurable
   code is not measurable at all.
2. Extract the fenced code blocks that declare a language.
3. Parse each with tree-sitter and count the ones without an error
   node.
4. Return None when there is nothing to measure.

**Exit criteria:** the new tests fail against the current code with the
expected assertion, then pass; a mutation that treats every block as
parsing makes them fail again.

#### Integration Contract ← REQUIRED for every deliverable in this phase

- **Triggered from**: `ContentQualityScorer.score`
  (`mahavishnu/ingesters/quality_scorer.py`), which the ingestion
  pipeline and the evaluation harness both call.
- **Returns to / updates**: the `technical_precision` entry of
  `EvaluationReport.metrics`, present only when the metric is
  measurable.
- **Demonstrable by**:
  `pytest tests/unit/test_code_precision.py`
- **Rollback signal**: the metric appearing on a document that carries
  no code — a report whose metric set varies with the content rather
  than with the code; visible in any scored report.
- **Observability added**: the `technical_precision` metric score in
  the report, read by `scripts/measure-quality-signals.py`.
- **Fulfils**: REQ-TECHNICAL-001, REQ-TECHNICAL-002, REQ-TECHNICAL-003

### Phase 2: The report says which half it is

**Goal:** nothing in the report reads as a truth score.

**Tasks:**

1. Leave `QualityMetric.ACCURACY` unimplemented, with the reason
   recorded on the enum.
2. Publish the mechanical half as `TECHNICAL_PRECISION`, with a
   description that says what it measures.
3. Correct the rubric's integration section, which still describes a
   stub evaluator and a missing module.

**Exit criteria:** a test asserts that no metric is published under the
accuracy name; the rubric describes the metric that exists.

#### Integration Contract ← REQUIRED for every deliverable in this phase

- **Triggered from**: `ContentQualityScorer.score`, and a reader of the
  rubric.
- **Returns to / updates**: the `QualityMetric` enum's documentation,
  and `docs/ml/CONTENT_QUALITY_EVAL_RUBRIC.md`.
- **Demonstrable by**:
  `pytest tests/unit/test_code_precision.py -k accuracy`
- **Rollback signal**: a metric published under the accuracy name.
- **Observability added**: none; documentation and a naming contract.
- **Fulfils**: REQ-TECHNICAL-004

## 6. Required Code Changes

- [x] `mahavishnu/ingesters/code_precision.py` — the extractor and the scorer
- [x] `mahavishnu/ingesters/quality_scorer.py` — the enum member and the report entry
- [x] `tests/unit/test_code_precision.py` — the tests
- [x] `pyproject.toml` — the parsers in the `content-ingest` group
- [x] `docs/ml/CONTENT_QUALITY_EVAL_RUBRIC.md` — the accuracy row
- [x] `data/ml/CORPUS_STATE.md` — what the corpus does not cover

## 7. Validation Matrix

| Tool / command | Expected outcome | Evidence location |
|---|---|---|
| `pytest tests/unit/test_code_precision.py` | all pass | test output |
| `pytest tests/unit/test_quality_scorer.py tests/unit/test_quality_scorer_relevance.py` | all pass | test output |
| `pytest tests/unit` | no new failures | test output |
| `crackerjack run -v -f` | 18/18 hooks, 0 issues | gate output |

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| A parser version changes what counts as an error | Low | The metric is a share, and the parsers are pinned by the dependency group |
| The metric reads as "this article is accurate" | Medium | It is named `technical_precision`, described as "share of the document's code blocks that parse", and `ACCURACY` is left unimplemented with the reason recorded |
| A language's blocks are silently skipped | Medium | The metric reports the share of the blocks it *measured*, and a document whose blocks are all unmeasurable reports no metric at all |

## 9. Decision Rule

Done when: broken code is detected and the share is reported; nothing
is measured that cannot be measured correctly; no metric is published
under the accuracy name; the gate is green.
