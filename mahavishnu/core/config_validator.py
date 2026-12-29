"""Configuration Validator for Mahavishnu.

Validates configuration files on startup:
- ecosystem.yaml structure (canonical source)
- Required fields
- Type validation
- Helpful error messages

Note: settings/repos.yaml was retired on 2026-11-22. ecosystem.yaml is
the single source of truth.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import logging
from pathlib import Path
import re
from typing import Any, ClassVar

import yaml

logger = logging.getLogger(__name__)


@dataclass
class ValidationResult:
    """Result of a validation check."""

    valid: bool
    message: str = ""
    path: str = ""
    suggestions: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Convert to dictionary."""
        return {
            "valid": self.valid,
            "message": self.message,
            "path": self.path,
            "suggestions": self.suggestions,
        }


@dataclass
class ConfigValidationReport:
    """Complete validation report."""

    valid: bool
    results: list[ValidationResult] = field(default_factory=list)
    warnings: list[ValidationResult] = field(default_factory=list)

    def add_result(self, result: ValidationResult) -> None:
        """Add a validation result."""
        self.results.append(result)
        if not result.valid:
            self.valid = False

    def add_warning(self, warning: ValidationResult) -> None:
        """Add a warning (non-fatal issue)."""
        self.warnings.append(warning)

    def get_errors(self) -> list[ValidationResult]:
        """Get all error results."""
        return [r for r in self.results if not r.valid]

    def to_dict(self) -> dict[str, Any]:
        """Convert to dictionary."""
        return {
            "valid": self.valid,
            "errors": [r.to_dict() for r in self.get_errors()],
            "warnings": [w.to_dict() for w in self.warnings],
        }


