---
name: configure-oneiric
description: Use when configuring Oneiric applications or setting up layered configuration. Use when user asks to configure Oneiric, set up environment variables, or understand configuration precedence. Use for config validation and troubleshooting.
---

# Configure Oneiric

## Overview

## Available MCP Servers

| Server | Port | Context Mode | Relevant Tools | Default Timeout |
|--------|------|-------------|---------------|----------------|
| oneiric | 8681 | grep | mcp\_\_oneiric\_\_oneiric_list_adapters, mcp\_\_oneiric\_\_oneiric_get_adapter, mcp\_\_oneiric\_\_oneiric_store_adapter | 30s |

Oneiric uses a **4-layer configuration system** with deterministic precedence. This skill guides you through setting up, validating, and troubleshooting Oneiric configuration.

**Core principle:** Configuration flows from defaults → committed → local → environment, with each layer overriding the previous.

## When to Use

**Use when:**

- Setting up Oneiric for the first time
- Configuring adapters, services, tasks, events, or workflows
- Troubleshooting configuration issues
- Understanding why a config value isn't applied
- Setting environment-specific overrides

**Don't use when:**

- Resolving components (use `resolve-components`)

## Configuration Layers

**4-Layer Precedence (Low to High):**

| Layer | Location | Purpose | Precedence |
|-------|----------|---------|------------|
| **1. Defaults** | Pydantic model defaults | Base values | Lowest (1) |
| **2. Committed** | `settings/{project_name}.yaml` (committed) | Project defaults | Low (2) |
| **3. Local** | `settings/local.yaml` (gitignored) and `~/.config/{project_name}/local.yaml` | Local development | High (3) |
| **4. Environment** | `{PROJECT}_{SECTION}__{FIELD}` | Deployment-specific | Highest (4) |

**Key principle:** Higher layers override lower layers. Environment variables always win.

## Quick Reference

```bash
# 1. Read the merged settings from Python (there is no `oneiric config` command)
python -c "from oneiric.core.config import load_settings; import json; print(json.dumps(load_settings().model_dump(), indent=2, default=str))"

# 2. Validate a config file by loading it
python -c "from oneiric.core.config import load_settings; load_settings(path='settings/oneiric.yaml')"

# 3. Explain a resolver decision (key positional, --domain optional)
oneiric explain database --domain adapters
```

## Implementation

### Step 1: Understand Configuration Structure

**Oneiric domains correspond to configuration sections:**

```yaml
# oneiric.yaml
adapters:
  database:
    host: localhost
    port: 5432

services:
  api:
    enabled: true
    port: 8080

tasks:
  cleanup:
    schedule: "0 2 * * *"

events:
  user_created:
    priority: 10

workflows:
  onboarding:
    timeout: 3600
```

**Domain structure:**

- `adapters` - External system integrations
- `services` - Long-running services
- `tasks` - Scheduled jobs
- `events` - Event definitions
- `workflows` - DAG workflows
- `actions` - Action definitions

### Step 2: Create Base Configuration

**Create manually** (`settings/{project_name}.yaml`):

```yaml
# settings/oneiric.yaml
adapters:
  database:
    url: "postgresql://localhost:5432/mydb"
    pool_size: 10
    timeout: 30

  logging:
    level: INFO
    format: json

services:
  api:
    host: "0.0.0.0"
    port: 8080
    workers: 4

tasks:
  cleanup:
    enabled: true
    schedule: "0 2 * * *"
```

### Step 3: Add Local Overrides

**Create local overrides (gitignored):**

```yaml
# local.yaml
adapters:
  database:
    url: "postgresql://localhost:5432/devdb"
    pool_size: 5  # Smaller pool for dev

  logging:
    level: DEBUG  # Verbose logging locally

services:
  api:
    port: 8000  # Different port for local dev
    reload: true  # Auto-reload on code changes
```

**Local file location:**

- Project settings: `settings/local.yaml`
- XDG user config: `~/.config/{project_name}/config.yaml`
- XDG user local: `~/.config/{project_name}/local.yaml`

### Step 4: Set Environment Variables

**Environment variable format:**

```bash
# Format: ONEIRIC_{DOMAIN}__{FIELD}
# Example: adapters.database.url → ONEIRIC_ADAPTERS__DATABASE__URL

export ONEIRIC_ADAPTERS__DATABASE__URL="postgresql://prod-db:5432/app"
export ONEIRIC_ADAPTERS__LOGGING__LEVEL="WARNING"
export ONEIRIC_SERVICES__API__PORT="9000"
```

**Naming rules:**

- Prefix: `ONEIRIC_`
- Domain: Uppercase domain name (`ADAPTERS`, `SERVICES`, `TASKS`)
- Double underscore: `__` between domain and subdomain
- Field: Uppercase field name
- Nested: Use `__` for each level (e.g., `ADAPTERS__DATABASE__POOL_SIZE`)

**Via MCP:**

