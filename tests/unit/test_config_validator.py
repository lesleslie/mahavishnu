"""Tests for Configuration Validator Module.

Tests cover:
- Validation results
- Repository validation
- Settings validation
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from mahavishnu.core.config_validator import (
    ConfigValidationReport,
    ConfigValidator,
    ValidationResult,
    validate_config,
)

if TYPE_CHECKING:
    from pathlib import Path


class TestValidationResult:
    """Test ValidationResult dataclass."""

    def test_valid_result(self) -> None:
        """Test valid result."""
        result = ValidationResult(valid=True, message="OK")
        assert result.valid is True
        assert result.message == "OK"
        assert result.suggestions == []

    def test_invalid_result(self) -> None:
        """Test invalid result with suggestions."""
        result = ValidationResult(
            valid=False,
            message="Error",
            path="/path/to/file",
            suggestions=["Try this", "Or this"],
        )
        assert result.valid is False
        assert result.path == "/path/to/file"
        assert len(result.suggestions) == 2

    def test_to_dict(self) -> None:
        """Test to_dict conversion."""
        result = ValidationResult(
            valid=False,
            message="Error",
            path="/path",
            suggestions=["Fix it"],
        )
        d = result.to_dict()

        assert d["valid"] is False
        assert d["message"] == "Error"
        assert d["path"] == "/path"
        assert d["suggestions"] == ["Fix it"]


class TestConfigValidationReport:
    """Test ConfigValidationReport."""

    def test_empty_report(self) -> None:
        """Test empty report is valid."""
        report = ConfigValidationReport(valid=True)
        assert report.valid is True
        assert report.results == []
        assert report.warnings == []

    def test_add_result(self) -> None:
        """Test adding results."""
        report = ConfigValidationReport(valid=True)
        report.add_result(ValidationResult(valid=True, message="OK"))

        assert len(report.results) == 1
        assert report.valid is True

    def test_add_result_invalidates(self) -> None:
        """Test adding invalid result invalidates report."""
        report = ConfigValidationReport(valid=True)
        report.add_result(ValidationResult(valid=False, message="Error"))

        assert report.valid is False

    def test_add_warning(self) -> None:
        """Test adding warnings."""
        report = ConfigValidationReport(valid=True)
        report.add_warning(ValidationResult(valid=True, message="Warning"))

        assert len(report.warnings) == 1
        assert report.valid is True  # Warnings don't invalidate

    def test_get_errors(self) -> None:
        """Test getting errors."""
        report = ConfigValidationReport(valid=True)
        report.add_result(ValidationResult(valid=True, message="OK"))
        report.add_result(ValidationResult(valid=False, message="Error"))
        report.add_result(ValidationResult(valid=False, message="Another error"))

        errors = report.get_errors()
        assert len(errors) == 2

    def test_to_dict(self) -> None:
        """Test to_dict conversion."""
        report = ConfigValidationReport(valid=False)
        report.add_result(ValidationResult(valid=False, message="Error", path="/path"))
        report.add_warning(ValidationResult(valid=True, message="Warning"))

        d = report.to_dict()
        assert d["valid"] is False
        assert len(d["errors"]) == 1
        assert len(d["warnings"]) == 1


class TestConfigValidator:
    """Test ConfigValidator."""

    @pytest.fixture
    def validator(self) -> ConfigValidator:
        """Create validator."""
        return ConfigValidator()

    @pytest.fixture
    def temp_dir(self, tmp_path: Path) -> Path:
        """Create temp directory."""
        return tmp_path

    def test_validate_missing_file(
        self, validator: ConfigValidator, temp_dir: Path
    ) -> None:
        """Test validating missing file."""
        report = validator.validate_manifest(temp_dir / "missing.yaml")
        assert report.valid is False
        assert "not found" in report.results[0].message.lower()

    def test_validate_invalid_yaml(
        self, validator: ConfigValidator, temp_dir: Path
    ) -> None:
        """Test validating invalid YAML."""
        yaml_path = temp_dir / "ecosystem.yaml"
        yaml_path.write_text("invalid: yaml: content: [")

        report = validator.validate_manifest(yaml_path)
        assert report.valid is False
        assert "yaml" in report.results[0].message.lower()

    def test_validate_non_dict_config(
        self, validator: ConfigValidator, temp_dir: Path
    ) -> None:
        """Test validating non-dict config."""
        yaml_path = temp_dir / "ecosystem.yaml"
        yaml_path.write_text("- item1\n- item2")

        report = validator.validate_manifest(yaml_path)
        assert report.valid is False
        assert "dictionary" in report.results[0].message.lower()

    def test_validate_non_list_repos(
        self, validator: ConfigValidator, temp_dir: Path
    ) -> None:
        """Test validating non-list repos."""
        yaml_path = temp_dir / "ecosystem.yaml"
        yaml_path.write_text("repos:\n  not: a list")

        report = validator.validate_manifest(yaml_path)
        assert report.valid is False
        assert "list" in report.results[0].message.lower()

    def test_validate_empty_repos(
        self, validator: ConfigValidator, temp_dir: Path
    ) -> None:
        """Test validating empty repos list."""
        yaml_path = temp_dir / "ecosystem.yaml"
        yaml_path.write_text("repos: []")

        report = validator.validate_manifest(yaml_path)
        assert report.valid is True  # Empty is valid, just warning
        assert len(report.warnings) == 1

    def test_validate_valid_repo(
        self, validator: ConfigValidator, temp_dir: Path
    ) -> None:
        """Test validating valid repository."""
        yaml_path = temp_dir / "ecosystem.yaml"
        yaml_path.write_text("""
