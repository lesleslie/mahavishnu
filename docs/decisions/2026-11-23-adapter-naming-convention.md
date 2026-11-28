---
status: active
role: canonical
topic: adapter-naming-convention
title: "\"Adapter\" names one thing in the Bodai fleet: a registered Oneiric adapter"
date: 2026-11-23
last_reviewed: 2026-11-28
---

# "Adapter" names one thing in the Bodai fleet: a registered Oneiric adapter

## Context

The fleet used the word "adapter" for at least five different things, and
only one of them was an Oneiric adapter.

Measured across the eight repos in scope (the Bodai core six plus
`fastblocks` and `splashstand`; the `*-mcp` servers in the ecosystem
manifest are not Bodai components and carry no adapters):

| | Count |
|---|---|
| Adapter-shaped modules examined | 693 |
| Registered Oneiric adapters | 69 |
| Modules that borrow the word without registering | 59 (34 product, 25 test) |
| Modules under an `adapters/` directory at the wrong depth | 83 |
| Category directories claiming the adapter path with nothing registered | 29 (109 modules) |
| Registered adapters off the canonical path | 3 |
| Registered adapters whose class is not `*Adapter` | 4 |

Ten directories named `adapters/` across the fleet, meaning at least five
different things: per-language backends (`crackerjack/adapters/{ai,kotlin,
python,swift,web}`), template and asset generators
(`fastblocks/adapters/{templates,icons,fonts,…}`), schema models
(`splashstand/adapters/schemas`), storage abstractions
(`session_buddy/adapters/`), and a mahavishnu-local terminal family
(`mahavishnu/terminal/adapters/`).

The naming convention itself was **never missing**. Oneiric's own tree is
the reference implementation — `oneiric/adapters/<category>/<provider>.py`,
a class named `<Provider><Category>Adapter`, and an `AdapterMetadata` whose
`category` equals the containing directory in 65 of 65 cases. What was
missing was a written rule, and a checker: only 3 of the fleet's registered
adapters sat at the canonical path.

Two things made the drift expensive rather than merely untidy. A wrapper
called `eventbridge_adapter.py` holding a class named
`EventBridgePublisher` is a naming defect that reads as a design, and a
reader who trusts the name is misled about what the module does. And
`fastblocks` and `splashstand` run their **own** `AdapterRegistry`
(`fastblocks/mcp/registry.py`), driving it through a
`splashstand_configure_adapter` MCP tool — a genuine adapter pattern, but a
*local* one, indistinguishable by name from a Oneiric adapter and
registered in neither.

## Decision rule

Six clauses. Together they give every adapter-shaped module exactly one
verdict.

1. **Registration is the marker.** A module is an Oneiric adapter **if and
   only if** it is registered: either it appears in the
   `[project.entry-points."oneiric.adapters"]` group of its repo's
   `pyproject.toml`, or it is a substrate adapter in `oneiric` carrying an
   `AdapterMetadata` assignment. Oneiric registers its own adapters through
   `builtin_adapter_metadata()` in `oneiric/adapters/bootstrap.py`, not
   through an entry point — a scan that reads only entry points sees 3
   adapters fleet-wide instead of 69. **Where a module sits is never the
   test.**

2. **The canonical path.** A registered adapter lives at
   `<package>/adapters/<category>/<provider>.py`, and its
   `AdapterMetadata.category` equals the directory it sits in. The file
   stem is the provider's *short* name and is **not** required to equal the
   `provider` value — `oneiric/adapters/secrets/aws.py` carries
   `provider="aws-secret-manager"`, and that is correct.

3. **The class name.** A registered adapter's metadata-owning class is
   named `*Adapter`. The prefix before `Adapter` is a human choice; the
   suffix is the checkable part.

4. **Everything else renames.** A module that adapts one interface to
   another but does not register is named for **what it adapts**, not for
   the fact that it adapts: a `backend`, a `bridge`, a `client`, a `store`,
   a `binding`, a `publisher`, a `component`, a `wrapper`. If a module's
   name contains "adapter" and it is not registered, it is a naming defect.

5. **The narrow exemptions, and how they are written down.** The word
   survives in exactly three places: (a) an Oneiric adapter itself; (b) the
   adapter contract and registry — `oneiric/adapters/{protocol,metadata}.py`,
   `oneiric/mcp/adapter_registry.py`; (c) a module whose **subject** is the
   adapter registry — an adapter-settings observer such as
   `mahavishnu/observability/adapter_runtime.py`. An exemption under (c) is
   recorded in the module's own docstring as the marker
   `naming-exempt: rule-5c`. **The marker is the exemption**, so an
   exemption has to be justified in the place it applies, in review, to
   count.

