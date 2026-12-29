# MCP Server Tool Specification

> **Note**: This document references the legacy standalone MCP server component, which was **decommissioned 2026-09-20** per the legacy-naming retirement plan (archived: `docs/plans/.archive/2026-09-20-delete-all-legacy-named-code.md`). Its responsibilities are now handled by Oneiric and by Mahavishnu's own MCP tools. Legacy mentions in this doc are kept for historical context; the runtime references (ports, CLI flags, config blocks) are no longer applicable.

## Overview

Mahavishnu's MCP server exposes **177 tools** on the `full` profile, split across two layers:

- **27 inline core tools** registered in `mahavishnu/mcp/server_core.py` (always loaded)
- **149 profile-gated tools** registered across 40 profile-gated groups under `mahavishnu/mcp/tools/` (loaded per the active profile — `minimal`, `standard`, or `full`), plus the always-on `discover_tools` meta-tool

This document is **hand-maintained** — there is no generator script behind it, so the
counts below drift when tools are added or removed. See `mahavishnu/mcp/tools/__init__.py`
for the module list, and `docs/plans/2026-11-07-mcp-tool-disambiguation.md` Phase 4
for `scripts/check_mcp_tool_surface.py` -- the guard that catches this drift. It
ships and runs six checks over the fleet's `tools/list` responses; it is not
wired into the quality gate yet, so a drift is caught by its own test rather
than by the build.

## Tool Profile Gating

Tools are gated by the `MAHAVISHNU_TOOL_PROFILE` environment variable:

- `full` (default): all 177 tools loaded
- `standard`: core 12 groups (terminal, pool, worker, messaging, git, session-buddy, ecosystem, health, capability, ...)
- `minimal`: health probes only

Profile configuration: `mahavishnu/mcp/tools/profiles.py`. A `discover_tools(query)` meta-tool is always registered so Claude can find unloaded tools.

## Tool Categories

### 1. Repository & Catalog

_7 tool(s)_

#### `list_repos`

**Signature:** `async def list_repos(tag: str | None, limit: int | None, offset: int | None, user_id: str | None)`

**Source:** `mahavishnu/mcp/server_core.py:241`

**Description:** List repositories with optional filtering and pagination.

#### `get_git_velocity_dashboard`

**Signature:** `async def get_git_velocity_dashboard(repo_paths: list[str], days_back: int, user_id: str | None)`

**Source:** `mahavishnu/mcp/tools/git_analytics.py:42`

**Description:** Get git velocity dashboard across multiple repositories.

#### `get_repository_health`

**Signature:** `async def get_repository_health(repo_path: str, user_id: str | None)`

**Source:** `mahavishnu/mcp/tools/git_analytics.py:119`

**Description:** Get repository health metrics including PRs and branches.

#### `get_cross_project_patterns`

**Signature:** `async def get_cross_project_patterns(days_back: int, min_occurrences: int, detect_until_dry: bool, k_empty_rounds: int, max_iterations: int, user_id: str | None)`

**Source:** `mahavishnu/mcp/tools/git_analytics.py:181`

**Description:** Detect patterns across all repositories in the ecosystem.

#### `ecosystem_status`

**Signature:** `async def ecosystem_status(sections: list[str] | None, timeout_per_section_ms: int)`

**Source:** `mahavishnu/mcp/tools/ecosystem_tools.py:44`

**Description:** Get canonical ecosystem health status across all services and adapters.

#### `ecosystem_capabilities`

**Signature:** `async def ecosystem_capabilities(capability: str | None)`

**Source:** `mahavishnu/mcp/tools/ecosystem_tools.py:76`

**Description:** Query ecosystem capabilities by name or list all.

#### `ecosystem_routing_readiness`

**Signature:** `async def ecosystem_routing_readiness(task_class: str)`

**Source:** `mahavishnu/mcp/tools/ecosystem_tools.py:101`

**Description:** Check routing readiness for a given task class.

### 2. Workflow & Execution

_6 tool(s)_

#### `trigger_workflow`

**Signature:** `async def trigger_workflow(adapter: str, task_type: str, params: dict[str, Any] | None = None, tag: str | None = None, repos: list[str] | None = None, timeout: int | None = None, user_id: str | None = None)`

**Source:** `mahavishnu/mcp/server_core.py:579`

**Description:** Trigger a durable workflow execution through a named adapter

**Adapters:** `prefect`, `llamaindex`, `agno`, `worker`, plus opt-in `hatchet`
and `pydantic_ai` — call `mahavishnu_list_adapters` for the runtime truth of
what the server registered.

**Response shape (3.0.0 envelope):** the standard execution envelope sits at
the top level — `workflow_id`, `status`, `execution_id`, `session_id`,
`adapter`, `terminal_state`, `exit_code`, `payload`, `error`, `cost`,
`permission_mode`, `permission_mode_opt_in`, `input_derived` — plus
`repos_processed`, `successful_repos`, `failed_repos`, `execution_time` and
`errors`. There is no nested `result` key (forward-only change; a caller that
read `result["workflow_id"]` reads `workflow_id` directly). The second
parameter is `task_type`, not `name`. Poll
`mahavishnu_get_workflow_status(workflow_id=...)` for the persisted record.

#### `get_workflow_status`

**Signature:** `async def get_workflow_status(workflow_id: str, user_id: str | None)`

**Source:** `mahavishnu/mcp/server_core.py:432`

**Description:** Get status of a workflow execution.

#### `list_workflows`

**Signature:** `async def list_workflows(status: str | None, limit: int, offset: int, user_id: str | None)`

**Source:** `mahavishnu/mcp/server_core.py:483`

**Description:** List workflows with optional filtering.

#### `cancel_workflow`

**Signature:** `async def cancel_workflow(workflow_id: str, user_id: str | None)`

**Source:** `mahavishnu/mcp/server_core.py:547`

**Description:** Cancel a running workflow.

#### `get_workflow_statistics`

**Signature:** `async def get_workflow_statistics()`

**Source:** `mahavishnu/mcp/server_core.py:762`

**Description:** Get workflow statistics and analytics.

#### `workflow_get_outcome_tool`

**Signature:** `async def workflow_get_outcome_tool(workflow_id: str, user_id: str | None)`

**Source:** `mahavishnu/mcp/tools/workflow_tools.py:84`

**Description:** Read back the persisted WorkflowOutcome for `workflow_id`.

### 3. Pool Management

_11 tool(s)_

#### `pool_list`

**Signature:** `async def pool_list()`

**Source:** `mahavishnu/mcp/tools/pool_tools.py:1636`

**Description:** List all active pools.

#### `pool_spawn`

**Signature:** `async def pool_spawn(name: str, pool_type: str = "mahavishnu", min_workers: int | None = None, max_workers: int | None = None, worker_type: str = "terminal-shepherd")`

