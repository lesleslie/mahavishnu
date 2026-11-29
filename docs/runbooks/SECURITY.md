# Security Runbook

This runbook provides operational procedures for security-related incidents and tasks in the Mahavishnu Task Orchestration System.

## Table of Contents

1. [Security Incident Response](#security-incident-response)
2. [Webhook Security Operations](#webhook-security-operations)
3. [Input Validation Failures](#input-validation-failures)
4. [Audit Log Investigation](#audit-log-investigation)
5. [Access Control Issues](#access-control-issues)
6. [Security Maintenance Tasks](#security-maintenance-tasks)

______________________________________________________________________

## Security Incident Response

### Severity Levels

| Level | Description | Response Time | Examples |
|-------|-------------|---------------|----------|
| **P0 - Critical** | Active attack, data breach | 15 minutes | SQL injection success, auth bypass |
| **P1 - High** | Vulnerability exploited | 1 hour | Failed injection attempts (repeated) |
| **P2 - Medium** | Suspicious activity | 4 hours | Unusual access patterns |
| **P3 - Low** | Security hygiene issues | 24 hours | Missing headers, config drift |

### Incident Response Playbook

#### Step 1: Detect (0-5 minutes)

```bash
# Check recent authentication failures
grep "task_access_denied" ~/.local/state/mcp/logs/mahavishnu.log | tail -50

# Check webhook authentication failures
grep "signature_mismatch\|replay_attack" ~/.local/state/mcp/logs/mahavishnu.log | tail -50

# Check validation failures
grep "task_validation_failure" ~/.local/state/mcp/logs/mahavishnu.log | tail -50
```

#### Step 2: Contain (5-15 minutes)

```bash
# Block suspicious IP addresses (if applicable)
# Note: This would be done at the infrastructure level

# Disable affected webhook endpoints
# Update settings/local.yaml:
# webhooks:
#   enabled: false

# Rotate compromised secrets
export MAHAVISHNU_WEBHOOK_SECRET="$(openssl rand -hex 32)"
```

#### Step 3: Eradicate (15-60 minutes)

1. Identify attack vector from audit logs
2. Patch vulnerability if in application code
3. Update security rules/patterns if needed
4. Deploy fix

#### Step 4: Recover (1-4 hours)

1. Verify fix is deployed
2. Re-enable services
3. Monitor for recurrence
4. Update runbook if needed

#### Step 5: Post-Incident (24-48 hours)

1. Write incident report
2. Schedule post-mortem
3. Implement preventive measures
4. Update security tests

______________________________________________________________________

## Webhook Security Operations

### Monitoring Webhook Health

There is no `/api/webhooks/...` REST surface — the MCP server registers only
`/health`, `/healthz`, `/metrics` and `/mcp`. Webhook authentication
statistics are exposed as Prometheus metrics on `/metrics`:

```bash
# Webhook verification results, by reason
curl -s http://localhost:8680/metrics | grep mahavishnu_webhook_operations_total

# Verification failures only
curl -s http://localhost:8680/metrics | \
  grep 'mahavishnu_webhook_operations_total{operation="verify",result!="success"}'
```

### Webhook Statistics Explained

The single metric family is
`mahavishnu_webhook_operations_total{operation,result}`. `operation` is
`verify`; `result` is `success` or the rejection reason
(`signature_mismatch`, `expired`, `replay_attack`, …).

| Metric | Normal Range | Action Threshold |
|--------|--------------|------------------|
| `result="success"` | Increasing | - |
| `result="signature_mismatch"` | < 1% of total | > 5% |
| `result="replay_attack"` | 0 | Any |
| `result="expired"` | < 0.1% | > 1% |

### Common Webhook Issues

#### Signature Mismatch

**Symptoms:**

- High `mahavishnu_webhook_operations_total{result="signature_mismatch"}` rate
- 401 responses to webhook calls

**Troubleshooting:**

1. Verify webhook secret is correct
2. Check timestamp format (ISO 8601)
3. Ensure payload is not modified

```bash
# Test webhook signature locally
python -c "
from mahavishnu.core.webhook_auth import WebhookAuthenticator
import hmac, hashlib

secret = 'your-secret'
payload = b'{\"test\": \"data\"}'
timestamp = '2026-02-18T12:00:00Z'

mac = hmac.new(secret.encode(), payload, hashlib.sha256)
signature = f'sha256={mac.hexdigest()}'
print(f'Signature: {signature}')
"
```

#### Replay Attack Detection

**Symptoms:**

- `mahavishnu_webhook_operations_total{result="replay_attack"}` > 0
- Same webhook_id seen multiple times

**Action:**

1. Identify source of duplicate webhooks
2. Check for network retry storms
3. Verify webhook client idempotency

### Cleaning Up Old Webhook Records

There is no REST cleanup endpoint. The webhook ingress log is written
through the server's own durable key-value store (the substrate behind
the `mahavishnu_kv_*` MCP tools), so old records are inspected and
pruned with those tools rather than with an HTTP call:

```bash
# List the webhook ingress records through the KV tools
# (via the MCP tool mahavishnu_kv_list, filtering the webhook prefix)

# Replay a specific webhook through the supported tool
# mcp__mahavishnu__mahavishnu_webhook_replay_tool
```

______________________________________________________________________

## Input Validation Failures

### Validation Failure Categories

| Category | Examples | Log Pattern |
|----------|----------|-------------|
| **SQL Injection** | `--`, `/*`, `;`, `xp_` | `dangerous pattern` |
| **Path Traversal** | `../`, `./`, `\` | `invalid repository` |
| **Null Byte** | `\x00` in strings | Removed silently |
| **Length Violation** | Title > 200 chars | `too long` |

### Investigating Validation Failures

```bash
# Find recent validation failures
grep "task_validation_failure" ~/.local/state/mcp/logs/mahavishnu.log | \
  jq -r '.details.validation_errors[]' | sort | uniq -c | sort -rn

# Most common attack patterns
grep "dangerous" ~/.local/state/mcp/logs/mahavishnu.log | \
  jq -r '.details.submitted_data.query' | sort | uniq -c | sort -rn | head -20
```

### Adding New Dangerous Patterns

Edit `mahavishnu/core/task_models.py`:

```python
# In FTSSearchQuery.sanitize_query()
dangerous_patterns = [
    ("--", "SQL comment"),
    ("/*", "SQL comment start"),
    # Add new patterns here:
    ("xp_", "Extended stored procedure"),
    ("sp_", "Stored procedure prefix"),  # NEW
]
```

______________________________________________________________________

## Audit Log Investigation

### Audit Log Location

```
~/.local/state/mcp/logs/mahavishnu.log   # The one runtime log this stack writes
```

There is no separate `audit.json` file and no `/var/log/mahavishnu/`
directory. Task-level audit events are recorded in the `task_audit_log`
table (`mahavishnu/core/task_audit.py`) — query that table for
structured rows, and grep the runtime log above for the surrounding
context. The log is plain text by default; the `jq` pipelines below only
parse when the JSON renderer is enabled (`emit_json` in
`mahavishnu/core/bootstrap.py`).

### Audit Event Types

| Event Type | Description | Use Case |
|------------|-------------|----------|
| `task_created` | New task created | Track creation patterns |
| `task_updated` | Task modified | Detect bulk changes |
| `task_deleted` | Task removed | Forensic analysis |
| `task_access_denied` | Authorization failure | Attack detection |
| `task_validation_failure` | Input rejected | Attack detection |
| `quality_gate_failed` | Quality check failed | Not security-related |

### Searching Audit Logs

```bash
# Find all actions by a user
grep "user_id.*user-123" ~/.local/state/mcp/logs/mahavishnu.log

# Find all denied accesses today
grep "task_access_denied" ~/.local/state/mcp/logs/mahavishnu.log | \
  grep "$(date +%Y-%m-%d)"

# Find potential data exfiltration (large exports)
grep "task.*list" ~/.local/state/mcp/logs/mahavishnu.log | \
  grep "result_count"

# Count events by type
grep -o 'event_type[^,]*' ~/.local/state/mcp/logs/mahavishnu.log | \
  sort | uniq -c | sort -rn
```

### Sensitive Field Redaction

The following fields are automatically redacted in audit logs:

- `description` - Task details
- `metadata` - Arbitrary key-value data
- `deadline` - Business timing info
- `tags` - Sensitive categorization
- Keys containing: `api_key`, `password`, `secret`, `token`, `credential`

______________________________________________________________________

## Access Control Issues

### Common Access Issues

#### User Cannot Access Their Own Tasks

**Troubleshooting:**

1. Verify user_id in request matches task owner
2. Check task status (completed tasks may have different permissions)
3. Verify repository access permissions

#### Unauthorized Cross-Repository Access

**Prevention:**

- Always filter by repository in queries
- Verify user has access to repository before returning tasks

### Debugging Authorization

```bash
# Check user's recent access attempts
grep "user-123" ~/.local/state/mcp/logs/mahavishnu.log | \
  jq "select(.event_type == \"task_access_denied\")"
```

______________________________________________________________________

## Security Maintenance Tasks

### Weekly Tasks

- [ ] Review authentication failure rates
- [ ] Check for new attack patterns in validation failures
- [ ] Verify webhook secret rotation schedule
- [ ] Update security test coverage if new patterns found

### Monthly Tasks

- [ ] Rotate webhook secrets
- [ ] Review and clean up old webhook records
- [ ] Audit user permissions and access patterns
- [ ] Run full security test suite: `pytest tests/security/ -v`
- [ ] Update dependencies: `safety check && pip-audit`

### Quarterly Tasks

- [ ] Security architecture review
- [ ] Penetration testing (internal or external)
- [ ] Update security documentation
- [ ] Review and update SLI/SLO targets for security

### Secret Rotation Schedule

| Secret | Rotation Frequency | Location |
|--------|-------------------|----------|
| `MAHAVISHNU_WEBHOOK_SECRET` | 90 days | Environment variable |
| `MAHAVISHNU_AUTH_SECRET` | 90 days | Environment variable |
| Database credentials | 90 days | Infrastructure |

### Running Security Tests

```bash
# Run all security tests
pytest tests/security/ -v --no-cov

# Run specific test category
pytest tests/security/test_sql_injection.py -v
pytest tests/security/test_path_traversal.py -v
pytest tests/security/test_webhooks.py -v

# Run with coverage
pytest tests/security/ --cov=mahavishnu.core --cov-report=html
```

______________________________________________________________________

## Emergency Contacts

| Role | Contact | Escalation Time |
|------|---------|-----------------|
| On-Call Engineer | @oncall | Immediate |
| Security Team | security@example.com | 15 minutes |
| Engineering Manager | @eng-manager | 30 minutes |

## Related Documentation

- SECURITY_CHECKLIST.md - Security implementation checklist
- [plans/.archive/2026-02-18-task-orchestration.md] - Master plan
- PHASE_0_ACTION_PLAN.md (archived 2026-10-14 — see git history for the original) - Phase 0 implementation details
