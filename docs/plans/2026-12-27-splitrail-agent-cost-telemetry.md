---
status: active
role: implementation
kind: plan
date: 2026-12-27
last_reviewed: 2026-12-29
superseded_by:
blocks_on: []
authorization: authorized
topic: agent-cost-telemetry
title: "Splitrail agent token/cost telemetry into the Akosha OTel substrate"
related:
  - docs/specs/2026-10-19-bodai-substrate-otel-v7.md
  - docs/decisions/2026-11-16-no-grpc-in-forking-processes.md
  - docs/plans/2026-12-27-mcpsnoop-mcp-traffic-debugging.md
review:
  - 2026-12-27: final two-agent review (implementation-readiness + adversarial technical/security) — findings propagated into phases/validation
  - 2026-12-27: second-round multi-agent review (sqlite-specialist, security-auditor, backend-developer, observability-incident-lead, mcp-integration-expert lenses + random data-retention-specialist generalist) — findings reconciled
  - 2026-12-27: independent structure/contract review — findings reconciled
  - 2026-12-27: independent technical/security review — findings reconciled
requirements:
  - id: REQ-SPLITRAIL-001
    title: "Akosha's OTLP/HTTP receiver accepts OTLP/HTTP JSON trace and metric payloads (with hex trace/span IDs preserved as bytes) as well as protobuf"
    implementation_repo: akosha
  - id: REQ-SPLITRAIL-002
    title: "Splitrail gen_ai attributes and splitrail.cost.usd map to Akosha's gen_ai span columns and substrate cost data, with pricing configured for MiniMax models"
    implementation_repo: akosha
  - id: REQ-SPLITRAIL-003
    implementation_repo: akosha
    title: "Splitrail 3.13.3+ backfill/follower export is configured and documented against the local substrate with pricing, health verification, and deduplication guidance"
  - id: REQ-SPLITRAIL-004
    implementation_repo: akosha
    title: "Synthetic splitrail JSON payloads (including trace/span ID length) and receiver mapping are covered by tests and operator runbook links"
---

# Splitrail agent token/cost telemetry into the Akosha OTel substrate

## 1. Outcome

