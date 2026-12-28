"""CLI commands for content ingestion.

This module provides Typer commands for ingesting web content and documents
into the Mahavishnu knowledge ecosystem.

Example:
    $ mahavishnu ingest url https://blog.example.com/post
    $ mahavishnu ingest file document.pdf
    $ mahavishnu ingest batch blogs.txt
"""

from pathlib import Path
from typing import Literal

import structlog
import typer

from mahavishnu.core.async_patterns import run_sync

from ..core.embeddings import EmbeddingProvider
from ..ingesters.content_ingester import create_content_ingester
from ..ingesters.turboquant_compressor import TURBOQUANT_AVAILABLE

# Evaluated once at import time. Tests that need to override this must patch
# `mahavishnu.cli.ingestion_cli._DEFAULT_TURBOQUANT_BITS` directly (not the source flag).
_DEFAULT_TURBOQUANT_BITS: int | None = 4 if TURBOQUANT_AVAILABLE else None

logger = structlog.get_logger()
ingestion_app = typer.Typer(help="Content ingestion commands")


def _resolve_provider(name: str | None) -> EmbeddingProvider | None:
    """Map a CLI --provider string to the EmbeddingProvider enum.

    Returns ``None`` when ``name`` is ``None`` (caller wants the default
    oneiric probe-chain selection). Raises ``typer.BadParameter`` for
    unrecognised values so Typer renders a nice error and exits non-zero.
    """
    if name is None:
        return None
    try:
        return EmbeddingProvider(name)
    except ValueError:
        valid = ", ".join(p.value for p in EmbeddingProvider)
        raise typer.BadParameter(
            f"Unknown --provider {name!r}. Valid: {valid}"
        ) from None


def _resolve_fetcher(name: str) -> Literal["crow", "web_reader"]:
    """Map a CLI --fetcher string to the ingester's fetcher literal.

    Raises ``typer.BadParameter`` for unrecognised values so Typer renders
    a nice error and exits non-zero.
    """
    if name == "crow":
        return "crow"
    if name == "web_reader":
        return "web_reader"
    raise typer.BadParameter(f"Unknown --fetcher {name!r}. Valid: crow, web_reader")


def _resolve_pdf_parser(name: str) -> Literal["auto", "pypdf", "liteparse"]:
    """Map a CLI --pdf-parser string to the ingester's PDF parser literal.

    Raises ``typer.BadParameter`` for unrecognised values so Typer renders
    a nice error and exits non-zero.
    """
    if name == "auto":
        return "auto"
    if name == "pypdf":
        return "pypdf"
    if name == "liteparse":
        return "liteparse"
    raise typer.BadParameter(
        f"Unknown --pdf-parser {name!r}. Valid: auto, pypdf, liteparse"
    )


def _format_result(result: dict) -> None:
    """Format and display ingestion result.

    Args:
        result: Result dictionary from ingestion
    """
    if result["success"]:
        typer.secho(
            f"✅ Successfully ingested: {result['title'] or result['source']}",
            fg=typer.colors.GREEN,
        )
        typer.secho(f"   Type: {result['content_type']}", fg=typer.colors.BLUE)
        typer.secho(f"   Chunks: {result['chunk_count']}", fg=typer.colors.BLUE)
        typer.secho(
            f"   Embedding dim: {result['embedding_dimension']}", fg=typer.colors.BLUE
        )
        typer.secho(
            f"   Akosha: {'✓' if result['stored_in_akosha'] else '✗'}",
            fg=typer.colors.GREEN if result["stored_in_akosha"] else typer.colors.RED,
        )
        typer.secho(
            f"   Crackerjack: {'✓' if result['indexed_in_crackerjack'] else '✗'}",
            fg=typer.colors.GREEN
            if result["indexed_in_crackerjack"]
            else typer.colors.RED,
        )
    else:
        typer.secho(f"❌ Failed to ingest: {result['source']}", fg=typer.colors.RED)
        typer.secho(f"   Error: {result['error']}", fg=typer.colors.RED)


