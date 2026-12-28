"""Orchestrates code graph indexing: detect changes, parse, upsert to Session-Buddy."""

from __future__ import annotations

from datetime import UTC, datetime
import hashlib
import json
import logging
from pathlib import Path
import subprocess
from typing import Any

from mahavishnu.core.code_index.lock import RepoIndexLock
from mahavishnu.core.code_index.models import IndexWorkItem
from mahavishnu.core.code_index.parser import filter_changed_files, parse_file
from mahavishnu.core.xdg_paths import state_dir

logger = logging.getLogger(__name__)

# Local fallback queue used when Session-Buddy is unavailable. This is
# Mahavishnu's own state, so it lives under the XDG state root scoped to
# the "mahavishnu" app name.
QUEUE_DIR = state_dir("mahavishnu") / "mahavishnu-index-queue"


def get_last_indexed_commit(repo_path: str) -> str | None:
    """Get the last commit hash that was indexed for a repo."""
    state_file = Path(repo_path) / ".git" / "mahavishnu-last-index"
    if not state_file.exists():
        return None
    return state_file.read_text().strip()


def set_last_indexed_commit(repo_path: str, commit_hash: str) -> None:
    """Persist the last indexed commit hash."""
    state_file = Path(repo_path) / ".git" / "mahavishnu-last-index"
    state_file.parent.mkdir(parents=True, exist_ok=True)
    state_file.write_text(commit_hash)


def get_current_commit(repo_path: str) -> str:
    """Get the current HEAD commit hash."""
    result = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repo_path,
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout.strip()


def index_repo(
    repo_path: str,
    trigger: str = "manual",
    full: bool = False,
) -> IndexWorkItem:
    """Index a single repository.

    Detects changed files, parses them, and upserts to Session-Buddy.
    Falls back to filesystem queue if Session-Buddy MCP is unavailable.
    """
    lock = RepoIndexLock(repo_path)
    if not lock.acquire():
        logger.info("Indexing already in progress for %s, skipping", repo_path)
        return IndexWorkItem(
            repo_path=repo_path,
            trigger=trigger,  # ty: ignore[invalid-argument-type]
            files_changed=[],
            status="failed",
        )

    try:
        work_item = IndexWorkItem(
            repo_path=repo_path,
            trigger=trigger,  # ty: ignore[invalid-argument-type]
            files_changed=[],
            status="parsing",
            started_at=datetime.now(UTC),
        )

        last_commit = None if full else get_last_indexed_commit(repo_path)

        current_commit = get_current_commit(repo_path)
        changed_files = filter_changed_files(repo_path, last_commit)

        work_item.files_changed = changed_files

        if not changed_files:
            work_item.status = "complete"
            work_item.completed_at = datetime.now(UTC)
            logger.info("No changes detected for %s", repo_path)
            return work_item

        all_nodes = []
        all_edges = []
        parse_failures = 0

        for file_path in changed_files:
            try:
                result = parse_file(file_path, repo_path, current_commit)
                if result is not None:
                    nodes, edges = result
                    all_nodes.extend(nodes)
                    all_edges.extend(edges)
            except (OSError, SyntaxError, ValueError, RuntimeError) as e:
                parse_failures += 1
                logger.warning("Failed to parse %s: %s", file_path, e)

        work_item.parse_failures = parse_failures

        if (
            parse_failures > 0
            and len(changed_files) > 0
            and parse_failures / len(changed_files) > 0.25
        ):
            logger.warning(
                "High parse failure rate for %s: %d/%d files failed",
                repo_path,
                parse_failures,
                len(changed_files),
            )

        work_item.status = "upserting"
        success = _upsert_to_session_buddy(
            repo_path, all_nodes, all_edges, changed_files=changed_files
        )

        if not success:
            _queue_locally(repo_path, current_commit, all_nodes, all_edges)

        work_item.status = "complete"
        work_item.completed_at = datetime.now(UTC)

        set_last_indexed_commit(repo_path, current_commit)

        logger.info(
            "Indexed %s: %d files, %d nodes, %d edges, %d failures",
            repo_path,
            len(changed_files),
            len(all_nodes),
            len(all_edges),
            parse_failures,
        )

        return work_item

    finally:
        lock.release()


