# Runbook: Splitrail agent token/cost telemetry into Akosha

Operational guide for exporting coding-agent token usage and estimated cost from
Splitrail into Akosha's OTLP/HTTP receiver on `127.0.0.1:4318` (`/v1/traces` and
`/v1/metrics`). Splitrail reads Claude Code, Codex CLI and other agent
transcripts locally and emits `gen_ai.*` spans and metrics; it never exports
prompts, completions, tool arguments, or results.

**Scope.** This runbook covers the operator workflow: pin/install Splitrail,
configure `~/.splitrail.toml`, backfill history once, run the follower under
`launchd`, verify rows in Akosha, deduplicate agents that already emit their own
OTel, and roll back. No new Mahavishnu service is involved; Mahavishnu only
holds this runbook and the launcher script.

**Prerequisites.** `splitrail`, `curl`, `jq`, `launchctl`, and `lsof`. Akosha's
MCP port is `:8682`; its OTLP/HTTP receiver is `:4318` (`:4317` is gRPC and is
not used by Splitrail, which emits OTLP/HTTP JSON only).

______________________________________________________________________

## 1. Pin Splitrail 3.13.3

Splitrail **3.13.3** is the pinned version; it is the release whose `otel export`/`serve` JSON payload and config keys this runbook was verified against.

```bash
splitrail --version          # expect: splitrail 3.13.3
splitrail otel export --help
splitrail otel serve --help
```

On this macOS host the installed binary is `/usr/local/bin/splitrail`
(Mach-O x86_64), sha256:

```text
33491cd8808859bd9e69cfcc9a9cf328e9793dc45d3c260af4360e1a58d6d4e1
```

A release asset for another OS/architecture has a different checksum. Before
replacing the binary, verify the matching `v3.13.3` release artefact checksum
from `Piebald-AI/splitrail`; do not track a moving `latest` release. Splitrail
rejects protobuf and gRPC settings — only `http_json` / `http/json` protocols
are supported.

Confirm Akosha's OTLP/HTTP receiver is listening before configuring Splitrail:

```bash
lsof -nP -iTCP:4318 -sTCP:LISTEN
curl -sS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:4318/
```

A non-zero HTTP status (for example 404 or 405) is fine: it proves the HTTP
listener answers. Connection refused means Akosha is not running.

______________________________________________________________________

## 2. Configure `~/.splitrail.toml`

Initialize the config once, then edit it. Both the config and Splitrail state
should be owner-only (`0600`):

```bash
splitrail config init
chmod 600 ~/.splitrail.toml
```

Set `[otel]` to the local Akosha receiver and `http_json`, and price the MiniMax
models the fleet uses. `[models]` requires the `pricing`, `caching`, and
`is_estimated` fields; the verified shape is an externally tagged `Flat` (or
`Tiered`) pricing table:

```toml
[otel]
enabled = true
endpoint = "http://127.0.0.1:4318"
protocol = "http_json"
service_name = "splitrail"
include_tool_spans = false
# Display names, not analyzer keys. Set only when that agent already emits its
# own OTel to :4318 (see Deduplication below); otherwise leave empty.
exclude_analyzers = []
backfill_days = 7
max_batch_size = 512
interval_secs = 15
settle_secs = 0
timeout_secs = 30
max_retries = 3

[models."MiniMax-M3.1-Flash"]
pricing = { Flat = { input_per_1m = 0.3, output_per_1m = 1.2 } }
caching = "None"
is_estimated = false

[aliases]
"minimax-m3.1-flash" = "MiniMax-M3.1-Flash"
```

- **Prices above are placeholders for the schema example**, not billing truth.
  Replace `input_per_1m`/`output_per_1m` with the operator's MiniMax rates.
  Set `is_estimated = true` when the price is an estimate (Splitrail marks it
  `* = estimated pricing`).
- `[models]` keys match the exact model string Splitrail emits. Real dry-run
  warnings on this host included `MiniMax-M3.1-Flash`, `MiniMax-M3`,
  `minimax-m3.1-flash`, and `codex-auto-review`. Add a `[models."<name>"]`
  entry for each priced spelling, or map lowercase variants through `[aliases]`
  to a priced canonical name (verified: with the alias above, the
  `minimax-m3.1-flash` warning disappears).
