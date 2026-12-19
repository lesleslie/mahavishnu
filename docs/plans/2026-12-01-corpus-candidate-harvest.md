---
status: complete
role: implementation
date: 2026-12-01
last_reviewed: 2026-12-18
superseded_by:
blocks_on: []
topic: content-quality
requirements:
  - id: REQ-HARVEST-001
    title: "The candidate pool follows the dataset spec's sampling strategy"
  - id: REQ-HARVEST-002
    title: "The harvested text keeps its code blocks fenced and tagged with their language"
  - id: REQ-HARVEST-003
    title: "A candidate carries no label until a human writes one"
  - id: REQ-HARVEST-004
    title: "Only a labelled candidate enters the corpus, and only if its label agrees with its own scores"
---

# Gather The Documents; Let A Human Label Them

**Resume from labelling (2026-12-14).** The harvest and promotion scripts
are on local `main`. The [corpus record](../../data/ml/CORPUS_STATE.md)
reports ten human-labelled samples and separates machine-drafted samples.
Keep human judgement and promotion evidence open; do not restart the
script implementation or count machine drafts toward the human target.

**Goal:** the corpus grows to the size the dataset spec asks for, and
the only thing standing between it and that size is a human judgement
rather than a script.

**Success signal:** a pool of candidates is on disk, each one a document
with its mechanical fields filled and its labels empty, and a promotion
step that moves the labelled ones into the corpus.

## 1. Outcome

`scripts/harvest-quality-candidates.py` gathers candidate documents
following the spec's sampling strategy and writes them, unlabelled, to
`data/ml/content-quality-candidates.jsonl`. It also writes the reading
worksheet and the CSV the labels go into.
`scripts/promote-quality-candidates.py` moves the labelled ones into
the corpus, refusing any whose aggregate label disagrees with the mean
of its own dimension scores.

## 2. Goals

1. The pool follows the spec's source categories, not an ad-hoc list.
2. The harvested text keeps its code, fenced and tagged — the
   technical-precision metric needs exactly that.
3. Nothing enters the corpus without a human label.
4. The labelling pass is a spreadsheet and a worksheet, not a JSON
   edit.

## 3. Non-Goals

1. **Labelling the candidates.** That is a human judgement, and the
   whole point of this plan is to make it the only thing left.
2. **A second annotator.** The spec asks for one on 20% of the samples
   from v0.2; that is a person, not a script.
3. **Filling the bands the corpus is missing.** A band's coverage is
   decided by what gets labelled, not by what gets fetched.

## 4. Current Findings

Measured on 2026-12-01.

- The corpus holds ten human-labelled samples against the spec's v0.1
  target of forty to fifty, and every correlation measured against it
  rests on ten points.
- The dataset spec's Sampling Strategy section names the source
  categories: official documentation, technical blogs, research papers,
  tutorials, books, and edge cases — error pages, non-English, and
  the rest.
- The corpus's existing samples are **markdown**: headings, lists, and
  fenced code with a language on the fence. A text extraction throws
  the fences away, and with them the only evidence the
  technical-precision metric can measure.
- Sphinx renders `.. code-block:: python` as a div with the class
  `highlight-python3`; mdBook renders it as
  `<code class="language-rust">`. The language is in a class, and
  sometimes on the code element rather than around it.
- `trafilatura`'s own extraction drops the language from every fence,
  and flattens some code blocks into a single line. It is a good
  *selector* and a poor *formatter*, so the harvester selects with
  its own heuristics and formats the original HTML.

## 4.5 Requirements

- **REQ-HARVEST-001** — the pool follows the spec's sampling
  strategy: the seed list in `data/ml/quality-candidate-seeds.json`
  names the categories, and every seed is fetched with its host's
  robots.txt honoured.
- **REQ-HARVEST-002** — the harvested text is markdown, and its code
  blocks are fenced with the language the page declared.
- **REQ-HARVEST-003** — a candidate carries empty label slots. The
  harvester writes no label, and the corpus holds labelled samples
  only.
- **REQ-HARVEST-004** — the promotion step refuses a candidate whose
  aggregate label disagrees with the mean of its own dimension
  scores, and refuses a candidate that is already in the corpus.

## 5. Implementation Phases

### Phase 1: The harvester

**Goal:** the pool exists, and every candidate is a document with its
mechanical fields filled and its labels empty.

**Tasks:**

1. Write the failing tests: the id is derived from the URL; the
   content is truncated to the spec's limit; the length records the
   full page; the word count counts what is stored; the code is
   detected with the shipped extractor; the label slots are empty;
   the worksheet lists every candidate.
2. Fetch each seed, honouring robots.txt, spacing the requests, and
   recording the HTTP status the seed expects — so a seed that
   deliberately points at an error page says so, and a mistyped URL
   fails loudly instead of passing as one.
3. Extract the title from the page and the text from the page's own
   HTML, as markdown, with the code blocks fenced and tagged.
4. Write the candidates, the worksheet and the labels template.

**Exit criteria:** the new tests fail against the current code with the
expected assertion, then pass; the harvest reports every seed it
fetched and every seed it skipped, with the reason.

#### Integration Contract ← REQUIRED for every deliverable in this phase

- **Triggered from**: `python scripts/harvest-quality-candidates.py`,
  reading `data/ml/quality-candidate-seeds.json`.