def _print_quality_drift(drift: dict) -> None:
    """Print the quality distribution of an ingestion run.

    Args:
        drift: The drift statistics, or the verdict against a
            baseline. The verdict carries its statistics under
            ``current_stats``.
    """
    stats = drift.get("current_stats", drift)
    typer.secho("\n📈 Quality drift:", fg=typer.colors.BLUE)
    typer.secho(f"   Documents: {stats.get('count', 0)}", fg=typer.colors.BLUE)
    typer.secho(f"   Mean: {stats.get('mean', 0.0):.3f}", fg=typer.colors.BLUE)
    typer.secho(f"   Variance: {stats.get('variance', 0.0):.4f}", fg=typer.colors.BLUE)
    typer.secho(
        f"   Range: {stats.get('min', 0.0):.3f} to {stats.get('max', 0.0):.3f}",
        fg=typer.colors.BLUE,
    )
    if drift.get("drift_detected"):
        typer.secho("   ⚠️  Drift detected:", fg=typer.colors.YELLOW)
        for alert in drift.get("alerts", []):
            typer.secho(f"     - {alert}", fg=typer.colors.YELLOW)


@ingestion_app.command("url")
def ingest_url(
    url: str = typer.Argument(..., help="URL to ingest"),
    chunk_size: int = typer.Option(
        1000, "--chunk-size", "-c", help="Maximum characters per chunk"
    ),
    chunk_overlap: int = typer.Option(
        200, "--chunk-overlap", "-o", help="Character overlap between chunks"
    ),
    output_dir: str = typer.Option(
        "ingested", "--output", "-d", help="Output directory"
    ),
    provider: str | None = typer.Option(
        None,
        "--provider",
        "-p",
        help=(
            "Deprecated embedding provider hint (accepted for backward "
            "compatibility; ignored). Embeddings use the fleet oneiric "
            "embedding configuration."
        ),
    ),
    fetcher: str = typer.Option(
        "crow",
        "--fetcher",
        help="Web fetch backend: crow (Crow web_extract, default) or web_reader",
    ),
    crow_url: str = typer.Option(
        "http://localhost:8693/mcp",
        "--crow-url",
        help="Crow MCP server URL (used when --fetcher crow)",
    ),
):
    """Ingest content from a URL.

    Fetches content from the given URL and stores it in:
    - Akosha knowledge graph with embeddings
    - Crackerjack semantic file index
    - Session-Buddy tracking

    Embedding backend selection is automatic: the fleet embedding
    configuration (``settings/embeddings.yaml`` plus overrides) selects
    the oneiric embedding client.

    Example:
        $ mahavishnu ingest url https://blog.example.com/post
        $ mahavishnu ingest url https://example.com --chunk-size 500
    """

    async def _ingest():
        ingester = create_content_ingester(
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
            output_dir=output_dir,
            turboquant_bits=_DEFAULT_TURBOQUANT_BITS,
            embedding_provider=_resolve_provider(provider),
            fetcher=_resolve_fetcher(fetcher),
            crow_url=crow_url,
        )

        async with ingester:
            result = await ingester.ingest_url(url)
            return result.to_dict()

    result = run_sync(_ingest())
    _format_result(result)

    # Exit with appropriate code
    raise typer.Exit(code=0 if result["success"] else 1)


