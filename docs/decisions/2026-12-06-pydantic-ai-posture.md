---
status: active
role: canonical
kind: decision
date: 2026-12-06
last_reviewed: 2026-12-18
topic: pydantic-ai-adoption
title: "Pydantic AI posture: Agno stays, Prefect durability waits, and what may be replaced"
related:
  - docs/plans/2026-12-06-pydantic-ai-component-adoption.md
  - docs/plans/2026-11-28-pydantic-ai-adoption-surface-completion.md
  - docs/plans/2026-11-28-native-llm-routing-service-implementation.md
  - docs/plans/2026-11-19-fleet-standardisation.md
  - docs/decisions/2026-11-28-pax-and-bodai-memory.md
  - docs/decisions/2026-11-27-native-llm-routing-service.md
---

# 2026-12-06-pydantic-ai-posture.md

## Context

Three questions were asked on 6 December 2026, after the fleet assessment
(`docs/plans/2026-11-28-pydantic-ai-adoption-surface-completion.md`) and the
routing decision (`docs/decisions/2026-11-27-native-llm-routing-service.md`)
had settled:

1. What would exposing Oneiric adapters as pydantic-ai-pax plugins involve?
2. What can Pydantic AI replace or improve across the fleet's codebases?
3. Should the Agno engine be converted to Pydantic AI, and is the Prefect
   integration useful?

This record answers all three as decisions. The implementation work the
answers authorise is carried by
`docs/plans/2026-12-06-pydantic-ai-component-adoption.md`.

**What was read.** The installed sources, not blog posts: on 6 December 2026,
`pydantic-ai-slim` 2.77.0 in mahavishnu's venv (`pydantic_ai_slim-2.77.0.dist-info`,
`pydantic_graph-2.77.0.dist-info`), and `pydantic-ai-pax` 0.79.0 with
`pydantic-ai-harness` 0.79.0 in the Pax uv-tool venv. Then a file and line
read of mahavishnu, mcp-common, oneiric, akosha, session-buddy and crackerjack.
`pydantic_ai_harness` is not installed in mahavishnu's venv and is not
declared in its `pyproject.toml`. `pydantic_evals` is in no fleet repository
venv; it exists only in the `clai` uv-tool venv, at 2.79.0.

**What was not done.** Nothing was executed. No smoke test, no test suite, no
install. Every claim below is a read of source or configuration.

*That describes the record as it was written on 6 December 2026. Rule 3's
2026-12-09 amendment is the one part of this document that is not a read of
source: it names the resolver run and the PyPI queries it made.*

**What is already settled and is not reopened here.** Option D routing
(`SelectModel` behind a Oneiric-owned gateway, Bifrost deleted); the memory
verdict (`bodai-is-stronger`); pydantic-graph rejected for the fleet's state
machines; pydantic-evals adopted for the evaluation surface; AG-UI, native
tools, caching and multimodal rejected; Logfire not adopted; ACP deferred; Pax
**is adopted** as the main harness on 2026-12-11, without the Phase C pilot
(`docs/decisions/2026-12-11-pax-main-harness-adoption.md`); Oneiric takes no
new dependency. The engine-layer verdict of 27 November stands: narrow the
fleet's engines, do not abandon them.

## Decision rule

### 1. The Agno engine stays as it is

This answers D3 in the umbrella plan's §6.3: **option (b), skip the pilot**,
and option (c), a full migration, is declined for now.

| Our use | Pydantic AI's answer | Verdict |
|---|---|---|
| One stateless `agno.agent.Agent` loop in `mahavishnu/engines/agno_adapter_impl.py` (2,396 lines) | `pydantic_ai.Agent` | Pydantic AI is the better loop, and we already own one: `mahavishnu/adapters/ai/pydantic_ai_adapter.py`. It is registered as an engine (`mahavishnu/engines/__init__.py:114-118`), but the router's `AdapterType` enum has no member for it (`mahavishnu/core/metrics_schema.py:34-40`), so no fallback chain can select it. Phase J fixes the adapter without touching a live engine. |
| `agno.team.Team` and `TeamRunOutput` in `mahavishnu/engines/agno_teams/manager.py`, with `mahavishnu/engines/goal_team_factory.py` (732 lines) | Harness `SubAgents`, or `pydantic-graph` | No drop-in. The Harness is not installed in the fleet venv and its pin is unresolved; pydantic-graph is rejected on evidence. |
| `agno.models.openai.OpenAIChat`, `agno.models.openai.like.OpenAILike`, `agno.models.anthropic.Claude` | `OpenAIChatModel`, `AnthropicModel`, `infer_model` | Drop-in, but this is the model-selection surface the routing service will own. Converting now makes one more routing path. |
| `agno_fallback_model.py` (253 lines, subclasses `agno.models.base.Model`) | `ModelFallback` (a capability in `pydantic_ai.capabilities`) | Only if the whole engine moves; otherwise it stays Agno-bound. |
| `agno.tools.tool` functions in `mahavishnu/engines/agno_tools/` (1,341 lines) | `FunctionToolset`, `@agent.tool_plain` | Mechanical. |
| `agno.tools.mcp.MCPTools` | `MCPToolset` (`pydantic_ai/mcp.py:787`) | Drop-in. |
| `from agno.llm import LLM` in `mahavishnu/core/bootstrap.py:853` | none needed | agno 3.2.1 ships no `agno.llm` module, so the `try` always falls back to `agno.models.base.Model`. Not a migration item. |

