---
status: complete
role: implementation
date: 2026-11-30
last_reviewed: 2026-12-24
superseded_by:
blocks_on: []
authorization: authorized
topic: content-ingestion
requirements:
  - id: REQ-RELEVANCE-001
    title: "The content quality scorer computes a RELEVANCE metric"
  - id: REQ-RELEVANCE-002
    title: "The relevance score uses only TextBlob's corpus-free surface"
---

# Content Quality RELEVANCE Metric

**Resume from validation (2026-12-14).** The scorer on local `main` uses
assertion density (`mahavishnu/ingesters/quality_scorer.py`); treat the
original glossary-based formula below as historical. Verify the shipped
scorer against independently human-labelled evidence before closing the
plan, rather than rebuilding the original formula.

**Validated and closed (2026-12-24).** Measured with
`scripts/measure-quality-signals.py` over the labelled corpus: the
shipped assertion-density scorer correlates +0.789 raw (95% CI
[0.316, 0.948]; +0.798 bucketed) with the ten human-labelled samples,
and +0.492 (95% CI [0.228, 0.688]) with the forty-four machine-drafted
samples. The same per-kind correlations are now printed
by `scripts/measure-annotator-agreement.py` beside its kappa tables. The
ten human labels are the set the anchor in `ASSERTIONS_PER_FULL_SCORE`
was read from, so the human figure is in-sample; an independent human
validation needs the larger labelled corpus the feature record tracks
as its blocker
(`docs/feature-tracking/2026-12-01-relevance-copular-density.md`).
`REQ-RELEVANCE-001` and `REQ-RELEVANCE-002` are marked on
`score_relevance` in `mahavishnu/ingesters/quality_scorer.py`.

**Goal:** `QualityMetric.RELEVANCE` is declared but nothing produced it.
This computes it, from the lexical surface the fleet already licensed
the means to reach.

**Success signal:** reference prose scores higher than a navigation
page and higher than an opinionated rant, and the report carries the
metric.

## 1. Outcome

`score_relevance(text)` returns a score between 0.0 and 1.0, and
`ContentQualityScorer.score()` reports it as the `relevance` metric.

## 2. Goals

1. Fill a declared-but-dead metric.
2. Use TextBlob's corpus-free surface only, so no deployment downloads
   NLTK corpora to score a page.
3. Keep the score reproducible: a lexical score is the same on every
   run, which an LLM-based score would not be.

## 3. Non-Goals

- **Weighting RELEVANCE into `overall`.** The weights and the 0.70 flag
  threshold are calibrated against the content-quality dataset. Moving
  them without re-running that evaluation would move every score on no
  evidence. The metric is reported, and it produces a suggestion.
- **Domain alignment.** The rubric defines RELEVANCE as "alignment
  with the knowledge base's target domains **and** utility for
  downstream RAG retrieval". The first half needs knowledge of the
  knowledge base, which a per-document scorer does not have. This
  computes the second half.
- **Accuracy.** `QualityMetric.ACCURACY` stays unimplemented: whether
  a claim is factually right is not a lexical question.
- **Using the corpus-gated half of TextBlob.** See §4.2.

## 4. Current Findings

### 4.1 The gap

`QualityMetric` declares `READABILITY`, `COMPLETENESS`, `ACCURACY` and
`RELEVANCE` (`mahavishnu/ingesters/quality_scorer.py`). The module
produced `readability`, `technical_depth` and `completeness`. Two
enum members — `ACCURACY` and `RELEVANCE` — had no producer at all,
and `technical_depth` was reported under a raw string because the enum
had no member for it.

The rubric (`docs/ml/CONTENT_QUALITY_EVAL_RUBRIC.md`, §Dimensions)
lists RELEVANCE as dimension 5 with the definition quoted in §3 above.

### 4.2 Why TextBlob, and which half of it

TextBlob is used here for two resources that are not cheap to
reproduce: a part-of-speech tagger and a sentiment lexicon.

The library splits in two, and the split decides whether it can be a
fleet dependency at all:

| Corpus-free (bundled, works offline) | Needs `nltk_data` at runtime |
|---|---|
| `blob.sentiment`, `blob.polarity`, `blob.subjectivity` | `blob.words`, `blob.sentences` (`punkt_tab`) |
| `blob.sentiment_assessments` (per word) | `blob.tags` (`averaged_perceptron_tagger_eng`) |
| `PatternTagger` (passed explicitly) | `blob.lemmatize` (`wordnet`) |
| `PatternParser`, `correct()` (spelling) | `blob.noun_phrases` (`brown`) |

This was measured, not assumed. On a machine with no `nltk_data`
directory anywhere — all eight of NLTK's search paths absent — the
corpus-free column works and the corpus-gated column raises
`MissingCorpusError`:

```
sentiment      : Sentiment(polarity=0.0, subjectivity=0.54)
PatternTagger  : [('The', 'DT'), ('cache', 'NN'), ('key', 'JJ'), ...]
blob.tags          -> MissingCorpusError
blob.words         -> MissingCorpusError
blob.noun_phrases  -> MissingCorpusError
```

So the scorer uses `PatternTagger` and `TextBlob(text).sentiment`, and
nothing else. `tests/unit/test_quality_scorer_relevance.py` pins this:
it patches `nltk.data.find` to raise, so a scorer that ever reached
for a corpus fails in the test suite rather than in production.

`textblob` declares `nltk>=3.9` as its only dependency, and `nltk` was
already in this repo's lockfile, so the dependency footprint is exactly
one new package.

### 4.3 The signals, measured

The first design used two guesses and was refuted by measurement:
subjectivity was *lower* on the rant (0.575) than on neutral reference
prose (1.000), so it did not separate them, and a loose copula test
counted "this framework is terrible" as a definition, giving the rant a
*higher* definitional density (1.00) than the reference (0.92).

Requiring a determiner plus a noun or adjective after the copula
("is **an identifier**", not "is absolutely terrible") and reading
sentiment polarity instead of subjectivity gives two signals that
separate cleanly:

| Sample | definitional | polarity |
|---|---|---|
| Reference prose | 0.62 | +0.00 |
| Opinionated rant | 0.73 | −0.23 |
| Navigation chrome | 0.00 | +0.20 |
| Marketing copy | 0.00 | +0.31 |
| Stub ("TODO. Coming soon.") | 0.00 | +0.00 |

Definitional density separates reference content from boilerplate;
polarity separates the rant. Neither does both, so the score is
`definitional × (1 − negativity)`.

## 5. Design

`score_relevance(text)`:

1. Tag the text with the bundled `PatternTagger`.
2. Count nouns, and count *definitions* — a noun followed by a
   definitional verb and a determiner plus a noun or adjective.
3. `definitional = min(1.0, definitions / (nouns / 8))` — one definition
   per eight nouns counts as fully definitional.
4. `negativity = min(1.0, max(0.0, -polarity) × 4)` — a quarter of a
   point of negativity takes most of the score away.
5. `score = definitional × (1 − negativity)`.

TextBlob is imported lazily inside the function. A missing install
raises a `RuntimeError` naming the install command, which is the
house pattern for an optional integration.

## 6. Integration Contract

| | |
|---|---|
| **Triggered from** | `ContentQualityScorer.score()`, which the content ingester calls for every ingested document (`mahavishnu/ingesters/content_ingester.py`). The scorer is also driven directly by `scripts/eval-content-quality.py`. |
| **Returns to / updates** | The report gains one `MetricScore` named `relevance`. `overall` and the flag thresholds are unchanged, so every existing score keeps its value. A low relevance adds one suggestion to the report. `QualityMetric.RELEVANCE` now has a producer, which it did not have. |
| **Demonstrable by** | `tests/unit/test_quality_scorer_relevance.py`. It asserts the ordering (reference beats boilerplate beats nothing; reference beats the rant), that the score is bounded, that the report carries the metric, and that the score survives with `nltk.data.find` raising. |
| **Rollback signal** | Removing `score_relevance` and its `MetricScore` restores the previous report shape exactly. The dependency stays declared but unused, so rollback can drop the lockfile entry too. No stored state, no migration. |
| **Observability added** | The report carries `relevance` alongside the other three metrics, and a low score adds a suggestion naming the likely cause (navigation chrome rather than the article). The metric is not yet weighted into `overall`, so it informs without changing any existing score. |

- **Fulfils**: `REQ-RELEVANCE-001`, `REQ-RELEVANCE-002`.

## 7. Verification

- The new tests fail before the implementation and pass after.
- The existing `tests/unit/test_quality_scorer.py` passes; its metric
  count assertion now names the metrics instead of counting them, so a
  future metric is a visible change rather than a silent one.
- `ty` and `ruff` report nothing on the changed modules.
- `crackerjack run -v -f` passes.

## 8. Risks

- **The scorer's thresholds are heuristics.** They were fitted on five
  hand-written samples, not on the content-quality dataset. The metric
  is reported rather than weighted precisely because of this.
- **A domain where reference prose is opinionated.** A post-mortem or
  a design essay scores low on negativity. That is a deliberate
  trade: for RAG retrieval, an opinionated document is less useful
  than a neutral one, but a human may disagree.
- **TextBlob's own maintenance.** The library is actively maintained
  (0.20.1 released 2026-07-18, Python 3.10–3.14) and this repo
  depends on it only for the bundled lexicon and tagger, so an
  upstream change would have to break those two surfaces to matter.
