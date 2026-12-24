# Dead Letter Queue (DLQ) Documentation

## Overview

The Dead Letter Queue (DLQ) is a production-grade system for handling failed workflow executions in Mahavishnu. It ensures that **no failed workflow is ever lost** by capturing failures and providing intelligent reprocessing with configurable retry policies.

## Key Features

- **Intelligent Retry Policies**: Never, Linear, Exponential, or Immediate retry strategies
- **Automatic Reprocessing**: Background processor automatically retries failed workflows
- **Persistent Storage**: Shared locked JSON state at `${STATE_DIR}/dlq/tasks.json`, with optional OpenSearch integration
- **Error Classification**: Automatic categorization (transient, permanent, network, resource, etc.)
- **Manual Intervention**: Inspect, retry manually, or archive tasks
- **Full Observability**: Metrics, logging, and statistics
- **Circuit Breaker Integration**: Respects circuit breaker state for retries
- **Exhausted-task Alerting**: `DlqTasksExhausted` Prometheus rule on `mahavishnu_dlq_tasks{status="exhausted"}`

## Architecture

```
┌─────────────────────────────────────────────────────────────┐
│                     Workflow Execution                       │
└─────────────────────────────────────────────────────────────┘
                              │
                              ▼
                    ┌─────────────────┐
                    │  Execution Fail │
                    └─────────────────┘
                              │
                              ▼
                    ┌─────────────────┐
                    │ Error Classifier │◄── Error Categorization
                    └─────────────────┘
                              │
                              ▼
                    ┌─────────────────┐
                    │ DLQ Integration │◄── Integration Strategy
                    └─────────────────┘
                              │
                              ▼
                    ┌─────────────────┐
                    │ Dead Letter Queue│
                    │                 │
                    │ • Task Storage  │
                    │ • Retry Logic   │
                    │ • Persistence   │
                    └─────────────────┘
                              │
                ┌─────────────┴─────────────┐
                ▼                           ▼
    ┌──────────────────────┐    ┌──────────────────────┐
    │  Background Processor│    │   Manual Operations   │
    │                      │    │                      │
    │ • Auto-retry         │    │ • Inspect tasks      │
    │ • Exponential backoff│    │ • Manual retry       │
    │ • Success tracking   │    │ • Archive tasks      │
    └──────────────────────┘    └──────────────────────┘
                │                           │
                └─────────────┬─────────────┘
                              ▼
                    ┌─────────────────┐
                    │  Success /      │
                    │  Exhausted      │
                    └─────────────────┘
```

## Retry Policies

### Never (`RetryPolicy.NEVER`)

- **Use Case**: Permanent errors (permissions, validation, configuration)
- **Behavior**: Task is enqueued but never automatically retried
- **Action**: Manual intervention required

### Linear (`RetryPolicy.LINEAR`)

- **Use Case**: Resource constraints, rate limits
- **Behavior**: Retry with linear backoff (5min, 10min, 15min, ...)
- **Formula**: `delay = 5 * (retry_count + 1)` minutes

### Exponential (`RetryPolicy.EXPONENTIAL`) ⭐ **Default**

- **Use Case**: Transient errors, network issues, temporary failures
- **Behavior**: Exponential backoff with 60-minute cap (1min, 2min, 4min, 8min, ...)
- **Formula**: `delay = min(2^retry_count, 60)` minutes

### Immediate (`RetryPolicy.IMMEDIATE`)

- **Use Case**: Quick retries for flaky operations
- **Behavior**: Retry on next processor cycle
- **Delay**: 0 seconds (respecting processor interval)

## Error Classification

The DLQ automatically classifies errors to determine retry strategy:

| Category | Description | Default Policy |
|----------|-------------|----------------|
| **TRANSIENT** | Rate limits, temporary errors, service busy | EXPONENTIAL |
| **NETWORK** | Connection issues, timeouts, SSL errors | EXPONENTIAL |
| **RESOURCE** | Memory, disk, quota exhaustion | LINEAR |
| **PERMISSION** | Access denied, unauthorized | NEVER |
| **VALIDATION** | Invalid input, malformed data | NEVER |
| **PERMANENT** | Unknown/uncategorized errors | NEVER |

## Configuration

### Enable DLQ

`DLQConfig` (`mahavishnu/core/config.py:1317-1343`) has exactly **two**
fields. Everything else this document used to list does not exist:

