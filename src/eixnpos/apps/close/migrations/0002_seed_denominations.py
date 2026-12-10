"""Seed the US denomination set: coins first, then bills (close spec §1, PRD §2, §Data).

The PRD makes the set reference data, not code: the count sheet is drawn from these rows, and
swapping the set changes the screens without a code change (§18). The values are the coins and
notes in US circulation — 1¢, 5¢, 10¢, 25¢ and 50¢ coins plus the $1 coin, and the $1, $2, $5,
$10, $20, $50 and $100 bills. The $1 coin and the $1 bill are two rows with the same value and
different `kind`, which is exactly why `(value, kind)` is the unique key.

`display_order` puts every coin before every bill (the sheet's rule) and smallest-first inside
each kind; the gap between 60 and 110 leaves room for a coin added later without renumbering the
bills. `version` starts at 1; a face that changes later bumps it, and a close record snapshots
the highest version it counted against (PRD §5).

The reverse removes exactly the seeded rows, so `migrate close zero` on a fresh database leaves
nothing behind. It deletes by `(value, kind)` — the row's identity — rather than by label, so a
relabelled seed is still recognised as the seed.
"""

from decimal import Decimal

from django.db import migrations

#: `(value, kind, label, display_order)` — the seed, in the order the sheet draws it.
DENOMINATIONS = [
    ("0.01", "COIN", "1¢", 10),
    ("0.05", "COIN", "5¢", 20),
    ("0.10", "COIN", "10¢", 30),
    ("0.25", "COIN", "25¢", 40),
    ("0.50", "COIN", "50¢", 50),
    ("1.00", "COIN", "$1 coin", 60),
    ("1.00", "BILL", "$1", 110),
    ("2.00", "BILL", "$2", 120),
    ("5.00", "BILL", "$5", 130),
    ("10.00", "BILL", "$10", 140),
    ("20.00", "BILL", "$20", 150),
    ("50.00", "BILL", "$50", 160),
    ("100.00", "BILL", "$100", 170),
]


def seed(apps, schema_editor):
    """Insert the US set with `is_active` and `version` at their defaults (1 and true)."""
    Denomination = apps.get_model("close", "Denomination")
    Denomination.objects.bulk_create(
        [
            Denomination(
                value=Decimal(value),
                kind=kind,
                label=label,
                display_order=display_order,
                is_active=True,
                version=1,
            )
            for value, kind, label, display_order in DENOMINATIONS
        ]
    )


def unseed(apps, schema_editor):
    """Remove exactly the seeded rows, keyed by `(value, kind)` — the table's identity."""
    Denomination = apps.get_model("close", "Denomination")
    for value, kind, _label, _display_order in DENOMINATIONS:
        Denomination.objects.filter(value=Decimal(value), kind=kind).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("close", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(seed, unseed),
    ]