- **Unknown models default to $0.** Splitrail warns `WARNING: Unknown model: <name>. Defaulting to $0.` and may omit `splitrail.cost.usd` entirely on an
  unpriced span. Configure pricing, or accept $0; non-zero cost assertions need
  a priced-model fixture/alias.
- `splitrail web` and `splitrail mcp` are local browser/MCP surfaces, not part
  of telemetry; leave them unused/disabled.
- Do not enable `[upload] auto_upload`; this workflow is local/operator only.

The **state file** records the export endpoint and a hash map of already-exported
transcript messages:

- macOS: `~/Library/Application Support/splitrail/otel-state.json`
- Linux: `~/.local/share/splitrail/otel-state.json` (platform data dir)

It is created mode `0644` by Splitrail; tighten it:

```bash
STATE_DIR="$HOME/Library/Application Support/splitrail"   # Linux: ~/.local/share/splitrail
chmod 700 "$STATE_DIR"
chmod 600 "$STATE_DIR/otel-state.json"
```

The file looks like `{"version":1,"endpoint":"http://127.0.0.1:4318/v1/traces","exported":{...}}`.
Re-running `splitrail otel export` against the same endpoint skips messages in
that map; Akosha's span substrate is also replay-idempotent (it dedupes on
span/row identity), so replaying a day is safe. Changing the endpoint changes
the `endpoint` field — expect a fresh export to the new collector. Do not delete
the state file unless you intend a full re-export; back it up first.

______________________________________________________________________

## 3. Dry-run inspection

Always inspect one batch before exporting to Akosha:

```bash
splitrail otel export --dry-run --pretty --days 7
```

Expect:

- `resourceSpans` with `service.name=splitrail`, `service.version=3.13.3`,
  `telemetry.sdk.*` — and **no `service.namespace`** (Akosha's JSON translator
  defaults it to `cli-tools` for `service.name=splitrail`; the allowlist is not
  widened).
- `invoke_agent <Analyzer>` spans with aggregate token counts and
  `chat <model>` leaf spans with `gen_ai.provider.name`,
  `gen_ai.request.model`, `gen_ai.response.model`,
  `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`,
  `gen_ai.usage.cache_read.input_tokens` / `cache_write` when present, and
  `splitrail.cost.usd` when the model is priced.
- No prompts, completions, tool arguments, or results.
- On a metrics capture (`splitrail otel export` without `--dry-run`), the
  metrics batch carries `gen_ai.client.token.usage` (histogram, unit
  `{token}`, attributes `gen_ai.token.type` = `input`/`output`/`cache_read`,
  `gen_ai.request.model`) and `splitrail.cost.usd` (sum, unit `USD`).
- `splitrail.cost.usd` rides on **both** the aggregate `invoke_agent` span and
  the leaf `chat` spans when priced; verification queries must filter leaf
  `chat` spans (`gen_ai.operation.name = 'chat'`) to avoid double counting.
- `WARNING: Unknown model: ... Defaulting to $0.` for any unpriced spelling.

______________________________________________________________________

## 4. One-shot backfill

Backfill history once, then run the follower:

```bash
splitrail otel export --endpoint http://127.0.0.1:4318 --days 7
```

- `--days 7` covers the last week; `--days 0` exports all history.
- A 7-day backfill in this environment produced **20 trace batches + 1 metrics
  batch (12,535 spans)** over loopback and finished in seconds. Larger `--days 0` histories can take longer: `max_batch_size = 512`, `timeout_secs = 30`
  per request, `max_retries = 3`. Run it in a terminal or redirect
  stdout/stderr if it will run long.
- Splitrail sends traces to `/v1/traces` and one metrics batch to `/v1/metrics`
  (JSON). Check `akosha_otlp_http_body_undecodable_total` does not increase.
- Re-running the backfill is idempotent: Splitrail skips exported messages in
  `otel-state.json`, and Akosha dedupes anyway.

**Retention note.** `spans_substrate` retains 14 days by default
(`spans_substrate.retention_days`) and `_dlq_rows` 24 hours. Retention filters
on the receiver's `received_at_unix_nano`, so backfilled history lives 14 days
from ingest, not from the original span time. The substrate is in-memory with a
1 GB limit; rows are liveness evidence, not a billing ledger. Estimated cost is
Splitrail's estimate, not billing truth.

