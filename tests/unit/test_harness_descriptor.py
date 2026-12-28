"""Tests for the harness descriptor module.

req: REQ-ROUTING-016

One module writes a harness's gateway base URL, auth token and model slots:
:func:`mahavishnu.harness.descriptors.write_harness`. The descriptor it writes
through is the one the retired gateway package's ``models.py`` used to define;
Plan #9 Task 9 deleted that package, so this is the only definition left.

Plan: ``docs/plans/2026-11-28-native-llm-routing-service-implementation.md``
(Task 16).
"""

from __future__ import annotations

import dataclasses
import json
import logging
from pathlib import Path
import stat
from typing import Any

import pytest

from mahavishnu.core.errors import ConfigurationError, ValidationError
from mahavishnu.harness import descriptors
from mahavishnu.harness.descriptors import (
    CC_MODEL_SLOTS,
    CLAUDE_CODE_HARNESS,
    NATIVE_GATEWAY_ORIGIN,
    HarnessDescriptor,
    pax_descriptor,
    write_harness,
)

#: Native-gateway base URLs. Nothing listens on them; these tests write files.
CLAUDE_GATEWAY_URL = f"{NATIVE_GATEWAY_ORIGIN}/anthropic"
PAX_GATEWAY_URL = f"{NATIVE_GATEWAY_ORIGIN}/v1"
TOKEN = "sk-gateway-TEST-token"


def _claude(tmp_path: Path) -> HarnessDescriptor:
    """The transitional Claude descriptor, pointed at a temp settings file."""
    return dataclasses.replace(
        CLAUDE_CODE_HARNESS, settings_path=tmp_path / "settings.json"
    )


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


# --------------------------------------------------------------------------
# the plan's failing-first test
# --------------------------------------------------------------------------


def test_harness_points_at_the_native_gateway(tmp_path: Path) -> None:
    """The harness descriptors point at the native gateway, not a dead port."""
    claude = _claude(tmp_path)
    pax = pax_descriptor(tmp_path)

    write_harness(claude, CLAUDE_GATEWAY_URL, TOKEN)
    write_harness(pax, PAX_GATEWAY_URL, TOKEN)

    env = _read_json(claude.settings_path)["env"]
    assert env["ANTHROPIC_BASE_URL"] == f"{NATIVE_GATEWAY_ORIGIN}/anthropic"
    assert f'OPENAI_BASE_URL="{PAX_GATEWAY_URL}"' in pax.settings_path.read_text(
        encoding="utf-8"
    )


def test_harness_rollback_is_a_direct_provider_base_url(tmp_path: Path) -> None:
    """Rollback is a single base-URL change back to the direct provider."""
    descriptor = _claude(tmp_path)
    write_harness(descriptor, "https://api.minimax.io/anthropic", TOKEN)

    env = _read_json(descriptor.settings_path)["env"]
    assert env["ANTHROPIC_BASE_URL"] == "https://api.minimax.io/anthropic"


def test_descriptor_writes_base_url_and_slots(tmp_path: Path) -> None:
    """One module writes the base URL and the three model slots."""
    descriptor = _claude(tmp_path)

    write_harness(descriptor, CLAUDE_GATEWAY_URL, TOKEN)

    env = _read_json(descriptor.settings_path)["env"]
    assert env["ANTHROPIC_BASE_URL"] == CLAUDE_GATEWAY_URL
    assert env["ANTHROPIC_AUTH_TOKEN"] == TOKEN
    assert (
        env["ANTHROPIC_DEFAULT_OPUS_MODEL"]
        == CC_MODEL_SLOTS["ANTHROPIC_DEFAULT_OPUS_MODEL"]
    )
    assert (
        env["ANTHROPIC_DEFAULT_SONNET_MODEL"]
        == CC_MODEL_SLOTS["ANTHROPIC_DEFAULT_SONNET_MODEL"]
    )
    assert (
        env["ANTHROPIC_DEFAULT_HAIKU_MODEL"]
        == CC_MODEL_SLOTS["ANTHROPIC_DEFAULT_HAIKU_MODEL"]
    )


# --------------------------------------------------------------------------
# the transitional Claude descriptor
# --------------------------------------------------------------------------


