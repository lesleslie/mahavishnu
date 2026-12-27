---
status: complete
role: implementation
date: 2026-11-22
last_reviewed: 2026-12-27
superseded_by:
blocks_on: []
authorization: authorized
topic: fleet-green-baseline
title: "Fleet Green Baseline Repair — six Bodai core repos to a genuinely green, low-noise test baseline"
requirements:
  - id: REQ-GREENBASE-001
    title: "Every test failing on a repo's committed main state passes, with no test weakened to achieve it"
    implementation_repo: oneiric, akosha, crackerjack, mcp-common, mahavishnu, session-buddy
  - id: REQ-GREENBASE-002
    title: "The green baseline is measured one repo at a time, never concurrently across repos"
    # This one is a PROCESS rule, not a code change in the sibling repos.
    # Nothing in oneiric/akosha/crackerjack/mcp-common/session-buddy
    # implements "measure one repo at a time" — those repos are the rule's
    # SUBJECT, not its implementation. The implementation is the
    # measurement procedure this plan owns and the per-repo run logs it
    # records, so it names this repo. Declaring the siblings put it in
    # the audit's "unstamped" bucket, waiting for a marker that has no
    # honest place to live.
    implementation_repo: mahavishnu
    # The anchor the audit can actually check: the runner that enforces the
    # rule (fixed fleet order, exactly one suite at a time, an exclusive
    # whole-run lock). The audit confirms a requirement by finding its id in
    # a .py file, so a declaration that names a repo but not a file leaves
    # the operator with nothing to point at. See REQ-XSTAMP-002 in
    # docs/plans/2026-11-22-cross-repo-requirement-stamping.md.
    anchor: scripts/fleet_baseline_verify.py
  - id: REQ-GREENBASE-003
    title: "The 'coroutine was never awaited' warning class is eliminated in every repo that emits it"
    implementation_repo: oneiric, akosha, crackerjack, mcp-common, mahavishnu, session-buddy
  - id: REQ-GREENBASE-004
    title: "The MCPBaseSettings deprecation warning is removed at its source"
    implementation_repo: mcp-common
  - id: REQ-GREENBASE-005
    title: "Easily-resolvable warning classes are eliminated across the fleet"
    implementation_repo: oneiric, akosha, crackerjack, mcp-common, mahavishnu, session-buddy
---

# Fleet Green Baseline Repair

> **Closed 2026-12-27.** The last open item — the retired Bifrost gateway's
> `config/bifrost/config.template.json`, its two production copiers and its
> six content readers — was satisfied by Plan #9 Task 9's gateway deletion:
> `git ls-files config/bifrost mahavishnu/bifrost` is empty and no code or
> test reference to the template or copiers remains.

> **Bifrost conditioning removed 2026-11-28.** The Bifrost gateway was shut
> down on 2026-11-27 and Claude Code was repointed at
> `https://api.minimax.io/anthropic` directly. Three test pins in this plan
> were conditioned on the gateway and now need re-pointing:
>
> - §4 (around line 250) pins the **pre-Bifrost-cutover** `minimax.io` base
>   URL "when the config now routes through the Bifrost gateway at
>   `127.0.0.1:8471`". The config no longer routes through the gateway, so
>   that pin's premise is gone and the expectation must go back to the direct
>   base URL.
> - The **Bifrost semantic-cache e2e tests** (around line 410) are deleted
>   with the gateway and the semantic cache, so they leave the baseline
>   rather than being repaired.
> - The `bifrost_reachable` / `bifrost_embeddings_usable` guards (around
>   lines 416-418) guarded the gateway's reachability. Without the gateway
>   they are either vacuous or their tests are gone; the reachability they
>   were proving — that *some* embedding provider answers — survives as a
>   direct-provider check.
>
> `docs/decisions/2026-11-27-native-llm-routing-service.md` rule 10 governs
> the deletion.

## 1. Outcome

All six Bodai core repositories (mahavishnu, crackerjack, session-buddy,
akosha, oneiric, mcp-common) have a **genuinely green** test suite on their
committed `main` state, measured one repo at a time, with the trivially
resolvable warning classes eliminated.

We will know it succeeded when a sequential per-repo run reports zero
failures and zero errors, and the warning count has dropped to the residual
set that reflects real, deliberate deprecations rather than accident.

## 2. Goals

1. Eliminate every test failure and error across the six core repos,
   distinguishing a genuine product defect from a broken test, a
   service-dependent integration test, and a load-induced artifact.
2. Eliminate the easily-resolved warning classes: the
   "coroutine was never awaited" family, `PytestReturnNotNoneWarning`,
   `PytestCollectionWarning`, deprecated fixture scoping,
   `datetime.utcnow()`, `asyncio.iscoroutinefunction`, Pydantic
   `model_fields`-on-instance, the sqlite3 default datetime adapter, and
   Typer's unsupported `is_flag`/`flag_value` parameters.
3. Remove the `MCPBaseSettings` deprecation warning at its source, per the
   operator directive that deprecation, legacy support, and backwards
   compatibility are explicitly out of scope for now.
4. Leave behind a **measured, sequential** baseline — not a baseline
   obtained under concurrent load, which manufactures false failures.

## 3. Non-Goals

1. **Not** migrating `MCPBaseSettings` to `OneiricMCPConfig`. That is a
   production refactor across `mcp_common/server/base.py`,
   `mcp_common/cli/factory.py` and `mcp_common/profiles/*.py` with real
   behavioural risk around config layering. It is a separate piece of work.
2. **Not** touching the fleet embedding-width plan, whose execution is
   deferred until this baseline is green.
3. **Not** converting service-dependent integration tests into permanent
   skips. A conditional skip is acceptable only where the service is
   genuinely unreachable and the test still asserts when it is reachable.
4. **Not** changing product behaviour to make a test pass, unless the test
   is asserting the wrong thing.
5. **Not** pushing to origin. Commits are local only.

## 4. Current Findings

Measured 2026-11-22, per-repo full-suite runs:

| Repo | Result | Warnings |
|---|---|---|
| mcp-common | 2041 passed, 20 skipped | 1421 |
| crackerjack | 11772 passed, 127 skipped | 128 |
| oneiric | 1 failed, 4759 passed, 16 skipped | 69 |
| akosha | 1 failed, 3383 passed, 10 skipped | 123 |
| mahavishnu | 17 failed, 2 errors, 20062 passed, 103 skipped | 431 |
| session-buddy | 220 failed, 1 error, 15582 passed (contended run) | 16650 |
| session-buddy (isolated) | **23 failed**, 1508 passed | 348 |

Scope note: the six repositories above are the components the Bodai Kit
project registry names. The `bodai` meta-repository was measured too and is
already green (48 passed). `bodai-plugins` has no development virtualenv and
is not a registered component, so it is out of scope.

### 4.5 Measured before-and-after, mcp-common

The first repo through the full triage → fix → verify cycle:

| | before | after |
|---|---|---|
| passed | 2041 | 2038 |
| skipped | 20 | 20 |
| warnings | 1421 | **0** |

The three-test drop is the `TestMCPBaseSettingsDeprecationWarning` class,
deleted together with the warning it enforced. That is the property being
removed, not a test weakened to make a run pass.

Four findings shape the plan.

**4.1 Concurrent measurement manufactures false failures.** The six suites
above were initially run in parallel. `akosha`'s
`test_python_m_akosha_mcp_imports_and_initializes_tools` failed with
`returncode=-9` (SIGKILL). Re-run alone, the same test **passes in
18.10s** — against the test's own 20.0s subprocess timeout. Under load,
MCP startup exceeded the ceiling and the helper killed the process. The
failure is a real test fragility (no headroom), not a product defect, and
the repair is to widen the budget while keeping the assertion meaningful.

**4.2 The oneiric failure is a broken test, not a broken product.**
`oneiric/core/security.py:136` implements `constant_time_compare` with
`hmac.compare_digest`, the canonical constant-time primitive. Measured
directly with interleaved sampling: equal = 1.384 us, unequal = 1.256 us,
ratio 0.9x — genuinely constant time. The test
(`tests/core/test_security.py::TestConstantTimeComparison::test_comparison_timing_consistency`)
is unsound in three ways: it compares two strings of **different length**
("test" is 4 characters, "world" is 5), so the two calls take materially
different code paths; it runs the two loops **sequentially** without
interleaving, so the second loop absorbs warm-up noise; and it asserts on
arithmetic **means** of wall-clock samples, which is a statistical claim it
cannot reliably make. The repair keeps the intent — prove comparison time
does not depend on where the first difference falls — and makes the
measurement sound.

**4.3 The `MCPBaseSettings` deprecation warning is ~1400 of mcp-common's
1421 warnings.** It is emitted by `mcp_common/config/base.py:98`
`model_post_init` on *every* instantiation. Breakdown: 1100 in
`tests/performance/test_config_benchmarks.py`, 128 in `tests/test_config.py`,
103 in `tests/test_profiles.py`, 41 in the config-security tests. The hook is
defined in exactly one place fleet-wide and no subclass overrides it or
calls `super()`, so deleting it is safe. Per the operator directive, the
warning goes and no back-compat work is done to preserve it.

**4.4 The dominant fleet-wide warning class is a mock-shape defect, and it
lives in the tests, not the production code.** The "coroutine was never
awaited" warnings point at *production* lines
(`akosha/ingestion/code_graph_ingester.py:107`,
`akosha/ingestion/otel_ingester.py:148`,
`crackerjack/core/resource_manager.py:202`,
`crackerjack/core/service_watchdog.py:100`) only because that is where the
un-awaited coroutine object is finally discarded. The defect is that an
async callable is replaced by a plain `MagicMock`, so calling it produces a
coroutine nobody awaits. The repair belongs in the test doubles.

A fifth finding constrains the warning work: **a warning is sometimes the
subject under test.** `crackerjack`'s `tests/test_hook_executor.py` uses
`asyncio.iscoroutinefunction` as *sample text* in a fixture; the test
fixtures that use short HMAC keys may be testing short-key rejection
deliberately. Each warning must be checked against that before it is
"fixed".

**4.6 The verification pass has to judge the diff, not the summary.** The
risk table below names "a fix weakens a test rather than repairing it" as a
medium-likelihood risk, and it is the risk that actually materialised — not
in the first repo through the cycle, but in the second workflow's mahavishnu
fix pass. That pass deleted the working MCP tool
`mahavishnu_index_code_graph` *together with* the nine-test file
(`tests/unit/test_session_buddy_dead_stub_removal.py`) that pinned its
contract, and replaced the contract with
`assert "mahavishnu_index_code_graph" not in stub.tools` — a test asserting
the capability is **gone**. The tool's only offence was calling
`_warn_code_intel_deprecation(...)`, and `code_index.index_repo` is a
Python path, not an MCP tool group, so no other MCP surface reaches it:
deleting the tool removed the only MCP path to code-graph indexing. The
correction keeps the tool and removes only the warning. The tell was
mechanical: `scripts/check_mcp_tool_surface.py` went from clean to one
violation ("served by mahavishnu but missing from `get_tool_versions`"),
because the deletion *created* registry drift rather than fixing it.

**4.7 Two of the failures were real product defects, not broken tests.**
`akosha/api/middleware.py` declared `require_role` and `require_permission`
`async` although they await nothing, so the module-level
`require_admin = require_role(Role.ADMIN)` bound a **coroutine object**
rather than a callable — every `Depends(require_admin)` in production would
have been handed a coroutine. `mahavishnu`'s
`core/worktree_providers/session_buddy.py` and `pools/session_buddy_pool.py`
called Session-Buddy MCP tools by bare names (`create_worktree`,
`create_pool`, `execute_on_pool`, `subagent_marker`) when Session-Buddy
registers them with the component prefix (`session_buddy_create_worktree`,
`session_buddy_create_pool`, `session_buddy_execute_on_pool`,
`session_buddy_subagent_marker`). That is why the worktree tests reported
"No healthy worktree provider available" — the provider was healthy and its
tool names were simply wrong.

**4.8 session-buddy's 220 "failures" were 23.** The session-buddy suite
(562 files, ~2h45m serially) was run while the machine was contended, and
reported **220 failed, 1 error, 15582 passed**. Re-running only the 45
affected files on a quiet machine produced **23 failed, 1508 passed**. The
other 197 were load artifacts: the whole DuckDB cluster, the whole
quality-scoring cluster, the whole lifecycle cluster and the whole
multi-project cluster pass in isolation. Six of the 23 were one stale-test
family (§4.9), leaving **17 real failures** across seven clusters.

This is the §4.1 finding at fleet scale, and it is why the isolation re-run
is a gate rather than a courtesy: a full-suite failure count on a shared
machine is not a defect count.

**4.9 A required dataclass field was added without updating its test call
sites.** `session_buddy/mcp/signer_feed.py:176` declares `SignerFeedState`
with `manifest` and `signer` as required fields — the lifespan always builds
the state with both. Seven constructions in `tests/test_skills_signer.py`
omitted `signer`, so each raised `TypeError` **in the constructor**, before
reaching a single assertion. The repair routes every construction through one
`_feed_state()` helper that mirrors the production call shape. The signer's
keypair stays unrelated to the manifest's, exactly as in the lifespan's own
construction: `is_ok()` reads only the manifest and `as_dict()` never touches
the signer.

**4.10 The session-buddy multi-project tables were dropped by a schema
promotion and never recreated.** `project_groups`, `project_dependencies`
and `session_links` lived in the retired V1 reflection schema and went with
it on 2026-10-04. The `MultiProjectCoordinator` still reads and writes them
in the *same* database, so every coordinator write failed with a DuckDB
`CatalogException` ("Table with name project_groups does not exist"). The
repair recreates them in the V2 DDL (`session_buddy/memory/schema_v2.py`)
against that same database. This is a third real product defect, alongside
the two in §4.7.

The 17 remaining failures cluster into seven independent root causes:
the `/health` aggregator not exposing the four mandatory wire fields
(`feed_entities_count` and friends) that its sibling `SignerFeedState`
does expose; `run_all_doctor_checks` running nine checks where the test
pins ten; an intent-detection confidence formula that now scores 0.9346
where the test pins 0.8; two checkpoint-accounting tests that expect a
`cross_repo_work_v2` row the checkpoint's deliberate routine-skip policy
declines to write; a migration step copying rows into `conversations_new`
in violation of that table's `source_type` CHECK constraint; a LLM-provider
test pinning the pre-Bifrost-cutover `minimax.io` base URL on the premise
that the config routes through the Bifrost gateway at `127.0.0.1:8471`
(the gateway has since been shut down and the config no longer routes
through it -- see the retirement note at the top of this plan, and
`docs/decisions/2026-11-27-native-llm-routing-service.md` rule 10); and
an MCP-baseline test asserting a deprecated `ping` alias must *remain*,
which the operator's no-deprecation directive makes backwards.