**What the umbrella plan already concluded, and where this record differs.**
The umbrella's §4.8.2 is more favourable to a slice than the table above
suggests: its verdict is "REJECT for a framework swap; MIGRATE-CANDIDATE for
one narrow slice", and it finds that the Agno calls are stateless, so "the
migration problem the skill warns about (session and state schema
incompatibility) does not exist here". That is right, and it lowers the cost
of a pilot. It is not the reason to skip one. The reasons are:

1. **The pilot's own goal belongs to another plan.** Phase N exists to
   "find out empirically whether the six-way LLM-routing duplication shrinks".
   That duplication is a model-selection question, and the routing service
   plan owns model selection. Skipping the pilot therefore leaves the
   duplication unmeasured, which is the real cost of option (b), and the
   routing plan is where it should be measured.
2. **The part Pydantic AI does better is the part we already have an adapter
   for.** Fixing and selecting that adapter (Phase J) buys typed output,
   capabilities, usage limits and instrumentation without touching a live
   engine.
3. **The part a conversion would lose is the team and goal machinery**, which
   is why the engine exists. Neither replacement is available today. The
   umbrella's statelessness finding narrows the slice; it does not supply a
   replacement for `TeamMode` or `GoalDrivenTeamFactory`.
4. **Agno is on a live path.** `DEFAULT_FALLBACK_CHAINS[TaskType.AI_TASK]`
   lists `AdapterType.AGNO` first
   (`mahavishnu/core/routing.py:138-143`), so a conversion is a behaviour
   change, not a cleanup.
5. **Pydantic AI has no Agno integration.** There is no `import agno` in its
   source and no `agno` extra on `pydantic-ai-slim`. What exists is a
   comparison page and a migration skill, and that skill's own guidance is to
   keep routing, broadcast, deterministic fan-out, shared-context
   collaboration, aggregation and retries in application code unless parity
   is proved.

### 2. Prefect durability is not applicable today

`pydantic_ai.durable_exec.prefect.PrefectDurability` is a capability in core
(so it does not depend on the Harness pin; `dbos` and `temporal` sit beside it
in the same package). When `agent.run()` is called inside a Prefect `@flow`,
it routes model requests, tool calls and MCP communication through Prefect
tasks, so a retried flow run reuses completed task results instead of calling
the model again. Each kind of task takes a `TaskConfig` with retries, retry
delays and a timeout. Outside a flow it is transparent. Importing it needs the
`prefect` extra on `pydantic-ai-slim`, which mahavishnu's `ai` group does not
declare (`pyproject.toml:395-396`); mahavishnu depends on prefect directly, so it
resolves there, but a repository that does not would have to add the extra.

What it is not: it creates no deployment, no schedule, no work pool, no
flow-run record and no health surface. None of the public methods on our
`PrefectAdapter` is affected.

Our Prefect engine orchestrates repository workflows and runs no model calls,
no tool calls and no MCP calls, so there is no agent I/O to journal. It
becomes useful the moment a Pydantic AI agent runs inside a fleet-owned flow:
our adapter schedules and deploys the flow, and `PrefectDurability` makes the
agent run inside it crash-resistant. The umbrella plan's §6.2 already carries
this as "Prefect COMPOSE", and Phase E already names `PrefectDurability`
among the durable engines and already records the gotcha that
`agent.override(capabilities=...)` silently drops it.

### 3. The Harness pin is a gate, and the floor is `~=2.79`

`pydantic-ai-harness` 0.79.0 pins `pydantic-ai-slim==2.79.0` exactly, and
the published harness 0.80.0 pins `==2.80.0`. Mahavishnu declares the floor
`pydantic-ai-slim[mcp,openai,anthropic,google,groq]~=2.79`
(`pyproject.toml:395-396`) and its lock resolves 2.80.0 (`uv.lock:4913-4914`) —
the published harness's pin. Nothing harness-backed waits on the floor: a
repository on the clause can reach the version its own harness pins.

Adding Pydantic AI to a second repository would let that repository resolve
its own version. The house rule for stable dependencies is a compatible
release clause, so the mechanism is a `~=` floor chosen once and written into
each repository that takes `pydantic-ai-slim`. **Nothing enforces agreement
between repositories**: each has its own lock, and the fleet already resolves
Oneiric independently per repository. The floor is a convention, and the
operator set it on 6 December 2026 at `~=2.79`: a minor floor, so any 2.x
from 2.79.0 up is allowed and 3.0 is not.

Two consequences follow, and both are the operator's to act on:

- **Mahavishnu's lock moved up to the floor on 2026-12-09.** `uv.lock`
  resolves `pydantic-ai-slim` 2.80.0 (`uv.lock:4913-4914`) and the `ai`
  group's clause reads `~=2.79` (`pyproject.toml:395-396`). A pin change and a
  lock move are the operator's, not a phase's.
- **The API checks were made at 2.77.0.** `ModelFallback`,
  `RetryOnModelErrors`, `UsageLimits`, `TestModel` and `FunctionModel` were
  read in the installed 2.77.0 sources. The component plan's Phase 3 repeats
  those checks at the version its own lock resolves.

