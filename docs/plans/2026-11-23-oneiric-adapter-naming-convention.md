---
status: complete
role: canonical
kind: plan
date: 2026-11-23
last_reviewed: 2026-12-27
topic: oneiric-adapter-naming
title: "Oneiric Adapter Naming Convention"
requirements:
  - id: REQ-ADAPTERNAME-001
    title: "Adapter is a reserved word; registration is the marker"
    implementation_repo: mahavishnu
  - id: REQ-ADAPTERNAME-002
    title: "A registered adapter lives at the canonical path with a matching category"
    implementation_repo: mahavishnu
  - id: REQ-ADAPTERNAME-003
    title: "A registered adapter's class is named *Adapter"
    implementation_repo: oneiric
  - id: REQ-ADAPTERNAME-004
    title: "Modules that adapt but do not register are renamed for what they adapt"
    implementation_repo: mahavishnu
  - id: REQ-ADAPTERNAME-005
    title: "The terminal family is backends, not adapters"
    implementation_repo: mahavishnu
  - id: REQ-ADAPTERNAME-006
    title: "Component shells are components; unification is deferred"
    implementation_repo: mahavishnu
  - id: REQ-ADAPTERNAME-007
    title: "The naming checker covers the fleet and stays under the audit budget"
    implementation_repo: mahavishnu
  - id: REQ-ADAPTERNAME-008
    title: "The checker gates the fleet once the residue is cleared"
    implementation_repo: mahavishnu
authorization: authorized
---

# Oneiric Adapter Naming Convention

> **Bifrost adapter retired 2026-11-28.** The Bifrost gateway was shut down on
> 2026-11-27 and is no longer used by the fleet. Three places in this plan
> named the adapter it deletes; all three are corrected as of 2026-11-29:
>
> - The catalogue table (§4.8) listed
>   `oneiric/adapters/llm/bifrost.py` / `BifrostLLMRouter` as "a router,
>   registered as `bifrost`". That module goes with the gateway.
> - The rename list (Phase 6, task 3) mapped `BifrostLLMRouter` →
>   `BifrostLLMAdapter`. There is nothing to rename; the adapter is removed.
>   The native routing service that replaces it takes the same seat under the
>   naming rule in REQ-ADAPTERNAME-003, with a name that describes what it
>   routes rather than what it replaced.
> - The migration checklist (Phase 7) listed
>   `oneiric/adapters/llm/{provider,anthropic,bifrost,fallback}.py`. The
>   `bifrost` entry is dropped.
>
> `docs/decisions/2026-11-27-native-llm-routing-service.md` rule 10 governs
> the deletion. — Implementation Plan

> **For agentic workers:** implement task by task. Each phase carries its
> own Integration Contract; a phase is not done until its contract fields
> name a concrete entry point, a destination, and a check.

**Goal:** Reserve the word "adapter" in the Bodai fleet for exactly one
thing — a registered Oneiric adapter — and rename the 144 modules that
currently borrow the word for something else.

**Architecture:** Oneiric already owns a coherent adapter convention
(`oneiric/adapters/<category>/<provider>.py`, class `<Provider><Category>Adapter`,
`AdapterMetadata` carrying `category` and `provider`). The convention was
never missing; it was never written down, and only 69 of 686 adapter-shaped
modules follow it. This plan writes the convention down, measures the fleet
against it with a checker, and drives the residue to zero without renaming
anything that is already correct.

**Tech Stack:** Python 3.14, `tomllib` (entry points), `PyYAML` (manifest),
`pytest` (checker tests), Ruff/ty (repo quality gates).

**Spec:** This document is the spec. The rule it states is §5.

## Global Constraints

- **Scope is derived, not declared** (`scripts/audit_adapter_naming.py`):
  every repository in the ecosystem manifest that could carry an adapter
  is in scope — one that registers the `oneiric.adapters` entry-point
  group, one whose package carries an `adapters/` directory, or one with
  a module whose name borrows the word. The `*-mcp` servers are
  oneiric-based and may legitimately grow one, so they come into scope
  the moment they do. A list of names would be a snapshot of the fleet,
  and it would also carry the names of repositories that exist on one
  machine only.
- **Never push to origin.** Commits are local; the operator pushes.
- **One repo per commit.** A rename that spans repos is several commits.
- **No `Co-Authored-By` trailer.** Author email `les@wedgwoodwebworks.com`.
- **`audit_*.py` scripts must run in under 60 s**
  (`docs/decisions/wire-up-contract.md`). The checker measures 3.1 s.
- **No behaviour change.** Every rename in this plan is a rename. The one
  exception is Phase 3's settings key and MCP tool names, which are
  operator-visible and are called out individually.

## Review Focus

Five input classes the convention implies but no phase's own tests
exercise. Each line below names the condition and the behaviour a
reasonable person expects; each has a test attached to the phase that
owns the code.

1. **A module named `*adapter*` that registers but sits at the wrong depth.**
   It is still an adapter — the registry wins over the directory — and the
   checker must flag the path (R1), not silently accept it.
2. **A directory named `adapters/` that registers nothing.** Every module in
   it is misnamed, but no single module is *wrong*; the directory is. The
   checker must flag the directory (R7), not the modules.
3. **A category directory holding both an adapter and its private helper**
   (`oneiric/adapters/vector/agentdb.py` beside `vector/hot_store.py`).
   The helper is not a violation; the directory is claimed correctly.
4. **A substrate adapter.** Oneiric registers its own adapters in
   `builtin_adapter_metadata()`, not through an entry point, so a scan
   that only reads entry points sees 3 adapters fleet-wide instead of 69.
5. **A test named after its subject.** `test_eventbridge_adapter.py` is
   renamed when `eventbridge_adapter.py` is, and is not itself a provider.

______________________________________________________________________

## 1. Outcome

`python scripts/audit_adapter_naming.py` exits 0 across the fleet, and a
reader of any module in any of the eight in-scope repos can tell from its
name whether it is an Oneiric adapter — because the name says so, and
because the checker proves it.

The artifact that proves it: `scripts/audit_adapter_naming.py --json`
reports `violations: 0`.

## 2. Goals

1. State the convention in one place, in a form a reader can check a
   module against without running anything.
2. Measure the fleet against it, with a checker that finishes in under
   the 60-second audit budget.
3. Rename every module that borrows "adapter" without registering, so the
   word becomes a reliable signal — 35 product modules and 25 test modules
   today, plus 281 tests a reviewer must judge by hand.
4. Move the three registered fleet adapters onto the canonical path, so
   the convention's own example is correct.
5. Rename the 29 directories that claim the adapter path and register
   nothing.
6. Leave the gate on, so the convention does not rot.

## 3. Non-Goals

1. **Unifying the five component shells.** Each repo's `shell/` package
   becomes `shell/component.py` in this plan. The *shared base* — one
   implementation in oneiric, five thin subclasses — is a separate plan
   (see §7 Phase 4 and the Deferred section).
2. **Promoting every local wrapper into the Oneiric registry.** Only
   `PgvectorAdapter` is a promotion candidate in this plan (Phase 5.3);
   the rest are renames. Promotion is a behavioural change with a
   dependency footprint, and it belongs in a plan of its own.
