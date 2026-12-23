# Disaster Recovery Runbook

This runbook provides procedures for recovering from major incidents and disasters in the Mahavishnu Task Orchestration System.

## Table of Contents

1. [Disaster Severity Levels](#disaster-severity-levels)
2. [Immediate Response](#immediate-response)
3. [Database Recovery](#database-recovery)
4. [Service Recovery](#service-recovery)
5. [Data Validation](#data-validation)
6. [Post-Recovery Actions](#post-recovery-actions)

______________________________________________________________________

## Disaster Severity Levels

| Level | Description | Examples | RTO | RPO |
|-------|-------------|----------|-----|-----|
| **P0** | Complete service outage | Database loss, region failure | 1 hour | 1 hour |
| **P1** | Partial outage | Single AZ failure, degraded performance | 4 hours | 4 hours |
| **P2** | Minor impact | Single component failure | 24 hours | 24 hours |

**RTO**: Recovery Time Objective (how fast we must recover)
**RPO**: Recovery Point Objective (maximum data loss acceptable)

These are the house severity levels — **P0 = Critical, P1 = High,
P2 = Medium, P3 = Low** — the same ladder used by
`docs/incident-response/INCIDENT_RESPONSE_RUNBOOK.md`,
`docs/incident-response/DISASTER_RECOVERY_RUNBOOK.md`,
`docs/runbooks/on_call_handbook.md` and `docs/runbooks/SECURITY.md`. A
disaster is never a **P3** (Low): P3 is the "minor issues" tier of the
incident ladder, and it does not open a disaster recovery.

______________________________________________________________________

## Immediate Response

### Step 1: Assess the Situation (0-5 minutes)

```bash
# Check service health
curl -s http://localhost:8680/health | jq

# Check database connectivity
curl -s http://localhost:8680/health | jq '.checks.storage'

# Check recent alerts
curl -s "http://prometheus.example.com/api/v1/alerts" | jq '.data.alerts[] | select(.state=="firing")'

# Check error rates
curl -s "http://prometheus.example.com/api/v1/query?query=rate(mahavishnu_task_errors_total[5m])" | jq
```

### Step 2: Notify Stakeholders (5-10 minutes)

1. Page on-call engineer if not already alerted
2. Create incident channel: `#incident-YYYY-MM-DD`
3. Notify stakeholders based on severity:
   - **P0**: Exec team, all engineers
   - **P1**: Engineering manager, relevant team
   - **P2**: Relevant team only

### Step 3: Stop the Bleeding (10-30 minutes)

```bash
# If database is corrupt, stop writes
kubectl scale deployment mahavishnu --replicas=0 -n mahavishnu

# If specific endpoint is causing issues, block it
# (Implementation depends on load balancer/ingress)

# Enable maintenance mode
kubectl apply -f - <<EOF
apiVersion: v1
kind: ConfigMap
metadata:
  name: mahavishnu-maintenance
  namespace: mahavishnu
data:
  enabled: "true"
  message: "System under maintenance - please try again later"
EOF
```

______________________________________________________________________

## Database Recovery

### Scenario: Database Corruption

```bash
# 1. Stop application to prevent further corruption
kubectl scale deployment mahavishnu --replicas=0 -n mahavishnu

# 2. Assess corruption extent
psql -h $DB_HOST -U $DB_USER -d mahavishnu -c "SELECT COUNT(*) FROM tasks;"

# 3. If partial corruption, attempt repair
psql -h $DB_HOST -U $DB_USER -d mahavishnu -c "REINDEX DATABASE mahavishnu;"
psql -h $DB_HOST -U $DB_USER -d mahavishnu -c "VACUUM FULL ANALYZE;"

# 4. If complete corruption, restore from backup
# (See Backup Restoration below)
```

### Scenario: Database Server Failure

```bash
# 1. Verify backup exists
aws s3 ls s3://mahavishnu-backups/database/ | tail -5

# 2. Provision new database instance
# (Using Terraform or cloud console)

# 3. Restore from most recent backup
pg_restore -h $NEW_DB_HOST -U $DB_USER -d mahavishnu /backup/latest.dump

# 4. Update application configuration
kubectl set env deployment/mahavishnu \
  MAHAVISHNU_DATABASE_URL="postgresql://$DB_USER:$DB_PASS@$NEW_DB_HOST/mahavishnu" \
  -n mahavishnu

# 5. Restart application
kubectl scale deployment mahavishnu --replicas=3 -n mahavishnu
```

### Backup Restoration Procedure

The backup surface is the `mahavishnu backup` CLI
(`mahavishnu/cli/backup_cli.py`). There is no `scripts/list_backups.sh`,
`scripts/restore_backup.sh`, no S3 bucket and no `pg_restore` step: a
Mahavishnu backup is a `.tar.gz` archive of the **configuration files
and the workflow states**, not a Postgres dump.

```bash
# List available backups
mahavishnu backup list

# Inspect one before restoring it
mahavishnu backup info backup_20260218_040000_123456

# Restore it (verifies the recorded checksum before extracting)
mahavishnu backup restore backup_20260218_040000_123456

# Run the disaster-recovery check and print the documented procedures
mahavishnu backup check
mahavishnu backup procedures
```

**Where the archives live.** `BackupManager` writes into
`app.config.backup_directory`, falling back to `./backups` relative to
the working directory — so `~/Projects/mahavishnu/backups/` when the
command is run from the repository root. Each archive is
`backup_<YYYYMMDD>_<HHMMSS>_<microseconds>.tar.gz` with a
`.tar.gz.sha256` sidecar, and contains `config/` (copies of
`settings/mahavishnu.yaml`, `settings/local.yaml`,
`settings/ecosystem.yaml`), `workflows/workflows.json` (exported from the
live `${STATE_DIR}/workflow_state/workflows.json`; legacy
`data/workflow_state/workflows.json` is migrated on first load),
`dlq/tasks.json` (copied from `${STATE_DIR}/dlq/tasks.json` when present; a
missing file is warned about and left out) and `metadata.json`. The dead-letter
queue `.lock` sidecar is not copied.

**What a restore does and does not do.** `mahavishnu backup restore`
checks the archive against its recorded checksum, extracts it, and
replays the workflow states into the workflow state manager. It copies
`dlq/tasks.json` back to `${STATE_DIR}/dlq/tasks.json` and warns when the
archive has no DLQ state (older backups). The
configuration files are extracted and reported, but not written back
over the live ones. **A backup does not contain any database**, so a
restored backup does not recover Session-Buddy or Akosha data — those
databases are backed up by their own owners.

______________________________________________________________________

## Service Recovery

### Scenario: Complete Service Outage

```bash
# 1. Check pod status
kubectl get pods -n mahavishnu

# 2. Check pod logs for errors
kubectl logs -n mahavishnu -l app=mahavishnu --tail=100

# 3. Check events
kubectl get events -n mahavishnu --sort-by='.lastTimestamp'

# 4. If pods are crashlooping, check configuration
kubectl describe pod -n mahavishnu -l app=mahavishnu

# 5. Restart services
kubectl rollout restart deployment/mahavishnu -n mahavishnu

# 6. Monitor recovery
kubectl rollout status deployment/mahavishnu -n mahavishnu --timeout=300s
```

### Scenario: Configuration Error

```bash
# 1. Identify bad configuration
kubectl get configmap mahavishnu-config -n mahavishnu -o yaml

# 2. Rollback to previous ConfigMap version
kubectl rollout undo deployment/mahavishnu -n mahavishnu

# 3. Or manually fix configuration
kubectl edit configmap mahavishnu-config -n mahavishnu

# 4. Restart to pick up new config
kubectl rollout restart deployment/mahavishnu -n mahavishnu
```

### Scenario: Dependency Failure (Redis, External APIs)

There is no top-level `cache_enabled` switch — `MahavishnuSettings` has no
such field, and `MAHAVISHNU_CACHE_ENABLED` (or `MAHAVISHNU_CACHE__L2_ENABLED`)
is dropped at load time rather than read. The L2 (Redis) tier of the
worktree cache is the switch that exists: `worktree_cache.l2_enabled`
(`mahavishnu/core/config.py:2885`), env form
`MAHAVISHNU_WORKTREE_CACHE__L2_ENABLED`.

> The `embeddings.cache.l2_enabled` block in `settings/mahavishnu.yaml`
> is **not** a field of `MahavishnuSettings` — the whole `embeddings:`
> section is dropped when the settings are loaded, so editing it changes
> nothing.

```bash
# 1. Check dependency health
redis-cli -h $REDIS_HOST ping

# 2. If Redis is down, check if we can operate in degraded mode
kubectl set env deployment/mahavishnu \
  MAHAVISHNU_WORKTREE_CACHE__L2_ENABLED=false \
  -n mahavishnu

# 3. Restart to apply
kubectl rollout restart deployment/mahavishnu -n mahavishnu

# 4. When dependency is restored, re-enable
kubectl set env deployment/mahavishnu \
  MAHAVISHNU_WORKTREE_CACHE__L2_ENABLED=true \
  -n mahavishnu
kubectl rollout restart deployment/mahavishnu -n mahavishnu
```

______________________________________________________________________

## Data Validation

After recovery, validate data integrity:

### Database Integrity Checks

```bash
# Check row counts
psql -h $DB_HOST -U $DB_USER -d mahavishnu -c "
SELECT
  'tasks' as table_name, COUNT(*) as count FROM tasks
UNION ALL
SELECT 'webhook_events', COUNT(*) FROM webhook_events
UNION ALL
SELECT 'audit_logs', COUNT(*) FROM audit_logs;
"

# Check for orphaned records
psql -h $DB_HOST -U $DB_USER -d mahavishnu -c "
SELECT COUNT(*) as orphaned_tasks FROM tasks t
WHERE t.repository_id NOT IN (SELECT id FROM repositories);
"

# Verify foreign key constraints
psql -h $DB_HOST -U $DB_USER -d mahavishnu -c "
SET CONSTRAINTS ALL IMMEDIATE;
"
```

### Data Hash Verification

```bash
# Generate data hash
psql -h $DB_HOST -U $DB_USER -d mahavishnu -c "
SELECT md5(string_agg(id::text || title || status, '' ORDER BY id)) as data_hash
FROM tasks;
"

# Compare with pre-incident hash (if available)
```

### Functional Validation

There is **no `/api/tasks` REST surface** on the Mahavishnu server — it
registers only `/health`, `/healthz`, `/metrics` and `/mcp`. The task
lifecycle lives in the Bodai task system, reached over MCP:

```bash
# 1. Create the DR test task (Session-Buddy MCP tool)
#    mcp__session-buddy__session_buddy_tasks_create
#       title="DR Test", repo="test-repo"

# 2. Read it back
#    mcp__session-buddy__session_buddy_tasks_get  (by task id)

# 3. Update its status
#    mcp__session-buddy__session_buddy_tasks_update (status=completed)

# 4. Dispatch it through the Mahavishnu edge (the only dispatch path)
#    mcp__mahavishnu__mahavishnu_tasks_handoff_to_workflow

# 5. List tasks to confirm the lifecycle
#    mcp__session-buddy__session_buddy_tasks_list

# 6. Confirm the workflow finished
#    mcp__mahavishnu__mahavishnu_get_workflow_status
```

______________________________________________________________________

## Post-Recovery Actions

### Step 1: Verify Full Service Restoration (0-30 minutes)

```bash
# Run full health check
curl -s http://localhost:8680/health | jq

# Check error rates return to normal
curl -s "http://prometheus.example.com/api/v1/query?query=rate(mahavishnu_task_errors_total[5m])" | jq

# Verify all endpoints
./scripts/smoke_test.sh production
```

### Step 2: Update Stakeholders (30-60 minutes)

1. Post recovery update in incident channel
2. Email stakeholders with recovery summary
3. Update status page

### Step 3: Document Incident (1-24 hours)

1. Create post-incident report
2. Document root cause
3. List remediation steps taken
4. Schedule post-mortem meeting

### Step 4: Post-Mortem (24-72 hours)

1. Conduct blameless post-mortem
2. Identify action items
3. Create tickets for improvements
4. Update runbooks based on learnings

______________________________________________________________________

## Monthly DR Test Schedule

### Testing Cadence

| Test Type | Frequency | Owner | Duration | Success Criteria |
|-----------|-----------|-------|----------|------------------|
| **Backup restoration** | Monthly (1st Tuesday) | SRE Team | 1 hour | Backup restores successfully, config and workflow states intact |
| **Database failover** | Monthly (3rd Wednesday) | DBA/SRE | 30 min | Failover completes < 5 min, no data loss |
| **Service failover** | Quarterly | Platform Team | 2 hours | Traffic rerouted < 2 min, all health checks pass |
| **Full DR simulation** | Annually | All Teams | 4 hours | Complete recovery within RTO, RPO met |

### Monthly Backup Verification (1st Tuesday, 10am)

There is no `scripts/verify_backup.py` and no `scripts/test_restore.sh`.
The verification is done with the `mahavishnu backup` CLI.

```bash
# 1. List the archives and pick the most recent one
mahavishnu backup list

# 2. Inspect it (size, checksum, file count)
mahavishnu backup info <backup_id>

# 3. Confirm the archive matches its recorded checksum
sha256sum -c <backup_id>.tar.gz.sha256

# 4. Restore it — the restore path verifies the checksum before extracting
mahavishnu backup restore <backup_id>

# 5. Run the disaster-recovery check
mahavishnu backup check

# 6. Confirm the workflow states came back
mahavishnu backup list
```

**Expected result.** The archive restores without a checksum mismatch,
`mahavishnu backup check` reports the checks passing, and the workflow
states are visible again in the workflow state manager. A backup holds
configuration and workflow states only — it carries no database, so
"data intact" here means *workflow states intact*, not *rows intact*.

### Monthly Database Failover Test (3rd Wednesday, 2pm)

**This drill is not automatable with the Mahavishnu CLI.** There is no
`mahavishnu db` sub-application — `mahavishnu/_main_cli.py` registers 35
sub-app groups and `db` is not among them — so `mahavishnu db health`,
`mahavishnu db failover` and `mahavishnu db failback` do not exist.
Run the drill manually against the database server:

```bash
# 1. Pre-test checks (run by hand against the database)
pg_isready -h $DB_HOST -p $DB_PORT -d mahavishnu
psql -h $DB_HOST -U $DB_USER -d mahavishnu -c "SELECT pg_is_in_recovery()"

# 2. Initiate a controlled failover (run by hand, per the database's
#    own procedure — pgpool, Patroni, or the cloud provider's console)
#    Start with the dry-run the provider offers, then the real switch.

# 3. Verify failover
psql -h $DB_HOST -U $DB_USER -d mahavishnu -c "SELECT pg_is_in_recovery()"

# 4. Verify application connectivity
curl -s http://localhost:8680/health | jq '.checks.storage'

# 5. Failback (if applicable) — again, by hand, per the provider's procedure

# 6. Document results
# - Time to detect: ___ seconds
# - Time to failover: ___ seconds
# - Data loss (if any): ___ transactions
# - Issues encountered: ___
```

### Quarterly Service Failover Test

```markdown
## Pre-Test Checklist
- [ ] Notify stakeholders 48 hours in advance
- [ ] Schedule during low-traffic window
- [ ] Verify all runbooks are up to date
- [ ] Ensure on-call engineer is available

## Test Procedure

### Phase 1: Preparation (30 min)
1. Document current state (traffic, errors, latency)
2. Verify standby environment health
3. Prepare rollback procedure

### Phase 2: Failover (15 min)
1. Drain traffic from primary
2. Update DNS/load balancer to standby
3. Verify traffic flowing to standby

### Phase 3: Validation (30 min)
1. Run smoke tests
2. Verify monitoring dashboards
3. Test critical user journeys

### Phase 4: Failback (30 min)
1. Verify primary is healthy
2. Sync any missed data
3. Failback to primary
4. Verify traffic flow

### Phase 5: Cleanup (15 min)
1. Document results
2. Update runbooks if needed
3. Schedule retro if issues found
```

### Annual Full DR Simulation

**Scope**: Complete production recovery in isolated DR environment

```markdown
## Annual DR Simulation Checklist

### Week Before
- [ ] Create DR simulation ticket
- [ ] Assign participants and roles
- [ ] Prepare DR environment
- [ ] Brief all participants

### Day Of Simulation
1. **Announce simulation** (not surprise drill)
2. **Simulate disaster scenario**:
   - Primary region unavailable
   - Database corrupted
   - All services down

3. **Execute full DR procedure**:
   - Provision DR infrastructure
   - Restore from backups
   - Configure networking
   - Deploy applications
   - Verify data integrity
   - Run full test suite

4. **Measure against targets**:
   | Metric | Target | Actual |
   |--------|--------|--------|
   | Time to provision | < 30 min | ___ |
   | Time to restore data | < 20 min | ___ |
   | Time to deploy | < 10 min | ___ |
   | Total RTO | < 1 hour | ___ |
   | Data loss (RPO) | < 1 hour | ___ |

5. **Document findings**:
   - What worked well
   - What didn't work
   - Action items for improvement
```

### DR Test Results Template

```markdown
## DR Test Report - [DATE]

### Summary
- **Test Type**: [Backup/Failover/Full DR]
- **Duration**: [X hours Y minutes]
- **Result**: [PASS/FAIL/DEGRADED]

### Metrics
| Metric | Target | Actual | Status |
|--------|--------|--------|--------|
| RTO | 1 hour | ___ | ✅/❌ |
| RPO | 1 hour | ___ | ✅/❌ |
| Data integrity | 100% | ___% | ✅/❌ |

### Issues Found
1. [Issue description]
   - Impact: [High/Medium/Low]
   - Action item: [Ticket #]

### Recommendations
1. [Recommendation]

### Next Test
- **Scheduled**: [DATE]
- **Type**: [Test type]
```

______________________________________________________________________

## Emergency Contacts

| Role | Contact | Availability |
|------|---------|--------------|
| On-Call Engineer | @oncall | 24/7 |
| SRE Lead | @sre-lead | Business hours |
| DBA | @dba | Business hours |
| Incident Commander | @ic | During incidents |
