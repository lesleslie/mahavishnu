# Recall benchmark datasets

A dataset is either the harness JSONL or a raw public-dataset JSON file.

## Harness JSONL

One JSON object per line:

```json
{"id": "q1", "query": "...", "expected_ids": ["the-id-the-surface-should-return"]}
```

## Raw public formats (`.json`)

- **LongMemEval** (`longmemeval_oracle.json`, 500 questions): each item's
  `question_id` is the id, `question` the query and `answer_session_ids` the
  expected ids.
- **LoCoMo** (`locomo10.json`): each conversation's `qa` entries become
  questions — id `<sample_id>:<qa index>`, query `question`, expected ids the
  `evidence` dialogue-turn ids (`D1:3`). A question with an empty `evidence`
  list is unlabelled and skipped.

A raw dataset's expected ids belong to its own corpus (LongMemEval haystack
session ids, LoCoMo `dia_id` values). They only score against a surface once
that corpus is indexed into it under the same ids. This harness does not
ingest a corpus, and the live surfaces hold neither dataset's corpus, so
running a raw dataset against them scores 0.000 as a non-measurement — it
must not be published as the baseline.

`smoke.jsonl` is a two-question fixture for proving the runner end to end.
It is **not** a labelled benchmark: `expected_ids` are words, not ids any
surface returns. It is never selected by `--dataset all` and never
publishable as a baseline — name it explicitly (`--dataset smoke`).

The real datasets are not committed by this repository. Place
`longmemeval.json` / `locomo.json` (or the upstream filenames) here, or point
`--dataset` / `--dataset-dir` at them. A missing dataset exits 2 with
`dataset_fetch_failed`; the runner never skips.