**Source:** `mahavishnu/mcp/tools/pool_tools.py:1645`

**Description:** Spawn a new worker pool (idempotent on `name`). `pool_type` is
one of the registry-registered types (`mahavishnu`, `session-buddy`, `runpod`,
`runpod-public`); `worker_type` is validated against
`pool_capable_worker_types()`. Returns `{"status": "spawned" | "exists" | "warning" | "failed", ...}` — the tool never raises.

#### `pool_bootstrap`

**Signature:** `async def pool_bootstrap()`

**Source:** `mahavishnu/mcp/tools/pool_tools.py:1807`

**Description:** SessionStart bootstrap: when no pool is active, spawn a
default pool from `pools.auto_spawn_*`. Returns a structured status dict and
never raises, so SessionStart hooks cannot be blocked by an MCP error.

#### `pool_route_execute`

**Signature:** `async def pool_route_execute(prompt: str, pool_selector: str = "least_loaded", timeout: float | None = None, pool_affinity: str | None = None, caller_kind: str = "claude_code", parent_session_id: str | None = None, estimated_duration_seconds: float | None = None, auto_spawn: bool | None = None, idempotency: IdempotencyOptions | None = None, worktree: WorktreeOptions | None = None, user_id: str | None = None)`

**Source:** `mahavishnu/mcp/tools/pool_tools.py:2172`

**Description:** Load-balanced single-task dispatch across registered worker
pools — the primary entry point for ad-hoc dispatch.

**Workflow identity:** every response carries a top-level `workflow_id`
(`wf_<hex>_pool_dispatch`), minted before the selector gate. An accepted
dispatch writes one record at `pool-dispatch/v1/{workflow_id}/` carrying a
redacted summary (prompt length, digest, task class, caller kind — never the
prompt), and `mahavishnu_get_workflow_status(workflow_id=...)` resolves it. A
dispatch rejected before it started records a terminal `rejected` marker
rather than reading as `not_found`. The result dict also carries `pool_id`,
`status`, `worker_id`, `dispatch_id`, `dispatch_state`, `delivery_fidelity`
and the worker output.

**Policy:** a prompt naming a repository (`Repository:` line) crosses the
engine lane's chain (nickname → path → `validate_path(allowed_repo_paths)` →
`Permission.EXECUTE_WORKFLOW`). `caller_pool_allowlist` is set server-side,
never by a wire caller.

#### `pool_monitor`

**Signature:** `async def pool_monitor(pool_ids: list[str] | None)`

**Source:** `mahavishnu/mcp/tools/pool_tools.py:1942`

**Description:** Monitor pool status and metrics.

#### `pool_scale`

**Signature:** `async def pool_scale(pool_id: str, target_workers: int)`

**Source:** `mahavishnu/mcp/tools/pool_tools.py:1958`

**Description:** Scale pool to target worker count.

#### `pool_close`

**Signature:** `async def pool_close(pool_id: str)`

**Source:** `mahavishnu/mcp/tools/pool_tools.py:1995`

**Description:** Close a specific pool.

#### `pool_close_all`

**Signature:** `async def pool_close_all()`

**Source:** `mahavishnu/mcp/tools/pool_tools.py:2015`

**Description:** Close all active pools.

#### `pool_health`

**Signature:** `async def pool_health()`

**Source:** `mahavishnu/mcp/tools/pool_tools.py:2036`

**Description:** Get health status of all pools.

Answers with the **canonical health body** -- the same body the
HTTP `GET /health` route returns, built by
`build_mahavishnu_health_body` -- with the pool inventory
merged in beside it. The pool verdict does not vanish: it
travels as `pool_status`.

**The meaning of `status` changed, and that is why the
tool's version is `2.0.0`.** Before, the tool returned the
pool manager's document unchanged, so `status` was the *pool*
verdict. It is now the *canonical service* verdict -- the same
verdict the HTTP route gives -- so a caller polling either
surface reads the same answer. A consumer that read `status`
as the pool verdict must read `pool_status` instead; the
per-pool detail is in `pool_summary`. The manager's own
`health_check()` document is unchanged -- its `status` is
still the pool verdict -- and so is the `mahavishnu pool health` CLI command, which reads the manager directly.

`pool_summary` is structured data, not a rendered string: it
carries the pool count and, per pool, the name, the pool's own
`status` and the worker counts. (The per-pool `state` -- the
resolved feed state -- is on the rows in `pools`, not in the
summary.) The session-start banner formats it (see
`docs/specs/2026-11-20-fleet-session-start-status-banners-design.md`).
A pool at `0` of `10` workers is distinguishable from a pool
that is not running, because the status travels beside the
counts.

A pool's `state` is the canonical feed vocabulary -- healthy,
warming_up, degraded, failed -- and it comes from the pool's own
status. The worker count is not the signal: a one-shot CLI pool
keeps no resident workers by design and a RunPod pool holds a
remote endpoint, so both report zero workers while they are
running and serving.

An empty fleet still returns a well-shaped summary
(`pools_active == 0`, `pools == []`) -- that is a state the
banner renders, not an error.

The summary's `pools_active` counts the pools this response
describes. The top-level `pools_active` counts every pool the
manager holds, and the two can differ: a pool whose own status
check raised is dropped from the response, so the top-level
count is the larger one. Read the summary's count when you need
the number of pools you can report on.

The failure shape (`{"status": "unhealthy", "error": ...}`) is
unchanged and carries no summary: an unreadable pool set is not
reported as an empty one.

#### `pool_search_memory`

**Signature:** `async def pool_search_memory(query: str, limit: int)`

**Source:** `mahavishnu/mcp/tools/pool_tools.py:2149`

**Description:** Search memory across all pools.

#### `budget_enforce`

**Signature:** `async def budget_enforce(workflow_id: str, budget_tokens: int | None, budget_turns: int | None, budget_wallclock_seconds: float | None, declared_by: str | None)`

**Source:** `mahavishnu/mcp/tools/budget_tools.py:41`

**Description:** Declare a per-workflow budget; the watchdog enforces it.

### 4. Worker Management

_9 tool(s)_

#### `worker_spawn`

**Signature:** `async def worker_spawn()`

**Source:** `mahavishnu/mcp/tools/worker_tools.py:392`

**Description:** (no docstring)

#### `worker_execute`

**Signature:** `async def worker_execute()`

**Source:** `mahavishnu/mcp/tools/worker_tools.py:398`

**Description:** (no docstring)

#### `worker_execute_batch`

**Signature:** `async def worker_execute_batch()`

**Source:** `mahavishnu/mcp/tools/worker_tools.py:399`

**Description:** (no docstring)

#### `worker_list`

**Signature:** `async def worker_list()`

**Source:** `mahavishnu/mcp/tools/worker_tools.py:400`

