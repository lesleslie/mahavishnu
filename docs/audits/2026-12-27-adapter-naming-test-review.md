# Adapter Naming Test Review — 2026-12-27

This ledger records the Plan #6 Phase 5.4 decision for every test module
in the naming audit review list after the Phase 6/7 renames.

## Summary

| Repo | Renamed/moved in Phase 5.4 | Remaining kept decisions |
|---|---:|---:|
| mahavishnu | 5 files (2 paths left the review list; 3 retain adapter in the name) | 14 (one deleted in the Phase 5.3 promotion) |
| session-buddy | 0 | 2 |
| crackerjack | 5 renamed + 1 orphan removed | 4 |
| oneiric | 20 moved/renamed | 103 |
| fastblocks | 85 moved/renamed | 3 |
| splashstand | 0 | 1 |

Earlier Phase 6/7 moves also renamed test paths wholesale where the subject
directory moved (crackerjack languages, fastblocks package-root providers,
oneiric observability, and session-buddy stores). The decision for each
remaining review item is recorded below.

## Kept-review-item decisions

### mahavishnu (15)

| Test path | Decision | Reason |
|---|---|---|
| `tests/integration/test_agno_adapter.py` | keep | Tests a registered Mahavishnu orchestration adapter. |
| `tests/integration/test_prefect_adapter.py` | keep | Tests a registered Mahavishnu orchestration adapter. |
| `tests/unit/core/test_adapter_reachability.py` | keep | Tests the OrchestratorAdapter contract/registry. |
| `tests/unit/engines/test_agno_adapter.py` | keep | Tests a registered Mahavishnu orchestration adapter. |
| `tests/unit/engines/test_prefect_adapter.py` | keep | Tests a registered Mahavishnu orchestration adapter. |
| `tests/unit/engines/test_prefect_adapter_regressions.py` | keep | Tests a registered Mahavishnu orchestration adapter. |
| `tests/unit/test_adapter_lifecycle_contract.py` | keep | Tests the OrchestratorAdapter contract/registry. |
| `tests/unit/test_adapter_observability.py` | keep | Rule-5c-exempt subject: mahavishnu/observability/adapter_runtime.py. |
| `tests/unit/test_adapters/test_agno_adapter.py` | keep | Tests a registered Mahavishnu orchestration adapter. |
| `tests/unit/test_adapters/test_prefect_adapter.py` | keep | Tests a registered Mahavishnu orchestration adapter. |
| `tests/unit/test_adapters/test_worker_adapter.py` | keep | Tests a registered Mahavishnu orchestration adapter. |
| `tests/unit/test_adapters_pgvector_adapter.py` | deleted | Followed `mahavishnu/adapters/pgvector_adapter.py`; both were removed when the Plan #4 Phase 5.3 promotion moved the OTel ingester to Oneiric's registered adapter. |
| `tests/unit/test_agno_adapter.py` | keep | Tests a registered Mahavishnu orchestration adapter. |
| `tests/unit/test_prefect_adapter.py` | keep | Tests a registered Mahavishnu orchestration adapter. |
| `tests/unit/test_prefect_agno_adapters.py` | keep | Tests a registered Mahavishnu orchestration adapter. |

### session-buddy (2)

| Test path | Decision | Reason |
|---|---|---|
| `tests/cache/test_memory_adapter.py` | keep | Tests re-exported MemoryCacheAdapter, a registered Oneiric adapter. |
| `tests/integration/test_init_reflection_adapter.py` | keep | Tests the retained init_reflection_adapter lifecycle function (§5.2). |

### crackerjack (4)

| Test path | Decision | Reason |
|---|---|---|
| `tests/integration/test_adapter_learning.py` | keep | Tests the adapter_learning CONTRACT_MODULES subject. |
| `tests/models/test_adapter_metadata.py` | keep | Tests the adapter metadata contract. |
| `tests/unit/core/test_adapter_learning_integration.py` | keep | Tests the adapter_learning CONTRACT_MODULES subject. |
| `tests/unit/test_adapter_observability.py` | keep | Rule-5c-exempt subject: mahavishnu/observability/adapter_runtime.py. |

