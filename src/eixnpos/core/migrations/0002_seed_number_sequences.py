"""Seed the five sequence names (docs/spec/core.md §3).

A sequence is a row, not a name in code: `next_number` refuses a name that is not in the table,
and adding a family later is a migration plus a row. Every counter starts at zero, so the first
allocation is 1 and the public number is never 0.
"""

from django.db import migrations

SEQUENCE_NAMES = ("sale", "return", "payment", "session", "adjustment")


def seed_sequence_names(apps, schema_editor):
    """Insert the five rows; `ignore_conflicts` keeps a re-run from failing on the primary key."""
    NumberSequence = apps.get_model("core", "NumberSequence")
    NumberSequence.objects.bulk_create(
        [NumberSequence(name=name, next_value=0) for name in SEQUENCE_NAMES],
        ignore_conflicts=True,
    )


def remove_sequence_names(apps, schema_editor):
    """Reverse: delete the five rows this migration created; the table goes with 0001."""
    NumberSequence = apps.get_model("core", "NumberSequence")
    NumberSequence.objects.filter(name__in=SEQUENCE_NAMES).delete()


class Migration(migrations.Migration):
    dependencies = [("core", "0001_initial")]

    operations = [
        migrations.RunPython(seed_sequence_names, remove_sequence_names),
    ]