@ingestion_app.command("file")
def ingest_file(
    file_path: str = typer.Argument(..., help="Path to file to ingest"),
    chunk_size: int = typer.Option(
        1000, "--chunk-size", "-c", help="Maximum characters per chunk"
    ),
    chunk_overlap: int = typer.Option(
        200, "--chunk-overlap", "-o", help="Character overlap between chunks"
    ),
    provider: str | None = typer.Option(
        None,
        "--provider",
        "-p",
        help=(
            "Deprecated embedding provider hint (accepted for backward "
            "compatibility; ignored). Embeddings use the fleet oneiric "
            "embedding configuration."
        ),
    ),
    pdf_parser: str = typer.Option(
        "auto",
        "--pdf-parser",
        help=(
            "PDF parser: auto (LiteParse if installed, else pypdf), pypdf, or liteparse"
        ),
    ),
    pdf_ocr: bool = typer.Option(
        False,
        "--pdf-ocr",
        help="Enable OCR for PDF parsing (slower; default off)",
    ),
):
    """Ingest content from a local file.

    Supports PDF, EPUB, Markdown, and text files. PDFs use LiteParse (Markdown
    output) when installed, with pypdf as the fallback; OCR is off by default.

    Embedding backend selection is automatic: the fleet embedding
    configuration selects the oneiric embedding client.

    Example:
        $ mahavishnu ingest file document.pdf
        $ mahavishnu ingest file book.epub
        $ mahavishnu ingest file report.pdf --pdf-parser liteparse --pdf-ocr
    """
    # Validate file exists
    path = Path(file_path)
    if not path.exists():
        typer.secho(f"❌ File not found: {file_path}", fg=typer.colors.RED)
        raise typer.Exit(code=1)

    async def _ingest():
        ingester = create_content_ingester(
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
            turboquant_bits=_DEFAULT_TURBOQUANT_BITS,
            embedding_provider=_resolve_provider(provider),
            pdf_parser=_resolve_pdf_parser(pdf_parser),
            pdf_ocr_enabled=pdf_ocr,
        )

        async with ingester:
            result = await ingester.ingest_file(file_path)
            return result.to_dict()

    result = run_sync(_ingest())
    _format_result(result)

    # Exit with appropriate code
    raise typer.Exit(code=0 if result["success"] else 1)


