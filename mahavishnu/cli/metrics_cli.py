"""
Metrics commands for Mahavishnu CLI.

Provides commands for collecting and reporting on test coverage
and other quality metrics across the Mahavishnu ecosystem.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime, timedelta
import http.client
import json
import os
from pathlib import Path
import re
import socket
import sys
from typing import TYPE_CHECKING, Any, cast
from urllib import error as urllib_error
from urllib import request as urllib_request
from urllib.parse import urlparse

from oneiric.core.logging import get_logger
from rich.console import Console
from rich.table import Table
import typer
from yaml import YAMLError  # PyYAML is a required dependency (pyproject.toml)

from mahavishnu.core.async_patterns import run_sync
from mahavishnu.core.mcp_bridge import DEFAULT_SUBSTRATE_MCP_URL
from mahavishnu.mcp.crow.path_security import resolve_public_addresses

if TYPE_CHECKING:
    from collections.abc import Sequence
    import ssl

# Create metrics app
metrics_app = typer.Typer(
    help="Metrics collection and reporting for the Mahavishnu ecosystem"
)
console = Console()
logger = get_logger(__name__)


def _resolve_postgres_dsn(explicit_dsn: str | None) -> str | None:
    """Resolve PostgreSQL DSN for routing metrics queries.

    Precedence:
    1. --dsn option
    2. MAHAVISHNU_PERSISTENCE__POSTGRES_URL
    3. MAHAVISHNU_POSTGRES_DSN
    4. settings/mahavishnu.yaml -> persistence.postgres_url
    """
    if explicit_dsn:
        return explicit_dsn

    env_dsn = os.getenv("MAHAVISHNU_PERSISTENCE__POSTGRES_URL") or os.getenv(
        "MAHAVISHNU_POSTGRES_DSN"
    )
    if env_dsn:
        return env_dsn

    settings_path = Path("settings/mahavishnu.yaml")
    if not settings_path.exists():
        return None

    try:
        import yaml

        with settings_path.open() as f:
            data = yaml.safe_load(f) or {}
        persistence = data.get("persistence", {}) if isinstance(data, dict) else {}
        dsn = persistence.get("postgres_url")
        if isinstance(dsn, str) and dsn.strip():
            return dsn.strip()
    except (
        OSError,
        YAMLError,
        ValueError,
        AttributeError,
    ):  # malformed settings
        return None

    return None


async def _load_engine_metrics_from_postgres(
    dsn: str,
    days: int | None,
) -> dict[str, dict[str, int]]:
    """Load engine metrics from PostgreSQL metrics schema."""
    try:
        import asyncpg
    except ImportError as exc:
        raise RuntimeError(
            "asyncpg is not installed; cannot query PostgreSQL source"
        ) from exc

    cutoff: datetime | None = None
    if days is not None:
        cutoff = datetime.now(UTC) - timedelta(days=days)

    conn = await asyncpg.connect(dsn)
    try:
        selected_rows = await conn.fetch(
            """
            SELECT selected_adapter AS adapter, COUNT(*)::BIGINT AS selected_count
            FROM metrics.routing_decisions
            WHERE ($1::timestamptz IS NULL OR timestamp >= $1)
            GROUP BY selected_adapter
            """,
            cutoff,
        )

        execution_rows = await conn.fetch(
            """
            SELECT
              adapter,
              COUNT(*)::BIGINT AS execution_count,
              COUNT(*) FILTER (
                WHERE status IN ('success', 'completed')
              )::BIGINT AS success_count,
              COUNT(*) FILTER (
                WHERE status IN ('failure', 'failed', 'timeout', 'cancelled')
              )::BIGINT AS failure_count
            FROM metrics.execution_records
            WHERE ($1::timestamptz IS NULL OR created_at >= $1)
            GROUP BY adapter
            """,
            cutoff,
        )
    finally:
        await conn.close()

    metrics: dict[str, dict[str, int]] = {
        "prefect": {"selected": 0, "executions": 0, "success": 0, "failure": 0},
        "agno": {"selected": 0, "executions": 0, "success": 0, "failure": 0},
        "llamaindex": {"selected": 0, "executions": 0, "success": 0, "failure": 0},
    }

    for row in selected_rows:
        adapter = row["adapter"]
        if adapter not in metrics:
            metrics[adapter] = {
                "selected": 0,
                "executions": 0,
                "success": 0,
                "failure": 0,
            }
        metrics[adapter]["selected"] = int(row["selected_count"])

    for row in execution_rows:
        adapter = row["adapter"]
        if adapter not in metrics:
            metrics[adapter] = {
                "selected": 0,
                "executions": 0,
                "success": 0,
                "failure": 0,
            }
        metrics[adapter]["executions"] = int(row["execution_count"])
        metrics[adapter]["success"] = int(row["success_count"])
        metrics[adapter]["failure"] = int(row["failure_count"])

    return metrics


_PROM_LINE_RE = re.compile(r"^([a-zA-Z_:][a-zA-Z0-9_:]*)\{([^}]*)\}\s+([0-9eE+.\-]+)$")

_SUCCESS_STATUSES = frozenset({"success", "completed"})
_FAILURE_STATUSES = frozenset({"failure", "failed", "timeout", "cancelled"})
_EXPECTED_ADAPTERS = ("prefect", "agno", "llamaindex")


#: The loopback endpoint ``metrics engines`` reads unless ``--metrics-url``
#: overrides it. It is the one URL fetched without the public-URL check.
_LOCAL_METRICS_HOST = "127.0.0.1"
_LOCAL_METRICS_URL = f"http://{_LOCAL_METRICS_HOST}:8680/metrics"


class _NoRedirectHandler(urllib_request.HTTPRedirectHandler):
    """Refuse redirects, so a checked URL cannot bounce to an unchecked one."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _dial(
    addresses: Sequence[str],
    port: int,
    timeout: float | None,
    source_address: Any,
) -> socket.socket:
    """Connect to the first of ``addresses`` that accepts the connection."""
    last_error: OSError | None = None
    for address in addresses:
        try:
            return socket.create_connection((address, port), timeout, source_address)
        except OSError as exc:
            last_error = exc
    raise last_error or OSError("no address to connect to")


