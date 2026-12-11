# Incident Response Runbook

**Version**: 1.0
**Last Updated**: 2026-02-02
**Scope**: Mahavishnu MCP Ecosystem

______________________________________________________________________

## Table of Contents

1. [Incident Classification](#incident-classification)
2. [Escalation Paths](#escalation-paths)
3. [Common Incident Scenarios](#common-incident-scenarios)
4. [Diagnostic Commands](#diagnostic-commands)
5. [Recovery Procedures](#recovery-procedures)
6. [Post-Incident Process](#post-incident-process)

______________________________________________________________________

## Incident Classification

### Severity Levels

| Severity | Name | Response Time | Definition |
|----------|------|---------------|------------|
| **P0** | Critical | 15 minutes | Complete service outage, data loss, security breach |
| **P1** | High | 1 hour | Major feature down, significant degradation |
| **P2** | Medium | 4 hours | Minor feature down, partial degradation |
| **P3** | Low | 1 business day | Cosmetic issues, minor bugs |

This is the house severity ladder: **P0 = Critical, P1 = High, P2 = Medium,
P3 = Low**. `docs/runbooks/on_call_handbook.md`,
`docs/incident-response/DISASTER_RECOVERY_RUNBOOK.md`,
`docs/runbooks/SECURITY.md` and `docs/runbooks/disaster_recovery.md` use
the same ladder and the same response targets.

### Classification Criteria

**P0 - Critical** 🚨

- Service completely unavailable
- Data corruption or loss
- Security breach or active attack
- Payment processing failure
- > 50% of users affected

**P1 - High** ⚠️

- Major feature non-functional
- Performance degradation > 50%
- Single repository failure
- API error rate > 10%
- > 20% of users affected

**P2 - Medium** ⚡

- Minor feature non-functional
- Performance degradation < 50%
- Worker pool partially degraded
- API error rate 5-10%
- > 5% of users affected

**P3 - Low** 📝

- UI/UX issues
- Typos or documentation errors
- Non-critical bugs
- < 5% of users affected

______________________________________________________________________

## Escalation Paths

### On-Call Structure

**Primary On-Call Engineer**

- **Response Time**: 15 minutes (P0), 1 hour (P1)
- **Authority**: Can execute recovery procedures, restart services
- **Escalation**: Escalates to Tech Lead if unresolved after 1 hour

**Tech Lead**

- **Response Time**: 30 minutes (P0), 2 hours (P1)
- **Authority**: Can approve drastic measures, coordinate team response
- **Escalation**: Escalates to Engineering Manager if business impact > $10k

**Engineering Manager**

- **Response Time**: 1 hour (P0 only)
- **Authority**: Can authorize external communication, customer refunds
- **Escalation**: Escalates to CTO for security incidents

### Contact Information

**On-Call Rotation**

- Schedule: https://on-call.company.com/schedule/mahavishnu
- Phone: +1-XXX-XXX-XXXX (on-call phone)
- Slack: #oncall-mahavishnu

**Escalation Chain**

1. **On-Call Engineer** → Slack: @oncall-mahavishnu
2. **Tech Lead** → Slack: @tech-lead, Phone: +1-XXX-XXXX
3. **Engineering Manager** → Slack: @eng-manager, Phone: +1-XXX-XXXX
4. **CTO** → Slack: @cto (P0 or security only)

### External Communication

**Customer Communication**

- **P0**: Within 30 minutes via status page + email
- **P1**: Within 2 hours via status page
- **P2/P3**: Next release notes or status page update

**Status Page**: https://status.mahavishnu.com
**Incident Blog**: https://blog.mahavishnu.com/incidents

______________________________________________________________________

## Common Incident Scenarios

### Scenario 1: High CPU/Memory Usage

**Symptoms**

- Alerts: CPU > 80%, Memory > 80%
- Slow response times
- Worker pool exhaustion

**Diagnosis**

```bash
# Check system resources
top -o cpu
htop

# Check Mahavishnu process
ps aux | grep mahavishnu
curl http://localhost:8680/health

# Check worker status
mahavishnu pool health
mahavishnu pool list

# Check logs
tail -f ~/.local/state/mcp/logs/mahavishnu.log | grep ERROR
```

**Root Causes**

1. Memory leak in worker
2. Infinite loop in adapter
3. Large request processing
4. Worker pool not scaling

**Recovery**

```bash
# 1. Restart Mahavishnu service
sudo systemctl restart mahavishnu-mcp

# 2. Or scale worker pool
mahavishnu pool scale <pool-id> --target 10

# 3. Clear worker cache
mahavishnu pool flush-cache <pool-id>

# 4. Monitor recovery
watch -n 5 'curl -s http://localhost:8680/health | jq .'
```

**Prevention**

- Set up memory profiling
- Add circuit breakers
- Configure auto-scaling
- Regular load testing

______________________________________________________________________

### Scenario 2: Database Connection Pool Exhausted

**Symptoms**

- Error: "Pool exhausted" in logs
- API errors: 500 Internal Server Error
- Slow database queries

**Diagnosis**

```bash
# Check Session-Buddy database
cd ~/Projects/session-buddy
sqlite3 data/sessions.db "SELECT COUNT(*) FROM sessions"

# Check active connections
lsof -i :8678 | grep ESTABLISHED | wc -l

# Check connection pool status
curl http://localhost:8678/mcp -X POST -H "Content-Type: application/json" -d '{
  "method": "tools/call",
  "params": {"name": "get_statistics"}
}'

# Check slow queries
grep "slow query" /var/log/session-buddy/app.log | tail -20
```

**Root Causes**

1. Too many concurrent requests
2. Queries not releasing connections
3. Connection leaks
4. Database lock contention

**Recovery**

```bash
# 1. Restart Session-Buddy (clears connections)
cd ~/Projects/session-buddy
pkill -f session-buddy
python -m session_buddy.mcp &

# 2. Reduce connection pool size
# Edit settings/local.yaml:
# database:
#   pool_size: 5  # Reduce from 10

# 3. Clear old sessions
sqlite3 data/sessions.db "DELETE FROM sessions WHERE created_at < datetime('now', '-7 days')"

# 4. Restart Mahavishnu
sudo systemctl restart mahavishnu-mcp
```

**Prevention**

- Configure connection pool limits
- Add connection timeout
- Implement connection health checks
- Archive old sessions regularly

______________________________________________________________________

### Scenario 3: MCP Server Not Responding

**Symptoms**

- Error: "Connection refused" to MCP port
- Health check failing
- Tools not accessible

**Diagnosis**

```bash
# Check if MCP server is running
ps aux | grep mahavishnu

# Check MCP port
lsof -i :8680
netstat -an | grep 8680

# Check health endpoint
curl http://localhost:8680/health
curl http://localhost:8680/mcp -X POST -H "Content-Type: application/json" -d '{
  "jsonrpc": "2.0",
  "method": "tools/list",
  "id": 1
}'

# Check logs
tail -100 ~/.local/state/mcp/logs/mahavishnu.log
journalctl -u mahavishnu-mcp -n 100
```

**Root Causes**

1. MCP server crashed
2. Port already in use
3. Configuration error
4. Missing dependencies

**Recovery**

```bash
# 1. Check error logs
tail -50 ~/.local/state/mcp/logs/mahavishnu.log

# 2. Fix configuration if needed
cd ~/Projects/mahavishnu
mahavishnu validate --config-dir settings

# 3. Restart MCP server — free the port first, then start it again
MCP_PID=$(lsof -nP -iTCP:8680 -sTCP:LISTEN -t)
[ -n "$MCP_PID" ] && kill -TERM "$MCP_PID"
sleep 10
mahavishnu mcp start

# 4. Or use systemd
sudo systemctl restart mahavishnu-mcp

# 5. Verify health
curl -s http://localhost:8680/health | jq '.status'
mahavishnu mcp health
```

**Prevention**

- Add process monitoring (monit, supervisord)
- Configure automatic restart
- Add health check alerts
- Validate configuration on startup

______________________________________________________________________

### Scenario 4: Rate Limiting Too Aggressive

**Symptoms**

- Error: "Rate limit exceeded" for legitimate users
- API 429 responses increasing
- User complaints

**Diagnosis**

```bash
# Check rate limit stats
curl http://localhost:8680/mcp -X POST -H "Content-Type: application/json" -d '{
  "method": "tools/call",
  "params": {"name": "get_rate_limit_stats"}
}'

# Check rate limit configuration
grep -A 10 "rate_limit" settings/mahavishnu.yaml

# Check who is being rate limited
grep "rate limit exceeded" ~/.local/state/mcp/logs/mahavishnu.log | tail -20
```

**Root Causes**

1. Rate limits too strict
2. Burst size too small
3. Shared IP address (NAT, proxy)
4. Bot attack consuming quota

**Recovery**

```bash
# 1. Temporarily disable rate limiting (emergency only)
# Edit settings/mahavishnu.yaml:
# rate_limiting_enabled: false

# 2. Increase rate limits
# Edit settings/mahavishnu.yaml:
# rate_limit:
#   per_minute: 120  # Increase from 60
#   burst_size: 20   # Increase from 10

# 3. Whitelist legitimate IPs
# Edit settings/mahavishnu.yaml:
# rate_limit_whitelist:
#   - 192.168.1.100
#   - 10.0.0.0/8

# 4. Restart Mahavishnu
sudo systemctl restart mahavishnu-mcp
```

**Prevention**

- Monitor rate limit metrics
- Set up alerts for high 429 rate
- Use user-based rate limiting
- Implement rate limit bypass for admin users

______________________________________________________________________

### Scenario 5: Backup Failure

**Symptoms**

- Alert: "Backup failed" from monitoring
- Last successful backup > 24 hours ago
- Backup verification failing

**Diagnosis**

```bash
# Check backup logs
tail -100 ~/.local/state/mcp/logs/mahavishnu.log

# Check backup directory
ls -lh ~/Projects/mahavishnu/backups/
du -sh ~/Projects/mahavishnu/backups/*

# Check disk space
df -h ~/.local/state/mahavishnu

# Verify backup integrity (the archive against its recorded checksum)
cd ~/Projects/mahavishnu
mahavishnu backup list
mahavishnu backup info <backup_id>
sha256sum -c <backup_id>.tar.gz.sha256
```

**Root Causes**

1. Disk full
2. Database locked during backup
3. Backup directory not writable
4. Network issue (remote backup)

**Recovery**

```bash
# 1. Clear disk space if needed
rm -f ~/Projects/mahavishnu/backups/backup_*.tar.gz.old

# 2. Make sure the backup directory is writable
ls -ld ~/Projects/mahavishnu/backups

# 3. Manually trigger backup
cd ~/Projects/mahavishnu
mahavishnu backup create

# 4. Verify the new archive against its checksum
mahavishnu backup list
sha256sum -c <backup_id>.tar.gz.sha256

# 5. Check backup retention
mahavishnu backup list
mahavishnu backup check
```

> There is no `mahavishnu.scripts.backup_manager` module and no
> `settings/backup.yaml`. The backup surface is the `mahavishnu backup`
> CLI (`mahavishnu/cli/backup_cli.py` → `mahavishnu/core/backup_recovery.py`):
> `create`, `list`, `restore`, `info`, `check`, `procedures`.

**Prevention**

- Monitor disk space alerts
- Test backup restoration monthly
- Configure multiple backup destinations
- Set up backup failure alerts

______________________________________________________________________

### Scenario 6: Security Incident (Suspected Attack)

**Symptoms**

- Unusual traffic patterns
- Auth failures increasing
- Suspicious log entries
- DDoS attack indicators

**Diagnosis**

```bash
# Check request patterns
tail -10000 ~/.local/state/mcp/logs/mahavishnu.log | awk '{print $1}' | sort | uniq -c | sort -rn | head -20

# Check auth failures
grep "auth failed" ~/.local/state/mcp/logs/mahavishnu.log | tail -50

# Check for SQL injection attempts
grep -i "union select" ~/.local/state/mcp/logs/mahavishnu.log

# Check rate limit violations
grep "rate limit" ~/.local/state/mcp/logs/mahavishnu.log | tail -50

# Check for suspicious user agents
grep -E "bot|crawler|spider" ~/.local/state/mcp/logs/mahavishnu.log | tail -20

# Run security scan
cd ~/Projects/mahavishnu
python monitoring/security_audit.py
```

**Root Causes**

1. Brute force attack
2. DDoS attack
3. SQL injection attempt
4. Unauthorized access attempt

**Recovery**

```bash
# 1. Enable strict rate limiting
# Edit settings/mahavishnu.yaml:
# rate_limit:
#   per_minute: 10
#   per_hour: 100
#   ban_duration: 3600

# 2. Block suspicious IPs
# Edit settings/mahavishnu.yaml:
# blocked_ips:
#   - 192.168.1.100
#   - 10.0.0.0/8

# 3. Enable authentication (if not already)
# Edit settings/mahavishnu.yaml:
# auth_enabled: true

# 4. Alert security team
slack-post "@security-team SUSPICIOUS ACTIVITY DETECTED" \
  --channel "#security-alerts"

# 5. Monitor and log all access
# Edit settings/mahavishnu.yaml:
# log_level: DEBUG
# audit_log_enabled: true

# 6. Restart Mahavishnu
sudo systemctl restart mahavishnu-mcp
```

**Prevention**

- Implement Web Application Firewall (WAF)
- Configure fail2ban for brute force
- Regular security audits
- Monitor for anomalies with ML

______________________________________________________________________

## Diagnostic Commands

### System Health

```bash
# Overall system status
mahavishnu mcp health
mahavishnu pool health

# Resource usage
top -o cpu
htop
df -h
free -h

# Service status
sudo systemctl status mahavishnu-mcp
sudo systemctl status session-buddy
sudo systemctl status akosha

# Port status
lsof -i :8680  # Mahavishnu
lsof -i :8678  # Session-Buddy
lsof -i :8682  # Akosha
```

### Database Health

```bash
# Session-Buddy SQLite
cd ~/Projects/session-buddy
sqlite3 data/sessions.db ".tables"
sqlite3 data/sessions.db "SELECT COUNT(*) FROM sessions"
sqlite3 data/sessions.db "PRAGMA integrity_check"

# Akosha PostgreSQL
psql -h localhost -U akosha -d akosha_db -c "SELECT COUNT(*) FROM memories;"
psql -h localhost -U akosha -d akosha_db -c "SELECT pg_size_pretty(pg_database_size('akosha_db'));"
```

### Log Analysis

```bash
# Recent errors
grep ERROR ~/.local/state/mcp/logs/mahavishnu.log | tail -50

# Request rate
tail -10000 ~/.local/state/mcp/logs/mahavishnu.log | awk '{print $4}' | uniq -c

# Slow requests
grep "duration" ~/.local/state/mcp/logs/mahavishnu.log | awk -F= '{print $2}' | awk '$1 > 1000'

# Auth failures
grep "401\|403" ~/.local/state/mcp/logs/mahavishnu.log | tail -20

# Rate limit violations
grep "429" ~/.local/state/mcp/logs/mahavishnu.log | tail -20
```

### MCP Server Diagnostics

```bash
# List available tools
curl http://localhost:8680/mcp -X POST -H "Content-Type: application/json" -d '{
  "jsonrpc": "2.0",
  "method": "tools/list",
  "id": 1
}' | jq .

# Test tool invocation
curl http://localhost:8680/mcp -X POST -H "Content-Type: application/json" -d '{
  "jsonrpc": "2.0",
  "method": "tools/call",
  "params": {
    "name": "list_repos",
    "arguments": {}
  },
  "id": 1
}' | jq .

# Check pool status
mahavishnu pool list
mahavishnu pool health
```

______________________________________________________________________

## Recovery Procedures

### Service Restart

> `mahavishnu mcp stop` and `mahavishnu mcp restart` **do not work**:
> both print `ERROR: MCP server stop/restart not yet implemented` and exit
> 1 without touching the process (`mahavishnu/_main_cli.py:741-746` and
> `:749-767`). The server runs in the foreground, so the stop step has
> to be done by hand — and the port must be free before `mahavishnu mcp start` will bind it again.

```bash
# 1. Find the process holding the MCP port (8680 is the default)
lsof -nP -iTCP:8680 -sTCP:LISTEN -t

# 2. Stop it gracefully (SIGTERM), then wait for the port to be released
MCP_PID=$(lsof -nP -iTCP:8680 -sTCP:LISTEN -t)
kill -TERM "$MCP_PID"
sleep 10

# 3. If it is still holding the port, force it
lsof -nP -iTCP:8680 -sTCP:LISTEN -t && kill -KILL "$MCP_PID"

# 4. Confirm the port is free — otherwise `mcp start` fails to bind
lsof -nP -iTCP:8680 -sTCP:LISTEN

# 5. Start Mahavishnu again (foreground; Ctrl+C stops it)
mahavishnu mcp start

# 6. Verify health
curl -s http://localhost:8680/health | jq '.status, .canonical_status'

# 7. Check logs
tail -f ~/.local/state/mcp/logs/mahavishnu.log
```

If the server was started from a terminal rather than in the
background, **Ctrl+C in that terminal** is the graceful stop and steps
1–4 are unnecessary.

### Database Recovery

```bash
# 1. Stop services using database
sudo systemctl stop session-buddy
sudo systemctl stop akosha

# 2. Backup current database (even if corrupted)
cp data/sessions.db data/sessions.db.corrupted.$(date +%Y%m%d_%H%M%S)

# 3. Restore the Mahavishnu configuration and workflow states
cd ~/Projects/mahavishnu
mahavishnu backup restore backup_20260201_120000_000000

# 4. Verify integrity
sqlite3 data/sessions.db "PRAGMA integrity_check"

# 5. Start services
sudo systemctl start session-buddy
sudo systemctl start akosha

# 6. Verify operations
curl http://localhost:8678/mcp -X POST -H "Content-Type: application/json" -d '{
  "method": "tools/call",
  "params": {"name": "search_sessions"}
}'
```

### Rollback Deployment

```bash
# Docker rollback
docker stop mahavishnu
docker rm mahavishnu
docker start mahavishnu-old
docker rename mahavishnu-old mahavishnu

# Cloud Run rollback
gcloud run services update-traffic mahavishnu-mcp \
  --to-revisions=REVISION_PREVIOUS \
  --region us-central1

# Kubernetes rollback
kubectl rollout undo deployment/mahavishnu-mcp

# Verify rollback
curl http://localhost:8680/health
```

### Emergency Maintenance Mode

```bash
# 1. Enable maintenance page
# Edit settings/mahavishnu.yaml:
# maintenance_mode: true
# maintenance_message: "System under maintenance. Back in 30 minutes."

# 2. Stop accepting new requests
# (Mahavishnu will return 503 with maintenance message)

# 3. Complete maintenance tasks
# - Apply patches
# - Restart services
# - Restore backups
# etc.

# 4. Disable maintenance mode
# Edit settings/mahavishnu.yaml:
# maintenance_mode: false

# 5. Restart service
sudo systemctl restart mahavishnu-mcp
```

______________________________________________________________________

## Post-Incident Process

### 1. Incident Review Meeting

**Schedule**: Within 1 week of P0/P1 incidents
**Attendees**: On-call engineer, tech lead, engineering manager

**Agenda**:

1. Timeline of events
2. Root cause analysis
3. What went well
4. What could be improved
5. Action items

### 2. Post-Mortem Document

**Template**:

```markdown
# Incident Post-Mortem: [Title]

**Date**: [YYYY-MM-DD]
**Severity**: [P0/P1/P2/P3]
**Duration**: [X hours]
**Impact**: [Description]

## Summary
[Brief 2-3 sentence summary]

## Timeline
| Time (UTC) | Event |
|------------|-------|
| 14:30 | Alert triggered |
| 14:35 | On-call engineer paged |
| ... | ... |

## Root Cause
[Technical root cause]

## Resolution
[Steps taken to resolve]

## Impact
- [ ] Users affected
- [ ] Revenue impact
- [ ] Data loss
- [ ] SLA violation

## Action Items
- [ ] [Owner] Fix immediate issue
- [ ] [Owner] Prevent recurrence
- [ ] [Owner] Update documentation
```

### 3. Action Item Tracking

**Tools**: GitHub Issues, JIRA, Linear

**Categories**:

- **Fix**: Correct the immediate issue
- **Prevent**: Prevent recurrence (process, code, monitoring)
- **Improve**: Enhance detection or response
- **Document**: Update runbooks or documentation

**Follow-up**: Review action items in next sprint retrospective

### 4. Process Improvements

**Common Improvements**:

- Add missing alerts/monitoring
- Update runbook with new scenario
- Improve error messages
- Add automated recovery
- Conduct chaos engineering tests
- Update training materials

______________________________________________________________________

## Appendix

### Useful Tools

- **htop**: Interactive process viewer
- **lsof**: List open files/ports
- **jq**: JSON parser for CLI
- **tmux**: Terminal multiplexer for long-running commands
- **slack-cli**: Post alerts to Slack
- **pgtop**: PostgreSQL monitoring
- **sqlite3**: SQLite database administration

### Emergency Contacts

- **On-Call Phone**: +1-XXX-XXX-XXXX
- **Slack**: #oncall-mahavishnu
- **Incident Command**: #incident-YYYY-MM-DD
- **Status Page**: https://status.mahavishnu.com

### Related Documentation

- [Production Deployment Guide](../PRODUCTION_DEPLOYMENT_GUIDE.md)
- [Maintenance Procedures](../MAINTENANCE_PROCEDURES.md)
- Monitoring & Alerting

______________________________________________________________________

**Last Updated**: 2026-02-02
**Next Review**: 2026-03-02
**Maintained By**: DevOps Team