**Description:** (no docstring)

#### `worker_monitor`

**Signature:** `async def worker_monitor()`

**Source:** `mahavishnu/mcp/tools/worker_tools.py:393`

**Description:** (no docstring)

#### `worker_collect_results`

**Signature:** `async def worker_collect_results()`

**Source:** `mahavishnu/mcp/tools/worker_tools.py:394`

**Description:** (no docstring)

#### `worker_close`

**Signature:** `async def worker_close()`

**Source:** `mahavishnu/mcp/tools/worker_tools.py:395`

**Description:** (no docstring)

#### `worker_close_all`

**Signature:** `async def worker_close_all()`

**Source:** `mahavishnu/mcp/tools/worker_tools.py:396`

**Description:** (no docstring)

#### `worker_health`

**Signature:** `async def worker_health()`

**Source:** `mahavishnu/mcp/tools/worker_tools.py:397`

**Description:** (no docstring)

### 5. Worker Contract (durable)

_9 tool(s)_

#### `launch_worker`

**Signature:** `async def launch_worker()`

**Source:** `mahavishnu/mcp/tools/worker_contract_tools.py:377`

**Description:** (no docstring)

#### `send_input`

**Signature:** `async def send_input()`

**Source:** `mahavishnu/mcp/tools/worker_contract_tools.py:378`

**Description:** (no docstring)

#### `capture_output`

**Signature:** `async def capture_output()`

**Source:** `mahavishnu/mcp/tools/worker_contract_tools.py:379`

**Description:** (no docstring)

#### `worker_status`

**Signature:** `async def worker_status()`

**Source:** `mahavishnu/mcp/tools/worker_contract_tools.py:380`

**Description:** (no docstring)

#### `wait_for_state`

**Signature:** `async def wait_for_state()`

**Source:** `mahavishnu/mcp/tools/worker_contract_tools.py:381`

**Description:** (no docstring)

#### `cancel_worker`

**Signature:** `async def cancel_worker()`

**Source:** `mahavishnu/mcp/tools/worker_contract_tools.py:382`

**Description:** (no docstring)

#### `worker_revoke`

**Signature:** `async def worker_revoke()`

**Source:** `mahavishnu/mcp/tools/worker_contract_tools.py:383`

**Description:** (no docstring)

#### `worker_run_with_settle`

**Signature:** `async def worker_run_with_settle()`

**Source:** `mahavishnu/mcp/tools/worker_contract_tools.py:384`

**Description:** (no docstring)

#### `worker_settle`

**Signature:** `async def worker_settle()`

**Source:** `mahavishnu/mcp/tools/worker_contract_tools.py:385`

**Description:** (no docstring)

### 6. Terminal

_10 tool(s)_

#### `terminal_launch`

**Signature:** `async def terminal_launch(command: Command, count: int, columns: int, rows: int)`

**Source:** `mahavishnu/mcp/tools/terminal_tools.py:116`

**Description:** Launch terminal sessions running a command.

#### `terminal_send`

**Signature:** `async def terminal_send(session_id: SessionID, command: Command)`

**Source:** `mahavishnu/mcp/tools/terminal_tools.py:136`

**Description:** Send command to a terminal session.

#### `terminal_capture`

**Signature:** `async def terminal_capture(session_id: str, lines: int | None)`

**Source:** `mahavishnu/mcp/tools/terminal_tools.py:149`

**Description:** Capture output from terminal session.

#### `terminal_capture_all`

**Signature:** `async def terminal_capture_all(session_ids: list[str], lines: int | None)`

**Source:** `mahavishnu/mcp/tools/terminal_tools.py:157`

**Description:** Capture output from multiple terminal sessions concurrently.

#### `terminal_list`

**Signature:** `async def terminal_list()`

**Source:** `mahavishnu/mcp/tools/terminal_tools.py:165`

**Description:** List all active terminal sessions.

#### `terminal_close`

**Signature:** `async def terminal_close(session_id: str)`

**Source:** `mahavishnu/mcp/tools/terminal_tools.py:170`

**Description:** Close a terminal session.

#### `terminal_close_all`

**Signature:** `async def terminal_close_all()`

**Source:** `mahavishnu/mcp/tools/terminal_tools.py:175`

**Description:** Close all terminal sessions.

#### `terminal_switch_backend`

**Signature:** `async def terminal_switch_backend(adapter_name: str, migrate_sessions: bool)`

**Source:** `mahavishnu/mcp/tools/terminal_tools.py:191`

**Description:** Hot-switch to a different terminal backend without restart.

#### `terminal_current_backend`

**Signature:** `async def terminal_current_backend()`

**Source:** `mahavishnu/mcp/tools/terminal_tools.py:267`

**Description:** Get information about the current terminal backend.

#### `terminal_list_backends`

**Signature:** `async def terminal_list_backends()`

**Source:** `mahavishnu/mcp/tools/terminal_tools.py:275`

**Description:** List all available terminal backends.

### 7. Worktree

_1 tool(s)_

#### `worktree_manage`

**Signature:** `async def worktree_manage()`

**Source:** `mahavishnu/mcp/tools/worktree_tools.py:155`

**Description:** (no docstring)

### 8. Code Analysis (Tree-sitter)

_7 tool(s)_

#### `treesitter_parse`

**Signature:** `async def treesitter_parse(file_path: str, language: str | None)`

**Source:** `mahavishnu/mcp/tools/treesitter_tools.py:65`

**Description:** Parse a source code file with caching.

#### `treesitter_extract_symbols`

**Signature:** `async def treesitter_extract_symbols(file_path: str, symbol_kinds: list[str] | None)`

**Source:** `mahavishnu/mcp/tools/treesitter_tools.py:114`

**Description:** Extract symbols from a parsed file.

#### `treesitter_find_usages`

**Signature:** `async def treesitter_find_usages(file_path: str, symbol_name: str, search_directory: str | None)`

**Source:** `mahavishnu/mcp/tools/treesitter_tools.py:178`

**Description:** Find usages of a symbol across files.

#### `treesitter_query`

**Signature:** `async def treesitter_query(file_path: str, query: str)`

**Source:** `mahavishnu/mcp/tools/treesitter_tools.py:272`

**Description:** Run a custom tree-sitter query (S-expression format).

#### `treesitter_batch_analyze`

**Signature:** `async def treesitter_batch_analyze(directory: str, file_pattern: str, max_files: int)`

**Source:** `mahavishnu/mcp/tools/treesitter_tools.py:321`

**Description:** Batch analyze multiple files in a directory.

#### `treesitter_cache_stats`

**Signature:** `async def treesitter_cache_stats()`

**Source:** `mahavishnu/mcp/tools/treesitter_tools.py:403`

**Description:** Get cache statistics for the tree-sitter parser.

#### `treesitter_clear_cache`

