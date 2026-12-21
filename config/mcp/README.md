# MCP server registry and profiles

`config/mcp/servers.yaml` is the checked-in, authoritative registry of MCP
servers the Mahavishnu/Bodai fleet knows about. `config/mcp/profiles.yaml`
groups those servers into task-shaped profiles.

**The registry is authoritative.** Hand-maintained server tables elsewhere
(`mcp-ctl.sh`, `mcp-supervisor.sh`, repo `.mcp.json`, installed plists) are
views derived from this registry, not independent sources of truth. Add or
change a server here first; a server that is not in `servers.yaml` is not
part of the fleet.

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
      MAHAVISHNU_TOOL_PROFILE: full
    headers: {}                 # optional HTTP headers for http servers
    harnesses: []               # optional allow-list; empty means all harnesses
```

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
writing any harness config.

## Loader and commands

`mahavishnu/mcp/registry.py:load_registry()` loads and validates both files
and emits one structured INFO log line (`registry.loaded`, with `servers`
and `profiles` counts).

Read-only operator commands:

```text
mahavishnu mcp list                  # URL, transport, profiles, harness state
mahavishnu mcp profile list          # available profiles
mahavishnu mcp profile show web-dev  # members of one profile
mahavishnu mcp status                # per-server health probe with latency
```

`mahavishnu mcp status` also keeps the legacy local-server status block for
the `mahavishnu` MCP server lifecycle (`start`/`stop`/`restart`/`health`).
