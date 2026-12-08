"""Seed the settings singleton and the two zero-rated tax categories (spec §1, §7 "Seed").

The singleton exists from install, so no screen ever handles "settings do not exist yet" (PRD
"Data and audit requirements"), and it carries the neutral values a shop can trade on the day it
is installed: `MY STORE` is a placeholder the first-run card or the Business info tab replaces —
never the project name (`docs/base.md` "Identity on documents").

`STANDARD` and `EXEMPT` are both **0%** because the v1 shop is in Micronesia, which levies no
sales tax (PRD §3). They are real versioned rows rather than code constants, so the day a rate
applies it is a new `effective_from` row and no posted sale has to be recalculated.

Historical models carry no `TaxCategory.save()` override, which is why the names below are
written already uppercased — the stored form the model enforces on every other write path.
"""

from datetime import date
from decimal import Decimal

from django.db import migrations

BUSINESS_NAME = "MY STORE"
PHONE = "—"
TIMEZONE = "Pacific/Pohnpei"
CURRENCY = "USD"
TAX_CATEGORIES = ("STANDARD", "EXEMPT")
#: Predates the shop's first trading day, so every sale date resolves to the seeded version.
RATE_EFFECTIVE_FROM = date(2000, 1, 1)
SEED_REASON = "Installed default: Micronesia levies no sales tax (PRD §3)."


def seed(apps, schema_editor):
    """Insert the singleton row and a 0% rate version for each seeded category."""
    StoreSettings = apps.get_model("app_settings", "StoreSettings")
    TaxCategory = apps.get_model("app_settings", "TaxCategory")
    TaxRate = apps.get_model("app_settings", "TaxRate")

    StoreSettings.objects.bulk_create(
        [
            StoreSettings(
                pk=1,
                business_name=BUSINESS_NAME,
                phone=PHONE,
                timezone=TIMEZONE,
                currency=CURRENCY,
                default_margin=Decimal("30"),
                default_credit_limit=Decimal("100"),
                idle_timeout_minutes=15,
                theme_default="LIGHT",
                version=1,
            )
        ],
        ignore_conflicts=True,
    )

    TaxCategory.objects.bulk_create(
        [TaxCategory(name=name) for name in TAX_CATEGORIES],
        ignore_conflicts=True,
    )
    categories = TaxCategory.objects.in_bulk(field_name="name")
    TaxRate.objects.bulk_create(
        [
            TaxRate(
                category=categories[name],
                rate=Decimal("0"),
                effective_from=RATE_EFFECTIVE_FROM,
                created_by=None,  # no account exists at install; null means "seeded"
                reason=SEED_REASON,
            )
            for name in TAX_CATEGORIES
        ],
        ignore_conflicts=True,
    )


def remove_seed(apps, schema_editor):
    """Reverse: the seeded rates, then their categories, then the singleton row.

    Only the rows this migration wrote are removed. Rates first because `TaxRate.category` is
    `PROTECT`; a category an operator created is left alone either way. Reversing after real use
    fails loudly if an audit entry still points at the singleton, and that is correct — history
    is not a seed.
    """
    StoreSettings = apps.get_model("app_settings", "StoreSettings")
    TaxCategory = apps.get_model("app_settings", "TaxCategory")
    TaxRate = apps.get_model("app_settings", "TaxRate")

    TaxRate.objects.filter(
        category__name__in=TAX_CATEGORIES,
        effective_from=RATE_EFFECTIVE_FROM,
    ).delete()
    TaxCategory.objects.filter(name__in=TAX_CATEGORIES).delete()
    StoreSettings.objects.filter(pk=1).delete()


class Migration(migrations.Migration):
    dependencies = [("app_settings", "0001_initial")]

    operations = [
        migrations.RunPython(seed, remove_seed),
    ]