______________________________________________________________________

## 5. Follower under `launchd`

Use the launcher in Mahavishnu, which refuses to start when Splitrail is
missing or the endpoint is not listening:

```bash
~/Projects/mahavishnu/scripts/splitrail_otel_follower.sh
# or explicitly: ~/Projects/mahavishnu/scripts/splitrail_otel_follower.sh http://127.0.0.1:4318
```

The script runs `splitrail otel serve --endpoint "$ENDPOINT"`. `serve`
backfills existing history first unless `--no-backfill` is passed; use
`splitrail otel serve --no-backfill` (or `--days 0`) if the initial sweep is
not wanted.

Install it as a LaunchAgent with **KeepAlive** and a named stderr log:

```bash
mkdir -p "$HOME/.local/state/splitrail" "$HOME/Library/LaunchAgents"
PLIST="$HOME/Library/LaunchAgents/com.bodai.splitrail-otel-follower.plist"

cat > "$PLIST" <<PLIST_EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>com.bodai.splitrail-otel-follower</string>
  <key>ProgramArguments</key>
  <array>
    <string>/usr/bin/env</string>
    <string>bash</string>
    <string>$HOME/Projects/mahavishnu/scripts/splitrail_otel_follower.sh</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>30</integer>
  <key>StandardOutPath</key><string>$HOME/.local/state/splitrail/otel-follower.out</string>
  <key>StandardErrorPath</key><string>$HOME/.local/state/splitrail/otel-follower.err</string>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key><string>/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin</string>
  </dict>
</dict>
</plist>
PLIST_EOF

launchctl bootout gui/$(id -u) "$PLIST" 2>/dev/null || true
launchctl bootstrap gui/$(id -u) "$PLIST"
launchctl kickstart -k gui/$(id -u)/com.bodai.splitrail-otel-follower
launchctl print gui/$(id -u)/com.bodai.splitrail-otel-follower | head -20
tail -f "$HOME/.local/state/splitrail/otel-follower.err"
```

Stop/uninstall:

```bash
launchctl bootout gui/$(id -u) "$HOME/Library/LaunchAgents/com.bodai.splitrail-otel-follower.plist"
```

The follower continues after restart (`KeepAlive=true`), using
`~/.splitrail.toml` and `otel-state.json`; if Akosha is down at startup the launcher exits
with a clear error and launchd retries after `ThrottleInterval`; once running,
`splitrail otel serve` retries the endpoint itself. No new
Mahavishnu service is required.

______________________________________________________________________

## 6. Verify rows and cost in Akosha

**Health/metrics first** (must not show decode failures):

```bash
curl -fsS http://localhost:8682/metrics \
  | grep -E '^akosha_otlp_(spans_(received|inserted|rejected)_total|http_body_undecodable_total|resource_rejected_total)'
```

- `akosha_otlp_http_body_undecodable_total` is unlabeled and shared by both
  routes. **Alert if `increase(akosha_otlp_http_body_undecodable_total[5m]) > 0`**; with a valid Splitrail JSON export it must stay flat.
- `akosha_otlp_resource_rejected_total` (labels `reason`) must not rise for
  the Splitrail export; its `service.namespace` is defaulted to `cli-tools`.

**Read path / query.** Akosha's MCP read tool is `akosha_search_spans`
(`service_name`, `service_namespace`, `since_unix_nano`, `limit`, `cursor`):

```text
mcp__akosha__akosha_search_spans(service_name="splitrail",
                                 service_namespace="cli-tools",
                                 limit=10)
```

Rows should show `has_gen_ai_attrs=true`, `gen_ai_request_model`,
`gen_ai_usage_input_tokens`, `gen_ai_usage_output_tokens`, and
`gen_ai_usage_cost` (mapped from `splitrail.cost.usd`; `gen_ai.usage.cost`
wins when both exist).

For SQL over `spans_substrate` (the same read-path query shape used by
`SpanQuery`), filter to **leaf `chat` spans** to avoid double counting the
`invoke_agent` aggregate spans:

```sql
SELECT count(*) AS chat_spans,
       sum(gen_ai_usage_input_tokens)  AS input_tokens,
       sum(gen_ai_usage_output_tokens) AS output_tokens,
       sum(gen_ai_usage_cost)          AS cost_usd
FROM spans_substrate
WHERE service_name = 'splitrail'
  AND has_gen_ai_attrs
  AND json_extract_string(attributes, '$."gen_ai.operation.name"') = 'chat';
```

