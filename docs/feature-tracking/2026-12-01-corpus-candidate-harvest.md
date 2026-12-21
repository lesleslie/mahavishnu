---
name: corpus-candidate-harvest
status: wired
date: 2026-12-01
last_reviewed: 2026-12-05
owner: mahavishnu core
role: canonical
---

# Feature: corpus-candidate-harvest

**Owner:** mahavishnu core
**Created:** 2026-12-01
**Last updated:** 2026-12-05
**Repo(s):** ~/Projects/mahavishnu

## Decision

- **2026-12-01:** the corpus cannot grow without a human labelling pass,
  and the labelling pass cannot start without documents to label. So the
  two were separated: the documents are gathered mechanically, and the
  labels are the only thing left over. `scripts/harvest-quality-candidates.py`
  fetches the pool and writes it unlabelled; the labelling is a reading
  worksheet and a spreadsheet; `scripts/promote-quality-candidates.py`
  moves the labelled candidates into the corpus and refuses the rest
  loudly. Shipped in `c5fb703ed`; plan
  `docs/plans/.archive/2026-12-01-corpus-candidate-harvest.md`.
- **2026-12-05:** the promotion half ran, and the tracker above it was
  never updated to say so. The pool of forty-five candidates was labelled
  against the rubric by a machine annotator and promoted into the corpus,
  marked `synthetic:claude`; forty-four were promoted and the Fowler
  microservices essay was refused, because the corpus already holds that
  document under a human id. Shipped in `9317823a8`. The corpus now holds
  fifty-four samples — ten human, forty-four machine-drafted — and
  `data/ml/CORPUS_STATE.md` reports the two annotator classes separately,
  because a correlation measured across both is a number about neither.
  The labels live in `data/ml/quality-labels-synthetic.csv`; the human
  template `data/ml/quality-labels-template.csv` stays blank, because a
  file named "template" holding machine labels would be a misnomer.

## State — pick one

- [x] **built** (code merged, no callers wired)
- [x] **wired** (entry-point exists; integration contract executed end-to-end)
- [ ] **adopted** (in active use by ≥1 user/workflow/agent)

Both halves have run end to end. The harvest has read the committed pool
of forty-five candidates since 2026-12-01; the promotion has moved
forty-four of them into the corpus and refused the one it should have.
The corpus holds fifty-four samples against the ten it held before, past
the forty-to-fifty the dataset spec asks for at v0.1.

## Wiring checklist

- [x] Entry point registered (CLI command / MCP tool / FastAPI route / handler) — `scripts/harvest-quality-candidates.py` (fetch and render) and `scripts/promote-quality-candidates.py` (promote), both with a `main()` and a shebang
- [x] Trigger path identified (who calls this, and from where) — a human runs the harvester; a human runs the promoter with the annotator's filled CSV. There is no automatic caller, and there is not meant to be one — the labelling is the judgement
- [x] Returns / state updates land in expected destination — the promotion appended forty-four records to `data/ml/content-quality-samples.jsonl`, which went from ten samples to fifty-four
- [x] End-to-end smoke check documented (one command that proves it works) — `python scripts/harvest-quality-candidates.py --from-file data/ml/content-quality-candidates.jsonl` re-renders the worksheet and the labels template from the committed candidates without touching the network, and reproduces both files byte for byte; `pytest tests/unit/scripts_tests/test_harvest_quality_candidates.py tests/unit/scripts_tests/test_promote_quality_candidates.py` → 62 passed
- [ ] Observability hook in place (log/metric/trace) — the scripts print to stdout: the harvest prints every URL it fetched with its character count and every seed it skipped with the reason; the promotion prints how many candidates it promoted, lists every refusal with its reason, and exits non-zero when there are any. There is no log, metric or trace hook behind that. Eight of the twenty trackers at `wired` leave this box unticked, so it is a worklist item and not a state gate — but it is the one box this feature has not closed
- [x] Rollback signal defined — a corpus record whose aggregate label disagrees with the mean of its own dimension scores. The promotion step refuses that record on the way in, and the harness's dataset check reports it on the way out

