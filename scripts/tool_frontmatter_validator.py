#!/usr/bin/env python3
"""
Tool Frontmatter Validator

Validates tool frontmatter against the schema defined in docs/tool-frontmatter-schema.md

With no command (or with a path instead of a command) it checks the agent
estate's frontmatter for the forms a reader without a YAML library cannot
read — a block scalar, or a value that continues on the next line — and
exits non-zero if any file fails. See
docs/decisions/frontmatter-tool-restriction-convention.md.

PyYAML is imported only where it is needed. This module is imported by
``scripts/agent_metadata_audit.py``, and the audit must not inherit a hard
YAML dependency or an exit path it did not have; reading frontmatter the
way the harness reads it needs no YAML at all.

Usage:
    uv run scripts/tool_frontmatter_validator.py [path]
    uv run scripts/tool_frontmatter_validator.py validate-all
    uv run scripts/tool_frontmatter_validator.py validate <tool-file>
    uv run scripts/tool_frontmatter_validator.py fix-ids
    uv run scripts/tool_frontmatter_validator.py report-stale
    uv run scripts/tool_frontmatter_validator.py add-categories
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, UTC
from pathlib import Path
import re
import sys
import time


def _load_yaml():
    """Import PyYAML on demand, exiting with a clear message if it is absent.

    PyYAML is a declared dependency of this repository, but this module is
    imported by ``scripts/agent_metadata_audit.py``, and the audit must not
    inherit a hard YAML dependency or an exit path it did not have. The
    import is therefore deferred to the callers that actually parse YAML.
    """
    try:
        import yaml
    except ImportError:  # pragma: no cover - PyYAML is a declared dependency
        print("Error: PyYAML not installed. Install with: pip install pyyaml")
        raise SystemExit(1) from None
    return yaml


#: The directories the agent estate lives in. This list is the one place
#: the estate is written down: ``scripts/agent_metadata_audit.py`` imports
#: it from here, so the two scans read one list rather than two copies of
#: it, and both read it at call time.
AGENT_DIRS = [
    Path(__file__).resolve().parent.parent / ".agents" / "agents",
    Path(__file__).resolve().parent.parent / ".pax" / "home-assets" / "agents",
    Path(__file__).resolve().parent.parent / ".claude" / "agents",
    Path(__file__).resolve().parent.parent / "mahavishnu" / "mcp" / "agents",
]


# ---------------------------------------------------------------------------
# The reader that has no YAML library
# ---------------------------------------------------------------------------
#
# The Pax harness reads Markdown agent definitions with a small,
# dependency-free reader: ``_parse_frontmatter`` in
# ``pydantic_ai_harness/sub_agents/_disk.py`` partitions each line on its
# first colon and keeps the remainder as the scalar. ``pyyaml`` is not a
# runtime dependency of the harness, so a folded block (``description: >-``)
# reaches that reader as the two characters ``>-`` — and the description is
# the field an agent is routed by.
#
# The helpers below are the rules that reader imposes, expressed so this
# repository can check its own estate against them. They live here because
# this script is the validator's home; ``scripts/agent_metadata_audit.py``
# imports the same rules so the form cannot come back through either door.


#: A block scalar header: a key whose value is a folded (``>``) or literal
#: (``|``) block, with the optional chomping and indentation indicators
#: YAML allows after it.
BLOCK_SCALAR_HEADER = re.compile(
    r"^(?P<key>[A-Za-z0-9_.\-]+):\s*(?P<indicator>[|>][0-9+\-]*)\s*$"
)

#: A top-level ``key: value`` line.
FRONTMATTER_KEY_LINE = re.compile(r"^(?P<key>[A-Za-z0-9_.\-]+):\s*(?P<value>.*)$")


def strip_one_layer_of_quotes(value: str) -> str:
    """Drop a single layer of matching single or double quotes from a scalar.

    Mirrors ``_strip_quotes`` in ``pydantic_ai_harness/sub_agents/_disk.py``:
    the reader strips the quotes but does not process escapes, so a quoted
    value must carry none.
    """
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
        return value[1:-1]
    return value


# req: REQ-PAXADOPT-001
def read_frontmatter_without_yaml(lines: Sequence[str]) -> dict[str, str | list[str]]:
    """Read frontmatter the way a reader with no YAML library reads it.

    Mirrors ``_parse_frontmatter`` in
    ``pydantic_ai_harness/sub_agents/_disk.py``: each line is partitioned on
    its first colon and the remainder is kept as the scalar, a key with an
    empty value collects the ``- item`` lines that follow it, and one layer
    of matching quotes is stripped.
    """
    result: dict[str, str | list[str]] = {}
    current_list_key: str | None = None
    for raw in lines:
        if not raw.strip():
            continue
        stripped = raw.lstrip()
        if current_list_key is not None and stripped.startswith("- "):
            item = stripped[2:].strip()
            existing = result[current_list_key]
            if isinstance(existing, list) and item:
                existing.append(item)
            continue
        if ":" not in raw:
            current_list_key = None
            continue
        key, _, value = raw.partition(":")
        key = key.strip()
        value = value.strip()
        if value:
            result[key] = strip_one_layer_of_quotes(value)
            current_list_key = None
        else:
            result[key] = []
            current_list_key = key
    return result


def find_block_scalar_values(frontmatter_text: str) -> list[tuple[str, str]]:
    """Return ``(key, indicator)`` for every block scalar in the frontmatter.

    A folded (``>``) or literal (``|``) block is valid YAML, but a reader
    without a YAML library cannot read it: it keeps the indicator as the
    value and drops the block. Only top-level keys are considered, and a
    block's own continuation lines are skipped so a line inside a block is
    not mistaken for a second key.
    """
    findings: list[tuple[str, str]] = []
    in_block = False
    block_indent = 0
    for raw in frontmatter_text.splitlines():
        indent = len(raw) - len(raw.lstrip())
        if in_block:
            if not raw.strip() or indent > block_indent:
                continue
            in_block = False
        match = BLOCK_SCALAR_HEADER.match(raw)
        if match:
            findings.append((match.group("key"), match.group("indicator")))
            in_block = True
            block_indent = indent
    return findings


def find_continued_values(frontmatter_text: str) -> list[tuple[str, str]]:
    """Return ``(key, reason)`` for every value that continues on a later line.

    A reader without a YAML library keeps only the first line of a value. A
    continuation is either a nested mapping under a key with an empty value,
    or a plain scalar that runs over more than one line.
    """
    findings: list[tuple[str, str]] = []
    reported: set[str] = set()
    current_key: str | None = None
    current_is_list = False
    for raw in frontmatter_text.splitlines():
        if not raw.strip():
            continue
        indent = len(raw) - len(raw.lstrip())
        stripped = raw.lstrip()
        if indent > 0:
            if stripped.startswith("- ") and current_is_list:
                continue
            if current_key is not None and current_key not in reported:
                findings.append((current_key, "value continues on the next line"))
                reported.add(current_key)
            continue
        match = FRONTMATTER_KEY_LINE.match(raw)
        if not match:
            current_key = None
            current_is_list = False
            continue
        current_key = match.group("key")
        current_is_list = not match.group("value").strip()
    return findings


def generate_id() -> str:
    """Generate a UUID7 identifier (Python 3.14 stdlib, RFC 9562 sec 5.7).

    Replaces the pre-2026-10-11 ``generate_ulid()`` shim. The output is
    a 32-char lowercase hex UUID7 per RFC 9562 sec 5.7, with a
    version-7 nibble at position 12 (after the 8-4-4-4 split) — see
    :data:`UUID7_PATTERN`.
    """
    from uuid import uuid7

    return uuid7().hex


# Backwards-compat alias for any callers still referencing the old
# generator name. Will be removed once the rest of the toolchain stops
# referring to it. Per feedback-no-backwards-compat-pre-1.0.md we


@dataclass
class ValidationIssue:
    """Represents a validation issue"""

    severity: str  # critical, warning, info
    field: str
    message: str
    suggestion: str | None = None


@dataclass
class ValidationResult:
    """Results of validating a single tool"""

    file_path: Path
    valid: bool
    issues: list[ValidationIssue]
    frontmatter: dict


class ToolFrontmatterValidator:
    """Validates tool frontmatter against the schema"""

    REQUIRED_FIELDS = ["title", "owner", "last_reviewed", "status", "id", "category"]

    VALID_STATUS_VALUES = ["active", "deprecated", "experimental", "archived"]

    VALID_RISK_VALUES = ["low", "medium", "high", "critical"]

    VALID_OWNERS = [
        "Developer Enablement Guild",
        "Delivery Operations",
        "Platform Reliability Guild",
        "Operations Enablement Guild",
        "Quality Engineering Guild",
        "Automation Guild",
        "Security Guild",
        "Platform Engineering Guild",
        # Added 2026-09-06 after audit surfaced 4 tools with reasonable but
        # off-list owners. Each maps to the natural owner for the tool's
        # domain: Compliance for privacy-impact-assessment, Customer
        # Experience for support-readiness, Observability for distributed
        # tracing setup, Backend Guild for message-queue integration.
        "Compliance Office",
        "Customer Experience",
        "Observability Guild",
        "Backend Guild",
    ]

    VALID_PLATFORMS = ["macOS", "Linux", "Windows", "Docker", "Web"]

    VALID_CATEGORIES = [
        "development",
        "deployment",
        "monitoring",
        "workflow",
        "automation",
        "maintenance",
    ]

    #: Maps a containing directory name to a category from VALID_CATEGORIES.
    #: The category vocabulary is a flat set, so a nested path resolves to
    #: its nearest listed ancestor rather than a compound "workflows/deployment"
    #: that no category would accept. Directories with no entry fall back to
    #: "workflow".
    CATEGORY_BY_DIRECTORY = {
        "automation": "automation",
        "development": "development",
        "deployment": "deployment",
        "maintenance": "maintenance",
        "monitoring": "monitoring",
        "feature": "workflow",
        "workflow": "workflow",
        "workflows": "workflow",
    }

    UUID7_PATTERN = re.compile(r"^[0-9a-f]{32}$")
    DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")

    def _is_uuid7(self, value: str) -> bool:
        """Return True iff ``value`` parses as a stdlib UUID7 hex string.

        UUID7 layout: 32 lowercase hex chars, version nibble ``7`` at
        positions 12-13 (after the 8-4-4-4 grouping), variant nibble
        ``8``/``9``/``a``/``b`` at positions 16-17.
        """
        import uuid

        if not self.UUID7_PATTERN.match(value):
            return False
        try:
            return uuid.UUID(value).version == 7
        except ValueError:
            return False

    def __init__(self, tools_dir: Path):
        self.tools_dir = tools_dir

    # Frontmatter delimiter: a line of 3+ dashes OR underscores.
    # Matches both the YAML spec (``---``) and the repo's house style
    # of 70 underscores used in ``.claude/commands/tools/**/*.md``.
    #
    # The backreference ``\1`` ensures the closer is the same length
    # as the opener — a 70-underscore opener cannot be closed with
    # ``---`` or vice versa.
    #
    # Anchored with ``\A`` and ``\Z`` (not ``^`` / ``$``) because ``$``
    # in Python's ``re`` matches *before* a final newline, which would
    # let a file with a trailing newline slip through the body capture
    # with an extra ``\n`` in the wrong place. ``\Z`` matches strictly
    # at the end of the string.
    FRONTMATTER_DELIMITER = re.compile(
        r"\A([-_]{3,})\n(.*?)\n\1\n(.*)\Z",
        re.DOTALL,
    )

    # Repo house style: YAML block at top of file (no leading delimiter),
    # followed by one or more blank lines, then 70+ underscores as the
    # separator, then the markdown body. The YAML capture ends on a
    # non-whitespace character (``[^\s]``) so we stop *after* the last
    # key/value line; ``\n+`` (not fixed ``\n\n``) tolerates 1+ blank
    # lines on either side of the separator. The trailing ``(.*)\Z`` is
    # greedy, which causes the regex engine to back-track to the LAST
    # ``\n+_{70,}\n+`` in the file — the canonical separator location.
    FRONTMATTER_HOUSE_STYLE = re.compile(
        r"\A(.+?[^\s])\n+_{70,}\n+(.*)\Z",
        re.DOTALL,
    )

    def parse_frontmatter(self, file_path: Path) -> tuple[dict | None, str]:
        """Parse YAML frontmatter from a markdown file.

        Accepts three layouts:
          1. YAML spec — ``---`` opener, YAML, ``---`` closer, body.
          2. Agent-style — 70-underscore opener, YAML, 70-underscore
             closer, body (the ``FRONTMATTER_DELIMITER`` paired form).
          3. Repo house style — YAML at top of file (no opener), blank
             line, 70-underscore separator, blank line, body.

        A markdown file with no recognised frontmatter returns
        ``(None, content)``. The two regexes are tried in order; the
        paired-delimiter form is preferred because its semantics are
        more constrained.
        """
        content = file_path.read_text()

        match = self.FRONTMATTER_DELIMITER.match(content)
        if not match:
            match = self.FRONTMATTER_HOUSE_STYLE.match(content)
        if not match:
            return None, content

        # Paired-delimiter has 3 groups (opener, YAML, body);
        # house-style has 2 groups (YAML, body).
        if match.lastindex == 3:
            frontmatter_text = match.group(2)
            body = match.group(3)
        else:
            frontmatter_text = match.group(1)
            body = match.group(2)

        yaml = _load_yaml()
        try:
            frontmatter = yaml.safe_load(frontmatter_text)
            return frontmatter, body
        except yaml.YAMLError as e:
            print(f"YAML parse error in {file_path}: {e}")
            return None, body

    def validate_required_fields(
        self, frontmatter: dict, issues: list[ValidationIssue]
    ):
        """Validate all required fields are present"""
        for field in self.REQUIRED_FIELDS:
            if field not in frontmatter or frontmatter[field] is None:
                issues.append(
                    ValidationIssue(
                        severity="critical",
                        field=field,
                        message=f"Missing required field: {field}",
                        suggestion=f"Add '{field}:' to frontmatter",
                    )
                )

    def validate_id(self, frontmatter: dict, issues: list[ValidationIssue]):
        """Validate ID field format (UUID7 hex)"""
        if "id" not in frontmatter:
            return

        id_value = str(frontmatter["id"])
        if not self._is_uuid7(id_value):
            issues.append(
                ValidationIssue(
                    severity="critical",
                    field="id",
                    message=f"Invalid ID format: {id_value}",
                    suggestion="ID must be 32 lowercase hex characters (UUID7) with version=7",
                )
            )

    def validate_date(self, frontmatter: dict, issues: list[ValidationIssue]):
        """Validate last_reviewed date format and staleness"""
        if "last_reviewed" not in frontmatter:
            return

        date_value = str(frontmatter["last_reviewed"])

        # Check format
        if not self.DATE_PATTERN.match(date_value):
            issues.append(
                ValidationIssue(
                    severity="critical",
                    field="last_reviewed",
                    message=f"Invalid date format: {date_value}",
                    suggestion="Use YYYY-MM-DD format (e.g., 2025-10-01)",
                )
            )
            return

        # Check staleness
        try:
            review_date = datetime.strptime(date_value, "%Y-%m-%d").replace(tzinfo=UTC)
            today = datetime.now(UTC)
            age_days = (today - review_date).days

            if age_days > 365:
                issues.append(
                    ValidationIssue(
                        severity="warning",
                        field="last_reviewed",
                        message=f"Tool not reviewed in {age_days} days (>1 year)",
                        suggestion="Consider archiving or updating this tool",
                    )
                )
            elif age_days > 180:
                issues.append(
                    ValidationIssue(
                        severity="info",
                        field="last_reviewed",
                        message=f"Tool not reviewed in {age_days} days (>6 months)",
                        suggestion="Review and update last_reviewed date",
                    )
                )
        except ValueError:
            issues.append(
                ValidationIssue(
                    severity="critical",
                    field="last_reviewed",
                    message=f"Invalid date value: {date_value}",
                    suggestion="Ensure date is valid (e.g., not 2025-02-30)",
                )
            )

    def validate_status(self, frontmatter: dict, issues: list[ValidationIssue]):
        """Validate status field"""
        if "status" not in frontmatter:
            return

        status = frontmatter["status"]
        if status not in self.VALID_STATUS_VALUES:
            issues.append(
                ValidationIssue(
                    severity="critical",
                    field="status",
                    message=f"Invalid status: {status}",
                    suggestion=f"Must be one of: {', '.join(self.VALID_STATUS_VALUES)}",
                )
            )

    def validate_owner(self, frontmatter: dict, issues: list[ValidationIssue]):
        """Validate owner field"""
        if "owner" not in frontmatter:
            return

        owner = frontmatter["owner"]
        if owner not in self.VALID_OWNERS:
            issues.append(
                ValidationIssue(
                    severity="warning",
                    field="owner",
                    message=f"Non-standard owner: {owner}",
                    suggestion=f"Consider using: {', '.join(self.VALID_OWNERS)}",
                )
            )

    def validate_risk(self, frontmatter: dict, issues: list[ValidationIssue]):
        """Validate risk field if present"""
        if "risk" not in frontmatter:
            return

        risk = frontmatter["risk"]
        if risk not in self.VALID_RISK_VALUES:
            issues.append(
                ValidationIssue(
                    severity="warning",
                    field="risk",
                    message=f"Invalid risk level: {risk}",
                    suggestion=f"Must be one of: {', '.join(self.VALID_RISK_VALUES)}",
                )
            )

    def validate_category(self, frontmatter: dict, issues: list[ValidationIssue]):
        """Validate category field"""
        if "category" not in frontmatter:
            return

        category = frontmatter["category"]
        primary = category.split("/")[0] if "/" in category else category

        if primary not in self.VALID_CATEGORIES:
            issues.append(
                ValidationIssue(
                    severity="warning",
                    field="category",
                    message=f"Non-standard category: {category}",
                    suggestion=f"Primary should be: {', '.join(self.VALID_CATEGORIES)}",
                )
            )

    def validate_platforms(self, frontmatter: dict, issues: list[ValidationIssue]):
        """Validate supported_platforms field if present"""
        if "supported_platforms" not in frontmatter:
            return

        platforms = frontmatter["supported_platforms"]
        if not isinstance(platforms, list):
            issues.append(
                ValidationIssue(
                    severity="warning",
                    field="supported_platforms",
                    message="supported_platforms should be a list",
                    suggestion="Use YAML list format: - macOS\\n  - Linux",
                )
            )
            return

        for platform in platforms:
            if platform not in self.VALID_PLATFORMS:
                issues.append(
                    ValidationIssue(
                        severity="info",
                        field="supported_platforms",
                        message=f"Non-standard platform: {platform}",
                        suggestion=f"Typically: {', '.join(self.VALID_PLATFORMS)}",
                    )
                )

    def validate_deprecated(
        self, frontmatter: dict, body: str, issues: list[ValidationIssue]
    ):
        """Validate deprecated tools have migration guides"""
        if frontmatter.get("status") != "deprecated":
            return

        if "migration" not in body.lower() and "deprecated" not in body.lower():
            issues.append(
                ValidationIssue(
                    severity="warning",
                    field="status",
                    message="Deprecated tool missing migration guide",
                    suggestion="Add migration path to replacement tool in body",
                )
            )

    def validate_required_scripts(
        self,
        frontmatter: dict,
        file_path: Path,
        issues: list[ValidationIssue],
    ) -> None:
        """Enforce the ``required_scripts:`` policy.

        Per ``docs/decisions/removed-scripts.md``:
        "A ``required_scripts:`` entry pointing at a non-existent file
        is a bug, not a TODO." This method materialises the policy by
        resolving each entry relative to the project root and asserting
        the file actually exists. ``required_scripts: []`` (or the key
        being absent) is acceptable and means "no required scripts";
        only non-empty lists pointing at uncommitted scripts are
        forbidden.
        """
        required = frontmatter.get("required_scripts")
        if not required:
            return
        if not isinstance(required, list):
            issues.append(
                ValidationIssue(
                    severity="critical",
                    field="required_scripts",
                    message=(
                        f"required_scripts must be a list, got {type(required).__name__}"
                    ),
                    suggestion="Use YAML list format: - scripts/foo.py",
                )
            )
            return

        # Resolve entries relative to the project root. The tool command
        # lives at ``.claude/commands/<category>/<tool>.md``; the
        # convention is for ``required_scripts:`` to be a project-relative
        # path (e.g. ``scripts/test_matrix.py``) so it works the same
        # regardless of the caller's cwd.
        project_root = file_path
        # Walk up to ``.claude/commands/...`` -> project root is
        # ``.claude``'s parent. If the structure is unexpected, fall
        # back to the file's parent (best-effort).
        for ancestor in file_path.parents:
            if ancestor.name == ".claude":
                project_root = ancestor.parent
                break
        else:
            project_root = file_path.parent

        for entry in required:
            if not isinstance(entry, str):
                issues.append(
                    ValidationIssue(
                        severity="critical",
                        field="required_scripts",
                        message=(
                            f"required_scripts entries must be strings, got {type(entry).__name__}"
                        ),
                        suggestion="Quote each entry, e.g. - 'scripts/foo.py'",
                    )
                )
                continue
            # Strip surrounding whitespace from the entry but keep the
            # inner value verbatim — don't normalise ``~`` or env vars.
            target = (project_root / entry.strip()).resolve()
            if not target.is_file():
                issues.append(
                    ValidationIssue(
                        severity="critical",
                        field="required_scripts",
                        message=(
                            f"required_scripts entry points at non-existent file: {entry}"
                        ),
                        suggestion=(
                            "Either commit the script at this path or remove "
                            "the entry (per docs/decisions/removed-scripts.md)"
                        ),
                    )
                )

    def validate_tool(self, file_path: Path) -> ValidationResult:
        """Validate a single tool file"""
        frontmatter, body = self.parse_frontmatter(file_path)
        issues = []

        if frontmatter is None:
            issues.append(
                ValidationIssue(
                    severity="critical",
                    field="frontmatter",
                    message="No valid YAML frontmatter found",
                    suggestion="Add frontmatter block between --- delimiters",
                )
            )
            return ValidationResult(
                file_path=file_path, valid=False, issues=issues, frontmatter={}
            )

        # Run all validations
        self.validate_required_fields(frontmatter, issues)
        self.validate_id(frontmatter, issues)
        self.validate_date(frontmatter, issues)
        self.validate_status(frontmatter, issues)
        self.validate_owner(frontmatter, issues)
        self.validate_risk(frontmatter, issues)
        self.validate_category(frontmatter, issues)
        self.validate_platforms(frontmatter, issues)
        self.validate_deprecated(frontmatter, body, issues)
        self.validate_required_scripts(frontmatter, file_path, issues)

        # Check for critical issues
        has_critical = any(issue.severity == "critical" for issue in issues)

        return ValidationResult(
            file_path=file_path,
            valid=not has_critical,
            issues=issues,
            frontmatter=frontmatter,
        )

    def validate_all_tools(self) -> list[ValidationResult]:
        """Validate all tool files in the tools directory"""
        results = []

        # Find all .md files in tools directory
        for md_file in self.tools_dir.rglob("*.md"):
            if md_file.is_file():
                result = self.validate_tool(md_file)
                results.append(result)

        return results

    def report_results(self, results: list[ValidationResult]):
        """Print validation results"""
        print(f"\n{'=' * 80}")
        print("Tool Frontmatter Validation Report")
        print(f"{'=' * 80}\n")

        self._print_summary(results)
        self._report_critical_issues(results)
        self._report_warnings(results)

        print(f"\n{'=' * 80}")

    def _display_path(self, file_path: Path) -> str:
        """Return a human-friendly display path for ``file_path``.

        Prefers the path relative to ``self.tools_dir.parent`` (the
        ``commands/`` directory) so the bulk ``validate-all`` output
        stays compact. Falls back to the path relative to the current
        working directory for ad-hoc ``validate <file>`` invocations
        where the file is outside the configured tree, and finally to
        the absolute path as a last resort.

        Without this fallback, ``report_results`` raises ``ValueError``
        on any file that isn't under ``self.tools_dir.parent``.
        """
        try:
            return str(file_path.relative_to(self.tools_dir.parent))
        except ValueError:
            pass
        try:
            return str(file_path.relative_to(Path.cwd()))
        except ValueError:
            return str(file_path)

    def _print_summary(self, results: list[ValidationResult]) -> None:
        """Print summary statistics"""
        total = len(results)
        if total == 0:
            # Avoid ZeroDivisionError when no tools are found (e.g. in
            # repos that have not adopted the tool-command convention).
            print("Total Tools: 0")
            print("No tools found in the configured tools directory.\n")
            return
        valid = sum(1 for r in results if r.valid)
        critical_count = sum(
            1 for r in results for i in r.issues if i.severity == "critical"
        )
        warning_count = sum(
            1 for r in results for i in r.issues if i.severity == "warning"
        )
        info_count = sum(1 for r in results for i in r.issues if i.severity == "info")

        print(f"Total Tools: {total}")
        print(f"Valid: {valid} ({valid / total * 100:.1f}%)")
        print(f"Invalid: {total - valid} ({(total - valid) / total * 100:.1f}%)\n")
        print(
            f"Issues: {critical_count} critical, {warning_count} warnings, {info_count} info\n"
        )

    def _report_critical_issues(self, results: list[ValidationResult]) -> None:
        """Print critical issues for invalid tools"""
        invalid_results = [r for r in results if not r.valid]
        if not invalid_results:
            return

        print(f"\n{'-' * 80}")
        print(f"CRITICAL ISSUES ({len(invalid_results)} tools)")
        print(f"{'-' * 80}\n")

        for result in invalid_results:
            rel_path = self._display_path(result.file_path)
            print(f"📄 {rel_path}")
            critical_issues = [i for i in result.issues if i.severity == "critical"]
            for issue in critical_issues:
                print(f"   ❌ [{issue.field}] {issue.message}")
                if issue.suggestion:
                    print(f"      💡 {issue.suggestion}")
            print()

    def _report_warnings(self, results: list[ValidationResult]) -> None:
        """Print warnings for valid tools"""
        warning_results = [
            r
            for r in results
            if r.valid and any(i.severity == "warning" for i in r.issues)
        ]
        if not warning_results:
            return

        print(f"\n{'-' * 80}")
        print(f"WARNINGS ({len(warning_results)} tools)")
        print(f"{'-' * 80}\n")

        for result in warning_results[:10]:  # Limit to first 10
            rel_path = self._display_path(result.file_path)
            print(f"📄 {rel_path}")
            warnings = [i for i in result.issues if i.severity == "warning"]
            for issue in warnings:
                print(f"   ⚠️  [{issue.field}] {issue.message}")
                if issue.suggestion:
                    print(f"      💡 {issue.suggestion}")
            print()

        if len(warning_results) > 10:
            print(f"... and {len(warning_results) - 10} more tools with warnings\n")

    def fix_missing_ids(self):
        """Add UUID7 ids to tools missing IDs"""
        print("Scanning for tools with missing or invalid IDs...\n")

        yaml = _load_yaml()
        fixed_count = 0
        for md_file in self.tools_dir.rglob("*.md"):
            if not md_file.is_file():
                continue

            frontmatter, body = self.parse_frontmatter(md_file)
            if frontmatter is None:
                print(f"⏭️  Skipping {md_file.name} (no frontmatter)")
                continue

            # Check if ID is missing or invalid
            needs_fix = False
            if "id" not in frontmatter or not self._is_uuid7(str(frontmatter["id"])):
                needs_fix = True

            if needs_fix:
                # Generate new UUID7 id
                new_id = generate_id()
                frontmatter["id"] = new_id

                # Write back to file
                new_content = "---\n"
                new_content += yaml.dump(
                    frontmatter, default_flow_style=False, sort_keys=False
                )
                new_content += "---\n"
                new_content += body

                md_file.write_text(new_content)
                print(f"✅ Fixed {md_file.name}: Added ID {new_id}")
                fixed_count += 1

        print(f"\n✨ Fixed {fixed_count} tools")

    def report_stale_tools(self):
        """Report tools that haven't been reviewed recently"""
        print("\nScanning for stale tools (not reviewed in 6+ months)...\n")

        stale_tools = []
        today = datetime.now(UTC)

        for md_file in self.tools_dir.rglob("*.md"):
            if not md_file.is_file():
                continue

            frontmatter, _ = self.parse_frontmatter(md_file)
            if not frontmatter or "last_reviewed" not in frontmatter:
                continue

            try:
                review_date = datetime.strptime(
                    frontmatter["last_reviewed"], "%Y-%m-%d"
                ).replace(tzinfo=UTC)
                age_days = (today - review_date).days

                if age_days > 180:
                    stale_tools.append(
                        (md_file, age_days, frontmatter.get("status", "unknown"))
                    )
            except ValueError, TypeError:
                continue

        # Sort by age (oldest first)
        stale_tools.sort(key=lambda x: x[1], reverse=True)

        if stale_tools:
            print(f"Found {len(stale_tools)} stale tools:\n")
            for file_path, age_days, status in stale_tools:
                rel_path = file_path.relative_to(self.tools_dir.parent)
                age_months = age_days // 30
                print(f"📅 {rel_path}")
                print(
                    f"   Age: {age_months} months ({age_days} days) | Status: {status}\n"
                )
        else:
            print("✅ No stale tools found!")

    def add_category_to_all(self):
        """Add category field to all tools based on directory structure"""
        print("Adding category field to tools based on directory...\n")

        yaml = _load_yaml()
        updated_count = 0
        for md_file in self.tools_dir.rglob("*.md"):
            if not md_file.is_file():
                continue

            frontmatter, body = self.parse_frontmatter(md_file)
            if frontmatter is None:
                continue

            # Skip if already has category
            if "category" in frontmatter:
                continue

            # Infer category from the containing directory. The vocabulary is
            # a flat set, so a nested path resolves to its nearest listed
            # ancestor rather than a compound "workflows/deployment" that no
            # category would accept.
            rel_path = md_file.relative_to(self.tools_dir)
            parts = rel_path.parts[:-1]  # Remove filename

            category = "workflow"
            for part in reversed(parts):
                mapped = self.CATEGORY_BY_DIRECTORY.get(part)
                if mapped:
                    category = mapped
                    break

            # Add category
            frontmatter["category"] = category

            # Write back
            new_content = "---\n"
            new_content += yaml.dump(
                frontmatter, default_flow_style=False, sort_keys=False
            )
            new_content += "---\n"
            new_content += body

            md_file.write_text(new_content)
            print(f"✅ {md_file.name}: Added category '{category}'")
            updated_count += 1

        print(f"\n✨ Updated {updated_count} tools")


