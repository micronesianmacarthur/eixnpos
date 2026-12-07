"""Models the kernel owns (docs/spec/core.md §3).

Django discovers models through `<app>.models`, so the kernel's one concrete model is re-exported
from the module that owns its behaviour: `eixnpos/core/sequences.py` holds `NumberSequence` and
`next_number` together, and other apps reach the counter through `core.sequences`.
"""

from eixnpos.core.sequences import NumberSequence

__all__ = ["NumberSequence"]