**4.11 The cross-repo accounting path could never write a row.** The
`conversation_id` was typed as a 26-character ULID, but the live
conversation id is a 32-character UUID7 hex: `SessionLifecycleManager`
mints it as `uuid7().hex` and `session_windows.id` — the join key —
holds that form. Every `CrossRepoWorkRowCreate` therefore raised
`ValidationError("String should have at most 26 characters")`, so the
accountant wrote nothing for **any** session. The G6 sentinel swallowed
it into a `cross_repo_capture_failed` warning, which is why the symptom
was "got 0 rows" rather than a traceback. The MCP tool
`session_buddy_store_cross_repo_work` carried the same stale
constraint, so it could not accept a conversation id that exists. The
`ulid_to_uuid7` migration UDF confirms the direction of travel: the
fleet converted ULIDs *to* UUID7, and the type annotation was left
behind.

**4.12 Migration 007's CHECK constraint contradicted its own schema
reference.** `007_id_swap_load_bearing.sql` rebuilds `conversations` with
a `source_type` CHECK constraint whose vocabulary
(`conversation`, `reflection`, `code_graph`, `session_window`,
`memory_access`, `imported`) is **disjoint** from the one
`schema_v2.py:76-80` declares (`claude_code`, `crackerjack`,
`mahavishnu_workflow`, `manual`, `migration`) — even though the
migration's own header cites `schema_v2.py` as its schema reference.
Rows the bundle itself writes carry `migration` (001, line 259) and rows
carried over from `conversations_v2` carry the live adapter's values,
so the copy failed with a DuckDB `ConstraintError` on any database that
had such a row.

**4.13 The intent-detection fixture was ambiguous by construction.** The
accuracy test paired each tool's *pattern* phrase with a topic lifted
from a *sibling* tool's *semantic example*: "search for database
patterns" is `quick_search`'s example ("Quick search for database
patterns") minus "quick", and "Any insights on error handling?" is
`search_by_concept`'s example ("Anything about error handling?"). With
the semantic arm reachable, the detector resolved both to the sibling
tool — which is exactly the contract
`session-buddy/tests/unit/test_intent_detection_tools.py:405-408` already pins (the
higher-confidence arm wins, the other is offered as an alternative, and
the result is flagged `disambiguation_needed`). The fixture now uses
each tool's own pattern and its own vocabulary, and a new
`TestAmbiguousRouting` case keeps the original phrasings covered by
asserting the disambiguation contract.

**4.14 Two wire shapes for the same feed still coexist across the fleet.**
The canonical cross-component wire contract is `mcp_common.health.aggregator.FeedSnapshot`
— the bare names `entities_count`, `last_updated_timestamp`,
`cycles_total`, `errors_total`. The `/health` endpoint emits those. But a
component's own feed `as_dict()` still emits the pre-rename
`feed_entities_count` / `feed_last_updated_timestamp` spelling, in
`session_buddy/mcp/signer_feed.py:220`, `mahavishnu/mcp/signer_feed.py`,
`mahavishnu/mcp/eval_feed.py:113`, `mahavishnu/plan_index/health.py:87`
and `akosha/mcp/signer_feed.py:107` — and each of those payloads is pinned
by its own repo's tests (108 references in mahavishnu, 47 in akosha).

The two layers do not actually collide: the aggregator copies the
`HealthFeedState` **attributes**, never a component's `as_dict()`, so the
`feed_`-prefixed payloads are inert with respect to `/health`. What *is*
wrong is `mahavishnu/mcp/eval_feed.py:5`, whose docstring claims the
canonical aggregator "expects `feed_entities_count`" — it does not, and
that claim would mislead the next person to touch the feed contract.

Renaming the `as_dict()` payloads fleet-wide is a **contract change, not a
test repair**: it would touch four repos and every test that pins the
current spelling, and it needs its own plan. This baseline records the
observation; it does not make the change.

**4.15 Three repos shipped the same 31-byte default dev JWT secret, and
PyJWT's HMAC floor is 32 bytes.** `mahavishnu/websocket/auth.py`,
`session_buddy/realtime/auth.py` and `akosha/websocket/auth.py` each
defaulted their signing secret to `"dev-secret-change-in-production"` —
**31 bytes**. PyJWT's `HMACAlgorithm.check_key_length()` refuses to sign
with an HMAC key shorter than the SHA256 digest size and raises
`InsecureKeyLengthWarning`, so every websocket token minted in dev mode
without the env var set emitted that warning. The default is now 35 bytes
in all three, and the "you are using the default secret" equality guard in
each `get_authenticator()` was updated to match, so the guard still fires
on the new default. An operator-supplied secret shorter than 32 bytes still
warns — that warning is about their key, not ours.

The same class of defect was already solved once in the fleet:
`mcp_common/websocket/auth.py` declares `DEFAULT_TEST_SECRET` at 40 bytes
for exactly this reason, under `REQ-GREENBASE-005`. The three siblings had
drifted from it.

**4.16 The akosha "coroutine was never awaited" warnings are three
distinct mock-shape defects, and one of them was silently flipping a
boolean.** All eight trace to the same rule §4.4 states — an async callable
replaced by a mock whose shape does not match the real object — but they
take three different forms:

- **`websocket.user` on a bare `AsyncMock`.** `on_connect` reads
  `getattr(websocket, "user", None)`. On an `AsyncMock` *every* attribute
  exists, so `websocket.user` is a mock and the `user.get("user_id")` inside
  `on_connect` returns a coroutine nobody awaits — **six** of the eight
  warnings. The file already sets `mock_websocket.user = None` at five other
  call sites; the six that warned had simply missed it.
- **`shell_instance.start` as an `AsyncMock`.** `akosha/cli.py:317` calls
  `start()` **synchronously** — `AkoshaShell.start` intentionally overrides
  the already-sync `AdminShell.start`, and the IPython shell blocks until
  exit. The test's `AsyncMock` made `start()` return a coroutine that
  production never awaits. Using a sync mock also *pins* the contract: if
  `start` ever became a coroutine function, the `await` production would
  need would fail loudly in the test instead of silently leaking a
  coroutine.
- **`otel_poll_task.done()` on an `AsyncMock`.** The production probe
  calls `task.done()` synchronously — it is `asyncio.Task.done()`. The mock
  returned a coroutine, so `not otel_poll_task.done()` evaluated
  `not <coroutine>` as **False**: the poll task computed as *not* alive,
  even though the test's own comment said `otel_task_alive=True` and the
  case under test is an alive poll task. The formula happened to reach the
  same verdict through `otel_running`, so no assertion changed — but the
  mock was lying about the state it claimed to model. The same file already
  had the correct pattern for the kg refresh task (`_FakeTask` with a sync
  `done`); the otel task was simply written before that lesson was applied.

**4.17 The registry guard pinned a number that is a property of whichever
machine last regenerated the registry.** `crackerjack`'s
`test_registry_matches_known_active_repos` asserted
`len(repos) == 34`. But `BODAI_REPO_REGISTRY.md` is *generated* by
`scripts/regen_bodai_registry.py` from two sources: the per-machine
`settings/ecosystem.yaml` (gitignored) and the tracked
`settings/registry_metadata.yaml`. The generator withholds every repo the
catalog marks `visibility: private` from **every** section of the
rendered document, and that marker lives in the gitignored file — so a
machine whose catalog marks no private repos publishes more rows than one
that does, and both renderings are correct. Measured on 2026-11-22:
HEAD's tracked registry publishes **34** rows, this machine's working
copy publishes **31**.

Updating the literal to 31 would break every machine that does *not*
withhold those repos; leaving it at 34 breaks this one. The guard is now
two layers, both reading tracked state only:

1. **Self-consistency** — the published total equals the rows in the
   active tables, every summary bullet equals the rows in its own
   section, the bullets sum to the published total, the build-system
   guard can parse exactly the repos the registry publishes, and the
   count is not catastrophically low. The generator derives the summary
   counts from the same buckets it renders the tables from, so these hold
   on every machine and every rendering.
2. **Tracked roster** — the tracked overlay's `repos:` map is the roster
   of published repos. A repo it lists must appear in the tables unless
   the same overlay excludes or archives it; a repo it withholds must
   not appear at all. This is the approval signal the pinned count used
   to provide, expressed against state that does not vary per machine.

Layer 1 alone cannot see a repo dropped from the tables *together with*
its summary bullet — the document would still agree with itself. Layer 2
closes exactly that hole, and it is the case the old count caught.

The per-machine `settings/registry_metadata.local.yaml` is deliberately
**not** read: it is gitignored, so reading it would make the verdict
depend on the machine, which is the thing this change exists to avoid.

**4.18 Two mahavishnu failures were the operator's account, not the
repository.** The Bifrost semantic-cache e2e tests failed with
`expected a similarity hit, got 'direct'`, and the embedding probe
returned HTTP 429 `insufficient_quota` — *"You have no credits
remaining"* — from the configured OpenAI credential. Without embeddings
the gateway's cache degrades to exact matching, so the similarity hit
the test measures cannot happen. The repair follows the convention those
modules already use for every other live dependency (`bifrost_reachable`
skips when the gateway is down; the embedding test already skipped when
`OPENAI_API_KEY` was absent): a `bifrost_embeddings_usable` guard skips
— naming the cause — when the credential cannot serve embeddings (401 or
429\) and **fails hard on every other status**, so a routing bug or a
gateway 500 is still a failure. The operator's account balance is not a
repository defect, but it is a real condition and is reported.

The RunPod smoke test was the other one. It built its pool config before
`RunPodPool` became a thin client to a pre-existing serverless endpoint;
the pool now requires `endpoint_id` and raises `ValueError` without one,
so the fixture errored at setup. The test now reads
`RUNPOD_ENDPOINT_ID` — the env var `gpu_handler_pool.py` and
`demo_cli.py` already use — and skips unless both it and
`RUNPOD_API_KEY` are set. The GPU type, dependencies and handler live
server-side, so the remaining fields are informational and now say so.

**4.19 The jot semantic scorer calls an async embeddings service from
sync code, so the semantic fallback can never score anything.** The
"coroutine was never awaited" warning pointed at
`mahavishnu/jot/drain.py:1219` → `_semantic_score` →
`embeddings.embed([jot_text, ctx_text])`. `OneiricEmbeddingsAdapter.embed`
is `async def` (`mahavishnu/core/embeddings_oneiric.py:262`) — it awaits
the oneiric service — so the call returns a coroutine. `_semantic_score`
is **sync**, and it is reached from `cmd_resurface`
(`mahavishnu/jot/cli.py:360`), a sync CLI command with no event loop to
await on.

The coroutine then fell through the *defensive* branch
(`not emb or len(emb) < 2 ...`, guarded by `except TypeError`) and the
semantic path degraded to `0.0` with `embeddings_down`. That is the
sentinel pattern §4.7 describes: the defensive handler was reached by
accident — `not <coroutine>` is False and `len(<coroutine>)` raises
`TypeError` — and it hid the fact that **the semantic fallback never
scores anything**. `_build_embeddings_adapter`'s own docstring says
"Tests monkeypatch this to provide a **sync** stub matching the
`embed()` contract", so the caller and the contract agree that `embed()`
is sync; the adapter is the one out of contract.

The warning cleanup and the feature repair are different sizes of work,
and this baseline does the first:

- **Done here** — `_semantic_score` detects the coroutine explicitly,
  closes it (so it is not reported as never awaited), and degrades with
  the reason named rather than by accident. A new test pins that the
  coroutine is *closed* (`inspect.getcoroutinestate(...) == "CORO_CLOSED"`),
  not merely unwarned.
- **Not done here — a feature repair, needing its own plan** — making the
  semantic path actually score needs the adapter and the scorer to agree
  on an event loop. Three things have to be true at once: the scoring
  chain must be async-aware end to end (`surface_relevant` is called
  from a sync CLI), the embeddings service caches an `httpx.AsyncClient`
  that binds to the loop that created it, so every embedding call in one
  fallback must share **one** loop, and the adapter never calls
  `EmbeddingService.initialize()`, so its backend is never selected
  (`is_available()` is False from the moment it is built). Fixing that
  is a change to how jot surfacing scores, not a warning cleanup.

**4.20 `validate_certificate` reported every certificate as invalid.**
The `CryptographyDeprecationWarning` that surfaced in mahavishnu's run
came from `mcp_common/websocket/tls.py:327-334`, and reading it showed
the warning was the *symptom* of a defect. The function compared an
aware `datetime.now(UTC)` with cryptography's **naive**
`cert.not_valid_after`:

```python
now = datetime.now(UTC)
if now > cert.not_valid_after:
```

Comparing an aware datetime with a naive one raises `TypeError` — *"can't
compare offset-naive and offset-aware datetimes"* — and the handler at
the bottom of the function catches `TypeError`, so the exception became
`"Failed to validate certificate: ..."` with `valid` left `False`. The
caller in `websocket/server.py:216` therefore saw a TLS server that could
never be valid. Measured directly: the old comparison raises; the
`_utc` properties compare cleanly.

The fix is the `not_valid_before_utc` / `not_valid_after_utc`
properties — the timezone-aware ones, available since cryptography 42
(mcp-common pins `cryptography>=50.0.2`). The `.replace(tzinfo=None)`
juggling around the naive value goes with it, because both sides of the
subtraction are aware now.

The reason this was invisible is worth recording: **`validate_certificate`
had no test that exercised it.** `mcp-common/tests/test_websocket_server.py`
only ever *mocks* it. A function whose every test is a mock is a
function whose behaviour is unknown — the coverage number said the lines
were covered, and the meaning was the opposite.
`mcp-common/tests/test_websocket_tls.py` now drives the real function
with a real self-signed certificate: current, expired, inside the
warning window, and a missing file.

### 4.21 The mid-session sequential measurement is stale by construction

`scripts/fleet_baseline_verify.py` was run over the whole fleet under the
exclusive lock, one repo at a time. Its record:

| Repo | Result | Warnings | Wall clock |
|---|---|---|---|
| mcp-common | green — 2038 passed, 0 failed, 20 skipped | **0** | 107.8 s |
| oneiric | green — 4760 passed, 0 failed, 16 skipped | 41 | 274.2 s |
| akosha | green — 3384 passed, 0 failed, 10 skipped | 45 | 336.7 s |
| crackerjack | red — 11770 passed, **1 failed**, 125 skipped | 98 | 1037.1 s |
| mahavishnu | red — 20035 passed, **9 failed**, 105 skipped | 137 | 1941.8 s |