(Note the quoted JSON key: `gen_ai.operation.name` contains dots, so the path
is `'$."gen_ai.operation.name"'`.)

**Freshness alert.** Alert when there is **no `service.name=splitrail`
`has_gen_ai_attrs` row in the last 15 minutes** during active agent use
(follower `interval_secs = 15`, `settle_secs = 0`):

```sql
SELECT max(received_at_unix_nano)
FROM spans_substrate
WHERE service_name = 'splitrail' AND has_gen_ai_attrs;
```

or, over MCP, `akosha_search_spans(service_name="splitrail", since_unix_nano=<now - 15 min in ns>, limit=1)` returning `[]`. The Prometheus
receiver counters are not labeled by service, so pair this freshness query with
the follower's stderr log / `launchctl print` state rather than a per-service
PromQL series.

**Cost sanity.** `cost_usd` is non-zero only on priced models/aliases. If all
rows are `$0`, check the dry-run warning list and configure `[models]` /
`[aliases]` (Section 2). Unpriced models omit `splitrail.cost.usd` (and its
metric), not a zero attribute.

______________________________________________________________________

## 7. Deduplication and `exclude_analyzers`

Claude Code (and some other agents) may already emit their own OTel spans to
Akosha. Pick one source per agent to avoid double counting totals:

- To count an agent **only through Splitrail**, stop/disable that agent's own
  OTel exporter.
- To keep the agent's own OTel and skip it in Splitrail, add its **display
  name** (not internal key) to `[otel].exclude_analyzers`, for example
  `exclude_analyzers = ["Claude Code"]`. Analyze names are the same strings
  used by `splitrail otel export --analyzer "Claude Code"` and shown in
  `splitrail otel export --dry-run --pretty --days 7`.
- Verify the change with the dry-run: the excluded analyzer's
  `splitrail.analyzer` value (`"Claude Code"`) should disappear, and the
  remaining export should still show `gen_ai.*`/`splitrail.cost.usd`.
- Splitrail rows land under `service_name='splitrail'`; self-instrumented
  agent rows land under their own service name. Summing both without either
  disabling one or excluding it is the double-count path.

______________________________________________________________________

## 8. Rollback / fallback

- Stop the follower with `launchctl bootout ...` and remove the plist if
  retiring it.
- If `akosha_otlp_http_body_undecodable_total` rises while exporting JSON: check
  the client's `Content-Type` is `application/json` (with optional `; charset`),
  inspect the Akosha receiver log for `akosha.otlp_receiver.http_body_undecodable`
  (metrics lines carry `signal=metrics`), and revert the JSON receiver path if
  needed (the existing protobuf path is untouched). Rejected rows
  remain diagnosable in `_dlq_rows` for 24h (`row_json` carries the raw
  attributes).
- If Splitrail export fails, stop the follower and use the local fallback
  `splitrail stats --json`.

______________________________________________________________________

## Evidence and related docs

- Akosha receiver: `akosha/observability/otlp_receiver.py` (OTLP/HTTP JSON
  decoder, hex-ID translation, Splitrail namespace default, `splitrail.cost.usd`
  -> `gen_ai_usage_cost`), tests in
  `tests/unit/observability/test_otlp_receiver.py` and
  `test_otlp_metrics_receiver.py`, fixtures under `tests/fixtures/otlp/`.
  Run them with:
  `cd ~/Projects/akosha && uv run pytest tests/unit/observability/test_otlp_receiver.py tests/unit/observability/test_otlp_metrics_receiver.py -q`
- Akosha docs: `akosha/docs/ops/OTEL_RETENTION.md` (retention horizons, DLQ),
  `akosha/docs/ops/OTEL_TEMPO_HOOK.md`.
- Mahavishnu docs: `docs/runbooks/OTEL_HEARTBEAT.md` (span producer heartbeat),
  `docs/decisions/2026-11-16-no-grpc-in-forking-processes.md` (HTTP/protobuf
  default; `:4317` gRPC unchanged), `docs/specs/2026-10-19-bodai-substrate-otel-v7.md`.
- Launcher: `scripts/splitrail_otel_follower.sh`.