On 6 December 2026, 2.79.0 is the newest 2.x on PyPI, so `~=2.79` resolves to
the harness's pin in every repository — where the dependency cooldown admits
it. That coincidence ends when 2.80.0 ships: a repository that takes only the
slim package moves on a lock refresh, while a repository that takes the
harness stays at the version its own harness pins — 2.79.0 for harness
0.79.0, and 2.80.0 for harness 0.80.0 once that release is adopted. That is
the drift a minor floor accepts.

**Amended 2026-12-09 — rule 3's revisit trigger fired.** `pydantic-ai-harness`
0.80.0 was published at 01:14:27Z and pins `pydantic-ai-slim==2.80.0`;
`pydantic-ai-slim` 2.80.0 was published four seconds later, at 01:14:31Z. The
harness's pin has moved off the 2.79 line, which is one of the two ways this
rule's trigger can fire.

*This amendment is not a read of source. It queried PyPI's JSON API for the
release timestamps and the harness's pins, and it ran the resolver once with
the operator's floor applied — the clause below says what that run reported,
and the measurements are attributed to the clause they were taken with.*

**The floor does not change.** `~=2.79` is `>=2.79,<3.0`, so it admits every
2.x from 2.79.0 up, 2.80.0 included; the rule's purpose — a repository that
can reach the version the harness pins — is met by the floor as it stands.
What changed is the version a lock refresh resolves, not the clause that
permits it.

**The lock is gated by the repository's own dependency cooldown.** `[tool.uv]`
sets `exclude-newer = "7 days"`, which admits only packages uploaded before
the cutoff, and the cutoff is now minus seven days. A version becomes
admissible once the cutoff reaches its upload, and the cutoff moves — so a
resolution is not a fixed answer: the table's moments say when each version
becomes admissible, and a refresh after one of them takes that version. With
the operator's floor applied, the resolver reported on 2026-12-09 that
`mahavishnu:ai`'s requirement of `>=2.79,<3.dev0` is unsatisfiable — uv
renders `~=2.79` as `>=2.79,<3.dev0`. The failure is not staleness; it is
an empty solution space, and no argument about the lock being "behind"
changes it. The enumeration of what *is* available is the part of that
output that expires — it moves as the window moves — so the fact to carry
is the conclusion: the floor cannot be satisfied until the cutoff reaches
a version it admits, and every release is admissible seven days after its
upload — unless it is carved out of the cooldown, which is the whole point
of the carve-out table and the only way to land early.

**A resolution is gated by its whole dependency closure, and for the extras
this repository requests the closure is two packages.** `pydantic-ai-slim`
2.79.0 and 2.80.0 each pin `pydantic-graph` to the same version, and the
graph is uploaded a few seconds after the slim package — 21:58:48Z against
21:58:44Z for 2.79.0, and 01:14:36Z against 01:14:31Z for 2.80.0. So the
cutoff has to reach the graph's timestamp, not the slim package's. (The
`evals` extra adds a third exact pin, `pydantic-evals==2.80.0`; the `ai`
group here does not request it.) Every moment below is the later upload in
the closure **plus the cooldown's seven days**:

| Resolution | Needs | Eligible from | What a lock refresh takes |
|---|---|---|---|
| 2.77.0 | slim 2.77.0, graph 2.77.0 | 2026-12-05T00:01:35Z | the version the tree resolved before the lock move |
| 2.78.0 | slim 2.78.0, graph 2.78.0 | 2026-12-09T17:49:47Z | inadmissible under the floor the tree now carries, `~=2.79`; the refresh that would take it also takes fastmcp to 4.2.5 |
| 2.79.0 | slim 2.79.0, graph 2.79.0 | 2026-12-11T21:58:48Z | 2.79.0 — the version the **installed** harness (0.79.0) pins |
| 2.80.0 | slim 2.80.0, graph 2.80.0 | 2026-12-16T01:14:36Z | 2.80.0 — the version the **published** harness (0.80.0) pins |

The moments are given to the second, and the cutoff must be strictly past the
upload — the uploads carry fractions (graph 2.80.0 at 01:14:36.457409Z), so a
landing in the same second may still be filtered. A refresh on the wrong side
of a moment finds an empty space rather than an older version: the floor
admits nothing, and the resolver says so.

**A second gate moves fastmcp, and the floor is not its cause.** From 2.78.0
onward `pydantic-ai-slim`'s `mcp` extra caps `fastmcp-slim[client]` at
`<4.2.6`, where 2.77.0 allowed `<5`. The lock now holds fastmcp and
fastmcp-slim 4.2.5 (`uv.lock:1564-1565` and `uv.lock:1576-1577`), and it
holds them because the cap excludes every release at or above 4.2.6. The
floor does not cause the downgrade; it makes it unavoidable, and the lock
records it.

