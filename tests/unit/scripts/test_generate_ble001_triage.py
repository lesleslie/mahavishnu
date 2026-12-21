"""Tests for the BLE001 triage generator (``scripts/generate_ble001_triage.py``).

The generator is the only writer of ``docs/ble001-triage.md``, so its
classification rules and its coverage of the live package are pinned
here: a synthetic package checks the rules, and the live tree checks
that the tracked sheet covers every directive and stays current.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "scripts" / "generate_ble001_triage.py"


def _load_generator() -> Any:
    spec = importlib.util.spec_from_file_location("generate_ble001_triage", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["generate_ble001_triage"] = module
    spec.loader.exec_module(module)
    return module


def _write(tmp_path: Path, relative: str, source: str) -> None:
    path = tmp_path / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source)


def test_multiline_except_is_found_on_the_continuation_line(tmp_path: Path) -> None:
    generator = _load_generator()
    _write(
        tmp_path,
        "mahavishnu/_main_cli.py",
        "from __future__ import annotations\n"
        "\n"
        "def list_repos() -> None:\n"
        "    try:\n"
        "        do_work()\n"
        "    except (\n"
        "        Exception  # noqa: BLE001, RUF100\n"
        "    ):\n"
        "        raise SystemExit(1)\n",
    )

    sites = generator.collect_sites(tmp_path / "mahavishnu")

    assert len(sites) == 1
    site = sites[0]
    assert site.file == "mahavishnu/_main_cli.py"
    assert site.continuation is True
    assert site.line == 7
    assert generator.classify(site) == ("Keep", "cli_top_level")


def test_mcp_public_handler_is_kept_and_private_helper_is_refactored(
    tmp_path: Path,
) -> None:
    generator = _load_generator()
    _write(
        tmp_path,
        "mahavishnu/mcp/tools/demo.py",
        "from __future__ import annotations\n"
        "\n"
        "@mcp.tool()\n"
        "def demo_tool() -> int:\n"
        "    try:\n"
        "        return compute()\n"
        "    except Exception:  # noqa: BLE001\n"
        "        return 0\n"
        "\n"
        "def _helper() -> int:\n"
        "    try:\n"
        "        return compute()\n"
        "    except Exception:  # noqa: BLE001\n"
        "        return 0\n",
    )

    by_function = {
        site.function: generator.classify(site)
        for site in generator.collect_sites(tmp_path / "mahavishnu")
    }

    assert by_function["demo_tool"] == ("Keep", "mcp_tool_handler")
    triage, target = by_function["_helper"]
    assert triage == "Refactor"
    assert "compute" in target


def test_import_only_handler_suggests_importerror(tmp_path: Path) -> None:
    generator = _load_generator()
    _write(
        tmp_path,
        "mahavishnu/core/optional.py",
        "from __future__ import annotations\n"
        "\n"
        "def load_optional() -> object | None:\n"
        "    try:\n"
        "        import optional_dependency\n"
        "    except Exception:  # noqa: BLE001\n"
        "        return None\n"
        "    return optional_dependency\n",
    )

    sites = generator.collect_sites(tmp_path / "mahavishnu")

    assert [generator.classify(site) for site in sites] == [
        ("Refactor", "except ImportError:"),
    ]


def test_import_with_a_call_is_not_an_import_only_catch(tmp_path: Path) -> None:
    generator = _load_generator()
    _write(
        tmp_path,
        "mahavishnu/core/optional.py",
        "from __future__ import annotations\n"
        "\n"
        "def load_and_call() -> object | None:\n"
        "    try:\n"
        "        import optional_dependency\n"
        "        return optional_dependency.load()\n"
        "    except Exception:  # noqa: BLE001\n"
        "        return None\n",
    )

    sites = generator.collect_sites(tmp_path / "mahavishnu")

    triage, target = generator.classify(sites[0])
    assert triage == "Refactor"
    assert target != "except ImportError:"
    assert "optional_dependency.load" in target


def test_repository_boundary_keeps_the_domain_error_route(tmp_path: Path) -> None:
    generator = _load_generator()
    _write(
        tmp_path,
        "mahavishnu/core/repositories/demo.py",
        "from __future__ import annotations\n"
        "\n"
        "def fetch() -> object:\n"
        "    try:\n"
        "        return db_call()\n"
        "    except Exception as error:  # noqa: BLE001  # Repository helper wraps DB errors\n"
        "        raise RepositoryError('failed') from error\n",
    )

    sites = generator.collect_sites(tmp_path / "mahavishnu")

    triage, target = generator.classify(sites[0])
    assert triage == "Refactor"
    assert target.startswith("raise RepositoryError from e")


def test_handler_without_a_noqa_is_ignored(tmp_path: Path) -> None:
    generator = _load_generator()
    _write(
        tmp_path,
        "mahavishnu/core/plain.py",
        "def plain() -> None:\n"
        "    try:\n"
        "        work()\n"
        "    except Exception:\n"
        "        pass\n",
    )

    assert generator.collect_sites(tmp_path / "mahavishnu") == []


def test_server_core_tool_handler_is_kept_but_other_sites_are_not(
    tmp_path: Path,
) -> None:
    generator = _load_generator()
    _write(
        tmp_path,
        "mahavishnu/mcp/server_core.py",
        "from __future__ import annotations\n"
        "\n"
        "def register() -> None:\n"
        "    @server.tool()\n"
        "    async def mahavishnu_demo_tool() -> dict[str, object]:\n"
        "        try:\n"
        "            return await compute()\n"
        "        except Exception:  # noqa: BLE001\n"
        "            return {'status': 'error'}\n"
        "\n"
        "    def _helper() -> int:\n"
        "        try:\n"
        "            return compute_sync()\n"
        "        except Exception:  # noqa: BLE001\n"
        "            return 0\n"
        "\n"
        "try:\n"
        "    VERSION = lookup()\n"
        "except Exception:  # noqa: BLE001\n"
        "    VERSION = 'unknown'\n",
    )

    by_function = {
        site.function: generator.classify(site)
        for site in generator.collect_sites(tmp_path / "mahavishnu")
    }

    assert by_function["mahavishnu_demo_tool"] == ("Keep", "mcp_tool_handler")
    assert by_function["_helper"][0] == "Refactor"
    assert by_function["<module>"][0] == "Refactor"


def test_live_server_core_tool_handlers_are_kept_under_the_contract() -> None:
    generator = _load_generator()
    sites = generator.collect_sites(REPO_ROOT / "mahavishnu")
    core_sites = [
        site for site in sites if site.file == "mahavishnu/mcp/server_core.py"
    ]
    tool_sites = [site for site in core_sites if site.tool_handler]

    assert tool_sites
    assert all(
        generator.classify(site) == ("Keep", "mcp_tool_handler") for site in tool_sites
    )
    assert all(
        generator.classify(site) != ("Keep", "mcp_tool_handler")
        for site in core_sites
        if not site.tool_handler
    )


def test_live_sheet_covers_every_directive_and_is_current() -> None:
    generator = _load_generator()
    package_root = REPO_ROOT / "mahavishnu"
    sites = generator.collect_sites(package_root)
    live = sum(
        len(generator.NOQA_RE.findall(path.read_text(errors="ignore")))
        for path in package_root.rglob("*.py")
        if "__pycache__" not in path.parts
    )

    assert len(sites) == live
    triaged = [(site, generator.classify(site)) for site in sites]
    assert all(triage in {"Keep", "Refactor", "Delete"} for _, (triage, _) in triaged)
    assert all(
        target in generator.KEEP_CONTRACTS
        for _, (triage, target) in triaged
        if triage == "Keep"
    )

    doc_path = REPO_ROOT / "docs" / "ble001-triage.md"
    doc = doc_path.read_text()
    assert generator.render(sites) == doc
    assert "| File | Line | Triage | Contract name / Refactor | Notes |" in doc
    assert "TODO" not in doc
    # No absolute line-count floor: it went stale whenever a Phase 2 slice removed
    # site rows. ``render(sites) == doc`` proves the sheet is current; the row
    # count is tied to the live sites instead.
    site_rows = [line for line in doc.splitlines() if line.startswith("| `mahavishnu/")]
    assert len(site_rows) == len(sites)


def test_explicit_background_task_prefix_outranks_best_effort_heuristic(
    tmp_path: Path,
) -> None:
    generator = _load_generator()
    _write(
        tmp_path,
        "mahavishnu/core/app.py",
        "from __future__ import annotations\n"
        "\n"
        "async def stop_task() -> None:\n"
        "    try:\n"
        "        await pending()\n"
        "    except Exception as exc:  # noqa: BLE001, RUF100  "
        "# background_task: teardown awaits a task; failure is logged so "
        "shutdown continues\n"
        "        log(exc)\n",
    )

    sites = generator.collect_sites(tmp_path / "mahavishnu")

    assert generator.classify(sites[0]) == ("Keep", "background_task")


def test_explicit_health_probe_prefix_is_kept(tmp_path: Path) -> None:
    generator = _load_generator()
    _write(
        tmp_path,
        "mahavishnu/websocket/server.py",
        "from __future__ import annotations\n"
        "\n"
        "def _get_pool_status() -> dict[str, object]:\n"
        "    try:\n"
        "        return query()\n"
        "    except Exception as exc:  # noqa: BLE001, RUF100  "
        "# health_probe: cleanup path returns structured error envelope\n"
        "        return {}\n",
    )

    sites = generator.collect_sites(tmp_path / "mahavishnu")

    assert generator.classify(sites[0]) == ("Keep", "health_probe")


def test_contract_prefix_needs_a_colon_and_a_reason(tmp_path: Path) -> None:
    generator = _load_generator()
    _write(
        tmp_path,
        "mahavishnu/core/example.py",
        "from __future__ import annotations\n"
        "\n"
        "def no_colon() -> None:\n"
        "    try:\n"
        "        work()\n"
        "    except Exception:  # noqa: BLE001  # background_task\n"
        "        log()\n"
        "\n"
        "def empty_reason() -> None:\n"
        "    try:\n"
        "        work()\n"
        "    except Exception:  # noqa: BLE001  # background_task:\n"
        "        log()\n"
        "\n"
        "def unknown_name() -> None:\n"
        "    try:\n"
        "        work()\n"
        "    except Exception:  # noqa: BLE001  # retention_policy: keep it\n"
        "        log()\n"
        "\n"
        "def mixed_case() -> None:\n"
        "    try:\n"
        "        work()\n"
        "    except Exception:  # noqa: BLE001  # Background_Task: mixed case\n"
        "        log()\n"
        "\n"
        "def space_before_colon() -> None:\n"
        "    try:\n"
        "        work()\n"
        "    except Exception:  # noqa: BLE001  # background_task : keep it\n"
        "        log()\n",
    )

    by_function = {
        site.function: generator.classify(site)
        for site in generator.collect_sites(tmp_path / "mahavishnu")
    }

    triage = {name: result[0] for name, result in by_function.items()}

    assert triage == {
        "no_colon": "Refactor",
        "empty_reason": "Refactor",
        "unknown_name": "Refactor",
        "mixed_case": "Keep",
        "space_before_colon": "Refactor",
    }
    assert by_function["mixed_case"] == ("Keep", "background_task")


def test_live_refactor_rows_do_not_open_with_a_contract_prefix() -> None:
    generator = _load_generator()
    sites = generator.collect_sites(REPO_ROOT / "mahavishnu")
    offenders = [
        (site.file, site.line)
        for site in sites
        if generator.classify(site)[0] == "Refactor"
        and generator._explicit_contract(site) is not None
    ]

    assert offenders == []
