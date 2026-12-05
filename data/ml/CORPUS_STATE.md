# Content Quality Corpus — State

> **What this file is for:** the labelled corpus is small and its
> limits determine what any calibration claim can rest on. This file
> records what is actually in it, so a reader does not have to count
> rows to find out.

**Corpus:** `data/ml/content-quality-samples.jsonl`
**Spec:** `docs/ml/CONTENT_QUALITY_DATASET_SPEC.md`
**Rubric:** `docs/ml/CONTENT_QUALITY_EVAL_RUBRIC.md`
**Measured by:** `python scripts/measure-quality-signals.py`
**Checked by:** `python scripts/eval-content-quality.py` — validates the
schema, runs the dataset checks, and scores the corpus with the shipped
scorer

## Current state — 2026-12-01

Ten samples, all annotated by a human, all loads cleanly. The tenth was
repaired on 2026-12-01: it is a deliberately corrupted export whose
content held raw control bytes, so the line was not valid JSON. The
record's content is byte-identical to what was there; only its JSON
encoding changed.

The sixth sample's `source` was rewritten on 2026-12-03: it named the
file the sample was read from by its absolute path, which discloses
the operator's account in a public repository. It now carries the
home-relative form. The content, the scores and the label are
untouched — only the path spelling changed.

| Dimension | Label distribution (1–5) | Spread |
|---|---|---|
| readability | 1×1, 2×1, 3×3, 4×1, 5×4 | full |
| depth | 1×4, 2×2, 3×1, 5×4 | missing 4 |
| completeness | 1×2, 2×2, 3×2, 4×2, 5×2 | full |
| accuracy | 1×1, 3×2, 4×2, 5×5 | missing 2 |
| relevance | 1×1, 2×1, 3×1, 4×3, 5×4 | full |

Aggregate labels: 4 good, 2 acceptable, 4 poor.
Source types: 4 webpages, 4 blogs, 1 epub, 1 deliberately corrupted text.
Word counts run from 15 to 1240.

## The candidate pool — 2026-12-01

Forty-five candidates are gathered and waiting for labels, in
`data/ml/content-quality-candidates.jsonl`. They are the spec's own
sampling strategy, followed: official documentation, technical blogs,
research papers, tutorials, encyclopaedia entries in three languages,
and one deliberate error page.

| Property | Count |
|---|---|
| candidates | 45 |
| carrying code | 14 |
| measurable by the technical-precision metric | 6 |
| with a title | 45 |
| stored at the 10,000-character limit | 30 |
| a document the corpus already holds | 1 |

Six of the fourteen code-carrying candidates are measurable, because a
block is only measurable when a parser exists for the language it
declares, and the fleet has parsers for Python and Go. The rest carry
Rust, YAML, SQL, shell or untagged blocks — untagged blocks are left
alone on purpose, since a block read as the wrong language reports
errors that are not there.

**Thirty of the forty-five are stored truncated**, and some keep less
than a tenth of what the page yielded — the Python 3.12 "what's new"
page keeps 9,919 of 105,751 characters. That limit is the dataset's
storage economy, not the pipeline's: ingestion chunks a document, it
does not cut it. So completeness is judged against the **source
document**, and the stored excerpt is a prefix of it. The corpus's
existing ten labels were made that way, and they are the precedent:
"Designing Distributed Systems" is kept at 1% and is labelled
completeness 4.

`score_completeness` cannot see a cut — it measures topic coverage,
prerequisites, next steps and examples, and none of those is a
truncation marker. Labelling completeness against the stored excerpt
would therefore teach the metric about the dataset's own storage
limit, which is not what it is for.

One candidate is a document the corpus already holds:
`martinfowler.com/articles/microservices.html` is both a labelled
corpus sample and a pool candidate. The two carry different id
namespaces, so the promotion step refuses it by **source** rather than
by id — a document the corpus holds stays a document the corpus holds
once.

**The pool is not the corpus.** A candidate carries no label, and the
corpus holds labelled samples only. Nothing enters the corpus until a
human has read the document and written the five scores, the aggregate
label and a note saying why.

## What the corpus is not

- **It is not the spec's v0.1 target.** The spec asks for 40–50 samples
  before the scorer is trusted; there are ten. Until it grows, a
  correlation measured against it is a direction, not a calibration.
