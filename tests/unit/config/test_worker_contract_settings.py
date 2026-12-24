from __future__ import annotations

from pathlib import Path

import yaml


# req: REQ-DEAD-002 -- a YAML key removed when its only consumer was a test
def test_worker_contract_settings_removed() -> None:
    """``worker_contract`` was a test-only block with no runtime reader."""
    cfg = yaml.safe_load(Path("settings/mahavishnu.yaml").read_text(encoding="utf-8"))
    assert "worker_contract" not in cfg
