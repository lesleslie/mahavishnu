# CLI Reference

> **Note**: Refreshed on 2026-10-30 after the standalone MCP server component was retired (2026-09-20). Runtime references (ports, CLI flags, config blocks) now describe the current Oneiric-backed substrate.

Quick reference for Mahavishnu CLI commands. Every command listed below is
verified against `mahavishnu/_main_cli.py` — the CLI entry point registered in
`pyproject.toml` as `mahavishnu = "mahavishnu._main_cli:app"` — and the
per-subsystem CLI source under `mahavishnu/` and `mahavishnu/cli/`.

## Top-level discovery

```bash
mahavishnu --help                # List top-level groups
mahavishnu list-agents           # Discover registered agents
mahavishnu list-skills           # Discover registered skills
mahavishnu list-mcp-servers      # Discover registered MCP servers
mahavishnu validate              # Validate configuration
mahavishnu sync-from-global      # Sync local config from global
mahavishnu rollback              # Rollback specific subsystems
mahavishnu health                # Service health probe
mahavishnu version               # Version information
mahavishnu shell                 # Interactive admin shell (IPython)
mahavishnu dashboard             # Read-only ecosystem TUI dashboard
mahavishnu generate-claude-token <user_id>   # Mint a Claude Code token
mahavishnu generate-codex-token <user_id>    # Mint a Codex token
```

## Repository Management

```bash
mahavishnu list-repos                          # List all repositories
mahavishnu list-repos --tag backend            # Filter by tag
mahavishnu list-repos --role orchestrator      # Filter by role
mahavishnu list-roles                          # Show all available roles
mahavishnu show-role tool                      # Details about a role
mahavishnu list-nicknames                      # All repository nicknames
```

## Adapter Management

```bash
mahavishnu adapter list                                # List registered adapters
mahavishnu adapter list --domain orchestration        # Filter by domain
mahavishnu adapter list --healthy                      # Only healthy adapters
mahavishnu adapter resolve <task_type> --cap <cap...>  # Resolve best adapter
mahavishnu adapter resolve <task_type> --domain orchestration --cap text_generation
mahavishnu adapter health                              # Check all adapter health
mahavishnu adapter health <name>                       # Check one adapter
```

## MCP Server

```bash
mahavishnu mcp start    # Start MCP server (foreground)
mahavishnu mcp stop     # Stop server (not implemented; use Ctrl+C)
mahavishnu mcp restart  # Restart server (not implemented)
mahavishnu mcp status   # Check status / configuration + registry health/Pax state
mahavishnu mcp health   # Health probe
```

Registry and Pax profile commands:

```bash
mahavishnu mcp list                  # Registry servers with profile membership, tool profile, and Pax state
mahavishnu mcp list --tools          # Also probe live tools/list count per http server
mahavishnu mcp profile list          # Available named profiles
mahavishnu mcp profile show web-dev  # Member servers of one profile
mahavishnu mcp use web-dev           # Write profile into Pax project config (.pax/mcp_servers.json)
mahavishnu mcp use web-dev --dry-run # Print entry-level diff; write nothing
mahavishnu mcp use web-dev --scope user   # Opt-in: pydantic-ai-pax/mcp.json
mahavishnu mcp sync                  # Re-apply the recorded active profile idempotently
mahavishnu mcp launcher --view ctl   # Registry-derived launcher row per launchd server
mahavishnu mcp launcher --view supervisor  # service:port:priority:tool_profile rows
mahavishnu mcp launcher --view env  # service:KEY=VALUE for all launcher envs
mahavishnu mcp launcher --view env --server <name>  # Print one server's env entries
```

`mahavishnu mcp use` and `mahavishnu mcp sync` write Pax's MCP config only
(`--client pax` is the default and the only accepted client; `--scope`
defaults to `project`). Managed entries are the names in
`config/mcp/servers.yaml`; unowned entries are preserved, every real write
backs up the existing target to `<file>.bak`, and the active profile is
recorded in `STATE_DIR/mcp/pax_profiles.json`. Re-run `/mcp trust accept` in
Pax after a write if Pax reports the config's digest trust changed. See
`config/mcp/README.md` for schema, ownership, and target details.

