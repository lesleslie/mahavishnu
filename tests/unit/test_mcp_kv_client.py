"""Unit tests for MCPKvClient — string-shape adapter for PlanIndexStore.

PlanIndexStore's _MCPClient Protocol declares string KV (str | None),
but the MCP wire shape returns dict envelopes (``{"ok":..., "key":...,
"value":...}``). This adapter unwraps the envelope so callers see the
raw string value the store actually persisted. See state_backends/mcp_kv.py.

Tests cover: get/put round-trip, list_prefix tuple shape, delete no-op,
disabled-mode short-circuit, and the contract that wires the MCP wire
envelope ``{"ok": True, "key": K, "value": V}`` to ``str | None``.

The adapter calls the self-hosted KV tools (``mahavishnu_kv_get`` /
``_put`` / ``_list`` / ``_delete``) on mahavishnu's own MCP server. Those
tools are gated by ``require_mcp_auth``, so every call carries the
internal service identity — see
``mahavishnu.core.mcp_adapter.INTERNAL_SERVICE_USER_ID``.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

from mcp_common.exceptions import MCPServerError
import pytest

from mahavishnu.core.mcp_adapter import INTERNAL_SERVICE_USER_ID
from mahavishnu.core.state_backends.mcp_kv import MCPKvClient, MCPKvConfig


def _make_client(
    enabled: bool = True,
    *,
    call_tool: AsyncMock | None = None,
) -> MCPKvClient:
    """Build a MCPKvClient with a mocked MCPClient.

    ``call_tool`` is the seam every KV operation goes through — the
    adapter never calls ``MCPClient.put``.
    """
    mock_client = MagicMock()
    mock_client.call_tool = call_tool or AsyncMock()
    mock_client.aclose = AsyncMock()

    cfg = MCPKvConfig(enabled=enabled)
    with patch("mahavishnu.core.mcp_adapter.MCPClient", return_value=mock_client):
        client = MCPKvClient(base_url="http://localhost:8680/mcp", config=cfg)
    client._client = mock_client  # belt-and-braces
    return client


class TestMCPKvClientGet:
    @pytest.mark.asyncio
    async def test_get_unwraps_wire_envelope_to_string(self):
        """The MCP store returns {'ok':..., 'key':K, 'value':V}; adapter
        surfaces the raw stored string. Critical for cron_core where
        int(await mcp.get(...)) raises if a dict envelope leaks."""
        envelope = {"ok": True, "key": "plan_index/meta/cycles_total", "value": "42"}
        client = _make_client(call_tool=AsyncMock(return_value=envelope))

        result = await client.get("plan_index/meta/cycles_total")

        assert result == "42"

    @pytest.mark.asyncio
    async def test_get_returns_none_when_value_missing(self):
        """When the MCP wire envelope has value=None, the adapter
        surfaces None — matches PlanIndexStore's Protocol contract."""
        envelope = {"ok": True, "key": "plan_index/meta/cycles_total", "value": None}
        client = _make_client(call_tool=AsyncMock(return_value=envelope))

        result = await client.get("plan_index/meta/cycles_total")

        assert result is None

    @pytest.mark.asyncio
    async def test_get_returns_none_on_error(self):
        client = _make_client(call_tool=AsyncMock(side_effect=RuntimeError("timeout")))

        result = await client.get("plan_index/meta/cycles_total")

        assert result is None

    @pytest.mark.asyncio
    async def test_get_returns_none_on_mcp_server_error(self):
        client = _make_client(
            call_tool=AsyncMock(side_effect=MCPServerError("server down"))
        )

        result = await client.get("plan_index/meta/cycles_total")

        assert result is None

    @pytest.mark.asyncio
    async def test_get_propagates_unexpected_error(self):
        client = _make_client(
            call_tool=AsyncMock(side_effect=TypeError("programming bug"))
        )

        with pytest.raises(TypeError):
            await client.get("plan_index/meta/cycles_total")

    @pytest.mark.asyncio
    async def test_get_returns_none_when_disabled(self):
        client = _make_client(enabled=False)
        result = await client.get("k")
        assert result is None
        client._client.call_tool.assert_not_called()


class TestMCPKvClientPut:
    @pytest.mark.asyncio
    async def test_put_passes_through_to_mcp_client(self):
        mock_call_tool = AsyncMock()
        client = _make_client(call_tool=mock_call_tool)

        await client.put("plan_index/meta/cycles_total", "42", ttl=86400)

        mock_call_tool.assert_awaited_once_with(
            "mahavishnu_kv_put",
            {
                "key": "plan_index/meta/cycles_total",
                "value": "42",
                "ttl": 86400,
                "user_id": INTERNAL_SERVICE_USER_ID,
            },
        )

    @pytest.mark.asyncio
    async def test_put_returns_none_on_error(self):
        mock_call_tool = AsyncMock(side_effect=RuntimeError("write fail"))
        client = _make_client(call_tool=mock_call_tool)

        # Should swallow — caller never blocks on persistence.
        await client.put("k", "v")  # must not raise

        mock_call_tool.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_put_propagates_unexpected_error(self):
        mock_call_tool = AsyncMock(side_effect=TypeError("programming bug"))
        client = _make_client(call_tool=mock_call_tool)

        with pytest.raises(TypeError):
            await client.put("k", "v")

    @pytest.mark.asyncio
    async def test_put_is_noop_when_disabled(self):
        mock_call_tool = AsyncMock()
        client = _make_client(enabled=False, call_tool=mock_call_tool)
        await client.put("k", "v")
        mock_call_tool.assert_not_called()