class AgentFrontmatterValidator:
    """Validates agent definitions against the reader the harness uses.

    The rules are the ones a reader without a YAML library imposes: one line
    per key, no block scalar, no value that continues on a following line.
    A description such a reader cannot read is a description the agent
    cannot be routed by.

    Skill files are exempt: their loader uses a YAML parser, so a folded
    block there costs nothing. See
    ``docs/decisions/frontmatter-tool-restriction-convention.md``.
    """

    #: The keys every agent definition carries.
    REQUIRED_KEYS = ("name", "description")

    def __init__(self, agent_dirs: Sequence[Path]) -> None:
        self.agent_dirs = [Path(directory) for directory in agent_dirs]

    def agent_files(self) -> list[Path]:
        """Every agent definition under the configured directories."""
        files: list[Path] = []
        for directory in self.agent_dirs:
            if directory.is_dir():
                files.extend(sorted(directory.rglob("*.md")))
        return files

    def _frontmatter_text(self, content: str) -> str | None:
        """Return the raw frontmatter text, or ``None`` when there is none."""
        if not content.startswith("---\n"):
            return None
        end = content.find("\n---\n", 3)
        if end < 0:
            return None
        return content[4:end]

    def is_agent_definition(self, file_path: Path) -> bool:
        """Whether a file looks like an agent definition.

        A directory that is pointed at may hold files that are not agent
        definitions — a README, a template — and those must not fail the
        run. A file counts as an agent definition when it carries a
        frontmatter block; a file without one is a document.

        A file that cannot be read is not a document: it is let through
        to ``validate_agent_file``, which reports it as an issue. Skipping
        it here would turn a permission error into a silent pass.
        """
        try:
            content = file_path.read_text()
        except OSError:
            return True
        return self._frontmatter_text(content) is not None

    def validate_agent_file(self, file_path: Path) -> ValidationResult:
        """Validate one agent definition."""
        issues: list[ValidationIssue] = []
        try:
            content = file_path.read_text()
        except OSError as error:
            issues.append(
                ValidationIssue(
                    severity="critical",
                    field="file",
                    message=f"File cannot be read: {error}",
                    suggestion="Check the path",
                )
            )
            return ValidationResult(file_path, False, issues, {})
        frontmatter_text = self._frontmatter_text(content)
        if frontmatter_text is None:
            issues.append(
                ValidationIssue(
                    severity="critical",
                    field="frontmatter",
                    message="No frontmatter block found",
                    suggestion="Add a '---' delimited YAML frontmatter block",
                )
            )
            return ValidationResult(file_path, False, issues, {})

        yaml = _load_yaml()
        try:
            parsed = yaml.safe_load(frontmatter_text)
        except yaml.YAMLError as error:
            issues.append(
                ValidationIssue(
                    severity="critical",
                    field="frontmatter",
                    message=f"YAML parse error: {error}",
                    suggestion="Fix the YAML",
                )
            )
            return ValidationResult(file_path, False, issues, {})

        if not isinstance(parsed, dict):
            issues.append(
                ValidationIssue(
                    severity="critical",
                    field="frontmatter",
                    message="Frontmatter is not a mapping",
                    suggestion="Frontmatter must be a mapping of keys to values",
                )
            )
            return ValidationResult(file_path, False, issues, {})

        for key in self.REQUIRED_KEYS:
            if not parsed.get(key):
                issues.append(
                    ValidationIssue(
                        severity="critical",
                        field=key,
                        message=f"Missing '{key}' field",
                        suggestion=f"Add '{key}:' to the frontmatter",
                    )
                )

        for key, indicator in find_block_scalar_values(frontmatter_text):
            issues.append(
                ValidationIssue(
                    severity="critical",
                    field=key,
                    message=(
                        f"Block scalar ('{indicator}') is unreadable without a "
                        "YAML library"
                    ),
                    suggestion="Put the value on one line",
                )
            )

        for key, reason in find_continued_values(frontmatter_text):
            issues.append(
                ValidationIssue(
                    severity="critical",
                    field=key,
                    message=reason,
                    suggestion="Put the value on one line",
                )
            )

        reader_fields = read_frontmatter_without_yaml(frontmatter_text.splitlines())
        for key in self.REQUIRED_KEYS:
            if key in parsed and reader_fields.get(key) != parsed.get(key):
                issues.append(
                    ValidationIssue(
                        severity="critical",
                        field=key,
                        message=(
                            "A reader without a YAML library reads a different "
                            f"'{key}' than a YAML parser does"
                        ),
                        suggestion=(
                            "Put the value on one line, plain or singly quoted"
                        ),
                    )
                )

        has_critical = any(issue.severity == "critical" for issue in issues)
        return ValidationResult(
            file_path=file_path,
            valid=not has_critical,
            issues=issues,
            frontmatter=parsed,
        )

    def validate_all_agents(self) -> list[ValidationResult]:
        """Validate every agent definition under the configured directories."""
        return [self.validate_agent_file(path) for path in self.agent_files()]

    def unrestricted_agents(self, results: Sequence[ValidationResult]) -> list[Path]:
        """The agent files that declare no tool restriction.

        A report, not an error: making this an error would block the fleet on
        a decision nobody has made, and making it invisible loses the signal.
        See ``docs/decisions/frontmatter-tool-restriction-convention.md``.
        """
        unrestricted: list[Path] = []
        for result in results:
            frontmatter = result.frontmatter or {}
            if not frontmatter.get("tools") and not frontmatter.get("allowed-tools"):
                unrestricted.append(result.file_path)
        return unrestricted


