# Workflow Cookbook

Practical recipes for combining Mahavishnu substrates (pools, workers,
terminal adapters, workflow engines) into end-to-end workflows. Each
recipe is a runnable demo command with the prerequisites, expected
output, and troubleshooting notes needed to actually execute it in a
fresh dev shell.

> **Companion docs**: `docs/CLI_REFERENCE.md` is the canonical command
> reference. `docs/cookbook/workflows.md` (this file) is the
> worked-example layer on top — it shows how to chain commands, not
> what each flag does in isolation.

Every demo produces a **workflow id**: engine demos and compositions run
through `app.execute_workflow_parallel` / `app.execute_workflow_sequence`
(one workflow id, one trace id, one span tree, one state record — the same
thing `mahavishnu_trigger_workflow` produces), and pool-lane demos mint
`wf_<hex>_pool_dispatch` in the orchestration layer and record it at
`pool-dispatch/v1/{workflow_id}/`, the namespace
`mahavishnu_get_workflow_status` resolves.

## Recipe index

| # | Recipe | Substrates exercised | Flavor |
|---|---|---|---|
| 1 | [PiPool → MahavishnuPool handoff](#recipe-1-pipool--mahavishnupool-handoff) | PiPool + MahavishnuPool (Shepherd worker + tmux), sequence executor | Doc reference |
| 2 | [PiPool 2-turn cascade](#recipe-2-pipool-2-turn-cascade) | PiPool only | CI smoke |
| 3 | [Pax stage → local stage on demand](#recipe-3-pax-stage--local-stage-on-demand) | `terminal-pax` + `terminal-shepherd` pools, workflow outcome record | MCP tool |
| 4 | [One-shot terminal-pax harness](#recipe-4-one-shot-terminal-pax-harness) | `terminal-pax` one-shot worker in a MahavishnuPool | CLI harness |
| 5 | [Engine leg → worker leg composition](#recipe-5-engine-leg--worker-leg-composition) | Prefect engine + `terminal-pax` worker, sequence executor | Composition |
| 6 | [Worker adapter through trigger_workflow](#recipe-6-worker-adapter-through-trigger_workflow) | `worker` adapter, `mahavishnu_trigger_workflow` | MCP tool |
| 7 | [Pool + worker + terminal adapter triple](#recipe-7-pool--worker--terminal-adapter-triple) | MahavishnuPool + WorkerManager + terminal adapter (mock|tmux) | Operator E2E |
| 8 | [Two-pool handoff (source → target)](#recipe-8-two-pool-handoff-source--target) | Two pools in sequence (`session-buddy`/`mahavishnu`/`pi`) | CI smoke |
| 9 | [Terminal adapter swap](#recipe-9-terminal-adapter-swap) | MahavishnuPool with two terminal adapters (mock ↔ tmux) | Doc reference |

> New recipes land at the bottom of the index. To propose one, add it
> alongside its `mahavishnu demo <name>` command in `demo_cli.py` and
> a precondition test in `test_demo_workflow_preconditions.py`. The
> cookbook↔demo parity test (`tests/unit/cli/test_cookbook_parity.py`)
> fails when a `mahavishnu demo` command in a recipe is not a registered
> demo, or when a `workflow-*` / `terminal-*` demo has no recipe here.

______________________________________________________________________

## Recipe 1: PiPool → MahavishnuPool handoff

**Goal**: Use PiPool (model-agnostic, single subprocess, npx-based) to
**generate** something — code, text, a plan — then hand the result
to a Shepherd-backed MahavishnuPool to **execute** or test it. Each
pool plays to its strength: PiPool is a chat-shaped substrate with
multi-turn support; MahavishnuPool is the local execution substrate
with full worker + terminal-adapter wiring.

The demo is a single two-stage `WorkflowSequence` executed by the
Phase 6 sequence executor (`app.execute_workflow_sequence`): stage 1
(`pi`) generates; stage 2 (`mahavishnu`) receives stage 1's output
folded in as **delimited, size-capped quoted derived input**.

**Substrates exercised**:

- PiPool (model-agnostic agent; per-task spawner against
  `npx @earendil-works/pi-coding-agent`)
- MahavishnuPool (in-process `WorkerManager` + tmux terminal adapter)
- Shepherd backend for the MahavishnuPool (post-2026-09-24 default worker substrate)
- The sequence executor's pool-lane dispatchers (`pi` / `mahavishnu` in
  `engines/emit_node_dispatch.py`) and one span tree across both stages

**Prerequisites**:

1. `npx` on PATH — PiPool spawns one `npx @earendil-works/pi-coding-agent`
   subprocess per task. Node.js 18+ ships `npx`; verify with
   `which npx`.
2. A Shepherd workspace initialized for the local **stage's** pool. The
   sequence executor names a pool-lane stage's pool
   `seq-<stage_name>-<engine>`, so the local stage (`local`, engine
   `mahavishnu`) resolves to
   `~/.local/state/mahavishnu/worktrees/seq-local-mahavishnu/workspace`.
   Initialize it once per POOL (not per task) — `sp init` creates the
   `.vcscore` marker in the path you give it, and the pool checks for
   that marker in its writable root:
   ```bash
   sp init ~/.local/state/mahavishnu/worktrees/seq-local-mahavishnu/workspace
   ```
   Pointing `sp init` at the parent directory leaves the marker one level
   up, where the pool does not look for it, and the pool still fails with
   MHV-312. `sp init` is idempotent ("creates or reuses `.vcscore`"), so
   re-running it is safe.
3. tmux binary on PATH (MahavishnuPool's default terminal adapter).

**The command**:

```bash
mahavishnu demo workflow-pi-then-local \
    --pi-prompt "write a hello-world function in Python" \
    --local-prompt "test it and report the result" \
    --timeout 90
```

**What you'll see**:

```
Workflow: pi pool -> local pool handoff
Pi prompt:    write a hello-world function in Python
Local prompt: test it and report the result
[stage 1/2] stage pi (pi) status=completed
[stage 2/2] stage local (mahavishnu) status=completed

Workflow result:
{
  "workflow": "pi-then-local",
  "workflow_id": "wf_<hex>_workflow",
  "execution_id": "wf_<hex>_workflow",
  "status": "completed",
  "terminal_state": "completed",
  "trace_id": "<32 hex chars>",
  "stage_index": 1,
  "stage_count": 2,
  "stages": [
    {
      "stage_index": 0,
      "stage_count": 2,
      "stage": "pi",
      "adapter": "pi",
      "worker_type": null,
      "status": "completed",
      "derived_input": false,
      "permission_mode": null,
      "permission_mode_opt_in": false,
      "input_bytes": 35,
      "output_bytes": 412,
      "duration_seconds": 4.21,
      "cost_basis": "wall_clock",
      "envelope_id": "<uuid>",
      "workflow_id": "wf_<hex>_workflow",
      "output_preview": "def hello_world():\\n    print('Hello, World!')"
    },
    {
      "stage_index": 1,
      "stage_count": 2,
      "stage": "local",
      "adapter": "mahavishnu",
      "worker_type": null,
      "status": "completed",
      "derived_input": true,
      "permission_mode": null,
      "permission_mode_opt_in": false,
      "input_bytes": 1103,
      "output_bytes": 1204,
      "duration_seconds": 8.93,
      "cost_basis": "wall_clock",
      "envelope_id": "<uuid>",
      "workflow_id": "wf_<hex>_workflow",
      "output_preview": "<test execution result>"
    }
  ],
  "envelope_ids": {
    "stage-0": "<uuid>",
    "stage-1": "<uuid>"
  },
  "span_tree": {
    "name": "workflow.wf_<hex>_workflow",
    "children": [
      {"name": "workflow.wf_<hex>_workflow.stage.0.pi", "attributes": {}},
      {"name": "workflow.wf_<hex>_workflow.stage.1.local", "attributes": {}}
    ]
  },
  "error": null
}
```

**Troubleshooting**:

| Symptom | Cause | Fix |
|---|---|---|
| `npx binary not on PATH` | Node.js 18+ not installed | Install Node.js and verify `which npx` |
| `Shepherd workspace not initialized at …/seq-local-mahavishnu/workspace` | `sp init` not run for that path | `sp init <path>` (see Prerequisite 2) |
| `[MHV-312] Shepherd workspace open failed: not a Shepherd workspace. Run \`sp init\` first.` | Same as above — but precondition was bypassed or the pool name changed | Run `sp init` for the workspace path shown in the error |
| PiPool subprocess times out | Bifrost routing config unreachable or model backend down | Verify `settings/mahavishnu.yaml` has a working `bifrost.route_*` block; check `mahavishnu pool health` for the pi pool |
| Local task returns `status=failed` | tmux session couldn't start (e.g. `$TMUX_TMPDIR` not writable), or stage 1 produced no output (`derived_input` stage fails rather than running with empty input) | Verify `tmux -V` works in your shell; check `~/.mahavishnu/tmux\` is writable; inspect the `pi` stage's `status`/error |

**Notes**:

- Stage 1's output is **required**: a stage that produces no output fails
  the sequence and stage 2 does not run. The output is folded into the
  local stage's prompt by the executor as a nonce-delimited, size-capped
  **quoted derived-input block** (not the old demo-local
  `received from pi pool:` prefix). Read the `local` stage's
  `output_preview` (or its envelope) to see the folded block.
- The local stage is a MahavishnuPool (Shepherd backend), whose contract
  is a shell command. The executor delivers the prompt inside an
  allowlisted `echo` with `shlex.quote`, so derived input is data, never
  shell syntax.
- The workflow id resolves through `mahavishnu_get_workflow_status`; both
  stage envelopes are persisted under the shared trace id.
- For the underlying implementation, see
  `_check_workflow_pi_then_local_preconditions` and
  `_run_workflow_pi_then_local_demo` in `mahavishnu/cli/demo_cli.py`.

______________________________________________________________________

## Recipe 2: PiPool 2-turn cascade

**Goal**: Run a single PiPool through a 2-turn cascade — turn 1
dispatches the operator's prompt, turn 2 dispatches a follow-up that
**inherits turn 1's output as context**. This showcases PiPool's
multi-turn agent capability (its real-world use case; the other
pools are single-dispatch).

**Substrates exercised**:

- PiPool only (single subprocess, `max_workers=1` enforced by the
  pool — two turns reuse the same subprocess)

**Prerequisites**:

- `npx` on PATH (same as Recipe 1, Prerequisite 1).
- **No Shepherd workspace needed** — PiPool doesn't use the Shepherd
  backend, so this recipe is runnable in any dev shell with `npx`
  installed (no `sp init` required).

**The command**:

```bash
mahavishnu demo workflow-pi-cascade \
    --prompt "what is 2+2?" \
    --followup "explain the previous answer in one sentence."
```

**What you'll see**:

```
Workflow: pi cascade (2 turns on the same pool)
Turn 1:  what is 2+2?
Turn 2:  explain the previous answer in one sentence.
  ✓ pi pool started: pi_<id>
  ✓ turn 1 complete: status=completed
  ✓ turn 2 complete: status=completed
  ✓ pi pool stopped

Workflow result:
{
  "workflow": "pi-cascade",
  "workflow_id": "wf_<hex>_pool_dispatch",
  "execution_id": "wf_<hex>_pool_dispatch",
  "status": "completed",
  "terminal_state": "completed",
  "pool_id": "pi_<id>",
  "pool_type": "pi",
  "turns": [
    {
      "prompt": "what is 2+2?",
      "status": "completed",
      "duration": 3.12,
      "output_preview": "4"
    },
    {
      "prompt": "received from previous turn: 4\\n\\nexplain the previous answer in one sentence.",
      "status": "completed",
      "duration": 2.87,
      "output_preview": "The expression 2+2 evaluates to 4 because addition is the operation of combining two quantities."
    }
  ]
}
```

**Troubleshooting**:

| Symptom | Cause | Fix |
|---|---|---|
| `npx binary not on PATH` | Node.js 18+ not installed | Install Node.js |
| `PiPool scale(n>1) raises NotImplementedError` | Trying to scale up (cascade is sequential, not parallel) | Don't pass `--max` or similar; PiPool is fixed at 1 subprocess by design |
| Turn 1 fails but turn 2 runs | Subprocess crashed mid-stream | The pool should auto-recover; if not, `mahavishnu pool list` and inspect the failed `pi_<id>` |

**Notes**:

- The cascade is **sequential**, not parallel — PiPool reuses the
  same long-lived `npx` subprocess for both turns.
- The demo mints a pool-lane workflow id and records it at
  `pool-dispatch/v1/{workflow_id}/`, so `mahavishnu_get_workflow_status`
  resolves the run.
- For a true multi-pool handoff (source → target), use
  `workflow-multi-pool-handoff` instead. For the two-stage composition
  with the sequence executor (derived input folded as quoted data, one
  span tree), see `workflow-pi-then-local` (Recipe 1) and
  `workflow-engine-and-worker` (Recipe 5). This recipe isolates
  PiPool's multi-turn behavior.
- For the underlying implementation, see
  `_check_workflow_pi_cascade_preconditions` and
  `_run_workflow_pi_cascade_demo` in `mahavishnu/cli/demo_cli.py`.

______________________________________________________________________

## Recipe 3: Pax stage → local stage on demand

**Goal**: Run one named stage of the `pax-then-local` workflow with
explicit input text, dispatch it to the one pool whose worker type the
stage declares, and read back the fresh outcome record. Unlike recipes 1
and 2, this is not a CLI demo: it calls the registered MCP tool
`mahavishnu_workflow_run_stage` and proves selection, explicit input,
isolation and the record without composing the two stages.

**Substrates exercised**:

- `mahavishnu_workflow_run_stage` MCP tool (`workflow_tools.py`)
- `PoolManager.route_task` pinned with `PoolSelector.AFFINITY` to the
  selected pool; the operator's ADR-014 pin policy
  (`pools.caller_pool_allowlist` or `MAHAVISHNU_PEER_AFFINITY_ALLOWLIST`)
  decides whether the pin lands, checked through
  `PoolManager.is_pool_pinnable` before dispatch
- `PoolManager.list_pool_registrations` for static pool selection
  (cached status and worker count, no live probe per request)
- `terminal-pax` (stage `pax`, prompt payload) or `terminal-shepherd`
  (stage `local`, `echo` command payload with `shlex.quote`)
- `record_workflow_outcome` and the process-local KV store

**Prerequisites**:

1. A registered pool with `pool_type="mahavishnu"` and
   `worker_type="terminal-pax"` for the `pax` stage (with the
   `terminal-pax` environment and `pydantic-ai-pax` available), and/or a
   pool with `worker_type="terminal-shepherd"` for the `local` stage.
   A Shepherd pool's writable workspace must be an initialized Shepherd
   workspace (`sp init <workspace>`; the pool auto-initializes an empty
   directory with a non-git workspace, which the worker then fails to
   hydrate).
2. An MCP caller holding `Permission.EXECUTE_WORKFLOW` (for the stage
   run) and `Permission.VIEW_WORKFLOW_STATUS` (for read-back).
3. The stage's pool must be allowed by the server's ADR-014 pin policy:
   add the pool's name (or `"*"` for every registered pool) to
   `pools.caller_pool_allowlist` in `settings/mahavishnu.yaml`, or set
   `MAHAVISHNU_PEER_AFFINITY_ALLOWLIST` in the MCP server's environment.
   A wire caller never supplies its own allowlist; with no policy or a
   policy that does not name the pool, the tool returns `pool_not_allowed`
   and dispatches nothing, never falling back to another pool.

**The call**:

```text
mahavishnu_workflow_run_stage(
    workflow="pax-then-local",
    stage="local",
    input="stage pilot",
)
```

**What you'll see**: the call returns a dict shaped like:

```json
{
  "status": "succeeded",
  "workflow_id": "<fresh uuid4 hex>",
  "workflow": "pax-then-local",
  "stage": "local",
  "stage_index": 1,
  "stage_count": 2,
  "pool_id": "mahavishnu_<id>",
  "pool_type": "mahavishnu",
  "worker_type": "terminal-shepherd",
  "input_preview": "stage pilot",
  "input_truncated": false,
  "output": "stage pilot\n",
  "output_truncated": false
}
```

The returned `workflow_id` reads back through
`mahavishnu_workflow_get_outcome_tool(workflow_id=...)` as a record
whose `metadata` carries `workflow`, `stage`, `stage_index`,
`stage_count`, `input_source: "explicit"`, `input_preview`, `trigger: "on_demand"`, `parent_workflow_id`, `pool`, `pool_type`, `worker_type`,
the pool's `pool_status` and `exit_code` when reported, and a truncated
`output_preview`. Both previews are capped at 500 characters; the
response flags truncation with `output_truncated` / `input_truncated`,
and the dispatched task carries a 300-second timeout.

**Troubleshooting**:

| Symptom | Cause | Fix |
|---|---|---|
| `{"status": "error", "error_code": "unknown_workflow"\|"unknown_stage"}` | Not in the pilot table | Only `pax-then-local` with stages `pax` / `local` exists |
| `{"status": "error", "error_code": "blank_input"}` | Explicit input was empty or whitespace | Pass non-blank text; nothing was dispatched |
| `{"status": "error", "error_code": "no_matching_pool"}` | No registered pool has the stage's `pool_type` and `worker_type` | Spawn a `mahavishnu` pool with the named worker type; the call never falls back |
| `{"status": "error", "error_code": "pool_not_allowed"}` | The server's ADR-014 pin policy does not name the stage's pool | Add the pool name (or `"*"`) to `pools.caller_pool_allowlist` or `MAHAVISHNU_PEER_AFFINITY_ALLOWLIST`; nothing was dispatched |
| `{"status": "error", "error_code": "no_healthy_pool"}` | Matching pools exist but none is active with a worker | Start or scale a matching pool; degraded and zero-worker pools are never picked |
| `{"status": "failed", ...}` | The pool reported a non-completed status or raised | The error names the stage, pool type and worker type; inspect the pool's status/logs |
| `AUTH_REQUIRED` / `PERMISSION_DENIED` | Missing `user_id` or missing `EXECUTE_WORKFLOW` | Call as a principal granted `EXECUTE_WORKFLOW` |

**Notes and limitations**:

- **Process-local records.** Outcome records live in the server's
  in-process `ProcessLocalKV` store (`workflow-results/{id}/`), so a
  server restart loses the attempt; there is nothing durable to read back
  or migrate.
- Each call writes exactly one new record under a fresh
  `uuid4().hex` id; `parent_workflow_id` is metadata only and never
  changes an existing record.
- For the `local` stage, the current `terminal-shepherd` worker reports
  a completed shell command with `output=None` (no stdout channel), so
  its returned `output` is empty even though the `echo` ran; the outcome
  record still carries the pool's `pool_status` and `exit_code`.
- Dispatch goes through `PoolManager.route_task` with
  `caller_kind=CallerKind.WORKFLOW`; the tool never supplies a caller
  allowlist for ADR-014 pinning, and a disallowed pool is a structured
  error, never a silent fallback.

______________________________________________________________________

## Recipe 4: One-shot terminal-pax harness

**Goal**: Dispatch one prompt through a real one-shot `terminal-pax`
worker and assert Pax's answer through the worker's **result contract**.
"One-shot" means the prompt rides the launch command, not a TUI: the CLI
reads the prompt, runs it, exits, and writes a structured result file the
shell worker validates.

**Substrates exercised**:

- `MahavishnuPool` with `worker_type="terminal-pax"` (one-shot shell
  worker, `pydantic-ai-pax` CLI, per-task session launch)
- The Phase 7 result contract: `metadata.result_contract ==
  "terminal-pax"`, `metadata.final_text` carrying the answer
- Pool-lane workflow identity (`wf_<hex>_pool_dispatch`, recorded at
  `pool-dispatch/v1/{workflow_id}/`)

**Prerequisites**:

1. `pydantic-ai-pax` (the coding CLI, not the bare `pax` archiver) and
   `tmux` on PATH.
2. A provisioned Pax worker profile (see `docs/llm-routing.md`, "Opt-in
   Pax workers"): `MAHAVISHNU_PAX_HOME` and `MAHAVISHNU_PAX_DATABASE` set
   to an isolated profile root and its `config.db`, the
   `mahavishnu_worker_policy` plugin in that profile's `plugins/` folder,
   and `run.permissions` set to `read-only`.
3. `MINIMAX_API_KEY` exported for the automatic MiniMax route. Without it
   Pax is unauthenticated and the demo **skips** (see Troubleshooting).
4. No Shepherd workspace is needed — the one-shot shell worker launches a
   fresh session per task and does not use the Shepherd jail.

**The command**:

```bash
mahavishnu demo terminal-pax \
    --prompt "Reply with exactly: DISPATCH-OK" \
    --timeout 240
```

The transitional alias `mahavishnu demo terminal-claude` runs the same
shape on the `terminal-claude` worker row until that row leaves the
registry.

**What you'll see**:

```
Workflow: terminal-pax one-shot pool dispatch
Prompt:   Reply with exactly: DISPATCH-OK

Terminal-pax demo result:
{
  "workflow": "pax",
  "workflow_id": "wf_<hex>_pool_dispatch",
  "execution_id": "wf_<hex>_pool_dispatch",
  "pool_id": "mahavishnu_<id>",
  "pool_type": "mahavishnu",
  "worker_type": "terminal-pax",
  "worker_id": "<session id>",
  "status": "completed",
  "terminal_state": "completed",
  "result_contract": "terminal-pax",
  "contract_asserted": true,
  "expected_answer": "DISPATCH-OK",
  "answer_asserted": true,
  "answer": "DISPATCH-OK",
  "exit_code": 0,
  "duration": 14.37,
  "output_preview": "DISPATCH-OK",
  "error": null
}
```

**Troubleshooting**:

| Symptom | Cause | Fix |
|---|---|---|
| `Precondition failure(s): … tmux binary not on PATH` | tmux missing | Install tmux |
| `Precondition failure(s): … pydantic-ai-pax binary not on PATH` | Pax CLI missing | Install `pydantic-ai-pax` (not the system `pax` archiver) |
| `Precondition failure(s): Pax profile not ready: terminal-pax requires …` | `MAHAVISHNU_PAX_HOME` / `MAHAVISHNU_PAX_DATABASE` unset or the policy plugin / Session-Buddy mount check failed | Follow `docs/llm-routing.md` ("Opt-in Pax workers") |
| `Precondition failure(s): MINIMAX_API_KEY is unset …` | Unauthenticated Pax | Export `MINIMAX_API_KEY` or an explicit model route |
| `Precondition failure(s): terminal harness skipped (usage limit): …` | Pax reported usage/rate limiting or an auth failure at runtime | Wait for the limit to reset or fix credentials; the demo counts this as a clean skip (PRECONDITION in `demo all`), not a defect |
| `Terminal-pax: answer assertion failed` (exit 1) | The run completed but the result contract did not carry `DISPATCH-OK` | Inspect `result_contract` / `answer` in the printed JSON; check the Pax session log (`sessions.db`) and `~/.mahavishnu/logs/mcp.log` |
| `Timed out after Ns` (exit 2) | The task budget expired | Raise `--timeout`; inspect the worker's stderr file under the dispatch directory |

**Notes**:

- The demo skips cleanly when Pax is missing, its profile is not
  provisioned, it is unauthenticated, or it is usage-limited. A skip is a
  `Precondition failure(s):` line + exit 1, which `mahavishnu demo all`
  classifies as `PRECONDITION` — not a demo bug.
- "The prompt rides the launch, not the TUI": the prompt is passed via
  the launcher's environment (`MAHAVISHNU_PROMPT`) and the CLI runs with
  `-p=…`; there is no interactive typing step for the one-shot row.
- The workflow id resolves through `mahavishnu_get_workflow_status`; the
  demo is excluded from the default `demo all` sweep (it launches a real
  CLI session) and runs with `demo all --include-nightly` or
  `--only terminal-pax`.
- For the underlying implementation, see
  `_check_terminal_worker_preconditions` and `_run_terminal_worker_demo`
  in `mahavishnu/cli/demo_cli.py`.

______________________________________________________________________

## Recipe 5: Engine leg → worker leg composition

**Goal**: One workflow, two substrates, one identity. The engine leg
(Prefect by default) produces a task; the worker leg (`terminal-pax`,
or transitional `terminal-claude`) receives the engine's output folded
in as **delimited, size-capped quoted data** and executes it. Both legs
are stages of one `WorkflowSequence` executed by
`app.execute_workflow_sequence`: one workflow id, one trace id, one span
tree, one envelope namespace.

**Substrates exercised**:

- Prefect engine adapter (`engine` stage)
- `worker` adapter → `terminal-pax` one-shot worker (`worker` stage)
- The Phase 6 sequence executor: derived-input threading, reduced
  permission mode on the derived leg (unless `--derived-permission-opt-in`),
  per-stage spans under the workflow span

**Prerequisites**:

1. Prefect server running and the configured work pool READY — exactly
   the `mahavishnu demo prefect` preconditions (`prefect server start
   --background --port 4200`, `prefect worker start --pool <name>`).
2. `tmux` and the worker binary on PATH (`pydantic-ai-pax` for
   `terminal-pax`, `claude` for `terminal-claude`).
3. For `terminal-pax`: the provisioned Pax profile + `MINIMAX_API_KEY`
   (as in Recipe 4).

**The command**:

```bash
mahavishnu demo workflow-engine-and-worker \
    --engine-adapter prefect \
    --worker-type terminal-pax \
    --engine-prompt "Produce a concise implementation task for the worker." \
    --worker-prompt "Carry out the task described in the quoted input." \
    --timeout 300
```

**What you'll see**:

```
Workflow: prefect engine -> terminal-pax worker
Engine prompt: Produce a concise implementation task for the worker.
Worker prompt: Carry out the task described in the quoted input.
[stage 1/2] stage engine (prefect) status=completed derived=False permission=default
[stage 2/2] stage worker (worker) status=completed derived=True permission=read-only

Workflow result:
{
  "workflow": "engine-and-worker",
  "workflow_id": "wf_<hex>_workflow",
  "status": "completed",
  "trace_id": "<32 hex chars>",
  "stage_index": 1,
  "stage_count": 2,
  "stages": [
    {
      "stage_index": 0,
      "stage_count": 2,
      "stage": "engine",
      "adapter": "prefect",
      "worker_type": null,
      "status": "completed",
      "derived_input": false,
      "permission_mode": null,
      "permission_mode_opt_in": false,
      "input_bytes": 48,
      "output_bytes": 412,
      "duration_seconds": 18.2,
      "cost_basis": "wall_clock",
      "envelope_id": "<uuid>",
      "workflow_id": "wf_<hex>_workflow",
      "output_preview": "<engine output>"
    },
    {
      "stage_index": 1,
      "stage_count": 2,
      "stage": "worker",
      "adapter": "worker",
      "worker_type": "terminal-pax",
      "status": "completed",
      "derived_input": true,
      "permission_mode": "read-only",
      "permission_mode_opt_in": false,
      "input_bytes": 1103,
      "output_bytes": 64,
      "duration_seconds": 14.1,
      "cost_basis": "wall_clock",
      "envelope_id": "<uuid>",
      "workflow_id": "wf_<hex>_workflow",
      "output_preview": "<worker answer>"
    }
  ],
  "span_tree": {
    "name": "workflow.wf_<hex>_workflow",
    "children": [
      {"name": "workflow.wf_<hex>_workflow.stage.0.engine", "attributes": {}},
      {"name": "workflow.wf_<hex>_workflow.stage.1.worker", "attributes": {}}
    ]
  },
  "error": null
}
```

**Troubleshooting**:

| Symptom | Cause | Fix |
|---|---|---|
| `Precondition failure(s):` naming tmux / the worker binary | Terminal manager or worker CLI missing | Install tmux and the worker CLI |
| `Precondition failure(s):` naming Prefect server or work pool | Prefect server down, pool missing or no worker polling | Start the server and a worker for the configured pool |
| Stage 1 `status=failed` (`stage_index: 0`) | The engine leg failed | Inspect the stage's `error` / envelope; the sequence aborts and stage 2 never runs |
| Stage 2 `status=failed` (`failed_stage.stage_index: 1`) | The worker leg failed (including a missing structured result from Pax) | Inspect the worker's result contract / stderr file |
| `--derived-permission-opt-in` recorded as `permission_mode_opt_in: true` | The operator opted the derived leg out of the reduced mode | Expected when the flag is passed; the opt-in is recorded on the stage and its envelope |

**Notes**:

- The derived worker leg runs with the reduced permission mode of its
  worker contract (`read-only` for `terminal-pax`, `plan` for
  `terminal-claude`) unless `--derived-permission-opt-in` is passed; the
  opt-in is recorded on the stage and its envelope.
- A failed stage aborts the sequence and reports its `stage_index`; the
  workflow is `failed` (not `partial`) even when the first leg succeeded.
- The engine leg's output is folded into the worker's prompt as quoted,
  nonce-delimited, size-capped data — never concatenated into the
  instruction region and never spliced into a shell command.
- For the underlying implementation, see
  `_check_workflow_engine_and_worker_preconditions` and
  `_run_workflow_engine_and_worker_demo` in `mahavishnu/cli/demo_cli.py`.

______________________________________________________________________

## Recipe 6: Worker adapter through trigger_workflow

**Goal**: Run a workflow on a terminal worker through the MCP tool an
operator actually calls — `mahavishnu_trigger_workflow(adapter="worker",
…)`. The `worker` adapter is routable alongside the engines: a prompt is
spawned on a one-shot agent CLI (Claude Code, Pax), and the call returns
the standard execution envelope with a `workflow_id`.

**Substrates exercised**:

- `mahavishnu_trigger_workflow` MCP tool (`mcp/server_core.py`)
- The `worker` adapter (`core/adapters/worker.py`) — one-shot shell
  workers via `WorkerManager`
- The workflow state store and the execution envelope (top-level
  fields, no nested `result` key)

**Prerequisites**:

1. The MCP server running with `workers.enabled` true (the default) and
   the `worker` adapter registered — check `mahavishnu_list_adapters` or
   `mahavishnu_pool_health`.
2. A terminal worker CLI on PATH (`claude` for `terminal-claude`,
   `pydantic-ai-pax` plus its profile for `terminal-pax`).
3. A caller holding `Permission.EXECUTE_WORKFLOW` over the requested
   repos.

**The call**:

```text
mahavishnu_trigger_workflow(
    adapter="worker",
    task_type="code_review",
    params={"prompt": "Review mahavishnu/cli/demo_cli.py for dead code."},
    repos=["/Users/you/Projects/mahavishnu"],
    timeout=300,
)
```

**Repositories to scope to**: pass `repos` explicitly. Every path is
validated against `allowed_repo_paths` (`settings/mahavishnu.yaml`), so
scope the call to the checkout(s) the worker should read — the server's
own checkout is allowed by default; a sibling repository must be listed
in `allowed_repo_paths`. Omitting `repos` defaults to the configured
repository manifest, which can be much wider than one worker should see.

**What you'll see**: the standard execution envelope at the top level:

```json
{
  "workflow_id": "wf_<hex>_worker",
  "status": "completed",
  "execution_id": "wf_<hex>_worker",
  "session_id": "<uuid>",
  "adapter": "worker",
  "terminal_state": "completed",
  "exit_code": 0,
  "payload": {"adapter": "worker", "results": []},
  "error": null,
  "cost": null,
  "permission_mode": null,
  "permission_mode_opt_in": false,
  "input_derived": false,
  "repos_processed": 1,
  "successful_repos": 1,
  "failed_repos": 0,
  "execution_time": 14.2,
  "errors": null
}
```

Poll `mahavishnu_get_workflow_status(workflow_id=...)` for the persisted
state/outcome of the same id.

**Troubleshooting**:

| Symptom | Cause | Fix |
|---|---|---|
| `Adapter not found: worker` / validation error listing available adapters | `workers.enabled` false or the adapter failed to bind | Enable `workers.enabled`; check `mahavishnu_list_adapters` |
| `Invalid repository path` | A `repos` entry is outside `allowed_repo_paths` | Add the repo root to `allowed_repo_paths` in `settings/mahavishnu.yaml` |
| `status: "failed"` with `errors` | Worker launch failed (binary missing, timeout, result contract) | Read `errors`; check the worker CLI and its result contract |
| `PERMISSION_DENIED` | Caller lacks `Permission.EXECUTE_WORKFLOW` on a repo | Call as a principal granted that permission |

**Notes**:

- `params` is an allowlisted bag: `prompt` and the adapter keys
  (`query`, `index_id`, `top_k`, `file_types`, `exclude_patterns`, `id`,
  `focus`, `standards`, `target`, `scope`) reach the task; `output_type`,
  `system_prompt`, `tools` and `workflow_name` are dropped.
- The envelope fields sit at the top level — there is no nested `result`
  key (forward-only change in 3.0.0).
- Durable engines (`prefect`, `hatchet`, `llamaindex`, `agno`,
  `pydantic_ai`) use the same call shape with their adapter name; the
  response envelope is identical.

______________________________________________________________________

## Recipe 7: Pool + worker + terminal adapter triple

**Goal**: Run one task through the three substrates at once — a
`MahavishnuPool` (orchestrator), the pool's `WorkerManager` (the worker),
and a terminal adapter (`mock` or `tmux`) — with stage narration and a
pool-lane workflow id.

**Substrates exercised**:

- `MahavishnuPool` (in-process `WorkerManager` + Shepherd worker)
- `TerminalManager` wired with `mock` or `tmux`
- Pool-lane workflow identity (`wf_<hex>_pool_dispatch`)

**Prerequisites**:

1. `tmux` on PATH when `--adapter tmux` (the default).
2. A Shepherd workspace at
   `~/.local/state/mahavishnu/worktrees/demo-workflow-pwt/workspace`
   (`sp init <path>`); the precondition surfaces this with an `sp init`
   hint.

**The command**:

```bash
mahavishnu demo workflow-pool-worker-terminal --adapter tmux --prompt "echo hello from workflow demo (pool-worker-terminal)"
```

Use `--adapter mock` for a fast in-process run (no tmux overhead).

**What you'll see**:

```
Workflow: pool + worker + tmux terminal adapter
Prompt:   echo hello from workflow demo (pool-worker-terminal)
[stage 1/3] initializing pool + tmux terminal adapter
[stage 2/3] pool mahavishnu_<id> started; dispatching task
[stage 3/3] pool + worker + adapter stopped

Workflow result:
{
  "workflow": "pool-worker-terminal",
  "workflow_id": "wf_<hex>_pool_dispatch",
  "execution_id": "wf_<hex>_pool_dispatch",
  "pool_id": "mahavishnu_<id>",
  "pool_type": "mahavishnu",
  "adapter": "tmux",
  "worker_id": "<worker id>",
  "status": "completed",
  "terminal_state": "completed",
  "duration": 3.42,
  "output_preview": "hello from workflow demo (pool-worker-terminal)"
}
```

**Troubleshooting**:

| Symptom | Cause | Fix |
|---|---|---|
| `Precondition failure(s): tmux binary not on PATH` | tmux missing while `--adapter tmux` | Install tmux or pass `--adapter mock` |
| `Shepherd workspace not initialized at …` | `sp init` not run for the pool's workspace | `sp init ~/.local/state/mahavishnu/worktrees/demo-workflow-pwt/workspace` |

**Notes**:

- The workflow id is recorded at `pool-dispatch/v1/{workflow_id}/` and
  resolves through `mahavishnu_get_workflow_status`.
- This demo's own docstring names three substrates (pool, worker, terminal
  adapter) and no Prefect leg; for the engine-leg composition use
  `workflow-engine-and-worker` (Recipe 5).

______________________________________________________________________

## Recipe 8: Two-pool handoff (source → target)

**Goal**: Dispatch a prompt to a source pool, then hand the source
result to a target pool — a fast CI smoke for `BasePool.execute_task`
and the pool-handoff path.

**Substrates exercised**:

- Two pools from `session-buddy` / `mahavishnu` / `pi`
- Pool-lane workflow identity (`wf_<hex>_pool_dispatch`)

**Prerequisites**:

- `session-buddy` pools need the Session-Buddy MCP server reachable at
  `http://localhost:8678/mcp`; `mahavishnu` pools need tmux; `pi` pools
  need `npx`.
- A Shepherd workspace for a `mahavishnu` pool
  (`~/.local/state/mahavishnu/worktrees/demo-mh-tgt/workspace` or
  `demo-mh-src`, depending on which side is `mahavishnu`).

**The command**:

```bash
mahavishnu demo workflow-multi-pool-handoff \
    --source-pool session-buddy --target-pool mahavishnu \
    --prompt "echo 'hello from source pool'"
```

**What you'll see**:

```
Workflow: session-buddy -> mahavishnu pool handoff
  ✓ source pool (session-buddy) started: session-buddy_<id>
  ✓ source task complete: status=completed
  ✓ target pool (mahavishnu) task complete: status=completed
  ✓ both pools stopped

Workflow result:
{
  "workflow": "multi-pool-handoff",
  "workflow_id": "wf_<hex>_pool_dispatch",
  "execution_id": "wf_<hex>_pool_dispatch",
  "status": "completed",
  "terminal_state": "completed",
  "source": {"pool_type": "session-buddy", "pool_id": "…", "status": "completed", "duration": 1.2},
  "target": {"pool_type": "mahavishnu", "pool_id": "mahavishnu_<id>", "status": "completed", "duration": 2.4}
}
```

**Troubleshooting**:

| Symptom | Cause | Fix |
|---|---|---|
| `Precondition failure(s): source pool 'session-buddy' not reachable …` | Session-Buddy MCP server is down | Start Session-Buddy on `:8678` or pick `--source-pool pi` / `mahavishnu` |
| `… pool 'mahavishnu' requires tmux binary` | tmux missing | Install tmux |
| `… pool 'pi' requires npx binary` | Node.js/npx missing | Install Node.js 18+ |
| `… pool 'runpod' is not supported in this demo` | Unsupported pool type | Use `session-buddy`, `mahavishnu`, or `pi` |

**Notes**:

- The target prompt echoes the source result prefixed `received from <source>:`
  so the handoff is visible in the output.
- The workflow id is recorded at `pool-dispatch/v1/{workflow_id}/`.
- For the sequence-executor composition with quoted derived input and a
  span tree, see `workflow-pi-then-local` (Recipe 1) and
  `workflow-engine-and-worker` (Recipe 5).

______________________________________________________________________

## Recipe 9: Terminal adapter swap

**Goal**: Run the same task through two **terminal** adapters (`mock` and
`tmux`) back-to-back and compare — proving the pool substrate can be
wired with different terminal adapters without changing the dispatch
path. (This swaps the terminal adapter, never the engine adapter.)

**Substrates exercised**:

- `MahavishnuPool` constructed twice with a different `TerminalManager`
- `mock` and `tmux` terminal adapters
- Pool-lane workflow identity (`wf_<hex>_pool_dispatch`)

**Prerequisites**:

- `tmux` on PATH (when either adapter is `tmux`).
- Shepherd workspaces for both pools:
  `~/.local/state/mahavishnu/worktrees/demo-aswap-adapter_a/workspace`
  and `…/demo-aswap-adapter_b/workspace` (`sp init` each).

**The command**:

```bash
mahavishnu demo workflow-terminal-adapter-swap \
    --adapter-a tmux --adapter-b mock \
    --prompt "echo 'adapter swap: same prompt, different terminal adapters'"
```

**What you'll see**:

```
Workflow: adapter swap (tmux vs mock)
Prompt:   echo 'adapter swap: same prompt, different terminal adapters'
  → running with adapter_a=tmux
  → running with adapter_b=mock

Workflow result (side-by-side):
{
  "workflow": "terminal-adapter-swap",
  "workflow_id": "wf_<hex>_pool_dispatch",
  "execution_id": "wf_<hex>_pool_dispatch",
  "status": "completed",
  "terminal_state": "completed",
  "prompt": "echo 'adapter swap: same prompt, different terminal adapters'",
  "adapter_a": {"adapter": "tmux", "pool_id": "…", "status": "completed", "duration": 2.1, "output_preview": "…"},
  "adapter_b": {"adapter": "mock", "pool_id": "…", "status": "completed", "duration": 0.3, "output_preview": "…"}
}
```

**Troubleshooting**:

| Symptom | Cause | Fix |
|---|---|---|
| `adapter-a and adapter-b are both 'mock' — swap requires two different adapters.` | Same adapter on both sides | Pick two distinct adapters (e.g. `tmux` vs `mock`) |
| `… is not supported. Supported: 'mock', 'tmux'.` | Adapter other than mock/tmux | Only `mock` and `tmux` are supported here; use `mahavishnu demo crow` for crow |
| `tmux binary not on PATH (required when either adapter is 'tmux')` | tmux missing | Install tmux |
| Two `Shepherd workspace not initialized` failures | `sp init` not run for both pools | `sp init` both workspace paths listed above |

**Notes**:

- The old name `workflow-adapter-swap` was ambiguous with an *engine*
  adapter swap; it was renamed to `workflow-terminal-adapter-swap`.
- The workflow id is recorded at `pool-dispatch/v1/{workflow_id}/`.

______________________________________________________________________

## How to add a new recipe

1. **Build the demo command** in `mahavishnu/cli/demo_cli.py`:
   - Run through the **workflow lane**: an engine demo calls
     `app.execute_workflow_parallel` (via
     `_execute_engine_demo_through_workflow`); a composition calls
     `app.execute_workflow_sequence`; a pool-lane demo mints
     `_mint_demo_workflow_id()` and records the run with
     `_record_demo_pool_workflow`. Every demo returns the **standard
     result envelope** — `workflow_id`, `execution_id`, `status`,
     `terminal_state` — so the recipe's output matches every other
     demo's.
   - Add `_check_<demo>_preconditions` (probe-injectable, returns
     `list[str]` of failures; empty = pass).
   - Add `async _run_<demo>_demo` (dispatches and returns the result
     envelope dict).
   - Add `@demo_app.command("<name>")` callback (Typer options +
     precondition gate + `asyncio.run(asyncio.wait_for(...))`).
2. **Wire it up**:
   - Update the
     `=== DEMO SUB-COMMANDS (mahavishnu demo <engine|adapter>) ===`
     comment in `mahavishnu/_main_cli.py` with the new live count. The
     anti-revert grep is `git grep -n 'DEMO SUB-COMMANDS'`; the count is
     asserted by `test_demo_inventory_block_count_matches_shipped_demos`.
   - Update the stub-section tally comment in `demo_cli.py` to mention
     the new demo.
   - Add the demo to `DEMO_SWEEP_SPECS` (mark `nightly=True` when it
     launches a real CLI harness session, so it stays out of the default
     `demo all` sweep).
3. **Add tests**:
   - Wireup invariant tests in
     `tests/unit/cli/test_cli_wireup_invariants.py` (one asserting a
     unique `--flag` in `--help`, one asserting the name is NOT in
     `demo_cli._STUB_COSTS`).
   - Precondition tests in
     `tests/unit/cli/test_demo_workflow_preconditions.py` (cover each
     branch: pass-with-probes, fail-without-probes, skip paths).
4. **Add a recipe** to this file following the structure above
   (Goal, Substrates exercised, Prerequisites, The command / The call,
   What you'll see — **including the `workflow_id` and the shared
   envelope fields**, Troubleshooting, Notes). Add a row to the index.
   **Every new workflow demo requires a recipe**: the
   cookbook↔demo parity test (`tests/unit/cli/test_cookbook_parity.py`)
   checks both directions.
5. **Reference it** in `docs/CLI_REFERENCE.md` under the matching demo
   block (`### Engine and adapter demos`, `### Terminal worker demos`,
   `### Pool demos`, or `### Workflow demos`).
6. **Run the merge gate**: `crackerjack run -v -f` from the worktree
   before squash-merging to main. Squash-merge only your staged
   paths (don't sweep in the user's unrelated dirty files).