**The cap is a compat pin, and it is about a leak.** It is not a publish
lag: fastmcp-slim 4.2.6 was published on 2026-11-25, eight days before
pydantic-ai-slim 2.78.0 (2026-12-02), and the cap is still there in
2.80.0, so upstream excludes 4.2.6 and later deliberately. Upstream says
why, in the comment on the cap itself: from 4.2.6 a `Client`'s sampling,
elicitation and roots callbacks hold the client, so a kept-alive stdio
connection keeps its transport alive and the server never stops once the
toolset is dropped (pydantic/pydantic-ai#15162, over PrefectHQ/fastmcp#6717;
the cap's PR is #15177 and lifting it is tracked in #15175). An
`MCPToolset` with a sampling model, a sampling handler, an elicitation
handler or roots over stdio therefore leaks its server process and its
connection task, and 4.2.7 still has it.

The leak's trigger is not armed in this repository as it stands. The
adapter builds its toolsets over stdio with no sampling model, sampling
handler, elicitation handler or roots
(`mahavishnu/adapters/ai/pydantic_ai_adapter.py:922`), and it holds them
in a dict (`:930`) that no teardown path drops today. It is one
configuration change away, though, which is why the remedy below is not
free.

**The downgrade is not confined to the optional group.** uv resolves one
version per package for the whole lock, so the `ai` group's cap decides the
version of `fastmcp` that every install takes — including
`uv sync --no-dev`, which is what the MCP server runs on. `fastmcp` is a
main dependency (`pyproject.toml:83`), so the production stack moves with
it. That is also why the lock gains a package (below).

4.2.5 is below the newest release the two carve-out entries exist to admit,
and it makes those entries inert for the resolution: the constraint, not the
cooldown, is what binds. It is not a reintroduction of the advisories those
entries name — `GHSA-7xgj-8392-5q4r` and `GHSA-vqqp-x5qm-5qp4` are both
fixed in 4.1.2, and 4.2.5 is above that — and 4.2.5 satisfies this
repository's own floor (`fastmcp>=4.1.0,<5`).

**The coupling is worth stating, because it puts a second gate in front of
the emergency path.** Those two entries exist for one reason: a fix that
lands inside the cooldown window must be adoptable immediately, or
`uv lock --upgrade` keeps the vulnerable version instead of erroring. They
waive the window for fastmcp unconditionally — and that waiver is inert
here, because the lock holds fastmcp 4.2.5, which was published outside the
window, so nothing is being held inside it. What stands in the way of the
emergency path is the cap: `fastmcp-slim[client]<4.2.6` excludes every
fastmcp release at or above 4.2.6 — the ones those entries exist to admit.

A future fastmcp advisory is therefore remedied by moving
`pydantic-ai-slim` — the remedy that does not trade one hazard for
another. (Dropping the `mcp` extra is a code change rather than a free
exit: `mahavishnu/adapters/ai/pydantic_ai_adapter.py:915` imports
`pydantic_ai.mcp.MCPToolset`.) This repository's own
`[tool.uv] override-dependencies`, which it already uses to hold
`websockets>=17.1,<18.0` against prefect's cap, is the last resort, and
it is not free: `fastmcp>=4.2.6,<5` with
`fastmcp-slim[client,server]>=4.2.6,<5` reinstates exactly the kept-alive
stdio leak the cap exists to prevent, in exchange for the advisory. Both
ceilings have to be kept and the `server` extra too, because `fastmcp`
pins `fastmcp-slim[client,server]` at its own version exactly; overwriting
`fastmcp-slim` alone relaxes `fastmcp`'s exact pin, and newest-preference
then lands the pair on the same release, while the `fastmcp` override is
what keeps `fastmcp` itself from landing below 4.2.6. Taking it means
accepting a server-process leak in exchange for a patched advisory, and
that is the operator's call, not a default.

The floor and the cap are coupled, and the coupling is invisible until a
fix is needed.

**What 4.2.5 gives up, and what it adds, checked against the packages.**
`http_app`'s `max_request_body_size` — the request-body bound — is in 4.2.7
and absent from 4.2.5; this repository's `http_app` wrapper
(`mahavishnu/mcp/bootstrap.py`) forwards every argument, so a bound it
passed would have nowhere to go. 4.2.5's response limiting byte-slices the
text to `max_size` minus the suffix bytes minus a fixed 50-byte estimate of
the JSON wrapper, while 4.2.7 measures the serialized result and keeps the
longest prefix that fits. The estimate is the weaker measure: JSON
escaping and a `meta` payload both push the real result past `max_size`
where 4.2.7's measurement would not.
The `network.transport` and `network.protocol.*` span attributes are in
4.2.5 already and are not lost. No call in this repository passes the
parameter, so the tree does not break under 4.2.5 — but fastmcp's knob is
gone, and nothing in fastmcp replaces it. The MCP SDK still enforces a
bound of its own: `DEFAULT_MAX_REQUEST_BODY_SIZE` is 4 MiB
(`mcp/server/transport_security.py:15`), and that is what a request body is
measured against now. A server that wanted a different one could not set
it.

**What the comparison was, and what it was not.** It was a source-level
read of the two packages against the APIs this repository uses, plus a
symbol-existence check — not a behavioural test of the two releases
against each other. The two releases differ across 58 modules, including
`server/http.py` and `server/middleware/response_limiting.py` (the two
named above) and seven modules under `server/auth/`, where 4.2.7 changes
OAuth response-parameter de-duplication (RFC 6749 §3.1) and drops
`authlib` from the OAuth proxy. That surface is inert here: nothing in
mahavishnu or mcp-common imports `fastmcp.server.auth`, and the module
mcp-common does import — `fastmcp.server.dependencies` — is identical in
both releases, as are `server/context.py` and
`server/middleware/__init__.py`. `server/middleware.py` does differ, but
every symbol this repository imports from it exists in 4.2.5. The claim
being made is that this repository's use of fastmcp is intact under 4.2.5,
not that the two releases are equivalent.

**4.2.5 also adds a package, and that one reaches the shipped server.**
`fastmcp-slim` 4.2.5's `client` and `server` extras pull `authlib` 1.9.11
(`uv.lock:567-568`), which 4.2.7 did not. The chain is the `mcp` extra's:
`pydantic-ai-slim[mcp]` requires `fastmcp-slim[client]`, and fastmcp-slim
4.2.5's `client` extra requires `authlib>=1.9.5`. Upstream's own release
note for 4.2.6 says why it is no longer there — authlib is no longer
installed with fastmcp, because the client and server no longer use it, so
code that imports authlib directly must declare it as its own dependency.
Downgrading to 4.2.5 brings the declaration back. `authlib` is the only
package the lock gains — `cryptography` and `joserfc`, authlib's own
dependencies, were already in it — and it lands in the production closure
rather than in the optional group's, because `fastmcp` is a main dependency
(`pyproject.toml:83`) and uv resolves one version per package for the whole
lock. A new authentication library in the MCP server's runtime is a
supply-chain addition, and it is taken knowingly. `osv-scanner scan source -L uv.lock` reports no issues for the lock, `authlib` included: the
one advisory it finds is PYSEC-2026-2447, which this repository already
filters in `osv-scanner.toml` with a stated reason and which predates
this change.

The `ai` group's clause and the lock land together — a clause at `~=2.79`
with a lock at 2.77.0 makes `uv lock` and `uv sync` fail, so the constraint
cannot land ahead of the resolution it demands — and they landed together on
2026-12-09.

**The operator's choice was whether to land before the cooldown opened.**
`[tool.uv.exclude-newer-package]` is the repo's existing carve-out table,
with three documented classes — the Bodai ecosystem, CVE fixes, and dev-tool
pinning. A fourth entry does not fit any of them, so the operator's action
is to say which class carries it and why. Exempting `pydantic-ai-slim`
**and `pydantic-graph`** buys the 2.80.0 resolution seven days early;
exempting only the slim package does not, because a resolution needs its
whole closure — 2.80.0's graph is still inside the window, so the refresh
either lands on 2.79.0 while the operator believes they took 2.80.0, or
leaves the space empty. Two facts bear on the choice. The tool venv is not
subject to the repository's cooldown, so the fleet's own harness install is
not waiting on it; and the cooldown's purpose is to give a fresh release a
week of scrutiny before any repository adopts it, which 2.80.0 has not had.
Landing on or after 2026-12-11T21:58:48Z instead takes 2.79.0 and needs no
exemption; landing on or after 2026-12-16T01:14:36Z takes 2.80.0 and needs
none either.

**Landed 2026-12-09.** The operator authorised the adoption of the newest
release on 2026-12-09, and `pydantic-ai-slim` 2.80.0 with
`pydantic-graph` 2.80.0 landed in `uv.lock` the same day — seven days
before the cooldown would have admitted them, and four hours after they
were published. Both packages are carved out of the cooldown
(`[tool.uv.exclude-newer-package]`, class 4), because a resolution is
gated by its whole closure and exempting only the slim package would have
left 2.80.0 unreachable.

**The carve-out is bounded, and the bound is also a ceiling.** The two
entries are stamped `2026-12-16T01:14:36Z` — the instant the plain seven-day
cooldown would have admitted 2.80.0 — not `2099-12-31`, which would have
made every future release of these two packages admissible the day it is
published, with no scrutiny window at all. Classes 1-3 can carry an open
stamp because same-day access is their steady state; this class exists for
one adoption. The bound has a cost of its own, and it is the one to watch:
while the two entries stand they are a ceiling, so no `pydantic-ai-slim` or
`pydantic-graph` release published after 2026-12-16T01:14:36Z is eligible
and the plain cooldown does not resume by itself. Deleting the two entries
on or after that instant restores the seven-day window, and by then the
cooldown admits 2.80.0 unaided.

The lock move rule 3 asks for is now satisfied: the `ai` group's clause
reads `~=2.79` and the lock resolves 2.80.0, the version the published
harness pins. The moments in the table above are what the cooldown would
have allowed, and the cost the carve-out took is the fastmcp downgrade
the cap carries and the package that downgrade adds — recorded there, and
taken knowingly.

**Deleted 2026-12-18.** The two class-4 entries expired at
`2026-12-16T01:14:36Z` and were deleted from `[tool.uv.exclude-newer-package]`
in `pyproject.toml` and from `[options.exclude-newer-package]` in `uv.lock`
two days later. The plain seven-day cooldown governs `pydantic-ai-slim` and
`pydantic-graph` again, so the ceiling is gone and every later release is
scrutinised for a week. Both packages remain resolved at 2.80.0, because
`pydantic-ai-slim` 2.81.0 (published 2026-12-11T20:50:45Z) is still inside
the cooldown window; the next refresh after 2026-12-18T20:50:45Z admits it.
`tests/unit/test_lock_clause_guards.py` now asserts that neither package is in
either carve-out table, so a re-added entry fails the guard instead of
passing it vacuously.

### 4. Oneiric adapters as Pax plugins: a candidate with a trigger

The contracts do not match, so this is a bridge package rather than a wrapper.
Oneiric discovers adapters through entry-point groups and `AdapterMetadata`,
resolves them through `AdapterBridge.use()` (`oneiric/adapters/bridge.py:44`),
and gives each a live instance with async `init`, `health` and `cleanup`. Pax
has no entry-point scan: a plugin is a `Plugin` subclass whose `get_*` methods
are collected once at load, declared through a drop-in file, `/plugins add`, or
`.pax/settings.json`.

Three shapes are possible: one aggregating plugin that exposes the catalogue
as commands, status segments and model providers; per-adapter capability
classes; or an MCP route, mounting the fleet's servers (which Pax must
redeclare outside `.mcp.json`).