class ConfigValidator:
    """Validates Mahavishnu configuration."""

    # Required fields in the repository manifest
    REQUIRED_REPO_FIELDS: ClassVar[list[str]] = ["name", "path"]

    # Required fields in a hosted service/project entry
    REQUIRED_SERVICE_FIELDS: ClassVar[list[str]] = ["name"]

    # Optional fields with expected types
    OPTIONAL_REPO_FIELDS: ClassVar[dict[str, type]] = {
        "package": str,
        "nickname": str,
        "nicknames": list,
        "role": str,
        "tags": list,
        "description": str,
        "mcp": str,
    }

    # Valid roles (from AGENTS.md)
    VALID_ROLES: ClassVar[set[str]] = {
        "orchestrator",
        "resolver",
        "manager",
        "inspector",
        "builder",
        "soothsayer",
        "app",
        "asset",
        "foundation",
        "visualizer",
        "extension",
        "tool",
    }

    # Valid MCP types
    VALID_MCP_TYPES: ClassVar[set[str]] = {"native", "3rd-party"}

    def __init__(self) -> None:
        self.report = ConfigValidationReport(valid=True)

    def validate_manifest(self, repos_path: str | Path) -> ConfigValidationReport:
        """Validate a repository manifest file.

        A manifest carries a top-level ``repos`` list. ``settings/ecosystem.yaml``
        is the canonical one; ``settings/repos.yaml`` was retired on 2026-11-22.

        # Implements: REQ-FLEETREG-001

        Args:
            repos_path: Path to the manifest

        Returns:
            Validation report
        """
        # req: REQ-GREENBASE-005 — validation remains available for explicit
        # files, but no legacy/deprecation warning is emitted.
        self.report = ConfigValidationReport(valid=True)
        path = Path(repos_path)

        # Check file exists
        if not path.exists():
            self.report.add_result(
                ValidationResult(
                    valid=False,
                    message=f"Configuration file not found: {path}",
                    path=str(path),
                    suggestions=[
                        "Copy settings/ecosystem.yaml.example to settings/ecosystem.yaml",
                        "Then fill in your own repositories and paths",
                    ],
                )
            )
            return self.report

        # Parse YAML
        try:
            with open(path) as f:
                config = yaml.safe_load(f)
        except yaml.YAMLError as e:
            self.report.add_result(
                ValidationResult(
                    valid=False,
                    message=f"Invalid YAML syntax: {e}",
                    path=str(path),
                    suggestions=[
                        "Check YAML syntax at yamlint.com",
                        "Ensure proper indentation (use spaces, not tabs)",
                    ],
                )
            )
            return self.report

        # Validate structure
        if not isinstance(config, dict):
            self.report.add_result(
                ValidationResult(
                    valid=False,
                    message="Configuration must be a dictionary",
                    path=str(path),
                )
            )
            return self.report

        # Get repos list
        repos = config.get("repos", [])
        if not isinstance(repos, list):
            self.report.add_result(
                ValidationResult(
                    valid=False,
                    message="'repos' must be a list",
                    path=f"{path}:repos",
                )
            )
            return self.report

        if not repos:
            self.report.add_warning(
                ValidationResult(
                    valid=True,
                    message="No repositories configured",
                    path=str(path),
                    suggestions=["Add at least one repository to ecosystem.yaml"],
                )
            )
            return self.report

        # Validate each repo
        for i, repo in enumerate(repos):
            self._validate_repo(repo, f"{path}:repos[{i}]")

        services = config.get("services", [])
        if not isinstance(services, list):
            self.report.add_result(
                ValidationResult(
                    valid=False,
                    message="'services' must be a list",
                    path=f"{path}:services",
                )
            )
        else:
            for i, service in enumerate(services):
                self._validate_service(service, f"{path}:services[{i}]")

        return self.report

    def _validate_repo(self, repo: Any, path: str) -> None:
        """Validate a single repository entry.

        Args:
            repo: Repository configuration dict
            path: Path for error messages
        """
        if not isinstance(repo, dict):
            self.report.add_result(
                ValidationResult(
                    valid=False,
                    message="Repository entry must be a dictionary",
                    path=path,
                )
            )
            return

        # Check required fields
        for field_name in self.REQUIRED_REPO_FIELDS:
            if field_name not in repo or not repo[field_name]:
                self.report.add_result(
                    ValidationResult(
                        valid=False,
                        message=f"Missing required field: {field_name}",
                        path=path,
                        suggestions=[
                            f"Add '{field_name}: <value>' to this repository entry"
                        ],
                    )
                )

        # Validate name format
        name = repo.get("name", "")
        if name and not self._is_valid_name(name):
            self.report.add_result(
                ValidationResult(
                    valid=False,
                    message=f"Invalid repository name: {name}",
                    path=f"{path}:name",
                    suggestions=[
                        "Use lowercase letters, numbers, and hyphens",
                        "Start with a letter",
                        "Example: my-awesome-repo",
                    ],
                )
            )

        # Validate path exists
        repo_path = repo.get("path", "")
        if repo_path and not Path(repo_path).exists():
            self.report.add_warning(
                ValidationResult(
                    valid=True,
                    message=f"Repository path does not exist: {repo_path}",
                    path=f"{path}:path",
                    suggestions=[
                        "Verify the path is correct",
                        "Create the directory if needed",
                    ],
                )
            )

        # Validate role
        role = repo.get("role")
        if role and role not in self.VALID_ROLES:
            self.report.add_warning(
                ValidationResult(
                    valid=True,
                    message=f"Unknown role: {role}",
                    path=f"{path}:role",
                    suggestions=[f"Valid roles: {', '.join(sorted(self.VALID_ROLES))}"],
                )
            )

        # Validate MCP type
        mcp = repo.get("mcp")
        if mcp and mcp not in self.VALID_MCP_TYPES:
            self.report.add_warning(
                ValidationResult(
                    valid=True,
                    message=f"Unknown MCP type: {mcp}",
                    path=f"{path}:mcp",
                    suggestions=[f"Valid types: {', '.join(self.VALID_MCP_TYPES)}"],
                )
            )

        # Validate nickname aliases
        nicknames = repo.get("nicknames")
        if nicknames is not None and (
            not isinstance(nicknames, list)
            or not all(
                isinstance(nickname, str) and nickname.strip() for nickname in nicknames
            )
        ):
            self.report.add_result(
                ValidationResult(
                    valid=False,
                    message="'nicknames' must be a list of non-empty strings",
                    path=f"{path}:nicknames",
                    suggestions=[
                        "Use YAML list syntax, e.g. nicknames: [primary, alias]"
                    ],
                )
            )

        # Validate tags
        tags = repo.get("tags", [])
        if tags is not None and not isinstance(tags, list):
            self.report.add_result(
                ValidationResult(
                    valid=False,
                    message="'tags' must be a list",
                    path=f"{path}:tags",
                )
            )

    def _validate_service(self, service: Any, path: str) -> None:
        """Validate a hosted service/project entry.

        Services are registered in the manifest for nickname lookup and
        metadata, but are not local repositories and carry no local path.

        Args:
            service: Service configuration dict.
            path: Path for error messages.
        """
        if not isinstance(service, dict):
            self.report.add_result(
                ValidationResult(
                    valid=False,
                    message="Service entry must be a dictionary",
                    path=path,
                )
            )
            return

        for field_name in self.REQUIRED_SERVICE_FIELDS:
            if field_name not in service or not service[field_name]:
                self.report.add_result(
                    ValidationResult(
                        valid=False,
                        message=f"Missing required field: {field_name}",
                        path=path,
                        suggestions=[
                            f"Add '{field_name}: <value>' to this service entry"
                        ],
                    )
                )

        name = service.get("name", "")
        if name and not self._is_valid_name(name):
            self.report.add_result(
                ValidationResult(
                    valid=False,
                    message=f"Invalid service/project name: {name}",
                    path=f"{path}:name",
                    suggestions=[
                        "Use lowercase letters, numbers, and hyphens",
                        "Start with a letter",
                        "Example: bodai-logfire",
                    ],
                )
            )

        url = service.get("url")
        if url is not None and (not isinstance(url, str) or not url.strip()):
            self.report.add_result(
                ValidationResult(
                    valid=False,
                    message="'url' must be a non-empty string",
                    path=f"{path}:url",
                )
            )

        nicknames = service.get("nicknames")
        if nicknames is not None and (
            not isinstance(nicknames, list)
            or not all(
                isinstance(nickname, str) and nickname.strip() for nickname in nicknames
            )
        ):
            self.report.add_result(
                ValidationResult(
                    valid=False,
                    message="'nicknames' must be a list of non-empty strings",
                    path=f"{path}:nicknames",
                    suggestions=[
                        "Use YAML list syntax, e.g. nicknames: [primary, alias]"
                    ],
                )
            )

        tags = service.get("tags", [])
        if tags is not None and not isinstance(tags, list):
            self.report.add_result(
                ValidationResult(
                    valid=False,
                    message="'tags' must be a list",
                    path=f"{path}:tags",
                )
            )

    def _is_valid_name(self, name: str) -> bool:
        """Check if a repository name is valid.

        Args:
            name: Repository name to validate

        Returns:
            True if valid, False otherwise
        """
        # Allow lowercase letters, numbers, and hyphens
        # Must start with a letter
        pattern = r"^[a-z][a-z0-9-]*$"
        return bool(re.match(pattern, name))

    def validate_settings_yaml(
        self, settings_path: str | Path
    ) -> ConfigValidationReport:
        """Validate settings.yaml file.

        Args:
            settings_path: Path to settings.yaml

        Returns:
            Validation report
        """
        self.report = ConfigValidationReport(valid=True)
        path = Path(settings_path)

        if not path.exists():
            # Settings file is optional
            return self.report

        try:
            with open(path) as f:
                config = yaml.safe_load(f)
        except yaml.YAMLError as e:
            self.report.add_result(
                ValidationResult(
                    valid=False,
                    message=f"Invalid YAML syntax: {e}",
                    path=str(path),
                )
            )
            return self.report

        if config is None:
            return self.report

        if not isinstance(config, dict):
            self.report.add_result(
                ValidationResult(
                    valid=False,
                    message="Settings must be a dictionary",
                    path=str(path),
                )
            )

        return self.report