def test_transitional_claude_descriptor_is_the_moved_one() -> None:
    """The descriptor and its slot map moved out of bifrost unchanged.

    The ids are the Bifrost-era ones (Plan #9 §4.5). They are transitional
    protocol-regression support for ``terminal-claude`` only.
    """
    assert CC_MODEL_SLOTS == {
        "ANTHROPIC_DEFAULT_OPUS_MODEL": "MiniMax-M4",
        "ANTHROPIC_DEFAULT_SONNET_MODEL": "MiniMax-M3.1-Flash",
        "ANTHROPIC_DEFAULT_HAIKU_MODEL": "MiniMax-M3.1-Flash",
    }
    assert CLAUDE_CODE_HARNESS.label == "Claude Code"
    assert CLAUDE_CODE_HARNESS.settings_path == (
        Path.home() / ".claude" / "settings.json"
    )
    assert CLAUDE_CODE_HARNESS.base_url_key == "ANTHROPIC_BASE_URL"
    assert CLAUDE_CODE_HARNESS.auth_token_key == "ANTHROPIC_AUTH_TOKEN"
    assert CLAUDE_CODE_HARNESS.custom_headers_key == "ANTHROPIC_CUSTOM_HEADERS"
    assert CLAUDE_CODE_HARNESS.model_slots is CC_MODEL_SLOTS
    assert CLAUDE_CODE_HARNESS.settings_format == "json-env"


def test_the_module_offers_no_other_harness() -> None:
    """Forward scope is Pax plus transitional Claude; no Qwen/Codex descriptor."""
    harness_names = [name for name in dir(descriptors) if name.endswith("_HARNESS")]
    assert harness_names == ["CLAUDE_CODE_HARNESS"]


def test_write_preserves_everything_it_does_not_own(tmp_path: Path) -> None:
    descriptor = _claude(tmp_path)
    descriptor.settings_path.write_text(
        json.dumps(
            {
                "model": "opus",
                "env": {
                    "ANTHROPIC_BASE_URL": "https://api.minimax.io/anthropic",
                    "ANTHROPIC_CUSTOM_HEADERS": "X-Other: keepme",
                    "API_TIMEOUT_MS": "3000000",
                    "ANTHROPIC_DEFAULT_SONNET_MODEL": "claude-sonnet-5-5",
                },
            }
        ),
        encoding="utf-8",
    )

    write_harness(descriptor, CLAUDE_GATEWAY_URL, TOKEN)

    settings = _read_json(descriptor.settings_path)
    assert settings["model"] == "opus"
    env = settings["env"]
    assert env["API_TIMEOUT_MS"] == "3000000"
    assert env["ANTHROPIC_CUSTOM_HEADERS"] == "X-Other: keepme"
    assert env["ANTHROPIC_BASE_URL"] == CLAUDE_GATEWAY_URL
    assert env["ANTHROPIC_AUTH_TOKEN"] == TOKEN
    assert (
        env["ANTHROPIC_DEFAULT_SONNET_MODEL"]
        == CC_MODEL_SLOTS["ANTHROPIC_DEFAULT_SONNET_MODEL"]
    )


def test_write_does_not_touch_the_custom_headers_key(tmp_path: Path) -> None:
    """The native gateway needs no ``x-bf-route`` header; the token has its key."""
    descriptor = _claude(tmp_path)

    write_harness(descriptor, CLAUDE_GATEWAY_URL, TOKEN)

    assert "ANTHROPIC_CUSTOM_HEADERS" not in _read_json(descriptor.settings_path)["env"]


def test_write_skips_the_token_when_the_harness_has_no_token_key(
    tmp_path: Path,
) -> None:
    descriptor = dataclasses.replace(_claude(tmp_path), auth_token_key=None)

    write_harness(descriptor, CLAUDE_GATEWAY_URL, TOKEN)

    env = _read_json(descriptor.settings_path)["env"]
    assert set(env) == {"ANTHROPIC_BASE_URL", *CC_MODEL_SLOTS}


@pytest.mark.parametrize("kind", ["claude", "pax"])
def test_write_creates_a_private_file_when_none_exists(
    tmp_path: Path, kind: str
) -> None:
    """A file that holds a token is created readable only by its owner."""
    if kind == "claude":
        descriptor = dataclasses.replace(
            CLAUDE_CODE_HARNESS, settings_path=tmp_path / "nested" / "settings.json"
        )
        url = CLAUDE_GATEWAY_URL
    else:
        descriptor = pax_descriptor(tmp_path / "nested")
        url = PAX_GATEWAY_URL

    write_harness(descriptor, url, TOKEN)

    assert stat.S_IMODE(descriptor.settings_path.stat().st_mode) == 0o600


def test_write_leaves_an_existing_file_mode_alone(tmp_path: Path) -> None:
    descriptor = _claude(tmp_path)
    descriptor.settings_path.write_text("{}", encoding="utf-8")
    descriptor.settings_path.chmod(0o640)

    write_harness(descriptor, CLAUDE_GATEWAY_URL, TOKEN)

    assert stat.S_IMODE(descriptor.settings_path.stat().st_mode) == 0o640