def _upsert_to_session_buddy(
    repo_path: str,
    nodes: list,
    edges: list,
    changed_files: list[str] | None = None,
) -> bool:
    """Try to upsert to Session-Buddy via MCP. Returns True on success."""
    try:
        import httpx2 as httpx

        session_url = "http://localhost:8678/mcp"
        streamable_headers = {"Accept": "application/json, text/event-stream"}
        # FastMCP streamable-http requires an ``initialize`` handshake
        # before ``tools/call``; the server returns a ``mcp-session-id``
        # header on that first response which must be sent on every
        # subsequent call. Without this, the server returns 400 with
        # ``Missing session ID``.
        init_resp = httpx.post(
            session_url,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "mahavishnu", "version": "0"},
                },
            },
            headers=streamable_headers,
            timeout=30.0,
        )
        session_id = init_resp.headers.get("mcp-session-id", "")
        if not session_id:
            return False

        graph_nodes, graph_edges = _session_buddy_graph_data(nodes, edges)

        call_headers = {**streamable_headers, "mcp-session-id": session_id}
        if changed_files is not None:
            previous = _load_previous_session_buddy_graph(
                httpx, session_url, call_headers, repo_path
            )
            if previous is not None:
                graph_nodes, graph_edges = _merge_session_buddy_graph(
                    previous,
                    graph_nodes,
                    graph_edges,
                    repo_path,
                    changed_files,
                )

        resp = httpx.post(
            session_url,
            json={
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {
                    "name": "session_buddy_store_code_graph_from_mahavishnu",
                    "arguments": {
                        "repo_path": repo_path,
                        "commit_hash": get_current_commit(repo_path),
                        "indexed_at": datetime.now(UTC).isoformat(),
                        "nodes_count": len(graph_nodes),
                        "graph_data": {
                            "nodes": graph_nodes,
                            "edges": graph_edges,
                        },
                    },
                },
            },
            headers=call_headers,
            timeout=30.0,
        )
        if resp.status_code != 200:
            return False
        payload = _decode_mcp_response(resp.text)
        if not isinstance(payload, dict):
            return False
        result = payload.get("result")
        return isinstance(result, dict) and not result.get("isError")
    except (httpx.HTTPError, OSError, TimeoutError) as e:
        logger.warning("Session-Buddy MCP unavailable: %s", e)
        return False


