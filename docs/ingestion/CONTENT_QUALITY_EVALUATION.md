# Determining Content Effectiveness for Your Knowledge Base

This guide explains how to evaluate whether specific articles, blogs, or books would be valuable additions to your knowledge ecosystem.

## Overview

Not all content is equally valuable. Before ingesting large amounts of content, you should evaluate:

1. **Relevance**: Does it match your domain/use-cases?
2. **Uniqueness**: Does it duplicate existing knowledge?
3. **Quality**: Is it accurate, comprehensive, well-written?
4. **Freshness**: Is it current or outdated?
5. **Retrievability**: Can it be found when needed?

## Quick Evaluation Methods

> **The `quality` command group has `check` and `fix` only.** The
> `quality analyze-similar` and `quality test-retrieval` commands shown
> in earlier revisions of this document **are not implemented**. The
> methods below are the manual path: run the query through the search
> surface you actually have (Akosha's semantic search, or the
> knowledge base's own query interface) and read the result yourself.

### Method 1: Dry-Run Query Test

Before ingesting, test if content would help:

```bash
# 1. Extract key topics from the article
topics="machine learning architecture, RAG pipelines, vector databases"

# 2. Test if similar content already exists.
#    NOT IMPLEMENTED as a `mahavishnu` command — run the topics
#    through your knowledge base's semantic search and read the
#    similarity of what comes back. If the coverage is already high,
#    consider skipping the article.
```

### Method 2: Sample Query Evaluation

Create test queries that the article should answer:

```python
# article: "Best Practices for Python Async Programming"

# Test queries the article should satisfy:
test_queries = [
    "How to handle async exceptions in Python?",
    "What is asyncio.create_task() used for?",
    "When to use async vs sync in Python?",
    "Best practices for Python async/await patterns",
]

# After ingestion, run each query through the knowledge base's
# search surface and read the results. NOT IMPLEMENTED as a
# `mahavishnu quality test-retrieval` command.
```

**Evaluation Criteria:**

- **Relevance ≥ 0.7**: Content answers the query well
- **Coverage ≥ 3/5**: Article covers most test queries
- **Ranking**: Relevant content appears in top 5 results

### Method 3: Manual Quality Checklist

Use this checklist before ingesting:

```markdown
## Content Quality Checklist

### Relevance (0-25 points)
- [ ] Aligns with your project's domain
- [ ] Covers topics you frequently query
- [ ] Addresses known knowledge gaps
- [ ] Matches your skill level (beginner/intermediate/advanced)

### Uniqueness (0-25 points)
- [ ] Not duplicating existing content (check with a semantic search over the knowledge base)
- [ ] Provides unique perspective/insights
- [ ] Adds new information not covered elsewhere
- [ ] Complements rather than repeats existing knowledge

### Quality (0-25 points)
- [ ] Authoritative source (official docs, reputable blog)
- [ ] Comprehensive coverage of topic
- [ ] Accurate information (no factual errors)
- [ ] Well-structured and readable
- [ ] Includes practical examples/code

### Freshness (0-15 points)
- [ ] Published recently (within 1-2 years)
- [ ] Content still current/valid
- [ ] Not superseded by newer information
- [ ] Version/edition information included

### Retrievability (0-10 points)
- [ ] Has descriptive title
- [ ] Contains keywords you'd search for
- [ ] Uses technical terminology accurately
- [ ] Length appropriate for chunking (500-2000 words)

---
**Total Score: ____ / 100**

**Decision:**
- **≥ 80**: Ingest immediately
- **60-79**: Good candidate, consider after priority content
- **40-59**: May be useful if coverage is poor
- **< 40**: Skip or review carefully before ingesting
```

## Automated Evaluation with Mahavishnu

> **What exists and what does not.** The `quality` command group has
> `check` and `fix` only — it runs Crackerjack's quality checks over a
> path, not over ingested content. The `quality evaluate`,
> `quality test-retrieval` and `quality coverage-report` commands
> described in earlier revisions of this document **are not
> implemented**.
>
> What does exist is the content quality scorer
> (`mahavishnu/ingesters/quality_scorer.py`), which every ingested
> document now passes through. Its report travels with the content into
> Akosha metadata and into the ingestion result. The checklist below
> remains the guide for deciding whether a document is worth ingesting
> at all.

### What the scorer produces

Every ingested document is scored on four dimensions, each 0.0–1.0:

| Metric | What it measures |
|---|---|
| `readability` | Sentence length, paragraph structure, jargon density, formatting |
| `technical_depth` | Code examples, API references, edge cases, architectural discussion |
| `completeness` | Topic coverage, prerequisites, next steps, worked examples |
| `relevance` | How often the text asserts something about a noun, less any negativity |

The `relevance` metric is the one whose calibration against human
labels is measured; see [`data/ml/CORPUS_STATE.md`](../../data/ml/CORPUS_STATE.md)
for what the corpus currently supports and
[`docs/ml/CONTENT_QUALITY_EVAL_RUBRIC.md`](../ml/CONTENT_QUALITY_EVAL_RUBRIC.md)
for the rubric the scorer implements.

**Nothing is rejected on the strength of the score.** The weights are
calibrated against a corpus of ten human-labelled samples, which is a
direction and not a calibration, so the score is recorded and left for
a human to act on.

### Measuring the scorer against the human labels

```bash
# Score the labelled corpus and report each metric's correlation
# with the human labels, per sample.
python scripts/measure-quality-signals.py
```

The output names every sample it could not load, so a damaged corpus
line is visible rather than silently skipped.

## Content Effectiveness Framework

### Domain Alignment Matrix

| Your Domain | High Value | Medium Value | Low Value |
|--------------|-------------|---------------|-------------|
| **Software Development** | Best practices, patterns, architecture | Framework tutorials, opinion pieces | Language syntax, unrelated tools |
| **Data Science/ML** | Math, algorithms, paper implementations | Library tutorials | General tech news, basic concepts |
| **DevOps/SRE** | Monitoring, incident response, CI/CD | Cloud setup guides | Tool marketing, generic tips |
| **Security** | Vulnerabilities, threat models, secure coding | Compliance checklists | Fear-uncertainty articles |
| **Web Development** | API design, frontend architecture | CSS tricks, framework guides | Aesthetic opinions |
| **Career Growth** | Interview prep, negotiation skills | Job posting aggregators | Resignation rants |

### Content Type Effectiveness

| Type | Effectiveness Score | Ingestion Priority |
|-------|-------------------|------------------|
| **Official Documentation** | 95/100 | ⭐⭐⭐ Immediate |
| **Technical Blog Posts** | 85/100 | ⭐⭐ High |
| **Research Papers** | 80/100 | ⭐⭐ High |
| **Stack Overflow Answers** | 70/100 | ⭐⭐ Medium |
| **Tutorial Content** | 75/100 | ⭐⭐ Medium |
| **News Articles** | 50/100 | ⭐ Low |
| **Opinion Pieces** | 45/100 | ⭐ Low |
| **Marketing Content** | 20/100 | ❌ Skip |

### Content Freshness Guidelines

| Age | Action | Notes |
|------|---------|-------|
| **< 6 months** | Ingest freely | Current, likely accurate |
| **6-12 months** | Check for updates | May have minor updates |
| **1-2 years** | Verify currency | Check for newer versions |
| **> 2 years** | Critical review | Likely outdated, skip or verify heavily |
| **> 5 years** | Skip unless historical | Archive only if specifically needed |

## Decision Framework: To Ingest or Not?

### High-Value Indicators (Ingest)

✅ **Relevance**: Content directly addresses your domain

```bash
# Example: You're building RAG systems
article_topics="vector databases, embeddings, semantic search"

# Compare to your queries
your_queries="RAG, vector search, embedding models"

# High overlap? Ingest.
```

✅ **Uniqueness**: Low similarity to existing content

```bash
# Test before ingesting. NOT IMPLEMENTED as a `mahavishnu` command —
# run the candidate's topics through your knowledge base's semantic
# search and read the similarity of what comes back. If it is under
# 0.85 (not too similar), ingest.
```

✅ **Quality**: Authoritative, comprehensive, accurate

- Official documentation (API docs, language specs)
- Peer-reviewed papers
- Reputable technical blogs (companies you respect)
- Well-structured with examples

✅ **Retrievability**: Contains search-friendly keywords

- Technical terms in title/content
- Standard terminology
- Problem/solution format

### Low-Value Indicators (Skip/Review)

❌ **Irrelevance**: Outside your domain/use-cases

```python
# You're doing backend development
# Article: "CSS Animation Techniques"
# Decision: Skip (domain mismatch)
```

❌ **Duplication**: High similarity to existing content

```bash
# A semantic search over the knowledge base shows >0.90 similarity.
# NOT IMPLEMENTED as a `mahavishnu` command.
#
# If a duplicate cluster is found, skip
```

❌ **Poor Quality**: Outdated, inaccurate, superficial

- Marketing fluff without substance
- Outdated versions/tutorials
- Content without examples
- Superficial coverage (mentions but doesn't explain)

❌ **Low Retrievability**: Hard to find via search

- Generic titles ("Introduction to Python")
- Missing keywords
- Poor structure
- Non-standard terminology

## Practical Example Workflows

### Example 1: Evaluate Before Ingesting

```bash
# 1. Found an article on Python async/await
url="https://example.com/python-async-guide"

# 2. Check for similar content first — NOT IMPLEMENTED as a
#    `mahavishnu` command; run the article's topics through the
#    knowledge base's semantic search and read the similarity.
#
#    If low similarity (<0.70), proceed.

# 3. Ingest. The result carries the quality report.
mahavishnu ingest url "$url"
```

### Example 2: Batch Evaluation

```bash
# Ingest a batch of blog posts
mahavishnu ingest batch ai_blogs.txt

# Every ingested document carries its quality report in the Akosha
# metadata and in the ingestion result, so the batch can be reviewed
# before more is ingested. Focus on the areas with low scores.
```

### Example 3: Gap Analysis

```bash
# 1. Evaluate current coverage.
#    NOT IMPLEMENTED as a `mahavishnu quality coverage-report`
#    command — query the knowledge base for the distribution of its
#    content directly.
#
#    What that shows:
#    - category_distribution: {"backend": 45, "frontend": 12, ...}
#    - entropy: 2.1 (out of 3.0 possible)

# 2. Identify gaps
# Gaps: "DevOps" content is low (5% vs 45% backend)

# 3. Target gap areas
# Now search specifically for DevOps content to ingest
```

## Continuous Improvement Loop

```
┌─────────────────────────────────────────────────────────┐
│                                                     │
│   1. Ingest Targeted Content                          │
│          │                                           │
│          v                                           │
│   2. Quality Evaluation (the ingestion report)           │
│          │                                           │
│          v                                           │
│   3. Identify Gaps (query the corpus directly)                 │
│          │                                           │
│          v                                           │
│   4. Target New Content (ingest gap areas)                   │
│          │                                           │
│          └──────────────────────────────────────────────────┘
```

## Metrics Interpretation

> **Which metrics exist.** The scorer produces four, each on a
> **0.0–1.0** scale: `readability`, `technical_depth`, `completeness`
> and `relevance`. The redundancy, retrieval-quality and topic-coverage
> scores described in earlier revisions of this section **are not
> implemented** — they were properties of a scoring system that was
> never built. Read them as the manual judgements they replace.

### The scorer's overall score

**Range: 0.0–1.0**, a weighted mix of readability, technical depth and
completeness.

| Score | Quality | Action |
|-------|---------|--------|
| **0.85-1.0** | Excellent | Maintain current strategy |
| **0.70-0.84** | Good | Target specific improvements |
| **0.55-0.69** | Fair | Review low-scoring areas |
| **< 0.55** | Poor | Reconsider ingestion strategy |

The scorer flags a document below **0.70**. The flag is an observation,
not a verdict: the weights are calibrated against ten human-labelled
samples, so the threshold is a starting point for a human to look at,
not a rule to reject on.

### Relevance

**Range: 0.0–1.0 (higher is better)**

How often the text asserts something about a noun, less any negativity.
A navigation page or a marketing page asserts nothing and scores near
zero; reference prose scores high. This is the metric whose
calibration against human labels is measured — see
[`data/ml/CORPUS_STATE.md`](../../data/ml/CORPUS_STATE.md).

### Uniqueness, retrieval quality and topic coverage — read by hand

These are operator judgements, not outputs of the scorer. Uniqueness is
what a semantic search over the knowledge base shows for the
candidate; retrieval quality is what the knowledge base's own search
returns for the test queries above; topic coverage is what the
distribution of the corpus says. Record them yourself.

## Best Practices

### DO ✅

1. **Evaluate before ingesting**: Use quality checklists to assess value
2. **Start small**: Ingest 10-20 items, evaluate, then scale
3. **Focus on gaps**: Target underrepresented domains
4. **Check freshness**: Prioritize recent content (\<1 year)
5. **Verify quality**: Prefer authoritative sources
6. **Test retrieval**: Validate search actually works
7. **Monitor redundancy**: Regular deduplication checks
8. **Iterate**: Use evaluation metrics to guide future ingestion

### DON'T ❌

1. **Bulk ingest without evaluation**: Large batches may fill KB with low-quality content
2. **Ignore relevance**: Content outside your domain wastes resources
3. **Skip freshness checks**: Old content may be outdated or misleading
4. **Neglect uniqueness**: Duplicates waste storage and confuse search
5. **Assume quality**: Without testing, you can't measure effectiveness
6. **Forget retrievability**: If it can't be found, it's useless
7. **Static strategy**: Regular evaluation and adjustment is essential

## Tools Reference

| Command | Purpose |
|---------|---------|
| `python scripts/eval-content-quality.py` | Validate and summarise the labelled corpus, score it with the shipped scorer, and run the dataset checks |
| `python scripts/measure-quality-signals.py` | Measure the scorer's metrics against the human-labelled corpus |
| `mahavishnu ingest url "..."` | Ingest a webpage; the ingestion result carries the quality report |
| `mahavishnu ingest file "..."` | Ingest a local file; the ingestion result carries the quality report |
| `mahavishnu ingest stats` | Check ingestion system status |
| `mahavishnu quality check --path "..."` | Run Crackerjack's quality checks over a path (code quality, not content quality) |

The `quality evaluate`, `quality test-retrieval`,
`quality analyze-similar` and `quality coverage-report` commands listed
in earlier revisions of this table **are not implemented**.

See [CONTENT_INGESTION_GUIDE.md](CONTENT_INGESTION_GUIDE.md) for ingestion commands.