# --------------------------------------------------------------------------
# refusals: nothing is written when the request cannot be honoured
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "base_url",
    ["127.0.0.1:8080", "ftp://gateway/v1", "", "http://", "http://host/v1\nX=1"],
)
def test_write_rejects_a_base_url_no_client_could_use(
    tmp_path: Path, base_url: str
) -> None:
    for descriptor in (_claude(tmp_path / "claude"), pax_descriptor(tmp_path / "pax")):
        with pytest.raises(ValidationError):
            write_harness(descriptor, base_url, TOKEN)
        assert not descriptor.settings_path.exists()
    assert list(tmp_path.iterdir()) == []


def test_write_rejects_an_empty_token(tmp_path: Path) -> None:
    descriptor = _claude(tmp_path)

    with pytest.raises(ValidationError):
        write_harness(descriptor, CLAUDE_GATEWAY_URL, "")

    assert not descriptor.settings_path.exists()


def test_write_rejects_an_empty_model_slot(tmp_path: Path) -> None:
    descriptor = dataclasses.replace(
        _claude(tmp_path), model_slots={"ANTHROPIC_DEFAULT_OPUS_MODEL": ""}
    )

    with pytest.raises(ValidationError):
        write_harness(descriptor, CLAUDE_GATEWAY_URL, TOKEN)

    assert not descriptor.settings_path.exists()


def test_write_rejects_a_descriptor_whose_keys_collide(tmp_path: Path) -> None:
    descriptor = dataclasses.replace(
        _claude(tmp_path), auth_token_key="ANTHROPIC_BASE_URL"
    )

    with pytest.raises(ValidationError):
        write_harness(descriptor, CLAUDE_GATEWAY_URL, TOKEN)

    assert not descriptor.settings_path.exists()


def test_write_refuses_a_settings_file_it_cannot_parse(tmp_path: Path) -> None:
    descriptor = _claude(tmp_path)
    descriptor.settings_path.write_text("{not json", encoding="utf-8")

    with pytest.raises(ConfigurationError):
        write_harness(descriptor, CLAUDE_GATEWAY_URL, TOKEN)

    assert descriptor.settings_path.read_text(encoding="utf-8") == "{not json"


def test_write_refuses_a_non_object_env_block(tmp_path: Path) -> None:
    descriptor = _claude(tmp_path)
    descriptor.settings_path.write_text('{"env": []}', encoding="utf-8")

    with pytest.raises(ConfigurationError):
        write_harness(descriptor, CLAUDE_GATEWAY_URL, TOKEN)

    assert _read_json(descriptor.settings_path) == {"env": []}


def test_write_refuses_a_settings_file_it_cannot_decode(tmp_path: Path) -> None:
    descriptor = _claude(tmp_path)
    descriptor.settings_path.write_bytes(b"\xff\xfe not json")

    with pytest.raises(ConfigurationError):
        write_harness(descriptor, CLAUDE_GATEWAY_URL, TOKEN)

    assert descriptor.settings_path.read_bytes() == b"\xff\xfe not json"


# --------------------------------------------------------------------------
# observability
# --------------------------------------------------------------------------


def test_write_logs_the_harness_and_never_the_token(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger=descriptors.__name__)
    descriptor = _claude(tmp_path)

    write_harness(descriptor, CLAUDE_GATEWAY_URL, TOKEN)

    records = [
        record
        for record in caplog.records
        if record.getMessage() == "routing.harness.configured"
    ]
    assert len(records) == 1
    assert records[0].harness == "Claude Code"  # ty: ignore[missing-attribute]
    assert records[0].base_url == CLAUDE_GATEWAY_URL  # ty: ignore[missing-attribute]
    assert records[0].model_slots == CC_MODEL_SLOTS  # ty: ignore[missing-attribute]
    assert TOKEN not in caplog.text


# --------------------------------------------------------------------------
# the Pax configuration path
# --------------------------------------------------------------------------


def test_pax_descriptor_names_the_launch_directory_dotenv(tmp_path: Path) -> None:
    """Installed Pax reads provider env vars, and a launch-directory ``.env``."""
    descriptor = pax_descriptor(tmp_path)

    assert descriptor.label == "Pax"
    assert descriptor.settings_path == tmp_path / ".env"
    assert descriptor.base_url_key == "OPENAI_BASE_URL"
    assert descriptor.auth_token_key == "OPENAI_API_KEY"
    assert descriptor.custom_headers_key is None
    assert descriptor.model_slots == {}
    assert descriptor.settings_format == "dotenv"