Two constraints bind any of them. The bridge lives **outside** Oneiric,
because ADR 0001 Rule 2 forbids harness SDK imports in the import graph of
any code path reachable from a component's public surface
(`oneiric/docs/adr/0001-deployability-discipline.md:65-73`). And a status
segment has to read Oneiric's health synchronously: `LifecycleManager.all_statuses()`
(`oneiric/core/lifecycle.py:213`) is already synchronous, but it returns
**cached** state, and the live probe is the async `probe_instance_health`
(`:216`). A segment that renders `all_statuses()` must label it as last-known
state, not health.

None of this is built now, and the question the umbrella plan's Phase C would
have answered is answered: Pax **is** adopted as the main harness — the
operator decided so on 2026-12-11, without the paired pilot
(`docs/decisions/2026-12-11-pax-main-harness-adoption.md`), which supersedes
Phase C. The bridge itself remains a **candidate**, not a decision, and its
disposition is recorded separately:
`docs/decisions/2026-12-11-oneiric-pax-bridge.md` rules that no bridge is
built now, and names the conditions that reopen it.

### 5. What Pydantic AI may replace, supplement, or must not touch

**Replace** (ours goes, theirs arrives):

- Typed extraction. `session_buddy/memory/entity_extractor.py`'s cascade and
  its silent `model_validate_json` fallback become
  `Agent(output_type=ProcessedMemory)`. The loudness comes from deleting the
  outer catch-all, not from the fallback capabilities: `ModelFallback` acts on
  `ModelAPIError`, `ContentFilterError` and `OutputTokenLimitExceeded`
  (`pydantic_ai/capabilities/model_fallback.py:122`), and
  `RetryOnModelErrors` on `TRANSIENT_MODEL_ERRORS`
  (`pydantic_ai/capabilities/retry_on_model_errors.py:44-49`), while a
  malformed output surfaces as `UnexpectedModelBehavior`, a sibling of
  `ModelAPIError` under `AgentRunError` (`pydantic_ai/exceptions.py:607`,
  `:662`). The knob that governs it is the agent's `retries` budget for
  output validation, which defaults to 1.
