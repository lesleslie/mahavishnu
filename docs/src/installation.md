# Installation

This guide covers how to install and set up Mahavishnu.

## Prerequisites

- Python 3.14 or higher
- pip or uv package manager

## Installing Mahavishnu

### Using uv (recommended)

```bash
uv sync
```

For development dependencies, use:

```bash
uv sync --group dev
```

### Using pip

```bash
python -m venv .venv
source .venv/bin/activate  # On Windows: .venv\Scripts\activate
pip install -e .
```

## Installing with Optional Dependencies

Optional dependency groups cover specific runtime integrations:

```bash
uv sync --group ai             # Pydantic AI adapter
uv sync --group shepherd       # Shepherd worker backend
uv sync --group content-ingest # PDF/EPUB readability extraction
uv sync --group storage-pg     # PostgreSQL pgvector adapter
```

There is **no `sandbox` group** — the E2B sandbox worker was removed in 2026-09
with the rest of the legacy worker backends
(`docs/decisions/2026-09-24-legacy-worker-deprecation.md`). The `gpu` group
exists but is **empty** (since 2026-10-24): the RunPod SDK moved out of the
project, so operators who want the RunPod provider install it themselves with
`uv pip install "runpod>=2.0.0rc1"`.

## Verifying Installation

After installation, you can verify that Mahavishnu is properly installed:

```bash
uv run mahavishnu --help
```