**Signature:** `async def treesitter_clear_cache()`

**Source:** `mahavishnu/mcp/tools/treesitter_tools.py:419`

**Description:** Clear the tree-sitter parse cache.

### 9. Session-Buddy

_9 tool(s)_

#### `index_code_graph`

**Signature:** `async def index_code_graph(project_path: str, user_id: str | None)`

**Source:** `mahavishnu/mcp/tools/session_buddy_tools.py:62`

**Description:** Index codebase structure for better context in Session Buddy.

#### `get_function_context`

**Signature:** `async def get_function_context(project_path: str, function_name: str, user_id: str | None)`

**Source:** `mahavishnu/mcp/tools/session_buddy_tools.py:88`

**Description:** Get caller/callee context for a function for Session Buddy.

#### `find_related_code`

**Signature:** `async def find_related_code(project_path: str, file_path: str, user_id: str | None)`

**Source:** `mahavishnu/mcp/tools/session_buddy_tools.py:112`

**Description:** Find code related by imports/calls for Session Buddy.

#### `index_documentation`

**Signature:** `async def index_documentation(project_path: str, user_id: str | None)`

**Source:** `mahavishnu/mcp/tools/session_buddy_tools.py:137`

**Description:** Extract docstrings and index for semantic search in Session Buddy.

#### `search_documentation`

**Signature:** `async def search_documentation(query: str, user_id: str | None)`

**Source:** `mahavishnu/mcp/tools/session_buddy_tools.py:156`

**Description:** Search through indexed documentation in Session Buddy.

#### `send_project_message`

**Signature:** `async def send_project_message(from_project: str, to_project: str, subject: str, message: str, priority: str, user_id: str | None)`

**Source:** `mahavishnu/mcp/tools/session_buddy_tools.py:175`

**Description:** Send message between projects for Session Buddy.

#### `list_project_messages`

**Signature:** `async def list_project_messages(project: str, user_id: str | None)`

**Source:** `mahavishnu/mcp/tools/session_buddy_tools.py:211`

**Description:** List messages for a project in Session Buddy.

#### `mahavishnu_track_channel_presence`

**Signature:** `async def mahavishnu_track_channel_presence(event_type: str, channel_type: str, channel_id: str, sender_id: str, session_scope: str, thread_id: str | None, component_name: str, workspace: str | None, platform: str | None, message_preview: str | None, message_count: int, metadata: dict[str, Any] | None, user_id: str | None)`

**Source:** `mahavishnu/mcp/tools/session_buddy_tools.py:263`

**Description:** Track a messaging-channel presence event (start / end / heartbeat) in Session-Buddy. Renamed from `track_channel_session` (REQ-PYAI-020) so it cannot be mistaken for an agent-session tool.

#### `mahavishnu_get_channel_presence`

**Signature:** `async def mahavishnu_get_channel_presence(channel_type: str | None, channel_id: str | None, sender_id: str | None, session_scope: str | None, limit: int, user_id: str | None)`

**Source:** `mahavishnu/mcp/tools/session_buddy_tools.py:344`

**Description:** Query recent messaging-channel presence tracked in Session-Buddy. Renamed from `get_channel_sessions` (REQ-PYAI-020) so it cannot be mistaken for an agent-session tool.

### 10. OpenTelemetry Trace

_5 tool(s)_

#### `ingest_otel_traces`

**Signature:** `async def ingest_otel_traces(log_files: list[str] | None, trace_data: list[dict] | None, system_id: str)`

**Source:** `mahavishnu/mcp/tools/otel_tools.py:44`

**Description:** Ingest OpenTelemetry traces from log files or direct trace data.

#### `search_otel_traces`

**Signature:** `async def search_otel_traces(query: str, system_id: str | None, limit: int, threshold: float | None)`

**Source:** `mahavishnu/mcp/tools/otel_tools.py:170`

**Description:** Semantic search over OTel traces using vector embeddings.

#### `get_otel_trace`

**Signature:** `async def get_otel_trace(trace_id: str)`

**Source:** `mahavishnu/mcp/tools/otel_tools.py:216`

**Description:** Retrieve a specific OTel trace by ID.

#### `query_local_traces`

**Signature:** `async def query_local_traces(task_class: str, system_id: str | None = None, start_time: str | None = None, end_time: str | None = None, limit: int = 100, dry_run: bool = False)`

**Source:** `mahavishnu/mcp/tools/otel_tools.py:251`

**Description:** Query OTel traces for a task class over an absolute ISO8601 window.

#### `otel_ingester_stats`

**Signature:** `async def otel_ingester_stats()`

**Source:** `mahavishnu/mcp/tools/otel_tools.py:356`

**Description:** Get statistics about the OTel trace ingester.

### 11. Repository Messaging

_7 tool(s)_

#### `send_repository_message`

**Signature:** `async def send_repository_message(sender_repo: str, receiver_repo: str, message_type: str, content: dict[str, Any], priority: str)`

**Source:** `mahavishnu/mcp/tools/repository_messaging_tools.py:35`

**Description:** Send a message from one repository to another.

#### `broadcast_repository_message`

**Signature:** `async def broadcast_repository_message(sender_repo: str, message_type: str, content: dict[str, Any], target_repos: list[str] | None, priority: str)`

**Source:** `mahavishnu/mcp/tools/repository_messaging_tools.py:81`

**Description:** Broadcast a message to multiple repositories.

#### `get_repository_messages`

**Signature:** `async def get_repository_messages(receiver_repo: str, message_type: str | None, limit: int, since: str | None)`

**Source:** `mahavishnu/mcp/tools/repository_messaging_tools.py:127`

**Description:** Get messages for a specific repository.

#### `acknowledge_repository_message`

**Signature:** `async def acknowledge_repository_message(message_id: str, receiver_repo: str)`

**Source:** `mahavishnu/mcp/tools/repository_messaging_tools.py:183`

**Description:** Acknowledge receipt of a message.

#### `notify_repository_changes`

**Signature:** `async def notify_repository_changes(repo_path: str, changes: list[dict[str, Any]])`

**Source:** `mahavishnu/mcp/tools/repository_messaging_tools.py:203`

**Description:** Notify other repositories about changes in a repository.

#### `notify_workflow_status`

**Signature:** `async def notify_workflow_status(workflow_id: str, status: str, repo_path: str, target_repos: list[str] | None)`

**Source:** `mahavishnu/mcp/tools/repository_messaging_tools.py:219`

**Description:** Notify other repositories about workflow status changes.

#### `send_quality_alert`

**Signature:** `async def send_quality_alert(repo_path: str, alert_type: str, description: str, severity: str)`

**Source:** `mahavishnu/mcp/tools/repository_messaging_tools.py:237`

**Description:** Send a quality alert to other repositories.

### 12. Hybrid Search

_5 tool(s)_