Coding-agent token and cost usage from Claude Code, Codex CLI, and the
other harnesses Splitrail reads is exported as OTel `gen_ai.*` spans and
metrics into Akosha's OTLP/HTTP receiver on `:4318`. Akosha accepts both
protobuf and OTLP/HTTP JSON (Splitrail's only supported export encoding),
stores the mapped `gen_ai_*` row columns including cost, and the operator
has a documented backfill + follower workflow with a verification query.

Success signal: an OTLP/HTTP JSON splitrail payload (synthetic fixture and
a real `splitrail otel export --dry-run --pretty` payload) ingests into
Akosha without `http_body_undecodable`, rows with
`has_gen_ai_attrs=true` and `gen_ai_usage_cost` are queryable, and a
running `splitrail otel serve` follower continues exporting after restart.

## 2. Goals

1. Support OTLP/HTTP JSON in Akosha's receiver for `/v1/traces` and
   `/v1/metrics` alongside existing protobuf handling.
2. Map Splitrail's `splitrail.cost.usd` into Akosha's
   `gen_ai_usage_cost` column and preserve `gen_ai.*` token/model fields.
3. Configure/run Splitrail 3.13.3+ backfill and follower export against
   `http://127.0.0.1:4318`, with deduplication guidance for agents that
   already emit their own OTel (e.g. Claude Code).
4. Add receiver/mapping tests and an operator runbook.

## 3. Non-Goals

- No new Splitrail cloud/sync integration; local/operator run only.
- No new Akosha dashboard or alert in this plan beyond a verification
  query/runbook (Replacing Codeburn/other tools is out of scope).
- No gRPC OTLP path changes (the substrate keeps HTTP/protobuf default and
  the no-grpc-in-forking-processes rule).
- No codeburn integration and no agent harness analyzer written here for
  Pax (`pydantic-ai-pax`); Splitrail's supported analyzers are used as-is.
- No schema redesign of Akosha's substrate tables.

## 4. Current Findings

- Splitrail (README `Piebald-AI/splitrail`): installed `splitrail --version` reports **3.13.3** with `splitrail otel export`/`serve`
  present; `~/.splitrail.toml` does not exist yet (`splitrail config show`
  reports no file — run `splitrail config init` first). It emits `gen_ai.*`
  traces and metrics over **OTLP/HTTP JSON only** ("Only `http_json` and
  `http/json` protocols are supported; protobuf and gRPC settings are
  rejected"). It emits token attributes
  `gen_ai.usage.{input,output,cache_read,cache_write}.input_tokens`, cost
  attribute/metric `splitrail.cost.usd`, and `invoke_agent`/`chat`/
  `execute_tool` spans; it never exports prompts/completions/tool
  arguments/results. **Pricing gap:** `splitrail otel export --dry-run`
  warns `Unknown model: MiniMax-M3.1-Flash. Defaulting to $0` (also
  `minimax-m3.1-flash`, `MiniMax-M3`, `codex-auto-review`), so cost is 0
  for the fleet's MiniMax routing until `[models]` pricing/aliases are
  configured. Trace/span IDs in Splitrail JSON are hex strings, not
  base64 bytes. Configuration is `~/.splitrail.toml`; CLI also offers
  `splitrail stats --json`, `splitrail mcp`, `splitrail web`.
- Akosha `akosha/observability/otlp_receiver.py`: HTTP routes on
  `127.0.0.1:<http_port>` (`/v1/traces`, `/v1/metrics`) use
  `_handle_http` (traces) and `_handle_metrics_http` (metrics), currently
  calling `ParseFromString(body)` (protobuf only). The traces route
  currently discards the handler result and returns an empty
  `application/x-protobuf` response; metrics serializes a protobuf
  response. Malformed bodies log `akosha.otlp_receiver.http_body_undecodable`
  on traces and `akosha.otlp_metrics.http_body_undecodable` on metrics
  (metric `http_body_undecodable_total`).
- Akosha span row mapping (`otlp_receiver.py` around lines 1985-2020)
  already maps `gen_ai.provider.name`, `gen_ai.request.model`,
  `gen_ai.response.model`, `gen_ai.usage.input_tokens`,
  `gen_ai.usage.output_tokens` into their columns and reads
  `gen_ai.usage.cost` into `gen_ai_usage_cost` with
  `has_gen_ai_attrs`; Splitrail's cost key is `splitrail.cost.usd`, so
  cost currently would be `None` without a mapping.
- Bodai OTel rules: `docs/decisions/2026-11-16-no-grpc-in-forking-processes.md`
  (HTTP/protobuf default; no gRPC in forking Mahavishnu processes); Akosha
  owns `:4317`/`:4318`.
- Akosha also runs the **OTLP/gRPC receiver** on `127.0.0.1:4317`
  (`otlp_receiver.py:_start_grpc`, with `_TraceServiceServicer` and
  `_MetricsServiceServicer` forwarding to `_handle_batch` /
  `_handle_metrics_batch`; both signals share the port;
  `opentelemetry-exporter-otlp-proto-grpc>=1.27` is a dependency). gRPC
  would avoid JSON decoding and hex-ID conversion entirely, but Splitrail
  only emits OTLP/HTTP JSON (`Only http_json and http/json protocols are supported; protobuf and gRPC settings are rejected` — Splitrail README),
  so direct gRPC is not available today. Alternatives are (a) an OTel
  collector/Alloy JSON→gRPC bridge forwarding to `:4317`, which avoids
  Akosha JSON decode but adds a collector process, or (b) a Splitrail
  fork/upstream change adding protobuf/gRPC. This plan chooses the
  Akosha HTTP JSON receiver (no new process; also serves future HTTP/JSON
  producers) and leaves `:4317` as the clean switch once Splitrail emits
  protobuf/gRPC or a collector is already deployed.

## 4.5 Requirements

Mirror of frontmatter: `REQ-SPLITRAIL-001` (Akosha JSON receiver),
`REQ-SPLITRAIL-002` (cost/gen_ai mapping), `REQ-SPLITRAIL-003`
(Splitrail operator workflow/docs), `REQ-SPLITRAIL-004` (tests/runbook).

## 4.6 Second-round review corrections (binding)

- **P0 — service.namespace gate:** Splitrail 3.13.3 dry-run emits only `service.name`, `service.version`, `telemetry.sdk.*`; Akosha requires `service_namespace` in REQUIRED_FIELDS, allowlists only `{"bodai","cli-tools"}` in `resource_validator.py:104`/`config.py:679-683`, and quarantines missing/other namespaces to DLQ. Phase 1/2 must set/default `service.namespace` for Splitrail (e.g. translator sets `service.namespace="cli-tools"` when absent and `service.name=="splitrail"` (prefer existing allowlist over widening; if adding `splitrail`, update `resource_validator.py:104`, `config.py:679-683`, and docstring)), build the fixture from the real dry-run payload, and assert rows inserted with rejected=0 and `akosha_otlp_resource_rejected_total`/DLQ not rising.
- **JSON decoding:** convert hex `traceId`/`spanId`/`parentSpanId` in traces and metric exemplars to base64 `str` for `json_format.ParseDict` (or populate fields after parse) after validating 32/16 hex chars; assert 16/8-byte round-trip; catch `json.JSONDecodeError`, `UnicodeDecodeError`, `json_format.ParseError`, and `ValueError` as undecodable (existing zero-count 200 + log/counter), never 500. Add fixtures for a metric exemplar and malformed hex.
- **Cost:** cost attribute may be omitted at $0 and the carrier span (`chat` vs `invoke_agent`) is unspecified; pin the carrier and omission from a real fixture. Add `_as_cost` (finite, >=0; rejects NaN/inf/negative/string) and use it for both `gen_ai.usage.cost` (currently stored raw) and `splitrail.cost.usd`; reject NaN/inf/negative/string; define precedence. Verify Splitrail config keys via `splitrail config init` in a temp HOME (no `~/.splitrail.toml` exists yet) and document MiniMax unknown models default $0.
- **Token counts/router:** filter verification queries to leaf `gen_ai.operation.name='chat'` spans to avoid double counting; pin actual metrics names from a captured fixture (not unverified).
- **HTTP handler contract:** change route closures to pass `request.headers.get("content-type")` to `_handle_http`/`_handle_metrics_http` (optional param to preserve positional tests); parse content-type params and default unknown to protobuf; return JSON `{}` for JSON traces and JSON-serialized metrics response with `application/json`; trace route must stop discarding handler result. Add body-size cap (16 MiB → 413) to JSON path.
- **Metrics/rollback/liveness:** actual counter is `akosha_otlp_http_body_undecodable_total` (unlabeled, shared by routes) — either add `signal="traces|metrics"` label + corrected help text or drop alert wording; use exact name and threshold in runbook. Add launchd KeepAlive + named stderr log and a freshness alert ("no service.name=splitrail gen_ai rows in N minutes"); runbook notes Akosha spans retention 14 days/DLQ 24h, backfill duration/timeout, replay idempotence via re-running `splitrail otel export --days N`, and `exclude_analyzers` uses display names. Pin Splitrail 3.13.3 exact release/checksum, 0600 config/state, `web`/`mcp` disabled.

## 5. Implementation Phases

### Phase 1: Akosha OTLP/HTTP JSON receiver support

**Goal:** `/v1/traces` and `/v1/metrics` accept OTLP/HTTP JSON payloads
from Splitrail in addition to protobuf.

**Tasks (in `~/Projects/akosha`):**

- Final-review propagation: map `service.name=="splitrail"` to `service.namespace="cli-tools"` (prefer no allowlist widening; else update `resource_validator.py`/`config.py` + docstring), build fixture from real dry-run, assert rejected=0 and resource_rejected/DLQ not rising; convert hex IDs to base64 str for ParseDict (or populate post-parse), catch `JSONDecodeError`/`UnicodeDecodeError`/`ParseError`/`ValueError`, enforce 16 MiB cap before content-type dispatch on both routes; pass content-type into handlers; fixtures for metric exemplar + malformed hex.
- In `akosha/observability/otlp_receiver.py`, parse `Content-Type` (with
  parameters such as `; charset=utf-8`) and dispatch:
  `application/x-protobuf`/`application/protobuf` → existing
  `ParseFromString`; `application/json` → decode with a small OTLP-JSON
  translator before protobuf conversion: convert hex
  `traceId`/`spanId`/`parentSpanId` strings to `bytes.fromhex` (protobuf
  JSON would treat them as base64 and produce 24-byte/12-byte IDs), then
  `json_format.ParseDict(..., ignore_unknown_fields=True)` into
  `ExportTraceServiceRequest`/`ExportMetricsServiceRequest`; then run the
  same `_handle_batch` (traces) or metrics batch path. Pin a fixture test
  asserting `len(trace_id) == 16` and `trace_id.hex()` equals the source
  hex. Unknown content types default to the existing protobuf path.
- Preserve existing malformed-body semantics: undecodable JSON logs the
  route's existing message (`akosha.otlp_receiver.http_body_undecodable`
  for traces, `akosha.otlp_metrics.http_body_undecodable` for metrics)
  and returns the same zero-count shape; do not 4xx a payload that cannot
  parse (existing rationale in `_handle_http` docstring).
- Return a response in the request encoding: JSON `{}` with
  `application/json` for JSON traces, JSON-serialized metrics response
  for JSON metrics, protobuf as today otherwise; do not change gRPC
  behavior.
- Add tests in `~/Projects/akosha/tests/unit/observability/test_otlp_receiver.py`
  using a synthetic OTLP JSON `ExportTraceServiceRequest` and metrics
  payload: valid JSON ingests; hex IDs round-trip to 16/8 bytes; protobuf
  path unchanged; invalid JSON logs/returns counts as today; response
  media type matches.

**Exit criteria:** Akosha receiver tests pass for protobuf and JSON on
both routes; a `curl`/httpx POST of a Splitrail-shaped JSON trace payload
returns 200 and produces rows with `gen_ai_*` attributes.

#### Integration Contract

- **Triggered from:** HTTP `POST /v1/traces` and `/v1/metrics` handlers in
  `akosha/observability/otlp_receiver.py` (`_start_http` Starlette routes),
  called by `splitrail otel export/serve`.
- **Returns to / updates:** `_handle_http` (traces) / `_handle_metrics_http`
  (metrics) → existing `_handle_batch` / metrics batch → Akosha's
  HotStore/substrate tables; response body/media type back to the exporter.
- **Demonstrable by:** `uv run pytest tests/unit/observability/test_otlp_receiver.py -q`
  (or the repo's OTLP receiver test module) with new JSON cases, plus a
  local POST of a Splitrail JSON sample returning 200.
- **Rollback signal:** `akosha_otlp_http_body_undecodable_total`
  increasing for `application/json` payloads, or `has_gen_ai_attrs` rows
  staying zero after a valid export — revert the JSON dispatch.
- **Observability added:** content-type-aware receiver branch logging
  (`akosha.otlp_receiver.http_body_undecodable` on failure, existing
  received/inserted/rejected metrics on success); tests assert JSON path
  metrics/rows.
- **Fulfils:** `REQ-SPLITRAIL-001`
- **Code markers:** `# req: REQ-SPLITRAIL-001` on the JSON dispatch and
  tests.

### Phase 2: Splitrail cost and gen_ai mapping in Akosha

**Goal:** Splitrail spans/metrics land with full token + cost meaning.

**Tasks (in `~/Projects/akosha`):**

- Final-review propagation: add `_as_cost` helper (finite >=0) and use for both `gen_ai.usage.cost` and `splitrail.cost.usd`; pin cost carrier span/omission from real fixture; filter leaf `chat` spans in verification; pin metric names from captured fixture.
- In the span attribute mapping in `otlp_receiver.py`, when
  `gen_ai.usage.cost` is absent, read `splitrail.cost.usd` through
  add `_as_cost` (finite, >=0; rejects NaN/inf/negative/string) and use it, store as `gen_ai_usage_cost`, and
  include it in `has_gen_ai_attrs` when it is the only gen_ai attr. Keep
  `gen_ai.usage.cost` precedence if both exist.
- Verify `gen_ai.usage.{input,output}_tokens` and request/response model
  attributes from Splitrail's `chat` spans map into the existing columns;
  ensure `invoke_agent`/`execute_tool` spans without model/token attrs
  still follow existing validation/default rules. Remember Splitrail
  emits token aggregates on `invoke_agent` as well as child `chat` spans:
  verification queries must filter leaf `chat` spans (e.g.
  `gen_ai.operation.name = 'chat'` / leaf-operation filter) to avoid
  double counting.
- Check metrics from Splitrail: pin actual metric names from a captured
  fixture (do not assume `gen_ai.client.token.usage`/delta semantics until
  verified); at minimum confirm they parse and store via the existing
  metrics receiver, and add an attribute pass-through mapping only if
  needed rather than a schema change.
- Add tests with synthetic Splitrail span attributes: cost maps when only
  `splitrail.cost.usd` is present (non-zero on a priced fixture model);
  `gen_ai.usage.cost` wins when both exist; token/model columns populate;
  `has_gen_ai_attrs` true; malformed/NaN/negative cost rejected/ignored
  consistently.

**Exit criteria:** a synthetic Splitrail JSON payload inserts span rows
with `has_gen_ai_attrs=true`, expected token counts, and a cost equal to
`splitrail.cost.usd`; metrics payloads parse/stored without
`http_body_undecodable`.

#### Integration Contract

- **Triggered from:** the Akosha OTLP receiver JSON/protobuf batch path
  when Splitrail exports (`splitrail otel export --dry-run` or real
  payload; the span mapper).
- **Returns to / updates:** Akosha substrate span rows (`gen_ai_*`
  columns, `has_gen_ai_attrs`, `gen_ai_usage_cost`) and metrics storage.
- **Demonstrable by:** a new Akosha receiver test named
  `test_splitrail_cost_attribute_maps_to_gen_ai_usage_cost` plus a live
  `splitrail otel export --endpoint http://127.0.0.1:4318 --days 1` then
  query showing non-zero gen_ai rows.
- **Rollback signal:** zero `has_gen_ai_attrs` rows after a known export,
  or DLQ rejections (`row_json` contains Splitrail attrs) — revert mapper
  change and keep raw attributes in DLQ for diagnosis.
- **Observability added:** existing span metrics and DLQ rows capture
  rejections; tests cover cost mapping precedence.
- **Fulfils:** `REQ-SPLITRAIL-002`
- **Code markers:** `# req: REQ-SPLITRAIL-002` on the mapping and tests.

### Phase 3: Splitrail configuration, backfill, and follower workflow

**Goal:** the operator can install/upgrade Splitrail, backfill history,
and keep the follower running with verification and deduplication.

**Tasks:**

- Final-review propagation: init config in temp HOME to verify keys; pin Splitrail 3.13.3 exact release/checksum, 0600 config/state, disable `web`/`mcp`; launchd KeepAlive + named stderr log + freshness alert; runbook notes 14-day span/DLQ 24h retention, backfill duration, replay idempotence, display-name `exclude_analyzers`.
- Verify Splitrail is 3.13.3+ (`splitrail --version`, `splitrail otel --help`; already upgraded in this environment) and initialize config
  with `splitrail config init` since `~/.splitrail.toml` is absent today.
- Configure `~/.splitrail.toml` `[otel]` (`endpoint = "http://127.0.0.1:4318"`, `service_name = "splitrail"`, `enabled`
  semantics follower vs TUI-only, `backfill_days`) and `[models]`
  pricing/aliases for MiniMax models (`MiniMax-M3.1-Flash`,
  `minimax-m3.1-flash`, `MiniMax-M3`, etc.) or explicitly document that
  unpriced models report $0 and require a priced-model acceptance fixture;
  configure `exclude_analyzers = ["Claude Code"]` (display-name match —
  verify with `splitrail otel export --dry-run --pretty --days 7`) when
  Claude Code already emits its own OTLP telemetry to `:4318`.
- Add an operator runbook section (e.g. docs/runbooks or the MCP/Otel docs)
  with steps: (1) dry-run inspect, (2) one-shot backfill `splitrail otel export --endpoint http://127.0.0.1:4318`, (3) follower `splitrail otel serve` as a background/launchd-managed process (no new Mahavishnu
  service required), (4) health verification via Akosha query/MCP showing
  `gen_ai_*` rows and `splitrail.cost.usd`, (5) dedupe guidance and
  `exclude_analyzers`.
- Optionally add a tiny launcher script/wrapper under `scripts/` that
  checks the target endpoint is listening before starting `splitrail otel serve` (no daemon inside Mahavishnu; prints clear errors).
- Verify the existing Akosha health/metrics surfaces report no errors and
  document the splitrail state file (`splitrail/otel-state.json`)
  behaviour when pointing at a different collector.

**Exit criteria:** a fresh reader can follow the runbook to backfill and
run the follower; verification query shows gen_ai/cost rows; no duplicate
Claude Code counts under the documented config; no runtime dependency
added to Mahavishnu.

#### Integration Contract

- **Triggered from:** operator commands `splitrail otel export` /
  `splitrail otel serve` (optionally via a documented `scripts/`
  wrapper) targeting `http://127.0.0.1:4318`.
- **Returns to / updates:** Akosha OTLP receiver on `:4318`; Splitrail's
  own `~/.splitrail.toml` and `otel-state.json`; runbook/docs files.
- **Demonstrable by:** `splitrail otel export --dry-run --pretty --days 7`
  output showing `gen_ai.*`/`splitrail.cost.usd`, then a real export and
  an Akosha query returning rows with `has_gen_ai_attrs=true` and
  non-zero cost on a priced model/configured alias (a priced-model
  fixture is required; MiniMax unknown models alone report 0 until
  pricing is configured), filtered to leaf `chat` spans.
- **Rollback signal:** `akosha_otlp_http_body_undecodable_total`
  or Splitrail export errors; health feed shows metrics substrate
  unusable; stop the follower and use `splitrail stats --json` as the
  local fallback.
- **Observability added:** Akosha gen_ai rows and existing OTLP receiver
  metrics; runbook verification query; documented Splitrail state file.
- **Fulfils:** `REQ-SPLITRAIL-003`
- **Code markers:** `# req: REQ-SPLITRAIL-003` on the wrapper script/docs
  checks if added.

### Phase 4: Tests, docs, and verification coverage

**Goal:** the integration is pinned and discoverable.

**Tasks:**

- Final-review propagation: use Akosha receiver/fixture tests for demonstration (not mcpsnoop docs test); add doc-link audit; mark Splitrail requirements with `implementation_repo: akosha`.
- Check in a small synthetic Splitrail OTLP JSON fixture (traces + metrics,
  no prompts/secrets, including hex trace/span IDs) at
  `~/Projects/akosha/tests/fixtures/otlp/splitrail_trace.json` and use it
  in the receiver tests; add an end-to-end test through `_handle_http`
  asserting inserted rows and byte lengths of IDs.
- Update the OTel substrate/MCP docs references with the Splitrail
  section (new `docs/runbooks/SPLITRAIL_AGENT_COST_TELEMETRY.md` in
  Mahavishnu) and link it from the Akosha/Mahavishnu observability docs.
- Run the Akosha receiver test suite, relevant quality gates, and a live
  verification sequence; record commands/evidence in the plan or PR.

**Exit criteria:** the fixture and tests pass in Akosha; docs link
correctly; live verification has evidence; no other metrics contracts
change.

#### Integration Contract

- **Triggered from:** Akosha pytest suite and the operator runbook's
  verification commands.
- **Returns to / updates:** Akosha test fixtures/tests and docs sections
  (OTel/MCP runbooks).
- **Demonstrable by:** `uv run pytest tests/unit/observability/test_otlp_receiver.py -q`
  (in Akosha) and `uv run pytest tests/unit/observability/test_otlp_receiver.py -q`
  plus doc/frontmatter checks for the runbook link.
- **Rollback signal:** receiver test failures or doc/index audit
  failures; no runtime behavior change beyond phases 1-2.
- **Observability added:** verification query/runbook evidence and
  fixture assertions.
- **Fulfils:** `REQ-SPLITRAIL-004`
- **Code markers:** `# req: REQ-SPLITRAIL-004` on the fixture-driven test.

## 6. Required Code Changes

In `~/Projects/akosha`:

- [x] `akosha/observability/otlp_receiver.py` — content-type-aware JSON
  decode for `/v1/traces` and `/v1/metrics`; splitrail cost mapping;
  response media type.
- [x] Akosha OTLP receiver tests (existing module) — JSON/protobuf cases,
  synthetic splitrail fixture, cost precedence, metrics parse.

In `~/Projects/mahavishnu`:

- [ ] `docs/runbooks/SPLITRAIL_AGENT_COST_TELEMETRY.md` (new) for
  Splitrail config/backfill/follower/verification/dedupe/pricing; optional
  launcher script under `scripts/`; link from observability docs.

## 7. Validation Matrix

| Tool / command | Expected outcome | Evidence |
|---|---|---|
| `curl -sS -X POST -H 'Content-Type: application/json' --data @~/Projects/akosha/tests/fixtures/otlp/splitrail_trace.json http://127.0.0.1:4318/v1/traces` | HTTP 200, JSON response, rows inserted (no undecodable metric), trace ID 16 bytes | command output |
| Akosha receiver pytest (`cd ~/Projects/akosha && uv run pytest tests/unit/observability/test_otlp_receiver.py -q`) | protobuf + JSON + hex-ID + splitrail cost tests pass | test output |
| `splitrail otel export --dry-run --pretty --days 7` (3.13.3+) | shows `gen_ai.*` and `splitrail.cost.usd`, no prompts; note $0 unknown-model warnings | CLI output |
| `splitrail otel export --endpoint http://127.0.0.1:4318 --days 1` + leaf `chat`-span query | exit 0; Akosha query shows `has_gen_ai_attrs=true` + non-zero cost on a priced model/alias | CLI + query |
| Akosha query/health check after export | no `http_body_undecodable_total` increase; gen_ai rows present | metrics output |

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| Splitrail JSON shape differs from canonical OTLP JSON (field casing/json mapping) | Medium | Use `json_format.ParseDict` and test against a real `splitrail otel export --dry-run --pretty` payload; support both lowerCamelCase and snake_case via protobuf JsonFormat tolerance. |
| Metrics path needs more than trace mapping (delta histogram semantics) | Medium | Confirm parse/storage first; add only attribute mapping if needed, avoid schema changes; document unsupported metric behavior. |
| Duplicate accounting when Claude Code emits its own OTel | Medium | Document `exclude_analyzers = ["Claude Code"]` and verify sums before/after; prefer Splitrail for agents that do not self-instrument. |
| Receiver rejects/hides bad payloads | Medium | Keep DLQ logging and zero-count response; add tests for malformed JSON; alert on `akosha_otlp_http_body_undecodable_total` (optionally label by signal). |
| MiniMax models price at $0 in Splitrail unknown-model default | High | Configure `[models]` pricing/aliases and require a priced-model fixture for non-zero cost assertions; document that unknown models default to $0. |
| JSON trace/span IDs mis-decoded as base64 | High | Convert hex IDs to base64 `str` for `json_format.ParseDict` (or populate fields after parse); fixture test asserts 16/8-byte IDs and hex round-trip. |
| Splitrail model/price changes | Low | Cost is whatever Splitrail exports; document that estimates carry `ai.cost_estimated` semantics and are not billing truth. |

## 9. Decision Rule

Done when an OTLP/HTTP JSON Splitrail export is accepted by Akosha and
lands with correct hex trace/span IDs, token columns, and non-zero cost
on a priced model (MiniMax pricing configured or fixture-priced), and the
runbook lets an operator backfill and run the follower. If scope must be
cut, defer metrics-path mapping and keep trace span ingestion
(cost/tokens/ID fidelity) intact. If Splitrail adds protobuf/gRPC export
or an OTel collector is available, switch the endpoint to Akosha's
existing `:4317` gRPC receiver and retire the HTTP JSON decode path.