**This table is evidence of the fixes, not of the current state.** Every
one of those legs was captured *before* the repairs it would have counted.
The akosha leg ran 17:38→17:51 and still reports the 31-byte HMAC warning
that `2e0fb96` fixed at 18:18. The mahavishnu leg ran 17:47→18:41 and
still reports the 9-byte HMAC key and the cryptography naive-datetime
deprecation that the later commits removed. Only the session-buddy leg,
which started after every session-buddy fix was committed, is current.

The five failures the mahavishnu leg reports map one-for-one onto repairs
that landed afterwards — the RunPod `endpoint_id` contract (§4.18), the
health-tool deprecation assertion, the requirements audit, the Bifrost
embedding credential, and the jot property test — and the one crackerjack
failure is the registry row-count guard that `7552128e` replaced with a
self-consistency guard (§4.17). A fresh measurement is the only thing
that closes the loop, which is what Phase 4 does.

### 4.22 The Typer `is_flag` warning is stale-install drift, not a source defect

Every recorded log carries one Typer warning:

```
DeprecationWarning: The 'is_flag' and 'flag_value' parameters are not
supported by Typer and will be removed entirely in a future release.
```

It reads as a fleet defect, and it was recorded as one. It is not.

**Typer's own source** (`models.py:478` inside the `typer` package) warns when
`is_flag is not None` and then **never passes the value to Click** — the
flag-ness is derived from the type annotation instead. So the parameter is
a no-op in Typer, and dropping it is behaviour-preserving.

**The fleet's source is already clean.** The only `is_flag` left in the
six repositories is:

| Site | What it is |
|---|---|
| `akosha/akosha/cli/commands/migrate.py:26,132` | `click.option(..., is_flag=True)` — Click's own parameter, legitimate |
| `mahavishnu/mahavishnu/task_cli.py:180,291,420,482` | `click.option(..., is_flag=True)` — same |
| `mahavishnu/scripts/{batch_version_init,agent_versioning}.py`, `mahavishnu/mahavishnu/cli/help_cli.py` | `click.option(..., is_flag=True)` — same |
| `oneiric/oneiric/cli/{base,__init__}.py` | only comments, explaining the removal |
| `session-buddy/.../_is_flag_with_value` | an unrelated helper of that name |

None of them is `typer.Option`. The warning's reported location,
`params.py:788` inside the `typer` package, is useless for attribution: `warnings.warn(..., stacklevel=2)` inside `ParameterInfo.__init__` always points at Typer's
own `Option()` wrapper, never at the code that called it.

**The real source is the installed wheel.** Each repo's virtualenv
carries a *published* oneiric, and that build still has the parameter:

```
mahavishnu/.venv/.../oneiric/cli/base.py:125:    is_flag=True,
akosha/.venv/.../oneiric/cli/base.py:125:        is_flag=True,
session-buddy/.venv/.../oneiric/cli/base.py:125:  is_flag=True,
crackerjack/.venv/.../oneiric/cli/base.py:125:    is_flag=True,
mcp-common/.venv/.../oneiric/cli/base.py:125:     is_flag=True,
```

The oneiric *repository* is at version 0.39.1 and the venvs are at 0.39.1
(crackerjack still at 0.39.0) — the same version number, but a build
that predates the removal. oneiric's own virtualenv installs it
editable, which is why oneiric's suite never emitted the warning.

So this residual is **publish-gated, not code-gated**: republishing
oneiric and re-syncing each repo clears it. Publishing is the operator's
stage (`feedback-mcp-common-version-bump-is-user`), so it is recorded
here rather than worked around. A `uv sync` alone may not be enough,
because the resolver can satisfy the same version number from cache.

### 4.23 The "never awaited" family, and a verification method that does not work

Nine of the remaining warnings were `coroutine ... was never awaited`.
They are one defect with many faces: an awaitable is built, handed to
something that never runs it, and dropped.

**The verification method matters more than the fix here.** The obvious
check — `pytest -W error::RuntimeWarning` — has **no teeth** for this
class. The notice is emitted by CPython's *garbage collector* finalizer
(`_warn_unawaited_coroutine`), not where the coroutine was created. A
`simplefilter("error")` therefore raises inside `__del__`, where Python
prints *"Exception ignored while finalizing coroutine"* and swallows it.
A suite run with that flag reports green with the leaks still in place.

What does surface them is pytest's own post-test heap sweep
(`_pytest/unraisableexception.py`), which is why the recorded notice
for a leak created in `test_create_handles_exception` appears against
`test_update_handles_exception`. **The reported line is where the
collector ran, not where the coroutine was born** — so the reported
location is a starting point, never the diagnosis.

That has two consequences for the fixes:

1. The fix belongs at the point where the awaitable is dropped, not at
   the point the notice surfaces. Every repair here closes (or
   cancels) the awaitable where it is abandoned.
2. An isolated run of the offending file may show **no warning at all**:
   the reference cycle the coroutine shares with the raised exception
   is collected by the cyclic collector, and in isolation that can
   happen after pytest's capture window closes. The regression tests
   therefore assert on the awaitable's own state
   (`inspect.getcoroutinestate(...) == "CORO_CLOSED"`) rather than on
   the warning, which is deterministic.

**What the sweep found.** Two of the nine were **product defects**, and
both are now covered by regression tests that fail without the fix:

- `crackerjack/core/timeout_manager.py` — `with_timeout` takes an
  already-created awaitable. When the circuit breaker was open it
  raised without running that awaitable, leaving it suspended.
- `crackerjack/core/runtime_facts.py` — the tool-enumeration fallback
  called `asyncio.run` unconditionally. The conditional that was meant
  to distinguish "a loop is running here" from "no loop is running
  here" had **identical branches**, so it distinguished nothing: in a
  thread that already runs a loop, `asyncio.run` refuses to start a
  second one, raises, and drops the coroutine it was handed.

The other seven were test doubles with the wrong shape: a mocked
`run_sync` that raised instead of awaiting, a mocked `asyncio.run` that
never ran what it was given, and three async stubs standing in for
synchronous product APIs.

**One near-miss worth recording.** The embeddings stub in
`tests/conftest.py` has a docstring saying it returns a *sync* stub
while the code says `async def`. Making the code match the docstring
looked like the obvious repair — and it **broke a property test**:
`test_empty_jot_text_never_surfaces` asserts that a jot with no
lexical overlap never surfaces, and that invariant only holds while the
semantic path is degraded. The stub stays async (it matches the real
`OneiricEmbeddingsAdapter`), `mahavishnu/jot/drain.py` closes the
coroutine the sync scorer cannot await, and the docstring now records
why the stub must not be made synchronous.

### 4.24 The measurement caught a regression the earlier legs could not

The first leg of the final sequential measurement turned mcp-common
**red** — four failures in `tests/unit/test_websocket_tls.py`, the file
this session's own certificate fix had been sitting next to.

The earlier legs had all shown mcp-common green, so this looked like new
damage. It was not: it was a defect that had been there the whole time,
in a file the earlier legs never exercised, and that the earlier
measurement could not have found.

`tests/unit/test_websocket_tls.py` already existed, with seventeen
tests, and its `_FakeCertificate` double modelled the certificate API
this way:

```python
self.not_valid_before = not_valid_before   # aware datetime
self.not_valid_after = not_valid_after     # aware datetime
```

Real `cryptography` does not do that. Since 42 it returns a **naive**
datetime from the deprecated `not_valid_before`/`not_valid_after` and an
**aware** one from `not_valid_before_utc`/`not_valid_after_utc`. The
double modelled only the deprecated pair, and gave it values the real
API never returns.

That is why the double passed before the fix and failed after it. Before,
the product compared `datetime.now(UTC)` with `cert.not_valid_after` —
the double's aware value — and the comparison worked. The real bug was
invisible: against a real certificate that property is naive, so the same
comparison raised `TypeError` and every certificate was reported invalid.

After the fix, the product reads `cert.not_valid_after_utc`. The double
had no such attribute, the handler turned the `AttributeError` into
"Failed to validate certificate", and all four tests that assert a
certificate validates failed.

The double now models both properties the way `cryptography` does —
naive from the deprecated pair, aware from the `_utc` pair. No assertion
changed. The lesson is the one this plan keeps re-learning: **a test
double that does not model the real API cannot exercise a fix that moves
onto the real API**, and the only way to find that out is to run the
suite that contains it.

A second finding came out of the same review, in a different repo.
`crackerjack/managers/hook_manager.py` wrapped its whole orchestration
branch in `try: ... except RuntimeError:` — the `except` was meant to
catch the `asyncio.get_running_loop()` probe failing, but it also caught
any `RuntimeError` the orchestrated run itself raised. The fallback then
called `asyncio.run` in a thread that already runs a loop, which raises
*"asyncio.run() cannot be called from a running event loop"*, masking
the original error and orphaning a second coroutine. The `except` now
covers the probe alone, at all three sites.

### 4.25 The last red leg: a test bound to a file the server does not read

mahavishnu's leg finished with two failures. One was the TUI race (§4.19)
and the other was a single assertion in
`tests/integration/test_bifrost_semantic_cache_e2e.py`:

```
E  AssertionError: cache used embedding model 'text-embedding-3-large',
E                 expected 'text-embedding-3-small'
```

The cache had done everything the test asked of it. The semantic hit
landed, the hit type was `semantic`, the similarity cleared the
threshold — and the *gateway* was using `text-embedding-3-large`. The
test expected `text-embedding-3-small` because its `live_config` fixture
read `~/.config/bifrost/config.json` and called that "the config the
running gateway actually loaded".

It is not. Bifrost v2 keeps its runtime configuration in **SQLite**
(`~/.config/bifrost/config.db`): `config_plugins`, `config_keys`,
`config_vector_store`, `routing_rules`. The `config.json` file beside it
is the **first-run seed** that `mahavishnu bifrost rebootstrap` copies
the repo template into. This repo already says so, twice, in its own
source: `mahavishnu/bifrost/lifecycle.py`'s `sync_config` docstring —
*"The config **database is not stale** … it is the authoritative store …
`config.json` is only a first-run seed"* — and
`tests/unit/test_bifrost_config_template.py` — *"The live store in
`~/.config/bifrost/config.db` is a separate artifact, seeded from the
template."*

The two surfaces had drifted nine days apart:

| Surface | `embedding_model` | `dimension` | OpenAI allowlist | Last touched |
|---|---|---|---|---|
| `config.json` (seed) | `text-embedding-3-small` | 1536 | small only | 2026-11-14 |
| `config.db` (running gateway) | `text-embedding-3-large` | 3072 | small **+** large | 2026-11-22 |

The gateway was right; the test was reading the wrong file. This is the
same failure shape as §4.19's TUI race — an assertion bound to a
representation that is not the one the component under test uses — and
the same shape as the health-probe rule in the fleet's own memory: *a
probe must target the live store.*

The repair reads the store. A new module,
`mahavishnu/bifrost/live_config.py`, exposes read-only accessors for the
plugin block, the provider key allowlist, the vector-store address and
the semantic cache's namespace; the integration test's fixtures now use
them. No assertion was weakened — the test still demands that the cache's
reported embedding model equal the gateway's configured one, and it now
compares live against live.

The template was repaired with it. `config/bifrost/config.template.json`
still seeded `text-embedding-3-small` at 1536 dimensions with an OpenAI
allowlist that did not list the model the fleet now standardises on, so
a fresh install would have regressed the cache to the old, cheaper
embedding and — because RediSearch cannot resize a `VECTOR` attribute
in place — needed its own namespace to avoid writing 3072-wide vectors
into a 1536-wide index. The template now carries
`text-embedding-3-large` at 3072, the `BifrostSemanticCacheLarge`
namespace, and the widened allowlist, matching the live gateway's
verified configuration.

**One more defect fell out of the same place.** The cache eviction sweep
reclaimed expired entries by scanning a hard-coded list of Redis
prefixes: `BifrostSemanticCachePlugin:`,
`BifrostSemanticCachePlugin_d1:` and `BifrostLocalCachePlugin:`. The
running gateway writes to `BifrostSemanticCacheLarge:` — the namespace
it was given when the cache moved to the wider model — so **the sweeper
never reclaimed a single live entry**. The store grew unbounded, in
Redis with no `maxmemory` limit, and the TTL the plugin advertises was
unenforced outside the plugin's own in-band check.

`mahavishnu/bifrost/cache_eviction.py` now resolves the live namespace
from the config store and adds it to the sweep list, and resolves the
Redis address from the store first, falling back to the seed file. The
constant list stays constant, so the unit tests remain deterministic and
do not depend on the operator's machine.

### 4.26 The fleet re-measurement, and what is still red

The three repositories whose final legs ran against a tree that changed
while they were running were re-measured, one at a time, under the same
exclusive lock:

| Repo | Before | After | Remaining |
|---|---|---|---|
| mcp-common | red, 4 failed | **green**, 2042 passed, 0 failed | — |
| crackerjack | red, 3 failed | red, **1 failed** | `test_performance_thresholds` — a timing-ratio assertion that passes in isolation; the leg ran at machine load 34 |
| mahavishnu | red, 2 failed | **Dec 6:** unit repair checks and integration reported 0 failures | The quiet full unit run was still pending (§4.35, §4.36). The later Dec 16 sequential baseline below records a red full unit result in a different setup. |

In the Dec 6 record, the mahavishnu row changed twice before the repair checks were green, and
both of the earlier readings were honest at the time. Its two failures
from the first leg — the TUI race (§4.19) and the Bifrost semantic-cache
assertion (§4.25) — were gone by the second leg, and the three that
replaced them were another session's in-flight registry work, not this
plan's:

| Failure | Belongs to |
|---|---|
| `test_discover_records_populates_all_14_fields` | the registry consolidation: `plan_id` is now a content hash, not `plan-docs/plans/alpha` |
| `test_scaffolding_engine.py::test_composite_patterns` | the modified `patterns/composite/pwa-app.yaml` |
| `test_plan_citations.py::test_no_new_citation_drift` | drift in `docs/plans/2026-11-01-control-plane-consolidation.md` and `docs/plans/.archive/2026-11-23-execution-index.md` against a modified `mahavishnu/workers/registry.py` |

The citation drift was checked against this plan's own file: it is not
in the violations list. Every one of the three sits in a file that
another session has staged, and none of them is in a file this plan
touched. The later legs found the sixteen of §4.35 and the fifteen of
§4.36, and both sets were this plan's own: contracts that moved and
tests that did not move with them.

### 4.27 Session-buddy's 193 failures were one test leaking `HOME`