def _session_buddy_graph_data(
    nodes: list,
    edges: list,
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """Return a compact graph in Session-Buddy's node/edge schema.

    Session-Buddy's reader expects ``id``/``name``/``file`` nodes and
    ``type`` edges, and its MCP transport caps request bodies at 4 MiB.
    Hash IDs keep the graph compact while preserving symbol identity and
    dropping unresolvable edges.
    """

    def field(item: object, name: str) -> object:
        return item.get(name) if isinstance(item, dict) else getattr(item, name)

    ids: dict[str, str] = {}
    graph_nodes: list[dict[str, str]] = []
    for node in nodes:
        symbol_type = field(node, "symbol_type")
        if symbol_type not in ("function", "class"):
            continue
        symbol_id = str(field(node, "symbol_id"))
        node_id = hashlib.sha256(symbol_id.encode()).hexdigest()[:12]
        ids[symbol_id] = node_id
        graph_nodes.append(
            {
                "id": node_id,
                "name": str(field(node, "symbol_name")),
                "file": str(field(node, "file_path")),
                "type": str(symbol_type),
            }
        )

    graph_edges: list[dict[str, str]] = []
    for edge in edges:
        source = ids.get(str(field(edge, "source")))
        target = ids.get(str(field(edge, "target")))
        if source is None or target is None:
            continue
        graph_edges.append(
            {
                "source": source,
                "target": target,
                "type": str(field(edge, "edge_type")),
            }
        )
    return graph_nodes, graph_edges


def _merge_session_buddy_graph(
    previous: dict,
    new_nodes: list[dict[str, str]],
    new_edges: list[dict[str, str]],
    repo_path: str,
    changed_files: list[str],
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """Replace changed files' nodes in the previous compact graph."""
    root = Path(repo_path).resolve()
    changed: set[str] = set()
    for value in changed_files:
        try:
            changed.add(Path(value).resolve().relative_to(root).as_posix())
        except ValueError:
            changed.add(Path(value).as_posix())

    kept_nodes = [
        node
        for node in previous.get("nodes", [])
        if isinstance(node, dict) and node.get("file") not in changed
    ]
    kept_ids = {node.get("id") for node in kept_nodes if node.get("id")}
    kept_edges = [
        edge
        for edge in previous.get("edges", [])
        if isinstance(edge, dict)
        and edge.get("source") in kept_ids
        and edge.get("target") in kept_ids
    ]
    nodes = [*kept_nodes, *new_nodes]
    ids = {node.get("id") for node in nodes if node.get("id")}
    edges = [
        *kept_edges,
        *[
            edge
            for edge in new_edges
            if edge.get("source") in ids and edge.get("target") in ids
        ],
    ]
    return nodes, edges


def _call_session_buddy_tool(
    httpx_mod: Any,
    url: str,
    headers: dict[str, str],
    call_id: int,
    name: str,
    arguments: dict[str, object],
) -> str | None:
    """Call one Session-Buddy MCP tool and return its text content."""
    response = httpx_mod.post(
        url,
        json={
            "jsonrpc": "2.0",
            "id": call_id,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        },
        headers=headers,
        timeout=30.0,
    )
    if getattr(response, "status_code", None) != 200:
        return None
    payload = _decode_mcp_response(getattr(response, "text", ""))
    if not isinstance(payload, dict):
        return None
    result = payload.get("result")
    if not isinstance(result, dict) or result.get("isError"):
        return None
    for part in result.get("content", []):
        if isinstance(part, dict) and part.get("type") == "text":
            return str(part.get("text", ""))
    return None


def _load_previous_session_buddy_graph(
    httpx_mod: Any,
    url: str,
    headers: dict[str, str],
    repo_path: str,
) -> dict | None:
    """Fetch the latest stored compact graph for repo_path, if any."""
    listing = _call_session_buddy_tool(
        httpx_mod,
        url,
        headers,
        2,
        "session_buddy_list_code_graphs",
        {"repo_path": repo_path, "limit": 1},
    )
    if not listing:
        return None
    try:
        data = json.loads(listing)
    except ValueError:
        return None
    graphs = data.get("code_graphs", []) if isinstance(data, dict) else []
    if not graphs:
        return None
    commit_hash = graphs[0].get("commit_hash") if isinstance(graphs[0], dict) else None
    if not commit_hash:
        return None
    graph_text = _call_session_buddy_tool(
        httpx_mod,
        url,
        headers,
        3,
        "session_buddy_get_code_graph",
        {"repo_path": repo_path, "commit_hash": commit_hash},
    )
    if not graph_text:
        return None
    try:
        record = json.loads(graph_text)
    except ValueError:
        return None
    graph_data = record.get("graph_data") if isinstance(record, dict) else None
    return graph_data if isinstance(graph_data, dict) else None


def _decode_mcp_response(text: str) -> object | None:
    """Decode a JSON-RPC response, accepting either JSON or SSE framing."""
    try:
        return json.loads(text)
    except ValueError:
        for line in text.splitlines():
            if line.startswith("data: "):
                try:
                    return json.loads(line[6:])
                except ValueError:
                    return None
    return None


def _queue_locally(
    repo_path: str,
    commit_hash: str,
    nodes: list,
    edges: list,
) -> None:
    """Fallback: write parsed data to local filesystem queue."""
    QUEUE_DIR.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    repo_name = Path(repo_path).name
    queue_file = QUEUE_DIR / f"{repo_name}_{timestamp}.json"
    queue_file.write_text(
        json.dumps(
            {
                "repo_path": repo_path,
                "commit_hash": commit_hash,
                "nodes": [n.model_dump(mode="json") for n in nodes],
                "edges": [e.model_dump(mode="json") for e in edges],
            },
            default=str,
        )
    )
    logger.info("Queued %d nodes to %s", len(nodes), queue_file)
