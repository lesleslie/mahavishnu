"""Harness configuration: one module writes a harness's gateway settings.

See :mod:`mahavishnu.harness.descriptors` for what each harness reads and for
the verified Pax configuration path.
"""

from __future__ import annotations

from .descriptors import (
    CC_MODEL_SLOTS,
    CLAUDE_CODE_HARNESS,
    HarnessDescriptor,
    pax_descriptor,
    write_harness,
)

__all__ = [
    "CC_MODEL_SLOTS",
    "CLAUDE_CODE_HARNESS",
    "HarnessDescriptor",
    "pax_descriptor",
    "write_harness",
]