#### `hybrid_search`

**Signature:** `async def hybrid_search(query: str, repository: str | None, limit: int, semantic_weight: float, lexical_weight: float, min_score: float)`

**Source:** `mahavishnu/mcp/tools/search_tools.py:63`

**Description:** Search across documents using hybrid semantic + lexical search.

#### `index_document`

**Signature:** `async def index_document(doc_id: str, title: str, content: str, repository: str | None, source_type: str, metadata: dict[str, Any] | None)`

**Source:** `mahavishnu/mcp/tools/search_tools.py:107`

**Description:** Index a document for hybrid search.

#### `delete_document`

**Signature:** `async def delete_document(doc_id: str)`

**Source:** `mahavishnu/mcp/tools/search_tools.py:157`

**Description:** Delete a document from the search index.

#### `search_by_repository`

**Signature:** `async def search_by_repository(repository: str, query: str, limit: int)`

**Source:** `mahavishnu/mcp/tools/search_tools.py:190`

**Description:** Search documents within a specific repository.

#### `cross_repo_search`

**Signature:** `async def cross_repo_search(query: str, scope: str, repo_filter: str | None, limit: int, stream_channel: bool)`

**Source:** `mahavishnu/mcp/tools/search_tools.py:222`

**Description:** Fan-out search across Akosha + Session-Buddy and aggregate results.

### 13. Capability Resolution

_5 tool(s)_

#### `list_capabilities`

**Signature:** `async def list_capabilities()`

**Source:** `mahavishnu/mcp/tools/capability_tools.py:210`

**Description:** Ungated introspection tool: enumerate every engine + worker registration.

#### `resolve_capabilities`

**Signature:** `async def resolve_capabilities(requires: list[str], prompt: str, selector: str, user_id: str | None)`

**Source:** `mahavishnu/mcp/tools/capability_tools.py:234`

**Description:** Resolve which engines/workers can satisfy each required capability.

#### `plan_capability`

**Signature:** `async def plan_capability(requires: list[str], prompt: str, selector: str, trace_id: str | None, user_id: str | None)`

**Source:** `mahavishnu/mcp/tools/capability_tools.py:286`

**Description:** Plan the DAG; returns the ExecutionDAG JSON (no engine dispatch).

#### `execute_capability`

**Signature:** `async def execute_capability(requires: list[str], prompt: str, selector: str, trace_id: str | None, user_id: str | None)`

**Source:** `mahavishnu/mcp/tools/capability_tools.py:349`

**Description:** Plan the DAG and return a CapabilityExecutionResult.

#### `get_capability_result`

**Signature:** `async def get_capability_result(trace_id: TraceId)`

**Source:** `mahavishnu/mcp/tools/get_capability_result_tool.py:28`

**Description:** Read back persisted envelopes for a trace_id (persistence: Oneiric; the legacy standalone MCP server was retired 2026-09-20).

### 14. Clone Detection & Refactor

_4 tool(s)_

#### `clone_detect_ecosystem`

**Signature:** `async def clone_detect_ecosystem(repos: list[str] | None, min_similarity: float, detect_until_dry: bool, k_empty_rounds: int, max_iterations: int)`

**Source:** `mahavishnu/mcp/tools/clone_tools.py:318`

**Description:** Fan out clone detection across the ecosystem; returns job-id immediately.

#### `clone_refactor_group`

**Signature:** `async def clone_refactor_group(cluster_id: str, extraction_target: str | None)`

**Source:** `mahavishnu/mcp/tools/clone_tools.py:342`

**Description:** Trigger cross-repo clone refactor DAG; returns job-id immediately.

#### `clone_refactor_status`

**Signature:** `async def clone_refactor_status(limit: int)`

**Source:** `mahavishnu/mcp/tools/clone_tools.py:359`

**Description:** List open clone clusters with confidence tier and PR status.

#### `get_verification_result`

**Signature:** `async def get_verification_result(proposal_id: str)`

**Source:** `mahavishnu/mcp/tools/clone_tools.py:366`

**Description:** Return the stored `VerificationResult` for a given `proposal_id`.

### 15. Learning Pipeline

_5 tool(s)_

#### `get_pipeline_status`

**Signature:** `async def get_pipeline_status()`

**Source:** `mahavishnu/mcp/tools/learning_pipeline_tools.py:53`

**Description:** Get current learning pipeline status including running state, cycle count, and last result.

#### `list_evidence`

**Signature:** `async def list_evidence(query: str, limit: int)`

**Source:** `mahavishnu/mcp/tools/learning_pipeline_tools.py:58`

**Description:** List stored learning evidence, optionally filtered by a search query.

#### `trigger_synthesis`

**Signature:** `async def trigger_synthesis()`

**Source:** `mahavishnu/mcp/tools/learning_pipeline_tools.py:74`

**Description:** Trigger a single learning pipeline cycle manually. Returns cycle result.

#### `list_pending_drafts`

**Signature:** `async def list_pending_drafts()`

**Source:** `mahavishnu/mcp/tools/learning_pipeline_tools.py:89`

**Description:** List all active skill drafts in the registry.

#### `get_promotion_history`

**Signature:** `async def get_promotion_history(skill_id: str)`

**Source:** `mahavishnu/mcp/tools/learning_pipeline_tools.py:113`

**Description:** Get version and promotion history for a specific skill.

### 16. Self-Improvement & Approvals

_7 tool(s)_

#### `review_and_fix`

**Signature:** `async def review_and_fix(scope: str, auto_fix: bool, dry_run: bool)`

**Source:** `mahavishnu/mcp/tools/self_improvement_tools.py:718`

**Description:** Run comprehensive review and optionally fix issues.

#### `request_approval`

**Signature:** `async def request_approval(approval_type: str, context: dict[str, Any])`

**Source:** `mahavishnu/mcp/tools/self_improvement_tools.py:732`

**Description:** Request manual approval for version bump or publish.

#### `respond_to_approval`

**Signature:** `async def respond_to_approval(approval_id: str, approved: bool, selected_option: int | None, rejection_reason: str | None)`

**Source:** `mahavishnu/mcp/tools/self_improvement_tools.py:743`

**Description:** Respond to a pending approval request.

#### `get_pending_approvals`

**Signature:** `async def get_pending_approvals()`

**Source:** `mahavishnu/mcp/tools/self_improvement_tools.py:758`

**Description:** Get all pending approval requests.

#### `self_improvement_analyze_failures`

**Signature:** `async def self_improvement_analyze_failures(repo: str | None, hook: str | None, time_window_days: int)`

**Source:** `mahavishnu/mcp/tools/self_improvement_tools.py:763`

**Description:** Query persistence for accumulated fix-failure records and surface patterns (Oneiric; the legacy standalone MCP server was retired 2026-09-20).

#### `self_improvement_generate`

