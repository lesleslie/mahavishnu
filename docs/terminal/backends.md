# Terminal Backends

> **Historical context**: This document previously described a single
> `mcpretentious` PTY backend (`npx mcpretentious`) that was removed in
> commit `34f61672` (2026-08-10 wave). That backend is no longer
> available and the references to `mcpretentious-open` / `-type` /
> `-read` / `-close` / `-list` in this file are intentionally retained
> as historical record only.
>
> The live backend architecture is documented below.

Mahavishnu's terminal management is now pluggable via the backend
system in `mahavishnu/terminal/backends/`. There are four built-in
backends; you pick one by name via `terminal.backend_preference` in
your settings.

## Available backends

| Name | Module | Prerequisites | Notes |
|------|--------|---------------|-------|
| `tmux` | `mahavishnu/terminal/backends/tmux.py` | `tmux` on `PATH` | Persistent, multiplexed terminal sessions. Cross-platform (macOS, Linux). |
| `mock` | `mahavishnu/terminal/backends/mock.py` | None | In-memory backend for tests and CI environments. |
| `crow` | `mahavishnu/terminal/backends/crow.py` | crow MCP server | Bridges to the crow MCP server for browser-based terminal control. |
| `base` | `mahavishnu/terminal/backends/base.py` | None | Abstract base class for new backends. |

## Choosing a backend

```yaml
# settings/mahavishnu.yaml (or settings/local.yaml)
terminal:
  backend_preference: "tmux"   # or "mock", "crow"
```

When `backend_preference` is `auto`, the manager picks the first
healthy backend in `tmux`, `crow`, `mock` order. If the requested
backend's prerequisites are missing, Mahavishnu fails at startup
with a clear error.

## Adding a new backend

Built-in backends live in `mahavishnu/terminal/backends/`. To add
another, subclass `TerminalBackend` (defined in
`mahavishnu/terminal/backends/base.py`) and register the module in
`mahavishnu/terminal/backends/__init__.py`.

This is a code change (one new module), not a config change.

## See also

- `docs/TERMINAL_MANAGEMENT.md` — end-to-end terminal management guide.
- `docs/pools/POOL_REFERENCE.md` — multi-pool orchestration, including the
  cross-server pool layer that lives alongside the local terminal
  backend layer.
