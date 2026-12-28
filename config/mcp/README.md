# MCP server registry and profiles

`config/mcp/servers.yaml` is the checked-in, authoritative registry of MCP
servers the Mahavishnu/Bodai fleet knows about. `config/mcp/profiles.yaml`
groups those servers into task-shaped profiles.

**The registry is authoritative.** Hand-maintained server tables elsewhere
(`mcp-ctl.sh`, `mcp-supervisor.sh`, repo `.mcp.json`, installed plists) are
views derived from this registry, not independent sources of truth. The
launchd tooling itself lives in `scripts/mcp-launchd/`; `install.sh` there
copies it to `~/.local/state/mcp/scripts/mcp-launchd/` and symlinks
`~/.local/bin/mcp-ctl` and `~/.local/bin/mcp-supervisor` to that runtime copy. Add or
change a server here first; a server that is not in `servers.yaml` is not
part of the fleet. Every launchd-managed server carries `launcher:` metadata
(including launchd-only servers such as `opera-cloud` and `porkbun-dns`), so the
launcher and supervisor rows come from one place.

A working `.mcp.json` at the repo root is machine-local and gitignored
(ports and extra servers vary per developer/harness). Copy
`.mcp.json.sample` — the five Bodai core servers — to `.mcp.json` and add
anything else you need locally. Never commit it.

## `servers.yaml` schema

```yaml
servers:
  - name: mahavishnu            # unique; used as the config-entry name so the
                                 # mcp__<server>__<tool> namespace is preserved
    transport: http             # "http" or "stdio"
    url: http://localhost:8680/mcp   # required for transport: http
    enabled_by_default: true    # optional, default true
    health:                     # optional (http only)
      url: http://localhost:8680/health
      expect_status: 200        # optional; omit to accept any HTTP < 500
    env:                        # optional environment (tool profile, secrets)
      MAHAVISHNU_TOOL_PROFILE: standard
    headers: {}                 # optional HTTP headers for http servers
    harnesses: []               # optional allow-list; empty means all harnesses
    launcher:                   # optional launchd launcher metadata (http only)
      module: mahavishnu        # required; Python module the plist launches
      priority: 2               # optional, 1..3 (default 3)
      process_type: Standard    # optional, Background or Standard (default Background)
      service: my-service       # optional launcher service key (default: name)
      checkout: my-checkout     # optional checkout directory name
```

`launcher` is accepted only on `http` servers whose `url` carries an explicit
port; its `module` (and `service`, when set) must be non-empty, and unknown
keys are rejected. `launcher_service` resolves to `service` or the server
`name`, and `launcher_port` to the port parsed from `url`.

The `*_TOOL_PROFILE` env value is the server's tool profile. The four Bodai
servers that set it (`mahavishnu`, `session-buddy`, `crackerjack`, `akosha`)
ship at `standard`; set a value back to `full` here to widen that server's
tool surface.

For `transport: stdio` the entry carries `command` (the executable) plus
optional `args`, `env`, and `headers` instead of `url`. Example:

```yaml
  - name: crow
    transport: stdio
    command: crow-mcp
```

Every `url` (server URL and any `health.url`) must be an absolute http/https
URL. Server names must be unique. Unknown keys are rejected so that typos do
not silently drop configuration.

`health` describes the probe `mahavishnu mcp status` runs. For http servers
the default probe is a GET of the server `url`; set `health.url` to probe a
dedicated `/health` endpoint and `expect_status` to require an exact status
code. For stdio servers reachability means the `command` resolves on `PATH`.

## `profiles.yaml` schema

```yaml
profiles:
  bodai-full:
    description: All five Bodai servers.
    servers:
      - mahavishnu
      - session-buddy
      - crackerjack
      - akosha
      - oneiric
```

Each profile has an optional `description` and a non-empty `servers` list.
Every member must resolve to a server entry in `servers.yaml`; a missing
member is a load-time validation error and the CLI exits non-zero without
writing any MCP config.

## Loader and commands

`mahavishnu/mcp/registry.py:load_registry()` loads and validates both files
and emits one structured INFO log line (`registry.loaded`, with `servers`
and `profiles` counts).