```python
import os
os.environ["ONEIRIC_ADAPTERS__DATABASE__URL"] = "postgresql://..."

# Config automatically reloads
from oneiric.core.config import OneiricSettings
settings = OneiricSettings.load()  # Uses env var
```

### Step 5: Validate Configuration

**Check configuration validity** (there is no `oneiric config validate`; load the file):

```bash
python -c "from oneiric.core.config import load_settings; load_settings(path='settings/oneiric.yaml')"
```

**Validation checks:**

- ✅ YAML syntax is valid
- ✅ Required fields present
- ✅ Field types match Pydantic models
- ✅ URLs are well-formed
- ✅ Numeric values in valid ranges
- ✅ Enum values are valid

### Step 6: Debug Configuration Issues

**View effective configuration (all layers merged):**

```bash
python -c "from oneiric.core.config import load_settings; import json; print(json.dumps(load_settings().model_dump(), indent=2, default=str))"
```

**Understand why a resolver picked a component:**

```bash
oneiric explain database --domain adapters
```

**Output:**

```
Field: adapters.database.url
Value: "postgresql://prod-db:5432/app"
Source: environment (layer 4)
Overrides:
  - Committed config (layer 2): "postgresql://localhost:5432/mydb"
  - Local config (layer 3): "postgresql://localhost:5432/devdb"
```

**Common issues:**

| Symptom | Cause | Fix |
|---------|-------|-----|
| Value not applied | Lower layer overridden | Check env vars or local.yaml |
| Type error | String instead of int | Fix YAML type (port: 8000 not "8000") |
| Field not found | Typo in field name | Check spelling against schema |
| Required field missing | Not set in any layer | Add to oneiric.yaml |

## Configuration Patterns

### Development Environment

```yaml
# oneiric.yaml (committed)
adapters:
  database:
    pool_size: 10
  logging:
    format: json

# local.yaml (gitignored)
adapters:
  database:
    url: "postgresql://localhost/dev"
  logging:
    level: DEBUG
```

### Production Environment

```bash
# No local.yaml in production
# Use environment variables for secrets
export ONEIRIC_ADAPTERS__DATABASE__URL=$DATABASE_URL
export ONEIRIC_ADAPTERS__REDIS__URL=$REDIS_URL
export ONEIRIC_LOGGING__LEVEL="INFO"
```

### Testing Environment

```bash
# Override via environment
export ONEIRIC_ADAPTERS__DATABASE__URL="sqlite:///test.db"
export ONEIRIC_LOGGING__LEVEL="WARNING"
```

## Common Mistakes

| Mistake | Symptom | Fix |
|---------|---------|-----|
| **Wrong env var format** | Environment variable ignored | Use `ONEIRIC_{DOMAIN}__{FIELD}` format |
| **String instead of int** | Type validation error | Don't quote numbers in YAML |
| **Committing local.yaml** | Production uses dev config | Add `local.yaml` to `.gitignore` |
| **Not using effective config** | Confusing which value applies | Read the merged settings from Python to see which value applies |
| **Assuming reload is instant** | Config changes not applied | Oneiric builds its settings source chain at construction — restart the process to pick up a change |

## Example Workflows

**New Project Setup:**

```bash
# 1. Create and customize the project config
vim settings/oneiric.yaml

# 3. Create local overrides
cat > local.yaml <<EOF
adapters:
  logging:
    level: DEBUG
EOF

# 4. Validate by loading it
python -c "from oneiric.core.config import load_settings; load_settings(path='settings/oneiric.yaml')"

# 5. Add to .gitignore
echo "local.yaml" >> .gitignore
```

**Debugging Config:**

```bash
# User: "Why is database pool_size 5 instead of 10?"

# 1. Check the merged config
python -c "from oneiric.core.config import load_settings; import json; print(json.dumps(load_settings().model_dump(), indent=2, default=str))" | grep pool_size

# Output shows:
# Layer 2 (committed): pool_size: 10
# Layer 3 (local): pool_size: 5  ← Override found here
```

**Production Deployment:**

```bash
# 1. No local.yaml in production
rm local.yaml

# 2. Set production env vars
export ONEIRIC_ADAPTERS__DATABASE__URL=$DATABASE_URL
export ONEIRIC_ADAPTERS__REDIS__URL=$REDIS_URL
export ONEIRIC_LOGGING__LEVEL="INFO"

# 3. Validate by loading it
python -c "from oneiric.core.config import load_settings; load_settings(path='settings/oneiric.yaml')"

# 4. Start application
python -m myapp
```

## Related Skills

- **REQUIRED:** `resolve-components` - Understanding component resolution

## Related Documentation

- [Oneiric README](https://github.com/lesleslie/oneiric) - Complete configuration guide
- Config Module (`oneiric/core/config.py`) - Pydantic models and validation
- ADR 0003: pydantic-settings migration (`docs/adr/0003-pydantic-settings-migration.md`) - Configuration architecture decisions