**Signature:** `async def self_improvement_generate(fingerprint: str, pattern_description: str)`

**Source:** `mahavishnu/mcp/tools/self_improvement_tools.py:776`

**Description:** Trigger improvement generation for a failure pattern (returns job-id immediately).

#### `self_improvement_status`

**Signature:** `async def self_improvement_status(limit: int)`

**Source:** `mahavishnu/mcp/tools/self_improvement_tools.py:787`

**Description:** List recent self-improvement records with before/after failure rates.

### 17. Goal Team

_3 tool(s)_

#### `team_from_goal`

**Signature:** `async def team_from_goal(goal: str, name: str | None, mode: str | None, auto_run: bool, task: str | None, user_id: str | None)`

**Source:** `mahavishnu/mcp/tools/goal_team_tools.py:52`

**Description:** Create an agent team from a natural language goal.

#### `parse_goal`

**Signature:** `async def parse_goal(goal: str, user_id: str | None)`

**Source:** `mahavishnu/mcp/tools/goal_team_tools.py:441`

**Description:** Parse a goal to see what team would be created.

#### `list_team_skills`

**Signature:** `async def list_team_skills()`

**Source:** `mahavishnu/mcp/tools/goal_team_tools.py:632`

**Description:** List all available skills for goal-driven team creation.

### 18. PyCharm Integration

_8 tool(s)_

#### `pycharm_health`

**Signature:** `async def pycharm_health()`

**Source:** `mahavishnu/mcp/tools/pycharm_tools.py:106`

**Description:** Check PyCharm MCP connectivity and health status.

#### `pycharm_run_diagnostics`

**Signature:** `async def pycharm_run_diagnostics(file_path: str, errors_only: bool)`

**Source:** `mahavishnu/mcp/tools/pycharm_tools.py:151`

**Description:** Run diagnostics on a file using PyCharm's code inspection.

#### `pycharm_open_file`

**Signature:** `async def pycharm_open_file(file_path: str, line: int | None)`

**Source:** `mahavishnu/mcp/tools/pycharm_tools.py:189`

**Description:** Open a file in PyCharm editor, optionally at a specific line.

#### `pycharm_search_in_project`

**Signature:** `async def pycharm_search_in_project(pattern: str, file_pattern: str | None)`

**Source:** `mahavishnu/mcp/tools/pycharm_tools.py:219`

**Description:** Search files in project using PyCharm's search index.

#### `pycharm_replace_in_file`

**Signature:** `async def pycharm_replace_in_file(file_path: str, search_text: str, replace_text: str)`

**Source:** `mahavishnu/mcp/tools/pycharm_tools.py:247`

**Description:** Find and replace text in a file via PyCharm.

#### `pycharm_reformat_file`

**Signature:** `async def pycharm_reformat_file(file_path: str)`

**Source:** `mahavishnu/mcp/tools/pycharm_tools.py:285`

**Description:** Reformat a file using PyCharm's code formatter.

#### `pycharm_refactor_symbol`

**Signature:** `async def pycharm_refactor_symbol(symbol_name: str, new_name: str, scope: str)`

**Source:** `mahavishnu/mcp/tools/pycharm_tools.py:312`

**Description:** Rename/refactor a symbol across project files via PyCharm.

#### `pycharm_list_problems`

**Signature:** `async def pycharm_list_problems(file_path: str, severity: str | None)`

**Source:** `mahavishnu/mcp/tools/pycharm_tools.py:353`

**Description:** List code inspections and problems for a file via PyCharm.

### 19. Adapter Management

_8 tool(s)_

#### `adapter_list`

**Signature:** `async def adapter_list(domain: str | None, capabilities: list[str] | None, healthy_only: bool)`

**Source:** `mahavishnu/mcp/tools/adapter_registry_tools.py:38`

**Description:** List all registered adapters with optional filters.

#### `adapter_resolve`

**Signature:** `async def adapter_resolve(task_type: str, required_capabilities: list[str], domain: str)`

**Source:** `mahavishnu/mcp/tools/adapter_registry_tools.py:83`

**Description:** Resolve the best adapter for task requirements.

#### `adapter_health`

**Signature:** `async def adapter_health(adapter_name: str | None)`

**Source:** `mahavishnu/mcp/tools/adapter_registry_tools.py:129`

**Description:** Check health of adapters.

#### `adapter_enable`

**Signature:** `async def adapter_enable(adapter_name: str, enabled: bool, reason: str | None)`

**Source:** `mahavishnu/mcp/tools/adapter_registry_tools.py:178`

**Description:** Enable or disable an adapter.

#### `adapter_metadata`

**Signature:** `async def adapter_metadata(adapter_name: str)`

**Source:** `mahavishnu/mcp/tools/adapter_registry_tools.py:220`

**Description:** Get metadata for a specific adapter.

#### `adapter_cache_invalidate`

**Signature:** `async def adapter_cache_invalidate(source: str | None)`

**Source:** `mahavishnu/mcp/tools/adapter_registry_tools.py:255`

**Description:** Invalidate adapter registry caches.

#### `adapter_discover`

**Signature:** `async def adapter_discover(force_refresh: bool)`

**Source:** `mahavishnu/mcp/tools/adapter_registry_tools.py:294`

**Description:** Discover adapters from all sources.

#### `list_adapters`

**Signature:** `async def list_adapters()`

**Source:** `mahavishnu/mcp/server_core.py:1023`

**Description:** List available adapters.

### 20. Health & Liveness

_10 tool(s)_

#### `get_health`

**Signature:** `async def get_health()`

**Source:** `mahavishnu/mcp/server_core.py:1073`

**Description:** Get overall health status of the system.

#### `get_liveness`

**Signature:** `async def get_liveness()`

**Source:** `mahavishnu/mcp/tools/health_tools.py:393`

**Description:** Get liveness status for this service.

#### `get_readiness`

**Signature:** `async def get_readiness()`

**Source:** `mahavishnu/mcp/tools/health_tools.py:413`

**Description:** Get readiness status for this service.

#### `health_check_service`

**Signature:** `async def health_check_service(service_name: str, host: str, port: int, timeout: int, use_tls: bool)`

**Source:** `mahavishnu/mcp/tools/health_tools.py:120`

**Description:** Check health of a specific service.

#### `health_check_all`

**Signature:** `async def health_check_all()`

**Source:** `mahavishnu/mcp/tools/health_tools.py:241`

**Description:** Check health of all configured services.

#### `wait_for_dependency`

**Signature:** `async def wait_for_dependency(service_name: str, host: str, port: int, timeout: int, required: bool, use_tls: bool)`

**Source:** `mahavishnu/mcp/tools/health_tools.py:297`

**Description:** Wait for a specific dependency to become healthy.

#### `wait_for_all_dependencies`

**Signature:** `async def wait_for_all_dependencies()`

