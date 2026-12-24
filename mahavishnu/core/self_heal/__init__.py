"""Three-layer self-heal protocol (Spec #4, Phase 2).

Public surface:

- L1 (transient retry): ``l1_retry`` decorator-like async function with
  bounded attempts and exponential backoff. Raises ``L1RetryExhaustedError``
  when the budget is spent.
- L2 (no-op): ``L2Noop`` is a deterministic pass-through. The marker
  string is the regression pin that downstream callers depend on.
- L3 (rule extraction): ``extract_rule`` summarises a failure; the
  ``RuleStore`` is the in-memory v0 audit log. MCP wiring follows
  when the ``self_heal_audit_log`` table is unblocked.
- Durable heal records: ``HealRecord`` / ``HealRecordStore`` write what
  the heal loop healed to a locked JSON file under ``STATE_DIR``
  (``self_heal/heal_records.json``). They are separate from the
  in-memory L3 rules and do not require the blocked
  ``self_heal_audit_log`` table.

Substrate status: ``sql_blocked`` for the L3 rule table; L3 rules are
in-memory only, while heal records are durable through the local locked
JSON store.
"""

from __future__ import annotations

from mahavishnu.core.self_heal.l1_retry import (
    L1RetryExhaustedError,
    l1_retry,
)
from mahavishnu.core.self_heal.l2_noop import L2Noop
from mahavishnu.core.self_heal.l3_rule_store import (
    RuleRecord,
    RuleStore,
    apply_rule,
    extract_rule,
    record_rule,
)
from mahavishnu.core.self_heal.record_store import (
    HealRecord,
    HealRecordStore,
    make_heal_record_id,
)

__all__ = [
    "HealRecord",
    "HealRecordStore",
    "L1RetryExhaustedError",
    "L2Noop",
    "RuleRecord",
    "RuleStore",
    "apply_rule",
    "extract_rule",
    "l1_retry",
    "make_heal_record_id",
    "record_rule",
]
