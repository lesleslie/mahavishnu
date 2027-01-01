"""Guard test: Pax/Penny plugins and the launcher configure no logging.

Rule 6 of ``docs/decisions/2026-12-30-bodai-logging-contract.md``: a plugin or
launcher configures no logging, imports no structlog, writes no bare ``print``
or ``sys.stderr``, and logs through stdlib ``logging.getLogger(__name__)`` at
DEBUG. Pax owns the sink (``runtime_log`` -> ``pax.log``), so a plugin that
installs a handler, raises a level or flips ``propagate`` would defeat Pax's
own stderr suppression.

The checker is a plain function over source text, so the ``tmp_path`` cases
exercise exactly the code the real scan runs; no real plugin is edited to prove
the guard fails.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

_PAX_DIR = Path(__file__).resolve().parents[3] / ".pax" / "home-assets" / "pax"
_PLUGINS_DIR = _PAX_DIR / "plugins"
_LAUNCHER = _PAX_DIR / "penny-pax-launch.py"

# The plugin modules that log today (plan section 4.4).
_LOGGING_PLUGINS = (
    "continuity_knowledge.py",
    "continuity_lifecycle.py",
    "iterm2.py",
    "kit_inbox.py",
    "penny.py",
)

# A call ending in one of these names configures logging whatever the receiver
# is: ``logging.basicConfig()``, ``logging.config.dictConfig()``,
# ``logger.addHandler(...)``, ``logger.setLevel(...)``.
_CONFIGURING_CALLS = frozenset(
    {
        "addHandler",
        "basicConfig",
        "dictConfig",
        "setLevel",
    }
)

# (id, module source, text the reported violation must contain)
_FORBIDDEN_CASES = (
    ("basic_config", "import logging\n\nlogging.basicConfig()\n", "basicConfig"),
    (
        "dict_config",
        "import logging.config\n\nlogging.config.dictConfig({})\n",
        "dictConfig",
    ),
    (
        "add_handler",
        (
            "import logging\n\n"
            "logger = logging.getLogger(__name__)\n"
            "logger.addHandler(logging.NullHandler())\n"
        ),
        "addHandler",
    ),
    (
        "set_level",
        (
            "import logging\n\n"
            "logger = logging.getLogger(__name__)\n"
            "logger.setLevel(logging.DEBUG)\n"
        ),
        "setLevel",
    ),
    (
        "structlog_configure",
        "import structlog\n\nstructlog.configure(processors=[])\n",
        "structlog.configure",
    ),
    (
        "propagate",
        (
            "import logging\n\n"
            "logger = logging.getLogger(__name__)\n"
            "logger.propagate = False\n"
        ),
        "propagate",
    ),
    ("structlog_import", "import structlog\n", "structlog import"),
    (
        "structlog_from_import",
        "from structlog import get_logger\n",
        "structlog import",
    ),
    ("bare_print", "print('hello')\n", "bare print"),
    ("sys_stderr", "import sys\n\nsys.stderr.write('boom')\n", "sys.stderr"),
)


def _callee_name(func: ast.expr) -> str | None:
    """Final name of a callee: ``a.b.c()`` -> ``c``, ``c()`` -> ``c``."""
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def _root_name(node: ast.expr) -> str | None:
    """Root name of an attribute chain: ``structlog.stdlib`` -> ``structlog``."""
    while isinstance(node, ast.Attribute):
        node = node.value
    return node.id if isinstance(node, ast.Name) else None


def _assign_targets(node: ast.Assign | ast.AnnAssign) -> list[ast.expr]:
    if isinstance(node, ast.AnnAssign):
        return [node.target]
    return list(node.targets)


def find_logging_violations(source: str, *, filename: str = "<module>") -> list[str]:
    """Return one ``file:line: rule`` message per logging violation in source.

    Flagged: calls resolving to ``basicConfig`` / ``dictConfig`` / ``addHandler``
    / ``setLevel``; ``configure`` on a ``structlog`` receiver chain; assignments
    to a ``propagate`` attribute; ``structlog`` imports; a bare ``print(...)``
    call; an attribute read of ``sys.stderr``.

    Not flagged: ``logging.getLogger(...)``, ``logger.debug(...)`` and other
    attribute calls such as ``console.print(...)``.
    """
    tree = ast.parse(source, filename=filename)
    violations: list[str] = []

    def report(node: ast.expr | ast.stmt, rule: str) -> None:
        violations.append(f"{filename}:{node.lineno}: {rule}")

    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = _callee_name(node.func)
            if name in _CONFIGURING_CALLS:
                report(node, f"{name}() configures logging")
            elif name == "configure" and _root_name(node.func) == "structlog":
                report(node, "structlog.configure() configures logging")
            elif isinstance(node.func, ast.Name) and node.func.id == "print":
                report(node, "bare print() bypasses the Pax console")
        elif isinstance(node, ast.Assign | ast.AnnAssign):
            for target in _assign_targets(node):
                for sub in ast.walk(target):
                    if isinstance(sub, ast.Attribute) and sub.attr == "propagate":
                        report(node, "assignment to .propagate changes a logger")
        elif isinstance(node, ast.Import):
            if any(alias.name == "structlog" for alias in node.names):
                report(node, "structlog import")
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module == "structlog" or module.startswith("structlog."):
                report(node, "structlog import")
        elif isinstance(node, ast.Attribute):
            is_sys_stderr = (
                node.attr == "stderr"
                and isinstance(node.value, ast.Name)
                and node.value.id == "sys"
            )
            if is_sys_stderr:
                report(node, "sys.stderr write")
    return violations


def scan_path(path: Path) -> list[str]:
    """Run :func:`find_logging_violations` over one module on disk."""
    source = path.read_text(encoding="utf-8")
    return find_logging_violations(source, filename=str(path))


def _scanned_modules() -> list[Path]:
    return [*sorted(_PLUGINS_DIR.glob("*.py")), _LAUNCHER]


def _imports_logging(tree: ast.Module) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            if any(alias.name == "logging" for alias in node.names):
                return True
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module == "logging" or module.startswith("logging."):
                return True
    return False


def _takes_module_logger(tree: ast.Module) -> bool:
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if not isinstance(func, ast.Attribute) or func.attr != "getLogger":
            continue
        if _root_name(func) != "logging":
            continue
        if [arg.id for arg in node.args if isinstance(arg, ast.Name)] == ["__name__"]:
            return True
    return False


def test_scan_covers_every_plugin_module_and_the_launcher() -> None:
    """The clean-tree assertion below is not vacuous: the files really exist."""
    assert _PLUGINS_DIR.is_dir()
    assert _LAUNCHER.is_file()

    plugin_names = {path.name for path in _PLUGINS_DIR.glob("*.py")}
    scanned = {path.name for path in _scanned_modules()}

    assert set(_LOGGING_PLUGINS) <= plugin_names
    assert scanned == plugin_names | {_LAUNCHER.name}


def test_plugins_and_launcher_configure_no_logging() -> None:
    violations = [
        violation for path in _scanned_modules() for violation in scan_path(path)
    ]

    assert violations == [], "Pax plugins must not configure logging"


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param(source, expected, id=case)
        for case, source, expected in _FORBIDDEN_CASES
    ],
)
def test_guard_rejects_forbidden_constructs(
    tmp_path: Path, source: str, expected: str
) -> None:
    """A synthetic module in tmp_path proves each rule fails when it should."""
    module = tmp_path / "synthetic_plugin.py"
    module.write_text(source, encoding="utf-8")

    violations = scan_path(module)

    assert violations, f"guard missed {expected}"
    assert any(expected in violation for violation in violations)
    assert all(violation.startswith(f"{module}:") for violation in violations)


def test_guard_allows_module_logger_and_console_output(tmp_path: Path) -> None:
    module = tmp_path / "allowed_plugin.py"
    module.write_text(
        "import logging\n"
        "\n"
        "logger = logging.getLogger(__name__)\n"
        "\n"
        "\n"
        "def render(console: object) -> None:\n"
        "    logger.debug('quiet')\n"
        "    console.print('panel row')\n"
        "\n"
        "\n"
        "def print(*args: object, **kwargs: object) -> None:\n"
        "    return None\n",
        encoding="utf-8",
    )

    assert scan_path(module) == []


def test_plugins_that_log_take_a_module_logger() -> None:
    logging_modules = []
    for path in _scanned_modules():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        if not _imports_logging(tree):
            continue
        logging_modules.append(path.name)
        assert _takes_module_logger(tree), (
            f"{path.name} imports logging without logging.getLogger(__name__)"
        )

    assert set(_LOGGING_PLUGINS) <= set(logging_modules)
