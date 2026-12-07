"""Models the kernel owns (docs/spec/core.md §3).

Django discovers models through `<app>.models`, so each concrete model is re-exported from the
module that owns its behaviour: `eixnpos/core/sequences.py` holds `NumberSequence` and
`next_number` together, `eixnpos/core/idempotency.py` holds `IdempotencyKey` and `guard`
together, and other apps reach them through those modules.
"""

from eixnpos.core.idempotency import IdempotencyKey
from eixnpos.core.sequences import NumberSequence

__all__ = ["IdempotencyKey", "NumberSequence"]
