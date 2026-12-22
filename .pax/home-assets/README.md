# Home-scoped operator assets

This directory is the tracked source of truth for the operator assets that must
exist in the user's home across every repository. It is copied to the home
scope by `scripts/publish_home_assets.py`; nothing here is symlinked.

| Tracked source | Home destination |
|---|---|
| `AGENTS.md` | `~/.agents/AGENTS.md` |
| `agents/` | `~/.agents/agents/` |
| `skills/` | `~/.agents/skills/` |
| `pax/hooks/` | `~/.config/pydantic-ai-pax/hooks/` |
| `pax/plugins/` | `~/.config/pydantic-ai-pax/plugins/` |
| `pax/penny-pax-launch.py` | `~/.local/bin/penny-pax-launch.py` |
| `pax/spinners.json` | `~/.config/pydantic-ai-pax/spinners.json` |

`manifest.json` carries the machine-readable mapping, including exclude
patterns for runtime state (`pax/hooks/state/**`, `__pycache__/**`, backups,
and the skills `.archive/`).

The Pax customisation layer (Penny launcher, plugins, spinners, hooks) is
documented in [`pax/README.md`](pax/README.md).

## Commands

```sh
# Compare home against the tracked manifest (default; writes nothing)
uv run python scripts/publish_home_assets.py --check

# Preview the copy
uv run python scripts/publish_home_assets.py --dry-run

# Copy tracked assets to home
uv run python scripts/publish_home_assets.py --publish
```

The publisher never follows symlinks, never deletes target files, and never
commits or pushes. Files at the target that the manifest does not own are
reported as `target-only` and left in place.

Repository-owned agents in `.agents/agents/` are published separately with
`scripts/publish_agents.py` (defaults: `.agents/agents/` → `~/.agents/agents/`).