```yaml
# Dead Letter Queue configuration — settings/mahavishnu.yaml
dlq:
  fail_on_opensearch_unavailable: false  # True = raise instead of silently
                                         # dropping to the in-memory queue
  max_size: 10000                         # per-process in-memory queue cap;
                                         # enqueue raises ValueError when full
```

### Environment Variables

```bash
export MAHAVISHNU_DLQ__FAIL_ON_OPENSEARCH_UNAVAILABLE=true
export MAHAVISHNU_DLQ__MAX_SIZE=10000
```

### What happens to the keys that are not on that list

`DLQConfig` is declared with `extra="forbid"`, so a key like
`dlq_enabled` or `dlq_retry_interval_seconds` **inside** the `dlq:`
block is a hard validation error — the settings fail to load and the
server refuses to start. The same key written at the top level of
`settings/mahavishnu.yaml` (as `dlq_enabled: true`) is accepted
silently and ignored, because `MahavishnuSettings` itself is
`extra="allow"`: the operator's edit lands in the settings' extra bag,
nothing reads it, and the behaviour does not change.

There is no separate `dlq_enabled` master switch and no
retry-policy / retry-processor / retry-interval setting. The retry
policy is chosen per task by the error classifier (see the retry-policy
table above), not by a global configuration key.

## Durable State, Leases, and Healing

### Shared state file

Unhealed tasks are persisted to `${STATE_DIR}/dlq/tasks.json` (computed via
`mahavishnu.core.paths.get_state_path`), with sidecar lock
`${STATE_DIR}/dlq/tasks.json.lock`. `create_dlq_integration` wires this path
into `app.dlq`, so the MCP server, the background sweeper and the
`mahavishnu workflow heal` CLI process operate on one queue.

Both the DLQ state file and `${STATE_DIR}/workflow_state/workflows.json`
are written through `mahavishnu.core.locked_state_store`: each writer takes
`fcntl.flock(LOCK_EX)` on its sidecar lock, reads the on-disk document,
merges only its own unpersisted upserts/removals, and replaces the file
atomically. A failed write keeps the pending mutations dirty for a retry,
and a corrupt state file is quarantined as `<file>.corrupt-<ns>-<pid>`
before rewriting. `mahavishnu backup create` archives `dlq/tasks.json`
under `dlq/` and durable heal records under `heal_records/heal_records.json`
in the backup, and restore copies them back atomically under the same lock.

### RETRYING claims are leases

`DeadLetterQueue.retry_task` claims a task durably by writing it as
`RETRYING` with `claimed_at` under the state lock before running the retry
callback. Another healer that finds a live claim skips it
(`reason="in_flight"`). A claim older than `claim_stale_after_seconds`
(default 3600 seconds) is stale and is taken over by the next manual retry,
retry-processor cycle, or heal pass; a legacy `RETRYING` record with no
`claimed_at` is treated as stale. An interrupted or unexpected callback
failure releases the claim back to `PENDING`. A failed callback increments
`retry_count` and applies the task's backoff policy (or moves it to
`EXHAUSTED` at `max_retries`).

### Healing entry points

All three entry points call
`ErrorRecoveryManager.monitor_and_heal_workflows()`:

- `mahavishnu workflow heal [--max-workflows N] [--max-dlq-tasks N] [--max-seconds S]` — operator CLI; reads and writes the shared state files, prints structured JSON on stdout and the human summary on stderr. `--max-seconds` defaults to no deadline for the CLI and is a start deadline: once it passes no new item starts, but an attempt in flight finishes.
- `mahavishnu_heal_workflows` MCP tool — starts the pass in the background and returns immediately (`status: "started"`, or `"already_running"` when a pass is in flight); the pass logs its summary when it finishes.
- The 5-minute sweeper and the workflow-failure alert handler (background, targeted at the alerted workflow id) run the same bounded pass.

A pass heals eligible `FAILED` workflows and drains due `PENDING` tasks
(plus stale `RETRYING` claims). A failed workflow whose task is still
queued in the DLQ (pending, retrying or exhausted) defers to that task, so
the DLQ `max_retries` cap is not bypassed. On a successful DLQ retry the
workflow record is written `COMPLETED` (with `healed_from_failure`,
`retry_count`, cleared `heal_claimed_at`, and `healed_from_dlq_task_id`)
before the DLQ removal is persisted. If that workflow write fails (for
example a disk or lock error), the DLQ task is restored to `PENDING` with
its attempt counted and backoff recomputed, and the failure is reported in
`errors`; a persistently unwritable workflow-state store therefore
exhausts the task at `max_retries` instead of re-executing it forever. If
the DLQ state write itself fails, the task is not counted as healed.

