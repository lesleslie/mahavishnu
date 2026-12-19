# Worker Classification Policy

**Purpose:** Decide whether a new integration should be a terminal worker, a gateway worker, or stay external.

## Rules

Use a **terminal worker** when the integration:

- can be launched as a CLI
- produces parseable stdout/stderr
- can be terminated cleanly by Mahavishnu
- is useful as an execution surface rather than a product runtime

Use a **gateway worker** when the integration:

- is primarily an HTTP/RPC service
- is already exposed through a long-running endpoint
- should not be spawned as a local terminal process

Keep an integration **external reference only** when the integration:

- is the user-facing assistant or runtime itself
- is a product boundary, not an execution backend
- would duplicate Mahavishnu's orchestration role if embedded directly

## Target worker roster

The fleet keeps three worker surfaces. They are different execution models,
not three interchangeable coding harnesses:

| Worker | Surface | Strongest for | Current status |
|---|---|---|---|
| `terminal-pax` | One-shot Pax CLI with repository context, MCP and policy plugins, and an explicit model | General coding, multi-step reasoning, model-selected work | Opt-in; active pilot; replaces `terminal-claude` once the merge-review pilot agrees |
| `terminal-shepherd` | Python syscall jail; bodyless task or allowlisted shell command | Isolated execution, the pool default, untrusted or repeatable jobs | Pool default |
| `terminal-crow` | `crow-cli` ACP agent over HTTP-ACP, no shell command | Autonomous multi-step structured work through the ACP protocol | Repaired 2026-12-16; not pool-capable |

`terminal-claude` is a transition row only. It remains the default for the
merge-review comparison until Pax has run beside it for a fixed number of
merges and the verdicts agree. After that it leaves the registry and its
1,105 `claude_tui` durable records are re-tagged.

### Terminal workers

- `terminal-pax` — the fleet's only general coding-agent harness.
- `terminal-crow` — crow-cli ACP agent, reached over HTTP-ACP with no shell
  command. It is not pool-capable; direct Python integration is deferred.
- `terminal-claude` — transition-only comparison row; retire after the
  Pax-beside-Claude merge-review pilot agrees.

### Isolated workers

- `terminal-shepherd` (the pool default) — an isolated syscall-jail executor, not a
  coding harness.

### External references

- Hermes

## Add New Integrations

Before adding a new worker type, check:

1. Is there a real CLI or service surface?
2. Does Mahavishnu need to own execution, or just coordinate it?
3. Would the integration become a duplicate assistant/runtime if embedded?
4. Can the worker complete deterministically enough for registry-driven orchestration?

If the answer to #3 is yes, keep it external.