- Retry and fallback on agent paths. The pydantic-ai adapter's
  `except Exception` loop becomes `RetryOnModelErrors` plus `ModelFallback`
  (umbrella Phase J and K).
- The evaluation machinery, 2,290 lines across `mahavishnu/core/eval/`, to
  pydantic-evals, keeping the SQLite store, the pricing table and the MCP, CLI
  and pool surfaces (umbrella Phase F).
- Free-text `<verdict>` parsing. `parse_verdict` is
  `mahavishnu/core/merge_to_main.py:600`; the block it reads is emitted by
  `mahavishnu/core/merge_review_dispatcher.py:255-256`. Replace with
  `ToolOutput` or the Decisions protocol (umbrella Phase I).
- `chain_agents` string concatenation to `message_history` (umbrella Phase J).

**Supplement** (ours stays, theirs is added):

- `Embedder` beside the three embedding services, for settings merge, usage
  and cost accounting and OpenTelemetry. It has no fallback chain and no
  width gate, which is what Session-Buddy's `reflection/embeddings.py` exists
  for. Gated by rule 6.
- `Instrumentation` as the producer for Akosha's existing `gen_ai.*` columns
  (umbrella Phase L).
- `UsageLimits` beside `mahavishnu/core/budget.py`. The budget module has
  per-run token, turn and wallclock caps (`budget.py:103-105`, enforced at
  `:380-385`), so the gap is narrower than "no cap": there is no request cap
  and no USD cap, and the existing caps are per run and enforced by a
  watchdog, not per call.
- `ResolveModelId` for `resolve_model_id` in
  `mahavishnu/core/model_routing.py:691`.
- `ToolSearch` and `DeferredLoadingToolset`, measured against
  `discover_tools` (umbrella Phase G).