def check_agent_frontmatter(
    agent_dirs: Sequence[Path], target: Path | None = None
) -> int:
    """Check agent definitions for the forms a YAML-less reader cannot read.

    With no target the whole estate is checked: every ``*.md`` file under
    the agent directories is an agent definition as far as Claude Code is
    concerned, so every one of them is checked. A directory that is
    pointed at may also hold files that are not agent definitions — a
    README, a template — and those are skipped rather than failed.

    Returns 0 when every checked file is readable and 1 otherwise.
    """
    validator = AgentFrontmatterValidator(agent_dirs)
    skipped: list[Path] = []
    if target is None:
        files = validator.agent_files()
    elif target.is_dir():
        candidates = sorted(target.rglob("*.md"))
        files = []
        for path in candidates:
            if validator.is_agent_definition(path):
                files.append(path)
            else:
                skipped.append(path)
    else:
        files = [target]

    results = [validator.validate_agent_file(path) for path in files]
    failures = [result for result in results if not result.valid]
    unrestricted = validator.unrestricted_agents(results)

    print(f"\n{'=' * 80}")
    print("Agent Frontmatter Readability Report")
    print(f"{'=' * 80}\n")
    print(f"Agent files checked: {len(results)}")
    print(f"Readable without a YAML library: {len(results) - len(failures)}")
    print(f"Unreadable: {len(failures)}")
    if skipped:
        print(f"Skipped (not an agent definition): {len(skipped)}")
    print(
        f"Agents declaring no tool restriction: {len(unrestricted)} "
        "(a report, not an error)\n"
    )

    for result in failures:
        print(f"📄 {result.file_path}")
        for issue in result.issues:
            if issue.severity != "critical":
                continue
            print(f"   ❌ [{issue.field}] {issue.message}")
            if issue.suggestion:
                print(f"      💡 {issue.suggestion}")
        print()

    return 1 if failures else 0


