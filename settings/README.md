# Mahavishnu Configuration Files

This directory contains all YAML configuration files for Mahavishnu.
Run `mahavishnu config validate --strict` to verify all files against the Pydantic schema.

## Files

| File | Purpose | Committed |
|------|---------|-----------|
| `mahavishnu.yaml` | Main application config — all `MahavishnuSettings` fields | Yes |
| `local.yaml` | Local overrides (gitignored) — same structure as `mahavishnu.yaml` | No |
| `models.yaml` | LLM provider and model configuration — its `task_routing` blocks are the live routing | Yes |
| `embeddings.yaml` | Embedding model configuration loaded by `EmbeddingConfig` (settings under the `embeddings:` key) | Yes |
| `agno_teams/*.yaml` | Team configuration files loaded by `mahavishnu team create --config <path-or-name>` | Yes |
| `ecosystem.yaml` | Canonical repository manifest with roles, tags, and descriptions | No (see `ecosystem.yaml.example`; required on first install) |
| `ecosystem.yaml.example` | Template for `ecosystem.yaml` — placeholders only, safe to commit | Yes |
| `registry_metadata.yaml` | Shareable per-repo overlay (phase, provenance, fastmcp_pin, registry notes) | Yes |
| `registry_metadata.local.yaml` | Per-machine overlay (excluded + archived repos with on-disk paths) | No (see `registry_metadata.local.yaml.example`) |
| `registry_metadata.local.yaml.example` | Template for the local overlay | Yes |

## Validation

```bash
# Report-only (no exit code change):
mahavishnu config validate

# Strict mode (exits 1 on any error):
mahavishnu config validate --strict

# Full check including runtime connectivity:
mahavishnu config validate --full
```

## Environment Variables

All `MahavishnuSettings` fields can be overridden via environment variables using the pattern:

```
MAHAVISHNU_{FIELD}=value
MAHAVISHNU_{GROUP}__{FIELD}=value   # nested groups use double underscore
```

Key variables:

| Variable | Default | Description |
|----------|---------|-------------|
| `MAHAVISHNU_AUTH_SECRET` | — | JWT signing secret (min 32 chars, required when auth enabled) |
| `MAHAVISHNU_UNIFIED_VALIDATION_ENABLED` | `false` | Enable strict config validation on startup |
| `RUNPOD_API_KEY` | — | Required before spawning `pool_type=runpod` pools |
| `MAHAVISHNU_MCP_STATE__ENABLED` | `true` | Enable MCP state persistence |
| `MAHAVISHNU_MCP_STATE__FLUSH_INTERVAL_SECONDS` | `60` | Routing buffer flush interval |