### oneiric (103)

| Test path | Decision | Reason |
|---|---|---|
| `tests/adapters/__init__.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/cache/test_multitier_cache.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/cache/test_redis_mock.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/embedding/test_embedding_interface.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/embedding/test_normalize_layer.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/embedding/test_openai_compatible.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/embedding/test_openai_embeddings.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/graph/test_arangodb_adapter.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/graph/test_duckdb_pgq_adapter.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/graph/test_neo4j_adapter.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/llm/__init__.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/llm/conftest.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/llm/test_bifrost.py` | keep | Registered/legacy Bifrost tests; bifrost.py remains until Plan #9 Task 23. |
| `tests/adapters/llm/test_bifrost_dead_flag.py` | keep | Registered/legacy Bifrost tests; bifrost.py remains until Plan #9 Task 23. |
| `tests/adapters/llm/test_bifrost_env_compat.py` | keep | Registered/legacy Bifrost tests; bifrost.py remains until Plan #9 Task 23. |
| `tests/adapters/llm/test_bifrost_health.py` | keep | Registered/legacy Bifrost tests; bifrost.py remains until Plan #9 Task 23. |
| `tests/adapters/llm/test_bifrost_ssrf.py` | keep | Registered/legacy Bifrost tests; bifrost.py remains until Plan #9 Task 23. |
| `tests/adapters/llm/test_catalogue.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/llm/test_infrastructure_health.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/llm/test_llm.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/llm/test_llm_adapter_conformance.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/llm/test_llm_additional.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/llm/test_llm_address_parsing.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/llm/test_llm_transport_security.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/llm/test_reasoning_effort_policy.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/nosql/test_dynamodb.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/nosql/test_firestore.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/nosql/test_mongodb.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/queue/__init__.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/queue/test_lavinmq.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/queue/test_queue_protocols.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/queue/test_queue_provider_selection.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/queue/test_redis_streams_mock.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/secrets/__init__.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/secrets/test_keyring_adapter.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_adapter_watcher.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_aiohttp_adapter.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_apns_adapter.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_auth0_identity_adapter.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_aws_secret_manager.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_bootstrap_metadata.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_bridge.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_cloudflare_dns_adapter.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_database_adapters.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_duckdb_adapter.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_duckdb_hot_store_metrics.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_duckdb_hot_store_off_loop.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_duckdb_hot_store_spans.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_env_secrets.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_fcm_adapter.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_file_secrets.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_ftp_file_transfer_adapter.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_gcdns_adapter.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_gcp_secret_manager_adapter.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_http_adapter.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_http_artifact_adapter.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_https_upload_adapter.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_httpx_adapter.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_infisical_secrets_adapter.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_lazy_imports.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_llm_interface.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_logfire_monitoring.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_memory_cache.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_messaging_mailgun.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_messaging_sendgrid.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_messaging_twilio.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_nats_queue.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_netdata_monitoring.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_nosql_types.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_notifications_adapters.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_optional_branches.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_otlp_monitoring.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_pgvector_adapter.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_queue_cloudtasks.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_queue_kafka.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_queue_pubsub.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_queue_rabbitmq.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_redis_cache.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_redis_streams_queue.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_route53_dns_adapter.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_scp_file_transfer_adapter.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_sentry_monitoring.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_sftp_file_transfer_adapter.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_storage_adapters.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_storage_error_detection.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_vector_types.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/test_webpush_adapter.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/vector/test_agentdb_adapter.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/vector/test_pgvector_adapter.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/vector/test_pgvector_provider_pin.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/vector/test_pinecone_adapter.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/vector/test_pinecone_sdk.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/adapters/vector/test_qdrant_adapter.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/integration/test_persistent_kv_adapter_e2e.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/test_vector_adapters_coverage.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/unit/adapters/storage/__init__.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/unit/adapters/storage/test_azure_stream.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/unit/adapters/storage/test_gcs_stream.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/unit/adapters/storage/test_local_stream.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/unit/adapters/storage/test_s3_stream.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/unit/test_adapter_env_prefix_collision.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/unit/test_adapter_metadata.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |
| `tests/unit/test_adapter_registry_runtime_facts.py` | keep | Tests a registered Oneiric adapter, metadata/registry contract, or adapter support module. |

### fastblocks (3)

| Test path | Decision | Reason |
|---|---|---|
| `tests/core/test_style_adapter_protocol.py` | keep | Tests the unchanged StyleAdapter/TemplateAdapter protocol in core validators. |
| `tests/core/test_template_adapter_protocol.py` | keep | Tests the unchanged StyleAdapter/TemplateAdapter protocol in core validators. |
| `tests/observability/test_oneiric_adapter.py` | keep | Tests the Oneiric resolver decision span contract. |

### splashstand (1)

| Test path | Decision | Reason |
|---|---|---|
| `tests/unit/test_cli_configure_adapter.py` | keep | CLI command remains configure-adapter; only the MCP tool was renamed. |

## Residual violations outside Phase 5.4

- ~~`mahavishnu/adapters/pgvector_adapter.py`~~ — R2/R4; deleted in the Plan #4 Phase 5.3 promotion (below). The OTel ingester now uses `oneiric.adapters.vector.pgvector.PgvectorAdapter`.
- `oneiric/adapters/llm/bifrost.py` — R3; owned by Plan #9 Task 23.
- `splashstand/adapters/{marketing/mailchimp,messaging/firebase,social/facebook}.py` — R7; three untracked files in the main checkout from another session.

## Plan #4 Phase 5.3 promotion (2026-12-27)

Mahavishnu's pgvector fork is gone; the OTel ingester drives Oneiric's
registered adapter.

- Deleted `mahavishnu/adapters/pgvector_adapter.py` and its unit suite
  `tests/unit/test_adapters_pgvector_adapter.py`.
- `mahavishnu/ingesters/otel_ingester.py` now imports
  `oneiric.adapters.vector.pgvector` (`PgvectorAdapter`, `PgvectorSettings`)
  and writes `VectorDocument` payloads; search/get read Oneiric's
  `VectorSearchResult` / `VectorDocument` models.
- The ingester pins `index_type="hnsw"`, `hnsw_m=16`,
  `hnsw_ef_construction=64`, `hnsw_ef_search=40`. Oneiric defaults to
  `ivfflat` / `ef_construction=200`, and its `create_collection()` **drops**
  every ANN index whose method, operator class or build parameters differ
  from the settings — so an unpinned promotion would rebuild a live index.
  A live index built with different parameters would still be rebuilt on the
  next `initialize()`.
- `tests/integration/test_pgvector_ef_search_postgres.py` was rewritten
  against Oneiric's API (settings-level and per-query `ef_search`,
  `VectorDocument` upserts, `VectorSearchResult` reads) and now also guards
  that a fork-shaped HNSW index survives `create_collection()` and that new
  collections carry the metadata GIN index and `created_at`/`updated_at`
  columns.

### Oneiric parity landed with the promotion

The fork's remaining behaviour was promoted into Oneiric's registered
`oneiric/adapters/vector/pgvector.py` alongside this Mahavishnu branch:

1. **Per-query `ef_search` override.** `search(..., ef_search=...)` overrides
   the settings-level value transaction-locally on HNSW queries; IVFFlat
   ignores it.
2. **Metadata GIN index.** `create_collection()` ensures
   `{table}_metadata_idx` (or a bounded hashed name for long tables) with
   `USING GIN (metadata)`.
3. **`created_at` / `updated_at` columns.** New collections create both, and
   upserts refresh `updated_at = NOW()`.
4. **`min_connections`.** `PgvectorSettings.min_connections` maps to the
   asyncpg pool's `min_size`.
5. **Hardened metadata decode.** Malformed or non-object JSONB values
   degrade to `{}` instead of raising.
6. **Document inputs.** `insert`/`upsert` accept `VectorDocument` models and
   mapping payloads (`vector` or `embedding`), while results remain
   `VectorSearchResult` / `VectorDocument` models.
