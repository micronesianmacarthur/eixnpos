"""Snapshot takings by method onto the close record (PRD §5, decision K3 in close spec §8).

PRD §5's record table lists "Takings by method — Cash, card, cheque, on account — net of voids
and returns" and calls the record "complete enough to regenerate the report without reading live
sales data". The report (§6) prints that table, so the record needs to carry it: a report that
read `session_totals` at download time would change after posting, which K3 forbids.

The column is an ordered JSON list of `{method, tendered, refunded, net, count}` with money as
2dp strings, written once inside the commit transaction from the sales app's revenue view. A
close written before this migration has an empty list; it is immutable history, so it keeps
rendering what it recorded rather than being backfilled from live sales.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("close", "0002_seed_denominations"),
    ]

    operations = [
        migrations.AddField(
            model_name="closerecord",
            name="takings",
            field=models.JSONField(
                default=list,
                help_text=(
                    "Takings by method at close, as an ordered list of "
                    '`{"method", "tendered", "refunded", "net", "count"}` with money as 2dp '
                    "strings; PRD §5's 'takings by method' snapshot, so the report never reads "
                    "a sale (K3)."
                ),
            ),
        ),
    ]