**Must not touch**, and the reason is one sentence: neither framework has
vector similarity at all. Harness `Memory` search is lexical and
`ConversationSearch` is BM25 over `ModelMessage` lists. So vector stores,
tiered governed memory, ed25519 signing, the knowledge graph, anomaly
detection, the code graph, tasks and reminders, pools, job tracking, hook
orchestration, circuit breakers, Oneiric's `FallbackChain` (it serves four
engines), the event bus, the MCP servers, and the Prefect, Hatchet and
LlamaIndex engines are all out of scope. Akosha makes no LLM calls at all, so
there is nothing there to replace.

Two rows from the research are corrected rather than withdrawn:

- `resolve_context_window` is a **harness** symbol
  (`pydantic_ai_harness/compaction/_context_window.py:45`), not a pydantic-ai
  core one. The umbrella plan cites it correctly; the fleet simply has no
  harness installed. The row is not actionable until the pin decision.
- `ConversationSearch` is an `AbstractCapability` over message lists
  (`pydantic_ai_harness/conversation_search/_capability.py:50`), not a library
  that can be pointed at Session-Buddy's flat-text rows, so "a BM25 leg beside
  the cosine search" is not an adoption item. The umbrella already records
  this at `:1631` and `:2873`.

### 6. The fleet embedding width is a prerequisite owned elsewhere