Session-buddy's leg was the worst in the fleet: 193 failures, 15597
passed, 8075 seconds. It is also the most concentrated. Nine of the
failures carried one message, and 139 carried another:

```
_duckdb.IOException: IO Error: Extension
"/home/user/.duckdb/extensions/v2.0.0/osx_amd64/vss.duckdb_extension"
not found.
Extension "vss" is an existing extension.
```

`/home/user` is a Linux container path, and this is a macOS host. The
extension directory is DuckDB's default — `$HOME/.duckdb/extensions` —
so `HOME` was literally `/home/user` in the test process.

One test sets it. `tests/security/test_env_sanitization.py` writes six
variables directly on `os.environ` and never restores them:

```python
os.environ["PATH"] = "/usr/bin:/bin"
os.environ["HOME"] = "/home/user"
...
```

Every other test in that file pairs its write with a `del`; this one
does not. The leak reaches every test that runs after it in the same
pytest process — and the suite runs in file order, so
`tests/security/` precedes `tests/unit/`.

`vss` provides the HNSW index type. With it unloadable, the index
cannot be created, and the failures surface a long way from the cause:
as *"Extension ... not found"* in tests about embedding dimensions.

The proof is an ordering change and nothing else. Same two files, same
command, only the order differs:

```
pytest tests/security/test_env_sanitization.py \
       tests/unit/scripts/test_migrate_embedding_dim.py

  before the fix: 7 failed, 11 passed
  after the fix:  18 passed
```

The same seven tests pass alone, in 9.5 seconds.

Two changes, both in the test file. The test now uses
`monkeypatch.setenv`, which restores each variable when the test ends.
And the module gained an autouse fixture that snapshots `os.environ` and
restores it around every test in it — so the module cannot leak however
the individual tests are written, including the `del os.environ[...]`
cleanup the others use, which is skipped entirely when an assertion
fails first.

The leaked `PATH` was a second hazard in the same line: a bare
`/usr/bin:/bin` breaks any later test that shells out.

### 4.28 Four more never-awaited sites the diagnosis found

The warning diagnosis finished after 6.4 hours — 29 agents, 14 clusters,
0 errors — and its sweep found four sites beyond the fourteen clusters.
All four are real defects, and all four are in crackerjack.

`AsyncHookManager`'s four synchronous wrappers called `asyncio.run` on
their coroutine with no running-loop probe. In a thread that already
owns an event loop, `asyncio.run` raises *before* awaiting the
coroutine it was handed: the coroutine is dropped, the work never
happens, and the collector reports the never-awaited warning long
afterwards, in an unrelated place.

`WorkflowPipeline._run_fast_hooks_phase` was a different shape and a
worse defect: a **sync** method that returned
`self.phases.run_fast_hooks_only(options)` as if it were a bool, while
`PhaseCoordinator.run_fast_hooks_only` is `async def`. The coroutine was
created, returned, and never awaited — and a coroutine object is always
truthy, so the `-> bool` annotation was a lie the type checker was
already reporting as `invalid-explicit-return`.

The pattern was copy-pasted in six places with no helper, so this adds
one: `crackerjack/core/async_bridge.py`. It probes for a running loop
and, when there is one, runs the coroutine on a private thread with
`asyncio.Runner`, carrying the caller's `contextvars` context across
explicitly — a worker thread starts with an empty context, and the
request-scoped correlation id lives in the caller's.

Measured, old pattern against new, from inside a live loop:

```
OLD: RuntimeError: asyncio.run() cannot be called from a running event loop
     RuntimeWarning: coroutine 'work' was never awaited
NEW: returned 'done', no warning
```

No assertion was weakened. The workflow-orchestrator test became async
and asserts `result is True` against a real coroutine-returning mock —
under the old shape that value was a coroutine object, so the assertion
is what proves the await happens. The final-validation source-text check
now looks for `await self.phases.run_fast_hooks_only(options)`, a shape
the broken code never had.

### 4.29 The e2e checkpoint test proved a proxy, not its property

The cross-repo checkpoint e2e test asserts that a row exists in
`cross_repo_work_v2` for the conversation, and that the sibling repo
appears in it. Both assertions pass while the test captures **zero**
sibling work, and both passed.

`CrossRepoAccountant` builds one row per manifest repo regardless of
what the puller found: `AmbientPuller` puts the repo in `captured` with
an empty list when `git log` finds nothing in the window, and the
accountant then writes that repo's row with `work_entries='[]'`. The row
count is therefore a proxy for "the checkpoint ran", not for "the
checkpoint captured the sibling's work".

The sibling's commit made that proxy indistinguishable from success. It
was made *before* `initialize_session` opened the session window, so
`git log --since={int(session_window_start)}` correctly excluded it —
the work was outside the window, and the window is what decides. The
test then asserted the count and passed.

Two changes close the gap:

- The sibling's commit now lands **inside** the window, after
  `initialize_session` has opened it.
- The test asserts on **content**: the sibling's row must carry
  non-empty `work_entries`, and those entries must name the commit the
  test made. The count assertions stay — they still prove the wiring —
  but they no longer stand alone.

The content assertion was verified to have teeth: with the commit moved
back outside the window, the count check still passes while the content
check fails with `assert []`. That is the exact shape of the original
defect, caught.

**The date-bound analysis, corrected.** The first hypothesis was that
`AmbientPuller._git_log` truncated both window bounds to whole seconds
and that truncating the *end* narrowed the window — dropping commits
made in the final partial second of a session — and that the fix was to
round the end bound up. That hypothesis was wrong, and the change was
reverted.

Measured against git itself rather than assumed:

- git stores commit timestamps at **whole-second granularity**, so a
  commit made at real time `c` carries the stored timestamp `floor(c)`;
- `git log --since` and `--until` are **inclusive** on both ends;
- the filter compares the **committer** date, not the author date.

So the comparison the puller performs is `floor(c)` against
`floor(start)` and `floor(end)`, and because `floor` is monotonic,
`c >= start` implies `floor(c) >= floor(start)` and `c <= end` implies
`floor(c) <= floor(end)`. Truncating to whole seconds is therefore
**exact**, not lossy. Rounding the end bound up (`ceil`) would have
pulled in commits from the second *after* the session closed — real
over-capture of future work — so the production code is unchanged and
carries a comment recording why the truncation is safe.

New unit coverage pins the semantics the e2e test depends on: a commit
inside the window is captured, a commit outside it is not, and the
bounds are inclusive on both edges. The commits are placed at a fixed
epoch via `GIT_COMMITTER_DATE`/`GIT_AUTHOR_DATE`, so the test has no
wall-clock race.

One more observation, not yet repaired: `git log` in a repository with
**no commits** exits 128, which the puller classifies as a transient
git failure. It retries three times with backoff — about a second per
empty sibling repo, per checkpoint — and then records the repo as a
failure rather than as "no work". An empty repository is a permanent
condition, not a transient one.

### 4.30 The session-buddy re-measurement: 193 failures down to 23

The sequential session-buddy measurement completed after the §4.27–§4.29
repairs landed:

```
session-buddy   red   passed=15770  failed=23  errors=0  skipped=97  warnings=81   2153s
```

The `HOME` leak (§4.27) and the unclosed DuckDB connections (§4.28) took
the suite from 193 failures to 23, with no errors. The remaining 23 fall
into seven clusters.

**Cluster A — the `vss` extension (14 failures).** The largest cluster, and
one root cause across three files:

| File | Failures |
|---|---|
| `tests/unit/test_hnsw_indexing.py` | 5 |
| `tests/unit/scripts/test_migrate_embedding_dim.py` | 7 |
| `tests/unit/memory/test_duckdb_open.py` | 2 |

The symptom is identical in all fourteen:

```
_duckdb.IOException: IO Error: Extension
  "/.duckdb/extensions/v2.0.0/osx_amd64/vss.duckdb_extension" not found.
  Extension "vss" is an existing extension.
```

The extension **is** installed: it is present at
`~/.duckdb/extensions/v2.0.0/osx_amd64/vss.duckdb_extension`, alongside
`duckpgq`, `fts`, `httpfs` and `sqlite_scanner`. So the path is not
missing — the *home directory* is. DuckDB resolves `~/.duckdb` from
`getenv("HOME")`, and falls back to `"/"` when that is NULL or empty,
which is exactly the `/.duckdb/...` in the message. So `HOME` is unset
at the moment those tests open their DuckDB connection.

Where it goes unset is still open. Ruled out so far:

- `patch.dict` restores what it patches — measured, not assumed
  (`after exit: original`), so the `patch.dict(os.environ, {"HOME": …})`
  in `tests/conftest.py` is not the culprit.
- There is no `del os.environ["HOME"]`, `os.environ.pop("HOME")` or
  `unsetenv` anywhere in `tests/`, `session_buddy/` or `scripts/`.
- The `clean_environment` fixture in `tests/conftest.py` restores only the
  keys it changed, and never clears the environment (§4.27).

The remaining suspect is a *thread* rather than a *statement*: DuckDB
creates its TaskScheduler threads eagerly at `connect()`, and those are
native threads invisible to `threading.active_count()`. A native thread
reading `getenv("HOME")` concurrently with a `putenv`/`unsetenv` from the
main thread can observe the variable mid-transition. The
`Environment Variables` update in CPython is not atomic with respect to
`getenv`. §4.27 fixed the *clear-then-update* pattern that made the
window wide; this would be the narrower, thread-level version of the same
hazard — and it would explain why the symptom appears only in the tests
that open a DuckDB connection while another thread is mid-write.

**Cluster B — the mermaid toolchain (2 failures).**
`tests/test_mermaid_renders.py`: `could not find mermaid/dist/mermaid.core.mjs; install @mermaid-js/mermaid-cli`. A missing local toolchain, not a code
defect — the same guard that is already recorded as a worktree hazard.

**Cluster C — `PATH` absent from the safe environment (2 failures).**
`tests/security/test_phase2_priority2.py::test_get_safe_environment_preserves_path`
and `::test_concurrent_sanitization_no_interference` both see a safe
environment with no `PATH` in it. `_get_safe_environment()` filters
*copies* of `os.environ`, so a missing `PATH` means `PATH` was missing
from the process environment at that moment — the same class as cluster
A, and the two are likely one defect.

**Cluster D — the code-indexing round trip (3 failures).**
`tests/integration/test_code_indexing_round_trip.py`: ingest fails with
`FileNotFoundError: [Errno 2] No such file or directory` on a path under
the pytest temporary directory.

**Clusters E–G — four singletons.**
`tests/unit/test_protocol_compliance.py::TestErrorHandlingProtocol::test_async_method_error_handling`
(`assert 'error' == 'success'`),
`tests/integration/test_session_lifespan_warmup.py::test_session_lifespan_installs_bodai_events_publisher`
(`assert None is not None`), and two more not yet attributed.

**The 23 failing tests, in full**

```
tests/unit/test_protocol_compliance.py::TestErrorHandlingProtocol::test_async_method_error_handling
tests/unit/test_hnsw_indexing.py::TestHNSWSearchPerformance::test_hnsw_ef_search_parameter_set
tests/unit/test_hnsw_indexing.py::TestHNSWPerformanceBasics::test_multiple_collections_independent_indexes
tests/unit/test_hnsw_indexing.py::TestHNSWPerformanceBasics::test_index_exists_check
tests/unit/test_hnsw_indexing.py::TestHNSWConfigurationOptions::test_hnsw_with_different_metrics
tests/unit/test_hnsw_indexing.py::TestHNSWConfigurationOptions::test_custom_hnsw_parameters
tests/unit/scripts/test_migrate_embedding_dim.py::test_the_migration_survives_a_hostile_column_name
tests/unit/scripts/test_migrate_embedding_dim.py::test_the_migration_rewrites_the_width
tests/unit/scripts/test_migrate_embedding_dim.py::test_the_migration_rebuilds_the_hnsw_index_with_its_options
tests/unit/scripts/test_migrate_embedding_dim.py::test_the_migration_leaves_the_original_alone
tests/unit/scripts/test_migrate_embedding_dim.py::test_the_migration_keeps_the_rows
tests/unit/scripts/test_migrate_embedding_dim.py::test_the_migration_keeps_the_foreign_key
tests/unit/scripts/test_migrate_embedding_dim.py::test_a_database_at_the_target_width_is_left_alone
tests/unit/memory/test_duckdb_open.py::test_flush_poisoned_wal_refuses_an_index_with_a_hostile_name
tests/unit/memory/test_duckdb_open.py::test_flush_poisoned_wal_refuses_an_index_with_a_hostile_column
tests/test_mermaid_renders.py::TestToolchainUnavailable::test_missing_jsdom_is_toolchain_unavailable
tests/test_mermaid_renders.py::test_all_mermaid_blocks_parse
tests/security/test_phase2_priority2.py::test_get_safe_environment_preserves_path
tests/security/test_phase2_priority2.py::test_concurrent_sanitization_no_interference
tests/integration/test_session_lifespan_warmup.py::test_session_lifespan_installs_bodai_events_publisher
tests/integration/test_code_indexing_round_trip.py::TestCodeIndexingRoundTrip::test_ingested_symbol_persists_across_adapter_instances
tests/integration/test_code_indexing_round_trip.py::TestCodeIndexingRoundTrip::test_ingest_file_then_search_finds_symbol
tests/integration/test_code_indexing_round_trip.py::TestCodeIndexingRoundTrip::test_ingest_directory_then_search_finds_all_files
```

**A fourth embedding width.** The migration script
`scripts/migrate_embedding_dim.py` documents a `FLOAT[768]` column and
an error text mentioning an array of size 4096, and
`session_buddy/memory/embedding_dim.py` sets
`DEFAULT_EMBEDDING_DIM = 768`. So session-buddy's local embedding width
is 768 — a fourth value alongside the fleet's stored 1024, the gateway's
3072, and the old 1536. The fleet-wide width audit in §4.5's remaining
work must say which of these is which; "the embedding width" is not one
number.

### 4.31 Sixteen of the 23 were one test deleting PATH and HOME

The 23 failures in §4.30 were not 23 problems. Sixteen of them — every
one in clusters A and C — came from a single test in
`tests/integration/test_concurrent_sanitization.py`.

`test_environment_preserves_safe_variables` writes the *process's real*
`PATH` and `HOME` (`PATH=/usr/bin:/bin`, `HOME=/home/user`) so it can
assert that safe variables survive sanitization. Its cleanup was:

```python
finally:
    for key in safe_vars:
        if key in os.environ:
            del os.environ[key]
```

It **deleted** them instead of **restoring** them. `PATH` and `HOME` were
not variables the test introduced; they were the ones the machine was
running on. So from that test onward — for the rest of the session — the
process had no `PATH` and no `HOME`.

