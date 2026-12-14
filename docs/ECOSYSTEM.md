# Mahavishnu Ecosystem Management Guide

## Overview

The `ecosystem.yaml` file is the **single source of truth** for your entire development ecosystem. It tracks:

- **37 git repositories** with roles, tags, and audit timestamps
- **16 role definitions** for repository classification

> **Note:** Earlier drafts of `ecosystem.yaml` separated `mcp_servers`, `agents`, `workflows`, `skills`, and `tools` into dedicated sections. The current schema has collapsed those into the unified `repos:` section — every component is a repo entry with a `role:` field. See [Role Taxonomy](#role-taxonomy) for what each role covers.

Configuration and documentation treat `settings/ecosystem.yaml` as the single
canonical manifest. The legacy `settings/repos.yaml` was retired on 2026-11-22.

> **Note:** `settings/ecosystem.yaml` is **gitignored** — it is a local,
> operator-maintained file, not a committed manifest. The tracked template is
> `settings/ecosystem.yaml.example`; copy it to `settings/ecosystem.yaml` and
> edit your local copy. `settings/mahavishnu.yaml` *is* tracked and is the
> committed configuration.

This guide is manually maintained. Run `mahavishnu docs audit` after catalog
updates to confirm the counts below still match `settings/ecosystem.yaml`.

## Quick Start

```bash
# Validate all configurations
mahavishnu ecosystem validate

# List all enabled MCP servers
mahavishnu ecosystem list

# Generate ~/.claude.json from ecosystem.yaml
mahavishnu ecosystem generate-claude-config

# Show audit info for a specific server
mahavishnu ecosystem audit mahavishnu

# Update audit timestamp
mahavishnu ecosystem update-audit crackerjack last_validated "2026-01-29" --notes "Tested all quality checks"
```

## Architecture

### File Structure

```
mahavishnu/
├── settings/
│   ├── mahavishnu.yaml       # Runtime configuration (Oneiric)
│   └── ecosystem.yaml         # ⭐ ECOSYSTEM CATALOG (this file)
├── core/
│   ├── ecosystem.py          # Config loader and manager
│   └── ...
└── cli/
    └── ecosystem_cli.py       # CLI commands
```

### Relationship to the retired repos.yaml

`settings/repos.yaml` was a second copy of this same catalogue under a name
that also existed in another repository. It was retired on 2026-11-22: the
`repos` section in `ecosystem.yaml` holds every repository, with the enhanced
audit tracking, and nothing reads a second manifest.

For day-to-day Bodai work:

- use `ecosystem.yaml` for repo and operator inventory entries
- use `ecosystem.yaml` for docs and examples
- there is no second manifest to keep in step

### Canonical surfaces

These are the preferred operator-facing surfaces for the overlap cleanup:

- `ecosystem_status` for ecosystem health and capability summaries
- `health_check_all` and `mcp_test_connection` for dependency probes
- `code_index.index_repo` for repo structure indexing
- `treesitter_tools` for structural parsing and symbol inspection
- `search_tools.hybrid_search` for retrieval across indexed documents
- Session-Buddy messaging tools for session and channel coordination

Session-Buddy code-intel helpers such as `index_code_graph`,
`find_related_code`, `index_documentation`, and `search_documentation` are
retained as compatibility shims and should not be the default choice for new
work.

**Before** (the older catalog shape):

- name, path, role, tags, description, mcp

**After** (ecosystem.yaml):

- All of the above **PLUS**
- `audit.last_reviewed` - When the repo was last reviewed
- `audit.last_cleaned` - When the repo was last cleaned up
- `audit.notes` - Freeform notes about the repo's status

## Adding New MCP Servers

### 1. Add to ecosystem.yaml

Edit `settings/ecosystem.yaml` and add a new entry to the `mcp_servers` section:

```yaml
mcp_servers:
  - name: "my-server"
    type: "http"              # or "stdio"
    port: 3040                # Required for http, null for stdio
    path: "~/Projects/my-project"
    package: "my_project"
    category: "tool"          # See role taxonomy below
    function: "Brief description"
    command: ".venv/bin/python -m my_package.mcp.server --host 127.0.0.1 --port {port}"
    description: "Full description of what this server does"
    health_check: "http://127.0.0.1:{port}/health"  # For http servers only
    status: "enabled"         # or "disabled"
    tags: ["tool", "api", "integration"]
    dependencies: []
    maintainer: "les"
    audit:
      last_validated: "2026-01-29"
      last_tested: "2026-01-29"
      notes: "Initial setup"
```

### 2. Field Descriptions

| Field | Required | Description |
|-------|----------|-------------|
| `name` | ✅ | Unique identifier for the server (used in ~/.claude.json) |
| `type` | ✅ | "http" or "stdio" |
| `port` | Conditional | Port number (required for http, must be null for stdio) |
| `path` | ✅ | Where the code/binary lives |
| `package` | | Python package name (null for binaries/external tools) |
| `category` | ✅ | Matches role taxonomy (see below) |
| `function` | ✅ | Short description of what it does |
| `command` | ✅ | Command to start the server (use `{port}` for http servers) |
| `description` | ✅ | Detailed description |
| `health_check` | | HTTP endpoint for health checks (http only) |
| `status` | ✅ | "enabled" or "disabled" |
| `tags` | | List of tags for filtering/grouping |
| `dependencies` | | List of server names this server depends on |
| `maintainer` | | "les" (internal) or "external" (third-party) |
| `repo_url` | | Source code repository URL (GitHub, GitLab, etc.) |
| `homepage_url` | | Project homepage URL |
| `docs_url` | | Documentation URL |
| `urls` | | Additional categorized URLs (e.g., issues, examples, api) |
| `audit` | | Audit tracking (see below) |

### 3. Port Allocation

Follow these guidelines:

**Infrastructure (8676-8682)**:

- 8676: crackerjack (inspector)
- 8678: session-buddy (manager)
- 8680: mahavishnu (orchestrator)
- 8681: oneiric (resolver)
- 8682: akosha (aggregator)

**Tools & Integrations (3032-3039)**:

- 3032: excalidraw (visualizer)
- 3034: raindropio (tool)
- 3038: unifi (tool)
- 3039: mailgun (tool)

**STDIO servers**: No port needed (managed by Claude Code)

## Updating Audit Timestamps

### Manual Updates

```bash
# Update audit info for a server
mahavishnu ecosystem update-audit mahavishnu last_tested "2026-01-29" \
  --notes "Verified all workflow adapters working"
```

### Audit Fields

| Field | Usage |
|-------|-------|
| `last_validated` | Configuration is correct and valid |
| `last_tested` | Server was tested and working |
| `last_reviewed` | Code was reviewed for updates/relevance |
| `last_cleaned` | Directory was cleaned up (old files removed) |

### Automated Audit Tracking

The ecosystem.yaml file is backed up to GitLab:

- **Repo**: `git@gitlab.com:lesleslie/dot-claude.git`
- **Path**: `~/.claude`
- **Schedule**: Daily (automatic)

This ensures all audit information is preserved.

## Role Taxonomy

Categories for MCP servers and repositories:

| Role | Description | Capabilities |
|------|-------------|-------------|
| `orchestrator` | Coordinates workflows and manages cross-repository operations | sweep, schedule, monitor, route, coordinate |
| `resolver` | Resolves components, dependencies, and lifecycle management | resolve, activate, swap, explain, watch |
| `manager` | Manages state, sessions, and knowledge across the ecosystem | capture, search, restore, track, analyze |
| `inspector` | Validates code quality and enforces development standards | test, lint, scan, report, validate |
| `builder` | Builds applications and web interfaces | render, route, authenticate, build |
| `aggregator` | Aggregates data and analytics across distributed systems | aggregate, search, detect, correlate, graph |
| `app` | End-user applications with graphical interfaces | interface, automate, serve-users, integrate |
| `asset` | UI libraries, component collections, and style guides | style, theme, componentize, design |
| `foundation` | Foundational utilities, libraries, and shared code | share, standardize, abstract, build-upon |
| `visualizer` | Creates visual diagrams and documentation | draw, render, visualize, document |
| `extension` | Extends framework capabilities with pluggable modules | extend, filter, enhance, plug-in |
| `tool` | Specialized tools and integrations via MCP protocol | connect, expose, integrate |
| `worker` | Executes tasks and workflows under orchestrator direction | execute, report, retry, timeout, capture |
| `seer` | Semantic search and knowledge aggregation | aggregate, search, detect, correlate, graph |
| `curator` | Durable operational state and recovery coordination | capture, restore, track, persist, recover |

## Canonical Catalogs

Authoritative source-of-truth files for ecosystem sub-catalogs. Counts are
current as of the last regeneration; for live counts run `mahavishnu pool health`
or `mahavishnu ecosystem list`.

| Catalog | Authoritative source | Count |
|---------|---------------------|-------|
| Bodai repositories | [`BODAI_REPO_REGISTRY.md`](../BODAI_REPO_REGISTRY.md) | 31 active (sources: `settings/ecosystem.yaml` + `settings/registry_metadata.yaml`; private repos are withheld) |
| MCP tools (registered) | [`mcp/MCP_TOOLS_REFERENCE.md`](mcp/MCP_TOOLS_REFERENCE.md) and [`mcp/MCP_TOOLS_SPECIFICATION.md`](mcp/MCP_TOOLS_SPECIFICATION.md) | 180 (152 decorated + 27 inline core + `discover_tools`) |
| MCP tool profiles | [`mahavishnu/mcp/tools/profiles.py`](../mahavishnu/mcp/tools/profiles.py) | 41 profile-gated groups |
| Claude Code agents | `.claude/agents/*.md` (active; `.archive/` excluded) | 58 active |
| Claude Code skills | `.claude/skills/<name>/SKILL.md` | 28 active |
| Claude Code workflows | `.claude/skills/*/SKILL.md` (the ones carrying a `risk:` field) | 19 active |
| Claude Code slash commands | (none — the directory was retired on 2026-11-28) | 0 active |

When counts change, update this table alongside the canonical source — do not
maintain separate per-document counts that can drift.

## Repository Management

### Adding a New Repository

1. Create the repository
2. Add it to `ecosystem.yaml` in the appropriate role section
3. Include audit timestamps

### Repository Audit Fields

```yaml
repos:
  - name: "my-repo"
    package: "my_repo"
    path: "~/Projects/my-repo"
    role: "tool"
    tags: ["python", "api", "integration"]
    description: "My awesome repository"
    mcp: null  # or "native" if it has an MCP server
    audit:
      last_reviewed: "2026-01-29"
      last_cleaned: "2026-01-28"
      notes: "Initial setup, actively developing"
```

## CLI Commands Reference

### `ecosystem validate`

Validate all MCP server configurations:

```bash
mahavishnu ecosystem validate
```

Checks for:

- Port conflicts
- Missing paths
- Missing packages
- Dependency issues
- Health check configuration

### `ecosystem list`

List MCP servers with filtering:

```bash
# List all enabled servers
mahavishnu ecosystem list

# List only visualizers
mahavishnu ecosystem list --category visualizer

# List only disabled servers
mahavishnu ecosystem list --status disabled
```

### `ecosystem generate-claude-config`

Generate or update ~/.claude.json:

```bash
# Dry run (print to console)
mahavishnu ecosystem generate-claude-config --dry-run

# Actually write to ~/.claude.json
mahavishnu ecosystem generate-claude-config

# Specify different output path
mahavishnu ecosystem generate-claude-config --output ~/test-claude.json
```

### `ecosystem audit`

Show audit information:

```bash
# Show all servers
mahavishnu ecosystem audit

# Show specific server
mahavishnu ecosystem audit crackerjack
```

### `ecosystem update-audit`

Update audit timestamps:

```bash
mahavishnu ecosystem update-audit <server_name> <field> <timestamp> [--notes <notes>]

# Examples
mahavishnu ecosystem update-audit crackerjack last_validated "2026-01-29"
mahavishnu ecosystem update-audit oneiric last_tested "2026-01-29" --notes "Fixed import path"
```

### `ecosystem urls`

Show all URLs for an MCP server:

```bash
mahavishnu ecosystem urls <server_name>

# Example
mahavishnu ecosystem urls mahavishnu
```

Output includes:

- 📦 Repository URL
- 🏠 Homepage URL
- 📚 Documentation URL
- 📎 Additional URLs (issues, examples, api, etc.)

### `ecosystem repo-urls`

Show all URLs for a repository:

```bash
mahavishnu ecosystem repo-urls <repo_name>

# Example
mahavishnu ecosystem repo-urls mahavishnu
```

Output format is identical to `ecosystem urls` but for repositories.

## Best Practices

### 1. Keep ecosystem.yaml as Single Source of Truth

- **DO** add MCP servers to ecosystem.yaml first
- **DO** use `mahavishnu ecosystem generate-claude-config` to update ~/.claude.json
- **DON'T** manually edit ~/.claude.json MCP server configurations

### 2. Audit Regularly

```bash
# Weekly: Validate all configurations
mahavishnu ecosystem validate

# Monthly: Review all repos and servers
mahavishnu ecosystem audit

# Quarterly: Clean up directories
mahavishnu ecosystem cleanup
```

### 3. Document Changes

When adding or updating servers:

1. Update `last_validated` timestamp
2. Add meaningful notes in `audit.notes`
3. Include dependencies if applicable
4. Set correct category and tags

### 4. Port Allocation

- Use 8676-8682 for infrastructure/orchestration
- Use 3032-3039 for tools and integrations
- Document port conflicts in notes
- Keep stdio servers together (no ports)

### 5. Dependency Management

- List all dependencies in the `dependencies` field
- Mahavishnu will use this for dependency-ordered startup
- Validate dependencies before committing

## The retired repos.yaml

`settings/repos.yaml` was a legacy compatibility input. It was retired on
2026-11-22, and the differences below are the reason it existed:

| repos.yaml | ecosystem.yaml |
|------------|----------------|
| Basic metadata | Enhanced metadata + audit tracking |
| No timestamps | Full audit history |
| Separate file | Integrated with ecosystem catalog |

**Migration status**:

1. ✅ All repos are now in ecosystem.yaml
2. ✅ Tools read from ecosystem.yaml (`repos_path` defaults to `settings/ecosystem.yaml`)
3. ✅ `repos.yaml` was deprecated, then removed along with its fallback path
4. ✅ `repos.yaml` was deleted, along with the writer that could recreate it

## Troubleshooting

### Validation Errors

**Port conflict**:

```
❌ my-orchestrator: Port 8680 conflicts with: mahavishnu
```

**Solution**: Change port in ecosystem.yaml

**Missing path**:

```
❌ my-server: Path does not exist: ~/Projects/missing
```

**Solution**: Verify path or update path in ecosystem.yaml

**Missing package**:

```
❌ my-server: Package 'my_package' not installed
```

**Solution**: Install the package or fix package name

### Generation Issues

If `generate-claude-config` fails:

1. Check file permissions on ~/.claude.json
2. Validate ecosystem.yaml first: `mahavishnu ecosystem validate`
3. Check JSON syntax in existing ~/.claude.json

## Related Documentation

- **CLAUDE.md**: Project-specific instructions
- **README.md**: General project documentation
- **docs/architecture/**: Architecture Decision Records
- **settings/mahavishnu.yaml**: Runtime configuration
- **settings/ecosystem.yaml**: Canonical repository manifest

## Getting Help

```bash
# Show help for ecosystem commands
mahavishnu ecosystem --help

# Show help for specific command
mahavishnu ecosystem validate --help

# Check ecosystem configuration status
mahavishnu ecosystem status
```