Session-Buddy's code sets the width to 768 in three places:
`session_buddy/memory/embedding_dim.py:39` (`DEFAULT_EMBEDDING_DIM`),
`session_buddy/reflection/embeddings.py:55` (`EMBEDDING_DIM`, bound to it)
and `session_buddy/reflection/embeddings.py:81`
(`OPENAI_EMBEDDING_DIM = 768`, an independent literal). The operator decision
of 20 November, carried by `docs/plans/2026-11-19-fleet-standardisation.md`,
sets it to 1024 with `text-embedding-3-large` and `dimensions` sent whenever
the target width is not native. The routing plan's Task 19 owns the
**declaration** in Session-Buddy ("the routing service therefore owns the
declaration, not the number"). DuckDB cannot widen a fixed-size array, so this
is a re-embed plus a schema migration, and moving one literal without the
other makes every leg ineligible and degrades writes to NULL vectors
silently.

The name `FLEET_EMBEDDING_DIM` comes from Session-Buddy's earlier plan
(a Session-Buddy plan, not tracked here); the
fleet-standardisation plan says `SubstrateSettings` is the source of truth.
The name appears in no code, and Akosha's
`docs/plans/2026-11-17-unified-pgvector-warm-tier.md:116-117` assigns it a
conflicting value (`text-embedding-3-small` at 1536).

No embedding work, including `Embedder`, starts before the width lands.
`Embedder` is compatible with the contract (`EmbeddingSettings` carries
`dimensions`), but the leg has to declare its width capability rather than
infer it from a model name.

### 7. The record has seven corrections owed to the umbrella plan and the routing record

Each is verified against the tree and belongs inside the documents that own
it, not in a new one:

1. **The `pyproject.toml:159` claim is false in six places.** Line 158 is
   `"watchfiles>=1.3.0"` and line 159 is the closing bracket. No
   `pydantic-ai-harness` line exists in the file. The umbrella repeats the
   claim at `:825`, `:1781` and `:4003`, and cites `:159` for the `acp` extra
   at `:4047`, `:4483` and `:4726`. The `ai` group declares
   `pydantic-ai-slim[mcp,openai,anthropic,google,groq]~=2.79` at `:395-396`.
2. **The version table is stale.** §4.1 says the machine resolves 2.71.0 (22
   mentions) and that harness 0.77.0 pins 2.77.0. The lock resolves 2.80.0 —
   mahavishnu's checkout venv holds 2.77.0 until the next `uv sync` — the
   published harness 0.80.0 pins 2.80.0, and the installed
   harness tool venv still holds 0.79.0 and 2.79.0. The historical
   measurements should stay; the sentences that state the present should
   not.
3. **D14's scope is narrower than the deletion the component plan proposes.**
   D14's row (`:4495`) and §6.2's row (`:4470`) name the three provider modules
   and are right that nothing but tests instantiates them. `models.py` is a
   fourth module, live in production
   (`session_buddy/llm_providers.py:14`); `base.py` and `security.py` are a
   fifth and sixth that no row mentions. The operator confirmed the extension
   on 6 December 2026: `base.py` and `security.py` go with the three provider
   modules, and `models.py` stays. The component plan's Phase 4 carries it.
4. **Phase N's status disagrees with itself.** §6.1 lists N as waiting on
   nothing, while §5 and §6.3 say it waits on D3.
5. **The routing decision record is stale too.**
   `docs/decisions/2026-11-27-native-llm-routing-service.md:180` says the
   installed slim is 2.68.0, and `:54` describes `text-embedding-3-large` at
   768 dimensions.
6. **The Pax decision's owed edits have not landed.**
   `docs/decisions/2026-11-28-pax-and-bodai-memory.md` says rules 3 and 4 are
   edits owed to plans another session owns. `mahavishnu/bodai_hook_bridge.py`
   still has no `pax` harness value, and the per-agent scratch notebook is
   still listed in §6.2 with no carrier.
7. **§6.2's output-validation row now has a carrier** for its Session-Buddy
   half: the component plan's Phase 3.

The component plan's Phase 1 owns landing these.

### 8. Minting requirement ids and publishing are the operator's

The umbrella plan's discipline stands: an id is minted with the marker that
implements it, and minting is the operator's call. On 6 December 2026 the
operator chose the timing for this plan's six ids: each is declared in the
plan's frontmatter in the same commit as the marker that implements it, so
the plan declares none until its phase lands.

Publishing is the operator's too: publishing session-buddy and bumping
mahavishnu's `session-buddy>=0.38.1` floor (`pyproject.toml:328`). No phase
here publishes or bumps, and Oneiric's seams reach a consumer only by release
plus a pin bump, which the routing plan records as the critical path
(`docs/plans/2026-11-28-native-llm-routing-service-implementation.md:2315`).

### Revisit triggers

| Rule | What would change it |
|---|---|
| 1 (Agno) | The Harness pin lands, a team-surface replacement exists, and the routing service owns model selection. Then D3 (c) becomes a scoping question rather than a rejection. |
| 2 (Prefect) | The first Pydantic AI agent that runs inside a fleet-owned `@flow`. |
| 3 (pin) | The harness's pin moves off the 2.79 line, or mahavishnu's lock is not moved up to it. |
| 4 (Pax bridge) | **Fired on 2026-12-11.** Pax was adopted as the main harness without the Phase C pilot (`docs/decisions/2026-12-11-pax-main-harness-adoption.md`), so the trigger's condition is met. What it opens is the bridge question, and that is answered by `docs/decisions/2026-12-11-oneiric-pax-bridge.md`: no bridge now, with its own revisit conditions. |
| 5 (replace list) | A framework release that adds vector similarity, or a fleet component that stops needing a governed store. |
| 6 (width) | The fleet-standardisation plan lands 1024 and the routing plan's Task 19 declares it in one place. |

## Consequences

- **No engine moves.** Agno, Prefect, LlamaIndex and Hatchet keep their
  adapters. The routing service remains the only planned owner of model
  selection; the component plan's one new construction site has to take its
  model from the routing service's seam when that lands.
- **The six-way routing duplication stays unmeasured.** That is the price of
  skipping the pilot, and it is why the routing plan, not Phase N, is where it
  should be measured.
- **The first Pydantic AI code in a sibling repository is Session-Buddy's
  extractor**, and it is gated on Phase 2's measurement. The floor is set;
  what remains is mahavishnu's own lock moving up to it. Nothing else in
  session-buddy, crackerjack or akosha changes.
- **The umbrella plan gains a disposition, not a new phase, for Agno.** Phase
  N stays in the document as the record of what a pilot would have measured.
- **Oneiric's additive seams** are recommended and carried by the component
  plan as one gated phase, so they have an owner. Two of the six the research
  named are not seams for adoption and are recorded rather than phased.
- **The Kit is out of scope at code level.** Its runtime is compiled bytecode
  plus a Node build, so no replacement assessment is possible. The only
  Pydantic AI relationship is the Pax MCP route, already decided in
  `docs/decisions/2026-11-28-pax-and-bodai-memory.md`.
- **The cost of this posture is that the fleet keeps two agent loops** (Agno's
  and the pydantic-ai adapter's) for as long as the team surface has no
  replacement. That is a deliberate trade: the alternative is a live-path
  conversion with no parity proof.

## Status

Active. The operator set this status on 6 December 2026 and answered the four
choices the same day: the floor is `~=2.79` (rule 3), D14's deletion extends
to `base.py` and `security.py` (rule 7, item 3), Crackerjack's fixer is
deleted and its provider table kept (the component plan's Phase 6), and the
six requirement ids are minted with their phases (rule 8). The mahavishnu
lock move rule 3 implies landed on 2026-12-09, on the operator's
authorisation; what is still the operator's is publishing.

That lock move is recorded in rule 3's amendment of 2026-12-09: the floor
is `~=2.79`, the lock resolves 2.80.0 — the version the published harness
pins — and it got there seven days before the repository's own dependency
cooldown would have admitted the release, by carving out both packages of
the resolution's closure. The cost it took is recorded beside it: the
`mcp` extra's cap moves fastmcp from 4.2.7 back to 4.2.5 — the lock's one
resolution, so it reaches every install — and that downgrade adds
`authlib` 1.9.11 to the shipped closure.

On 2026-12-26 the operator accepted overriding that `mcp`-extra cap so
Session-Buddy 0.41.0 (which requires `fastmcp>=4.2.9`) resolves with the
`ai` group: see `docs/decisions/2026-12-26-fastmcp-4.2.9-override.md`.
The kept-alive stdio leak the cap guarded against is accepted in the
shipped closure; the override and its guards are removed when upstream
fastmcp fixes the leak or pydantic-ai lifts the cap.

Independent reviewers have checked this record and the plan against the
trees, over several rounds. Their findings are folded in, including the
ones that corrected this record's own earlier claims: the `pyproject.toml`
line number, the size of `core/eval/`, the location of `parse_verdict`, the
existence of a token cap in `budget.py`, and the fact that
`resolve_context_window` is a harness symbol rather than a missing core one.

Rule 1 answers D3 as (b). If that answer is ever revisited, rule 1 and the
Agno rows of the component plan change, and nothing else here does. Phase 4
(the deletion) needs no Pydantic AI, so it waits on neither Phase 3 nor the
lock move rule 3 implies.