3. **Renaming Oneiric's adapter classes to a stricter form.** Oneiric's
   existing class names are inconsistent with each other in a *human*
   way (`PostgresDatabaseAdapter`, `AWSSecretManagerAdapter`,
   `HTTPSUploadAdapter`). The mechanically checkable part — the `*Adapter`
   suffix — holds for 61 of 65. The rest is style, not signal.
4. **Changing the entry-point group name.** `oneiric.adapters` stays.
5. **Touching the `*-mcp` servers.** Out of scope by construction.

## 4. Current Findings

All numbers below are produced by `scripts/audit_adapter_naming.py`
against the eight in-scope repos at commit `d3b9a634d`. Reproduce with:

```bash
.venv/bin/python scripts/audit_adapter_naming.py --report-only
```

### 4.1 The convention already exists, in one repo

Oneiric's own tree is the reference implementation:

```
oneiric/adapters/<category>/<provider>.py
```

21 category directories, 65 modules carrying an `AdapterMetadata`
assignment, class named `<Provider><Category>Adapter`
(`oneiric/adapters/database/postgres.py` → `PostgresDatabaseAdapter`).
`AdapterMetadata.category` equals the containing directory in **65 of 65**
cases — zero mismatches. This is not a proposal; it is a description of
what one repo already does.

### 4.2 The fleet does not follow it

| | Count |
|---|---|
| Repos in scope | 8 |
| Adapter-shaped modules examined | 693 |
| Registered Oneiric adapters | 69 |
| Modules that borrow the word "adapter" without registering | 59 (34 product, 25 test) |
| Tests carrying the word whose subject a reviewer must identify | 281 |
| Modules under an `adapters/` directory at the wrong depth | 83 |
| Category directories claiming the adapter path with nothing registered | 29 (109 modules) |
| Registered adapters at a non-canonical path | 3 |
| Registered adapters whose class is not `*Adapter` | 4 |

Re-measured 2026-11-28: 693 adapter-shaped modules, 69 registered, and
248 modules with at least one violation (R1 3, R2 83, R3 4, R4 59, R6 3,
R7 109). These counts are a snapshot of a fleet that keeps growing, not
a target: the plan's exit criteria are the rule counts reaching zero.

### 4.3 Three registered adapters sit at the wrong path

| Module | Registered as | Problem |
|---|---|---|
| `mahavishnu/engines/prefect_adapter_impl.py` | `prefect` | wrong path, `_impl` suffix, category `orchestration` does not match the directory |
| `mahavishnu/engines/agno_adapter_impl.py` | `agno` | as above |
| `mahavishnu/core/adapters/worker.py` | `worker` | wrong path, category `orchestration` does not match the directory |

These three are the *only* R1/R6 violations in the fleet. Everything else
is unregistered residue or a directory that lies.

### 4.4 Twenty-nine directories claim the adapter path and register nothing

| Repo | Directories | What they actually hold |
|---|---|---|
| `crackerjack` | 5 | per-language backends: `ai`, `kotlin`, `python`, `swift`, `web` |
| `fastblocks` | 11 | template and asset generators: `templates`, `icons`, `fonts`, `images`, `sitemap`, `routes`, `app`, `admin`, `auth`, `style`, `oneiric` |
| `splashstand` | 11 | schema models and page kinds: `schemas`, `app`, `admin`, `pwa`, `auth`, `captcha`, `analytics`, `mail`, `marketing`, `messaging`, `social` |
| `mahavishnu` | 1 | `adapters/ai` — a Pydantic-AI agent wrapper |
| `oneiric` | 1 | `adapters/observability` — support modules for the `monitoring` category |

Ten directories named `adapters/` across the fleet, meaning at least five
different things. This is the actual problem. A suffix rule would not have
found it.

### 4.5 Two repos run their own registry, under the same word

`fastblocks` has an `AdapterRegistry` (`fastblocks/mcp/registry.py`), and
`splashstand/mcp/adapter_tools.py` drives it through a
`splashstand_configure_adapter` MCP tool. That registry configures
fastblocks' own pluggable template, icon and font providers — a genuine
adapter pattern, but a **local** one, with no connection to the Oneiric
registry.

So the fleet has three different things called an adapter:

1. **Oneiric adapters** — registered, substitutable, cross-component. 69.
2. **Local registry adapters** — fastblocks' and splashstand's own
   pluggable providers. The word is defensible; the *top-level
   `adapters/` directory* is not, because it reads as Oneiric's.
3. **Everything else** — wrappers, publishers, stores, backends, shells.
   60 modules, and the word is wrong in all of them.

This plan renames (2) to `providers/` / `ProviderRegistry` and (3) to what
each thing actually is. The operator owns fastblocks and splashstand and
has agreed to the MCP tool rename, so this part of the plan is in scope —
see §11.

### 4.6 The terminal family is mahavishnu-only

```
mahavishnu/terminal/adapters/{base,crow,mock,tmux}.py
```

Measured across the fleet: no repo outside mahavishnu imports
`mahavishnu.terminal` (zero hits). Raw subprocess/pty sites outside
mahavishnu: crackerjack 6, session-buddy 2, oneiric 0, akosha 0 — all
plain `subprocess`, none wanting a PTY session manager.

`TerminalAdapter` also does not satisfy the Oneiric `OneiricAdapter`
Protocol (`oneiric/adapters/protocol.py`): it has no `metadata`, no
`init()`, no `health()`, no `cleanup()`. It is a **backend**, and it is
mahavishnu's.

### 4.7 The component shells are a different family

Five repos carry a `shell/adapter.py`:

```
mahavishnu/shell/adapter.py     oneiric/shell/adapter.py
crackerjack/shell/adapter.py     session_buddy/shell/adapter.py
akosha/shell/adapter.py
```

Each is a component's interactive REPL (`MahavishnuShell`, `OneiricShell`,
`CrackerjackShell`, `SessionBuddyShell`, `AkoshaShell`) with a banner, a
component namespace, magics, and session-start events. They are **not**
terminal adapters and **not** Oneiric adapters. They are the same shape
five times — which makes them a genuine shared abstraction and a separate
project.

### 4.8 Oneiric classes break the suffix rule

| Module | Class | Note |
|---|---|---|
| `oneiric/adapters/llm/provider.py` | `OpenAICompatibleProvider` | a transport, registered as `openai-compatible` |
| `oneiric/adapters/llm/anthropic.py` | `AnthropicLLM` | a transport, registered as `anthropic` |
| ~~`oneiric/adapters/llm/bifrost.py`~~ | ~~`BifrostLLMRouter`~~ | **removed with the gateway (2026-11-28)** — the module is deleted, so there is nothing to rename |
| `oneiric/adapters/llm/fallback.py` | `FallbackChain` | a chain, registered as `fallback` |