class TestMCPKvClientListPrefix:
    @pytest.mark.asyncio
    async def test_list_prefix_flattens_wire_envelope(self):
        """MCP tool wraps list_prefix_async result as
        ``{"ok": True, "count": N, "items": [{"key":..., "value":...}]}``.
        Adapter must flatten to ``[(key, str_value), ...]`` per
        PlanIndexStore's _MCPClient Protocol."""
        wire_response = {
            "ok": True,
            "count": 2,
            "items": [
                {"key": "plan_index/aaa", "value": '{"plan_id": "aaa"}'},
                {"key": "plan_index/bbb", "value": '{"plan_id": "bbb"}'},
            ],
        }
        client = _make_client(call_tool=AsyncMock(return_value=wire_response))

        result = await client.list_prefix("plan_index/")

        assert result == [
            ("plan_index/aaa", '{"plan_id": "aaa"}'),
            ("plan_index/bbb", '{"plan_id": "bbb"}'),
        ]

    @pytest.mark.asyncio
    async def test_list_prefix_returns_empty_when_disabled(self):
        client = _make_client(enabled=False)
        result = await client.list_prefix("plan_index/")
        assert result == []

    @pytest.mark.asyncio
    async def test_list_prefix_returns_empty_on_error(self):
        client = _make_client(
            call_tool=AsyncMock(side_effect=MCPServerError("server down"))
        )

        result = await client.list_prefix("plan_index/")

        assert result == []

    @pytest.mark.asyncio
    async def test_list_prefix_propagates_unexpected_error(self):
        client = _make_client(
            call_tool=AsyncMock(side_effect=TypeError("programming bug"))
        )

        with pytest.raises(TypeError):
            await client.list_prefix("plan_index/")


class TestMCPKvClientDelete:
    @pytest.mark.asyncio
    async def test_delete_calls_store(self):
        mock_call_tool = AsyncMock()
        client = _make_client(call_tool=mock_call_tool)

        await client.delete("plan_index/meta/rebuild_lock/holder")

        mock_call_tool.assert_awaited_once_with(
            "mahavishnu_kv_delete",
            {
                "key": "plan_index/meta/rebuild_lock/holder",
                "user_id": INTERNAL_SERVICE_USER_ID,
            },
        )

    @pytest.mark.asyncio
    async def test_delete_is_noop_when_disabled(self):
        mock_call_tool = AsyncMock()
        client = _make_client(enabled=False, call_tool=mock_call_tool)
        await client.delete("k")
        mock_call_tool.assert_not_called()

    @pytest.mark.asyncio
    async def test_delete_degrades_on_mcp_server_error(self):
        mock_call_tool = AsyncMock(side_effect=MCPServerError("server down"))
        client = _make_client(call_tool=mock_call_tool)

        await client.delete("k")  # must not raise

        mock_call_tool.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_delete_propagates_unexpected_error(self):
        mock_call_tool = AsyncMock(side_effect=TypeError("programming bug"))
        client = _make_client(call_tool=mock_call_tool)

        with pytest.raises(TypeError):
            await client.delete("k")


class TestMCPKvClientContract:
    """Sanity: MCPKvClient satisfies PlanIndexStore's _MCPClient Protocol.

    The Protocol declared in plan_index/store.py:109-115 is::

        class _MCPClient(Protocol):
            async def put(self, key: str, value: str, *, ttl: int | None = ...) -> None: ...
            async def get(self, key: str) -> str | None: ...
            async def list_prefix(self, prefix: str) -> list[tuple[str, str]]: ...
            async def delete(self, key: str) -> None: ...
    """

    def test_satisfies_plan_index_store_protocol(self):
        from mahavishnu.plan_index.store import PlanIndexStore

        client = _make_client()
        store = PlanIndexStore(client)
        # No exception here means the protocol is satisfied at runtime.
        assert store._mcp is client


class TestMCPKvClientCronCoreIntBug:
    """Reproduces the original int(dict) bug end-to-end through the adapter.

    When MCPStateBackend was wired into PlanIndexStore, cron_core's
    ``int(await store._mcp.get(KEY))`` raised ``TypeError``. With
    MCPKvClient unwrapping the envelope, the same code returns an
    int-compatible string and the conversion succeeds.
    """

    @pytest.mark.asyncio
    async def test_int_of_get_returns_int(self):
        envelope = {"ok": True, "key": "plan_index/meta/cycles_total", "value": "42"}
        client = _make_client(call_tool=AsyncMock(return_value=envelope))

        cycles_raw = await client.get("plan_index/meta/cycles_total")
        # This is the exact expression that crashed cron_core.py:559
        cycles_total = int(cycles_raw) + 1 if cycles_raw else 1

        assert cycles_total == 43

    @pytest.mark.asyncio
    async def test_json_loads_of_recent_errors(self):
        import json

        recent_raw = '[{"ts_ms": 1234, "op": "upsert", "err": "see ctx", "ctx": {"path_hash": "abc"}}]'
        envelope = {
            "ok": True,
            "key": "plan_index/meta/recent_errors",
            "value": recent_raw,
        }
        client = _make_client(call_tool=AsyncMock(return_value=envelope))

        raw = await client.get("plan_index/meta/recent_errors")
        parsed = json.loads(raw) if raw else []
        assert isinstance(parsed, list)
        # cron_core stores recent_errors as [{ts_ms, op, err, ctx:{path_hash,...}}]
        assert parsed[0]["ctx"]["path_hash"] == "abc"
