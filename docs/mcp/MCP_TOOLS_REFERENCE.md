# MCP Tools Reference

> **Note**: This document references the legacy standalone MCP server component, which was **decommissioned 2026-09-20** per the legacy-naming retirement plan (archived: `docs/plans/.archive/2026-09-20-delete-all-legacy-named-code.md`). Its responsibilities are now handled by Oneiric and by Mahavishnu's own MCP tools. Legacy mentions in this doc are kept for historical context; the runtime references (ports, CLI flags, config blocks) are no longer applicable.

Quick lookup for all **177 Mahavishnu MCP tools** organized by category. Each entry shows the tool name, one-line description, and source location. For full signatures, parameters, return values, and usage examples, see [`MCP_TOOLS_SPECIFICATION.md`](MCP_TOOLS_SPECIFICATION.md).

**Composition**: 27 inline core tools (always loaded, in `mahavishnu/mcp/server_core.py`) + 149 profile-gated tools across 40 profile-gated groups under `mahavishnu/mcp/tools/`, plus the always-on `discover_tools` meta-tool.

## Quick Reference Index

- **[Repository & Catalog](#repository-and-catalog)** — 7 tool(s)
- **[Workflow & Execution](#workflow-and-execution)** — 6 tool(s)
- **[Pool Management](#pool-management)** — 11 tool(s)
- **[Worker Management](#worker-management)** — 9 tool(s)
- **[Worker Contract (durable)](#worker-contract-durable)** — 9 tool(s)
- **[Terminal](#terminal)** — 10 tool(s)
- **[Worktree](#worktree)** — 1 tool(s)
- **[Code Analysis (Tree-sitter)](#code-analysis-tree-sitter)** — 7 tool(s)
- **[Session-Buddy](#session-buddy)** — 9 tool(s)
- **[OpenTelemetry Trace](#opentelemetry-trace)** — 5 tool(s)
- **[Repository Messaging](#repository-messaging)** — 7 tool(s)
- **[Hybrid Search](#hybrid-search)** — 5 tool(s)
- **[Capability Resolution](#capability-resolution)** — 5 tool(s)
- **[Clone Detection & Refactor](#clone-detection-and-refactor)** — 4 tool(s)
- **[Learning Pipeline](#learning-pipeline)** — 5 tool(s)
- **[Self-Improvement & Approvals](#self-improvement-and-approvals)** — 7 tool(s)
- **[Goal Team](#goal-team)** — 3 tool(s)
- **[PyCharm Integration](#pycharm-integration)** — 8 tool(s)
- **[Adapter Management](#adapter-management)** — 8 tool(s)
- **[Health & Liveness](#health-and-liveness)** — 10 tool(s)
- **[Observability & Backup](#observability-and-backup)** — 15 tool(s)
- **[User & Auth](#user-and-auth)** — 2 tool(s)
- **[Tool Discovery](#tool-discovery)** — 4 tool(s)
- **[Webhook](#webhook)** — 1 tool(s)
- **[Event Bus & Merge Pipeline](#event-bus--merge-pipeline)** — 2 tool(s)

**Legend:**

- ✅ **Production Ready** — fully implemented and tested
- 🚧 **In Development** — partial; verify before relying
- ⚠️ **Deprecated** — planned for removal, use alternative

______________________________________________________________________

## Repository & Catalog

### `list_repos` ✅

**Signature:** `async def list_repos(tag: str | None, limit: int | None, offset: int | None, user_id: str | None)`

**Source:** `server_core.py:241`

List repositories with optional filtering and pagination.

### `get_git_velocity_dashboard` ✅

**Signature:** `async def get_git_velocity_dashboard(repo_paths: list[str], days_back: int, user_id: str | None)`

**Source:** `git_analytics.py:42`

Get git velocity dashboard across multiple repositories.

### `get_repository_health` ✅

**Signature:** `async def get_repository_health(repo_path: str, user_id: str | None)`

**Source:** `git_analytics.py:119`

Get repository health metrics including PRs and branches.

### `get_cross_project_patterns` ✅

**Signature:** `async def get_cross_project_patterns(days_back: int, min_occurrences: int, detect_until_dry: bool, k_empty_rounds: int, max_iterations: int, user_id: str | None)`

**Source:** `git_analytics.py:181`

Detect patterns across all repositories in the ecosystem.

### `ecosystem_status` ✅

**Signature:** `async def ecosystem_status(sections: list[str] | None, timeout_per_section_ms: int)`

**Source:** `ecosystem_tools.py:44`

Get canonical ecosystem health status across all services and adapters.

### `ecosystem_capabilities` ✅

**Signature:** `async def ecosystem_capabilities(capability: str | None)`

**Source:** `ecosystem_tools.py:76`

Query ecosystem capabilities by name or list all.

### `ecosystem_routing_readiness` ✅

**Signature:** `async def ecosystem_routing_readiness(task_class: str)`

**Source:** `ecosystem_tools.py:101`

Check routing readiness for a given task class.

______________________________________________________________________

## Workflow & Execution

### `trigger_workflow` ✅

**Signature:** `async def trigger_workflow(adapter: str, task_type: str, params: dict[str, Any] | None = None, tag: str | None = None, repos: list[str] | None = None, timeout: int | None = None, user_id: str | None = None)`

**Source:** `server_core.py:579`

Trigger a durable workflow execution through a named adapter. Adapters:
`prefect`, `llamaindex`, `agno`, `worker`, plus opt-in `hatchet` and
`pydantic_ai` (`mahavishnu_list_adapters` reports what is registered). The
second parameter is `task_type`. Returns the standard execution envelope at
the top level (`workflow_id`, `status`, `execution_id`, `session_id`,
`adapter`, `terminal_state`, `exit_code`, `payload`, `error`, `cost`,
`permission_mode`, `permission_mode_opt_in`, `input_derived`, plus
`repos_processed`, `successful_repos`, `failed_repos`, `execution_time`,
`errors`) — no nested `result` key. Poll
`mahavishnu_get_workflow_status(workflow_id=...)` for the persisted record.

### `get_workflow_status` ✅

**Signature:** `async def get_workflow_status(workflow_id: str, user_id: str | None)`

**Source:** `server_core.py:432`

Get status of a workflow execution.

### `list_workflows` ✅

**Signature:** `async def list_workflows(status: str | None, limit: int, offset: int, user_id: str | None)`

**Source:** `server_core.py:483`

List workflows with optional filtering.

### `cancel_workflow` ✅

**Signature:** `async def cancel_workflow(workflow_id: str, user_id: str | None)`

**Source:** `server_core.py:547`

Cancel a running workflow.

### `get_workflow_statistics` ✅

**Signature:** `async def get_workflow_statistics()`

**Source:** `server_core.py:762`

Get workflow statistics and analytics.

### `workflow_get_outcome_tool` ✅

**Signature:** `async def workflow_get_outcome_tool(workflow_id: str, user_id: str | None)`

**Source:** `workflow_tools.py:84`

Read back the persisted WorkflowOutcome for `workflow_id`.

______________________________________________________________________

## Pool Management

### `pool_list` ✅

**Signature:** `async def pool_list()`

**Source:** `pool_tools.py:1636`

List all active pools.

### `pool_spawn` ✅

**Signature:** `async def pool_spawn(name: str, pool_type: str = "mahavishnu", min_workers: int | None = None, max_workers: int | None = None, worker_type: str = "terminal-shepherd")`

**Source:** `pool_tools.py:1645`

Spawn a new worker pool (idempotent on `name`). Returns
`{"status": "spawned" | "exists" | "warning" | "failed", ...}`; never raises.

### `pool_bootstrap` ✅

**Signature:** `async def pool_bootstrap()`

**Source:** `pool_tools.py:1807`

SessionStart bootstrap: spawns a default pool when none is active. Never
raises.

### `pool_route_execute` ✅

**Signature:** `async def pool_route_execute(prompt: str, pool_selector: str = "least_loaded", timeout: float | None = None, pool_affinity: str | None = None, caller_kind: str = "claude_code", parent_session_id: str | None = None, estimated_duration_seconds: float | None = None, auto_spawn: bool | None = None, idempotency: IdempotencyOptions | None = None, worktree: WorktreeOptions | None = None, user_id: str | None = None)`

**Source:** `pool_tools.py:2172`

Load-balanced single-task dispatch across registered pools — the primary
entry point for ad-hoc dispatch. Every response carries a top-level
`workflow_id` (`wf_<hex>_pool_dispatch`), minted before the selector gate; an
accepted dispatch writes its record at `pool-dispatch/v1/{workflow_id}/`
(redacted summary only) and resolves through
`mahavishnu_get_workflow_status(workflow_id=...)`. A rejected dispatch reads
back as terminal `rejected`, not `not_found`.

### `pool_monitor` ✅

**Signature:** `async def pool_monitor(pool_ids: list[str] | None)`

**Source:** `pool_tools.py:1942`

Monitor pool status and metrics.

### `pool_scale` ✅

**Signature:** `async def pool_scale(pool_id: str, target_workers: int)`

**Source:** `pool_tools.py:1958`

Scale pool to target worker count.

### `pool_close` ✅

**Signature:** `async def pool_close(pool_id: str)`

**Source:** `pool_tools.py:1995`

Close a specific pool.

### `pool_close_all` ✅

**Signature:** `async def pool_close_all()`

**Source:** `pool_tools.py:2015`

Close all active pools.

### `pool_health` ✅

**Signature:** `async def pool_health()`

**Source:** `pool_tools.py:2036`

Get health status of all pools.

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

### `pool_search_memory` ✅

**Signature:** `async def pool_search_memory(query: str, limit: int)`

**Source:** `pool_tools.py:2149`

Search memory across all pools.

### `budget_enforce` ✅

**Signature:** `async def budget_enforce(workflow_id: str, budget_tokens: int | None, budget_turns: int | None, budget_wallclock_seconds: float | None, declared_by: str | None)`

**Source:** `budget_tools.py:41`

Declare a per-workflow budget; the watchdog enforces it.

______________________________________________________________________

## Worker Management

### `worker_spawn` ✅

**Signature:** `async def worker_spawn()`

**Source:** `worker_tools.py:392`

(no docstring).

### `worker_execute` ✅

**Signature:** `async def worker_execute()`

**Source:** `worker_tools.py:398`

(no docstring).

### `worker_execute_batch` ✅

**Signature:** `async def worker_execute_batch()`

**Source:** `worker_tools.py:399`

(no docstring).

### `worker_list` ✅

**Signature:** `async def worker_list()`

**Source:** `worker_tools.py:400`

(no docstring).

### `worker_monitor` ✅

**Signature:** `async def worker_monitor()`

**Source:** `worker_tools.py:393`

(no docstring).

### `worker_collect_results` ✅

**Signature:** `async def worker_collect_results()`

**Source:** `worker_tools.py:394`

(no docstring).

### `worker_close` ✅

**Signature:** `async def worker_close()`

**Source:** `worker_tools.py:395`

(no docstring).

### `worker_close_all` ✅

**Signature:** `async def worker_close_all()`

**Source:** `worker_tools.py:396`

(no docstring).

### `worker_health` ✅

**Signature:** `async def worker_health()`

**Source:** `worker_tools.py:397`

(no docstring).

______________________________________________________________________

## Worker Contract (durable)

### `launch_worker` ✅

**Signature:** `async def launch_worker()`

**Source:** `worker_contract_tools.py:377`

(no docstring).

### `send_input` ✅

**Signature:** `async def send_input()`

**Source:** `worker_contract_tools.py:378`

(no docstring).

### `capture_output` ✅

**Signature:** `async def capture_output()`

**Source:** `worker_contract_tools.py:379`

(no docstring).

### `worker_status` ✅

**Signature:** `async def worker_status()`

**Source:** `worker_contract_tools.py:380`

(no docstring).

### `wait_for_state` ✅

**Signature:** `async def wait_for_state()`

**Source:** `worker_contract_tools.py:381`

(no docstring).

### `cancel_worker` ✅

**Signature:** `async def cancel_worker()`

**Source:** `worker_contract_tools.py:382`

(no docstring).

### `worker_revoke` ✅

**Signature:** `async def worker_revoke()`

**Source:** `worker_contract_tools.py:383`

(no docstring).

### `worker_run_with_settle` ✅

**Signature:** `async def worker_run_with_settle()`

**Source:** `worker_contract_tools.py:384`

(no docstring).

### `worker_settle` ✅

**Signature:** `async def worker_settle()`

**Source:** `worker_contract_tools.py:385`

(no docstring).

______________________________________________________________________

## Terminal

### `terminal_launch` ✅

**Signature:** `async def terminal_launch(command: Command, count: int, columns: int, rows: int)`

**Source:** `terminal_tools.py:116`

Launch terminal sessions running a command.

### `terminal_send` ✅

**Signature:** `async def terminal_send(session_id: SessionID, command: Command)`

**Source:** `terminal_tools.py:136`

Send command to a terminal session.

### `terminal_capture` ✅

**Signature:** `async def terminal_capture(session_id: str, lines: int | None)`

**Source:** `terminal_tools.py:149`

Capture output from terminal session.

### `terminal_capture_all` ✅

**Signature:** `async def terminal_capture_all(session_ids: list[str], lines: int | None)`

**Source:** `terminal_tools.py:157`

Capture output from multiple terminal sessions concurrently.

### `terminal_list` ✅

**Signature:** `async def terminal_list()`

**Source:** `terminal_tools.py:165`

List all active terminal sessions.

### `terminal_close` ✅

**Signature:** `async def terminal_close(session_id: str)`

**Source:** `terminal_tools.py:170`

Close a terminal session.

### `terminal_close_all` ✅

**Signature:** `async def terminal_close_all()`

**Source:** `terminal_tools.py:175`

Close all terminal sessions.

### `terminal_switch_backend` ✅

**Signature:** `async def terminal_switch_backend(adapter_name: str, migrate_sessions: bool)`

**Source:** `terminal_tools.py:191`

Hot-switch to a different terminal backend without restart.

### `terminal_current_backend` ✅

**Signature:** `async def terminal_current_backend()`

**Source:** `terminal_tools.py:267`

Get information about the current terminal backend.

### `terminal_list_backends` ✅

**Signature:** `async def terminal_list_backends()`

**Source:** `terminal_tools.py:275`

List all available terminal backends.

______________________________________________________________________

## Worktree

### `worktree_manage` ✅

**Signature:** `async def worktree_manage()`

**Source:** `worktree_tools.py:155`

(no docstring).

______________________________________________________________________

## Code Analysis (Tree-sitter)

### `treesitter_parse` ✅

**Signature:** `async def treesitter_parse(file_path: str, language: str | None)`

**Source:** `treesitter_tools.py:65`

Parse a source code file with caching.

### `treesitter_extract_symbols` ✅

**Signature:** `async def treesitter_extract_symbols(file_path: str, symbol_kinds: list[str] | None)`

**Source:** `treesitter_tools.py:114`

Extract symbols from a parsed file.

### `treesitter_find_usages` ✅

**Signature:** `async def treesitter_find_usages(file_path: str, symbol_name: str, search_directory: str | None)`

**Source:** `treesitter_tools.py:178`

Find usages of a symbol across files.

### `treesitter_query` ✅

**Signature:** `async def treesitter_query(file_path: str, query: str)`

**Source:** `treesitter_tools.py:272`

Run a custom tree-sitter query (S-expression format).

### `treesitter_batch_analyze` ✅

**Signature:** `async def treesitter_batch_analyze(directory: str, file_pattern: str, max_files: int)`

**Source:** `treesitter_tools.py:321`

Batch analyze multiple files in a directory.

### `treesitter_cache_stats` ✅

**Signature:** `async def treesitter_cache_stats()`

**Source:** `treesitter_tools.py:403`

Get cache statistics for the tree-sitter parser.

### `treesitter_clear_cache` ✅

**Signature:** `async def treesitter_clear_cache()`

**Source:** `treesitter_tools.py:419`

Clear the tree-sitter parse cache.

______________________________________________________________________

## Session-Buddy

### `index_code_graph` ✅

**Signature:** `async def index_code_graph(project_path: str, user_id: str | None)`

**Source:** `session_buddy_tools.py:62`

Index codebase structure for better context in Session Buddy.

### `get_function_context` ✅

**Signature:** `async def get_function_context(project_path: str, function_name: str, user_id: str | None)`

**Source:** `session_buddy_tools.py:88`

Get caller/callee context for a function for Session Buddy.

### `find_related_code` ✅

**Signature:** `async def find_related_code(project_path: str, file_path: str, user_id: str | None)`

**Source:** `session_buddy_tools.py:112`

Find code related by imports/calls for Session Buddy.

### `index_documentation` ✅

**Signature:** `async def index_documentation(project_path: str, user_id: str | None)`

**Source:** `session_buddy_tools.py:137`

Extract docstrings and index for semantic search in Session Buddy.

### `search_documentation` ✅

**Signature:** `async def search_documentation(query: str, user_id: str | None)`

**Source:** `session_buddy_tools.py:156`

Search through indexed documentation in Session Buddy.

### `send_project_message` ✅

**Signature:** `async def send_project_message(from_project: str, to_project: str, subject: str, message: str, priority: str, user_id: str | None)`

**Source:** `session_buddy_tools.py:175`

Send message between projects for Session Buddy.

### `list_project_messages` ✅

**Signature:** `async def list_project_messages(project: str, user_id: str | None)`

**Source:** `session_buddy_tools.py:211`

List messages for a project in Session Buddy.

### `mahavishnu_track_channel_presence` ✅

**Signature:** `async def mahavishnu_track_channel_presence(event_type: str, channel_type: str, channel_id: str, sender_id: str, session_scope: str, thread_id: str | None, component_name: str, workspace: str | None, platform: str | None, message_preview: str | None, message_count: int, metadata: dict[str, Any] | None, user_id: str | None)`

**Source:** `session_buddy_tools.py:263`

Track a messaging-channel presence event (start / end / heartbeat) in Session-Buddy. Renamed from `track_channel_session` (REQ-PYAI-020).

### `mahavishnu_get_channel_presence` ✅

**Signature:** `async def mahavishnu_get_channel_presence(channel_type: str | None, channel_id: str | None, sender_id: str | None, session_scope: str | None, limit: int, user_id: str | None)`

**Source:** `session_buddy_tools.py:344`

Query recent messaging-channel presence tracked in Session-Buddy. Renamed from `get_channel_sessions` (REQ-PYAI-020).

______________________________________________________________________

## OpenTelemetry Trace

### `ingest_otel_traces` ✅

**Signature:** `async def ingest_otel_traces(log_files: list[str] | None, trace_data: list[dict] | None, system_id: str)`

**Source:** `otel_tools.py:44`

Ingest OpenTelemetry traces from log files or direct trace data.

### `search_otel_traces` ✅

**Signature:** `async def search_otel_traces(query: str, system_id: str | None, limit: int, threshold: float | None)`

**Source:** `otel_tools.py:170`

Semantic search over OTel traces using vector embeddings.

### `get_otel_trace` ✅

**Signature:** `async def get_otel_trace(trace_id: str)`

**Source:** `otel_tools.py:216`

Retrieve a specific OTel trace by ID.

### `query_local_traces` ✅

**Signature:** `async def query_local_traces(task_class: str, system_id: str | None = None, start_time: str | None = None, end_time: str | None = None, limit: int = 100, dry_run: bool = False)`

**Source:** `otel_tools.py:251`

Query OTel traces for a task class over an absolute ISO8601 window.

### `otel_ingester_stats` ✅

**Signature:** `async def otel_ingester_stats()`

**Source:** `otel_tools.py:356`

Get statistics about the OTel trace ingester.

______________________________________________________________________

## Repository Messaging

### `send_repository_message` ✅

**Signature:** `async def send_repository_message(sender_repo: str, receiver_repo: str, message_type: str, content: dict[str, Any], priority: str)`

**Source:** `repository_messaging_tools.py:35`

Send a message from one repository to another.

### `broadcast_repository_message` ✅

**Signature:** `async def broadcast_repository_message(sender_repo: str, message_type: str, content: dict[str, Any], target_repos: list[str] | None, priority: str)`

**Source:** `repository_messaging_tools.py:81`

Broadcast a message to multiple repositories.

### `get_repository_messages` ✅

**Signature:** `async def get_repository_messages(receiver_repo: str, message_type: str | None, limit: int, since: str | None)`

**Source:** `repository_messaging_tools.py:127`

Get messages for a specific repository.

### `acknowledge_repository_message` ✅

**Signature:** `async def acknowledge_repository_message(message_id: str, receiver_repo: str)`

**Source:** `repository_messaging_tools.py:183`

Acknowledge receipt of a message.

### `notify_repository_changes` ✅

**Signature:** `async def notify_repository_changes(repo_path: str, changes: list[dict[str, Any]])`

**Source:** `repository_messaging_tools.py:203`

Notify other repositories about changes in a repository.

### `notify_workflow_status` ✅

**Signature:** `async def notify_workflow_status(workflow_id: str, status: str, repo_path: str, target_repos: list[str] | None)`

**Source:** `repository_messaging_tools.py:219`

Notify other repositories about workflow status changes.

### `send_quality_alert` ✅

**Signature:** `async def send_quality_alert(repo_path: str, alert_type: str, description: str, severity: str)`

**Source:** `repository_messaging_tools.py:237`

Send a quality alert to other repositories.

______________________________________________________________________

## Hybrid Search

### `hybrid_search` ✅

**Signature:** `async def hybrid_search(query: str, repository: str | None, limit: int, semantic_weight: float, lexical_weight: float, min_score: float)`

**Source:** `search_tools.py:63`

Search across documents using hybrid semantic + lexical search.

### `index_document` ✅

**Signature:** `async def index_document(doc_id: str, title: str, content: str, repository: str | None, source_type: str, metadata: dict[str, Any] | None)`

**Source:** `search_tools.py:107`

Index a document for hybrid search.

### `delete_document` ✅

**Signature:** `async def delete_document(doc_id: str)`

**Source:** `search_tools.py:157`

Delete a document from the search index.

### `search_by_repository` ✅

**Signature:** `async def search_by_repository(repository: str, query: str, limit: int)`

**Source:** `search_tools.py:190`

Search documents within a specific repository.

### `cross_repo_search` ✅

**Signature:** `async def cross_repo_search(query: str, scope: str, repo_filter: str | None, limit: int, stream_channel: bool)`

**Source:** `search_tools.py:222`

Fan-out search across Akosha + Session-Buddy and aggregate results.

______________________________________________________________________

## Capability Resolution

### `list_capabilities` ✅

**Signature:** `async def list_capabilities()`

**Source:** `capability_tools.py:210`

Ungated introspection tool: enumerate every engine + worker registration.

### `resolve_capabilities` ✅

**Signature:** `async def resolve_capabilities(requires: list[str], prompt: str, selector: str, user_id: str | None)`

**Source:** `capability_tools.py:234`

Resolve which engines/workers can satisfy each required capability.

### `plan_capability` ✅

**Signature:** `async def plan_capability(requires: list[str], prompt: str, selector: str, trace_id: str | None, user_id: str | None)`

**Source:** `capability_tools.py:286`

Plan the DAG; returns the ExecutionDAG JSON (no engine dispatch).

### `execute_capability` ✅

**Signature:** `async def execute_capability(requires: list[str], prompt: str, selector: str, trace_id: str | None, user_id: str | None)`

**Source:** `capability_tools.py:349`

Plan the DAG and return a CapabilityExecutionResult.

### `get_capability_result` ✅

**Signature:** `async def get_capability_result(trace_id: TraceId)`

**Source:** `get_capability_result_tool.py:28`

Read back persisted envelopes for a trace_id (persistence: Oneiric; the legacy standalone MCP server was retired 2026-09-20).

______________________________________________________________________

## Clone Detection & Refactor

### `clone_detect_ecosystem` ✅

**Signature:** `async def clone_detect_ecosystem(repos: list[str] | None, min_similarity: float, detect_until_dry: bool, k_empty_rounds: int, max_iterations: int)`

**Source:** `clone_tools.py:318`

Fan out clone detection across the ecosystem; returns job-id immediately.

### `clone_refactor_group` ✅

**Signature:** `async def clone_refactor_group(cluster_id: str, extraction_target: str | None)`

**Source:** `clone_tools.py:342`

Trigger cross-repo clone refactor DAG; returns job-id immediately.

### `clone_refactor_status` ✅

**Signature:** `async def clone_refactor_status(limit: int)`

**Source:** `clone_tools.py:359`

List open clone clusters with confidence tier and PR status.

### `get_verification_result` ✅

**Signature:** `async def get_verification_result(proposal_id: str)`

**Source:** `clone_tools.py:366`

Return the stored `VerificationResult` for a given `proposal_id`.

______________________________________________________________________

## Learning Pipeline

### `get_pipeline_status` ✅

**Signature:** `async def get_pipeline_status()`

**Source:** `learning_pipeline_tools.py:53`

Get current learning pipeline status including running state, cycle count, and last result.

### `list_evidence` ✅

**Signature:** `async def list_evidence(query: str, limit: int)`

**Source:** `learning_pipeline_tools.py:58`

List stored learning evidence, optionally filtered by a search query.

### `trigger_synthesis` ✅

**Signature:** `async def trigger_synthesis()`

**Source:** `learning_pipeline_tools.py:74`

Trigger a single learning pipeline cycle manually. Returns cycle result.

### `list_pending_drafts` ✅

**Signature:** `async def list_pending_drafts()`

**Source:** `learning_pipeline_tools.py:89`

List all active skill drafts in the registry.

### `get_promotion_history` ✅

**Signature:** `async def get_promotion_history(skill_id: str)`

**Source:** `learning_pipeline_tools.py:113`

Get version and promotion history for a specific skill.

______________________________________________________________________

## Self-Improvement & Approvals

### `review_and_fix` ✅

**Signature:** `async def review_and_fix(scope: str, auto_fix: bool, dry_run: bool)`

**Source:** `self_improvement_tools.py:718`

Run comprehensive review and optionally fix issues.

### `request_approval` ✅

**Signature:** `async def request_approval(approval_type: str, context: dict[str, Any])`

**Source:** `self_improvement_tools.py:732`

Request manual approval for version bump or publish.

### `respond_to_approval` ✅

**Signature:** `async def respond_to_approval(approval_id: str, approved: bool, selected_option: int | None, rejection_reason: str | None)`

**Source:** `self_improvement_tools.py:743`

Respond to a pending approval request.

### `get_pending_approvals` ✅

**Signature:** `async def get_pending_approvals()`

**Source:** `self_improvement_tools.py:758`

Get all pending approval requests.

### `self_improvement_analyze_failures` ✅

**Signature:** `async def self_improvement_analyze_failures(repo: str | None, hook: str | None, time_window_days: int)`

**Source:** `self_improvement_tools.py:763`

Query persistence for accumulated fix-failure records and surface patterns (Oneiric; the legacy standalone MCP server was retired 2026-09-20).

### `self_improvement_generate` ✅

**Signature:** `async def self_improvement_generate(fingerprint: str, pattern_description: str)`

**Source:** `self_improvement_tools.py:776`

Trigger improvement generation for a failure pattern (returns job-id immediately).

### `self_improvement_status` ✅

**Signature:** `async def self_improvement_status(limit: int)`

**Source:** `self_improvement_tools.py:787`

List recent self-improvement records with before/after failure rates.

______________________________________________________________________

## Goal Team

### `team_from_goal` ✅

**Signature:** `async def team_from_goal(goal: str, name: str | None, mode: str | None, auto_run: bool, task: str | None, user_id: str | None)`

**Source:** `goal_team_tools.py:52`

Create an agent team from a natural language goal.

### `parse_goal` ✅

**Signature:** `async def parse_goal(goal: str, user_id: str | None)`

**Source:** `goal_team_tools.py:441`

Parse a goal to see what team would be created.

### `list_team_skills` ✅

**Signature:** `async def list_team_skills()`

**Source:** `goal_team_tools.py:632`

List all available skills for goal-driven team creation.

______________________________________________________________________

## PyCharm Integration

### `pycharm_health` ✅

**Signature:** `async def pycharm_health()`

**Source:** `pycharm_tools.py:106`

Check PyCharm MCP connectivity and health status.

### `pycharm_run_diagnostics` ✅

**Signature:** `async def pycharm_run_diagnostics(file_path: str, errors_only: bool)`

**Source:** `pycharm_tools.py:151`

Run diagnostics on a file using PyCharm's code inspection.

### `pycharm_open_file` ✅

**Signature:** `async def pycharm_open_file(file_path: str, line: int | None)`

**Source:** `pycharm_tools.py:189`

Open a file in PyCharm editor, optionally at a specific line.

### `pycharm_search_in_project` ✅

**Signature:** `async def pycharm_search_in_project(pattern: str, file_pattern: str | None)`

**Source:** `pycharm_tools.py:219`

Search files in project using PyCharm's search index.

### `pycharm_replace_in_file` ✅

**Signature:** `async def pycharm_replace_in_file(file_path: str, search_text: str, replace_text: str)`

**Source:** `pycharm_tools.py:247`

Find and replace text in a file via PyCharm.

### `pycharm_reformat_file` ✅

**Signature:** `async def pycharm_reformat_file(file_path: str)`

**Source:** `pycharm_tools.py:285`

Reformat a file using PyCharm's code formatter.

### `pycharm_refactor_symbol` ✅

**Signature:** `async def pycharm_refactor_symbol(symbol_name: str, new_name: str, scope: str)`

**Source:** `pycharm_tools.py:312`

Rename/refactor a symbol across project files via PyCharm.

### `pycharm_list_problems` ✅

**Signature:** `async def pycharm_list_problems(file_path: str, severity: str | None)`

**Source:** `pycharm_tools.py:353`

List code inspections and problems for a file via PyCharm.

______________________________________________________________________

## Adapter Management

### `adapter_list` ✅

**Signature:** `async def adapter_list(domain: str | None, capabilities: list[str] | None, healthy_only: bool)`

**Source:** `adapter_registry_tools.py:38`

List all registered adapters with optional filters.

### `adapter_resolve` ✅

**Signature:** `async def adapter_resolve(task_type: str, required_capabilities: list[str], domain: str)`

**Source:** `adapter_registry_tools.py:83`

Resolve the best adapter for task requirements.

### `adapter_health` ✅

**Signature:** `async def adapter_health(adapter_name: str | None)`

**Source:** `adapter_registry_tools.py:129`

Check health of adapters.

### `adapter_enable` ✅

**Signature:** `async def adapter_enable(adapter_name: str, enabled: bool, reason: str | None)`

**Source:** `adapter_registry_tools.py:178`

Enable or disable an adapter.

### `adapter_metadata` ✅

**Signature:** `async def adapter_metadata(adapter_name: str)`

**Source:** `adapter_registry_tools.py:220`

Get metadata for a specific adapter.

### `adapter_cache_invalidate` ✅

**Signature:** `async def adapter_cache_invalidate(source: str | None)`

**Source:** `adapter_registry_tools.py:255`

Invalidate adapter registry caches.

### `adapter_discover` ✅

**Signature:** `async def adapter_discover(force_refresh: bool)`

**Source:** `adapter_registry_tools.py:294`

Discover adapters from all sources.

### `list_adapters` ✅

**Signature:** `async def list_adapters()`

**Source:** `server_core.py:1023`

List available adapters.

______________________________________________________________________

## Health & Liveness

### `get_health` ✅

**Signature:** `async def get_health()`

**Source:** `server_core.py:1073`

Get overall health status of the system.

### `get_liveness` ✅

**Signature:** `async def get_liveness()`

**Source:** `health_tools.py:393`

Get liveness status for this service.

### `get_readiness` ✅

**Signature:** `async def get_readiness()`

**Source:** `health_tools.py:413`

Get readiness status for this service.

### `health_check_service` ✅

**Signature:** `async def health_check_service(service_name: str, host: str, port: int, timeout: int, use_tls: bool)`

**Source:** `health_tools.py:120`

Check health of a specific service.

### `health_check_all` ✅

**Signature:** `async def health_check_all()`

**Source:** `health_tools.py:241`

Check health of all configured services.

### `wait_for_dependency` ✅

**Signature:** `async def wait_for_dependency(service_name: str, host: str, port: int, timeout: int, required: bool, use_tls: bool)`

**Source:** `health_tools.py:297`

Wait for a specific dependency to become healthy.

### `wait_for_all_dependencies` ✅

**Signature:** `async def wait_for_all_dependencies()`

**Source:** `health_tools.py:346`

Wait for all configured dependencies to become healthy.

### `mcp_list_tools` ✅

**Signature:** `async def mcp_list_tools()`

**Source:** `health_tools.py:155`

List all registered MCP tools with their metadata.

### `mcp_test_connection` ✅

**Signature:** `async def mcp_test_connection(service_name: str, host: str, port: int, timeout: int, use_tls: bool, health_path: str)`

**Source:** `health_tools.py:176`

Ping a specific server to verify MCP connectivity.

### `mcp_get_metrics` ✅

**Signature:** `async def mcp_get_metrics()`

**Source:** `health_tools.py:212`

Return a metrics snapshot for the running MCP server.

______________________________________________________________________

## Observability & Backup

### `get_observability_metrics` ✅

**Signature:** `async def get_observability_metrics()`

**Source:** `server_core.py:649`

Get current observability metrics from the system.

### `search_logs` ✅

**Signature:** `async def search_logs(query: str | None, level: str | None, workflow_id: str | None, repo_path: str | None, start_time: str | None, end_time: str | None, size: int)`

**Source:** `server_core.py:680`

Search logs with various filters.

### `search_workflows` ✅

**Signature:** `async def search_workflows(workflow_id: str | None, adapter: str | None, task_type: str | None, status: str | None, start_time: str | None, end_time: str | None, size: int)`

**Source:** `server_core.py:719`

Search workflows with various filters.

### `get_log_statistics` ✅

**Signature:** `async def get_log_statistics()`

**Source:** `server_core.py:776`

Get log statistics and analytics.

### `get_recovery_metrics` ✅

**Signature:** `async def get_recovery_metrics()`

**Source:** `server_core.py:790`

Get metrics about error recovery and resilience operations.

### `flush_metrics` ✅

**Signature:** `async def flush_metrics()`

**Source:** `server_core.py:1007`

Force flush all pending metrics to exporters.

### `get_active_alerts` ✅

**Signature:** `async def get_active_alerts()`

**Source:** `server_core.py:925`

Get all active (non-acknowledged) alerts.

### `acknowledge_alert` ✅

**Signature:** `async def acknowledge_alert(alert_id: str, user: str)`

**Source:** `server_core.py:953`

Acknowledge an alert.

### `trigger_test_alert` ✅

**Signature:** `async def trigger_test_alert(severity: str, title: str, description: str)`

**Source:** `server_core.py:969`

Trigger a test alert for testing purposes.

### `get_monitoring_dashboard` ✅

**Signature:** `async def get_monitoring_dashboard()`

**Source:** `server_core.py:903`

Get comprehensive monitoring dashboard data.

### `run_disaster_recovery_check` ✅

**Signature:** `async def run_disaster_recovery_check()`

**Source:** `server_core.py:876`

Run a disaster recovery check.

### `heal_workflows` ✅

**Signature:** `async def heal_workflows()`

**Source:** `server_core.py:1329`

Start a background heal pass over failed workflows and DLQ tasks. Returns
immediately with `{"status": "started", "message": str}` (a pass was
started), `{"status": "already_running", "message": str}` (a previous pass
from this tool has not finished), or `{"status": "error", "error": str}`
(the recovery manager is unavailable). The pass uses the recovery manager's
default bounds (10 workflows, 10 DLQ tasks, 300-second start deadline),
heals eligible FAILED workflows and pending dead-letter tasks, and logs its
summary when it finishes; a background failure is logged rather than
returned. Only one pass started by this tool is in flight at a time. The
deadline stops starting new heals; an attempt already in flight is allowed
to finish. A workflow heal holds a durable claim in the workflow state file
so concurrent healers skip it, and a DLQ task counts as healed only after
its state write succeeds.

**The meaning of `status` and the result shape changed, and that is why the
tool's version is `3.0.0`.** Version `2.0.0` waited for the pass and
returned the pass's counts with `status: "completed"`; that response shape
is gone. The tool now returns `started` / `already_running` / `error`, and
the pass's counts are logged (and visible through workflow/DLQ state)
rather than returned. A consumer that read the count fields must start the
pass and then inspect workflow or DLQ state.

### `create_backup` ✅

**Signature:** `async def create_backup(backup_type: str = "full")`

**Source:** `server_core.py:1017`

Create a backup of the system.

### `list_backups` ✅

**Signature:** `async def list_backups()`

**Source:** `server_core.py:827`

List all available backups.

### `restore_backup` ✅

**Signature:** `async def restore_backup(backup_id: str)`

**Source:** `server_core.py:858`

Restore from a backup.

______________________________________________________________________

## User & Auth

### `create_user` ✅

**Signature:** `async def create_user(user_id: str, roles: list[str], allowed_repos: list[str] | None, user_id_caller: str | None)`

**Source:** `server_core.py:582`

Create a new user with specified roles.

### `check_permission` ✅

**Signature:** `async def check_permission(user_id: str, repo: str, permission: str)`

**Source:** `server_core.py:617`

Check if a user has a specific permission for a repository.

______________________________________________________________________

## Tool Discovery

### `discover_tools` ✅

**Signature:** `async def discover_tools(query: str | None, capability: str | None)`

**Source:** `server_core.py:1185`

Search for available MCP tools by name or capability.

### `get_tool_versions` ✅

**Signature:** `async def get_tool_versions(tool_name: str | None)`

**Source:** `server_core.py:1157`

Get version metadata for MCP tools.

### `list_primitives_tool` ✅

**Signature:** `async def list_primitives_tool(category: str | None)`

**Source:** `primitive_tools.py:166`

List primitives (MCP tools) registered on this server.

### `show_primitive_tool` ✅

**Signature:** `async def show_primitive_tool(name: str)`

**Source:** `primitive_tools.py:183`

Show full detail (docstring + input schema) for one primitive.

______________________________________________________________________

## Webhook

### `webhook_replay_tool` ✅

**Signature:** `async def webhook_replay_tool(webhook_id: str, user_id: str | None, token: str | None)`

**Source:** `webhook_tools.py:49`

Read back a stored `WebhookIngress` for `webhook_id`.

______________________________________________________________________

______________________________________________________________________

## Event Bus & Merge Pipeline

### `get_bodai_status` ✅

**Signature:** `async def get_bodai_status(count: int, source: str | None, user_id: str | None)`

**Source:** `bodai_activity_tools.py:232`

Read the Oneiric EventBridge stream and group the envelopes by the
component that published them (Mahavishnu, Akosha, Crackerjack). An empty
bus and an unreachable bus are different states — both yield an empty
result, and `bus_reachable` tells them apart. Neither is an error.

### `merge_to_main` ✅

**Signature:** `async def merge_to_main(worktree_root: str, branch: str | None, no_cleanup: bool, base: str | None, user_id: str | None)`

**Source:** `merge_tools.py:373`

Run the trunk-based merge cycle for one worktree: ensemble review →
crackerjack gate → squash-merge → pre-push consolidation gate → cleanup.
There is **no push parameter and no way to skip a check**: the identity
the auth gate reads is caller-supplied, so the permission documents the
capability rather than authorising it, and a parameter any caller could
flip would not be a mitigation. The push stage is unreachable from this
tool and reports itself as `skipped` on every path; the review, the
quality gate and the consolidation gate always run. Pushing stays on the
operator-authorised path — the CLI
(`python -m mahavishnu.core.merge_to_main`), which the operator runs
from a terminal. The SessionEnd hook stopped pushing on 2026-11-30: it
merges onto the local `main` and stops.

______________________________________________________________________