- **It has one annotator.** The spec asks for at least two annotators
  on 20% of samples from v0.2, with inter-annotator agreement measured.
  No agreement figure exists yet, so the labels carry unquantified
  annotator variance.
- **Accuracy has no score of 2.** The dimension's "Poor" band — multiple
  factual errors, outdated information presented as current — is
  unrepresented except by the deliberately corrupted sample, which is
  score 1. A scorer cannot be tuned against a band it has never seen.
- **No sample is labelled on its code.** Five of the ten carry code,
  but no label says whether that code parses, so the
  `technical_precision` metric has nothing to be calibrated against
  either. The corpus would need a code-labelled dimension before that
  metric could be weighted into the overall score.
- **Depth has no score of 4.** Minor gap; the band is well described.

## What the metrics currently score against it

Measured on 2026-12-01 by `scripts/measure-quality-signals.py`, which
converts the scorer's 0–1 values to the rubric's 1–5 scale the way the
evaluation harness does:

| Dimension | Correlation with the human label |
|---|---|
| relevance | 0.798 |
| completeness | 0.442 |
| readability | 0.440 |
| depth | 0.153 |

RELEVANCE is the metric that measures what it claims to measure. The
other three are close to uncorrelated at this corpus size, which is a
finding in its own right and is not yet acted on.

The harness's aggregate agreement with the human labels is **4/10
(40%)**. Before 2026-12-01 it read 5/10, and the difference is not a
regression in the scorer: the harness used to score two of its five
columns with constants, which pulled every sample's mean toward the
middle and flattered the comparison. The shipped numbers are the lower
ones.

## Adding a sample

1. Read the rubric first — `docs/ml/CONTENT_QUALITY_EVAL_RUBRIC.md`.
2. Add one JSON object per line to `content-quality-samples.jsonl`,
   following the field list in the dataset spec. The `scores` object
   carries all five dimensions on the 1–5 scale; `notes` is required
   for a human label.
3. Set `annotator` to who labelled it. `synthetic` is a valid value
   for a machine-drafted label, and it must not be presented as human
   ground truth.
4. Run `python scripts/measure-quality-signals.py` and check that the
   sample loaded and that it did not move the correlations further from
   the truth than the noise allows.
5. Run `python scripts/eval-content-quality.py` and read its **Dataset
   checks** section. It flags a sample whose five dimension scores
   disagree with its aggregate label, and a sample whose scores are all
   5 with no note saying why. Both are the shape of a labelling slip,
   and both are cheapest to catch here rather than in a correlation.

## Labelling the candidate pool

The pool is gathered; labelling it is the human part. Three commands:

```bash
# 1. Read the candidates. The worksheet carries the extracted text,
#    which is the text the scorer sees.
python scripts/harvest-quality-candidates.py --from-file \
    data/ml/content-quality-candidates.jsonl

# 2. Fill data/ml/quality-labels-template.csv — one row per candidate,
#    keyed by its id: the five scores, the aggregate label, and a note.
#    (The worksheet is a rendering of the candidates and is not tracked;
#    it is rebuilt with the command above.)

# 3. Move the labelled ones into the corpus.
python scripts/promote-quality-candidates.py \
    --labels data/ml/quality-labels-template.csv --annotator "human:les"
```

The promotion step refuses a row whose aggregate label disagrees with
the mean of its own dimension scores, a half-filled row, a score
outside the 1–5 scale, a candidate already in the corpus, and a
document the corpus already holds under another id — and prints each
refusal with its reason.

The harvester will not overwrite a labels template that already
carries an annotator's work. It is the default output of the first
command and the default input of the third, so a re-run would
otherwise wipe the scoring pass it is meant to refresh the worksheet
around. A template with a label, a score or a note in it is kept, and
the harvester says so; pass `--labels` to write a fresh template
somewhere else.

**Labels need a human annotator.** A machine-drafted label may be added
for coverage, marked as such, but it must not be mixed into a
calibration that claims human ground truth.

## The gap to close

Thirty to forty more samples, spread across the source types and across
the bands each dimension is missing, with a second annotator on a
portion. Until then, no metric in `mahavishnu/ingesters/quality_scorer.py`
should be weighted into the overall score.