class _PinnedHTTPConnection(http.client.HTTPConnection):
    """HTTP connection that dials ``addresses`` instead of resolving ``host``.

    ``host`` still names the server in the ``Host`` header; only the socket
    is dialled at a pinned address, so the name is not looked up again.
    """

    source_address: Any

    def __init__(self, host: str, *, addresses: Sequence[str], **kwargs: Any) -> None:
        super().__init__(host, **kwargs)
        self._addresses = tuple(addresses)

    def connect(self) -> None:
        self.sock = _dial(self._addresses, self.port, self.timeout, self.source_address)


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPS connection dialled at ``addresses`` with TLS still naming ``host``.

    SNI is sent for, and the certificate is verified against, the original
    hostname; only the socket is dialled at a pinned address.
    """

    source_address: Any
    _context: ssl.SSLContext

    def __init__(self, host: str, *, addresses: Sequence[str], **kwargs: Any) -> None:
        super().__init__(host, **kwargs)
        self._addresses = tuple(addresses)

    def connect(self) -> None:
        raw = _dial(self._addresses, self.port, self.timeout, self.source_address)
        self.sock = self._context.wrap_socket(raw, server_hostname=self.host)


class _PinnedHTTPHandler(urllib_request.HTTPHandler):
    """Open http requests with :class:`_PinnedHTTPConnection`."""

    def __init__(self, addresses: Sequence[str], **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._addresses = addresses

    def http_open(self, req: urllib_request.Request) -> Any:
        return self.do_open(
            cast("Any", _PinnedHTTPConnection), req, addresses=self._addresses
        )


class _PinnedHTTPSHandler(urllib_request.HTTPSHandler):
    """Open https requests with :class:`_PinnedHTTPSConnection`."""

    _context: ssl.SSLContext

    def __init__(self, addresses: Sequence[str], **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._addresses = addresses

    def https_open(self, req: urllib_request.Request) -> Any:
        return self.do_open(
            cast("Any", _PinnedHTTPSConnection),
            req,
            context=self._context,
            addresses=self._addresses,
        )


def _open_url(
    url: str,
    timeout: float,
    *,
    addresses: Sequence[str],
    context: ssl.SSLContext | None = None,
) -> Any:
    """Open ``url`` by dialling ``addresses`` only.

    ``addresses`` are the addresses ``url`` was already resolved to, so the
    connection cannot land where a second lookup points. The original host
    is still sent in the ``Host`` header and, for https, in TLS SNI and
    certificate verification. Redirects and environment proxies are not
    used, because both would resolve the name again.
    """
    handler: urllib_request.BaseHandler
    if urlparse(url).scheme == "https":
        handler = _PinnedHTTPSHandler(addresses, context=context)
    else:
        handler = _PinnedHTTPHandler(addresses)
    opener = urllib_request.build_opener(
        urllib_request.ProxyHandler({}), _NoRedirectHandler(), handler
    )
    return opener.open(url, timeout=timeout)  # nosec  # nosemgrep: dynamic-urllib-use-detected


def _validate_override_url(url: str, source: str) -> tuple[str, ...]:
    """Reject an operator-supplied URL that is not a public http(s) endpoint.

    ``source`` names the input (``--metrics-url``, ``--mcp-url`` or
    ``MAHAVISHNU_MCP_URL``) so the error says which one to fix. The name is
    resolved once and every address it resolved to must be public, which
    keeps a command-line argument from reaching an internal service or a
    cloud metadata endpoint. The approved addresses are returned so a
    caller that fetches the URL can dial them without a second lookup.

    Raises:
        typer.BadParameter: If the URL is not a public http(s) URL.
    """
    parsed = urlparse(url)
    if parsed.username is not None or parsed.password is not None:
        raise typer.BadParameter(f"{source} must not carry a username or password")
    try:
        return tuple(resolve_public_addresses(url))
    except (ValueError, PermissionError) as exc:
        raise typer.BadParameter(
            f"{source} is not a public http(s) URL: {exc}"
        ) from exc


def _fetch_prometheus_body(metrics_url: str) -> str:
    """Fetch the raw Prometheus exposition text body from ``metrics_url``.

    ``metrics_url`` is the ``--metrics-url`` value. Its default is
    mahavishnu's own loopback endpoint and is dialled at that address as
    is; any other value is an override and must be a public http(s) URL.
    The name is resolved once, every address it resolved to is checked,
    and the connection dials one of those addresses, so the URL cannot be
    pointed at a blocked address after the check.

    Raises:
        RuntimeError: If the URL cannot be reached (URLError).
        typer.BadParameter: If the URL is an override that is not public.
    """
    if metrics_url == _LOCAL_METRICS_URL:
        addresses: tuple[str, ...] = (_LOCAL_METRICS_HOST,)
    else:
        addresses = _validate_override_url(metrics_url, "--metrics-url")
    try:
        with _open_url(metrics_url, 2.0, addresses=addresses) as response:
            return response.read().decode("utf-8", errors="replace")
    except urllib_error.URLError as exc:
        raise RuntimeError(
            f"failed to fetch Prometheus metrics from {metrics_url}: {exc}"
        ) from exc


def _parse_labels(raw: str) -> dict[str, str]:
    """Parse a Prometheus label set like ``a="1",b="2"`` into a dict."""
    labels: dict[str, str] = {}
    for chunk in raw.split(","):
        if "=" not in chunk:
            continue
        key, value = chunk.split("=", 1)
        labels[key.strip()] = value.strip().strip('"')
    return labels


def _apply_status_counts(
    metrics: dict[str, dict[str, int]],
    adapter: str,
    status: str,
    value: int,
) -> None:
    """Increment ``metrics[adapter]`` counters based on the status label.

    Always bumps ``executions``; additionally bumps ``success`` or
    ``failure`` when the status matches one of the known sets.
    """
    metrics[adapter]["executions"] += value
    if status in _SUCCESS_STATUSES:
        metrics[adapter]["success"] += value
    elif status in _FAILURE_STATUSES:
        metrics[adapter]["failure"] += value


def _record_metric(
    metrics: dict[str, dict[str, int]],
    metric_name: str,
    adapter: str,
    labels: dict[str, str],
    value: int,
) -> None:
    """Increment the correct per-adapter counter for a single parsed line."""
    status = labels.get("status", "")
    if metric_name == "mahavishnu_routing_decisions_total":
        metrics[adapter]["selected"] += value
    elif metric_name in (
        "mahavishnu_adapter_executions_total",
        "mahavishnu_workflows_total",
    ):
        # workflows_total is a fallback when adapter_executions_total
        # is not populated by the engine.
        _apply_status_counts(metrics, adapter, status, value)


def _process_prometheus_line(
    line: str,
    metrics: dict[str, dict[str, int]],
) -> None:
    """Parse one Prometheus line and update ``metrics`` in place.

    Skips blank lines, comments, malformed lines, non-adapter metrics,
    and non-integer values. All failure modes are silent because
    Prometheus text format tolerates garbage gracefully.
    """
    line = line.strip()
    if not line or line.startswith("#"):
        return
    match = _PROM_LINE_RE.match(line)
    if not match:
        return

    metric_name, raw_labels, raw_value = match.groups()
    labels = _parse_labels(raw_labels)
    adapter = labels.get("adapter")
    if not adapter:
        return

    try:
        value = int(float(raw_value))
    except ValueError:
        return

    _record_metric(metrics, metric_name, adapter, labels, value)


def _ensure_expected_adapters(metrics: dict[str, dict[str, int]]) -> None:
    """Guarantee every expected adapter row exists with zeroed counters."""
    for adapter in _EXPECTED_ADAPTERS:
        metrics.setdefault(
            adapter,
            {"selected": 0, "executions": 0, "success": 0, "failure": 0},
        )


def _load_engine_metrics_from_prometheus(
    metrics_url: str,
) -> dict[str, dict[str, int]]:
    """Load engine metrics by parsing Prometheus exposition text."""
    body = _fetch_prometheus_body(metrics_url)

    metrics: dict[str, dict[str, int]] = defaultdict(
        lambda: {"selected": 0, "executions": 0, "success": 0, "failure": 0}
    )

    for line in body.splitlines():
        _process_prometheus_line(line, metrics)

    _ensure_expected_adapters(metrics)
    return dict(metrics)


@metrics_app.command("collect")
def collect_metrics(
    create_issues: bool = typer.Option(
        False,
        "--create-issues",
        help="Create coordination issues for repos below coverage threshold",
    ),
    min_coverage: float = typer.Option(
        80.0,
        "--min-coverage",
        help="Minimum coverage threshold (default: 80.0)",
    ),
    store_metrics: bool = typer.Option(
        False,
        "--store-metrics",
        help="Store metrics in Session-Buddy for historical tracking",
    ),
    output_format: str = typer.Option(
        "text",
        "--output",
        help="Output format: text or json",
    ),
):
    """Collect metrics across all repositories in the ecosystem.

    This command scans all repositories defined in settings/ecosystem.yaml,
    collects test coverage data, and generates a comprehensive report.

    Example:
        mahavishnu metrics collect --create-issues --min-coverage 80
    """
    # Import here to avoid circular dependency. NOTE: scripts/collect_metrics.py
    # is a zero-byte stub in this repo, so the module resolves but exposes no
    # ``main``; the directive records that known gap rather than hiding it.
    from scripts.collect_metrics import (
        main as collect_main,  # ty: ignore[missing-module-member]
    )

    # Set up sys.argv to pass arguments to the collect script
    sys.argv = [
        "collect_metrics",
    ]

    if create_issues:
        sys.argv.append("--create-issues")
        sys.argv.append(f"--min-coverage={min_coverage}")

    if store_metrics:
        sys.argv.append("--store-metrics")

    if output_format:
        sys.argv.append(f"--output={output_format}")

    # Run the collector
    try:
        exit_code = collect_main()
        sys.exit(exit_code)
    except (  # CLI entry point — broad catch is the documented contract
        Exception  # noqa: BLE001, RUF100
    ) as e:
        console.print(f"[red]Error collecting metrics:[/red] {e}")
        sys.exit(1)


@metrics_app.command("report")
def generate_report(
    format: str = typer.Option(
        "text",
        "--format",
        help="Report format: text, json, or markdown",
    ),
    output: Path | None = typer.Option(
        None,
        "--output",
        "-o",
        help="Output file path (default: stdout)",
    ),
):
    """Generate a comprehensive metrics report.

    Creates a detailed report of test coverage and quality metrics
    across all repositories.

    Example:
        mahavishnu metrics report --format markdown --output metrics.md
    """
    console.print("[yellow]Generating metrics report...[/yellow]")

    # For now, delegate to collect_metrics
    # TODO: Generate more comprehensive reports with historical data
    # NOTE: scripts/collect_metrics.py is a zero-byte stub, so this import
    # cannot resolve at runtime. The directive records that known gap.
    from scripts.collect_metrics import (
        main as collect_main,  # ty: ignore[missing-module-member]
    )

    sys.argv = ["collect_metrics", f"--output={format}"]

    try:
        exit_code = collect_main()

        if output:
            console.print(f"[green]Report saved to:[/green] {output}")

        sys.exit(exit_code)
    except (  # CLI entry point — broad catch is the documented contract
        Exception  # noqa: BLE001, RUF100
    ) as e:
        console.print(f"[red]Error generating report:[/red] {e}")
        sys.exit(1)


@metrics_app.command("status")
def show_status(
    repo: str | None = typer.Option(
        None,
        "--repo",
        "-r",
        help="Show status for specific repository",
    ),
    role: str | None = typer.Option(
        None,
        "--role",
        help="Filter by repository role",
    ),
):
    """Show current metrics status.

    Displays the current state of test coverage and quality metrics.
    Can filter by specific repository or role.

    Example:
        mahavishnu metrics status --repo mahavishnu
        mahavishnu metrics status --role tool
    """
    import yaml

    console.print("[cyan]📊 Mahavishnu Ecosystem Metrics Status[/cyan]\n")

    # Load repository catalog
    repos_path = Path("settings/ecosystem.yaml")
    with open(repos_path) as f:
        data = yaml.safe_load(f)

    repos = data.get("repos", [])

    # Filter repos if requested
    if repo:
        repos = [r for r in repos if r.get("name") == repo]
    if role:
        repos = [r for r in repos if r.get("role") == role]

    if not repos:
        console.print("[yellow]No repositories found matching criteria[/yellow]")
        sys.exit(0)

    # Create table
    table = Table(title="Repository Coverage Status")
    table.add_column("Repository", style="cyan")
    table.add_column("Role", style="magenta")
    table.add_column("Coverage", style="green")
    table.add_column("Files", style="blue")
    table.add_column("Status", style="yellow")

    # Collect coverage data. NOTE: scripts/collect_metrics.py is a zero-byte
    # stub, so this import cannot resolve at runtime. The directive records
    # that known gap.
    from scripts.collect_metrics import (
        get_coverage_from_file,  # ty: ignore[missing-module-member]
    )

    for repo_data in repos:
        repo_name = repo_data.get("name", "unknown")
        repo_path = Path(repo_data["path"])
        repo_role = repo_data.get("role", "unknown")

        coverage_file = repo_path / ".coverage"

        if coverage_file.exists():
            cov_data = get_coverage_from_file(repo_path)
            if "error" in cov_data:
                coverage = "Error"
                files = "N/A"
                status = "[red]✗[/red]"
            else:
                coverage_pct = cov_data.get("coverage", 0)
                files_tested = cov_data.get("files", 0)
                coverage = f"{coverage_pct:.1f}%"
                files = str(files_tested)

                if coverage_pct >= 80:
                    status = "[green]✓ Good[/green]"
                elif coverage_pct >= 60:
                    status = "[yellow]⚠ Fair[/yellow]"
                else:
                    status = "[red]✗ Poor[/red]"
        else:
            coverage = "N/A"
            files = "N/A"
            status = "[dim]○ No data[/dim]"

        table.add_row(repo_name, repo_role, coverage, files, status)

    console.print(table)
    console.print(f"\n[dim]Total repositories: {len(repos)}[/dim]")


@metrics_app.command("history")
def show_history(
    limit: int = typer.Option(
        10,
        "--limit",
        "-n",
        help="Number of historical snapshots to show",
    ),
):
    """Show historical metrics snapshots.

    Displays past metrics snapshots for trend analysis.

    Example:
        mahavishnu metrics history --limit 20
    """
    from pathlib import Path

    console.print("[cyan]📈 Metrics History[/cyan]\n")

    # Find metrics directory
    metrics_dir = Path.cwd() / "data" / "metrics"

    if not metrics_dir.exists():
        console.print("[yellow]No metrics history found[/yellow]")
        console.print(
            "[dim]Collect metrics with --store-metrics flag to enable history[/dim]"
        )
        return

    # Get all snapshot files, sorted by modification time (newest first)
    snapshots = sorted(
        metrics_dir.glob("metrics_*.json"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )[:limit]

    if not snapshots:
        console.print("[yellow]No metrics snapshots found[/yellow]")
        console.print("[dim]Directory exists but contains no snapshots[/dim]")
        return

    # Display snapshots
    table = Table(
        title=f"Last {len(snapshots)} Metrics Snapshots",
        show_header=True,
        header_style="bold magenta",
    )
    table.add_column("Timestamp", style="dim", width=19)
    table.add_column("Avg Coverage", justify="right")
    table.add_column("Repos", justify="right")
    table.add_column("Files", justify="right")
    table.add_column("Trend", width=8)

    prev_coverage = None
    import json

    for snapshot_path in snapshots:
        try:
            with open(snapshot_path) as f:
                data = json.load(f)

            timestamp_str = data["timestamp"][:19]  # Extract YYYY-MM-DD HH:MM:SS
            avg_cov = data["summary"]["avg_coverage"]
            repos = data["summary"]["repos_count"]
            files = data["summary"]["total_files_tested"]

            # Calculate trend
            if prev_coverage is not None:
                diff = avg_cov - prev_coverage
                if diff > 0:
                    trend = f"[green]↑+{diff:.1f}%[/green]"
                elif diff < 0:
                    trend = f"[red]↓{diff:.1f}%[/red]"
                else:
                    trend = "[dim]=[/dim]"
            else:
                trend = ""

            table.add_row(
                timestamp_str, f"{avg_cov:.1f}%", str(repos), str(files), trend
            )

            prev_coverage = avg_cov

        except (  # CLI entry point — broad catch is the documented contract
            Exception  # noqa: BLE001, RUF100
        ) as e:
            console.print(f"[red]Error reading {snapshot_path.name}: {e}[/red]")

    console.print(table)
    console.print(f"\n[dim]Total snapshots: {len(snapshots)}[/dim]")
    console.print(f"[dim]Metrics directory: {metrics_dir}[/dim]")


@metrics_app.command("dashboard")
def generate_dashboard(
    output: str = typer.Option(
        "metrics_dashboard.html",
        "--output",
        "-o",
        help="Output HTML file path (default: metrics_dashboard.html)",
    ),
    open_browser: bool = typer.Option(
        False,
        "--open",
        help="Open dashboard in browser after generation",
    ),
):
    """Generate an interactive HTML metrics dashboard.

    Creates a beautiful, interactive dashboard with charts and visualizations
    of test coverage across all repositories.

    Example:
        mahavishnu metrics dashboard --output metrics.html --open
    """
    import sys

    console.print("[cyan]📊 Generating Metrics Dashboard[/cyan]\n")

    # Import dashboard generator. NOTE: scripts/generate_metrics_dashboard.py is
    # a zero-byte stub, so this import cannot resolve at runtime. The directive
    # records that known gap.
    from scripts.generate_metrics_dashboard import (
        main as dashboard_main,  # ty: ignore[missing-module-member]
    )

    # Set up sys.argv
    sys.argv = ["generate_metrics_dashboard", f"--output={output}"]

    # Generate dashboard
    try:
        exit_code = dashboard_main()

        if exit_code == 0 and open_browser:
            import webbrowser

            output_path = Path(output).absolute()
            console.print("\n[cyan]Opening dashboard in browser...[/cyan]")
            webbrowser.open(f"file://{output_path}")

        sys.exit(exit_code)
    except (  # CLI entry point — broad catch is the documented contract
        Exception  # noqa: BLE001, RUF100
    ) as e:
        console.print(f"[red]Error generating dashboard:[/red] {e}")
        sys.exit(1)


@metrics_app.command("verify-endpoints")
def verify_endpoints(
    inventory: Path = typer.Option(
        Path("monitoring/ecosystem_metrics_inventory.yml"),
        "--inventory",
        help="Path to the ecosystem metrics inventory YAML.",
    ),
    write_verified_file: Path | None = typer.Option(
        Path("monitoring/file_sd/verified_metrics_targets.yml"),
        "--write-verified-file",
        help="Write successful probes to a Prometheus file_sd YAML file.",
    ),
    output_format: str = typer.Option(
        "text",
        "--output",
        help="Output format: text or json",
    ),
    timeout: float = typer.Option(
        2.0,
        "--timeout",
        help="Per-endpoint timeout in seconds.",
    ),
    service: list[str] = typer.Option(
        [],
        "--service",
        help="Probe only the named service. Repeat for multiple services.",
    ),
):
    """Probe ecosystem metrics endpoints and refresh verified Prometheus targets."""
    from scripts.verify_ecosystem_metrics import main as verify_main

    sys.argv = [
        "verify_ecosystem_metrics",
        f"--inventory={inventory}",
        f"--output={output_format}",
    ]

    if write_verified_file is not None:
        sys.argv.append(f"--write-verified-file={write_verified_file}")

    sys.argv.append(f"--timeout={timeout}")

    for service_name in service:
        sys.argv.extend(["--service", service_name])

    try:
        raise SystemExit(verify_main())
    except SystemExit as exc:
        raise typer.Exit(exc.code if isinstance(exc.code, int) else 1) from None
    except Exception as e:  # CLI entry point — broad catch is the documented contract
        console.print(f"[red]Error verifying metrics endpoints:[/red] {e}")
        raise typer.Exit(1) from e


def _fetch_engine_metrics(
    source_normalized: str,
    resolved_dsn: str | None,
    metrics_url: str,
    days: int | None,
) -> tuple[dict[str, dict[str, int]], str, list[str]]:
    """Fetch engine metrics from configured source, return (metrics, source, errors)."""
    metrics: dict[str, dict[str, int]] | None = None
    selected_source = ""
    errors: list[str] = []

    if source_normalized in {"auto", "postgres"}:
        if not resolved_dsn:
            if source_normalized == "postgres":
                console.print(
                    "[red]No PostgreSQL DSN found. Use --dsn or set "
                    "MAHAVISHNU_PERSISTENCE__POSTGRES_URL.[/red]"
                )
                raise typer.Exit(1)
            errors.append("postgres: no DSN configured")
        else:
            try:
                metrics = run_sync(
                    _load_engine_metrics_from_postgres(resolved_dsn, days)
                )
                selected_source = "postgres"
            except (
                Exception
            ) as exc:  # CLI entry point — broad catch is the documented contract
                errors.append(f"postgres: {exc}")
                if source_normalized == "postgres":
                    console.print(f"[red]PostgreSQL query failed:[/red] {exc}")
                    raise typer.Exit(1) from exc

    if metrics is None and source_normalized in {"auto", "prometheus"}:
        try:
            metrics = _load_engine_metrics_from_prometheus(metrics_url)
            selected_source = "prometheus"
        except (
            Exception
        ) as exc:  # CLI entry point — broad catch is the documented contract
            errors.append(f"prometheus: {exc}")
            if source_normalized == "prometheus":
                console.print(f"[red]Prometheus query failed:[/red] {exc}")
                raise typer.Exit(1) from exc

    if metrics is None:
        console.print("[yellow]No engine metrics source available.[/yellow]")
        for err in errors:
            console.print(f"[dim]- {err}[/dim]")
        raise typer.Exit(1)

    return metrics, selected_source, errors


def _build_engine_rows(metrics: dict[str, dict[str, int]]) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for engine in sorted(metrics.keys()):
        row = metrics[engine]
        executions = int(row.get("executions", 0))
        success = int(row.get("success", 0))
        success_rate = (success / executions * 100.0) if executions > 0 else 0.0
        rows.append(
            {
                "engine": engine,
                "selected": int(row.get("selected", 0)),
                "executions": executions,
                "success": success,
                "failure": int(row.get("failure", 0)),
                "success_rate_pct": round(success_rate, 2),
            }
        )
    return rows


def _render_engine_output(
    rows: list[dict[str, object]],
    output_format: str,
    selected_source: str,
    metrics_url: str,
    days: int | None,
    errors: list[str],
) -> None:
    if output_format == "json":
        console.print_json(
            json.dumps(
                {
                    "source": selected_source,
                    "days": days,
                    "metrics_url": metrics_url
                    if selected_source == "prometheus"
                    else None,
                    "engines": rows,
                    "warnings": errors if errors else [],
                }
            )
        )
        return

    if output_format != "table":
        console.print("[red]Invalid --output. Use: table or json[/red]")
        raise typer.Exit(2)

    table = Table(title=f"Engine Usage Metrics ({selected_source})")
    table.add_column("Engine", style="cyan")
    table.add_column("Selected", justify="right")
    table.add_column("Executions", justify="right")
    table.add_column("Success", justify="right")
    table.add_column("Failure", justify="right")
    table.add_column("Success Rate", justify="right")
    for row in rows:
        table.add_row(
            str(row["engine"]),
            str(row["selected"]),
            str(row["executions"]),
            str(row["success"]),
            str(row["failure"]),
            f"{row['success_rate_pct']:.2f}%",
        )
    console.print(table)
    if errors:
        console.print("[dim]Warnings:[/dim]")
        for err in errors:
            console.print(f"[dim]- {err}[/dim]")


@metrics_app.command("engines")
def engine_metrics(
    source: str = typer.Option(
        "auto",
        "--source",
        help="Data source: auto, postgres, or prometheus",
    ),
    dsn: str | None = typer.Option(
        None,
        "--dsn",
        help="PostgreSQL DSN for metrics schema (overrides env/settings)",
    ),
    metrics_url: str = typer.Option(
        _LOCAL_METRICS_URL,
        "--metrics-url",
        help="Prometheus metrics endpoint URL (used for prometheus/auto fallback); "
        "an override must be a public http(s) URL",
    ),
    days: int | None = typer.Option(
        None,
        "--days",
        help="Optional time window (days) for PostgreSQL queries",
    ),
    output_format: str = typer.Option(
        "table",
        "--output",
        help="Output format: table or json",
    ),
) -> None:
    """Show per-engine selection and execution outcomes.

    Displays per-engine selected, executions, success, and failure counts for:
    - prefect
    - agno
    - llamaindex
    """
    source_normalized = source.strip().lower()
    if source_normalized not in {"auto", "postgres", "prometheus"}:
        console.print("[red]Invalid --source. Use: auto, postgres, or prometheus[/red]")
        raise typer.Exit(2)

    resolved_dsn = _resolve_postgres_dsn(dsn)
    metrics, selected_source, errors = _fetch_engine_metrics(
        source_normalized, resolved_dsn, metrics_url, days
    )
    rows = _build_engine_rows(metrics)
    _render_engine_output(
        rows, output_format, selected_source, metrics_url, days, errors
    )


# `mahavishnu metrics verification` — Ultracode Phase 1 verification verdicts
# ---------------------------------------------------------------------------

VERIFICATION_KEY_PREFIX = "verification/"
ROUTING_DECISIONS_KEY_PREFIX = "routing-decisions/"


def _resolve_mcp_url(explicit_url: str | None) -> str:
    """Resolve the MCP HTTP URL with explicit > env > config precedence.

    Mirrors :func:`mahavishnu.core.bootstrap.resolve_mcp_url` but uses the
    *health.dependencies.mcp* host:port pair rather than the legacy MCP URL.
    Falls back to mahavishnu's own MCP server — the substrate that hosts
    the KV tools — when no configuration is present.

    The explicit ``--mcp-url`` value and ``MAHAVISHNU_MCP_URL`` are
    overrides and must be public http(s) URLs: the client presents
    mahavishnu's internal self-call credential to a loopback target, so an
    override that names loopback or a private address is refused. The
    settings file and the built-in default are the trusted local path and
    are used as configured.
    """
    if explicit_url:
        _validate_override_url(explicit_url, "--mcp-url")
        return explicit_url.rstrip("/")

    env_url = os.environ.get("MAHAVISHNU_MCP_URL")
    if env_url:
        _validate_override_url(env_url, "MAHAVISHNU_MCP_URL")
        return env_url.rstrip("/")

    settings_path = Path("settings/mahavishnu.yaml")
    if settings_path.exists():
        try:
            import yaml

            with settings_path.open() as f:
                data = yaml.safe_load(f) or {}
            health = data.get("health", {}) if isinstance(data, dict) else {}
            deps = health.get("dependencies", {}) if isinstance(health, dict) else {}
            mcp = deps.get("mcp") if isinstance(deps, dict) else None
            if isinstance(mcp, dict):
                host = mcp.get("host", "localhost")
                port = mcp.get("port", 8680)
                scheme = "https" if mcp.get("use_tls") else "http"
                return f"{scheme}://{host}:{port}".rstrip("/")
        except (
            OSError,
            YAMLError,
            ValueError,
        ) as e:  # unreadable settings
            logger.debug("MCP URL resolution skipped: %s", e)

    return DEFAULT_SUBSTRATE_MCP_URL


async def _fetch_mcp_entries(
    mcp_url: str,
    prefix: str,
) -> list[dict[str, Any]]:
    """Fetch all key/value entries under *prefix* via MCP's MCP HTTP API.

    Returns an empty list when MCP is unreachable so the CLI degrades
    gracefully (mirrors :class:`MCPStateBackend` semantics).
    """
    try:
        from mahavishnu.core.mcp_bridge import MCPClient
        from mahavishnu.mcp.internal_auth import is_loopback_url
    except ImportError as exc:
        raise RuntimeError("MCPClient not importable; cannot query MCP") from exc

    # Only a loopback target is mahavishnu's own server, the one the
    # internal self-call credential may be presented to. A public override
    # goes out unauthenticated.
    client = MCPClient(
        base_url=mcp_url, timeout=10.0, internal=is_loopback_url(mcp_url)
    )
    try:
        pairs = await client.kv_list(prefix)
    except Exception as exc:  # CLI entry point — broad catch is the documented contract
        console.print(f"[red]MCP unreachable at {mcp_url}:[/red] {exc}")
        raise typer.Exit(1) from exc
    finally:
        await client.aclose()

    entries: list[dict[str, Any]] = []
    for key, value in pairs:
        value_raw: Any = {}
        if value:
            try:
                value_raw = json.loads(value)
            except json.JSONDecodeError, TypeError:
                value_raw = {}
        entries.append(
            {"key": key, "value": value_raw if isinstance(value_raw, dict) else {}}
        )
    return entries


def _parse_since(value: str) -> datetime | None:
    """Parse a `--since` window string into a UTC cutoff datetime.

    Accepted formats: ``24h``, ``7d``, ``30m``. ``all`` / empty -> ``None``
    (no time filter applied).
    """
    if not value:
        return None
    normalized = value.strip().lower()
    if normalized in {"all", "none", "0"}:
        return None
    match = re.match(r"^(\d+)\s*([mhd])$", normalized)
    if match is None:
        console.print(
            f"[red]Invalid --since {value!r}. Use '24h', '7d', '30m', or 'all'.[/red]"
        )
        raise typer.Exit(2)
    magnitude = int(match.group(1))
    unit = match.group(2)
    if unit == "m":
        delta = timedelta(minutes=magnitude)
    elif unit == "h":
        delta = timedelta(hours=magnitude)
    else:
        delta = timedelta(days=magnitude)
    return datetime.now(UTC) - delta


def _entry_timestamp(entry: dict[str, Any]) -> datetime | None:
    """Return the most useful timestamp for a MCP entry value."""
    value = entry.get("value", {})
    if not isinstance(value, dict):
        return None
    for key in ("timestamp", "created_at", "ts"):
        raw = value.get(key)
        if not isinstance(raw, str):
            continue
        try:
            parsed = datetime.fromisoformat(raw)
        except ValueError:
            continue
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return parsed
    return None


def _filter_by_window(
    entries: list[dict[str, Any]],
    cutoff: datetime | None,
) -> list[dict[str, Any]]:
    """Drop entries whose value-timestamp predates *cutoff*."""
    if cutoff is None:
        return entries
    return [e for e in entries if (ts := _entry_timestamp(e)) is None or ts >= cutoff]


def _verification_consensus(value: dict[str, Any]) -> str:
    """Extract the consensus verdict from a verification entry value."""
    for key in ("consensus", "verdict", "decision"):
        raw = value.get(key)
        if isinstance(raw, str) and raw:
            return raw
    return "unknown"


def _verification_persisted(value: dict[str, Any]) -> bool:
    """Was the proposal persisted to its target after verification?"""
    raw = value.get("persisted", value.get("persisted_to_target"))
    return isinstance(raw, bool) and raw


def _routing_caller_kind(value: dict[str, Any]) -> str:
    """Extract caller_kind from a routing-decision entry value."""
    raw = value.get("caller_kind", value.get("source"))
    return raw if isinstance(raw, str) and raw else "unknown"


def _routing_async_callback(value: dict[str, Any]) -> bool:
    """Was the dispatch invoked with async_callback=True?"""
    raw = value.get("async_callback")
    return isinstance(raw, bool) and raw


def _collect_verification_stats(
    filtered: list[dict[str, Any]],
) -> tuple[dict[str, int], int, int, list[dict[str, Any]]]:
    """Aggregate consensus counts, persist failures, and the recent verdicts."""
    consensus_counts: dict[str, int] = defaultdict(int)
    persist_failures = 0
    recent: list[dict[str, Any]] = []

    for entry in filtered[-20:]:
        value = entry["value"]
        ts = _entry_timestamp(entry)
        recent.append(
            {
                "key": entry["key"],
                "consensus": _verification_consensus(value),
                "persisted": _verification_persisted(value),
                "timestamp": ts.isoformat() if ts is not None else None,
            }
        )

    for entry in filtered:
        value = entry["value"]
        consensus_counts[_verification_consensus(value)] += 1
        if not _verification_persisted(value):
            persist_failures += 1

    return consensus_counts, persist_failures, len(filtered), recent


def _render_verification_summary_table(
    total: int,
    consensus_counts: dict[str, int],
    reject_rate: float,
    persist_failure_rate: float,
) -> None:
    """Render the verification summary table."""
    summary = Table(title="Summary", show_header=True, header_style="bold magenta")
    summary.add_column("Metric", style="cyan")
    summary.add_column("Value", style="white")
    summary.add_row("Total verdicts", str(total))
    summary.add_row(
        "Reject rate",
        f"{reject_rate * 100:.1f}%",
    )
    summary.add_row(
        "Persist-failure rate",
        f"{persist_failure_rate * 100:.1f}%",
    )
    for consensus_name in sorted(consensus_counts.keys()):
        summary.add_row(
            f"Consensus={consensus_name}", str(consensus_counts[consensus_name])
        )
    console.print(summary)


def _render_verification_recent_table(recent: list[dict[str, Any]]) -> None:
    """Render the most-recent-verdicts table (or the empty-window notice)."""
    if recent:
        console.print()
        recent_table = Table(
            title="Most Recent Verdicts (last 20)",
            show_header=True,
            header_style="bold magenta",
        )
        recent_table.add_column("Timestamp", style="dim", width=19)
        recent_table.add_column("Consensus", style="cyan")
        recent_table.add_column("Persisted", style="white")
        recent_table.add_column("Proposal Key", style="dim")
        for row in recent:
            ts_display = row["timestamp"] or "n/a"
            if ts_display != "n/a":
                ts_display = ts_display[:19]
            persisted_display = (
                "[green]yes[/green]" if row["persisted"] else "[red]no[/red]"
            )
            recent_table.add_row(
                ts_display, row["consensus"], persisted_display, row["key"]
            )
        console.print(recent_table)
    else:
        console.print("\n[yellow]No verification records in window.[/yellow]")


def _render_verification_output(
    entries: list[dict[str, Any]],
    *,
    cutoff: datetime | None,
    output_format: str,
    mcp_url: str,
) -> None:
    """Render the `mahavishnu metrics verification` output."""
    filtered = _filter_by_window(entries, cutoff)

    consensus_counts, persist_failures, total, recent = _collect_verification_stats(
        filtered
    )

    persist_failure_rate = (persist_failures / total) if total > 0 else 0.0
    reject_rate = (consensus_counts.get("reject", 0) / total) if total > 0 else 0.0

    if output_format == "json":
        console.print_json(
            json.dumps(
                {
                    "source": "mcp",
                    "mcp_url": mcp_url,
                    "prefix": VERIFICATION_KEY_PREFIX,
                    "since": cutoff.isoformat() if cutoff else None,
                    "total": total,
                    "consensus_distribution": dict(consensus_counts),
                    "reject_rate": round(reject_rate, 4),
                    "persist_failure_rate": round(persist_failure_rate, 4),
                    "recent": recent,
                },
                default=str,
            )
        )
        return

    if output_format != "table":
        console.print("[red]Invalid --output. Use: table or json[/red]")
        raise typer.Exit(2)

    console.print("[cyan]Ultracode Phase 1 — Verification Verdicts[/cyan]\n")
    console.print(f"[dim]MCP URL: {mcp_url}[/dim]")
    console.print(f"[dim]Key prefix: {VERIFICATION_KEY_PREFIX}[/dim]")
    console.print(
        f"[dim]Window: since {cutoff.isoformat() if cutoff else 'all'}[/dim]\n"
    )

    _render_verification_summary_table(
        total,
        consensus_counts,
        reject_rate,
        persist_failure_rate,
    )
    _render_verification_recent_table(recent)


@metrics_app.command("verification")
def verification_metrics(
    since: str = typer.Option(
        "24h",
        "--since",
        help="Time window filter: '24h', '7d', '30m', or 'all' (no filter).",
    ),
    mcp_url: str | None = typer.Option(
        None,
        "--mcp-url",
        help="Override MCP HTTP URL (also: MAHAVISHNU_MCP_URL); "
        "an override must be a public http(s) URL.",
    ),
    output_format: str = typer.Option(
        "table",
        "--output",
        help="Output format: table or json",
    ),
) -> None:
    """Show ultracode Phase 1 verification verdicts from MCP.

    Reads MCP under the ``verification/`` key prefix and renders a summary
    of consensus distribution, reject rate, persist-failure rate, and the
    most recent 20 verdicts.

    Precedence for the MCP URL: ``--mcp-url`` > ``MAHAVISHNU_MCP_URL`` >
    ``settings/mahavishnu.yaml -> health.dependencies.mcp`` > ``localhost:8680``.
    An override must be a public http(s) URL; the settings file and
    ``localhost:8680`` are the trusted local path.

    Examples:
        mahavishnu metrics verification
        mahavishnu metrics verification --since 7d --output json
    """
    effective_url = _resolve_mcp_url(mcp_url)
    cutoff = _parse_since(since)
    entries = run_sync(_fetch_mcp_entries(effective_url, VERIFICATION_KEY_PREFIX))
    _render_verification_output(
        entries,
        cutoff=cutoff,
        output_format=output_format,
        mcp_url=effective_url,
    )


# ---------------------------------------------------------------------------
# `mahavishnu metrics dispatch` — Ultracode Phase 3 routing-decision metrics
# ---------------------------------------------------------------------------


def _render_dispatch_output(
    entries: list[dict[str, Any]],
    *,
    cutoff: datetime | None,
    output_format: str,
    mcp_url: str,
) -> None:
    """Render the `mahavishnu metrics dispatch` output."""
    filtered = _filter_by_window(entries, cutoff)

    caller_counts: dict[str, int] = defaultdict(int)
    async_callback_count = 0
    total = len(filtered)
    recent: list[dict[str, Any]] = []

    for entry in filtered[-20:]:
        value = entry["value"]
        caller_kind = _routing_caller_kind(value)
        is_async = _routing_async_callback(value)
        ts = _entry_timestamp(entry)
        recent.append(
            {
                "key": entry["key"],
                "caller_kind": caller_kind,
                "async_callback": is_async,
                "timestamp": ts.isoformat() if ts is not None else None,
            }
        )

    for entry in filtered:
        value = entry["value"]
        caller_counts[_routing_caller_kind(value)] += 1
        if _routing_async_callback(value):
            async_callback_count += 1

    async_rate = (async_callback_count / total) if total > 0 else 0.0

    if output_format == "json":
        console.print_json(
            json.dumps(
                {
                    "source": "mcp",
                    "mcp_url": mcp_url,
                    "prefix": ROUTING_DECISIONS_KEY_PREFIX,
                    "since": cutoff.isoformat() if cutoff else None,
                    "total": total,
                    "per_caller_kind": dict(caller_counts),
                    "async_callback_count": async_callback_count,
                    "async_callback_rate": round(async_rate, 4),
                    "recent": recent,
                },
                default=str,
            )
        )
        return

    if output_format != "table":
        console.print("[red]Invalid --output. Use: table or json[/red]")
        raise typer.Exit(2)

    console.print("[cyan]Ultracode Phase 3 — Routing Dispatch Metrics[/cyan]\n")
    console.print(f"[dim]MCP URL: {mcp_url}[/dim]")
    console.print(f"[dim]Key prefix: {ROUTING_DECISIONS_KEY_PREFIX}[/dim]")
    console.print(
        f"[dim]Window: since {cutoff.isoformat() if cutoff else 'all'}[/dim]\n"
    )

    summary = Table(
        title="Per-Caller-Kind Quota Usage",
        show_header=True,
        header_style="bold magenta",
    )
    summary.add_column("caller_kind", style="cyan")
    summary.add_column("Dispatches", justify="right")
    for caller_kind in sorted(caller_counts.keys()):
        summary.add_row(caller_kind, str(caller_counts[caller_kind]))
    summary.add_row("[bold]Total[/bold]", str(total))
    console.print(summary)

    stats = Table(
        title="Async Callback Stats", show_header=True, header_style="bold magenta"
    )
    stats.add_column("Metric", style="cyan")
    stats.add_column("Value", style="white")
    stats.add_row("Async callback count", str(async_callback_count))
    stats.add_row("Async callback rate", f"{async_rate * 100:.1f}%")
    console.print(stats)

    if recent:
        console.print()
        recent_table = Table(
            title="Most Recent Dispatches (last 20)",
            show_header=True,
            header_style="bold magenta",
        )
        recent_table.add_column("Timestamp", style="dim", width=19)
        recent_table.add_column("caller_kind", style="cyan")
        recent_table.add_column("async_callback", style="white")
        recent_table.add_column("Decision Key", style="dim")
        for row in recent:
            ts_display = row["timestamp"] or "n/a"
            if ts_display != "n/a":
                ts_display = ts_display[:19]
            async_display = (
                "[green]yes[/green]" if row["async_callback"] else "[dim]no[/dim]"
            )
            recent_table.add_row(
                ts_display, row["caller_kind"], async_display, row["key"]
            )
        console.print(recent_table)
    else:
        console.print("\n[yellow]No dispatch records in window.[/yellow]")


@metrics_app.command("dispatch")
def dispatch_metrics(
    since: str = typer.Option(
        "24h",
        "--since",
        help="Time window filter: '24h', '7d', '30m', or 'all' (no filter).",
    ),
    mcp_url: str | None = typer.Option(
        None,
        "--mcp-url",
        help="Override MCP HTTP URL (also: MAHAVISHNU_MCP_URL); "
        "an override must be a public http(s) URL.",
    ),
    output_format: str = typer.Option(
        "table",
        "--output",
        help="Output format: table or json",
    ),
) -> None:
    """Show ultracode Phase 3 routing-dispatch metrics from MCP.

    Reads MCP under the ``routing-decisions/`` key prefix and renders
    per-caller-kind quota usage, async-callback stats, and the most recent
    20 dispatches.

    Precedence for the MCP URL: ``--mcp-url`` > ``MAHAVISHNU_MCP_URL`` >
    ``settings/mahavishnu.yaml -> health.dependencies.mcp`` > ``localhost:8680``.
    An override must be a public http(s) URL; the settings file and
    ``localhost:8680`` are the trusted local path.

    Examples:
        mahavishnu metrics dispatch
        mahavishnu metrics dispatch --since 7d --output json
    """
    effective_url = _resolve_mcp_url(mcp_url)
    cutoff = _parse_since(since)
    entries = run_sync(_fetch_mcp_entries(effective_url, ROUTING_DECISIONS_KEY_PREFIX))
    _render_dispatch_output(
        entries,
        cutoff=cutoff,
        output_format=output_format,
        mcp_url=effective_url,
    )


@metrics_app.command("bodai")
def show_bodai_events(
    queue_path: Path = typer.Option(
        Path("~/.mahavishnu/bodai-events.json"),
        "--queue-path",
        help="Path to the Bodai event queue file (JSON list of envelopes).",
    ),
    state_path: Path | None = typer.Option(
        None,
        "--state-path",
        help="Optional output path where drained envelopes are persisted.",
    ),
) -> None:
    """Render Bodai event summaries from the local queue file.

    Each envelope is printed as a one-line ``[source] topic key=value`` summary
    (matches ``format_bodai_summary``). When ``--state-path`` is given the
    drained envelopes are written there so a follow-up run can resume.

    Examples:
        mahavishnu metrics bodai
        mahavishnu metrics bodai --queue-path /tmp/q.json --state-path /tmp/s.json
    """
    from oneiric.runtime.events import EventEnvelope as OneiricEventEnvelope

    from mahavishnu.core.events.bodai_subscriber import (
        _read_queue,
        format_bodai_summary,
    )

    envelopes = _read_queue(queue_path)
    if state_path is not None:
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(json.dumps(envelopes, indent=2, sort_keys=True))
    for raw in envelopes:
        try:
            # Queue entries are written by ``_envelope_to_dict`` in the
            # canonical Oneiric shape (``topic`` / ``payload`` / ``headers``);
            # build the msgspec Struct directly so ``format_bodai_summary``
            # sees the attributes it expects.
            envelope = OneiricEventEnvelope(
                topic=str(raw.get("topic", "")),
                payload=dict(raw.get("payload") or {}),
                headers=dict(raw.get("headers") or {}),
            )
        except Exception as exc:  # CLI entry point — broad catch is the documented contract  # noqa: BLE001, RUF100
            console.print(f"[warn] skipping malformed envelope: {exc}")
            continue
        # ``format_bodai_summary`` emits literal ``[source]`` brackets, which
        # the Rich Console would otherwise interpret as markup style tags.
        # Disable markup for the summary line so the brackets reach stdout.
        console.print(format_bodai_summary(envelope), markup=False)


# Phase A (v1.5 Bifrost spec §5.7) — ``mahavishnu metrics llm-dispatch`` subcommand.
# Reads from the per-server CollectorRegistry (the canonical
# ``mahavishnu.observability.prometheus_metrics.get_llm_dispatch_metrics_registry``)
# and renders the four LLM dispatch series introduced by the v1.5 spec:
#   - mahavishnu_llm_dispatch_total{outcome, provider, route_class}
#   - mahavishnu_llm_dispatch_latency_seconds{provider, route_class}
#   - mahavishnu_llm_dispatch_failures_total{provider, reason}
#   - mahavishnu_llm_local_dispatch_total{outcome, provider, route_class}
# (Phase G, REQ-007). Zero series is acceptable pre-Phase B; once
# the Agno adapter's _llm_dispatch_heartbeat starts emitting
# (Phase B deliverable) the counters populate.
@metrics_app.command("llm-dispatch")
def llm_dispatch_metrics(
    source: str = typer.Option(
        "auto",
        "--source",
        help="Metrics source: 'auto' (default), 'prom' (Prometheus registry), or 'otel' (reserved).",
    ),
    output_format: str = typer.Option(
        "table",
        "--output",
        help="Output format: table or json.",
    ),
    provider: str = typer.Option(
        "all",
        "--provider",
        help="Filter by provider: 'all' (default), 'minimax', 'anthropic', 'llama-server'.",
    ),
) -> None:
    """Show LLM dispatch metrics from the per-server registry.

    Reads the 4 LLM dispatch series from
    ``prometheus_metrics.get_llm_dispatch_metrics_registry()`` and renders
    them as a table (default) or JSON. The ``--provider`` filter
    matches the ``provider`` label on each series.

    Precedence for the source: ``--source`` flag, otherwise 'auto'
    (which uses the per-server CollectorRegistry in-process — the
    OTel source is reserved for a future release).

    Examples:
        mahavishnu metrics llm-dispatch
        mahavishnu metrics llm-dispatch --output json
        mahavishnu metrics llm-dispatch --provider llama-server
    """
    if source not in {"auto", "prom", "otel"}:
        console.print(f"[red]unsupported --source: {source!r}[/red]")
        raise typer.Exit(2)
    if output_format not in {"table", "json"}:
        console.print(f"[red]unsupported --output: {output_format!r}[/red]")
        raise typer.Exit(2)

    from prometheus_client import generate_latest

    from mahavishnu.observability.prometheus_metrics import (
        get_llm_dispatch_metrics_registry,
    )

    registry = get_llm_dispatch_metrics_registry()
    text = generate_latest(registry).decode()
    series = _parse_llm_dispatch_prometheus_text(
        text,
        provider_filter=None if provider == "all" else provider,
    )

    if output_format == "json":
        console.print(json.dumps(series, indent=2, sort_keys=True))
    else:
        _render_llm_dispatch_table(series)


def _parse_llm_dispatch_prometheus_text(
    text: str,
    *,
    provider_filter: str | None,
) -> list[dict[str, object]]:
    """Parse the per-server LLM dispatch Prom text and return a row list.

    Each row is a dict with keys: ``series``, ``labels`` (parsed
    label set), ``value`` (numeric), and ``timestamp`` (when present).
    The ``provider_filter`` (if set) restricts to lines whose
    ``provider=`` label matches.
    """
    import re

    rows: list[dict[str, object]] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        # Match "<series>{<labels>} <value>" or "<series> <value>".
        match = re.match(
            r"^(?P<series>[a-zA-Z_][a-zA-Z0-9_]*)"
            r"(?:\{(?P<labels>[^}]*)\})?\s+"
            r"(?P<value>-?\d+(?:\.\d+)?(?:e[+-]?\d+)?)"
            r"(?:\s+(?P<ts>\d+))?$",
            line,
        )
        if not match:
            continue
        series_name = match.group("series")
        if not series_name.startswith("mahavishnu_llm_"):
            continue
        labels_raw = match.group("labels") or ""
        # Parse ``key="value"`` (Prometheus text-format escapes values
        # with double quotes; label values may also include commas and
        # equals inside the quotes, but ``split(",")`` is safe here
        # because the regex ``[^}]*`` already matched the bounded
        # braces correctly).
        labels: dict[str, str] = {}
        for pair in (p.strip() for p in labels_raw.split(",")):
            if "=" not in pair:
                continue
            key, value = pair.split("=", 1)
            key = key.strip()
            value = value.strip()
            if value.startswith('"') and value.endswith('"') and len(value) >= 2:
                value = value[1:-1]
            labels[key] = value
        if provider_filter is not None and labels.get("provider") != provider_filter:
            continue
        try:
            value = float(match.group("value"))
        except TypeError, ValueError:
            continue
        row: dict[str, object] = {
            "series": series_name,
            "labels": labels,
            "value": value,
        }
        if match.group("ts") is not None:
            row["timestamp"] = int(match.group("ts"))
        rows.append(row)
    return rows


def _render_llm_dispatch_table(rows: list[dict[str, Any]]) -> None:
    """Render the LLM dispatch series as a Rich table grouped by series."""
    if not rows:
        console.print(
            "[yellow]No LLM dispatch series in the per-server registry.[/yellow]"
        )
        return

    by_series: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        by_series.setdefault(str(row["series"]), []).append(row)

    for series_name in sorted(by_series):
        console.print(f"\n[bold cyan]{series_name}[/bold cyan]")
        table = Table(show_header=True, header_style="bold magenta")
        # Pull the union of label keys for this series.
        label_keys: list[str] = []
        for r in by_series[series_name]:
            for k in r["labels"]:
                if k not in label_keys:
                    label_keys.append(k)
        for k in label_keys:
            table.add_column(k)
        table.add_column("value", justify="right")
        for r in by_series[series_name]:
            row = [str(r["labels"].get(k, "")) for k in label_keys]
            row.append(str(r["value"]))
            table.add_row(*row)
        console.print(table)


def add_metrics_commands(app: typer.Typer) -> None:
    """Add metrics commands to the Mahavishnu CLI app.

    Args:
        app: The main Typer application
    """
    app.add_typer(metrics_app, name="metrics")
