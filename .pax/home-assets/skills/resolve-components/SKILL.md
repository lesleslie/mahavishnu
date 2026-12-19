---
name: resolve-components
description: Use when understanding Oneiric resolver decisions or debugging component resolution. Use when user asks why a specific component was selected, needs to debug shadowed candidates, or wants to understand resolver precedence.
---

# Resolve Components

## Overview

Oneiric's **deterministic resolver** selects one component per `(domain, key)`
pair. Candidates register against a key, and the winner is chosen by a
**descending lexicographic score** — so resolution is deterministic and every
decision can be traced.

> **Source of truth:** the canonical contract is
> `docs/RESOLUTION_LAYER_SPEC.md` in the oneiric repository
> (`role: canonical`, `status: active`, topic `resolver`). The canonical API
> is `oneiric/core/resolution.py`. **If this skill and that spec disagree,
> the spec is correct** — and so is the source file.

**Core principle:** Resolution is deterministic and explainable. Every decision
has a traceable path.

## Available MCP Servers

| Server | Port | Relevant Tools |
|---|---|---|
| oneiric | 8000 by default; deployed at 9999 via `ONEIRIC_MCP_HTTP_PORT` | `mcp__oneiric__oneiric_list_adapters(domain, category)`, `mcp__oneiric__oneiric_get_adapter(domain, key, provider, version)`, `mcp__oneiric__oneiric_get_adapter_health(...)`, `mcp__oneiric__oneiric_list_adapter_versions(...)` |
| mahavishnu | 8680 | `mcp__mahavishnu__mahavishnu_list_repos` (repo catalog) |

## Resolver Precedence

Applied in order for each `(domain, key)` — highest wins:

| Tier | Mechanism | Example | Precedence |
|---|---|---|---|
| **1. Explicit override** | `ResolverSettings.selections[domain][key]` names a provider | `ResolverSettings(selections={"adapters": {"database": "postgres"}})` | Highest |
| **2. Capability coverage** | count of requested capabilities satisfied | `metadata={"capabilities": ["read", "write"]}` | High — only differentiates when `require_all=False` |
| **3. Priority** | `Candidate.priority`, higher wins | `Candidate(priority=100)` | Medium |
| **4. Stack level** | `Candidate.stack_level`, higher wins | `Candidate(stack_level=10)` | Low |
| **5. Registration order** | `registry_sequence`, **last registered wins** | register `"a"` then `"b"` → `"b"` wins | Lowest |

**Key principles:**

- Higher tiers always override lower tiers. An explicit selection beats
  everything.
- With `require_all=True` (the default), candidates that lack any requested
  capability are **excluded before ranking** — so tier 2 does not
  differentiate among the survivors.
- With `require_all=False`, candidates are **ranked** by coverage, and
  coverage is compared *before* priority. A candidate with lower priority but
  broader coverage wins.
- Registration order resolves **last registered wins**. Concurrent
  registration of equal-priority candidates has an order-dependent winner.

> **Note on tier 2.** The spec's precedence list currently names four tiers
> and omits capability coverage; the code implements it, and it ranks above
> priority. This table follows the **code**, and the spec is being amended to
> match (oneiric plan
> `docs/plans/2026-10-29-resolver-precedence-contract-and-empty-result-explanation.md`,
> Task 1). Where the spec does speak, it wins.

## Quick Reference

```python
from oneiric.core.resolution import (
    Candidate,
    CandidateRegistry,
    CandidateSource,
    Resolver,
    ResolverSettings,
)

# 1. Explain a resolution decision
registry.explain("adapters", "database")

# 2. View all candidates, including shadowed ones
registry.list_active("adapters")
registry.list_shadowed("adapters")

# 3. Resolve the winner
registry.resolve("adapters", "database")

# 4. Force a specific provider via settings
registry = CandidateRegistry(
    ResolverSettings(selections={"adapters": {"database": "postgres"}})
)
```

## Implementation

### Step 1: Understand Resolution Flow