**Source:** `mahavishnu/mcp/tools/health_tools.py:346`

**Description:** Wait for all configured dependencies to become healthy.

#### `mcp_list_tools`

**Signature:** `async def mcp_list_tools()`

**Source:** `mahavishnu/mcp/tools/health_tools.py:155`

**Description:** List all registered MCP tools with their metadata.

#### `mcp_test_connection`

**Signature:** `async def mcp_test_connection(service_name: str, host: str, port: int, timeout: int, use_tls: bool, health_path: str)`

**Source:** `mahavishnu/mcp/tools/health_tools.py:176`

**Description:** Ping a specific server to verify MCP connectivity.

#### `mcp_get_metrics`

**Signature:** `async def mcp_get_metrics()`

**Source:** `mahavishnu/mcp/tools/health_tools.py:212`

**Description:** Return a metrics snapshot for the running MCP server.

### 21. Observability & Backup

_15 tool(s)_

#### `get_observability_metrics`

**Signature:** `async def get_observability_metrics()`

**Source:** `mahavishnu/mcp/server_core.py:649`

**Description:** Get current observability metrics from the system.

#### `search_logs`

**Signature:** `async def search_logs(query: str | None, level: str | None, workflow_id: str | None, repo_path: str | None, start_time: str | None, end_time: str | None, size: int)`

**Source:** `mahavishnu/mcp/server_core.py:680`

**Description:** Search logs with various filters.

#### `search_workflows`

**Signature:** `async def search_workflows(workflow_id: str | None, adapter: str | None, task_type: str | None, status: str | None, start_time: str | None, end_time: str | None, size: int)`

**Source:** `mahavishnu/mcp/server_core.py:719`

**Description:** Search workflows with various filters.

#### `get_log_statistics`

**Signature:** `async def get_log_statistics()`

**Source:** `mahavishnu/mcp/server_core.py:776`

**Description:** Get log statistics and analytics.

#### `get_recovery_metrics`

**Signature:** `async def get_recovery_metrics()`

**Source:** `mahavishnu/mcp/server_core.py:790`

**Description:** Get metrics about error recovery and resilience operations.

#### `flush_metrics`

**Signature:** `async def flush_metrics()`

**Source:** `mahavishnu/mcp/server_core.py:1007`

**Description:** Force flush all pending metrics to exporters.

#### `get_active_alerts`

**Signature:** `async def get_active_alerts()`

**Source:** `mahavishnu/mcp/server_core.py:925`

**Description:** Get all active (non-acknowledged) alerts.

#### `acknowledge_alert`

**Signature:** `async def acknowledge_alert(alert_id: str, user: str)`

**Source:** `mahavishnu/mcp/server_core.py:953`

**Description:** Acknowledge an alert.

#### `trigger_test_alert`

**Signature:** `async def trigger_test_alert(severity: str, title: str, description: str)`

**Source:** `mahavishnu/mcp/server_core.py:969`

**Description:** Trigger a test alert for testing purposes.

#### `get_monitoring_dashboard`

**Signature:** `async def get_monitoring_dashboard()`

**Source:** `mahavishnu/mcp/server_core.py:903`

**Description:** Get comprehensive monitoring dashboard data.

#### `run_disaster_recovery_check`

**Signature:** `async def run_disaster_recovery_check()`

**Source:** `mahavishnu/mcp/server_core.py:876`

**Description:** Run a disaster recovery check.

#### `heal_workflows`

**Signature:** `async def heal_workflows()`

**Source:** `mahavishnu/mcp/server_core.py:1329`

**Description:** Start a background heal pass over failed workflows and DLQ
tasks. Returns immediately with `{"status": "started", "message": str}` (a
pass was started), `{"status": "already_running", "message": str}` (a
previous pass from this tool has not finished), or `{"status": "error", "error": str}` (the recovery manager is unavailable). The pass uses the
recovery manager's default bounds (10 workflows, 10 DLQ tasks, 300-second
start deadline), heals eligible FAILED workflows and pending dead-letter
tasks, and logs its summary when it finishes; a background failure is
logged rather than returned. Only one pass started by this tool is in
flight at a time. The deadline stops starting new heals; an attempt already
in flight is allowed to finish. A workflow heal holds a durable claim in
the workflow state file so concurrent healers skip it, and a DLQ task
counts as healed only after its state write succeeds.

**The meaning of `status` and the result shape changed, and that is why the
tool's version is `3.0.0`.** Version `2.0.0` waited for the pass and
returned the pass's counts with `status: "completed"`; that response shape
is gone. The tool now returns `started` / `already_running` / `error`, and
the pass's counts are logged (and visible through workflow/DLQ state)
rather than returned. A consumer that read the count fields must start the
pass and then inspect workflow or DLQ state.

#### `create_backup`

**Signature:** `async def create_backup(backup_type: str = "full")`

**Source:** `mahavishnu/mcp/server_core.py:1017`

**Description:** Create a backup of the system.

#### `list_backups`

**Signature:** `async def list_backups()`

**Source:** `mahavishnu/mcp/server_core.py:827`

**Description:** List all available backups.

#### `restore_backup`

**Signature:** `async def restore_backup(backup_id: str)`

**Source:** `mahavishnu/mcp/server_core.py:858`

**Description:** Restore from a backup.

### 22. User & Auth

_2 tool(s)_

#### `create_user`

**Signature:** `async def create_user(user_id: str, roles: list[str], allowed_repos: list[str] | None, user_id_caller: str | None)`

**Source:** `mahavishnu/mcp/server_core.py:582`

**Description:** Create a new user with specified roles.

#### `check_permission`

**Signature:** `async def check_permission(user_id: str, repo: str, permission: str)`

**Source:** `mahavishnu/mcp/server_core.py:617`

**Description:** Check if a user has a specific permission for a repository.

### 23. Tool Discovery

_4 tool(s)_

#### `discover_tools`

**Signature:** `async def discover_tools(query: str | None, capability: str | None)`

**Source:** `mahavishnu/mcp/server_core.py:1185`

**Description:** Search for available MCP tools by name or capability.

#### `get_tool_versions`

**Signature:** `async def get_tool_versions(tool_name: str | None)`

**Source:** `mahavishnu/mcp/server_core.py:1157`

**Description:** Get version metadata for MCP tools.

#### `list_primitives_tool`

**Signature:** `async def list_primitives_tool(category: str | None)`

**Source:** `mahavishnu/mcp/tools/primitive_tools.py:166`

**Description:** List primitives (MCP tools) registered on this server.

#### `show_primitive_tool`

**Signature:** `async def show_primitive_tool(name: str)`

**Source:** `mahavishnu/mcp/tools/primitive_tools.py:183`

**Description:** Show full detail (docstring + input schema) for one primitive.

### 24. Webhook