## Pool Management

```bash
mahavishnu pool spawn --type mahavishnu --name local --min 2 --max 5
mahavishnu pool spawn -t mahavishnu -n comms --worker-type terminal-claude
mahavishnu pool spawn --type session-buddy --name delegated --min 1 --max 3
mahavishnu pool list
mahavishnu pool execute <pool_id> --prompt "Write code" --timeout 300
mahavishnu pool route --prompt "Write code" --selector least_loaded
mahavishnu pool route --prompt "Write code" --selector capability_score --timeout 600
mahavishnu pool scale <pool_id> --target 10
mahavishnu pool health
mahavishnu pool close <pool_id>
mahavishnu pool close-all
```

Available `--type` values: `mahavishnu`, `session-buddy`, `runpod`,
`runpod-public`, `eval` — the canonical hyphen forms registered in
`mahavishnu/pools/_registry.py` and validated against
`list_pool_types()`. The legacy underscore forms (e.g. `session_buddy`,
`runpod_public`) are normalized by `canonicalize_pool_type()` and also
accepted.
Available `--selector` values: `capability_score`, `random`,
`least_loaded`, `round_robin`.
Available `--worker-type` values: `terminal-claude`, `terminal-pax`,
`shepherd` (the default) —
the pool-capable set derived from the worker registry. The registry's
`terminal-crow` row is an ACP worker the factory builds, but the pool
layer routes the shell rows and `shepherd`, so it is not pool-capable.

## Model Evaluation

```bash
mahavishnu eval run-suite --suite docs/eval/dogfood-v0.jsonl
mahavishnu eval run-suite --suite cases.jsonl --model mahavishnu.mock
mahavishnu eval run-suite --suite cases.jsonl --budget 2.50 --scorers mahavishnu.contains
mahavishnu eval list-runs --limit 10
mahavishnu eval show-run <run_id>
```

`--model` names a model **backend** from the eval registry, not a model id:
`mahavishnu.mock` is the built-in one (it echoes the prompt back and
needs no credential). `--scorers` takes a comma-separated list of scorer
names — `mahavishnu.exact_match` and `mahavishnu.contains` ship with
Mahavishnu.

Each run persists to the SQLite run store and writes a Markdown report
next to it. `--budget` caps the run's cost in USD; it can only *lower*
the operator's configured cap, never raise it.

The MCP surface is the same thing for an agent: `eval_register_dataset`,
`eval_run_suite`, and `eval_get_run`. Those tools are registered only
when `eval.enabled` is true in the settings.

See [docs/eval/DOGFOOD.md](eval/DOGFOOD.md) for the golden set and the
operating procedure.

## Demo

Opinionated one-shot demos that exercise a single substrate or a
cross-substrate composition. Each demo prints precondition failures
clearly and exits non-zero if the substrate isn't reachable from your
shell. Use `--keep` to leave the pool/runner alive for follow-up
inspection; otherwise the demo tears down on success. Every demo produces
a workflow id: engine demos and compositions run through the workflow
lane (`app.execute_workflow_parallel` / `app.execute_workflow_sequence`),
and pool-lane demos mint `wf_<hex>_pool_dispatch` and record it under
`pool-dispatch/v1/{workflow_id}/`.

### Engine and adapter demos (single substrate)

```bash
mahavishnu demo tmux                              # terminal adapter: tmux
mahavishnu demo prefect    --repos <path>...      # workflow engine: prefect (via PrefectAdapter)
mahavishnu demo agno       --repos <path>...      # workflow engine: agno (workflow lane)
mahavishnu demo llamaindex --repos <path>...      # workflow engine: llamaindex (workflow lane)
mahavishnu demo pydantic_ai --repos <path>...     # workflow engine: pydantic_ai (workflow lane)
mahavishnu demo crow       --cmd <shell-cmd>      # terminal adapter: crow
mahavishnu demo hatchet    --repos <path>...      # workflow engine: hatchet (workflow lane)
```