**Why no HOME breaks DuckDB.** DuckDB resolves its extension directory
from `getenv("HOME")`, and falls back to `"/"` when that is NULL or
empty. With `HOME` gone, the `vss` extension is looked for at

```
/.duckdb/extensions/v2.0.0/osx_amd64/vss.duckdb_extension
```

which does not exist — the extension was installed the whole time, at
`~/.duckdb/extensions/v2.0.0/osx_amd64/`. And because `vss` had already
been `INSTALL`ed earlier in the same process, DuckDB refused to install
it again and reported the confusing second line:

```
IO Error: Extension "/.duckdb/extensions/v2.0.0/osx_amd64/vss.duckdb_extension" not found.
Extension "vss" is an existing extension.
```

Fourteen tests across `tests/unit/memory/test_duckdb_open.py`,
`tests/unit/scripts/test_migrate_embedding_dim.py` and
`tests/unit/test_hnsw_indexing.py` failed on that. The two in
`tests/security/test_phase2_priority2.py` failed because the safe
environment had no `PATH` in it.

**How it was found.** Reading did not find it — the file that deletes
`PATH` is not the file that needs `PATH`. A pytest plugin was written to
watch `HOME` and `PATH` across every test boundary and report the
transition. It named exactly one test:

```
*** HOME: True -> False (broken by) tests/integration/test_concurrent_sanitization.py::test_environment_preserves_safe_variables
*** PATH: True -> False (broken by) tests/integration/test_concurrent_sanitization.py::test_environment_preserves_safe_variables
```

Three candidate mechanisms were ruled out by measurement rather than by
reading: `patch.dict` restores what it patches (measured); nothing in
the repo unsets `HOME`; and `patch.dict(os.environ, {}, clear=True)` —
which *does* empty the environment for the duration of its block, in 74
places — does not reproduce it either, because the window closes before
the failing tests run.

**The fix.** The two sequential tests now use `monkeypatch.setenv`,
which restores the previous value — or removes the key if it was not
there before, which is the correct behaviour for both the safe
variables and the secrets. The module also gets an autouse fixture that
restores the environment after each test, diff-based and never clearing
it, so the module cannot leak however the individual tests are written.
That is REQ-GREENBASE-007's implementation, not a new requirement.

Verified: the environment watcher reports **no transition at all** across
the culprit file, the two files that depend on the environment, and the
fourteen that depend on `HOME`.

The lesson is worth more than the fix: a test that writes to the
process environment must restore what it found, and the cheapest way to
be sure of that is not to write to `os.environ` at all.

### 4.32 The GCS backend had never been exercised, and it did not work

With the environment leak fixed (§4.31), two more tests stopped skipping
and started running — and failing.

They had been skipping for a reason that looked like tidiness. The fake
GCS emulator's binary is looked up with `shutil.which`, and `PATH` had
been deleted from the process; the emulator module's autouse fixture
skips the whole module when the binary is not found. With `HOME` gone,
the settings did not resolve either. So the GCS backend had never been
exercised on this host, and three real defects were underneath.

1. **`register_storage_adapter` dropped `config_overrides` for an
   already-registered backend.** It returned the cached adapter and
   silently threw the caller's configuration away, so a caller that
   asked for a bucket map got whoever registered first.
2. **`ServerlessStorageAdapter` ignored its own `config` dict** —
   documented as "mostly ignored", which is how a caller that configured
   a GCS bucket and endpoint got the local file layout instead. The
   adapter was handed a directory path where a bucket name belongs and
   reported itself unavailable, so a GCS deployment silently wrote to
   local disk. The config now translates into storage settings
   overrides.
3. **`StorageAdapterSettings` never populated the `gcs_*` fields**, so
   nothing configured the GCS endpoint, bucket or project at all. They
   now come from the environment, and when a GCS bucket is configured
   the bucket map names buckets rather than local directories.

And one more, found by the failure that followed: **`GCSStorageOneiric`
took its bucket map straight from `settings.buckets`**, which is the
*file* backend's layout. The SDK rejected the path with "Bucket names
must start and end with a number or letter" — a message that points at
neither the cause nor the fix. The adapter now derives its map from the
configured GCS bucket, and with none configured it says "Bucket not
configured: sessions" instead of handing the SDK a path.

The emulator fixture needed three more fixes to talk to the emulator
that is actually installed here: it starts on **HTTPS** by default while
the endpoint was `http://`, so the SDK reached the wrong protocol and
got a connection reset; it starts with **no buckets**, and an upload to
a missing bucket is a 404, so the fixture creates one; and it bound a
**fixed port** that a server left behind by an interrupted run still
held, so it now picks a free one. Its readiness check was a TCP
connect, which succeeds the moment the listener binds and before the
server can answer, so the bucket creation retries until it does.

161 storage tests pass, and no test was modified to get there.

### 4.33 The fleet-wide embedding-config audit

A read-only workflow — six finders over the fleet, then two adversarial
verifiers per finding, one judging truth and one judging materiality
and minimality — read the embedding-model and Bifrost live-config
surface: **39 candidate findings, 21 confirmed, 16 rejected**. The
rejections matter as much as the confirmations: they are the claims
that turned out to be a matter of taste, a cosmetic prose change, or a
finding whose "fix" was a compatibility shim the operator does not want.

**Applied:**

| Repo | What |
|---|---|
| session-buddy | `text-embedding-3-large` as the provider-chain model; the `FLOAT[1536]` docstring corrected to the canonical `FLOAT[768]`; supersession notes on the two documents that named the retired model |
| mahavishnu | The integration fixture reads the live SQLite store instead of the seed; the sweep's `prefixes` default resolves the live namespace instead of the static constant; `live_config` no longer degrades silently; `resolve_vector_store_addr`'s docstring names the seed it actually reads |
| mcp-common | `TreeSitterParser.parse_file` catches worker-spawn failures at the submission boundary and falls back from the process pool to threads; the regression test covers both `BrokenProcessPool` and the bare `FileNotFoundError` produced when a child cannot enter a deleted working directory |
| session-buddy | An empty sibling repository is reported with an empty work list rather than retried and recorded as a failure; the existing transient-retry path remains intact |
| crackerjack | The fallback embedder shapes its vector to `self.config.embedding_dimension` instead of a constant; `get_model_info`, the index-size estimate and the CLI's display row read the configured width too; the vector-store fixture names the real field (`embedding_dimension=768`) and a test asserts it — **applied 2026-12-09** |
| akosha | The pgvector plan and spec pinned `FLEET_EMBEDDING_MODEL` / `FLEET_EMBEDDING_DIM` to the retired model and width; they now name the fleet's model (`text-embedding-3-large`) and width (**1024**, a documented MRL width of 3-large, not its native 3072), and the two documents agree — closed by `fix/pgvector-round3`, which changes the plan and the spec together, as that row requires — **applied 2026-12-10** |

**Not yet applied** — the findings in these repos are real and
confirmed, but the session had no budget left to apply and verify them,
and one of them (`config/bifrost/config.template.json`) was being edited
by another session at the time:

| Repo | Finding |
|---|---|
| oneiric | `docs/analysis/EMBEDDING_ADAPTERS.md` documents `normalize_embeddings` arguments the adapter does not accept, and shows a `sentence_transformers` swap where the example is an `openai` one |
| mahavishnu | `config/bifrost/README.md` links an archived runbook as if it were live, and re-lists a `qwen3.5` model a commit deliberately settled; `config/bifrost/config.template.json:265` describes a fallback the template does not implement; the launchd plist leaves the gateway's runtime unbound — **partly withdrawn 2026-11-29, corrected 2026-12-06, and corrected again 2026-12-10**: `config/bifrost/README.md` is gone and nothing listens on 8471 and `ai.bifrost.gateway` is not loaded (Tasks 9 and 10 of `docs/plans/2026-11-28-native-llm-routing-service-implementation.md`) — but both `config/launchd/ai.bifrost.gateway.plist` and `config/launchd/ai.bifrost.cache-sweep.plist` are **still tracked on `main`**, so the finding is live, and `config.template.json` is still tracked too, so the `:265` finding is live as well |

**Scheduled** — the rows with no branch behind them are tasks now, not
findings on a list. Each states the defect as verified against the source
on 2026-12-06, and what closing it looks like. The akosha row is not
repeated: it was closed by the branch `fix/pgvector-round3`, which changes
the plan and the spec together, as that row requires, and it sits in the
"Applied" table above.

