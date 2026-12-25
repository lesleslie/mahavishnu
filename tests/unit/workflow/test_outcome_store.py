"""Tests for the durable Oneiric Postgres outcome store seam."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from pathlib import Path

import pytest

from mahavishnu.core import substrate
from mahavishnu.core.kv_store import kv_store
from mahavishnu.core.workflow import outcome_store
from mahavishnu.core.workflow.outcome_store import (
    DurableWorkflowOutcomeStore,
    build_postgres_adapter,
    resolve_outcome_dsn,
)


class _FakeAdapter:
    def __init__(self, *, row: dict[str, str] | None = None, fail: bool = False):
        self.init_called = 0
        self.cleanup_called = 0
        self.executed: list[tuple[str, tuple[Any, ...]]] = []
        self.row = row
        self.fail = fail

    async def init(self) -> None:
        self.init_called += 1

    async def cleanup(self) -> None:
        self.cleanup_called += 1

    async def execute(self, query: str, *args: Any) -> None:
        if self.fail:
            raise OSError("db down")
        self.executed.append((query, args))

    async def fetch_one(self, query: str, *args: Any) -> Any:
        if self.fail:
            raise OSError("db down")
        return self.row


@pytest.mark.asyncio
async def test_store_initializes_once_and_upserts_payloads() -> None:
    adapter = _FakeAdapter()
    store = DurableWorkflowOutcomeStore(adapter)

    assert await store.put("workflow-results/wf-1/", '{"x":1}') is True
    assert await store.put("workflow-results/wf-2/", '{"x":2}') is True

    assert adapter.init_called == 1
    assert adapter.executed[0][0].startswith("CREATE TABLE IF NOT EXISTS")
    assert "INSERT INTO workflow_outcomes" in adapter.executed[1][0]
    assert adapter.executed[1][1] == ("workflow-results/wf-1/", '{"x":1}')


@pytest.mark.asyncio
async def test_store_reads_payload_string() -> None:
    store = DurableWorkflowOutcomeStore(
        _FakeAdapter(row={"payload": '{"status":"succeeded"}'})
    )

    assert await store.get("workflow-results/wf-1/") == '{"status":"succeeded"}'


@pytest.mark.asyncio
async def test_store_failures_are_reported_not_raised() -> None:
    store = DurableWorkflowOutcomeStore(_FakeAdapter(fail=True))

    assert await store.put("workflow-results/wf-1/", "{}") is False
    assert await store.get("workflow-results/wf-1/") is None


def test_resolve_dsn_prefers_env_then_secrets_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    secrets = tmp_path / "secrets.env"
    secrets.write_text('export DATABASE_URL="postgresql://secret@localhost/m"\n')
    monkeypatch.setattr(outcome_store, "SECRETS_ENV_PATH", secrets)
    for name in outcome_store.DSN_ENV_NAMES:
        monkeypatch.delenv(name, raising=False)

    assert resolve_outcome_dsn() == "postgresql://secret@localhost/m"

    monkeypatch.setenv(
        "MAHAVISHNU_WORKFLOW_OUTCOME_DSN", "postgresql://env@localhost/m"
    )
    assert resolve_outcome_dsn() == "postgresql://env@localhost/m"


def test_build_postgres_adapter_uses_oneiric_with_timeout() -> None:
    adapter = build_postgres_adapter(
        "postgresql://les:s%40cret@127.0.0.1:5433/mahavishnu_test?sslmode=require"
    )

    assert type(adapter).__name__ == "PostgresDatabaseAdapter"
    settings = adapter._settings
    assert settings.statement_timeout_ms == outcome_store.STATEMENT_TIMEOUT_MS
    # Oneiric defaults database to "postgres" and passes it alongside the
    # DSN; every field must be populated from the DSN or it overrides it.
    assert settings.database == "mahavishnu_test"
    assert settings.host == "127.0.0.1"
    assert settings.port == 5433
    assert settings.user == "les"
    assert settings.password == "s@cret"
    assert settings.ssl is True


@pytest.mark.asyncio
async def test_substrate_aput_writes_local_and_durable_and_get_falls_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _MemoryDurable:
        def __init__(self) -> None:
            self.data: dict[str, str] = {}

        async def put(self, key: str, payload: str) -> bool:
            self.data[key] = payload
            return True

        async def get(self, key: str) -> str | None:
            return self.data.get(key)

    durable = _MemoryDurable()
    monkeypatch.setattr(substrate, "_durable_outcome_store", lambda: durable)

    assert await substrate.aput("workflow-results/wf-1/", {"ok": True}) is True
    assert kv_store.get("workflow-results/wf-1/") is not None
    assert "workflow-results/wf-1/" in durable.data

    kv_store.clear()
    assert await substrate.get("workflow-results/wf-1/") == {"ok": True}


@pytest.mark.asyncio
async def test_substrate_get_ignores_durable_for_non_workflow_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    called = False

    class _MemoryDurable:
        async def get(self, key: str) -> str | None:
            nonlocal called
            called = True
            return '{"x":1}'

    monkeypatch.setattr(substrate, "_durable_outcome_store", lambda: _MemoryDurable())

    assert await substrate.get("other/key") is None
    assert called is False