def main() -> int:
    """Main entry point"""
    args = sys.argv[1:]
    known_commands = {
        "validate-all",
        "validate",
        "fix-ids",
        "report-stale",
        "add-categories",
    }
    # Read at call time, so the list stays one list and not a copy of it:
    # the audit imports the same constant, and both scans read whatever
    # it holds when they run.
    agent_dirs = AGENT_DIRS

    # With no command — or with a path instead of a command — the validator
    # checks the agent estate's frontmatter for the forms a reader without a
    # YAML library cannot read, and exits non-zero if any file fails. This is
    # the check the agent estate's convention is enforced by.
    if not args:
        return check_agent_frontmatter(agent_dirs, None)

    if args[0] not in known_commands:
        target = Path(args[0])
        if not target.exists():
            # A mistyped command used to be read as a path and die in
            # ``validate_agent_file`` with a FileNotFoundError traceback.
            print(
                f"Error: '{args[0]}' is neither a known command nor an existing path."
            )
            print(f"Known commands: {', '.join(sorted(known_commands))}")
            print(
                "With no arguments the validator checks the agent estate's frontmatter."
            )
            return 1
        return check_agent_frontmatter(agent_dirs, target)

    command = args[0]
    # Path fix: the governed markdown files live under `.claude/skills/`,
    # not at the project root. Without the `.claude` segment the rglob() in
    # validate_all_tools() returns 0 files and the validator reports
    # "Total Tools: 0 — No tools found". Pinning the correct path here makes
    # `validate-all` scan every skill file under .claude/skills/**.
    #
    # This used to point at `.claude/commands/`, which the 2026-11-28
    # slash-command consolidation deleted: the core six now hold zero
    # slash commands, and the command files that carried frontmatter were
    # replaced by `.claude/skills/<name>/SKILL.md`. Pointing at a
    # directory that does not exist is why 19 command files sat with
    # unparsable frontmatter for months - the validator was reporting zero
    # tools and exiting 0, so nothing flagged them. Leaving the old path
    # in place would have re-armed exactly that trap.
    tools_dir = Path(__file__).parent.parent / ".claude" / "skills"

    validator = ToolFrontmatterValidator(tools_dir)

    if command == "validate-all":
        results = validator.validate_all_tools()
        validator.report_results(results)

    elif command == "validate":
        if len(args) < 2:
            print("Usage: validate <tool-file>")
            return 1
        tool_file = Path(args[1])
        if not tool_file.is_file():
            print(f"Error: '{args[1]}' is not an existing file.")
            return 1
        result = validator.validate_tool(tool_file)
        validator.report_results([result])

    elif command == "fix-ids":
        validator.fix_missing_ids()

    elif command == "report-stale":
        validator.report_stale_tools()

    elif command == "add-categories":
        validator.add_category_to_all()

    else:  # pragma: no cover - the known_commands set gates this branch
        print(f"Unknown command: {command}")
        print(__doc__)
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
