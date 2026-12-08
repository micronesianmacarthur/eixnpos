"""Generate the committed timezone fixture (spec §4; PRD §2.1; spec §7 row "Zone list").

The zone list is a build artifact, never a runtime parse: this command reads the pinned
`tzdata` distribution once and writes `app_settings/data/timezones.json`, which the API serves.
The file stamps both the distribution version (`tzdata_version`, what `pyproject.toml` pins) and
the IANA release (`iana_version`, what the fixture was cut from), so a rebuild that changes the
list cannot land without a visible version change.

Canonical zones only. IANA's `zone1970.tab` lists zones whose civil time has agreed since 1970
and never lists a link, which is why the spec names it. It omits zones that agree with another
zone since 1970, and `Pacific/Pohnpei` — this install's own zone — is one of them; taking the tab
alone would produce a list the configured default fails to validate against. `zone.tab` is the
same kind of canonical, link-free table and does include those pre-1970 distinctions, so it is
the set that is written; `zone1970.tab` is still parsed and required to be a subset of it, which
makes a malformed distribution fail loudly instead of silently shrinking the list.

`zone.tab` entry names are the ids; the label is the id made readable (underscores become
spaces), which stays unique and never invents a city name the data does not carry.

The same command verifies `data/currencies.json` instead of deriving it: ISO 4217 publishes no
symbol table, and there is no runtime source for symbols in the dependency set, so the fixture
is committed and this command only proves it is well formed.

Usage:
    manage.py build_timezone_list              # rewrite the committed fixture
    manage.py build_timezone_list --check      # fail if the committed fixture is stale
"""

from __future__ import annotations

import json
import re
from importlib import metadata
from pathlib import Path
from typing import Any

import tzdata
from django.apps import apps
from django.core.management.base import BaseCommand, CommandError

TZDATA_PACKAGE = "tzdata"
ZONE1970_TAB = "zone1970.tab"
ZONE_TAB = "zone.tab"
CURRENCIES_FILE = "currencies.json"
TIMEZONES_FILE = "timezones.json"

CURRENCY_CODE = re.compile(r"[A-Z]{3}\Z")
REQUIRED_CURRENCIES = frozenset({"USD", "EUR", "GBP", "JPY"})
MIN_CURRENCIES = 150


def data_dir() -> Path:
    """The app's committed data directory — the only place these fixtures live."""
    return Path(apps.get_app_config("app_settings").path) / "data"


def read_tab(path: Path) -> list[tuple[str, str, str]]:
    """Parse an IANA zone tab into `(countries, zone, comment)` rows.

    Both tabs are tab-separated with `#` comments; the comment column is absent when the zone
    is the only one for its countries, so it is normalised to the empty string.
    """
    rows: list[tuple[str, str, str]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) < 3:
            raise CommandError(f"{path.name} has a malformed row: {line!r}")
        rows.append((parts[0], parts[2], parts[3] if len(parts) > 3 else ""))
    return rows


def canonical_zones(zoneinfo_dir: Path) -> list[tuple[str, str, str]]:
    """The canonical zone rows to publish, in the distribution's own order.

    `zone.tab` is the canonical, link-free table that also carries zones omitted from
    `zone1970.tab` because they have agreed with another zone since 1970 (see the module
    docstring). `zone1970.tab` must be a subset of it; anything else is a broken distribution.
    """
    zone70 = read_tab(zoneinfo_dir / ZONE1970_TAB)
    zone_tab = read_tab(zoneinfo_dir / ZONE_TAB)
    zone70_names = {zone for _, zone, _ in zone70}
    tab_names = {zone for _, zone, _ in zone_tab}
    missing = sorted(zone70_names - tab_names)
    if missing:
        raise CommandError(f"{ZONE1970_TAB} names zones missing from {ZONE_TAB}: {missing}")
    if len(tab_names) != len(zone_tab):
        raise CommandError(f"{ZONE_TAB} lists a zone twice")
    return zone_tab


