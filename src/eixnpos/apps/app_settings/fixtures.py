"""The committed reference data App Settings serves (docs/spec/app-settings.md §4).

The timezone list is generated at build time by `manage.py build_timezone_list` and committed;
the currency list is committed ISO 4217 data. Reading them here, once per process, is the whole
runtime behaviour — there is no tzdata parsing and no `Intl.supportedValuesOf`, exactly as spec
§4 requires. The files travel inside the wheel (the §4 card verifies that), so an installed app
does not depend on the source tree.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

#: `src/eixnpos/apps/app_settings/data/`, next to this module in both the source tree and the wheel.
DATA_DIR = Path(__file__).with_name("data")


def _read(name: str) -> dict[str, Any]:
    return json.loads((DATA_DIR / name).read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def timezone_choices() -> tuple[dict[str, str], ...]:
    """The generated `{id, label}` list, in the generated order (spec §4)."""
    return tuple(_read("timezones.json")["timezones"])


@lru_cache(maxsize=1)
def timezone_ids() -> frozenset[str]:
    """The canonical zone ids a localisation submission is validated against (PRD §2.1)."""
    return frozenset(zone["id"] for zone in timezone_choices())


@lru_cache(maxsize=1)
def currency_choices() -> tuple[dict[str, str], ...]:
    """The committed `{code, symbol}` list (PRD §2.2)."""
    return tuple(_read("currencies.json")["currencies"])


@lru_cache(maxsize=1)
def currency_codes() -> frozenset[str]:
    """The ISO 4217 codes a localisation submission is validated against (PRD §2.2)."""
    return frozenset(currency["code"] for currency in currency_choices())