## Built (yes/no)

yes — `c5fb703ed`.

## Wired (yes/no)

**yes** — the promotion half ran end to end against the real corpus, and
the corpus it wrote is the corpus the evaluation harness reads. Forty-four
of the forty-five candidates were promoted; the forty-fifth
(`source-87183b91a8a6`, the Fowler microservices essay) was refused because
the corpus already holds that document under a different id. That refusal
is the promotion contract working, not a gap in it.

- **Entry points**: `scripts/harvest-quality-candidates.py` (fetch and
  render) and `scripts/promote-quality-candidates.py` (promote), both
  with a `main()` and a shebang.
- **Trigger path**: a human runs the harvester; the promoter is run with
  the annotator's filled CSV. There is no automatic caller, and there is
  not meant to be one — the labelling is the judgement.
- **Integration point**: `data/ml/content-quality-samples.jsonl`, the
  corpus the evaluation harness reads. The harvest writes
  `data/ml/content-quality-candidates.jsonl` and
  `data/ml/quality-labelling-worksheet.md`; the promotion appends to the
  corpus.
- **End-to-end check**:
  `python scripts/harvest-quality-candidates.py --from-file data/ml/content-quality-candidates.jsonl`
  re-renders the worksheet and the labels template from the committed
  candidates without touching the network, and
  `pytest tests/unit/scripts_tests/test_harvest_quality_candidates.py tests/unit/scripts_tests/test_promote_quality_candidates.py`
  covers both halves.
- **Evidence** (all re-run on 2026-12-05 against the committed tree):
  - the harvest re-render reproduced `data/ml/quality-labelling-worksheet.md`
    and `data/ml/quality-labels-template.csv` byte for byte, and left the
    tree clean;
  - `62 passed` across the two halves' test files;
  - the corpus holds 54 records — 10 with `annotator: human`, 44 with
    `annotator: synthetic:claude` — and the pool still holds 45 candidates
    with **empty** label slots, so the candidate file carries no label;
  - the corpus is past the dataset spec's v0.1 ask of forty to fifty
    samples.
- **Observability**: the harvest prints every URL it fetched with its
  character count and every seed it skipped with the reason; the
  promotion prints how many candidates it promoted and lists every
  refusal with its reason, and exits non-zero when there are any. No
  log, metric or trace hook — see the checklist box above.
- **Rollback signal**: a corpus record whose aggregate label disagrees
  with the mean of its own dimension scores. The promotion step refuses
  that record on the way in, and the harness's dataset check reports it
  on the way out.

## Integration Contract

- **Triggered from**: `python scripts/harvest-quality-candidates.py`
  (fetch and render), then `python scripts/promote-quality-candidates.py --labels <the annotator's CSV> --annotator <who>`.
- **Returns to / updates**: `data/ml/content-quality-samples.jsonl` — the
  corpus, one appended record per promoted candidate. The harvest writes
  `data/ml/content-quality-candidates.jsonl`,
  `data/ml/quality-labelling-worksheet.md` and
  `data/ml/quality-labels-template.csv`.
- **Demonstrable by**: `python scripts/harvest-quality-candidates.py --from-file data/ml/content-quality-candidates.jsonl` (re-renders both
  derived files from the committed candidates, byte for byte) plus
  `pytest tests/unit/scripts_tests/test_harvest_quality_candidates.py tests/unit/scripts_tests/test_promote_quality_candidates.py`.
- **Published surface**: the corpus file and `data/ml/CORPUS_STATE.md`,
  which is where a reader finds what the corpus holds and which annotator
  wrote each label. The two annotator classes are reported separately
  there, and the human template stays blank for a human's own pass.