Each committed heal also writes a durable record to
`${STATE_DIR}/self_heal/heal_records.json` through `HealRecordStore`: task
id, task kind, action, outcome (`healed`, `failed` or `exhausted`), UTC
timestamp, optional attempts and DLQ id, adapter, and a credential-scrubbed
error (raw task payloads are never stored). The file uses the same locked
merge, atomic write and corrupt-file quarantine as the DLQ state; a heal is
recorded only after its workflow/DLQ state write commits, and a record
write failure is logged and reported in the pass `errors` (plus the
`heal_records.write_failures` counter) without failing the heal. Reads skip
invalid records, and repeated completions dedupe by deterministic record
id. The pass result adds `heal_records` with the current count and
`last_healed_at`; `self_heal_audit_log` remains `sql_blocked`, so no SQL
migration exists.

### Operator escapes

- `mahavishnu workflow dlq-requeue <task-id> [--reset-retries|--keep-retries] [--force]` — moves an `EXHAUSTED` task back to `PENDING` (resetting the retry counter by default, or raising the cap just enough for one more attempt with `--keep-retries`), sets `next_retry_at` to now, and refuses a live `RETRYING` claim unless `--force` is passed (or the claim's lease is stale).
- `DeadLetterQueue.release_claim(task_id)` — narrower escape that returns a stuck `RETRYING` claim to `PENDING` without resetting retries.

### Alerting on exhausted tasks

The Prometheus rule `DlqTasksExhausted`
(`config/prometheus/alerting_rules.yml`) fires when
`mahavishnu_dlq_tasks{status="exhausted"} > 0`. `/metrics` refreshes that
gauge from the shared DLQ state file on every scrape, so the rule sees
cross-process changes. The alert description directs operators to
`mahavishnu workflow heal` and `mahavishnu workflow dlq-requeue`.

## Usage Examples

### 1. Automatic DLQ Integration

```python
from mahavishnu.core import MahavishnuApp

# Initialize app (DLQ is automatically integrated)
app = MahavishnuApp()


# Start DLQ retry processor
async def retry_callback(task, repos):
    """Callback for retrying failed workflows."""
    return await app.execute_workflow(task, "llamaindex", repos)


await app.start_dlq_processor()

# Execute workflow (automatically enqueues on failure)
result = await app.execute_workflow_parallel(
    task={"type": "code_sweep"}, adapter_name="llamaindex", repos=["/path/to/repo"]
)

# If workflow fails, it's automatically enqueued in DLQ
if result["status"] == "failed" and result.get("dlq_enqueued"):
    print(f"Workflow enqueued: {result['dlq_task_id']}")
```

### 2. Manual DLQ Operations

```python
# Manually enqueue a failed task
from mahavishnu.core.dead_letter_queue import RetryPolicy

await app.dlq.enqueue(
    task_id="wf_abc123",
    task={"type": "code_sweep"},
    repos=["/path/to/repo"],
    error="Connection timeout",
    retry_policy=RetryPolicy.EXPONENTIAL,
    max_retries=5,
    metadata={"priority": "high"},
)

# List all pending tasks
pending_tasks = await app.dlq.list_tasks(status=DeadLetterStatus.PENDING, limit=100)

# Get a specific task
task = await app.dlq.get_task("wf_abc123")
if task:
    print(f"Task failed at: {task.failed_at}")
    print(f"Retry count: {task.retry_count}/{task.max_retries}")
    print(f"Next retry at: {task.next_retry_at}")

# Manually retry a task
result = await app.dlq.retry_task("wf_abc123")
if result["success"]:
    print("Task succeeded on retry")
else:
    print(f"Retry failed: {result['error']}")

# Archive a task (remove from active queue)
await app.dlq.archive_task("wf_abc123")
```

### 3. DLQ Statistics

```python
# Get queue statistics
stats = await app.dlq.get_statistics()

print(f"Queue size: {stats['queue_size']}/{stats['max_size']}")
print(f"Utilization: {stats['utilization_percent']}%")
print(f"Status breakdown: {stats['status_breakdown']}")
print(f"Error categories: {stats['error_categories']}")
print(f"Retry policies: {stats['retry_policies']}")
print(f"Lifetime stats: {stats['lifetime_stats']}")

# Example output:
# Queue size: 15/10000
# Utilization: 0.15%
# Status breakdown: {'pending': 12, 'retrying': 2, 'exhausted': 1}
# Error categories: {'transient': 8, 'network': 4, 'permanent': 3}
# Retry policies: {'exponential': 12, 'linear': 2, 'never': 1}
# Lifetime stats: {
#   'enqueued_total': 50,
#   'retry_success': 30,
#   'retry_failed': 15,
#   'exhausted': 3,
#   'manually_retried': 2,
#   'archived': 0
# }
```

### 4. Integration Strategies

```python
from mahavishnu.core.dlq_integration import DLQIntegrationStrategy

# Set integration strategy
app.dlq_integration.set_strategy(DLQIntegrationStrategy.AUTOMATIC)

# Available strategies:
# AUTOMATIC - Enqueue all failed workflows (default)
# SELECTIVE - Enqueue based on error classification
# MANUAL - Only enqueue when explicitly requested
# DISABLED - Never use DLQ

# Selective strategy example
app.dlq_integration.set_strategy(DLQIntegrationStrategy.SELECTIVE)

# With selective strategy:
# - Transient errors → Enqueued with EXPONENTIAL policy
# - Network errors → Enqueued with EXPONENTIAL policy
# - Resource errors → Enqueued with LINEAR policy
# - Permission errors → NOT enqueued (NEVER policy)
# - Validation errors → NOT enqueued (NEVER policy)
# - Permanent errors → NOT enqueued (NEVER policy)
```

### 5. Custom Retry Logic

```python
from mahavishnu.core.dead_letter_queue import RetryPolicy
from mahavishnu.core.resilience import ErrorCategory


async def custom_enqueue_handler(task_id, task, repos, error):
    """Custom error handling with DLQ."""
    # Classify error
    error_category = await app.error_recovery_manager.classify_error(error)

    # Determine retry policy based on error
    if error_category == ErrorCategory.TRANSIENT:
        retry_policy = RetryPolicy.EXPONENTIAL
        max_retries = 5
    elif error_category == ErrorCategory.NETWORK:
        retry_policy = RetryPolicy.EXPONENTIAL
        max_retries = 3
    elif error_category == ErrorCategory.RESOURCE:
        retry_policy = RetryPolicy.LINEAR
        max_retries = 2
    else:
        # Don't retry permanent errors
        return None

    # Enqueue in DLQ
    failed_task = await app.dlq.enqueue(
        task_id=task_id,
        task=task,
        repos=repos,
        error=str(error),
        retry_policy=retry_policy,
        max_retries=max_retries,
        error_category=error_category.value,
        metadata={"handler": "custom"},
    )

    return failed_task
```

## Integration with MahavishnuApp

### Initialize DLQ in MahavishnuApp

Add to `mahavishnu/core/app.py` in `MahavishnuApp.__init__()`:

```python
# Initialize Dead Letter Queue
from .dead_letter_queue import DeadLetterQueue
from .dlq_integration import create_dlq_integration

self.dlq = DeadLetterQueue(
    max_size=self.config.dlq.max_size,
    opensearch_client=self.opensearch_integration.client
    if self.opensearch_integration
    else None,
    observability_manager=self.observability,
)

self.dlq_integration = create_dlq_integration(self)
```

### Add DLQ Configuration

Already shipped, in `mahavishnu/core/config.py` as `DLQConfig`
(`:1317-1343`), wired into `MahavishnuSettings` as `dlq` (`:3359`):

```python
class DLQConfig(BaseModel):
    """Dead Letter Queue configuration."""

    fail_on_opensearch_unavailable: bool = Field(
        default=False,
        description=(
            "When True, the DLQ raises instead of silently dropping tasks "
            "to in-memory storage when OpenSearch is unreachable."
        ),
    )

    max_size: int = Field(
        default=10000,
        description=(
            "Maximum number of failed tasks the DLQ holds in memory. When the "
            "queue is full, ``enqueue`` raises ``ValueError``. Per-process; "
            "the canonical durable copy lives in OpenSearch."
        ),
    )

    model_config = ConfigDict(extra="forbid")
```

There is no `dlq_enabled` switch and no retry-policy setting: the retry
policy is chosen per task by the error classifier, and the DLQ is always
constructed.

### Start DLQ Processor

Add async method to `MahavishnuApp`:

```python
async def start_dlq_processor(self) -> None:
    """Start the DLQ retry processor."""
    if not self.dlq:
        return

    # Define retry callback
    async def dlq_retry_callback(
        task: dict[str, Any], repos: list[str]
    ) -> dict[str, Any]:
        """Callback for DLQ retry attempts."""
        adapter_name = task.get("adapter", "llamaindex")
        return await self.execute_workflow_parallel(
            task=task,
            adapter_name=adapter_name,
            repos=repos,
        )

    # Start processor — 60s is the default of
    # DeadLetterQueue.start_retry_processor()
    await self.dlq.start_retry_processor(
        callback=dlq_retry_callback,
        check_interval_seconds=60,
    )

    self.logger.info(
        f"DLQ retry processor started (interval=60s)"
    )


async def stop_dlq_processor(self) -> None:
    """Stop the DLQ retry processor."""
    if self.dlq:
        await self.dlq.stop_retry_processor()
        self.logger.info("DLQ retry processor stopped")
```

## OpenSearch Integration

The DLQ persists tasks to OpenSearch for durability and searchability:

### Index Schema

```
Index: mahavishnu_dlq

Fields:
- task_id: keyword (primary key)
- task: object
- repos: keyword[]
- error: text
- failed_at: date
- retry_count: integer
- max_retries: integer
- retry_policy: keyword
- next_retry_at: date
- status: keyword
- metadata: object
- error_category: keyword
- last_error: text
- total_attempts: integer
- updated_at: date
```

### Example Queries

```python
# Find all exhausted tasks
query = {"query": {"term": {"status.keyword": "exhausted"}}}

# Find tasks by error category
query = {"query": {"term": {"error_category.keyword": "transient"}}}

# Find tasks ready for retry in next hour
query = {"query": {"range": {"next_retry_at": {"lte": "now+1h"}}}}
```

## Testing

### Run DLQ Tests

```bash
# Run all DLQ tests
pytest tests/unit/test_dead_letter_queue.py -v

# Run specific test
pytest tests/unit/test_dead_letter_queue.py::TestDeadLetterQueue::test_enqueue_task -v

# Run with coverage
pytest tests/unit/test_dead_letter_queue.py --cov=mahavishnu.core.dead_letter_queue --cov-report=html
```

### Test Coverage

The test suite covers:

- ✅ Task enqueue and retrieval
- ✅ Retry policy calculations (never, linear, exponential, immediate)
- ✅ Automatic retry processing
- ✅ Manual retry operations
- ✅ Task archiving
- ✅ Queue statistics
- ✅ Queue full handling
- ✅ Exhausted retry handling
- ✅ OpenSearch persistence
- ✅ Integration with workflow execution

## Troubleshooting

### DLQ is Full

```python
# Check queue size
stats = await app.dlq.get_statistics()
print(f"Queue utilization: {stats['utilization_percent']}%")

# Archive exhausted tasks
exhausted_tasks = await app.dlq.list_tasks(status=DeadLetterStatus.EXHAUSTED)
for task in exhausted_tasks:
    await app.dlq.archive_task(task.task_id)

# Or clear all tasks (WARNING: destructive)
count = await app.dlq.clear_all()
print(f"Cleared {count} tasks")
```

### Retries Not Working

```python
# Check if processor is running
stats = await app.dlq.get_statistics()
if not stats["is_processor_running"]:
    print("Retry processor is not running!")
    await app.start_dlq_processor()

# Check retry interval
print(f"Retry interval: {stats['retry_interval_seconds']}s")

# Manually trigger retry for a specific task
result = await app.dlq.retry_task("wf_abc123")
```

### High Exhausted Task Count

```python
# Analyze exhausted tasks
exhausted_tasks = await app.dlq.list_tasks(status=DeadLetterStatus.EXHAUSTED)

# Group by error category
from collections import Counter

error_categories = Counter(
    task.error_category for task in exhausted_tasks if task.error_category
)
print("Error categories:", error_categories)

# Common causes:
# - Max retries too low → Increase dlq_default_max_retries
# - Permanent errors being retried → Adjust integration strategy to SELECTIVE
# - Transient errors need more retries → Increase specific task max_retries
```

## Best Practices

### 1. Choose the Right Integration Strategy

- **AUTOMATIC**: Use for critical workflows where all failures should be retried
- **SELECTIVE**: Use for mixed workloads to avoid retrying permanent errors
- **MANUAL**: Use when you want full control over what gets retried
- **DISABLED**: Use for testing or when you have your own retry logic

### 2. Set Appropriate Retry Limits

```python
# Transient errors (rate limits, temporary failures)
await dlq.enqueue(..., retry_policy=RetryPolicy.EXPONENTIAL, max_retries=5)

# Network errors (connection issues)
await dlq.enqueue(..., retry_policy=RetryPolicy.EXPONENTIAL, max_retries=3)

# Resource errors (memory, disk)
await dlq.enqueue(..., retry_policy=RetryPolicy.LINEAR, max_retries=2)

# Permanent errors (permissions, validation)
await dlq.enqueue(..., retry_policy=RetryPolicy.NEVER, max_retries=0)
```

### 3. Monitor Queue Health

```python
# Set up monitoring
async def monitor_dlq():
    while True:
        stats = await app.dlq.get_statistics()

        # Alert if queue is getting full
        if stats["utilization_percent"] > 80:
            print(f"WARNING: DLQ is {stats['utilization_percent']}% full!")

        # Alert if many exhausted tasks
        exhausted_count = stats["status_breakdown"]["exhausted"]
        if exhausted_count > 100:
            print(f"WARNING: {exhausted_count} exhausted tasks in DLQ!")

        # Alert if retry success rate is low
        total_retries = (
            stats["lifetime_stats"]["retry_success"]
            + stats["lifetime_stats"]["retry_failed"]
        )
        if total_retries > 0:
            success_rate = stats["lifetime_stats"]["retry_success"] / total_retries
            if success_rate < 0.5:
                print(f"WARNING: Low retry success rate: {success_rate:.1%}")

        await asyncio.sleep(300)  # Check every 5 minutes
```

### 4. Use Metadata for Context

```python
await dlq.enqueue(
    task_id="wf_abc123",
    task=task,
    repos=repos,
    error=error,
    metadata={
        "workflow_type": "code_sweep",
        "priority": "high",
        "business_unit": "payments",
        "slos": {"max_delay_minutes": 15},
        "on_call_team": "platform-team",
    },
)
```

### 5. Archive Old Tasks Regularly

```python
async def archive_old_tasks():
    """Archive tasks that have been exhausted for > 7 days."""
    from datetime import timedelta

    cutoff = datetime.now(timezone.utc) - timedelta(days=7)

    exhausted_tasks = await dlq.list_tasks(status=DeadLetterStatus.EXHAUSTED)

    for task in exhausted_tasks:
        if task.failed_at < cutoff:
            await dlq.archive_task(task.task_id)
```

## Performance Considerations

### Queue Size

- **Default**: 10,000 tasks
- **Memory**: ~1KB per task in-memory
- **OpenSearch**: Additional storage for persistence
- **Recommendation**: Monitor utilization and archive exhausted tasks

### Retry Processor

- **Default Interval**: 60 seconds
- **Per-Cycle Processing**: All ready tasks processed in parallel
- **Optimization**: Lower interval for faster retries, higher for less CPU

### Persistence

- **Shared state file**: `${STATE_DIR}/dlq/tasks.json`, written under a sidecar `flock` by the server, CLI and sweeper; survives restarts and is archived as `dlq/tasks.json` in backups
- **OpenSearch**: Optional durability and searchability
- **In-Memory**: Faster, but lost on restart
- **Recommendation**: Rely on the state file for single-host durability and keep OpenSearch for search across nodes

## Security Considerations

### Task Data

- Tasks may contain sensitive information
- OpenSearch should be secured with authentication
- Consider encryption for sensitive metadata

### Access Control

```python
# Implement RBAC for DLQ operations
async def check_dlq_access(user_id: str, operation: str) -> bool:
    if operation == "retry":
        return await rbac_manager.check_permission(user_id, "dlq", "retry")
    elif operation == "archive":
        return await rbac_manager.check_permission(user_id, "dlq", "archive")
    # etc.
```

## Future Enhancements

- [ ] Priority queues (high/medium/low priority tasks)
- [ ] Dead letter queue web UI for visualization
- [ ] Task dependencies (retry B after A succeeds)
- [ ] Custom backoff functions
- [ ] DLQ task templates for common failure patterns
- [ ] Integration with incident management systems

## References

- [Dead Letter Queue Pattern](https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/sqs-dead-letter-queues.html)
- [Exponential Backoff](https://cloud.google.com/architecture/rate-limiting-strategies-techniques)
- [Circuit Breaker Pattern](https://martinfowler.com/bliki/CircuitBreaker.html)
