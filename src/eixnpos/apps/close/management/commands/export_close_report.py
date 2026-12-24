"""Write the accountant's JSON file for a closed session again (close spec §4 step 9, §5.2).

The retry the failure sentence points at. A committed close already tried to write
`<export directory>/reports/accounting/01-raw/close-S-000012.json`; when that attempt failed — an
unwritable or missing directory, a full disk — the session is still closed and its record still
written, and this command is how the file arrives without touching either.

What it does, per record:

1. **build the document from the record alone** (decision K3), so a retry writes the same bytes
   the first attempt would have written;
2. **write it** into the export directory in force, through a temporary file and `os.replace`;
3. **record the outcome** on the record's one `CloseReportFile` row — `WRITTEN`, or `FAILED` with
   the sentence, replacing whatever was there. A record that is `WRITTEN` now answers `null` to
   `RecordRowSerializer.report_file_error`, so the notice on the screen clears.

`<session>` is the trading session's **id** — the key the register's routes take (spec §3.1), not
the `S-000012` reference the report prints. `--all` covers every record **without a `WRITTEN`
row**: a failed retry, and a close whose write never ran or was never recorded.

The exit status is the operator's signal, like `backup_database`'s: non-zero when anything still
could not be written, so a script around it notices.

Usage:
    manage.py export_close_report 12           # one session, by id
    manage.py export_close_report --all        # every record without a WRITTEN file
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError
from django.db.models import Q

from eixnpos.apps.close.models import CloseRecord, CloseReportStatus
from eixnpos.apps.close.services import report


class Command(BaseCommand):
    """Rewrite one failed record's file, or every record's that has none written (§5.2)."""

    help = "Write the accountant's JSON file for a close record and record its outcome (spec §5.2)."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument(
            "session",
            nargs="?",
            default=None,
            help="The trading session's id whose report file to write (e.g. 12).",
        )
        parser.add_argument(
            "--all",
            action="store_true",
            dest="every_record",
            help="Every record without a WRITTEN file, newest first.",
        )

    def handle(self, *args: object, **options: object) -> None:
        if options["every_record"]:
            if options["session"] is not None:
                raise CommandError("name one session or --all, not both")
            records = list(_pending())
        else:
            if options["session"] is None:
                raise CommandError("name a session id, or --all for every record without a file")
            records = [_record(options["session"])]

        written, failed = _write_each(records, out=self.stdout.write)
        self.stdout.write(f"{written} written, {failed} not written")
        if failed:
            raise CommandError(
                f"{failed} of {written + failed} accountant's file(s) could not be written"
            )


def _pending() -> Any:
    """Every record without a `WRITTEN` row: no row at all, or a `FAILED` one (spec §5.2).

    Written as an explicit `OR` over the reverse one-to-one rather than `exclude(status=…)`: an
    excluded left join would drop the records with *no* row, which are exactly half of what `--all`
    is for.
    """
    return (
        CloseRecord.objects.select_related("session")
        .filter(Q(report_file__isnull=True) | Q(report_file__status=CloseReportStatus.FAILED))
        .order_by("-closed_at", "-pk")
    )


def _record(value: Any) -> CloseRecord:
    """The close record of the session `value` names, or the operator's typo as a command error."""
    try:
        session_id = int(str(value).strip())
    except TypeError, ValueError:
        raise CommandError(
            f"{value!r} is not a trading session id (pass the number the register's routes take)"
        ) from None
    record = CloseRecord.objects.select_related("session").filter(session_id=session_id).first()
    if record is None:
        raise CommandError(f"no close record for session {session_id}")
    return record


def _write_each(records: list[CloseRecord], *, out: Any) -> tuple[int, int]:
    """Write each record's file and print its outcome; answer written and failed counts."""
    written = failed = 0
    for record in records:
        row = report.write(record)
        if row is not None and row.status == CloseReportStatus.WRITTEN:
            written += 1
            out(f"{row.filename}: written")
            continue
        failed += 1
        reason = None if row is None else row.error
        out(f"{report.report_file(record)}: not written — {reason}")
    return written, failed