@ingestion_app.command("batch")
def ingest_batch(
    input_file: str = typer.Argument(..., help="File containing URLs (one per line)"),
    parallel: int = typer.Option(
        5, "--parallel", "-n", help="Number of parallel ingestions"
    ),
    provider: str | None = typer.Option(
        None,
        "--provider",
        "-p",
        help=(
            "Deprecated embedding provider hint (accepted for backward "
            "compatibility; ignored). Embeddings use the fleet oneiric "
            "embedding configuration."
        ),
    ),
    baseline_mean: float | None = typer.Option(
        None,
        "--baseline-mean",
        help=(
            "Mean quality score the corpus is expected to average. "
            "With it, the batch reports whether the quality it "
            "ingested has drifted from that baseline."
        ),
    ),
    baseline_variance: float | None = typer.Option(
        None,
        "--baseline-variance",
        help=(
            "Variance the corpus is expected to have. With a baseline "
            "mean, a variance above 1.5x this is reported as drift."
        ),
    ),
    fetcher: str = typer.Option(
        "crow",
        "--fetcher",
        help="Web fetch backend: crow (Crow web_extract, default) or web_reader",
    ),
    crow_url: str = typer.Option(
        "http://localhost:8693/mcp",
        "--crow-url",
        help="Crow MCP server URL (used when --fetcher crow)",
    ),
):
    """Ingest multiple URLs from a file.

    Reads URLs from a text file (one per line) and processes them
    in parallel for faster ingestion.

    Embedding backend selection is automatic: the fleet embedding
    configuration selects the oneiric embedding client.

    Every ingested document is scored, and the summary reports the
    distribution of those scores. Pass --baseline-mean to have the
    batch say whether that distribution has drifted.

    Example:
        $ mahavishnu ingest batch urls.txt
        $ mahavishnu ingest batch blogs.txt --parallel 10
        $ mahavishnu ingest batch urls.txt --baseline-mean 0.7
    """
    # Validate file exists
    path = Path(input_file)
    if not path.exists():
        typer.secho(f"❌ File not found: {input_file}", fg=typer.colors.RED)
        raise typer.Exit(code=1)

    # Read URLs
    urls = [
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    if not urls:
        typer.secho(f"❌ No URLs found in: {input_file}", fg=typer.colors.RED)
        raise typer.Exit(code=1)

    typer.secho(f"📋 Found {len(urls)} URLs to ingest", fg=typer.colors.BLUE)

    async def _ingest():
        ingester = create_content_ingester(
            turboquant_bits=_DEFAULT_TURBOQUANT_BITS,
            embedding_provider=_resolve_provider(provider),
            fetcher=_resolve_fetcher(fetcher),
            crow_url=crow_url,
        )

        async with ingester:
            # Process in batches
            results = []
            for i in range(0, len(urls), parallel):
                batch = urls[i : i + parallel]
                typer.secho(
                    f"Processing batch {i // parallel + 1} ({len(batch)} URLs)...",
                    fg=typer.colors.BLUE,
                )
                batch_results = await ingester.batch_ingest_urls(batch)
                results.extend(batch_results)

            drift = ingester.get_quality_drift(
                baseline_mean=baseline_mean,
                baseline_variance=baseline_variance,
            )
            return results, drift

    results, drift = run_sync(_ingest())

    # Report summary
    success_count = sum(1 for r in results if r["success"])
    fail_count = len(results) - success_count

    typer.secho("\n📊 Batch ingestion complete:", fg=typer.colors.BLUE)
    typer.secho(f"   Total: {len(results)}", fg=typer.colors.BLUE)
    typer.secho(f"   Success: {success_count}", fg=typer.colors.GREEN)
    typer.secho(
        f"   Failed: {fail_count}",
        fg=typer.colors.RED if fail_count > 0 else typer.colors.GREEN,
    )

    # Report the quality distribution of what was ingested.
    _print_quality_drift(drift)

    # Show failed items
    if fail_count > 0:
        typer.secho("\n❌ Failed URLs:", fg=typer.colors.RED)
        for result in results:
            if not result["success"]:
                typer.secho(
                    f"   - {result['source']}: {result['error']}", fg=typer.colors.RED
                )

    raise typer.Exit(code=0 if fail_count == 0 else 1)


@ingestion_app.command("stats")
def ingestion_stats(
    provider: str | None = typer.Option(
        None,
        "--provider",
        "-p",
        help=(
            "Deprecated embedding provider hint (accepted for backward "
            "compatibility; ignored). Embeddings use the fleet oneiric "
            "embedding configuration."
        ),
    ),
) -> None:
    """Show content ingestion system status.

    Displays:
    - Active embedding backend (selected by oneiric's probe chain)
    - Output directory
    - Chunk configuration
    - System status

    Embedding backend selection is automatic: the fleet embedding
    configuration selects the oneiric embedding client.

    Example:
        $ mahavishnu ingest stats
    """

    async def _stats():
        ingester = create_content_ingester(
            turboquant_bits=_DEFAULT_TURBOQUANT_BITS,
        )

        await ingester.initialize()

        # Get stats directly from ingester config
        return {
            "output_dir": str(ingester._output_dir),
            "chunk_size": ingester._chunk_size,
            "chunk_overlap": ingester._chunk_overlap,
            "embedding_provider": "auto (oneiric embedding client)",
        }

    stats = run_sync(_stats())

    typer.secho("📊 Content Ingestion Status:", fg=typer.colors.BLUE)
    typer.secho(f"   Output directory: {stats['output_dir']}", fg=typer.colors.BLUE)
    typer.secho(f"   Chunk size: {stats['chunk_size']}", fg=typer.colors.BLUE)
    typer.secho(f"   Chunk overlap: {stats['chunk_overlap']}", fg=typer.colors.BLUE)
    typer.secho(
        f"   Embedding provider: {stats['embedding_provider']}", fg=typer.colors.BLUE
    )

    # Check output directory exists
    output_path = Path(stats["output_dir"])
    if output_path.exists():
        file_count = len(list(output_path.glob("*")))
        typer.secho(f"   Ingested files: {file_count}", fg=typer.colors.GREEN)
    else:
        typer.secho("   Output directory: does not exist", fg=typer.colors.YELLOW)


def add_ingestion_commands() -> None:
    """Add content ingestion commands to main CLI.

    Call this from main cli.py to register ingestion commands.
    """
    # Import main app
    from .._main_cli import app

    # Add ingestion app as sub-command
    app.add_typer(ingestion_app, name="ingest")
