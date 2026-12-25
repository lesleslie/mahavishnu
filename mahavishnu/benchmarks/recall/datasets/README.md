# Recall benchmark datasets

One JSONL question per line:

```json
{"id": "q1", "query": "...", "expected_ids": ["the-id-the-surface-should-return"]}
```

`smoke.jsonl` is a two-question fixture for proving the runner end to end.
It is **not** a labelled benchmark: `expected_ids` are words, not ids any
surface returns. It is never selected by `--dataset all` and never
publishable as a baseline — name it explicitly (`--dataset smoke`).

The real datasets (LongMemEval for R@5, LoCoMo for R@10) are not fetched
by this repository. Place a `longmemeval.jsonl` / `locomo.jsonl` here (or
point `--dataset-dir` at them) in the same shape. A missing dataset exits
2 with `dataset_fetch_failed`; the runner never skips.
