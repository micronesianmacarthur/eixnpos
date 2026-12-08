"""The generated zone list and its currency companion (spec §4, §7 row "Zone list").

§7 asks three things of the zone fixture: `Pacific/Pohnpei` is present, `Pacific/Ponape` is not,
and the file carries a tzdata version. The first two are the canonical-versus-link distinction —
`Ponape` is a tzdb link that `Intl.supportedValuesOf` offers and the PRD forbids — and the third
is what makes a rebuild visible. The command is exercised into a temporary path, and the
committed file is compared against that same output so a hand edit or a forgotten rebuild fails
here rather than in the API.

Currencies come from a committed fixture, not from the distribution; these tests prove the
command's verification accepts it and rejects each way it could be wrong.
"""

from importlib import metadata

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from eixnpos.apps.app_settings.management.commands.build_timezone_list import (
    data_dir,
    dump,
    verify_currencies,
)

COMMITTED_TIMEZONES = data_dir() / "timezones.json"
COMMITTED_CURRENCIES = data_dir() / "currencies.json"


def load(path):
    import json

    return json.loads(path.read_text(encoding="utf-8"))


def test_command_writes_canonical_zones_to_any_path(tmp_path):
    output = tmp_path / "timezones.json"

    call_command("build_timezone_list", output=output)

    document = load(output)
    ids = [row["id"] for row in document["timezones"]]
    assert "Pacific/Pohnpei" in ids
    assert "Pacific/Ponape" not in ids
    assert document["tzdata_version"] == metadata.version("tzdata")
    assert document["tzdata_version"]
    assert document["iana_version"]
    assert len(ids) == len(set(ids))
    labels = [row["label"] for row in document["timezones"]]
    assert len(labels) == len(ids)
    assert all(label.strip() for label in labels)


def test_committed_fixture_is_what_the_command_produces(tmp_path):
    output = tmp_path / "timezones.json"

    call_command("build_timezone_list", output=output)

    assert output.read_text(encoding="utf-8") == COMMITTED_TIMEZONES.read_text(encoding="utf-8")


def test_committed_fixture_passes_check():
    call_command("build_timezone_list", check=True)


def test_check_refuses_a_stale_fixture(tmp_path):
    output = tmp_path / "timezones.json"
    output.write_text(dump({"timezones": []}), encoding="utf-8")

    with pytest.raises(CommandError, match="stale"):
        call_command("build_timezone_list", output=output, check=True)


def test_committed_currency_fixture_is_well_formed():
    document = load(COMMITTED_CURRENCIES)

    verify_currencies(document)

    symbols = {row["code"]: row["symbol"] for row in document["currencies"]}
    assert symbols["USD"] == "$"
    assert symbols["EUR"] == "€"
    assert symbols["GBP"] == "£"


@pytest.mark.parametrize(
    "mutate",
    [
        pytest.param(lambda doc: doc.pop("currencies"), id="no-list"),
        pytest.param(lambda doc: doc["currencies"].append({"code": "usd"}), id="lowercase-code"),
        pytest.param(lambda doc: doc["currencies"].append({"code": "ZZZ"}), id="no-symbol"),
        pytest.param(
            lambda doc: doc["currencies"].append({"code": "USD", "symbol": "$"}),
            id="duplicate",
        ),
        pytest.param(
            lambda doc: doc["currencies"].__setitem__(
                slice(None), [row for row in doc["currencies"] if row["code"] != "EUR"]
            ),
            id="missing-required",
        ),
        pytest.param(
            lambda doc: doc["currencies"].reverse(),
            id="unsorted",
        ),
    ],
)
def test_currency_verification_rejects_a_broken_fixture(mutate):
    document = load(COMMITTED_CURRENCIES)
    mutate(document)

    with pytest.raises(ValueError):
        verify_currencies(document)