```text
mahavishnu mcp list                  # URL, transport, profiles, tool profile, Pax state
mahavishnu mcp list --tools          # also probe live tools/list count per http server
mahavishnu mcp profile list          # available profiles
mahavishnu mcp profile show web-dev  # members of one profile
mahavishnu mcp status                # per-server health probe with latency, tool profile, Pax state
mahavishnu mcp use web-dev           # write web-dev into Pax project config
mahavishnu mcp use web-dev --scope user
mahavishnu mcp use web-dev --dry-run # print entry-level diff, write nothing
mahavishnu mcp sync                  # re-apply the active profile idempotently
mahavishnu mcp launcher --view ctl   # service:module:port:priority:process_type:checkout
mahavishnu mcp launcher --view supervisor  # service:port:priority:tool_profile
mahavishnu mcp launcher --view env  # service:KEY=VALUE for all launcher envs
mahavishnu mcp launcher --view env --server mahavishnu  # KEY=VALUE for one server
```

`mcp list` prints the `TOOL_PROFILE` column (`-` when no `*_TOOL_PROFILE` env
entry); with `--tools` it adds a `TOOLS` column before `PAX`. Live counts are
probed concurrently over streamable HTTP via MCP `initialize` + `tools/list`;
stdio servers, unreachable servers, and errors show `-`, and failures log
`mcp.tools.probe_failed`.

`mcp launcher` emits registry-derived rows for the launchd tooling:
`--view ctl` renders `service:module:port:priority:process_type:checkout`
(empty checkout when unset), `--view supervisor` renders
`service:port:priority:tool_profile` (`-` when unset), and `--view env`
prints `service:KEY=VALUE` for every launcher service with env; adding
`--server` (a registry server name or `launcher_service`) prints just that
server's `KEY=VALUE` lines. An unknown `--server` name exits non-zero.

`mahavishnu mcp status` also keeps the legacy local-server status block for
the `mahavishnu` MCP server lifecycle (`start`/`stop`/`restart`/`health`), and
its probe log (`mcp.status.probe`) carries the server's `tool_profile`.

## Pax-only config writing

`mahavishnu mcp use` and `mahavishnu mcp sync` target **Pydantic AI Pax only**:
`--client` defaults to `pax` and any other client name is rejected non-zero.
No other harness config is read or written, and MCPM is not used.

- **Targets.** Project scope (default) writes
  `<repo>/.pax/mcp_servers.json` in Pax's native `{"servers": {...}}` shape.
  User scope is opt-in (`--scope user`) and writes
  `$XDG_CONFIG_HOME/pydantic-ai-pax/mcp.json`, or
  `~/.config/pydantic-ai-pax/mcp.json` when `XDG_CONFIG_HOME` is unset. The
  legacy `.clai` location is never written. Only the chosen target is
  managed: if `<repo>/.mcp.json` also exists and names registry servers, the
  command warns because Pax loads both files.
- **Ownership.** Managed entry names are the names in `servers.yaml`. Switching
  profiles removes previously managed members that are not in the new profile;
  unowned entries (for example `runpod` or site-specific servers) are
  preserved untouched. Transport fields come from the registry: http entries
  keep their `url` verbatim and never copy registry `env` (Pax's HTTPServer
  forbids `env`); stdio entries carry `command`, optional `args`/`env`, and
  existing Pax-only options (`description`, `timeout`, `defer_loading`, stdio
  `cwd`) are preserved on owned entries.
- **Schema and validation.** The target and serialized output are validated
  before any write. Entries use `extra="forbid"`, server names must match
  `^[A-Za-z][A-Za-z0-9-]{0,63}$`, and a missing target is treated as an empty
  config. Symlinked targets or `.pax`/`.clai` parents are rejected.
- **State.** The active profile is recorded in
  `STATE_DIR/mcp/pax_profiles.json`, keyed by resolved target path with
  `profile`, `managed_servers`, and `target`. `mahavishnu mcp sync` reads it
  and errors clearly when no profile is active for the target.
- **Backups and dry runs.** Every real write backs the existing file up to
  `<file>.bak` first and writes atomically; an unchanged config is not
  rewritten. `--dry-run` prints the entry-level diff (added/updated/removed
  fields) and writes no config, backup, or state file.
- **Trust.** Writing a Pax config changes its digest, so Pax may ask you to
  re-trust it; run `/mcp trust accept` in Pax after a write. The writer never
  modifies `trusted_projects` or trust hashes in the user config.
- **Observability.** Each real write logs `mcp.config.written` (`client`,
  `profile`, `servers_added`, `servers_removed`) and increments the
  `mcp_config_writes_total` Prometheus counter. Dry runs, no-op runs, and
  errors do not increment it.

Pax config detection (`mahavishnu mcp list`/`status`) reads only:
`~/.config/pydantic-ai-pax/mcp.json` (`servers`),
`<repo>/.pax/mcp_servers.json` (`servers`), and `<repo>/.mcp.json`
(`mcpServers`).
