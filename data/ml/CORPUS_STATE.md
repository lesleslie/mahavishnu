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

## Current state — 2026-12-05

Fifty-four samples, all loading cleanly. **Ten are labelled by a human;
forty-four are machine-drafted**, marked `synthetic:claude` in their
`annotator` field. The two are not the same evidence and the figures
below are reported separately, because a correlation measured across
both kinds of annotator is a number about neither.

The ten human samples are unchanged. The tenth was repaired on
2026-12-01: it is a deliberately corrupted export whose content held raw
control bytes, so the line was not valid JSON. The record's content is
byte-identical to what was there; only its JSON encoding changed.

The sixth sample's `source` was rewritten on 2026-12-03: it named the
file the sample was read from by its absolute path, which discloses
the operator's account in a public repository. It now carries the
home-relative form. The content, the scores and the label are
untouched — only the path spelling changed.

### The ten human samples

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

### The forty-four machine-drafted samples

| Dimension | Label distribution (1–5) | Spread |
|---|---|---|
| readability | 3×23, 4×13, 5×8 | missing 1, 2 |
| depth | 1×2, 2×7, 3×14, 4×15, 5×6 | full |
| completeness | 1×1, 2×7, 4×19, 5×17 | missing 3 |
| accuracy | 4×16, 5×28 | missing 1, 2, 3 |
| relevance | 1×1, 2×2, 3×1, 4×11, 5×29 | full |

Aggregate labels: 28 good, 14 acceptable, 2 poor.
Source types: 35 webpages, 9 blogs. Word counts run from 14 to 1967.
Fourteen carry code.

**One cross-check landed.** The Fowler microservices essay appears in
both sets — it is the human-labelled sample
`01JMQT2ABCDEF5F0R8P2BNV4XYZ` and the pool candidate
`source-87183b91a8a6`, which the promotion step refuses by source. The
machine annotator, working from the rubric and the ten human labels'
notes, scored it **5/5/4/5/5** — the same five numbers the human gave,
from the same source text. One document is not an agreement rate, but it
is one document where the two annotators did not diverge.

**Accuracy has still no score of 2**, now across 54 samples rather than
ten. The pool is mostly official documentation, and official
documentation is accurate: no document in it has "multiple factual
errors, outdated information presented as current". The band exists in
the rubric and nothing lands in it.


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

- **It is not the spec's v0.1 target in human terms.** The spec asks
  for 40–50 samples before the scorer is trusted. There are 54, so the
  count is met — but ten of them are human-labelled and forty-four are
  machine-drafted. A correlation measured against a machine-drafted
  label measures how far a lexical scorer is from a semantic judgement,
  which is a different question from how far it is from a human read.
  Only the human ten answer that one.
- **It has no inter-annotator agreement figure.** The spec asks for at
  least two annotators on 20% of samples from v0.2, with agreement
  measured. There is no Cohen's kappa, because no human has read a
  second time. The corpus now holds two kinds of annotator, which is
  not the same as two annotators.
- **Accuracy has no score of 2.** The dimension's "Poor" band —
  multiple factual errors, outdated information presented as current —
  is unrepresented across all 54 samples, not just the ten. The pool
  is official documentation; official documentation is accurate. A
  scorer cannot be tuned against a band it has never seen.
- **No sample is labelled on its code.** Nineteen samples carry code
  (five human, fourteen machine-drafted), but no label says whether
  that code parses, so the `technical_precision` metric has nothing to
  be calibrated against either. The corpus would need a code-labelled
  dimension before that metric could be weighted into the overall
  score.
- **The machine-drafted labels are not independent.** They were
  produced in eight slices against one rubric and one set of anchor
  notes, so annotator variance between slices is not measured, and
  systematic drift within one slice would not show up as disagreement.

## What the metrics currently score against it

Measured on 2026-12-05 by `scripts/measure-quality-signals.py`, which
converts the scorer's 0–1 values to the rubric's 1–5 scale the way the
evaluation harness does. The report is split by the kind of annotator
behind the label, because the two kinds are not the same evidence:

| Dimension | human (n=10) | synthetic (n=44) |
|---|---|---|
| relevance | 0.798 | 0.492 |
| completeness | 0.442 | 0.391 |
| readability | 0.440 | 0.142 |
| depth | 0.153 | 0.180 |

The harness's aggregate agreement with the label is **4/10 (40%)** on
the human samples and **16/44 (36%)** on the machine-drafted ones, so
**20/54 (37%)** over both. Before 2026-12-01 it read 5/10, and the
difference is not a regression in the scorer: the harness used to score
two of its five columns with constants, which pulled every sample's
mean toward the middle and flattered the comparison. The shipped
numbers are the lower ones.

### What the larger sample changed

**The relevance correlation of 0.798 was an artefact of ten samples.**
At forty-four it reads 0.492 — still the best of the four dimensions,
but not the near-agreement the ten-sample figure suggested. A figure
quoted off a corpus of ten is a direction, and this one pointed in a
different direction than the corpus does.

**Readability is not measurable by this scorer at all.** Over the
forty-four, the scorer's readability takes **two distinct values** —
4 and 5, and nothing else. There is no spread to correlate against, so
the 0.142 is not "weakly correlated", it is uncorrelated by
construction. The metric does not rank readability; it reports that a
document is readable. The human labels spread across 3, 4 and 5 on the
same documents.