```python
from oneiric.core.resolution import (
    Candidate,
    CandidateRegistry,
    CandidateSource,
)

registry = CandidateRegistry()

# Register multiple candidates for the same (domain, key).
# Higher priority wins; on a tie, the LAST registered wins.
registry.register_candidate(
    Candidate(
        domain="adapters",
        key="database",
        provider="postgres",
        priority=10,
        factory=lambda: None,
        source=CandidateSource.MANUAL,
    )
)
registry.register_candidate(
    Candidate(
        domain="adapters",
        key="database",
        provider="sqlite",
        priority=5,
        factory=lambda: None,
        source=CandidateSource.MANUAL,
    )
)

resolved = registry.resolve("adapters", "database")
# Returns the "postgres" candidate (higher priority).
```

The scoring is a tuple compared lexicographically, highest first:

```python
score = (override_score, capability_score, priority, stack_level, registry_sequence)
```

### Step 2: Explain Resolution Decisions

`explain()` returns a `ResolutionExplanation` with the full ordered list and
the reason each candidate placed where it did.

```python
explanation = registry.explain("adapters", "database")

explanation.domain    # "adapters"
explanation.key       # "database"
explanation.winner    # the selected Candidate, or None
explanation.ordered   # list[CandidateRank], best first
```

Each `CandidateRank` carries:

- `candidate` — the `Candidate` itself
- `score` — the 5-tuple above
- `reasons` — list of human-readable strings, e.g.
  `["priority=10", "stack_level=0", "registration_order=1"]`
- `selected` — bool, true for exactly one entry (the winner)

`as_dict()` serializes the whole thing:

```python
explanation.as_dict()
# {
#   "domain": "adapters",
#   "key": "database",
#   "ordered": [
#     {"provider": "postgres", "score": (0, 0, 10, 0, 1),
#      "selected": True, "reasons": ["priority=10", ...]},
#     ...
#   ],
# }
```

`score` is a **tuple** in Python (it becomes a JSON array under
`json.dumps`). When a selection override is configured, the matching
candidate's reasons also include `matched selection override <provider>`.

**Via CLI:**

```bash
oneiric explain database --domain adapters
```

`key` is positional; `--domain` defaults to `adapter`. The command prints the
`as_dict()` payload as JSON.

### Step 3: Identify Shadowed Candidates

A shadowed candidate lost resolution but stays registered for introspection.

```python
for candidate in registry.list_shadowed("adapters"):
    print(f"{candidate.provider}: priority={candidate.priority}")
```

**Understanding shadowing:**

- Higher-scoring candidates shadow lower-scoring ones.
- Shadowed candidates are never selected unless higher tiers intervene.
- An explicit selection in `ResolverSettings.selections` ignores priority
  and shadowing.

### Step 4: Debug Resolution Conflicts

There is no separate conflicts API — use `explain()`, which ranks every
candidate and records the reason for each placement.

```python
explanation = registry.explain("adapters", "database")
for rank in explanation.ordered:
    status = "SELECTED" if rank.selected else "shadowed"
    print(f"{rank.candidate.provider}: {status} — {rank.reasons}")
```

| Conflict Type | Symptom | Resolution |
|---|---|---|
| **Same priority** | Winner depends on registration order | Raise the intended candidate's priority, or set an explicit selection |
| **Registration order** | A later registration displaces an earlier one | Expected behavior — set `priority` to make the intent explicit |
| **Override names an unregistered provider** | Override matches nothing; normal ranking applies | Every candidate's reasons show `selection override prefers <name>` (rather than `matched selection override <name>`) — register the provider or drop the override |
| **Capability filter excludes everything** | `resolve()` returns `None` | The candidates were filtered out before ranking — check `metadata["capabilities"]` |

### Step 5: Control Resolution Behavior

**Explicit override (highest precedence):**

```python
settings = ResolverSettings(
    selections={"adapters": {"database": "postgres"}}
)
registry = CandidateRegistry(settings)

# Read the configured selection back:
settings.selection_for("adapters", "database")  # "postgres"
```

Selections are read from settings — there is no `select()` or
`clear_selection()` method on the registry. To change a selection, build a
new `ResolverSettings`.

**Priority:**

```python
registry.register_candidate(
    Candidate(
        domain="adapters",
        key="database",
        provider="postgres",
        priority=100,
        factory=PostgresAdapter,
        source=CandidateSource.LOCAL_PKG,
    )
)
```

There is **no `@priority` decorator** and no `oneiric.core.priority` module.
Priority is a plain field on `Candidate`.