repos:
  - name: test-repo
    path: /tmp/test
    role: tool
    tags: [python]
""")

        report = validator.validate_manifest(yaml_path)
        # Valid structure, though path may not exist (warning)
        assert report.valid is True

    def test_validate_missing_required_field(
        self, validator: ConfigValidator, temp_dir: Path
    ) -> None:
        """Test validating missing required field."""
        yaml_path = temp_dir / "ecosystem.yaml"
        yaml_path.write_text("""
repos:
  - name: test-repo
    # missing path
""")

        report = validator.validate_manifest(yaml_path)
        assert report.valid is False
        assert any("path" in r.message.lower() for r in report.results)

    def test_validate_invalid_name(
        self, validator: ConfigValidator, temp_dir: Path
    ) -> None:
        """Test validating invalid repository name."""
        yaml_path = temp_dir / "ecosystem.yaml"
        yaml_path.write_text("""
repos:
  - name: Invalid_Name!
    path: /tmp/test
""")

        report = validator.validate_manifest(yaml_path)
        assert report.valid is False
        assert any("name" in r.message.lower() for r in report.results)

    def test_validate_unknown_role(
        self, validator: ConfigValidator, temp_dir: Path
    ) -> None:
        """Test validating unknown role."""
        yaml_path = temp_dir / "ecosystem.yaml"
        yaml_path.write_text("""
repos:
  - name: test-repo
    path: /tmp/test
    role: unknown-role
""")

        report = validator.validate_manifest(yaml_path)
        # Unknown role is a warning, not error
        assert report.valid is True
        assert any("role" in w.message.lower() for w in report.warnings)

    def test_validate_non_dict_repo(
        self, validator: ConfigValidator, temp_dir: Path
    ) -> None:
        """Test validating non-dict repo entry."""
        yaml_path = temp_dir / "ecosystem.yaml"
        yaml_path.write_text("""
repos:
  - "not a dict"
""")

        report = validator.validate_manifest(yaml_path)
        assert report.valid is False
        assert "dictionary" in report.results[0].message.lower()

    def test_validate_valid_service_entry(
        self, validator: ConfigValidator, temp_dir: Path
    ) -> None:
        """Test validating a hosted service/project with a nickname."""
        yaml_path = temp_dir / "ecosystem.yaml"
        yaml_path.write_text("""