6. **A directory may not claim what it does not hold.** A directory named
   `adapters/` must contain at least one registered adapter. A helper module
   may sit beside its adapter inside a category directory —
   `oneiric/adapters/vector/hot_store.py` beside `vector/agentdb.py` — and
   that is correct. A directory named `languages/`, `stores/`, `backends/`,
   `templates/`, `schemas/`, `providers/` or `components/` must contain
   none.

### Two rejections, and why

**"Never name a file `*adapter*`."** Rejected: it forbids oneiric's own
registered adapters and the contract, and it forbids the word for
*registered* local registries that are a real adapter pattern.

**"Every `adapters/` directory is an Oneiric adapter directory."**
Rejected: it would forbid `oneiric/adapters/observability/`, whose modules
are support code for the `monitoring` category and register nothing — and
it would still not catch `mahavishnu/terminal/adapters/`, whose contents
are mahavishnu-local and will never register.

### Two narrower decisions this rule forces

**The terminal family is renamed to `backends/`, not promoted.** A terminal
adapter is a PTY-backed interactive session manager. Measured: no repo
outside mahavishnu imports `mahavishnu.terminal` (zero hits in oneiric,
crackerjack, session-buddy, akosha); raw subprocess/pty sites outside
mahavishnu are crackerjack 6 and session-buddy 2, both plain `subprocess`,
with oneiric and akosha spawning nothing at all. And `TerminalAdapter`
satisfies **none** of the `OneiricAdapter` protocol's four members — no
`metadata`, no `init()`, no `health()`, no `cleanup()`. Promoting a
mahavishnu-only capability into the shared registry would be the opposite of
what promotion is for.

**The five component shells are renamed, not unified.** Five repos carry a
`shell/adapter.py` — mahavishnu, oneiric, crackerjack, session-buddy,
akosha — each a component's interactive REPL with a banner, a component
namespace, magics and session-start events. They are neither terminal
adapters nor Oneiric adapters; they are the same shape five times, which
makes them a genuine shared abstraction. Renaming them to
`shell/component.py` belongs to this rule. **Unifying them** — one shared
base in oneiric, five thin per-component subclasses — is a separate piece of
work, and oneiric's `shell/` package is already the most complete of the
five to build on.

## Status

Active — 2026-11-23. The rule is enforced by
`scripts/audit_adapter_naming.py`, which reads the fleet in 3.1 s (inside
the 60-second budget `docs/decisions/wire-up-contract.md` sets for audit
scripts) and reports six violation classes: R1 (a registered adapter off
the canonical path), R2 (a module under `adapters/` at the wrong depth), R3
(a registered adapter's class is not `*Adapter`), R4 (a module that borrows
the word without registering), R5 (an entry point naming a module that does
not exist), R6 (a registered adapter's category disagrees with its
directory), and R7 (a category directory claiming the adapter path with
nothing registered). The checker's 40 unit tests live in
`tests/unit/scripts/test_audit_adapter_naming.py` and pin the fleet's
measured counts, so a scope change is visible rather than silent.

The rule is applied by the plan
`docs/plans/2026-11-23-oneiric-adapter-naming-convention.md` (8 phases,
`REQ-ADAPTERNAME-001..008`). **Phases 2–8 are not started.** The operator
owns `fastblocks` and `splashstand` and has agreed to the MCP tool rename,
so the one step that needed another team's agreement — fastblocks'
`AdapterRegistry` → `ProviderRegistry` and splashstand's
`splashstand_configure_adapter` → `splashstand_configure_provider` — is
unblocked and in scope.

The counts above were re-measured on 2026-11-28: 693 adapter-shaped
modules, 69 registered, and 248 modules with at least one violation
(R1 3, R2 83, R3 4, R4 59, R6 3, R7 109). The fleet grew since the
decision, so the baseline moved with it. Phase 1 is closed apart from
one item: the `naming-exempt: rule-5c` marker is on mahavishnu's
`observability/adapter_runtime.py` but not on crackerjack's vendored
copy, which has no module docstring to carry it and is still reported
as R4.

The checker runs report-only today. It becomes a gate in the plan's
Phase 8, once the residue is cleared; flipping it earlier would make the
fleet red for a reason that is not yet actionable.