For package-based discovery, `register_pkg` sets the priority for candidates
that do not carry one:

```python
from oneiric.core.resolution import register_pkg

register_pkg(registry, package_name="my-adapter", path=..., candidates=[...])
```

`infer_priority(package_name, path)` derives a priority from the package name
or path when one is not supplied.

**Capability-based selection:**

```python
# Only candidates supporting BOTH capabilities survive.
winner = registry.resolve(
    "adapters", "database", capabilities=["transactions", "async"]
)

# Rank by coverage instead of excluding.
winner = registry.resolve(
    "adapters", "database", capabilities=["transactions", "async"],
    require_all=False,
)
```

## Resolution Patterns

### Pattern 1: Environment-Based Selection

```python
if os.getenv("ENV") == "development":
    settings = ResolverSettings(
        selections={"adapters": {"database": "sqlite"}}
    )
else:
    # No override — priority decides.
    settings = ResolverSettings()
registry = CandidateRegistry(settings)
```

### Pattern 2: Capability-Based Selection

```python
registry.register_candidate(
    Candidate(
        domain="adapters",
        key="database",
        provider="postgres",
        metadata={"capabilities": ["transactions", "async"]},
        factory=PostgresAdapter,
        source=CandidateSource.LOCAL_PKG,
    )
)

winner = registry.resolve(
    "adapters", "database", capabilities=["transactions"]
)
```

### Pattern 3: Staged Priority

```python
registry.register_candidate(
    Candidate(domain="adapters", key="database", provider="production_db",
              priority=100, factory=ProdAdapter, source=CandidateSource.LOCAL_PKG)
)
registry.register_candidate(
    Candidate(domain="adapters", key="database", provider="test_db",
              priority=1, factory=TestAdapter, source=CandidateSource.LOCAL_PKG)
)
```

## Common Mistakes

| Mistake | Symptom | Fix |
|---|---|---|
| **Assuming first-registered wins** | Wrong component selected | Registration order is the *lowest* precedence and resolves **last registered wins**. Set `priority` to be explicit. |
| **Ignoring capability filtering** | `resolve()` returns `None` | With `require_all=True` (default), candidates lacking a requested capability are excluded before ranking. |
| **Same priority across candidates** | Winner depends on registration order | Raise the intended candidate's priority, or set an explicit selection. |
| **Not checking shadowing** | Component never selected | `registry.list_shadowed(domain)` shows every candidate that lost. |
| **Override names an unregistered provider** | Override appears to do nothing | It matched no candidate, so normal ranking applied. |
| **Assuming a `@priority` decorator exists** | ImportError | There is none. Use `Candidate(priority=...)`. |
| **Importing `oneiric.core.resolver`** | ImportError | The module is `oneiric.core.resolution`. |

## Example Workflows

**Debugging Unexpected Selection:**

```python
# "Why is it using sqlite instead of postgres?"

explanation = registry.explain("adapters", "database")
for rank in explanation.ordered:
    print(rank.candidate.provider, rank.selected, rank.reasons)

# If the reasons mention a selection override, the override won.
# Otherwise the highest-priority candidate won, and every other
# candidate's reason shows the priority it lost on.
```

**Viewing All Candidates:**

```python
print("Active:")
for candidate in registry.list_active("adapters"):
    print(f"  {candidate.provider} priority={candidate.priority}")

print("Shadowed:")
for candidate in registry.list_shadowed("adapters"):
    print(f"  {candidate.provider} priority={candidate.priority}")
```

**Verifying Precedence Holds:**

```python
registry = CandidateRegistry()
for provider, priority in [("low", 1), ("high", 100), ("medium", 50)]:
    registry.register_candidate(
        Candidate(domain="adapters", key="database", provider=provider,
                  priority=priority, factory=lambda: None,
                  source=CandidateSource.MANUAL)
    )

assert registry.resolve("adapters", "database").provider == "high"
assert registry.explain("adapters", "database").ordered[0].candidate.provider == "high"
```

## Related

- **Spec:** `oneiric/docs/RESOLUTION_LAYER_SPEC.md` — canonical contract
- **Implementation:** `oneiric/oneiric/core/resolution.py`
- **Config:** `oneiric/oneiric/core/config.py`, and the `configure-oneiric` skill