repos:
  - name: test-repo
    path: /tmp/test
services:
  - name: bodai-logfire
    nickname: bl
    nicknames: [bl]
    url: https://logfire-us.pydantic.dev/lesleslie/bodai-logfire
    tags: [observability, tracing]
    description: Bodai Logfire project
    status: active
""")

        report = validator.validate_manifest(yaml_path)
        assert report.valid is True
        assert not any(
            "services" in str(result.path or "") for result in report.results
        )

    def test_validate_non_list_services(
        self, validator: ConfigValidator, temp_dir: Path
    ) -> None:
        """Test validating non-list services section."""
        yaml_path = temp_dir / "ecosystem.yaml"
        yaml_path.write_text("""
repos:
  - name: test-repo
    path: /tmp/test
services:
  not: a list
""")

        report = validator.validate_manifest(yaml_path)
        assert report.valid is False
        assert any("'services' must be a list" in r.message for r in report.results)

    def test_validate_non_dict_service(
        self, validator: ConfigValidator, temp_dir: Path
    ) -> None:
        """Test validating a non-dict service entry."""
        yaml_path = temp_dir / "ecosystem.yaml"
        yaml_path.write_text("""
repos:
  - name: test-repo
    path: /tmp/test
services:
  - "not a dict"
""")

        report = validator.validate_manifest(yaml_path)
        assert report.valid is False
        assert "dictionary" in report.results[0].message.lower()

    def test_validate_invalid_service_name(
        self, validator: ConfigValidator, temp_dir: Path
    ) -> None:
        """Test validating an invalid service/project name."""
        yaml_path = temp_dir / "ecosystem.yaml"
        yaml_path.write_text("""
repos:
  - name: test-repo
    path: /tmp/test
services:
  - name: Invalid_Service!
    nickname: bad
""")

        report = validator.validate_manifest(yaml_path)
        assert report.valid is False
        assert any("service/project name" in r.message.lower() for r in report.results)

    def test_validate_service_field_types(
        self, validator: ConfigValidator, temp_dir: Path
    ) -> None:
        """Test validating url, nicknames, and tags types on a service."""
        yaml_path = temp_dir / "ecosystem.yaml"
        yaml_path.write_text("""
repos:
  - name: test-repo
    path: /tmp/test
services:
  - name: bad-service
    url: 123
    nicknames: bl
    tags: not-a-list
""")

        report = validator.validate_manifest(yaml_path)
        assert report.valid is False
        messages = [r.message for r in report.results]
        assert "'url' must be a non-empty string" in messages
        assert "'nicknames' must be a list of non-empty strings" in messages
        assert "'tags' must be a list" in messages

    def test_validate_settings_yaml(
        self, validator: ConfigValidator, temp_dir: Path
    ) -> None:
        """Test validating settings.yaml."""
        settings_path = temp_dir / "settings.yaml"
        settings_path.write_text("server_name: test\nport: 8080")

        report = validator.validate_settings_yaml(settings_path)
        assert report.valid is True

    def test_validate_settings_missing(
        self, validator: ConfigValidator, temp_dir: Path
    ) -> None:
        """Test validating missing settings file."""
        report = validator.validate_settings_yaml(temp_dir / "missing.yaml")
        assert report.valid is True  # Missing is OK (optional)


class TestValidateConfig:
    """Test validate_config function."""

    @pytest.fixture
    def temp_dir(self, tmp_path: Path) -> Path:
        """Create temp directory."""
        return tmp_path

    def test_validate_empty_dir(self, temp_dir: Path) -> None:
        """Test validating empty directory."""
        report = validate_config(temp_dir)
        assert report.valid is True  # No files to validate

    def test_validate_with_valid_files(self, temp_dir: Path) -> None:
        """Test validating with valid files."""
        repos_path = temp_dir / "ecosystem.yaml"
        repos_path.write_text("""
repos:
  - name: test-repo
    path: /tmp/test
""")

        report = validate_config(temp_dir)
        assert report.valid is True