def validate_config(config_dir: str | Path | None = None) -> ConfigValidationReport:
    """Validate all configuration files.

    Args:
        config_dir: Configuration directory (default: settings/)

    Returns:
        Combined validation report
    """
    config_dir = Path("settings") if config_dir is None else Path(config_dir)

    validator = ConfigValidator()
    combined_report = ConfigValidationReport(valid=True)

    # Validate the canonical repository manifest
    repos_path = config_dir / "ecosystem.yaml"
    if repos_path.exists():
        report = validator.validate_manifest(repos_path)
        for result in report.results:
            combined_report.add_result(result)
        for warning in report.warnings:
            combined_report.add_warning(warning)

    # Validate settings
    for settings_file in ["mahavishnu.yaml", "local.yaml"]:
        settings_path = config_dir / settings_file
        if settings_path.exists():
            report = validator.validate_settings_yaml(settings_path)
            for result in report.results:
                combined_report.add_result(result)
            for warning in report.warnings:
                combined_report.add_warning(warning)

    return combined_report


def _extract_mcp_ports_from_json(project_root: Path) -> dict[str, int]:
    """Extract server_name → port from .mcp.json."""
    mcp_path = project_root / ".mcp.json"
    if not mcp_path.exists():
        return {}
    data = json.loads(mcp_path.read_text())
    ports: dict[str, int] = {}
    for name, cfg in data.get("mcpServers", {}).items():
        url = cfg.get("url", "")
        match = re.search(r":(\d+)", url)
        if match:
            ports[name] = int(match.group(1))
    return ports


def check_skill_mcp_drift(project_root: Path) -> list[str]:
    """Report port drift between .mcp.json and skill MCP reference tables."""
    issues: list[str] = []
    known_ports = _extract_mcp_ports_from_json(project_root)
    if not known_ports:
        return issues

    skills_dir = project_root / ".claude" / "skills"
    if not skills_dir.exists():
        return issues

    for skill_file in skills_dir.rglob("SKILL.md"):
        content = skill_file.read_text()
        for server_name, actual_port in known_ports.items():
            pattern = rf"\|\s*{re.escape(server_name)}\s*\|\s*(\d+)"
            for match in re.finditer(pattern, content):
                doc_port = int(match.group(1))
                if doc_port != actual_port:
                    issues.append(
                        f"Port drift in {skill_file.relative_to(project_root)}: "
                        f"{server_name} documented as :{doc_port}, "
                        f"but .mcp.json says :{actual_port}"
                    )
    return issues