### Terminal worker demos (one-shot CLI harness)

```bash
mahavishnu demo terminal-pax    --prompt "Reply with exactly: DISPATCH-OK"
mahavishnu demo terminal-claude --prompt "Reply with exactly: DISPATCH-OK"  # transitional alias
```

`terminal-pax` drives a real one-shot pool dispatch on the `terminal-pax`
worker and asserts the answer through the worker's result contract
(`metadata.result_contract`, `final_text`). It skips cleanly
(`Precondition failure(s):`, exit 1) when Pax is missing, its profile is
not provisioned, it is unauthenticated, or it is usage-limited.
`terminal-claude` is the transitional alias on the `terminal-claude`
worker row. Both are excluded from the default `demo all` sweep (see
below).

### Pool demos (single substrate, PR #2)

```bash
mahavishnu demo pool-mahavishnu    --min 1 --max 2 --prompt "..."
mahavishnu demo pool-session-buddy --url http://localhost:8678/mcp --prompt "..."
mahavishnu demo pool-runpod        --endpoint-id <id> --prompt "..."
mahavishnu demo pool-runpod-public --endpoint-id <id> --prompt "..."
```

### Workflow demos (cross-substrate compositions, PR #3)

```bash
# Operator E2E: pool + worker + terminal adapter triple, stage-narrated trace
mahavishnu demo workflow-pool-worker-terminal --adapter tmux --prompt "..."

# CI smoke: two pools in sequence (source -> target), compact step output
mahavishnu demo workflow-multi-pool-handoff --source-pool session-buddy --target-pool mahavishnu

# Doc reference: same task run through two terminal adapters back-to-back, side-by-side
mahavishnu demo workflow-terminal-adapter-swap --adapter-a tmux --adapter-b mock

# Composition: Prefect engine leg -> terminal-pax worker leg, one workflow id + span tree
mahavishnu demo workflow-engine-and-worker --engine-adapter prefect --worker-type terminal-pax
```

### Sweeping every demo

`mahavishnu demo all` runs every non-nightly demo above and prints a
verdict matrix. Each demo runs in its own subprocess, so one demo's crash,
timeout, or orphaned subprocess cannot take the sweep down with it. The
two terminal harness demos (`terminal-pax`, `terminal-claude`) launch a
real CLI session (~115 s for the harness leg alone), so they are
**nightly/CI** demos: the default sweep skips them. Run them with
`--include-nightly` or an explicit `--only`.

```bash
# Run everything and print the verdict matrix
mahavishnu demo all

# Only some demos (repeatable), skipping others
mahavishnu demo all --only prefect --only llamaindex --skip pool-runpod

# Include the nightly terminal harness demos
mahavishnu demo all --include-nightly

# Override each demo's own --timeout budget, and emit JSON
mahavishnu demo all --timeout 300 --json
```

Verdicts distinguish the two failure modes that matter:

| Verdict | Meaning |
|---|---|
| `PASS` | The demo reached its success path. |
| `STUB` | The demo is a documented stub (not implemented). |
| `PRECONDITION` | A substrate was missing — start the server, enable the flag, export the credential. **Not a demo bug.** |
| `TIMEOUT` | The demo's own `--timeout` budget expired. |
| `ERROR` | The demo itself is broken (a traceback, a failed status, or an all-repos-failed result). |
| `PARTIAL` | Some repos succeeded and some failed. |

The exit code is `0` when every demo passed (or was a stub) and `1`
otherwise. Per-demo logs land in the `--log-dir` (a temp directory by
default). The default directory is created with mode `0700` and each
log with `0600` — demo output can carry prompt text and tool payloads,
so it is readable only by the user who ran the sweep.

