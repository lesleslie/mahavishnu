"""Guard against in-code model ids and provider base URLs."""

from __future__ import annotations

import ast
import os
from pathlib import Path
import re

REPO_ROOT = Path(__file__).resolve().parents[2]
FLEET_ROOT = REPO_ROOT.parent

REPOS = (
    "mahavishnu",
    "oneiric",
    "session-buddy",
    "crackerjack",
    "akosha",
    "mcp-common",
)

ALLOWED = {
    # The catalogue and settings schema are the one place a model or URL lives.
    "oneiric/routing/catalogue.py",
    "oneiric/adapters/llm/config.py",
    "oneiric/observability/embedding_contract.py",
    "oneiric/observability/embedding_settings.py",
    "oneiric/routing/chain.py",
    "mahavishnu/core/model_routing.py",
    "mahavishnu/core/config.py",
    "config/clients/python-otlp-client.py",
    # Legacy provider/settings/embedding-contract surfaces outside this sweep.
    "session_buddy/settings.py",
    "session_buddy/memory/entity_extractor.py",
    "session_buddy/reflection/embeddings.py",
    "session_buddy/health_checks.py",
    "crackerjack/services/ai/dimensions.py",
    "akosha/processing/embedding_dim.py",
}

ALLOWED_PREFIXES = (
    # Provider adapters keep protocol-specific compatibility tables.
    "oneiric/adapters/llm/",
    "oneiric/adapters/embedding/",
    "session_buddy/llm/providers/",
)

SKIP_PARTS = {
    "tests",
    "docs",
    "examples",
    "scripts",
    "build",
    "dist",
    ".crackerjack",
    ".claude",
    ".pax",
    ".venv",
    ".pydantic-ai-harness",
}

MODEL_LITERAL = re.compile(
    r"^(?:MiniMax-|MiniMax\.|DeepSeek-|gpt-|claude-(?:\d|sonnet|opus|haiku|fable|mythos)|"
    r"qwen[\d.-]|text-embedding-)"
)
PROVIDER_URL = re.compile(
    r"https?://(?:api\.minimax\.io|api\.openai\.com|api\.z\.ai|api\.anthropic\.com|"
    r"dashscope\.aliyuncs\.com|localhost:8081|127\.0\.0\.1:8081)"
)


def _repo_roots() -> list[tuple[str, Path]]:
    roots: list[tuple[str, Path]] = []
    if all((FLEET_ROOT / repo).is_dir() for repo in ("oneiric", "session-buddy")):
        roots = [
            (repo, FLEET_ROOT / repo) for repo in REPOS if (FLEET_ROOT / repo).is_dir()
        ]
    else:
        roots = [(REPO_ROOT.name, REPO_ROOT)]
    return roots


def _docstring_constant_ids(tree: ast.AST) -> set[int]:
    ids: set[int] = set()
    for node in ast.walk(tree):
        if not isinstance(
            node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
        ):
            continue
        if (
            node.body
            and isinstance(node.body[0], ast.Expr)
            and isinstance(node.body[0].value, ast.Constant)
            and isinstance(node.body[0].value.value, str)
        ):
            ids.add(id(node.body[0].value))
    return ids


def test_no_in_code_model_literals() -> None:
    """A production module may not hard-code a model id or a provider URL.

    The operator's promise is that a model is changed in one YAML file.
    A literal in Python breaks that promise silently: the YAML is edited,
    the literal keeps winning, and nothing reports the disagreement.
    """
    violations: list[str] = []
    for _repo, root in _repo_roots():
        for directory, dirs, files in os.walk(root):
            dirs[:] = [
                name
                for name in dirs
                if name not in SKIP_PARTS and not name.startswith(".")
            ]
            for filename in files:
                if not filename.endswith(".py"):
                    continue
                path = Path(directory) / filename
                rel = path.relative_to(root).as_posix()
                if rel in ALLOWED or rel.startswith(ALLOWED_PREFIXES):
                    continue
                try:
                    tree = ast.parse(path.read_text(encoding="utf-8", errors="ignore"))
                except SyntaxError:
                    continue
                docstrings = _docstring_constant_ids(tree)
                for node in ast.walk(tree):
                    if (
                        isinstance(node, ast.Constant)
                        and isinstance(node.value, str)
                        and id(node) not in docstrings
                        and (
                            MODEL_LITERAL.search(node.value)
                            or PROVIDER_URL.search(node.value)
                        )
                    ):
                        violations.append(f"{rel}:{node.lineno}: {node.value[:100]}")

    assert not violations, "In-code model/provider literals found:\n" + "\n".join(
        sorted(violations)
    )
