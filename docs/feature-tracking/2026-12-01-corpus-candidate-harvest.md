---
name: corpus-candidate-harvest
status: built
date: 2026-12-01
last_reviewed: 2026-12-01
owner: mahavishnu core
role: canonical
---

# Feature: corpus-candidate-harvest

**Owner:** mahavishnu core
**Created:** 2026-12-01
**Last updated:** 2026-12-01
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
  `docs/plans/2026-12-01-corpus-candidate-harvest.md`.

## State — pick one

- [x] **built** (code merged, no callers wired)
- [ ] **wired** (entry-point exists; integration contract executed end-to-end)
- [ ] **adopted** (in active use by ≥1 user/workflow/agent)

The harvest half has run end to end — 45 candidates are on disk. The
promotion half has not: no candidate carries a label, so nothing has ever
been promoted, and the corpus is still the ten samples it was.

## Wiring checklist

- [x] Entry point registered (CLI command / MCP tool / FastAPI route / handler)
- [x] Trigger path identified (who calls this, and from where)
- [x] Returns / state updates land in expected destination
- [x] End-to-end smoke check documented (one command that proves it works)
- [ ] Observability hook in place (log/metric/trace)
- [x] Rollback signal defined

## Built (yes/no)

yes — `c5fb703ed`.

## Wired (yes/no)

no — the promotion half has never run. It runs for the first time when
the first candidate is labelled.

- **Entry points**: `scripts/harvest-quality-candidates.py` (fetch and
  render) and `scripts/promote-quality-candidates.py` (promote), both
  with a `main()` and a shebang.
- **Trigger path**: a human runs the harvester; a human runs the
  promoter with the annotator's filled CSV. There is no automatic caller,
  and there is not meant to be one — the labelling is the judgement.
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
- **Observability**: the harvest prints every URL it fetched with its
  character count and every seed it skipped with the reason; the
  promotion prints how many candidates it promoted and lists every
  refusal with its reason, and exits non-zero when there are any.
- **Rollback signal**: a corpus record whose aggregate label disagrees
  with the mean of its own dimension scores. The promotion step refuses
  that record on the way in, and the harness's dataset check reports it
  on the way out.

## Blocker

Nothing is labelled. The pool holds 45 candidates with empty label
slots, and the labelling — five dimension scores, an aggregate label and
a note each — is a human judgement, not a script's. Until it happens the
corpus stays at ten samples, and every correlation measured against it
still rests on ten points.

## Next action

Les labels the 45 candidates. The worksheet is
`data/ml/quality-labelling-worksheet.md`; the scores go into
`data/ml/quality-labelling-worksheet.md`'s CSV twin,
`data/ml/quality-labels-template.csv`, and the promotion step moves them
into the corpus. Owner: Les. Date: open.

## Related

- Plan: `docs/plans/2026-12-01-corpus-candidate-harvest.md`
- Integration contract: the phase blocks in that plan
- Audit evidence: `python scripts/audit_orphans.py` — no orphans in
  `mahavishnu/ingesters/code_precision.py`,
  `mahavishnu/ingesters/content_ingester.py` or
  `mahavishnu/ingesters/quality_scorer.py`

## Session-Buddy

- Reflection ID: `01a232f4492c702a8ec7b6f84c3de7ce`
- Saved at: 2026-12-01