The workflow demos are designed to fail fast when a substrate is
unreachable — see `mahavishnu demo <name> --help` for the full flag
set and `docs/cookbook/workflows.md` for worked examples
of multi-substrate recipes. The broader pool/worker/terminal
subsystem reference is in `docs/pools/POOL_REFERENCE.md`.

## Bifrost Gateway

`mahavishnu bifrost` manages the local Bifrost LLM gateway (port 8471) and
points client harnesses at it. Replaces the retired `scripts/bifrost*` tools.

### Lifecycle

- `mahavishnu bifrost install` — install the launchd plist
- `mahavishnu bifrost start` — start via launchd; repoint harnesses once ready
- `mahavishnu bifrost stop` — restore harness endpoints, then stop
- `mahavishnu bifrost restart` — restart, keeping client routing intact
- `mahavishnu bifrost rebootstrap` — re-seed config from the repo template, then restart
- `mahavishnu bifrost status` — service state, port binding, harness routing

### Client routing

- `mahavishnu bifrost cc-url {bifrost|direct|status}` — Claude Code
- `mahavishnu bifrost qwen-url {bifrost|direct|status}` — Qwen Code
- `mahavishnu bifrost policy` — bind addresses and per-harness credential state
- `mahavishnu bifrost credential-source` — where the virtual key is read from

Both toggles send the virtual key in the header Bifrost expects: Claude Code via
`ANTHROPIC_CUSTOM_HEADERS` (`x-bf-vk: …`), Qwen Code via
`model.generationConfig.customHeaders`. Supply the key with
`$BIFROST_VIRTUAL_KEY` or `--virtual-key-file` — never `--virtual-key`, which
would expose it via `ps` and shell history.

### Verification

- `mahavishnu bifrost verify-gate` — confirm Qwen Code actually routes
  through Bifrost

The gate runs the `qwen` CLI once — directly, not through a registry worker; the
`terminal-qwen` row was retired by the row review of 2026-12-15 — and waits for
a matching row in Bifrost's structured request log
(`~/.config/bifrost/logs.db`). A row qualifies
only when `virtual_key_name` is `bodai-pi-pool`, `status` is `success`, and
the model is `qwen3-8b-q4_k_m` — the sole model the `llama-server` provider
serves, so concurrent Claude Code traffic can never satisfy it.

### Complexity router

- `mahavishnu bifrost complexity-report [--hours N] [--json] [--fail-on-hazard] [--db PATH]` — price the complexity router over a window

Reports how many requests were classified, how many reused a stored session
tier rather than paying for a decision-model call, what that cost in tokens,
and how the routing engine's `session-affinity` binding changed the outcome:
the rule's intent carried out, the tier's instruction overruled, or the
classification paid for and not acted on. Reads `~/.config/bifrost/logs.db`
read-only. `--fail-on-hazard` exits 1 when the session binding overruled a
tier, so it can be used as a monitor. See
`docs/plans/.archive/2026-11-07-bifrost-complexity-accounting.md`.

Exit codes: `0` pass, `1` fail, `2` precondition unmet, `3` log store missing.

## Workers

```bash
mahavishnu workers spawn --type terminal-claude --count 3
mahavishnu workers spawn -t shepherd -n 2
mahavishnu workers execute --prompt "Implement a REST API"
mahavishnu workers execute -p "Review this patch" -t terminal-claude -T 600
mahavishnu workers list-types
mahavishnu workers list-types --ready           # Routable types only
mahavishnu workers list-types --ready --explain
mahavishnu workers list-types --all --probe     # Force live probe
```

`--type` choices: `terminal-claude`, `terminal-crow`, `terminal-pax`,
`shepherd` — the rows in `mahavishnu/workers/registry.py`. The worker factory
builds `terminal-claude` and `terminal-pax` (shell), `shepherd` (isolated) and
`terminal-crow` (ACP, `mahavishnu/workers/acp_backend.py`); `terminal-crow` has
no shell command, so it is driven over the Agent Client Protocol.

## Workflow & Sweep