- **Returns to / updates**: `data/ml/content-quality-candidates.jsonl`,
  `data/ml/quality-labelling-worksheet.md`, and
  `data/ml/quality-labels-template.csv`.
- **Demonstrable by**:
  `pytest tests/unit/scripts_tests/test_harvest_quality_candidates.py`
- **Rollback signal**: a candidate with no code language where the
  page declared one — the fence would be untagged, and an untagged
  block cannot be parsed.
- **Observability added**: the harvest prints each URL it fetched and
  the character count it got, and lists the seeds it skipped with the
  reason.
- **Fulfils**: REQ-HARVEST-001, REQ-HARVEST-002, REQ-HARVEST-003

### Phase 2: The promotion step

**Goal:** the labelled candidates enter the corpus, and nothing else
does.

**Tasks:**

1. Write the failing tests: a labelled candidate is promoted with its
   scores, its label, its annotator and its timestamp; an unlabelled
   candidate is left out; a label that disagrees with the scores is
   refused; a half-filled row is refused; a score outside the scale is
   refused; a candidate already in the corpus is refused.
2. Read the candidates and the annotator's CSV, join them on the
   candidate id, and append the records that pass.
3. Print the refusals and exit non-zero when there are any.

**Exit criteria:** the new tests fail against the current code with the
expected assertion, then pass; the corpus is unchanged when nothing is
labelled.

#### Integration Contract ← REQUIRED for every deliverable in this phase

- **Triggered from**: `python scripts/promote-quality-candidates.py`,
  reading the annotator's filled CSV.
- **Returns to / updates**: `data/ml/content-quality-samples.jsonl` —
  one appended record per promoted candidate.
- **Demonstrable by**:
  `pytest tests/unit/scripts_tests/test_promote_quality_candidates.py`
- **Rollback signal**: a corpus record whose aggregate label disagrees
  with the mean of its own dimension scores — the harness's dataset
  check reports it.
- **Observability added**: the promotion prints how many candidates it
  promoted and the corpus's new size, and lists every refusal with
  its reason.
- **Fulfils**: REQ-HARVEST-003, REQ-HARVEST-004

### Phase 3: The documents say where the pool is

**Goal:** a reader of the corpus state finds the pool, the worksheet
and the labelling path.

**Tasks:**

1. Record the pool's size and composition in
   `data/ml/CORPUS_STATE.md`.
2. Extend the "Adding a sample" path to name the three commands.
3. Record the worksheet's exclusion from git, and why.

**Exit criteria:** the corpus state names every file the labelling pass
touches.

#### Integration Contract ← REQUIRED for every deliverable in this phase

- **Triggered from**: a reader of `data/ml/CORPUS_STATE.md`.
- **Returns to / updates**: `data/ml/CORPUS_STATE.md` and
  `.gitignore`.
- **Demonstrable by**:
  `grep -n "harvest-quality-candidates" data/ml/CORPUS_STATE.md`
  returning a line.
- **Rollback signal**: documentation drift is itself the signal.
- **Observability added**: none; documentation-only.
- **Fulfils**: REQ-HARVEST-001

## 6. Required Code Changes

- [x] `scripts/harvest-quality-candidates.py` — the harvester
- [x] `scripts/promote-quality-candidates.py` — the promotion step
- [x] `tests/unit/scripts_tests/test_harvest_quality_candidates.py` — the harvester tests
- [x] `tests/unit/scripts_tests/test_promote_quality_candidates.py` — the promotion tests
- [x] `data/ml/quality-candidate-seeds.json` — the seed list
- [x] `data/ml/content-quality-candidates.jsonl` — the harvested pool
- [x] `data/ml/quality-labels-template.csv` — the sheet the labels go into
- [x] `mahavishnu/ingesters/code_precision.py` — the `python3` language tag
- [x] `tests/unit/test_code_precision.py` — the versioned-tag tests
- [x] `data/ml/CORPUS_STATE.md` — the pool and the labelling path
- [x] `.gitignore` — the worksheet is a rendering

## 7. Validation Matrix

| Tool / command | Expected outcome | Evidence location |
|---|---|---|
| `pytest tests/unit/scripts_tests/` | all pass | test output |
| `python scripts/harvest-quality-candidates.py` | every seed fetched or skipped with a reason | command output |
| `python scripts/eval-content-quality.py data/ml/content-quality-samples.jsonl` | the corpus still passes its checks | command output |
| `crackerjack run -v -f` | 18/18 hooks, 0 issues | gate output |

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| The pages change under the annotator | Medium | The candidates are committed, and the worksheet is rendered from the committed file with `--from-file` — never re-fetched mid-pass |
| A fetched document is not the one the annotator sees | Medium | The worksheet carries the *extracted* text, which is what the scorer sees, and the extraction keeps the code |
| A seed is a mistyped URL | Low | The harvest reports every skipped seed with its reason, and a seed only passes a non-200 status when it asks for it |
| The pool is one annotator's worth of work | High | That is the point: the labelling is the part that needs a person, and it is now the only part left |

## 9. Decision Rule

Done when: the pool is on disk with its labels empty; the harvested text
keeps its code fenced and tagged; the promotion step moves only the
labelled candidates and refuses the rest loudly; the corpus state names
the path; the gate is green.