The `llm` category conflates transports with routers and chains. All of
them carry `AdapterMetadata` and all of them are registered, so they are
adapters by the registration test — and their class names are the only ones in
oneiric that do not end in `Adapter`. (Three of the four survive the
gateway's retirement; the `bifrost` router is deleted with it.)

### 4.9 Registration is not only an entry point

Oneiric's own adapters are registered by
`oneiric/adapters/bootstrap.py:builtin_adapter_metadata()`, a static list —
not by an entry-point group. A scan that reads only
`[project.entry-points."oneiric.adapters"]` sees **3** adapters fleet-wide.
The checker recognises the substrate's own registration and sees **69**.

## 4.5 Requirements

Declared in the frontmatter (authoritative). Markers land in code as
`# req: REQ-ADAPTERNAME-00N`.

| ID | Requirement | Marker lands in |
|---|---|---|
| REQ-ADAPTERNAME-001 | "adapter" is reserved; registration is the marker | `scripts/audit_adapter_naming.py` |
| REQ-ADAPTERNAME-002 | Registered adapters live at the canonical path with a matching category | `scripts/audit_adapter_naming.py` |
| REQ-ADAPTERNAME-003 | A registered adapter's class is `*Adapter` | `oneiric/adapters/llm/*.py` (Phase 7) |
| REQ-ADAPTERNAME-004 | Modules that adapt but do not register are renamed for what they adapt | each renamed module |
| REQ-ADAPTERNAME-005 | The terminal family is `backends/` | `mahavishnu/terminal/backends/__init__.py` |
| REQ-ADAPTERNAME-006 | Component shells are `shell/component.py` | each repo's `shell/component.py` |
| REQ-ADAPTERNAME-007 | The checker covers the fleet within the audit budget | `tests/unit/scripts/test_audit_adapter_naming.py` |
| REQ-ADAPTERNAME-008 | The checker gates the fleet once residue is clear | `scripts/audit_adapter_naming.py` (Phase 8) |

______________________________________________________________________

## 5. The Convention

> ### Rule 1 — Registration is the marker
>
> A module is an Oneiric adapter **if and only if** it is registered:
> either it appears in the `[project.entry-points."oneiric.adapters"]` group
> of its repo's `pyproject.toml`, or it is a substrate adapter in
> `oneiric` carrying an `AdapterMetadata` assignment. Where a module sits
> is never the test.

> ### Rule 2 — The canonical path
>
> A registered adapter lives at
> `<package>/adapters/<category>/<provider>.py`, and its
> `AdapterMetadata.category` equals the directory it sits in. The file
> stem is the provider's short name and is **not** required to equal the
> `provider` value — `oneiric/adapters/secrets/aws.py` carries
> `provider="aws-secret-manager"`, and that is correct.

> ### Rule 3 — The class name
>
> A registered adapter's metadata-owning class is named `*Adapter`. The
> prefix before `Adapter` is a human choice (oneiric uses
> `<Provider><Category>Adapter` for 61 of 65, and a shorter form for the
> rest); the suffix is the checkable part.

> ### Rule 4 — Everything else renames
>
> A module that adapts one interface to another, but does not register, is
> named for **what it adapts**, not for the fact that it adapts: a
> `backend`, a `bridge`, a `client`, a `store`, a `binding`, a
> `publisher`, a `component`, a `wrapper`. If a module's name contains
> "adapter" and it is not registered, it is a naming defect.

> ### Rule 5 — The narrow exemptions
>
> The word may survive in exactly three places: (a) an Oneiric adapter
> itself; (b) the adapter contract and registry —
> `oneiric/adapters/{protocol,metadata}.py`, `oneiric/mcp/adapter_registry.py`;
> (c) a module whose **subject** is the adapter registry — an
> adapter-management tool or an adapter-settings observer, such as
> `mahavishnu/observability/adapter_runtime.py`.
>
> An exemption under (c) is **written down in the module's own docstring**,
> as the marker `naming-exempt: rule-5c`. The checker reads that marker;
> a module that has the word without the marker is residue. The marker is
> the exemption, which means an exemption has to be justified in the place
> it applies, in review, to count.
>
> Note that splashstand's `mcp/adapter_tools.py` is **not** exempt under
> (c): its subject is fastblocks' local `AdapterRegistry`, not the Oneiric
> registry. It is renamed in Phase 6 along with that registry.

> ### Rule 6 — A directory may not claim what it does not hold
>
> A directory named `adapters/` must contain at least one registered
> adapter. A directory named `languages/`, `stores/`, `backends/`,
> `templates/`, `schemas/`, `providers/` or `components/` must contain none.
> A helper module may sit beside its adapter inside a category directory —
> `oneiric/adapters/vector/hot_store.py` beside `vector/agentdb.py` — and
> that is correct.

**Worked example.** `mahavishnu/core/events/eventbridge_adapter.py`
contains `class EventBridgePublisher`. It adapts a publish call to
EventBridge. It does not register. Rule 4 applies: the module is named for
what it is — a publisher — and the file becomes `eventbridge_publisher.py`.
The class was already right; only the filename was wrong.

______________________________________________________________________

## 6. Why this shape

Three candidate rules were measured against the fleet before this one was
chosen.

**A. "Never name a file `*adapter*`."** Rejected: it forbids
`oneiric/adapters/llm/bifrost.py`, which was a registered adapter in the
substrate's own tree, and it forbids the contract and registry. The word
is needed. *(That module is deleted with the gateway on 2026-11-27, so the
example is historical — the rejection stands on the contract and the
registry alone.)*

**B. "Every `adapters/` directory is an Oneiric adapter directory."**
Rejected: it would require renaming 29 directories and then *moving* 144
modules' contents around to satisfy it — and it would still not catch
`mahavishnu/terminal/adapters/`, whose contents are mahavishnu-local and
will never register.

**C. "Registration is the marker; everything else renames; directories may
not claim what they do not hold."** Chosen. It is the only one of the
three that leaves the 65 correct Oneiric adapters untouched, gives every
one of the 686 modules exactly one verdict, and produces a checker whose
output is a worklist rather than a style opinion.

______________________________________________________________________

## 7. Implementation Phases

### Phase 1: The rule and the checker

**Goal:** Ship the convention and a checker that measures the fleet
against it, without gating anything yet.

**Tasks:**

1. `scripts/audit_adapter_naming.py` — the checker. Already written;
   verify it against the fleet and add its unit tests.
2. `tests/unit/scripts/test_audit_adapter_naming.py` — unit tests for
   each rule, on fixtures rather than on the live tree.
3. `docs/decisions/2026-11-23-adapter-naming-convention.md` — the rule
   as a decision record, with a row in `docs/decisions/README.md`.
   **Written** — the record carries the six clauses, the two rejected
   alternatives, the two narrower decisions, and the measured baseline;
   the rule now has one home that a reader reaches without this plan.
4. `docs/plans/PLAN_INDEX.md` — this plan's row. **Regenerated, not
   hand-edited**: the file is rendered from the corpus by
   `scripts/regenerate_plan_index.py`, and the sync is a publish-time
   phase rather than a commit-time edit.
5. Add the `naming-exempt: rule-5c` marker to the two modules that
   qualify: `mahavishnu/observability/adapter_runtime.py` and
   `crackerjack/mahavishnu/observability/adapter_runtime.py`. Both
   observe the Oneiric adapter registry's settings activation, so the
   word is their subject.
   **Done** — both modules carry `naming-exempt: rule-5c` in their module
   docstrings. The crackerjack copy at
   `crackerjack/mahavishnu/observability/adapter_runtime.py` already
   carries the marker on `main` (crackerjack commit `5f0cdca6`); the
   checker reports it `ok`. Phase 1 is closed.

**The rules the checker enforces:**

| Rule | Meaning | Count today |
|---|---|---|
| R1 | a registered adapter off the canonical path | 3 |
| R2 | a module under `adapters/` at a non-canonical depth | 83 |
| R3 | a registered adapter's class is not `*Adapter` | 4 |
| R4 | a module that borrows "adapter" without registering | 59 |
| R5 | an entry point naming a module that does not exist | 0 |
| R6 | a registered adapter's category disagrees with its directory | 3 |
| R7 | a category directory claiming the adapter path with nothing registered | 109 (29 dirs) |

**Exit criteria:** `--report-only` prints the inventory and the rule
counts; the unit tests pass; the decision record exists.

#### Integration Contract

- **Triggered from:** `python scripts/audit_adapter_naming.py --report-only`,
  run manually or from a shell.

- **Returns to / updates:** stdout (table) or stdout (JSON with
  `--json`). Nothing is written.

- **Demonstrable by:** `python scripts/audit_adapter_naming.py --report-only`
  prints `repos audited: 8`, `adapter-shaped modules: 693`,
  `registered in oneiric.adapters: 69`, and a per-rule count.

- **Rollback signal:** the script exits non-zero on an internal error
  (traceback) rather than on violations — violations alone exit 0 in
  `--report-only` mode, so a failure is loud and a finding is quiet.

- **Observability added:** none in this phase; the checker is
  report-only by design and does not gate.

- **Fulfils**: `REQ-ADAPTERNAME-001`, `REQ-ADAPTERNAME-002`, `REQ-ADAPTERNAME-007`.

### Phase 2: Move the three registered fleet adapters

**Goal:** The convention's own examples are correct.

**Tasks:**

1. `mahavishnu/engines/prefect_adapter_impl.py` →
   `mahavishnu/adapters/orchestration/prefect.py`
2. `mahavishnu/engines/agno_adapter_impl.py` →
   `mahavishnu/adapters/orchestration/agno.py`
3. `mahavishnu/core/adapters/worker.py` →
   `mahavishnu/adapters/orchestration/worker.py`
4. Update `[project.entry-points."oneiric.adapters"]` in
   `mahavishnu/pyproject.toml` to the new module paths.
5. Update every importer of the three modules.
6. Check `mahavishnu/core/adapters/base.py` and
   `mahavishnu/core/adapters/__init__.py` — the `OrchestratorAdapter`
   contract stays where it is (it is a contract, not a provider), but
   `core/adapters/` as a *directory* no longer holds providers and moves
   to `core/adapters_contract/` or loses its `adapters/` name. The
   implementer picks the one that leaves the fewest imports broken and
   records the choice in the commit message.
   **Done as `mahavishnu/core/adapters_contract/`** — `base.py` and
   `__init__.py` moved together as a package, so the `OrchestratorAdapter`
   contract stays a contract and its importers change one path segment
   (`mahavishnu.core.adapters.base` → `mahavishnu.core.adapters_contract.base`).
   No `mahavishnu/core/adapters/` directory remains.

**Exit criteria:** the checker reports `R1: 0` and `R6: 0`; the three
adapters still resolve through `oneiric_list_adapters`; the entry-point
group still has three members.

#### Integration Contract

- **Triggered from:** `mcp__mahavishnu__mahavishnu_list_adapters`, which
  reads the `oneiric.adapters` entry-point group.

- **Returns to / updates:** `mahavishnu/pyproject.toml`
  `[project.entry-points."oneiric.adapters"]` — the three module paths.

- **Demonstrable by:**
  `mcp__mahavishnu__mahavishnu_list_adapters` lists `prefect`, `agno`
  and `worker`; `python scripts/audit_adapter_naming.py --report-only`
  reports `R1: 0`.

- **Rollback signal:** `mahavishnu_list_adapters` returns fewer than three
  adapters, or `scripts/audit_adapter_naming.py` reports `R5` — a
  dangling entry point.

- **Observability added:** none; the entry-point group is the existing
  registration surface.

- **Fulfils**: `REQ-ADAPTERNAME-002`.

### Phase 3: The terminal family becomes backends

**Goal:** A mahavishnu-local capability stops calling itself an adapter.

**Tasks:**

1. `mahavishnu/terminal/adapters/` → `mahavishnu/terminal/backends/`
   (4 modules plus `__init__.py`).
2. `class TerminalAdapter` → `class TerminalBackend`; the two error
   types `TerminalError` and `SessionNotFoundError` keep their names.
3. `get_adapter_class()` → `get_backend_class()` in
   `mahavishnu/terminal/backends/__init__.py`.
4. **Settings key:** `terminal.adapter_preference` →
   `terminal.backend_preference`, in `settings/mahavishnu.yaml` and in
   `mahavishnu/core/config.py`. This is operator-visible: a config that
   still says `adapter_preference` must not silently fall back to the
   default. The loader must log a warning naming the old key.
5. **MCP tool names.** The server serves 180 tools; three of them
   carry the word *adapter*, and this phase renames them. The **live
   names** are `mahavishnu_terminal_list_adapters`,
   `mahavishnu_terminal_switch_adapter` and
   `mahavishnu_terminal_current_adapter`; the **rename targets** are
   `mahavishnu_terminal_list_backends`,
   `mahavishnu_terminal_switch_backend` and
   `mahavishnu_terminal_current_backend`. The rename must update
   `docs/mcp/MCP_TOOLS_SPECIFICATION.md`, the tool-versions map
   (`mahavishnu/mcp/tool_versions.py`), and the surface snapshot test.
6. `mahavishnu/workers/contract/tmux_adapter.py` →
   `mahavishnu/workers/contract/tmux.py`.
7. Rename the terminal test modules:
   `tests/unit/test_terminal_adapters_base.py` → `test_terminal_backends_base.py`,
   `tests/unit/test_terminal_adapters_mock.py` → `test_terminal_backends_mock.py`,
   `tests/unit/terminal/test_adapter_registry.py` → `test_backend_registry.py`,
   `tests/unit/terminal/test_crow_adapter.py` → `test_crow_backend.py`,
   `tests/unit/terminal/test_tmux_adapter_capture.py` → `test_tmux_backend_capture.py`,
   `tests/unit/mcp/test_bootstrap_terminal_adapter.py` → `test_bootstrap_terminal_backend.py`.
8. Update `CLAUDE.md` § "Pool and Terminal Architecture" and § "Workers
   and Terminal", and `CHANGELOG.md`.

**Exit criteria:** the checker reports `R2: 0` for the terminal tree and
no R4 under `terminal/`; `mahavishnu_terminal_list_backends` works; a
config carrying the old `adapter_preference` key produces a warning
naming it.

#### Integration Contract

- **Triggered from:** `mcp__mahavishnu__mahavishnu_terminal_list_backends`
  and `mahavishnu_terminal_switch_backend` — the names this phase
  introduces; until the rename lands the server exposes
  `mahavishnu_terminal_list_adapters` and
  `mahavishnu_terminal_switch_adapter` instead;
  `settings/mahavishnu.yaml` `terminal.backend_preference`.

- **Returns to / updates:** the `TerminalManager`'s resolved backend
  class; `settings/mahavishnu.yaml` `terminal.backend_preference`.

- **Demonstrable by:** `mahavishnu_terminal_list_backends` — the
  rename target — returns `tmux`, `crow`, `mock`;
  `tests/unit/terminal/test_backend_registry.py` passes;
  `python scripts/audit_adapter_naming.py --report-only` shows no
  `mahavishnu/terminal/adapters` rows.

- **Rollback signal:** `mahavishnu_terminal_list_backends` — the
  rename target — returns an empty list, or a log line
  `terminal.backend_preference is unknown` appears where the operator
  set a preference.

- **Observability added:** the settings loader emits
  `logger.warning("terminal.adapter_preference is deprecated; use terminal.backend_preference")`
  when the old key is present.

- **Fulfils**: `REQ-ADAPTERNAME-004`, `REQ-ADAPTERNAME-005`.

### Phase 4: The component shells become components

**Goal:** The five REPLs stop borrowing the adapter word. The
*unification* is not this phase.

**Tasks:**

1. `mahavishnu/shell/adapter.py` → `mahavishnu/shell/component.py`
2. `oneiric/shell/adapter.py` → `oneiric/shell/component.py`
3. `crackerjack/shell/adapter.py` → `crackerjack/shell/component.py`
4. `session_buddy/shell/adapter.py` → `session_buddy/shell/component.py`
5. `akosha/shell/adapter.py` → `akosha/shell/component.py`
6. The class inside stays as it is (`MahavishnuShell`, `OneiricShell`,
   `CrackerjackShell`, `SessionBuddyShell`, `AkoshaShell`) — it was never
   named "adapter". Only the module name changes.
7. Rename the shell test modules in each repo:
   `tests/unit/shell/test_adapter.py` → `test_component.py`,
   `tests/unit/test_shell_adapter.py` → `test_shell_component.py`,
   `tests/unit/shell/test_adapter_coverage.py` → `test_component_coverage.py`,
   `tests/unit/shell/test_adapter_runners.py` → `test_component_runners.py`,
   `tests/unit/test_shell_adapter_stubs.py` → `test_shell_component_stubs.py`.
8. Update importers in each repo.

**Exit criteria:** the checker reports no R4 for any `shell/` path; each
repo's shell still starts and its banner still renders.

#### Integration Contract

- **Triggered from:** each repo's `shell` entry point — mahavishnu's
  `MahavishnuShell` in `mahavishnu/shell/component.py`, oneiric's
  `OneiricShell` in `oneiric/shell/component.py`, and the equivalent
  classes in crackerjack, session-buddy and akosha.

- **Returns to / updates:** the REPL session state — the banner, the
  component namespace, the magics registered on start.

- **Demonstrable by:** `python -c "from mahavishnu.shell.component import MahavishnuShell"`,
  and the same import in each of the other four repos; the shell test
  module in each repo passes.

- **Rollback signal:** the shell fails to start, or the magics registry
  comes back empty — the shell starts but serves no commands.

- **Observability added:** none; the rename does not change the shell's
  runtime behaviour.

- **Fulfils**: `REQ-ADAPTERNAME-004`, `REQ-ADAPTERNAME-006`.

### Phase 5: The residue renames

**Goal:** Every module that borrows "adapter" without registering is
renamed for what it does.

**Tasks** — the measured list, by family. Each row is one rename; each
carries its test modules.

**5.1 EventBridge publishers (3 modules, 3 repos)**

| Current | Target |
|---|---|
| `mahavishnu/core/events/eventbridge_adapter.py` | `mahavishnu/core/events/eventbridge_publisher.py` |
| `crackerjack/core/eventbridge_adapter.py` | `crackerjack/core/eventbridge_publisher.py` |
| `akosha/observability/eventbridge_adapter.py` | `akosha/observability/eventbridge_publisher.py` |

The class is already `EventBridgePublisher` in mahavishnu; the other two
repos' classes follow.

**5.2 Stores (7 modules, session-buddy)**

`session_buddy/adapters/` → `session_buddy/stores/`, and within it:

| Current | Target |
|---|---|
| `knowledge_graph_adapter.py` | `stores/knowledge_graph.py` |
| `knowledge_graph_adapter_oneiric.py` | `stores/knowledge_graph_oneiric.py` |
| `knowledge_graph_adapter_phase3.py` | `stores/knowledge_graph_phase3.py` |
| `knowledge_graph_phase3_patch.py` | `stores/knowledge_graph_phase3_patch.py` |
| `reflection_adapter.py` | `stores/reflection.py` |
| `reflection_adapter_oneiric.py` | `stores/reflection_oneiric.py` |
| `session_storage_adapter.py` | `stores/session_storage.py` |
| `serverless_storage_adapter.py` | `stores/serverless_storage.py` |
| `storage_oneiric.py` | `stores/storage_oneiric.py` |
| `lifecycle.py` | `stores/lifecycle.py` |
| `settings.py` | `stores/settings.py` |

**5.3 Wrappers and clients (8 modules)**

| Current | Target | Repo |
|---|---|---|
| `core/mcp_adapter.py` (class `MCPAdapter`) | `core/mcp_bridge.py` (class `MCPBridge`) | mahavishnu |
| `engines/llamaindex_adapter_impl.py` | `engines/llamaindex.py` | mahavishnu |
| `engines/hatchet_adapter_impl.py` | `engines/hatchet.py` | mahavishnu |
| `adapters/ai/pydantic_ai_adapter.py` | `agents/pydantic_ai.py` | mahavishnu |
| `utils/sqlite_adapters.py` | `utils/sqlite_store.py` | crackerjack, session-buddy |
| `security/memory_guard_adapter.py` | `security/memory_guard.py` | session-buddy |
| `models/config_adapter.py` | `models/config_source.py` | crackerjack |
| `config/mcp_settings_adapter.py` | `config/mcp_settings.py` | crackerjack |
| `services/quality/anti_ai_flavor_adapter.py` | `services/quality/anti_ai_flavor.py` | crackerjack |
| `adapters/templates/htmy_components/adapter.py` | `templates/htmy_components/component.py` | fastblocks |

`mahavishnu/adapters/pgvector_adapter.py` is **not** in this table: it is
the one module that is a promotion candidate (§7.3). It becomes
`oneiric/adapters/vector/pgvector.py`, registered in oneiric's
`builtin_adapter_metadata()`, with mahavishnu's copy deleted once the
substrate version serves the same call.

**5.4 Test modules (25 flagged + 281 to review)**

Every test named after a renamed subject is renamed with it. The
checker's R4 list names the 25 whose subject it can identify by name;
the other 281 carry the word and are a **review item** — the checker
lists them under `tests_needing_review` in the `--json` output, and a
human decides which follow a renamed subject and which legitimately
test a registered adapter.

A test of a registered adapter keeps the word:
`oneiric/tests/adapters/graph/test_arangodb_adapter.py` tests a real
adapter and is named correctly. A test of a renamed subject follows the
rename: `test_eventbridge_adapter.py` becomes
`test_eventbridge_publisher.py`.

**5.5 Examples (3 modules)**

| Current | Target | Repo |
|---|---|---|
| `examples/pydantic_ai_adapter_example.py` | `examples/pydantic_ai_example.py` | mahavishnu |
| `examples/oneiric_storage_adapter_usage.py` | `examples/oneiric_storage_usage.py` | session-buddy |
| `examples/landing/routes/adapter_matrix.py` | `examples/landing/routes/provider_matrix.py` | fastblocks |

**Exit criteria:** the checker reports `R4: 0`, and every module in the
`tests_needing_review` list has been either renamed or confirmed as
correctly named.

#### Integration Contract

- **Triggered from:** each renamed module's own importers — the MCP
  server registration, the CLI, and the importing modules in the same
  repo.

- **Returns to / updates:** module import paths; `docs/mcp/MCP_TOOLS_SPECIFICATION.md`
  where a tool description names the module.

- **Demonstrable by:** `python scripts/audit_adapter_naming.py --report-only`
  reports `R4: 0`; each repo's own test suite passes with the renamed
  modules.

- **Rollback signal:** an `ImportError` or `ModuleNotFoundError` naming
  the old module path in a server log at startup.

- **Observability added:** none; renames do not change behaviour.

- **Fulfils**: `REQ-ADAPTERNAME-004`.

### Phase 6: The unclaimed adapter directories

**Goal:** No directory named `adapters/` holds something that is not an
adapter.

**Tasks:**

1. `crackerjack/adapters/{ai,kotlin,python,swift,web}/` →
   `crackerjack/languages/{ai,kotlin,python,swift,web}/`, with
   `base.py`, `registry.py` and `_output_paths.py` moving to
   `crackerjack/languages/`.
2. `fastblocks/adapters/{templates,icons,fonts,images,sitemap,routes,app,admin,auth,style,oneiric}/`
   → `fastblocks/<same names>/` at the package root.
3. `splashstand/adapters/{schemas,app,admin,pwa,auth,captcha,analytics,mail,marketing,messaging,social}/`
   → `splashstand/<same names>/` at the package root.
4. `mahavishnu/adapters/ai/` → merged into `mahavishnu/agents/` (Phase 5.3).
5. `oneiric/adapters/observability/` → `oneiric/observability/`. This
   directory holds support modules for the `monitoring` category
   (`models.py`, `queries.py`, `resilience.py`, `circuit_breaker.py`,
   `migrations.py`, `otel.py`, `embeddings.py`, `embedding_settings.py`,
   `monitoring.py`); it registers nothing.
6. `fastblocks/starters/default/adapters/` and
   `fastblocks/examples/{landing,htmy-hybrid}/adapters/` → the same
   treatment as their parents.
7. `session_buddy/adapters/` disappears entirely (Phase 5.2).
8. **The local registries.** fastblocks' `AdapterRegistry`
   (`fastblocks/mcp/registry.py`) becomes `ProviderRegistry`, and the
   directory it configures becomes `providers/`. splashstand follows:
   `splashstand/mcp/adapter_tools.py` →
   `splashstand/mcp/provider_tools.py`,
   `splashstand/mcp/adapter_schemas.py` →
   `splashstand/mcp/provider_schemas.py`, and the MCP tool
   `splashstand_configure_adapter` → `splashstand_configure_provider`.
   **Approved.** The operator owns fastblocks and splashstand and has
   agreed to the MCP tool rename, so this step is in scope. It renames a
   public tool name (`splashstand_configure_adapter` →
   `splashstand_configure_provider`), so the two repos' own changelogs
   and tool maps move with it.

**Exit criteria:** the checker reports `R2: 0` and `R7: 0`.

#### Integration Contract

- **Triggered from:** the importing modules in each repo — fastblocks'
  template generators, crackerjack's language runners, splashstand's
  schema loader.

- **Returns to / updates:** module import paths in each repo.

- **Demonstrable by:** `python scripts/audit_adapter_naming.py --report-only`
  reports `R2: 0` and `R7: 0`; each affected repo's test suite passes.

- **Rollback signal:** an import failure at server start in any of the
  four repos, naming the old path.

- **Observability added:** none.

- **Fulfils**: `REQ-ADAPTERNAME-002`, `REQ-ADAPTERNAME-004`.

### Phase 7: The four Oneiric class names

**Goal:** The substrate's own adapters all satisfy Rule 3.

**Tasks:**

1. `oneiric/adapters/llm/provider.py`: `OpenAICompatibleProvider` →
   `OpenAICompatibleAdapter`.
2. `oneiric/adapters/llm/anthropic.py`: `AnthropicLLM` →
   `AnthropicLLMAdapter`.
3. ~~`oneiric/adapters/llm/bifrost.py`: `BifrostLLMRouter` →
   `BifrostLLMAdapter`.~~ — **dropped 2026-11-28**: the module is deleted
   with the gateway, so there is nothing to rename. The native routing
   service that replaces it takes the same seat under REQ-ADAPTERNAME-003,
   under a name that describes what it routes.
4. `oneiric/adapters/llm/fallback.py`: `FallbackChain` →
   `FallbackChainAdapter`.
5. Update `oneiric/adapters/bootstrap.py:builtin_adapter_metadata()`,
   which names each factory by `module: ClassName`.
6. Update every importer and the `factory` string in each
   `AdapterMetadata`.

**Exit criteria:** the checker reports `R3: 0`; oneiric's adapter
conformance suite passes.

#### Integration Contract

- **Triggered from:** `mcp__oneiric__oneiric_list_adapters` and
  `mcp__oneiric__oneiric_get_adapter`, which read
  `builtin_adapter_metadata()`.

- **Returns to / updates:** `oneiric/adapters/bootstrap.py`'s
  `builtin_adapter_metadata()` list — three `factory` strings (four before
  the `bifrost` router was deleted with the gateway).

- **Demonstrable by:** `mcp__oneiric__oneiric_list_adapters` still lists
  `openai-compatible`, `anthropic` and `fallback`;
  `python scripts/audit_adapter_naming.py --report-only` reports `R3: 0`.

- **Rollback signal:** `oneiric_get_adapter` raises for any of the
  providers — a bad `factory` string resolves to a missing attribute.

- **Observability added:** none.

- **Fulfils**: `REQ-ADAPTERNAME-003`.

### Phase 8: The gate

**Goal:** The convention cannot rot.

**Tasks:**

1. Remove `--report-only` from the default: the script exits 1 on any
   violation.
2. Add the script to the repo's audit set, alongside
   `scripts/audit_plan_index.py` and `scripts/audit_doc_frontmatter.py`.
3. Add a CI job that runs it against the fleet (it needs the sibling
   checkouts the manifest points at, so it is a fleet job, not a
   single-repo job).
4. Add a `crackerjack` hook or CI step that runs the checker in
   `--report-only` mode per repo, so a single repo's pull request cannot
   introduce residue even before the fleet job runs.

**Exit criteria:** the script exits 1 when a residue module is
introduced and 0 on a clean fleet; the fleet job is green.

#### Integration Contract

- **Triggered from:** the CI fleet job, and the per-repo
  `--report-only` check on every pull request.

- **Returns to / updates:** the CI job's exit status.

- **Demonstrable by:** introducing a file named `foo_adapter.py` in any
  in-scope repo makes the fleet job fail with `R4` naming the file.

- **Rollback signal:** the job fails on a *false positive* — a module
  that is genuinely exempt. The remedy is an exemption recorded in the
  module's docstring (Rule 5), not a checker change.

- **Observability added:** the job's log names each violating module and
  its rule.

- **Fulfils**: `REQ-ADAPTERNAME-008`.

______________________________________________________________________

## 8. Required Code Changes

### Phase 1

- [x] `scripts/audit_adapter_naming.py` (new)
- [x] `tests/unit/scripts/test_audit_adapter_naming.py` (new)
- [x] `docs/decisions/2026-11-23-adapter-naming-convention.md` (new)
- [x] `docs/decisions/README.md` (row)
- [x] `docs/plans/PLAN_INDEX.md` (row, regenerated)

### Phase 2

- [x] `mahavishnu/adapters/orchestration/{prefect,agno,worker}.py` (new)
- [x] `mahavishnu/engines/{prefect,agno}_adapter_impl.py` (deleted)
- [x] `mahavishnu/core/adapters/worker.py` (deleted)
- [x] `mahavishnu/pyproject.toml` (entry points)
- [x] `mahavishnu/core/adapters_contract/{__init__,base}.py` (moved from `core/adapters/`)

### Phase 3

- [x] `mahavishnu/terminal/backends/{__init__,base,crow,mock,tmux}.py` (new)
- [x] `mahavishnu/terminal/adapters/` (deleted)
- [x] `mahavishnu/core/config.py` (`terminal.backend_preference`)
- [x] `settings/mahavishnu.yaml` (`terminal.backend_preference`)
- [x] `mahavishnu/mcp/tools/terminal_tools.py` (three tool names)
- [x] `mahavishnu/workers/contract/tmux.py` (new), `tmux_adapter.py` (deleted)
- [x] `docs/mcp/MCP_TOOLS_SPECIFICATION.md`, `CLAUDE.md`, `CHANGELOG.md`

Phase 3 landed on `exec-index/plan6-phase3` (2026-12-26). Evidence: the
checker reports `R2: 0` for `mahavishnu/terminal/**` and no `R4` under
`terminal/` (mahavishnu `R2` 4 → 1, `R4` 13 → 11; fleet `R2` 83 → 80);
`tests/unit/terminal/test_backend_registry.py` and
`tests/unit/terminal/test_backend_preference_deprecation.py` pass; the
three tools are served as `mahavishnu_terminal_list_backends`,
`mahavishnu_terminal_switch_backend` and
`mahavishnu_terminal_current_backend`; a config carrying
`terminal.adapter_preference` logs
`terminal.adapter_preference is deprecated; use terminal.backend_preference`
and falls back to the default. `CLAUDE.md` is a pointer to `AGENTS.md`,
so the canonical file is the one edited.

### Phase 4

- [x] `{mahavishnu,oneiric,crackerjack,session_buddy,akosha}/shell/component.py` (new)
- [x] `{mahavishnu,oneiric,crackerjack,session_buddy,akosha}/shell/adapter.py` (deleted)

Phase 4 landed 2026-12-26 in all five repos: mahavishnu `d5fce5a6f`,
oneiric `014c3256c`, crackerjack `4fc16b89`, session-buddy `097d9498c`,
akosha `6237cf8e`. Each repo's shell class keeps its name; the shell tests
pass in each repo and the checker reports no `shell/` R4 rows.

### Phase 5

- [ ] the 35 product modules in §5.1–5.5, each with its test modules
- [x] the 25 flagged test modules, and a decision recorded for each of the 281 review items

Progress 2026-12-26: §5.1 landed — mahavishnu `5162e40aa` renamed
`core/events/eventbridge_adapter.py` to `eventbridge_publisher.py`; crackerjack
`13b5e1ac` and akosha `f54d2e4b0` folded `EventBridgePublisher` into their
already-existing `eventbridge_publisher.py` modules (the planned target path was
occupied; both classes were already named `EventBridgePublisher`). §5.2 landed in
session-buddy (`7154b90f`): `session_buddy/adapters/` → `stores/` with the
planned module renames and store-test renames. §5.3 and §5.5 landed —
mahavishnu `ab94aade3` (MCP bridge, LlamaIndex/Hatchet engines, Pydantic AI
agent, example); crackerjack `e6ba6c1bc` (sqlite store, config source, MCP
settings; the anti-AI-flavor wrapper folded into the existing module);
session-buddy `2d2bf5555` (sqlite store, memory guard, example); and fastblocks
`7629c9d58` (htmy_components moved to `templates/`, landing route renamed).

Progress 2026-12-27: §5.4 landed — the test review moved/renamed the follow-on
paths in oneiric `a464fab`, fastblocks `7fba415`, mahavishnu `947bd802f`,
crackerjack `cf76adaa`, session-buddy `eb93e331`, and splashstand `44a571c8b9`.
The decisions for all 128 remaining review items are recorded in
`docs/audits/2026-12-27-adapter-naming-test-review.md`. The Mahavishnu `pgvector_adapter.py` Phase 5.3 promotion landed on
2026-12-27: Oneiric `5e7c167` added the parity surface and Mahavishnu
`4de932248` migrated the OTel ingester and deleted its fork; the fleet
audit now reports zero `R2`/`R4` residuals.

### Phase 6

- [x] `crackerjack/languages/` (new), `crackerjack/adapters/` (deleted)
- [x] `fastblocks/{templates,icons,fonts,images,sitemap,routes,app,admin,auth,style,oneiric}/` (new)
- [x] `splashstand/{schemas,app,admin,pwa,auth,captcha,analytics,mail,marketing,messaging,social}/` (new)
- [x] `oneiric/observability/` (new), `oneiric/adapters/observability/` (deleted)
- [x] `fastblocks/mcp/registry.py` (`AdapterRegistry` → `ProviderRegistry`), `splashstand/mcp/{provider_tools,provider_schemas}.py`

Progress 2026-12-27: Phase 6 landed — crackerjack `01f7f5cf`, fastblocks
`5efaaee6`, splashstand `ead9f2c0`, oneiric `1033cdd1`; cross-repo
importer updates landed in mahavishnu `c22fa924`, akosha `e40aefb`,
session-buddy `2dbdbcc6`, crackerjack `73dd2ca1`; mdinject's local adapter
files moved to `mdinject/providers/` in `2cbd3ca`. Residual audit rows resolved 2026-12-27: Mahavishnu `pgvector_adapter`
(promoted to Oneiric and deleted), oneiric `adapters/llm/bifrost.py`
(deleted with Plan #9 Task 23), and the three Splashstand adapter files
(moved to package roots in `0a45433262`).

### Phase 7

- [x] `oneiric/adapters/llm/{provider,anthropic,fallback}.py` (class names) — the `bifrost` entry is dropped (deleted with the gateway, 2026-11-28)
- [x] `oneiric/adapters/bootstrap.py` (factory strings)

Progress 2026-12-27: `OpenAICompatibleAdapter`, `AnthropicLLMAdapter`, and
`FallbackChainAdapter` landed in oneiric `1033cdd1`; `bifrost.py` remains
until Plan #9 Task 23 and is the sole R3 residual.

### Phase 8

- [x] the CI fleet job
- [x] the per-repo `--report-only` hook

Progress 2026-12-27: the checker already exits 1 by default on violations
(no `--report-only` needed). The report-only per-repo check is wired into
Mahavishnu's pre-commit hook template (`mahavishnu/core/code_index/git_hooks.py`)
with a unit test. Phase 8 closed 2026-12-27: `python3 scripts/audit_adapter_naming.py`
exits 0 with `violations: 0` across the fleet (7 repos, 236
adapter-shaped modules), the enforcing form exits 1 on residue, and
the per-repo `--report-only` hook is wired into the shared pre-commit
template. The fleet job can call the enforcing script directly.

## 9. Validation Matrix

| # | Check | Command | Expected | Evidence |
|---|---|---|---|---|
| 1 | The checker sees the fleet | `python scripts/audit_adapter_naming.py --report-only` | `repos audited: 8`, `adapter-shaped modules: 693`, `registered in oneiric.adapters: 69` | stdout |
| 2 | The checker is inside the budget | `time python scripts/audit_adapter_naming.py --report-only` | under 60 s (measures 3.1 s) | timing |
| 3 | The rule set is unit-tested | `pytest tests/unit/scripts/test_audit_adapter_naming.py -q` | passes | pytest |
| 4 | The registered adapters resolve | `mcp__mahavishnu__mahavishnu_list_adapters` | lists `prefect`, `agno`, `worker` | MCP result |
| 5 | The terminal rename is complete | `mcp__mahavishnu__mahavishnu_terminal_list_backends` — the rename target; the live name today is `mahavishnu_terminal_list_adapters` | returns `tmux`, `crow`, `mock` | MCP result |
| 6 | The old terminal setting is not silently ignored | set `terminal.adapter_preference` in a local config, start the server | a warning naming `terminal.backend_preference` | server log |
| 7 | The shells still start | `python -c "from mahavishnu.shell.component import MahavishnuShell"` (and the other four) | imports cleanly | interpreter |
| 8 | The substrate still resolves its llm providers | `mcp__oneiric__oneiric_get_adapter` for `openai-compatible`, `anthropic`, `fallback` | each resolves | MCP result |
| 9 | The residue is gone | `python scripts/audit_adapter_naming.py --report-only` | `R1: 0  R2: 0  R3: 0  R4: 0  R6: 0  R7: 0` | stdout |
| 10 | The gate holds | add `foo_adapter.py` to any in-scope repo, run the checker | exits 1, naming the file and the rule | exit status |

## 10. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| A rename breaks an import in a repo the plan does not scan (the `*-mcp` servers) | Medium | The eight in-scope repos are named by the manifest; the `*-mcp` servers depend on no in-scope repo's internals. Verified by grep at each phase. |
| The terminal settings key rename breaks a live operator config | Medium | The loader warns and names the old key instead of falling back silently; the migration is one line in `settings/mahavishnu.yaml`. |
| The MCP tool rename breaks a client that calls the old names | Medium | The three names are listed in `docs/mcp/MCP_TOOLS_SPECIFICATION.md` and in the tool-versions map; the surface snapshot test fails if either drifts. |
| Oneiric's `llm` category is a router, not an adapter, and renaming the class lies | Medium | Phase 7's exit criterion is that `oneiric_get_adapter` still resolves all four. If a class genuinely is not an adapter, the fix is to unregister it, not rename it — and that decision belongs to the oneiric owner. |
| 60 renames in one phase is unreviewable | High | One family per commit (§5.1–5.5), each with its own test run; the checker is report-only until Phase 8. |
| The exemption in Rule 5 becomes a loophole | Medium | Every exemption carries the `naming-exempt: rule-5c` marker in the module's own docstring, so the exemption is visible wherever the module is read. The marker has to be written to count. |
| The fleet-wide scope drifts as new repos appear | Low | Scope is derived from each repository's adapter surface, so a repository that grows one is in scope on the next run. |
| Renaming fastblocks' and splashstand's local `AdapterRegistry` overrides their own vocabulary | Medium | **Approved by the operator**, who owns both repos, so the step is in scope rather than a cut candidate. The exposure is the public MCP tool name `splashstand_configure_adapter`; both repos' tool maps and changelogs move with the rename. |

## 11. Decision Rule

The plan is done when:

1. `python scripts/audit_adapter_naming.py` exits 0 across the fleet.
2. The checker's unit tests pass and the script runs in under 60 s.
3. `mcp__mahavishnu__mahavishnu_list_adapters` and
   `mcp__oneiric__oneiric_get_adapter` both resolve every adapter they
   resolved before this plan.
4. The CI fleet job is green.

**Cut order, if scope pressure forces one.** Phases 1 and 8 are the plan;
without them there is no convention and no enforcement. Phases 2, 3 and 4
are the visible corrections and the ones an operator will notice. Phases
5 and 6 are the bulk and can be cut to a subset — but a partial Phase 5
leaves the fleet with *both* names in use, which is worse than not
starting: cut by family, never mid-family.

**The cut that would have needed someone else's agreement — now
approved.** Phase 6 step 8 renames fastblocks' and splashstand's local
`AdapterRegistry`, and with it the public MCP tool
`splashstand_configure_adapter`. Their `adapters/` tree is their own
vocabulary rather than a Bodai-core one, so this was the one step that
could have been cut: Phase 6 steps 1–7 can ship without it, and the two
repos keep a local registry called "adapter" until their owners agree.
**The operator owns fastblocks and splashstand and has agreed to the
rename**, so the step is in scope and no longer a cut candidate.
Everything else in this plan is inside the Bodai core and needs no one's permission
but the operator's.

**A scope that is deliberately narrow.** The manifest repositories with no
adapter surface are outside the scope and are not renamed. If a repo
outside the scope turns out to import an in-scope module's internals, that
import is the thing to fix — not the scope.

## Deferred

**The component-shell unification** — one shared base in
`oneiric/shell/`, five thin per-component subclasses — is **not** this
plan. Phase 4 only renames the five modules. The unification is a
separate plan, to be written against oneiric's `shell/` package, which is
already the most complete of the five (`adapter.py`, `config.py`, `core.py`,
`event_models.py`, `formatters.py`, `magics.py`, `session_tracker.py`).
That plan should carry the measurement this one produced: five copies of
one shape, no repo outside mahavishnu importing any of them, and
mahavishnu's copy carrying the most surface.

**Promotion of the remaining local wrappers** into the Oneiric registry —
`PgvectorAdapter` (Phase 5.3) is the only one this plan promotes. The
others are renames, and promoting them is a dependency change with its own
plan.

## References

- `oneiric/adapters/protocol.py` — the `OneiricAdapter` Protocol (Rule 1's
  shape test).
- `oneiric/adapters/metadata.py` — `AdapterMetadata` (Rule 2's fields).
- `oneiric/adapters/bootstrap.py` — `builtin_adapter_metadata()` (the
  substrate's own registration).
- `docs/decisions/wire-up-contract.md` — the 60-second audit budget.
- `docs/plans/.archive/2026-10-12-adapter-registry-consolidation-to-oneiric.md`
  — the earlier consolidation this plan continues.
- `scripts/audit_adapter_naming.py` — the checker this plan ships.