```bash
mahavishnu sweep --tag python --adapter prefect
mahavishnu workflow sweep --tag <tag> --adapter <adapter>            # Canonical
mahavishnu workflow quality-check --tag <tag> [--repo <nickname>...]
mahavishnu workflow heal [--max-workflows N] [--max-dlq-tasks N] [--max-seconds S]  # Heal failed workflows + drain pending DLQ tasks
mahavishnu workflow dlq-requeue <task-id> [--reset-retries|--keep-retries] [--force]  # Requeue an exhausted or stuck DLQ task
mahavishnu workflow fix --pool <id> --issue <id> [--desc <text>] [--file <path>...]
mahavishnu workflow review [--scope critical|security|performance|quality|all]
                            [--fix] [--dry-run]
mahavishnu workflow prefect-list-deployments [--flow <name>] [--tag <t>...] [--limit N] [--offset N]
mahavishnu workflow prefect-get-deployment <deployment_id>
mahavishnu workflow prefect-list-flow-runs [--deployment <id>] [--state <s>...] [--limit N] [--offset N]
mahavishnu workflow prefect-cancel-flow-run <flow_run_id>
mahavishnu workflow prefect-list-work-pools
mahavishnu workflow prefect-clear-schedule <deployment_id>
```

`mahavishnu workflow heal` prints its structured result as JSON on stdout and
the human summary on stderr, so stdout can be parsed by other tools.
`--max-seconds` is a start deadline: once it passes no new task is started,
but an attempt already in flight is allowed to finish.
`mahavishnu workflow dlq-requeue <task-id>` is the operator escape for an
`EXHAUSTED` dead-letter task (or a `RETRYING` claim whose healer died): it
moves the task back to `PENDING` with `next_retry_at` set to now, clears the
retry counter by default, and refuses a live in-flight claim unless `--force`
(or the claim's stale lease) frees it. It prints JSON and exits non-zero when
the task cannot be requeued.

## Routing System

```bash
mahavishnu routing stats [--repo <nickname>] [--limit N]   # Show routing statistics
mahavishnu routing reset <repo> [--confirm]                # Reset routing stats for one repo
```

## Quality

```bash
mahavishnu quality check [<path>] [--verbose]      # Run quality checks on a path
mahavishnu quality check .                          # Check current directory
mahavishnu quality fix <path> [--auto]              # Fix quality issues (--auto runs ruff fix + format)
mahavishnu quality gate-drift [--repo <path>] [--json]  # Report tracked files the merge gate's formatters would rewrite (exit 1 = drift, 2 = scan problem)
```

## Content Ingestion

```bash
mahavishnu ingest url <url> [--chunk-size 1000] [--chunk-overlap 200]
                           [--output ingested] [--provider <p>]
mahavishnu ingest file <path> [--chunk-size N] [--chunk-overlap N] [--provider <p>]
mahavishnu ingest batch <urls.txt> [--parallel N] [--provider <p>]
                           [--baseline-mean F] [--baseline-variance F]
mahavishnu ingest stats [--provider <p>]
```

`--provider` is a deprecated hint accepted for backward compatibility
and ignored. Embeddings resolve through the fleet oneiric embedding
configuration (`settings/embeddings.yaml`): `text-embedding-3-large` at
1024 dimensions when `MAHAVISHNU_EMBEDDINGS_OPENAI_API_KEY` is set;
without a credential the non-fleet probe legs are disabled and the
deterministic mock fallback runs at 1024 dimensions.

`ingest batch` scores every document it ingests and reports the
distribution of those scores. With `--baseline-mean`, it also reports
whether that distribution has drifted from the baseline.

## Coordination

Cross-repo issues, todos, plans, and dependencies live in the `coordination:`
block of `settings/ecosystem.yaml` (a gitignored, operator-local file — copy
`settings/ecosystem.yaml.example` to create it). There is **no MCP tool
surface** for this capability — the `coord_*` MCP module was deleted on
2026-11-12 — so the CLI is the only way in.

```bash
# Issues
mahavishnu coord list-issues [--status <s>] [--priority <p>] [--repo <r>] [--assignee <user>]
mahavishnu coord show-issue <id>
mahavishnu coord create-issue --title <t> --description <d> --repos <a,b> \
    [--priority <p>] [--severity <s>] [--assignee <user>] [--target <iso>]
mahavishnu coord update-issue <id> [--status <s>] [--priority <p>]
mahavishnu coord close-issue <id>

# Todos
mahavishnu coord list-todos [--status <s>] [--repo <r>] [--assignee <user>]
mahavishnu coord show-todo <id>
mahavishnu coord create-todo --task <t> --description <d> --repo <r> --estimate <hours> \
    [--priority <p>] [--assignee <user>]
mahavishnu coord complete-todo <id>

# Plans, deps, status
mahavishnu coord list-plans [--status <s>] [--repo <r>]
mahavishnu coord list-deps [--consumer <c>] [--provider <p>]
mahavishnu coord check-deps [--consumer <c>]
mahavishnu coord status <repo>
mahavishnu coord blocking <repo>
mahavishnu coord ecosystem-status
mahavishnu coord roadmap [--status <s>]
```

## Plan Index

The plan index reads the tracked plan corpus. `execution` reads the
**advisory ranking** — the same ranking the tracked
`docs/plans/EXECUTION_INDEX.md` carries and the same ranking the
`mahavishnu_plan_execution` MCP tool returns.

```bash
# The store-backed index
mahavishnu plan list [--status <s>] [--topic <t>] [--limit <n>]
mahavishnu plan show <plan_id>
mahavishnu plan search <query> [--limit <n>]
mahavishnu plan vitals

# The advisory ranking
mahavishnu plan execution [--limit <n>] [--bundle <id>] [--needs <text>] \
    [--status <s>] [--json | --markdown]

# The operator escape hatch
mahavishnu plan purge <plan_id>
```

`plan execution` is advisory: it dispatches nothing. It says what to do
next, what blocks it, and what capability the work needs. `--json` emits
the same payload the MCP tool returns. The corpus root is resolved with
`MAHAVISHNU_PROJECT_ROOT` when set, then from the checkout the package
was installed from, and only then from the working directory — the same
resolution the MCP tool uses, so the terminal and the agent read the
same corpus.

`plan purge` is an operator escape hatch for explicit MCP-record
deletion. **It is a placeholder**: it prints "not yet implemented" and
exits 2, until the broader decommission story ships. It is listed here
because it is a registered subcommand, not because it works.

## Repositories (data layer)

```bash
mahavishnu repo list-tasks
mahavishnu repo show-task <id>
mahavishnu repo list-runs
mahavishnu repo list-events
mahavishnu repo create-event [--type <t>] [--payload <json>]
mahavishnu repo diff <nickname>              # Show repo diff
mahavishnu repo pr-create <nickname>         # Create a PR
```

## Monitoring

```bash
mahavishnu monitor get-dashboard [--config <path>] [--output <file>]
mahavishnu monitor get-alerts   [--config <path>] [--output <file>]
mahavishnu monitor acknowledge-alert <alert_id> [--user <user>] [--config <path>]
mahavishnu monitor trigger-test-alert [--severity low|medium|high|critical]
                                     [--title <t>] [--desc <d>] [--config <path>]
mahavishnu monitor watch                  # Live Textual monitor (requires `tui` extra)
```

## Metrics

```bash
mahavishnu metrics collect [--create-issues] [--min-coverage 80.0]
                          [--store-metrics] [--output text|json]
mahavishnu metrics report  [--format text|json|markdown] [--output <file>]
mahavishnu metrics status  [--repo <name>] [--role <role>]
mahavishnu metrics history [--limit N]
mahavishnu metrics dashboard [--output <html>] [--open]
mahavishnu metrics verify-endpoints [--inventory <yml>]
                                [--write-verified-file <yml>]
                                [--output text|json] [--timeout 2.0]
                                [--service <name>...]
mahavishnu metrics engines [--source auto|postgres|prometheus] [--dsn <url>]
                          [--metrics-url <url>] [--days N] [--output table|json]
mahavishnu metrics bodai [--scope 24h|7d|all] [--component mahavishnu|akosha|crackerjack]
                        [--queue-path <p>] [--state-path <p>] [--queue-cap 100]
mahavishnu metrics verification [--since 24h|7d|30m|all]
                               [--output table|json]
mahavishnu metrics dispatch [--since 24h|7d|30m|all]
                           [--output table|json]
```

## Ecosystem

```bash
mahavishnu ecosystem validate
mahavishnu ecosystem list [--category <c>] [--status enabled|disabled]
mahavishnu ecosystem generate-claude-config [--output <path>] [--dry-run]
mahavishnu ecosystem audit [<server_name>]
mahavishnu ecosystem update-audit <server_name> <field> <value> [--notes <n>]
mahavishnu ecosystem urls <server_name>
mahavishnu ecosystem repo-urls <repo_name>
mahavishnu ecosystem list-lsp [--language <lang>] [--enabled true|false]
mahavishnu ecosystem lsp-info [<server_name>]
mahavishnu ecosystem ports [--type MCP|LSP|WebSocket] [--status enabled|disabled]
mahavishnu ecosystem status [--json]
mahavishnu ecosystem capabilities [--json] [--capability <name>]
```

## Backup

```bash
mahavishnu backup create   [--type full|incremental]
mahavishnu backup list
mahavishnu backup restore  <backup_id>
mahavishnu backup info     <backup_id>
mahavishnu backup check
mahavishnu backup procedures
```

## Production Readiness

```bash
mahavishnu production check     [--detailed]
mahavishnu production test      [--detailed]
mahavishnu production benchmark [--detailed]
mahavishnu production suite     [--detailed]
```

## Worktree Management

```bash
mahavishnu worktree create <repo_nickname> <branch> [--name <name>] [--create-branch]
mahavishnu worktree remove <repo_nickname> <worktree_path> [--force] [--force-reason <text>]
mahavishnu worktree list [--repo <repo_nickname>]
mahavishnu worktree prune <repo_nickname>
mahavishnu worktree prune-merged [--repo <nickname>] [--ttl-days N]
                              [--include-dirty --force-reason <text>]
                              [--dry-run] [--json]
mahavishnu worktree list-sessions [--state active|abandoned|all]
                                [--older-than-days N] [--registry-path <path>] [--json]
mahavishnu worktree prune-abandoned [--older-than-days N] [--dry-run]
                                 [--registry-path <path>] [--json]
mahavishnu worktree scan [--repo ALL|<path>] [--format text|json]
                       [--age-threshold-days <a>,<c>]
mahavishnu worktree safety-status <repo_nickname> <worktree_path>
mahavishnu worktree provider-health
```

### Per-session worktree isolation (multi-Claude-session safety)

When multiple Claude Code sessions run concurrently in the same repo, each session can use its own worktree via `MAHAVISHNU_AUTO_WORKTREE=1` (see [Configuration Reference](CONFIGURATION.md#per-session-worktree-isolation)). The CLI commands below manage the registry that maps session_ids to worktrees.

```bash
# Inspect which sessions are using which worktrees
mahavishnu worktree list-sessions
mahavishnu worktree list-sessions --state abandoned
mahavishnu worktree list-sessions --state all --older-than-days 7

# Preview cleanup of abandoned entries
mahavishnu worktree prune-abandoned --older-than-days 7 --dry-run

# Remove abandoned registry entries older than 7 days
# (the git worktrees themselves stay on disk; remove explicitly with
#  `mahavishnu worktree remove <repo_nickname> <path>`)
mahavishnu worktree prune-abandoned --older-than-days 7

# Override the registry file location (default: XDG state dir)
mahavishnu worktree list-sessions --registry-path /tmp/registry.json
```

The registry never auto-removes worktrees — manual cleanup is the only path to disk reclamation. Use `list-sessions` regularly to monitor growth; run `prune-abandoned` periodically to drop stale entries.

## Terminal Sessions

```bash
mahavishnu terminal launch "<command>" [--count N] [--columns 120] [--rows 40]
mahavishnu terminal list
mahavishnu terminal send <session_id> "<command>"
mahavishnu terminal capture <session_id> [--lines 100]
mahavishnu terminal close <session_id|all>
```

## Indexing

```bash
mahavishnu index repo [<path>]
mahavishnu index status
mahavishnu index install-hooks
mahavishnu index uninstall-hooks
```

## Docs

```bash
mahavishnu docs audit
```

## Events

```bash
mahavishnu events validate [--schema <path>] [--events <file>]
mahavishnu events export   [--output <file>] [--format json]
```

## SOPs

```bash
mahavishnu sop list   [--tag <t>] [--category <c>]
mahavishnu sop show   <name>
mahavishnu sop propose --name <n> [--body <md>] [--tag <t>...]
```

## Patterns (scaffold sub-tool)

```bash
mahavishnu scaffold patterns list   [--tag <t>] [--category <c>]
mahavishnu scaffold patterns show   <name>
mahavishnu scaffold patterns validate
mahavishnu scaffold patterns search [--query <q>]
mahavishnu scaffold                 # Scaffold a project from a pattern
mahavishnu scaffold validate        # Validate scaffold artifacts
```

## Pre-commit

```bash
mahavishnu precommit lock
mahavishnu precommit verify
mahavishnu precommit check-post-hoc
```

## Rollback

```bash
mahavishnu rollback bodai-crow          # Roll back the bodai-crow subsystem
mahavishnu rollback distilled-workflow  # Roll back the distilled-workflow lane
```

## Team

```bash
mahavishnu team create --name <name> [--role <r>] [--skill <s>...]
mahavishnu team parse <file>
mahavishnu team skills <name>
mahavishnu team list
mahavishnu team learning [--limit N]
mahavishnu team recommend [--goal <g>]
mahavishnu team flags <name>
```

## Settle

```bash
mahavishnu settle status [--run-ref <ref>]
mahavishnu settle start  --run-ref <ref> --bindings <json>
```

## A2A Client

```bash
mahavishnu a2a agents                                      # List a2a.agents registry entries
mahavishnu a2a send pax "explain this change"              # Send a task to a registered A2A agent
mahavishnu a2a send pax "follow up" --context-id <ctx-id>  # Continue an A2A context
mahavishnu a2a send pax "slow task" --timeout 60           # Override the request timeout (seconds)
```

Agents come from `a2a.agents` in `settings/mahavishnu.yaml`; each entry carries
`name`, `url`, `description`, and an optional `api_key_env` naming the env var
that holds its bearer token. The shipped entry `pax` points at the Penny-Pax A2A
sidecar (`http://127.0.0.1:8695`).

## Testing & Quality

```bash
pytest
pytest --cov=mahavishnu --cov-report=html
crackerjack run
```

## Notes

- Subcommands and flags shown above were verified against the source tree
  under `mahavishnu/` (and `mahavishnu/cli/`) on the date of this doc
  revision.
- The bare top-level command **`mahavishnu websocket start --port <port>`**
  shown in earlier revisions of this doc is **not a real command**. The
  WebSocket server is started as part of `mahavishnu mcp start` and
  inspected via the MCP server status commands. There is no `monitor pools` / `monitor workflows` command either — the `monitor` sub-app only
  exposes `get-dashboard`, `get-alerts`, `acknowledge-alert`,
  `trigger-test-alert`, and `watch`.
- The bare top-level command **`mahavishnu routing recalculate`,
  `routing set-budget`, `routing set-strategy`, `routing list-budgets`,
  `routing delete-budget`** shown in earlier revisions of this doc are
  **not real commands**. The `routing` sub-app only exposes `stats` and
  `reset`.
- The `quality evaluate --content-id <id>` command shown in earlier
  revisions is **not real**. Quality has `check` and `fix` only.