**Depth is miscalibrated, not noisy.** The two annotators agree on
this: 0.153 on the human samples and 0.180 on the machine-drafted
ones. `score_technical_depth` counts API references, prerequisites,
next steps, edge cases and examples, so it measures a document's
*tutorial shape*. A long-form essay (the Fowler piece, the DDD
chapter) scores 1; a tutorial scores 5. The human labels do not move
that way, which is why the correlation is near zero rather than merely
low. Fixing it means changing what the metric counts, not retuning it.

**Completeness holds up at both sizes** — 0.442 and 0.391 — which is
consistent with `score_completeness` being unable to see a truncation
and the labels being made against the source document.

**Accuracy still has no producer**, so no correlation is reported for
it. The forty-four machine-drafted labels are the only numbers that
dimension has ever had, and they are judgements rather than
measurements: they say a document's claims are right, not that a
scorer can tell.


## Adding a sample

1. Read the rubric first — `docs/ml/CONTENT_QUALITY_EVAL_RUBRIC.md`.
2. Add one JSON object per line to `content-quality-samples.jsonl`,
   following the field list in the dataset spec. The `scores` object
   carries all five dimensions on the 1–5 scale; `notes` is required
   for a human label.
3. Set `annotator` to who labelled it. `synthetic` is a valid value
   for a machine-drafted label, and it must not be presented as human
   ground truth. The value decides which column the sample lands in:
   both harnesses read the part before the colon as the *kind* of
   annotator and report each kind's figures separately, so `human:les`
   and `synthetic:claude` never land in the same correlation.
4. Run `python scripts/measure-quality-signals.py` and check that the
   sample loaded and that it did not move the correlations further from
   the truth than the noise allows.
5. Run `python scripts/eval-content-quality.py` and read its **Dataset
   checks** section. It flags a sample whose five dimension scores
   disagree with its aggregate label, and a sample whose scores are all
   5 with no note saying why. Both are the shape of a labelling slip,
   and both are cheapest to catch here rather than in a correlation.

## Labelling the candidate pool

The pool is gathered and it has been labelled once, by a machine. Two
label files now exist, and they are not interchangeable:

| File | Labels | Promoted with |
|---|---|---|
| `data/ml/quality-labels-template.csv` | the blank form, 45 rows, no scores | `--annotator "human:les"` |
| `data/ml/quality-labels-synthetic.csv` | 45 machine-drafted rows | `--annotator "synthetic:claude"` |

The template stays blank on purpose. It is the form for a human's pass
over the same forty-five documents, and a file named "template" holding
machine labels would be a misnomer.

Three commands, either way:

```bash
# 1. Read the candidates. The worksheet carries the extracted text,
#    which is the text the scorer sees.
python scripts/harvest-quality-candidates.py --from-file \
    data/ml/content-quality-candidates.jsonl

# 2. Fill a labels CSV — one row per candidate, keyed by its id: the
#    five scores, the aggregate label, and a note.
#    (The worksheet is a rendering of the candidates and is not tracked;
#    it is rebuilt with the command above.)

# 3. Move the labelled ones into the corpus.
python scripts/promote-quality-candidates.py \
    --labels data/ml/quality-labels-synthetic.csv --annotator "synthetic:claude"
```

The promotion step refuses a row whose aggregate label disagrees with
the mean of its own dimension scores, a half-filled row, a score
outside the 1–5 scale, a candidate already in the corpus, and a
document the corpus already holds under another id — and prints each
refusal with its reason. The 2026-12-05 promotion refused exactly one
row: `source-87183b91a8a6`, the Fowler essay the corpus already holds.

The harvester will not overwrite a labels template that already
carries an annotator's work. It is the default output of the first
command and the default input of the third, so a re-run would
otherwise wipe the scoring pass it is meant to refresh the worksheet
around. A template with a label, a score or a note in it is kept, and
the harvester says so; pass `--labels` to write a fresh template
somewhere else.

**Labels need a human annotator.** A machine-drafted label may be added
for coverage, marked as such, but it must not be mixed into a
calibration that claims human ground truth. The forty-four
machine-drafted labels were added with `--annotator "synthetic:claude"`,
and both measurement harnesses report the human and the machine
figures separately so that no figure in this file can be read as the
agreement between the scorer and a human.


## The gap to close

**A human pass over the same forty-four documents.** That is the
biggest gap and the cheapest to describe: the machine labels are
already in the corpus, so a human reading the same forty-five candidates
produces a directly comparable second column. It is the only thing that
turns the machine figure into a human one.

**A second annotator on a portion**, with agreement measured. The spec
asks for this from v0.2 and there is still no kappa figure.

**A code-labelled dimension**, so `technical_precision` has something to
be calibrated against. Nineteen samples carry code and none of them
says whether the code parses.

**Accuracy still has no producer.** The machine labels give the
dimension a number, but a judgement is not a metric: nothing in
`quality_scorer.py` can tell a right claim from a wrong one, and no
correlation can be computed for a dimension with no score.

Two of the four measured metrics now have a diagnosis rather than a
number. `score_readability` returns 4 or 5 for everything in the pool,
so it cannot rank anything; `score_technical_depth` measures tutorial
shape rather than depth, and both annotators see the same near-zero
correlation. Those are the two to fix first, and neither is fixed by
labelling more documents.

Until then, no metric in `mahavishnu/ingesters/quality_scorer.py`
should be weighted into the overall score.
