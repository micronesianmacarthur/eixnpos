"""Freeze the session's cost of goods sold onto the close record (ADR 0035 §1, close spec §4).

The report gains a costs section — revenue, cost of goods sold and gross profit (close spec
§5.1) — and every figure on it comes from the immutable record alone (decision K3). Revenue is
already the takings rows' net sum and gross profit is `revenue - cogs`, so the only new fact the
record needs is the session's cost of goods sold, which the commit transaction computes through
`sales.services.reporting.session_cogs` and stores with the record.

The column is **nullable and additive**: a close written before this migration carries `NULL`,
and the PDF then prints no costs section at all. `0.00` is a different fact — a closed session
that sold nothing — and prints zeros. Existing rows are never backfilled from live sales: they
are immutable history, and a figure recomputed today would not be the figure the close froze.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("close", "0005_backupdestination"),
    ]

    operations = [
        migrations.AddField(
            model_name="closerecord",
            name="cogs",
            field=models.DecimalField(
                max_digits=12,
                decimal_places=2,
                null=True,
                blank=True,
                help_text=(
                    "Money, 2dp: the session's cost of goods sold, frozen at commit "
                    "(ADR 0035 §1); null on a record written before the costs section existed "
                    "(close spec §5.1)."
                ),
            ),
        ),
    ]