_1 tool(s)_

#### `webhook_replay_tool`

**Signature:** `async def webhook_replay_tool(webhook_id: str, user_id: str | None, token: str | None)`

**Source:** `mahavishnu/mcp/tools/webhook_tools.py:49`

**Description:** Read back a stored `WebhookIngress` for `webhook_id`.

### 25. Model Evaluation

_3 tool(s)_

The eval group is **profile-gated**: it registers only when
`EvalSettings.enabled` is true (`eval.enabled` in
`settings/mahavishnu.yaml`, default false), and it is part of the
`standard` profile when it is.

#### `eval_register_dataset`

**Signature:** `async def eval_register_dataset(path: str)`

**Source:** `mahavishnu/mcp/tools/eval_tools.py:129`

**Description:** Load a JSONL evaluation dataset and describe it: name,
version, case count, and content hash. The path must resolve inside
`EvalSettings.dataset_root` — this tool is server-reachable, so the
path is confined.

#### `eval_run_suite`

**Signature:** `async def eval_run_suite(suite: str, model: str = "", params: dict[str, Any] | None = None)`

**Source:** `mahavishnu/mcp/tools/eval_tools.py:155`

**Description:** Run a dataset against a model backend and score it.
`model` names a **backend** (`mahavishnu.mock`), not a model id.
`params` accepts `budget_usd`, `scorers`, and `max_tokens`; the
budget and the token ceiling are clamped down to the operator's
settings, never raised by the caller. Phase 1 runs the cases of a
suite one at a time. Returns the run's status, id, summary, and the
path of the Markdown report it wrote.

#### `eval_get_run`

**Signature:** `async def eval_get_run(run_id: str)`

**Source:** `mahavishnu/mcp/tools/eval_tools.py:189`

**Description:** Fetch a persisted evaluation run: its record, its case
results, and its scores.

### 26. Event Bus & Merge Pipeline

_2 tool(s)_

#### `mahavishnu_get_bodai_status`

**Signature:** `async def mahavishnu_get_bodai_status(count: Annotated[int, Field(ge=1)], source: str | None, user_id: str | None)`

**Source:** `mahavishnu/mcp/tools/bodai_activity_tools.py:232`

**Description:** Show recent cross-component Bodai activity.

Reads the **newest** envelopes on the Oneiric EventBridge stream and
groups them by the component that published them (Mahavishnu, Akosha,
Crackerjack), so a caller can see what the ecosystem has been doing
recently in one view.

- `count` — how many of the most recent envelopes to read. Must be at
  least 1. Default 100.
- `source` — when given, keep only the envelopes published by this
  source.

Returns the activity grouped by source. `bus_reachable` is `False` when
the bus could not be read — an empty result with that flag is not an
error, it means "no activity to show right now".

**Auth:** requires `user_id` with `READ_EVENT_BUS` permission.

#### `mahavishnu_merge_to_main`

**Signature:** `async def mahavishnu_merge_to_main(worktree_root: str, branch: str | None, no_cleanup: bool, base: str | None, user_id: str | None)`

**Source:** `mahavishnu/mcp/tools/merge_tools.py:383`

**Description:** Run the trunk-based merge cycle for one worktree, minus
the push.

REVIEW → GATE → SQUASH → CONSOLIDATION GATE → (push) → CLEANUP. Stage 2
dispatches the 3-agent ensemble review, stage 3 runs the crackerjack
quality gate (`crackerjack run -v -f`; never `-p`), stage 4 squash-merges
the worktree's branch onto the base branch, stage 4.5 is the pre-push
consolidation gate, and stage 6 prunes the merged worktree.

- `worktree_root` — absolute path to the worktree holding the branch to
  merge.
- `branch` — the ephemeral branch to merge. Defaults to the worktree's
  current branch.
- `no_cleanup` — skip stage 6. The only bypass on the surface, and the
  harmless kind: it can only leave the merged worktree and its branch in
  place.
- `base` — override the rebase base. Defaults to `origin/main` when the
  remote exists, else `main`.

**This tool never pushes to `origin/main`, and it never skips a check.**
The push stays on the human-authorised path — the CLI
(`python -m mahavishnu.core.merge_to_main`), which the operator runs
from a terminal. The SessionEnd hook stopped pushing on 2026-11-30: it
merges onto the local `main` and stops.
The review, the quality gate and the consolidation gate have no argument
here either: the identity the auth gate reads is caller-supplied, so it
documents the capability rather than authorising it, and a parameter any
caller could flip would not be a mitigation.

Returns the pipeline's exit code, each stage's outcome, and whether the
push was skipped. `exit_code` is 0 on success, 1-6 for the pipeline's
own failures (1 review, 2 crackerjack, 3 rebase conflict, 4 push
divergence, 5 cleanup, 6 review unavailable), and -1 when the pipeline
raised — the message is in `error`. `error` also carries the reason a
stage-2, stage-3 or stage-4 failure stopped the pipeline (a review
that could not be completed, a stale execution index, a base that is
not a branch, a conflict), because the exit code says which stage
failed and nothing about why. Code 6 means the ensemble review could
not be completed — no reviewer was asked, or a reply could not be read
— AND the quorum was not reached. An unreachable reviewer alone does
not stop a merge: two passes reach the quorum and the merge proceeds on
them. A reply that could not be read DOES stop the merge: a reviewer
that answered and whose answer is unknown might have objected. So does
a reviewer that ran without the isolated checkout it was asked for:
that review ran in the shared checkout and was thrown away, and two
passes cannot buy a merge over it. Code 6 is distinct from code 1,
which means the review completed and did not approve. A review-stage reason carries the per-reviewer
verdicts and their notes wherever reviewers were dispatched, because
the console's copy is not reachable from this surface. A stage an
earlier failure kept from running reports `"not_reached"`, the push
reports `"skipped"` on every path, and the consolidation gate reports
`"held_back"` when it held the push back (which still exits 0, because
the squash landed).

**Auth:** requires `user_id` with `EXECUTE_MERGE_PIPELINE` permission.
The identity is caller-supplied, so this permission documents the
capability rather than authorising it — which is why the push is not
reachable from here at all.

### 27. Jot Type Reference

This section is not a tool category — it documents the shapes returned by
the Jot drain tools (which live under the parent category's broader
tool surface). Kept here for one-stop reference.

#### `DrainPlan.action_proposals` field

Each element of `action_proposals` has the shape:

```typescript
{
  handle: string;                 // 6-hex short_id; resolves via JotSummary
  suggested_action: "dispatch" | "defer" | "done" | "delete" | "skip";
  reason: string;                 // short human-readable rationale
}
```

The array is 1:1 with `candidates` (same length, same order). The
mapping from `JotSummary.dispatch_state` to `suggested_action` is
locked policy — see parent spec §3.3.4.
