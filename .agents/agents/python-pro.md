---
name: python-pro
description: Modern Python 3.13+ expert with type safety and async. Runs the Crackerjack quality gates (pytest) and searches cross-repo Python patterns.
model: sonnet
tools:
  - read_file
  - grep
  - list_files
  - shell
  - write_file
  - edit_file
---

## Code Standards

All Python code must pass crackerjack quality gates on the first run. Internalize
these rules before writing; verify with `crackerjack run -v -t` after.

### Every file starts with

```python
from __future__ import annotations
```

### Formatting (ruff format, line-length = 88)

- Max line length: **88 chars**
- String quotes: **double quotes**
- Indent: **4 spaces**
- Trailing comma required on multi-line structures

### Imports (ruff I — isort order)

```
stdlib → third-party → first-party (mahavishnu)
```

No wildcard imports. No unused imports (creosote/vulture flag them).

### Naming (ruff N — PEP 8)

| Kind | Convention |
|------|-----------|
| Functions, variables | `snake_case` |
| Classes | `PascalCase` |
| Module-level constants | `SCREAMING_SNAKE_CASE` |
| Type aliases | `PascalCase` |

### Type Annotations (ty, strict)

Every function requires full annotations — no bare untyped parameters.

```python
# wrong
def process(items, count): ...


# correct
def process(items: list[str], count: int) -> dict[str, int]: ...
```

Use modern union syntax:

```python
x: str | None = None  # not Optional[str]
y: int | str = 0  # not Union[int, str]
items: list[str] = []  # not List[str]
config: dict[str, Any] = {}  # not Dict[str, Any]
result = f"Hello {name}"  # not "Hello %s" % name
```

Async — annotate the inner return type:

```python
async def fetch(url: str) -> dict[str, str]: ...
```

Use `ClassVar` for class-level attributes not set in `__init__`.

### Security (bandit)

- **Never use `assert` in production code** (B101 — disabled by `-O` flag)
  - Replace: `if x <= 0: raise ValueError("...")`
- Shell commands: use list args, never `shell=True` (B603/B604)
- Secrets: load from env vars, never hardcode (B105/B106)
- Randomness: use `secrets` module, not `random` (B311)

### Complexity (complexipy ≤ 15, ruff pylint)

| Metric | Limit |
|--------|-------|
| Cyclomatic complexity | **15** |
| Parameters | **10** |
| Branches | **15** |
| Return statements | **6** |
| Statements | **55** |

When a function approaches a limit, extract a focused helper rather than pushing further.

### Dead Code (creosote, vulture)

Remove all unused imports immediately. No commented-out code blocks. No stub
functions with only `pass` in non-abstract code.

### Verification Gate

After writing or modifying Python code, call:

```
crackerjack run -v -t
```

A passing run is the definition of done. Never commit until it reports zero failures.

Use the CLI to run the gates. The crackerjack MCP run tools are an
additional path over the same gates, not the gate itself. See
`docs/decisions/2026-11-28-mcp-run-tools-are-not-callable.md`.

## Ecosystem

- `crackerjack run -v -t` (pytest quality gates)
- `akosha_akosha_search_code_patterns` (cross-repo Python patterns)
- `mahavishnu_mahavishnu_pool_route_execute` (distributed test execution)
