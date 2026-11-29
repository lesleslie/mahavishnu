# Mahavishnu Docs

This directory contains current documentation, active plans, historical reviews, and archived implementation material for Mahavishnu.

Start here when reviewing or implementing work. Do not assume a root-level document is current just because it is easy to find; this repository has older phase reports and completion summaries that are being progressively archived.

## Current Entry Points

### Plans And Specs

- [Plan Index](./plans/PLAN_INDEX.md) - canonical map for active, historical, and superseded plans
- [Plans README](./plans/README.md) - plan directory orientation

### Architecture And Decisions

- [Architecture](./architecture/ARCHITECTURE.md)
- [Deployment Architecture](./DEPLOYMENT_ARCHITECTURE.md)
- [MCP Server Architecture](./mcp/MCP_SERVER_ARCHITECTURE.md)
- [ADR Directory](./adr/)
- [Specs](./specs/)

### Operator Docs

- [Getting Started](./GETTING_STARTED.md)
- [Quick Start](./QUICK_START.md)
- [MCP Tools Reference](./mcp/MCP_TOOLS_REFERENCE.md)
- [MCP Quick Reference](./mcp/MCP_QUICKREF.md)
- [Production Readiness](./PRODUCTION_READINESS.md)
- [Runbooks](./runbooks/)
- [Incident Response](./incident-response/INCIDENT_RESPONSE_RUNBOOK.md)
- [Disaster Recovery](./incident-response/DISASTER_RECOVERY_RUNBOOK.md)
- [Pool Architecture](./pools/POOL_ARCHITECTURE.md)
- [Pool Reference](./pools/POOL_REFERENCE.md)
- [WebSocket Deployment](./websocket/WEBSOCKET_DEPLOYMENT.md)
- [WebSocket API](./websocket/WEBSOCKET_API_REFERENCE.md)

### Development And Integration

- [Worktree Management](./worktree/WORKTREE_MANAGEMENT.md)
- [Terminal Management](./TERMINAL_MANAGEMENT.md)
- [Content Ingestion Guide](./ingestion/CONTENT_INGESTION_GUIDE.md)
- [Integration Guide](./integration/INTEGRATION_GUIDE.md)
- [Integrations](./integrations/)
- [Testing Strategy](./testing/TEST_COVERAGE_QUICK_START.md)
- [Testing Docs](./testing/)

### Observability

- [Telemetry Index](./integrations/observability/TELEMETRY.md)
- [OTLP Architecture](./integrations/observability/OTLP_ARCHITECTURE.md)
- [OTLP Troubleshooting](./integrations/observability/OTLP_TROUBLESHOOTING.md)
- [Native OTEL Architecture](./integrations/observability/NATIVE_OTEL_ARCHITECTURE.md)
- [OTel Ingester Implementation](./integrations/observability/OTEL_INGESTER_IMPLEMENTATION.md)
- [Grafana Dashboards](./grafana/)

## Historical And Non-Authoritative Material

- Archive (per [docs/decisions/2026-10-15-archive-dir-canonical.md](decisions/2026-10-15-archive-dir-canonical.md)) - historical plans, completion reports, old analyses, and superseded guides (untracked; see Maintenance Rules below)
- [Reviews](./reviews/) - review inputs and audits; useful evidence, not automatically current authority
- [Analysis](./analysis/) - investigation and analysis docs; verify against current plans/code before implementing
- [Reports](./reports/) - generated or curated reports used for planning and review

Archive material can be useful for provenance, but current implementation work should start from [Plan Index](./plans/PLAN_INDEX.md).

## Cleanup Status

Current docs cleanup is tracked in:

- [Ecosystem Docs Inventory](./reports/ecosystem-docs-inventory.md)
- [Ecosystem Docs Audit](./reports/ecosystem-docs-audit.md)
- [Ecosystem Docs Cleanup Candidates](./reports/ecosystem-docs-cleanup-candidates.md)
- [Mahavishnu Root Docs Cleanup Candidates](./reports/mahavishnu-root-docs-cleanup-candidates.md)

Run the read-only audits with:

```bash
python scripts/audit_ecosystem_docs.py --output text
python scripts/audit_ecosystem_docs.py --output markdown --include-files --write docs/reports/ecosystem-docs-cleanup-candidates.md
python scripts/standardize_ecosystem_docs_structure.py
```

Current cleanup state:

- `docs/.archive/` (untracked) holds historical markdown moved out of the active paths. `docs/archive/` never existed in this repo — the defensive gitignore for it is still **pending** (see the migration table in [docs/decisions/2026-10-15-archive-dir-canonical.md](decisions/2026-10-15-archive-dir-canonical.md)).
- Mahavishnu root-level stale reports and old implementation plans have been moved under `docs/.archive/`.
- All active ecosystem repos currently report no immediate structural recommendations in [Ecosystem Docs Audit](./reports/ecosystem-docs-audit.md).

## Maintenance Rules

- Add new active plans to [plans/PLAN_INDEX.md](./plans/PLAN_INDEX.md).
- Add new stable specs to `docs/specs/`.
- Add operational procedures to `docs/runbooks/` or `docs/incident-response/`.
- Add durable design decisions to `docs/adr/`.
- Move completion reports and superseded implementation plans to `docs/.archive/` (untracked; preserved outside git per the 2026-10-14 untrack).
- Do not commit backup tarballs, coverage artifacts, or temporary generated files under `docs/`.
- If a doc is superseded, leave a pointer to the canonical replacement.