def build_payload(zoneinfo_dir: Path) -> dict[str, Any]:
    """The exact document written to `timezones.json`; `--check` compares against this."""
    rows = canonical_zones(zoneinfo_dir)
    timezones = []
    labels: set[str] = set()
    for _, zone, _ in rows:
        label = zone.replace("_", " ")
        if label in labels:
            raise CommandError(f"{ZONE_TAB} yields duplicate label {label!r}")
        labels.add(label)
        timezones.append({"id": zone, "label": label})
    return {
        "tzdata_version": metadata.version(TZDATA_PACKAGE),
        "iana_version": tzdata.IANA_VERSION,
        "source": f"tzdata {ZONE1970_TAB} and {ZONE_TAB}",
        "timezones": timezones,
    }


def verify_currencies(document: object) -> None:
    """Prove the committed currency fixture is well formed (spec §4 options payload).

    There is no runtime source for ISO 4217 symbols, so the fixture is data, not output; this
    checks its shape, its uniqueness and the anchors a shop install must be able to use, and
    raises `ValueError` with the first problem rather than repairing anything.
    """
    if not isinstance(document, dict):
        raise ValueError("the document is not a JSON object")
    rows = document.get("currencies")
    if not isinstance(rows, list):
        raise ValueError("`currencies` is not a list")
    if len(rows) < MIN_CURRENCIES:
        raise ValueError(f"`currencies` has {len(rows)} entries, fewer than {MIN_CURRENCIES}")
    codes: set[str] = set()
    for index, row in enumerate(rows):
        if not isinstance(row, dict) or set(row) != {"code", "symbol"}:
            raise ValueError(f"currencies[{index}] is not exactly {{code, symbol}}")
        code, symbol = row["code"], row["symbol"]
        if not isinstance(code, str) or not CURRENCY_CODE.fullmatch(code):
            raise ValueError(f"currencies[{index}].code is not an ISO 4217 code: {code!r}")
        if not isinstance(symbol, str) or not symbol.strip():
            raise ValueError(f"currencies[{index}].symbol is empty")
        if code in codes:
            raise ValueError(f"currency {code} appears twice")
        codes.add(code)
    missing = sorted(REQUIRED_CURRENCIES - codes)
    if missing:
        raise ValueError(f"currencies are missing required codes: {missing}")
    if [row["code"] for row in rows] != sorted(row["code"] for row in rows):
        raise ValueError("currencies are not sorted by code")


def dump(document: dict[str, Any]) -> str:
    return json.dumps(document, ensure_ascii=False, indent=2) + "\n"


class Command(BaseCommand):
    help = "Regenerate app_settings/data/timezones.json from the pinned tzdata (spec §4)."

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "--output",
            type=Path,
            default=None,
            help="Write here instead of the committed app_settings/data/timezones.json.",
        )
        parser.add_argument(
            "--check",
            action="store_true",
            help="Fail if the committed fixture differs from what would be generated now.",
        )

    def handle(self, *args: object, **options: object) -> None:
        output: Path = options["output"] or data_dir() / TIMEZONES_FILE
        currencies_path = data_dir() / CURRENCIES_FILE

        try:
            verify_currencies(json.loads(currencies_path.read_text(encoding="utf-8")))
        except FileNotFoundError as exc:
            raise CommandError(f"{currencies_path} is missing") from exc
        except ValueError as exc:
            raise CommandError(f"{currencies_path} is malformed: {exc}") from exc

        payload = build_payload(Path(tzdata.__file__).parent / "zoneinfo")
        rendered = dump(payload)
        summary = (
            f"{len(payload['timezones'])} zones, tzdata {payload['tzdata_version']} "
            f"(IANA {payload['iana_version']})"
        )

        if options["check"]:
            if not output.exists():
                raise CommandError(f"{output} does not exist; run the command without --check")
            if output.read_text(encoding="utf-8") != rendered:
                raise CommandError(f"{output} is stale; run the command without --check")
            self.stdout.write(self.style.SUCCESS(f"{output} is up to date: {summary}"))
            return

        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(rendered, encoding="utf-8")
        self.stdout.write(self.style.SUCCESS(f"Wrote {output}: {summary}"))