- [x] **crackerjack — the fallback embedder shapes vectors to a literal
  `384`, and the configured width never shapes anything.**
  **Closed 2026-12-09** by `crackerjack`'s `fix/fallback-embedder-width`
  branch (squashed to that repo's `main`); the CLI's display row's guard
  came with `test/cli-semantic-dimension-row`, squashed there too. The
  fallback now pads and truncates to `self.config.embedding_dimension`
  instead of a literal `384`, `get_model_info` reports the configured
  width, the index-size estimate is sized from it, and the CLI's
  hard-coded display row reads it.
  `crackerjack/tests/unit/services/ai/test_ai_embeddings.py::TestConfiguredDimension`
  fails if the width stops shaping anything — verified by restoring the
  literals in `embeddings.py`, which fails six of that class's cases: the
  four widths 128, 512, 768 and 1024, the batch, and the model-info
  report (restoring only the fallback's two fails the first five of them).
  The index-size estimate and the CLI's display row each have a guard of
  their own — `test_get_stats_index_size_uses_configured_dimension` and
  `test_the_dimension_row_reads_the_configured_width`.
  The fixture that named a field `SemanticConfig` does not have
  (`dimension=1536`, dropped by Pydantic's `extra="ignore"`) now names a
  real one (`embedding_dimension=768`);
  `test_mock_config_pins_embedding_dimension` asserts the field is set,
  and `test_get_stats_index_size_uses_configured_dimension` asserts that
  width differs from the literal it guards.
  **What this row did not own.** The width is still 384, and five
  literal 384s remain beyond the field's own default —
  `crackerjack/mcp/tools/semantic_tools.py:566` and
  `cli/semantic_handlers.py:39,100,189,257`, each paired with
  `sentence-transformers/all-MiniLM-L6-v2`, whose native width is 384 —
  plus `crackerjack/models/semantic_models.py:169` (the default itself). Raising
  them to the fleet width, raising the bound, and the leaf dimension
  constant that would carry it, are owned by
  `docs/plans/2026-11-19-fleet-standardisation.md` §3.6
  (REQ-FLEETSTD-013): "Widen every 384 literal to the fleet constant",
  "Raise the `embedding_dimension` bound", and "Create the leaf
  dimension constant". The fleet width is **1024** (operator decision,
  2026-11-20), and the bound is not that: §3.6 raises it from
  `le=1024` to `le=4096`, and moves the default to the fleet constant.
  This row is closed; that one is not.
  The finding as recorded on 2026-12-06, with the counts corrected on
  2026-12-09: `crackerjack/services/ai/embeddings.py:100-111`
  derived its vector from a SHA-256 digest, padded with
  `while len(embedding) < 384`, and returned `embedding[:384]`.
  `SemanticConfig`
  (`crackerjack/models/semantic_models.py:135`) does define
  `embedding_dimension: int = Field(default=384, ge=128, le=1024)`, and
  `config.embedding_dimension` *was* read — but only to be reported, at
  `crackerjack/mcp/tools/semantic_tools.py:82` and `:245`. Beyond the field's
  own default there were **ten** literal 384s in production: the fallback's
  own `embeddings.py:108,111`, plus `embeddings.py:290`,
  `crackerjack/services/vector_store.py:488` (the index-size estimate),
  `crackerjack/mcp/tools/semantic_tools.py:566` and
  `cli/semantic_handlers.py:39,100,189,211,257` (`:211` is a hard-coded
  display value). The fixture's `dimension=1536`
  (`tests/unit/services/test_vector_store.py:37`) named a field
  `SemanticConfig` does not have, so Pydantic's default `extra="ignore"`
  dropped it; 1536 would fall outside the real field's `le=1024` regardless.
  Done when the fallback emits vectors of the configured width — the digest
  supplies 32 hex pairs × 8 = **256** values (`embeddings.py:100-106`), so a
  width above 256 is zero-padded and a width below it is truncated — and a
  test fails if it does not. **This row's criterion is the fallback's own
  width**, and the closure reached the index-size estimate and the CLI's
  display row with it. The literal widths it did not reach are owned by
  `docs/plans/2026-11-19-fleet-standardisation.md` §3.6 (REQ-FLEETSTD-013),
  which widens every 384 literal to the fleet constant. Repo: crackerjack; gate
  `crackerjack run -v -f` in that repo's worktree.

- [x] **oneiric — `docs/analysis/EMBEDDING_ADAPTERS.md` documents a knob
  that does nothing.** `normalize_embeddings` appears nowhere under
  `oneiric/oneiric/`, yet the document passes it to
  `OpenAIEmbeddingSettings` at `:117` and `:345`. The call does not fail:
  `EmbeddingBaseSettings.model_config` sets `extra="allow"`
  (`oneiric/adapters/embedding/embedding_interface.py:73-78`), so the
  argument is accepted, stored, and never read. `VectorNormalization` is
  real (`embedding_interface.py:43`) but no settings field takes it, so
  `normalization=VectorNormalization.L2` at `:346` is inert the same way;
  `sentence_transformers` at `:380` is not a registered provider — zero
  hits under `oneiric/oneiric/`. Done when every argument and provider the
  document names resolves against the code, and a test in that repo asserts
  it — so a future documented-but-absent knob fails the suite rather than
  passing silently under `extra="allow"`. Repo: oneiric; gate that repo's
  own `crackerjack run -v -f`.

  **Done (2026-12-18).** The document now shows only the fields the
  class declares, says plainly that the public embedding API always
  L2-normalizes so there is no normalization knob, and names the
  provider the family registers. `VectorNormalization` stays explained
  — it is for utilities that re-normalize a hand-built vector, not a
  settings field. Oneiric commit `b393139`.

  `tests/unit/test_embedding_docs_claims.py` reads the document's own
  examples and checks them against the code: every keyword argument is
  a real field of the settings class, every provider is a registered
  embedding provider, and a block that teaches the settings class has
  to parse. It fails against the old document.

- [x] **mahavishnu — the retired gateway's
  `config/bifrost/config.template.json` goes with it.** The gateway was
  retired on 2026-11-27
  (`docs/decisions/2026-11-27-native-llm-routing-service.md`) and nothing
  listens on 8471; the launchd job is unloaded. The template is the last
  tracked piece of the gateway's configuration, and it is a **production
  input**, not a fixture: two production modules copy it —
  `mahavishnu/bifrost/gateway.py:448-449`
  (`shutil.copy(TEMPLATE_CONFIG, TARGET_CONFIG)`) and
  `mahavishnu/bifrost/lifecycle.py:292`
  (`shutil.copy(SOURCE_CONFIG, TARGET_CONFIG)`, the path that re-seeds it
  into `~/.config/bifrost/config.json`) — and **six** test modules read its
  content: `test_bifrost_config_template.py:180,805`,
  `test_bifrost_provider_prompt_cache.py:73`,
  `test_bifrost_semantic_cache_config.py:98`, `test_bifrost_toggles.py:1215`,
  `test_doc_claims.py:159` and `test_bifrost_gateway_secrets.py:100`. Three
  further references only *name* the path and would survive a deletion:
  `mahavishnu/core/config.py:155,173` (`#:` comments),
  `test_bifrost_lifecycle.py:425` (asserts `TEMPLATE_CONFIG.name` and
  `.parent.name`) and `test_phase_f_migration.py:28` (a docstring). The
  route's description also still says "the fallback stays on the
  Anthropic-native provider" while its own `fallbacks` array at `:267-270`
  also names `openai/gpt-6-luna` — a contradiction to correct before the
  template is deleted, because a deleted file cannot be corrected. Done
  when the file, both production copiers and all six content readers go
  together. Repo: mahavishnu; gate `crackerjack run -v -f` in that repo's
  worktree. **Owner:** the deletion is Phase 2 of
  `docs/plans/2026-11-28-native-llm-routing-service-implementation.md`
  ("Stage 1 — delete the gateway's control plane"), sequenced by
  `docs/decisions/2026-12-14-pax-only-worker-surfaces.md` ("the caller
  check comes first, then `mahavishnu/bifrost`, Oneiric's `llm` Bifrost
  adapter and the settings block go"). This item closes with that phase;
  it is not a separate cleanup, and the earlier end-state — correcting the
  route's prose and documenting the template — was withdrawn on
  2026-12-18 because the file is retired rather than maintained.
  **Not done (verified 2026-12-19).** The withdrawn end-state did not
  land: `config/bifrost/README.md` is absent, the route description at
  `config/bifrost/config.template.json:265` still says "The fallback stays
  on the Anthropic-native provider" beside its `fallbacks` array
  (`:267-270`, which also names `openai/gpt-6-luna`), and
  `tests/unit/test_bifrost_config_template.py` carries no
  description↔array drift guard. The item stays open until Phase 2 of
  `docs/plans/2026-11-28-native-llm-routing-service-implementation.md`
  deletes the template with both copiers and the six content readers.

### 4.34 The two final fixes are committed and verified

**mcp-common — `e6f3f46`.** `TreeSitterParser._get_executor` only
caught failures from constructing `ProcessPoolExecutor`. In the actual
failure mode, construction succeeds and the first task fails when the
worker is spawned. Two exception shapes are possible:

- `BrokenProcessPool` when the worker cannot start under a sandbox or
  spawn policy;
- a bare `FileNotFoundError(2, "No such file or directory")` when the
  child inherits a working directory that was deleted underneath the
  parent and cannot `chdir` into it.

`parse_file` now catches both at the submission boundary, shuts down
the broken process pool, and retries on a thread pool. The regression
test uses distinct source content for both exception shapes so the
parser's content cache cannot bypass the executor. The full tree-sitter
suite passes: **95 tests**.

The first probe used to validate this was a standalone process with a
deleted current directory; it reproduced the exact bare
`FileNotFoundError`.

**session-buddy — `5e27454d`.** `AmbientPuller` treated git's exit 128
as transient in every case. An empty repository produces that same code,
but `git rev-parse --verify --quiet HEAD` returns 1 for the specific
state "repository exists, but has no commits". The puller now diverts
only that proven case to an empty capture, without retry or failure;
any other probe result leaves the existing transient-retry behaviour
intact. The accountant still gets a row for the visited sibling.
The puller and checkpoint tests pass: **11 tests**.

The session-buddy venv still imports the released mcp-common 0.37.1,
so the code-indexing round-trip was validated against the fixed local
mcp-common source with `PYTHONPATH=$BODAI_PROJECTS_ROOT/mcp-common`:
**4 passed**. The dependency was not silently mutated or version-bumped.

### 4.35 The 2026-12-05 auth work left sixteen failures behind

Measured 2026-12-06, mahavishnu's unit suite on committed `main`
(`0144d90de`): **16 failed, 20244 passed, 18 skipped, 4 xfailed**, 91
warnings, 833 s.

None of the sixteen is a product defect. Every one of them is a
**contract that moved and a test that did not move with it** — the
2026-12-04/05 identity work changed what the server serves, what the
internal role holds, and what the tool surface contains, and the tests
that pinned the old shape were not updated in the same commit.

Fourteen of the sixteen have one root cause each:

| Failures | What moved | The repair |
|---|---|---|
| 2 | The internal service role gained `READ_PLAN_INDEX` (`12d6e0eb8`), because the plan-index producer reaches the `plan_index/` namespace through the KV surface and that namespace now needs the permission the plan-index tools already demand | The two "exactly the two ecosystem permissions" assertions now name all three. The assertion stays an **equality**: a fourth grant fails, and a dropped one fails. |
| 4 | `mahavishnu_create_user` was **removed** from the MCP surface (`6a16fe641`) — it carried no auth gate, and its only check sat inside `if user_id_caller:`, a parameter that defaulted to `None`, so any client could mint itself an admin principal | The four tests of a removed tool's behaviour are gone; the "is registered" test became a test that it is **not** served. The absence was already pinned at the server-core level, and now it is pinned at both. |
| 1 | `test_wiring.py`'s always-on set still named `mahavishnu_create_user` — a tool that was deliberately taken off the surface | The name is removed from the required set, with a pointer to the two tests that now pin its absence. |
| 2 | The captured tool fixtures were **one tool stale**: `mahavishnu_plan_execution` joined the surface after the last capture, so the fixtures said 179 and the live surface said 180 | Regenerated with the documented command (`scripts/capture_profile_fixtures.py`). The **docs' claim of 180 was right**; the fixture was the thing that had drifted. |
| 1 | The e2e-gap baseline recorded `tools_registered: 181` — a count that was already stale when it was written, and that the plan-index tool then made wrong in the other direction | Regenerated with `scripts/audit_mcp_tool_e2e.py --write-baseline`. The diff is **one line**: `181` → `180`. The 174 recorded gaps are all still live tools, so the ratchet itself did not move. |
| 1 | `docs/feature-tracking/2026-12-05-verified-identity-channel.md` named the operator's absolute home path, which the absolute-path guard forbids in any tracked file | The home-relative form every other feature-tracking document already uses. |
| 1 | `docs/schemas/topic-vocabulary-v1.md` described two topics by the **retired** `repos.yaml` manifest, sending a reader to a file that no longer exists | Both descriptions name it in words instead. The guard stays strict for that file: the date-based escape is file-wide, and using it would excuse every future mention. |
| 1 | `docs/audit-inventory/2026-12-05-execution-index-review.md` wrote a **placeholder** as a path (`docs/plans/x.md`), which the citation guard reads as a dead pointer | Reworded to "a plan at the same path". The claim is unchanged; only the false citation is gone. |
| 1 | The routing-corpus fixture sat at a **fixed calendar date**, and the extractor's window is "the last N days, relative to extraction time" — so the `days=1` case left the window the day after the fixture was written | The fixture's rows are now placed relative to the moment the store is written, with one captured base so the rows and the assertions that name them agree to the microsecond. |

The remaining **two** are the §4.1 class: load artifacts.
`test_happy_path_propose_consume_persist` and
`test_acquire_session_returns_distinct_states_sharing_one_client` both
pass in isolation, three consecutive runs, on a quiet machine. The leg
that failed them ran while a pool worker was building oneiric on the
same box. Per REQ-GREENBASE-002 the isolated re-run is the arbiter, and
the sequential re-run in Phase 4 is what closes the loop.

**The count was wrong in two directions at once, and only a measurement
settled it.** The docs claimed 180 tools; the captured fixture said
179; the e2e baseline said 181; the live surface said 180. Three
numbers for one thing, and the fixture was the only one of the three
that could be regenerated by a command the repo already ships. So it
was regenerated, and the diff said which number was right: the live
surface has 180, of which `mahavishnu_plan_execution` is the one the
fixtures were missing.

### 4.36 The integration suite had the same shape, and one gate was lying

Measured 2026-12-06, mahavishnu's integration suite at `c4542daa7`,
sequentially and on a quiet machine: **6 failed, 724 passed, 39 skipped,
11 warnings, 9 errors** in 373.35 s.

Same diagnosis as §4.35, and the same shape: not one of the fifteen is a
product defect. Each is a contract that moved and a test that did not
move with it.

| Failures | What moved | The repair |
|---|---|---|
| 6 errors | `test_mcp_tools.py`'s hand-built `Mock()` config left `identity.mode` unset, and an unset identity mode is **refused** rather than guessed at — a bare `Mock()` reads as a Mock, not as "unset", so the server refused to start and every test in the file errored at fixture setup | The fixture names `MODE_CLAIMED`, the production default |
| 3 errors | The Bifrost gateway was retired 2026-11-27 and port 8471 no longer listens, so the semantic-cache probe raised `ConnectionError` — and the fixture caught only `Timeout` | The fixture catches the whole `RequestException` family and names every failure in the skip message. An unreachable gateway is the same condition as a slow one: the test cannot serve this model |
| 3 failures | `test_lifespan_health_bypass.py`'s `_stub_config()` left the identity mode unset, exactly as above | The same repair, in the same shape |
| 2 failures | The Agno fallback chain is **empty** — `AgnoLLMConfig.fallback_providers` defaults to an empty list (`mahavishnu/core/config.py:253`), and this cloud-only deployment sets it empty explicitly (`settings/mahavishnu.yaml:64`) — and the local llama-server is disabled outright, so a missing credential is a hard `ConfigurationError` naming the variable to set. The two tests build their config in-process and never read the YAML, so what they prove is the **default** | The two tests expect that error. Their old expectation — "degrades to the local llama-server" — described the deployment before the cloud-only chain |
| 1 failure | `LEAST_LOADED` routes to the pool carrying the fewest tasks **in flight**, not the fewest workers. The test's three mock pools all carried zero load, so the rotation cursor chose `pool0` | The fixture registers the three pools with different in-flight counts and orders the worker counts to **disagree** with the load — `pool0` has the fewest workers (2) and the most load (3), `pool1` the most workers (8) and no load at all — so a selector that measured size would pick `pool0` and the test would fail |

After: **736 passed, 42 skipped, 13 warnings, 0 failed, 0 errors** in
318.61 s.

**And one gate that was passing by accident, which the worktree
exposed.** The doc-drift gate is green in the main checkout and was red
in a worktree — not because the tree changed, but because the checkout
lied. The gate's baseline was recorded against a tree where a stale
bytecode directory — the `__pycache__` of a package deleted on
2026-10-25 — made three references resolve that do not resolve in a
clean clone:

- the bare-directory form of that package, which the baseline had never
  recorded because it never failed locally;
- a prose mention of the git HEAD file, in a document that *rejected*
  reading it as an approach;
- the repository's git-hooks directory, which exists in a checkout and
  not in a worktree.

All three are now recorded in `docs/audit-inventory/doc-drift-baseline.json`
— the gate's own ratchet for known findings. The gate now reports the
same thing in a checkout, a clean clone and a worktree.

**The lesson is the plan's own.** §4.35 needed a *measurement* to settle
a count that was wrong in two directions at once. This needed one too:
the suite was green in the main checkout and red in a worktree, and
"the worktree is wrong" and "the checkout is lucky" were both available
explanations until the failing references were read one by one.

## 4.5 Requirements

| ID | Requirement |
|---|---|
| REQ-GREENBASE-001 | Every test failing on a repo's committed `main` state passes, with no test weakened to achieve it |
| REQ-GREENBASE-002 | The green baseline is measured one repo at a time, never concurrently across repos |
| REQ-GREENBASE-003 | The "coroutine was never awaited" warning class is eliminated in every repo that emits it |
| REQ-GREENBASE-004 | The `MCPBaseSettings` deprecation warning is removed at its source |
| REQ-GREENBASE-005 | Easily-resolvable warning classes are eliminated across the fleet |
| REQ-GREENBASE-006 | Code and tests that depend on the running gateway's configuration read the config store the gateway loads, never the first-run seed file beside it |
| REQ-GREENBASE-007 | No test leaks process-global state (environment variables, working directory) into the rest of the suite |
| REQ-GREENBASE-008 | A test that claims to prove a property asserts that property, not a proxy that happens to hold when the property fails |
| REQ-GREENBASE-009 | A storage backend that is selected is configured for it: the configuration its caller passes reaches the adapter, and a bucket name is never a local directory path |

## 5. Implementation Phases

### Phase 1: Inventory and root-cause triage

**Goal:** A measured, classified failure and warning inventory for all six
repos, with each failure attributed to a root cause rather than a symptom.

**Tasks:**

1. Run each repo's suite **sequentially**, one repo at a time, with
   `--no-cov` and `-p no:randomly` for determinism.
2. Re-run every failure in isolation to separate load-induced artifacts
   from genuine defects (REQ-GREENBASE-002).
3. Classify each failure: product defect / broken test / service-dependent
   integration test / flake.
4. Group warnings by root cause.

**Exit criteria:** Every failure and warning class has a named root cause
and a proposed minimal repair.

#### Integration Contract

- **Triggered from:** the operator request to repair the fleet baseline;
  entry points are `<repo>/.venv/bin/pytest -q --no-cov -p no:randomly`
  per repository.
- **Returns to / updates:** this plan's §4 findings table and the per-repo
  triage records; no runtime state is mutated.
- **Demonstrable by:** `grep -E "^(FAILED|ERROR)" /tmp/<repo>_tests.txt`
  yields an empty list for a repo whose suite is green.
- **Rollback signal:** n/a — read-only measurement phase; no code changes.
- **Observability added:** none. This phase produces the evidence that
  later phases are judged against.
- **Fulfils**: `REQ-GREENBASE-002`.

### Phase 2: Failure repair

**Goal:** Every genuine failure and error passes, with no test weakened.

**Tasks:**

1. Repair broken tests so they prove the same property more correctly
   (REQ-GREENBASE-001) — equal-length inputs, interleaved sampling and
   robust statistics for the constant-time test.
2. Repair product defects where the test is right.
3. Give service-dependent integration tests an honest, conditional
   treatment: skip only when the service is provably unreachable, and
   assert in full when it is reachable.
4. Widen the marginal subprocess timeouts that caused load-induced SIGKILLs
   while keeping their assertions intact.

**Exit criteria:** The Phase 1 failure list is empty when re-run in
isolation.

#### Integration Contract

- **Triggered from:** the triage records produced in Phase 1.
- **Returns to / updates:** the six repositories' working trees; each
  changed line carries a `# req: REQ-GREENBASE-00N` marker.
- **Demonstrable by:** the Phase 1 targeted test command, re-run in
  isolation, reporting zero failures.
- **Rollback signal:** a targeted test that passed before the change now
  fails — `git diff` shows the change and the test name identifies it.
- **Observability added:** none — test-harness behaviour only.
- **Fulfils**: `REQ-GREENBASE-001`.

### Phase 3: Warning-class elimination

**Goal:** The trivially-resolvable warning classes are gone (REQ-GREENBASE-003,
REQ-GREENBASE-004, REQ-GREENBASE-005).

**Tasks:**

1. Fix the async-mock defect at the class level where it is systemic —
   `AsyncMock` where an async callable is patched — rather than instance by
   instance.
2. Delete the `MCPBaseSettings` deprecation emission and the now-inaccurate
   docstring framing (REQ-GREENBASE-004).
3. Remove the remaining easily-resolvable classes: `PytestReturnNotNoneWarning`
   (tests that `return` a bool instead of asserting), `PytestCollectionWarning`
   (a `Test*`-named production class), deprecated fixture scoping,
   `datetime.utcnow()`, `asyncio.iscoroutinefunction`, Pydantic
   `model_fields`-on-instance, the sqlite3 default datetime adapter, and
   Typer's `is_flag`/`flag_value`.
4. Leave alone any warning that is the deliberate subject of a test, and
   record it as residual.

**Exit criteria:** Each repo's warning count falls to its residual set; no
new warning class is introduced.

#### Integration Contract

- **Triggered from:** the warning inventory produced in Phase 1.
- **Returns to / updates:** the six repositories' working trees, including
  production files where the warning's source is production code (the
  sqlite3 datetime adapter in `crackerjack/services/metrics.py`, the
  Pydantic access in `crackerjack/config/global_lock_config.py`).
- **Demonstrable by:** `grep -c "warning" ` over the suite's warnings
  summary drops; specifically mcp-common's count falls from 1421 by
  roughly 1400.
- **Rollback signal:** a suite whose pass count drops after a warning fix —
  the warning was load-bearing.
- **Observability added:** none.
- **Fulfils**: `REQ-GREENBASE-003`, `REQ-GREENBASE-004`, `REQ-GREENBASE-005`.

### Phase 4: Sequential green-baseline verification

**Goal:** A trustworthy, reproducible green baseline across all six repos.

**Tasks:**

1. Run each repo's suite **sequentially**, one repo at a time (REQ-GREENBASE-002).
   The runner is `scripts/fleet_baseline_verify.py`: it walks the fleet in a
   fixed order, runs exactly one suite at a time, and holds an exclusive
   advisory lock for the whole run so a second invocation cannot overlap
   it. The rule is a process rule, so its implementation is the runner
   itself, not a marker in the repositories it measures.
2. Confirm zero failures and zero errors per repo.
3. Record the residual warning set per repo.
4. Run `crackerjack run` in each repo to confirm the quality gates still
   pass with the changes.

**Exit criteria:** Six sequential runs, zero failures, zero errors.

#### Integration Contract

- **Triggered from:** completion of Phases 1-3.
- **Returns to / updates:** the evidence section of this plan; the baseline
  recorded in Bodai memory as the gate that unblocks the fleet
  embedding-width plan.
- **Demonstrable by:** six sequential `pytest` runs, each ending in
  `N passed` with no `FAILED` or `ERROR` line.
- **Rollback signal:** any repo whose sequential run is not green — that
  repo's Phase 2 or Phase 3 changes are incomplete.
- **Observability added:** the recorded baseline itself — a downstream
  session can compare its own run against it.
- **Fulfils**: `REQ-GREENBASE-002`.

## 6. Required Code Changes

- [x] `oneiric/tests/core/test_security.py` — sound the constant-time timing
  test (equal-length arms, interleaved sampling, median, late-difference
  arm covering index 3)
- [x] `oneiric/oneiric/cli/{base,__init__}.py` — drop Typer's deprecated
  `is_flag=True`
- [x] `mcp-common/mcp_common/config/base.py` — delete the deprecation emission
- [x] `mcp-common/mcp_common/schemas/__init__.py` — drop the deprecated
  `json_encoders` key
- [x] `mcp-common/mcp_common/websocket/auth.py` — 32-byte minimum HMAC secret
- [x] `akosha/tests/unit/test_main_entrypoints.py` — widen the marginal
  subprocess timeout to 120 s (a cold `import akosha` alone measured
  23.9 s on this machine)
- [x] `akosha/akosha/api/middleware.py` — `require_role`/`require_permission`
  are factories, not coroutines (real product defect, §4.7)
- [x] `akosha/tests/conftest.py` — uninstrument OpenTelemetry's asyncio
  wrapper so cancelled-before-first-step tasks stop leaking coroutines
- [x] `akosha/`, `oneiric/`, `crackerjack/`, `mcp-common/` test doubles —
  async-mock correction (close the coroutine the mock receives)
- [x] `crackerjack/crackerjack/models/protocols.py` — `__test__ = False` on the
  `Test*` class
- [x] `crackerjack/crackerjack/core/service_watchdog.py` — do not build a
  coroutine when there is no running loop
- [x] `crackerjack/pyproject.toml` — restore `.*` to `norecursedirs`
- [x] `mahavishnu/mahavishnu/core/worktree_providers/session_buddy.py` and
  `mahavishnu/mahavishnu/pools/session_buddy_pool.py` — correct
  Session-Buddy MCP tool names (real product defect, §4.7)
- [x] `mahavishnu/mahavishnu/mcp/tools/session_buddy_tools.py` — remove the
  deprecation warnings but **keep** `mahavishnu_index_code_graph` (§4.6)
- [x] `mahavishnu/mahavishnu/core/workflow_state.py` — delete the legacy,
  test-only module and repoint its importers at `mahavishnu.core.status`
- [x] `mahavishnu/tests/property/test_properties.py` — port the four
  workflow-state properties onto the canonical `StateManager`
- [x] `mahavishnu/tests/unit/test_bifrost_config_store_contention.py` —
  relative timestamps instead of hardcoded dates that had expired
- [x] `mahavishnu/tests/` — remaining service-dependent integration tests,
  audited per failure (§4.36)
- [x] `session-buddy/session_buddy/memory/schema_v2.py` — recreate the three
  multi-project coordination tables the V1 promotion dropped (real product
  defect, §4.10)
- [x] `session-buddy/session_buddy/memory/cross_repo_work.py` — the
  conversation id is a 32-char UUID7 hex, not a 26-char ULID (real
  product defect, §4.11)
- [x] `session-buddy/session_buddy/migrations/2026_10_11_uuid7_consolidation/007_id_swap_load_bearing.sql`
  — align the `source_type` CHECK constraint with `schema_v2.py` (real
  product defect, §4.12)
- [x] `session-buddy/tests/integration/test_health_aggregator_endpoint.py` —
  the canonical wire names are the bare ones (§4.7's shape rule)
- [x] `session-buddy/tests/integration/test_doctor_command.py` — derive the
  check count from `DOCTOR_CHECK_NAMES` so it cannot drift again
- [x] `session-buddy/tests/integration/test_intent_detection_accuracy.py` —
  fixture no longer borrows sibling tools' examples (§4.13)
- [x] `session-buddy/tests/integration/test_cross_repo_accounting_wiring.py` —
  commit the sibling repo's work inside the session window
- [x] `session-buddy/tests/integration/test_zai_fallback_chain.py` — pin all
  three branches of the Bifrost-router URL resolution
- [x] `session-buddy/tests/test_mcp_baseline.py` — assert the deprecated bare
  `ping` alias is not served
- [x] `session-buddy/session_buddy/utils/sqlite_adapters.py` — register
  byte-identical replacements for sqlite3's deprecated datetime adapters
- [x] `session-buddy/session_buddy/backends/` — delete the deprecated
  `LocalFileStorage`/`S3Storage`/`RedisStorage` (no deprecation policy)
- [x] `mahavishnu/scripts/fleet_baseline_verify.py` — the sequential fleet
  runner that implements REQ-GREENBASE-002 (one suite at a time, under
  an exclusive advisory lock)
- [x] `mahavishnu/websocket/auth.py`, `session_buddy/realtime/auth.py`,
  `akosha/websocket/auth.py` — the default dev JWT secret is 35 bytes,
  above PyJWT's 32-byte HMAC floor (§4.15)
- [x] `akosha/tests/unit/test_websocket_server.py`,
  `akosha/tests/unit/test_cli.py`,
  `akosha/tests/unit/test_local_traces_ok.py` — the mock-shape defects:
  `websocket.user`, `shell_instance.start`, `task.done()` (§4.16)
- [x] `mahavishnu/mahavishnu/jot/drain.py` — close the embeddings
  coroutine the sync scorer cannot await (§4.19; the feature repair
  that makes the semantic path score is recorded there, not done here)
- [x] `mahavishnu/tests/unit/jot/test_drain_surfacing.py` — pin that the
  coroutine is *closed*, not merely unwarned
- [x] `mcp-common/mcp_common/websocket/tls.py` — validate certificates
  against the aware `not_valid_*_utc` properties (real product defect,
  §4.20)
- [x] `mcp-common/tests/test_websocket_tls.py` — the first test that
  exercises `validate_certificate` rather than mocking it (§4.20)
- [x] `crackerjack/tests/unit/test_bodai_build_system_guard.py` — the
  registry guard asserts self-consistency and tracked-roster agreement
  instead of pinning a per-machine row count (§4.17)
- [x] `crackerjack/crackerjack/utils/sqlite_adapters.py` and
  `crackerjack/crackerjack/services/metrics.py` — byte-identical
  replacements for sqlite3's deprecated datetime adapters
- [x] `crackerjack/crackerjack/config/global_lock_config.py` — read
  `model_fields` from the class, not the instance (Pydantic 2.11)
- [x] `crackerjack/tests/`, `mahavishnu/tests/` — the deprecated
  `asyncio.iscoroutinefunction` alias, `datetime.utcnow()`, and the
  instance-method fixtures pytest has deprecated
- [x] `mahavishnu/tests/unit/test_mcp_utility_tools.py` — assert the
  absence of a health-tool deprecation instead of its presence
- [x] `mahavishnu/tests/property/jot/test_drain_state_invariants.py` —
  reset the log per hypothesis example, and drop the deadline on an
  I/O-bound property
- [x] `mahavishnu/tests/integration/conftest.py` and the two Bifrost e2e
  modules — the `bifrost_embeddings_usable` guard for a credential
  that cannot serve embeddings (§4.18)
- [x] `mahavishnu/tests/integration/pools/test_runpod_pool_smoke.py` —
  supply the `endpoint_id` the pool now requires, and skip unless the
  endpoint is configured (§4.18)
- [x] `mahavishnu/tests/unit/test_websocket_auth.py` — stop the tests
  leaking `MAHAVISHNU_AUTH_ENABLED` into the session, and pin the
  signing secret they use
- [x] `mahavishnu/tests/unit/test_task_cli.py` — the mocked `run_sync`
  raised an exception instance, so it never closed the coroutine the
  command had already built; it raises from a callable side effect
  that closes it first, and a regression test pins the coroutine's
  state (§4.23)
- [x] `mahavishnu/tests/unit/plan_index/test_errors_log_redaction.py` —
  `discover_records` is a plain function, but the test replaced it
  with an async stub (§4.23)
- [x] `mahavishnu/tests/unit/test_adapters/test_llamaindex_adapter.py` —
  `SimpleDirectoryReader.load_data` is called without `await`, so the
  async stub's coroutine was dropped (§4.23)
- [x] `mahavishnu/tests/unit/test_agno_adapter_impl.py` — the mocked
  `asyncio.gather` raised without awaiting the per-repo coroutines
  the adapter had built (§4.23)
- [x] `mahavishnu/tests/conftest.py` — the embeddings stub's docstring
  claimed a *sync* stub while the code was async; correcting the
  code instead broke a property test, so the docstring now records
  why the stub must stay async (§4.23)
- [x] `crackerjack/crackerjack/core/timeout_manager.py` — `with_timeout`
  takes an already-created awaitable and, when the circuit breaker
  is open, dropped it instead of releasing it (real product defect,
  §4.23)
- [x] `crackerjack/crackerjack/core/runtime_facts.py` — the tool
  enumeration fallback called `asyncio.run` unconditionally; in a
  thread that already runs a loop that raises and drops the
  coroutine. It now drives it on a private thread (real product
  defect, §4.23)
- [x] `crackerjack/tests/unit/managers/test_hook_manager_extended.py` —
  the mocked `asyncio.run` never awaited the coroutine the hook
  manager built, and three `len(results) >= 0` assertions were
  vacuous (§4.23)
- [x] `mahavishnu/tests/unit/test_resilience_patterns.py` — the patched
  `asyncio.wait_for` was an `AsyncMock`, which records the
  `asyncio.Event.wait()` coroutine the product passes in and drops
  it; it is now a real async wrapper with a tiny timeout (§4.23)
- [x] `mahavishnu/mahavishnu/jot/drain.py` — the
  `_build_embeddings_adapter` docstring claimed the `embed()`
  contract is synchronous; the real adapter's `embed` is a coroutine
  function, and that docstring is what led a diagnosis to propose
  flipping the test doubles (§4.23)
- [x] `crackerjack/crackerjack/core/resource_manager.py` — `__del__` asked
  `get_event_loop()` for the current loop but handed the cleanup
  coroutine to `asyncio.create_task`, which resolves the loop with
  `get_running_loop()`; the two can disagree, and the coroutine was
  orphaned when the scheduling raised (real product defect, §4.23)
- [x] `crackerjack/tests/mcp/test_client_runner.py` — the
  KeyboardInterrupt test was the only one of four that did not close
  the coroutine its mocked `asyncio.run` was handed (§4.23)
- [x] `crackerjack/tests/unit/managers/test_async_orchestration.py` —
  the test patched `asyncio.run` to raise, dropping the coroutine the
  sync wrapper had built; the awaited executor raises instead, so the
  real `asyncio.run` awaits the real coroutine (§4.23)
- [x] `crackerjack/tests/unit/managers/test_publish_manager_gaps.py` —
  both the `ThreadPoolExecutor` and the `asyncio.run` were mocked, so
  neither ran the coroutine and the assertion passed against a canned
  value; the real executor drives the branch now and the assertion
  tightened to `result is expected` (§4.23)

## 7. Validation Matrix

| Tool / command | Expected outcome | Evidence location |
|---|---|---|
| `<repo>/.venv/bin/pytest -q --no-cov` (one repo at a time) | zero failed, zero error | per-repo run log |
| `<repo>/.venv/bin/pytest <node id>` (isolation) | passed | per-failure re-run log |
| `crackerjack run -v -f` per repo | gate passes | gate output |
| `python scripts/audit_requirements.py` (mahavishnu) | exit 0, no orphans/phantoms | audit output |

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| A "fix" weakens a test rather than repairing it | medium | A dedicated adversarial verification pass judges every diff for skip/xfail/threshold-lowering/assertion-deletion before anything is committed |
| A load-induced artifact is mistaken for a defect | high | Every failure re-run in isolation; the sequential baseline in Phase 4 is the arbiter |
| A warning that is the deliberate subject of a test gets "fixed" | medium | Each warning checked against what the test asserts; short-HMAC and `iscoroutinefunction` cases called out explicitly in §4.4 |
| Another session's work is clobbered | medium | Crackerjack's `uv.lock` and `docs/schemas/topic-vocabulary-v1.md` are excluded from every agent's write scope; changes are reviewed as diffs before commit |
| Coverage floor drops below 88% | low | Phase 4 runs `crackerjack run`, which gates on coverage |

## 9. Decision Rule

The plan is done when **all six repos report zero failures and zero errors
on a sequential, isolated run**, and each repo's remaining warnings are
either (a) fixed, or (b) recorded as residual with the reason it is
deliberate. A repo with an unexplained residual warning does not block
completion; a repo with a red suite does.

______________________________________________________________________

## Resume Point

State at the end of the 2026-11-23 session. Everything below is committed;
the working trees are clean apart from files another session is editing
(mahavishnu `config/bifrost/README.md`, `config/bifrost/config.template.json`,
`docs/plans/2026-11-19-fleet-standardisation.md`,
`mahavishnu/engines/agno_adapter_impl.py`,
`tests/unit/test_bifrost_config_template.py`; akosha
`tests/unit/test_websocket_server.py`; crackerjack
`docs/schemas/topic-vocabulary-v1.md`), which were deliberately left
alone.

**Where the fleet stands**

| Repo | Failures | Note |
|---|---|---|
| session-buddy | 193 → 23 → **7** | The 16 caused by the environment leak are gone (§4.31); the 7 are 3 code-indexing, 1 session-lifespan, 1 load-sensitive memory test, and 2 that the GCS fix resolved afterwards |
| mahavishnu | not re-measured since the Bifrost repair | Its last measured state had one red leg, the seed-vs-store defect, which §4.25 fixed |
| crackerjack | 0 | The never-awaited family is fixed (§4.28) |
| akosha, oneiric, mcp-common | 0 | Unchanged |

**Committed this session**

| Repo | Commit | What |
|---|---|---|
| session-buddy | `edd548b9` | The env-leak fix — one test deleting `PATH` and `HOME` from the process (§4.31) |
| session-buddy | `b55fd9ad` | The GCS configuration fixes (§4.32) |
| session-buddy | `69e35ef6` | A local directory is never a GCS bucket name (§4.32) |
| session-buddy | `5b10e973` | `text-embedding-3-large` as the provider-chain model (§4.33) |
| session-buddy | `542febb5` | The e2e checkpoint test proves its property (§4.29) |
| mahavishnu | `45baf8e5a` | The live store, the live prefixes, and no silent degradation (§4.33) |
| mahavishnu | `5ed3910e9`, `4e53c3a28`, `a5fffaeea` | The plan's findings, the corrected date-bound analysis, and this resume point |
| mahavishnu | `4b5f55a21` | REQ-C16/C17 deferred as prose, not as orphan declarations |

**Next, in order**

1. Apply the confirmed-but-unapplied audit findings in oneiric (§4.33),
   and the three mahavishnu ones — after the other
   session releases those files.
2. Re-measure session-buddy (one repo at a time — never two). The last
   full run was 74 minutes because a workflow was running alongside it;
   the 3 code-indexing failures may be load-induced and have not been
   reproduced in isolation.
3. The 3 code-indexing failures: `KGExtractor` parses through
   `mcp_common`'s `TreeSitterParser`, which hands the file to a
   **process pool**. `mcp-common`'s `_get_executor` falls back to threads
   only when `ProcessPoolExecutor()` *construction* raises — but on
   macOS the failure comes later, when the child is spawned, as
   `BrokenProcessPool`. The fallback never fires.
4. `git log` exiting 128 in an empty repository is treated as transient:
   three retries with backoff per empty sibling repo per checkpoint, and
   the repo is recorded as a failure rather than as "no work".
5. The embedding widths are four numbers — 768 (session-buddy's stored
   width), 1024 (the fleet's stored width), 3072 (the gateway's
   namespace), 1536 (retired). Each surface must name which is which.
6. ~~`mahavishnu bifrost rebootstrap` — refresh the host-local seed.~~
   **Dropped 2026-11-29**: the gateway is retired and this command's
   surface is removed by Task 9 of
   `docs/plans/2026-11-28-native-llm-routing-service-implementation.md`
   (the deletion's owner). There is no host-local seed to refresh.
7. `crackerjack run -v -f` per repo.
8. Update §4.26's before-and-after table with the final per-repo numbers.

**Gotchas for the next session**

- A `Workflow` audit-and-fix fan-out over the Bifrost surface was
  **denied** by the classifier: the apply phase authorised edits across
  several shared checkouts without the operator naming the files, and
  the apply prompt overrode its own read-only rule by string
  substitution. Re-author it with an explicit per-file scope and an
  explicit apply prompt. The read-only half of that sweep is done —
  its 21 confirmed findings are listed in §4.33.
- Another session was working in mahavishnu at the same time, including
  in the Bifrost config. Read `git status` before editing anything
  there.
- Do not push (push is user-controlled). No `Co-Authored-By:` trailer.

## Resume Point — 2026-12-06

**Where the fleet stands**

| Repo | Failures | Note |
|---|---|---|
| mahavishnu | unit **0 in the repair checks** (was 16), integration **0** (was 15) | The full quiet unit rerun was still pending on Dec 6; see the Dec 16 sequential baseline below. The unit sixteen are the 2026-12-04/05 identity work's contracts that the tests did not follow (§4.35); the integration fifteen are the same shape (§4.36). |
| mcp-common, akosha, oneiric, crackerjack | 0 | Unchanged |
| session-buddy | 23 → **not re-measured** | The last measurement stands; this session did not touch session-buddy. |

**Landed this session**

| Repo | What |
|---|---|
| mahavishnu | The sixteen repairs of §4.35, and §4.35 itself. The captured tool fixtures were regenerated (179 → 180); the e2e-gap baseline's count was regenerated (181 → 180); four tests of the removed `mahavishnu_create_user` became one test that it is **not** served; the internal role's assertions now name three permissions; the routing-corpus fixture is relative to now. |
| mahavishnu | The fifteen repairs of §4.36, and §4.36 itself. Two hand-built configs now name the identity mode; the Bifrost probe catches the whole `RequestException` family; the two Agno tests expect the cloud-only chain's hard error; the least-loaded fixture registers in-flight counts and orders the worker counts to disagree with them; the doc-drift baseline records three references the main checkout had been resolving by accident. |

**The parallel track.** Fleet Standardisation §3.2 BLOCKER 1 ran beside this
one: the lifecycle calls every factory with no arguments, while
`PgvectorAdapter` and `OpenAIEmbeddingAdapter` both require `settings`
positionally, so no component could get the fleet's vector or embedding
adapter through the registry. It is a oneiric change and it is described
in the fleet-standardisation plan, not here. **It landed** — oneiric
`a86014a` (the registry wiring) and `7f980f3` (the import allowlist's
module boundary) — and the fleet-standardisation plan's §3.2 now records
it as fixed.

**Next as of Dec 6, in order**

This is the historical checklist. The two measurements in items 1 and 2
were run on Dec 16 and are recorded in the sequential baseline below.
Both were red, so Phase 4 remains open.

1. The sequential baseline in Phase 4, on a **quiet** machine. The
   sixteen were measured while a pool worker was building oneiric on the
   same box, and two of them are the load-artifact class: they pass in
   isolation, three consecutive runs, and only fail under contention.
   REQ-GREENBASE-002 makes the isolated re-run the arbiter, and the
   sequential run is what closes the loop. **The integration suite's
   sequential leg is done** (§4.36's before and after, both measured
   alone on this box); the unit suite's is not.
2. Re-measure session-buddy (one repo at a time — never two).
3. The embedding widths are four numbers — 768 (session-buddy's stored
   width), 1024 (the fleet's stored width), 3072 (the gateway's
   namespace), 1536 (retired). Each surface must name which is which.
4. `crackerjack run -v -f` per repo for the repos that have not had it
   since this session's changes.
5. Update §4.26's before-and-after table with the final per-repo numbers.
   **mahavishnu's row is done**; the other repos' are not.

**Gotchas for the next session**

- **A worktree needs the git-ignored local config, not just the code.**
  `settings/ecosystem.yaml` (the per-machine repo catalog) and
  `settings/local.yaml` are gitignored, so a fresh worktree has neither,
  and the profile-fixture capture fails with
  `[MHV-001] No repository configuration found`. Copy both from the main
  checkout before running any script that boots the app.
- The git-ignored `docs/*/.archive/` trees are absent from a fresh
  worktree, and `docs/archive-index.md`'s links break without them, so
  the gate's `check-local-links` hook fails. Copy them **by contents**
  (`cp -Rn "$MAIN/$d/." "$WT/$d/"`), or the copies nest.
- The gate churns `uv.lock` (it syncs the stale self-version). That
  churn is not yours, and the main checkout may carry another session's
  live `uv.lock` edit — do not commit it in either place.
- **A green gate in the main checkout is not evidence about a
  worktree.** The doc-drift gate was green locally because a stale
  bytecode directory — the `__pycache__` of a package deleted weeks
  earlier — was still on disk, and it made three references resolve that
  resolve nowhere else. A worktree has no such accident, so it reports
  what a clean clone would. Run the gate in the tree the change will be
  reviewed in, and treat a local-only green as a question rather than a
  result.

## Sequential baseline — 2026-12-16

The operator confirmed a quiet window. Both suites ran in separate external
worktrees, in the order shown below. A Python wrapper in each worktree took
an exclusive non-blocking `fcntl.flock` on `.fleet_baseline.lock` in the main
checkout (the path `scripts/fleet_baseline_verify.py` uses when run from
that checkout) before starting pytest and held it until pytest exited. These were direct pytest
invocations, not invocations of the fleet runner. Neither result meets the
Phase 4 requirement of zero failures and zero errors.

| Suite | Commit | Passed | Failed | Errors | Skipped | Xfailed | Xpassed | Warnings | Pytest time | Wall time | Exit |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Mahavishnu full unit suite | `622e5cf8eb28fe8f94ef0e099cf2aca7c59bb944` | 19,954 | 51 | 19 | 127 | 4 | 0 | 19 | 580.94 s | 595.820 s | 1 |
| Session-Buddy full suite | `19a2eb2ead6e2d978f3b7060c7dd0a063e612b54` | 15,865 | 16 | 0 | 94 | 1 | 6 | 33 | 5,406.08 s | 5,467.502 s | 1 |

- **Mahavishnu:** `.venv/bin/pytest -q --no-cov -p no:randomly -n 4 tests/unit`
  with the `dev` group. This is the full unit directory, not the 324 focused
  Task 17 tests. The Dec 6 unit result in §4.35 is from an earlier commit
  under contention, with the repair checks narrower than a quiet full-unit
  rerun. The Dec 6 integration baseline in §4.36 was not repeated. The later
  Crow commit `d884597c8` reports its own broader full-suite check (21,564
  passed, 22 failed); it was not measured by this unit-only run. Treat the
  counts as evidence for their respective commits and environments, not
  like-for-like trends or counts of confirmed product defects.
- **Session-Buddy:** `.venv/bin/pytest -q --no-cov -p no:randomly`
  with `dev`, `storage`, `llm`, `telemetry` and `treesitter` installed. The
  isolated lock was refreshed for the project's own `0.39.2` → `0.39.3`
  version bump; dependency versions were unchanged. The initial `dev`-only
  attempt could not collect the Redis publisher test: its `redis.asyncio`
  import raised `ModuleNotFoundError: No module named 'redis'`
  (1 collection error, pytest 175.50 s,
  wall 199.748 s, exit 2). No test was excluded from the rerun. The earlier
  23-failure result in §4.30 came from a subset of affected files and is not
  directly comparable with this full-suite count. Session-Buddy ran serially;
  Mahavishnu used four xdist workers. The timings are not comparable as
  throughput measurements, and no Session-Buddy parallel run was measured.

Both environments used CPython 3.14.11 and pytest 9.2.0. Raw evidence is in
`~/.local/state/mahavishnu/baseline-results/2026-12-16-heron` on this host:
`mahavishnu-unit.log`,
`session-buddy.log` (collection attempt), and `session-buddy-full.log`. The
Fleet Green Baseline Repair plan remains active; Fleet Memory Retrieval
Quality was activated on 2026-12-21 with Phase 1 allowed to run in parallel
with Fleet Standardisation (Plan M remains the explicit Phase 2 gate).

### All-group development setup and focused Mahavishnu recheck

All declared dependency groups were installed in isolated development
worktrees for Mahavishnu, Session-Buddy, mcp-common, Crackerjack, Akosha and
Oneiric. Each passed `uv pip check`, and a locked all-groups sync dry run
reported no changes. Stale lockfiles were refreshed only in the affected
external worktrees.

With all groups installed, the same Mahavishnu commit was rechecked using
only `test_widgets.py`, `test_otel_ingester_coverage.py`,
`test_model_resolution.py` and `test_tasks_handoff_gate.py` from `tests/unit`,
with the same pytest flags as the full unit run. Result: **145 passed,
10 failed, 0 errors**, pytest 68.02 s, wall 80.495 s, exit 1. Of the 38
previously failing or errored cases in those files, 28 no longer failed and
none newly failed. The 10 remaining are six model-resolution assertions and
four OTel initialisation cases reporting missing `akosha.storage`. See
`mahavishnu-all-groups-focused.log` in the same results directory. This
focused recheck does not supersede the full unit baseline above.

## References

- `docs/decisions/wire-up-contract.md` — the policy this plan implements
- `docs/plans/TEMPLATE.md` — the plan shape
- `docs/schemas/document-frontmatter-v1.md` — frontmatter contract