def test_pax_write_puts_the_gateway_keys_in_the_dotenv_file(tmp_path: Path) -> None:
    descriptor = pax_descriptor(tmp_path)

    write_harness(descriptor, PAX_GATEWAY_URL, TOKEN)

    assert descriptor.settings_path.read_text(encoding="utf-8") == (
        f'OPENAI_BASE_URL="{PAX_GATEWAY_URL}"\nOPENAI_API_KEY="{TOKEN}"\n'
    )


def test_pax_write_preserves_other_lines_and_replaces_our_keys(
    tmp_path: Path,
) -> None:
    descriptor = pax_descriptor(tmp_path)
    descriptor.settings_path.write_text(
        "# gateway for the worker\n"
        "PAX_MODEL=minimax:MiniMax-M4\n"
        "OPENAI_BASE_URL=https://api.example/v1\n"
        "\n"
        "export OTHER=1\n",
        encoding="utf-8",
    )

    write_harness(descriptor, PAX_GATEWAY_URL, TOKEN)

    lines = descriptor.settings_path.read_text(encoding="utf-8").split("\n")
    assert "# gateway for the worker" in lines
    assert "PAX_MODEL=minimax:MiniMax-M4" in lines
    assert "export OTHER=1" in lines
    assert [line for line in lines if line.startswith("OPENAI_BASE_URL=")] == [
        f'OPENAI_BASE_URL="{PAX_GATEWAY_URL}"'
    ]


def test_pax_write_keeps_the_line_endings_of_other_lines(tmp_path: Path) -> None:
    descriptor = pax_descriptor(tmp_path)
    descriptor.settings_path.write_bytes(b"# keep\r\nPAX_MODEL=minimax:MiniMax-M4\r\n")

    write_harness(descriptor, PAX_GATEWAY_URL, TOKEN)

    assert descriptor.settings_path.read_bytes() == (
        b"# keep\r\nPAX_MODEL=minimax:MiniMax-M4\r\n"
        + f'OPENAI_BASE_URL="{PAX_GATEWAY_URL}"\nOPENAI_API_KEY="{TOKEN}"\n'.encode()
    )


def test_pax_write_escapes_a_value_dotenv_would_mangle(tmp_path: Path) -> None:
    descriptor = pax_descriptor(tmp_path)
    token = 'a"b\\c\td'

    write_harness(descriptor, PAX_GATEWAY_URL, token)

    assert descriptor.settings_path.read_text(encoding="utf-8") == (
        f'OPENAI_BASE_URL="{PAX_GATEWAY_URL}"\nOPENAI_API_KEY="a\\"b\\\\c\\td"\n'
    )


def test_pax_write_round_trips_through_python_dotenv(tmp_path: Path) -> None:
    """Pax loads the file with ``load_dotenv``; the values must survive that."""
    dotenv = pytest.importorskip("dotenv")
    descriptor = pax_descriptor(tmp_path)
    descriptor.settings_path.write_text(
        "PAX_MODEL=minimax:MiniMax-M4\n", encoding="utf-8"
    )
    token = 'a"b\\c\td'

    write_harness(descriptor, PAX_GATEWAY_URL, token)

    values = dotenv.dotenv_values(descriptor.settings_path)
    assert values["OPENAI_BASE_URL"] == PAX_GATEWAY_URL
    assert values["OPENAI_API_KEY"] == token
    assert values["PAX_MODEL"] == "minimax:MiniMax-M4"


def test_pax_write_refuses_a_value_dotenv_would_expand(tmp_path: Path) -> None:
    """``load_dotenv`` interpolates ``${NAME}`` and offers no escape for it."""
    descriptor = pax_descriptor(tmp_path)
    descriptor.settings_path.write_text(
        "OPENAI_BASE_URL=https://api.example/v1\n", encoding="utf-8"
    )

    with pytest.raises(ValidationError):
        write_harness(descriptor, PAX_GATEWAY_URL, "pre${HOME}post")

    assert descriptor.settings_path.read_text(encoding="utf-8") == (
        "OPENAI_BASE_URL=https://api.example/v1\n"
    )


# --------------------------------------------------------------------------
# one home for the descriptor
# --------------------------------------------------------------------------


def test_the_descriptor_has_a_single_home() -> None:
    """No second copy of the dataclass or the slot map.

    The retired gateway package used to subclass this descriptor and re-export
    the slot map; Plan #9 Task 9 deleted it, so nothing may define a second
    copy again.
    """
    import mahavishnu.harness.descriptors as descriptors_module

    assert descriptors_module.CC_MODEL_SLOTS is CC_MODEL_SLOTS
    assert descriptors_module.HarnessDescriptor is HarnessDescriptor