- **Rollback signal**: a corpus record whose aggregate label disagrees
  with the mean of its own dimension scores — refused on the way in by the
  promotion step, reported on the way out by the harness's dataset check.
- **Observability added**: none new, and the box is unticked above. What
  the wiring made real is the corpus the harness already reads: the
  measurements that rested on ten points now have fifty-four, and
  `data/ml/CORPUS_STATE.md` reports the human ten and the machine
  forty-four apart rather than pooled.
- **Fulfils**: REQ-HARVEST-001, REQ-HARVEST-002, REQ-HARVEST-003,
  REQ-HARVEST-004

## Blocker

None for `wired`. What `wired` does **not** claim:

- **That a human has labelled anything.** No candidate carries a label,
  and no label in the corpus came from a person. The plan's Goal 3 —
  "Nothing enters the corpus without a human label" — was overtaken on
  2026-12-05 by the machine-annotator pass in `9317823a8`, and the plan
  (`docs/plans/.archive/2026-12-01-corpus-candidate-harvest.md`, still
  `status: active`) has not been amended to say so. Its requirement
  REQ-HARVEST-003 holds as written — every candidate still carries empty
  label slots, and the labels live in a separate CSV — but its **title**
  reads "A candidate carries no label until a human writes one", and no
  human wrote one. Reconciling the plan's goal text with what the corpus
  now holds is the plan owner's call, not this tracker's.
- **That the observability is a log hook.** It is stdout.
- **That the feature is adopted.** The corpus is read by the evaluation
  harness, but no workflow or agent has been pointed at it as its source
  of labelled samples; that is the `wired` → `adopted` step.

The plan's own status is deliberately not flipped here. `shipped` is
reserved for production verification
(`docs/decisions/2026-10-18-archive-completed-plans.md` rule 1), and
flipping it makes the documentation sweep archive the plan into the
git-ignored `docs/plans/.archive/`, which takes it and its four
requirement declarations out of the repository
(`docs/decisions/2026-10-15-archive-dir-canonical.md` and the house rule
that a governed document is archived only once it is done).

## Next action

Two things, in this order.

1. **Reconcile the plan's goal text with the corpus.** The plan says
   nothing enters the corpus without a human label; forty-four
   machine-drafted samples are in it. Either the plan's Goal 3 and
   REQ-HARVEST-003's title are amended to record the machine pass and the
   rule that separates the two annotator classes, or the machine labels
   are treated as a deviation to correct. Owner: Les. This is the
   decision, not a task to be assigned.
2. **The human labelling pass, if it is still wanted.** The worksheet is
   `data/ml/quality-labelling-worksheet.md`; the scores go into its CSV
   twin, `data/ml/quality-labels-template.csv`, and the promotion step
   moves them into the corpus. The machine labels are a different kind of
   evidence and are reported apart from a human's; a human pass over the
   same forty-five documents is what turns the corpus into one kind of
   evidence. Owner: Les. Date: open.

Then the `wired` → `adopted` step: name the workflow or agent that reads
the corpus as its source of labelled samples.

## Related

- Plan: `docs/plans/.archive/2026-12-01-corpus-candidate-harvest.md` (still
  `status: active`; its goal text is unreconciled — see the Blocker)
- Integration contract: the phase blocks in that plan, and the block
  above
- Built commit: `c5fb703ed` — `feat(quality): gather the candidate pool`
- Wired commit: `9317823a8` — `feat(quality): the corpus carries machine-drafted labels`
- Agreement figure: `d4fb0ce63` — `feat(quality): the corpus's first inter-annotator agreement figure`
- Audit evidence: `python scripts/audit_orphans.py` — no orphans in
  `mahavishnu/ingesters/code_precision.py`,
  `mahavishnu/ingesters/content_ingester.py` or
  `mahavishnu/ingesters/quality_scorer.py`

## Session-Buddy

- Reflection ID: `01a232f4492c702a8ec7b6f84c3de7ce`
- Saved at: 2026-12-01
