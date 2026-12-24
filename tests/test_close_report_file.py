"""The accountant's JSON file — close spec §5.2, proved against spec §7's three rows.

Four rows of that table are this file's whole subject, and each is a group below:

* **Accountant's file** — a committed close writes `reports/accounting/01-raw/close-S-000012.json`
  under the export directory from the record alone, with the documented keys; money is a 2dp
  string and timestamps carry the shop's offset; a second write from the same record is the same
  bytes.
* **Accountant's file failure** — an unwritable or missing drop directory leaves the session closed
  and the record written, records the row `FAILED` with the sentence, and the record row the screen
  reads carries `report_file_error`; a written file leaves it `null`.
* **Accountant's file retry** — `manage.py export_close_report <session>` writes a failed record's
  file and turns the row `WRITTEN`; `--all` covers records with no row; the notice clears.
* **Write again** — `POST /api/close/{session}/report-file` rewrites the file from the record alone
  and answers the record row; every role may call it, an open session is `404`, and the record is
  never touched.
* **Drop directory** — the write creates `reports/accounting/01-raw` (parents included) under an
  existing export directory and nothing else under `reports/`; a missing export directory fails
  without being created (ADR 0038, K17).

The commit path is exercised the way a request runs it: `transaction.on_commit` executes the write
only after the close has committed, so the service tests capture the callback
(`django_capture_on_commit_callbacks(execute=True)`) and the one test that reads the outcome off
the commit's own HTTP response uses a transactional database, where the atomic block really ends
before the view serialises the record.
"""

from __future__ import annotations

import json
import re
import stat
from datetime import UTC, datetime
from decimal import Decimal
from io import StringIO
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from django.core.management import CommandError, call_command

from eixnpos.apps.app_settings.models import StoreSettings
from eixnpos.apps.close import errors
from eixnpos.apps.close.models import CloseRecord, CloseReportFile, CloseReportStatus
from eixnpos.apps.close.services import backups, ledger, report
from eixnpos.apps.sales.models import TenderMethod
from tests.test_close_api import (
    ROLES,
    add_cash_sale,
    drive_steps,
    make_user,
    open_session,
    signed_in,
)
from tests.test_close_report import SHORT_COUNT, closed_record, make_actor, make_session

pytestmark = pytest.mark.django_db

#: `close-S-000012.json` inside the export directory — the one path §5.2 fixes.
REPORT_PATH = Path(report.REPORTS_DIRECTORY) / "close-S-000012.json"

#: The one money shape the file may carry: a 2dp string, never a JSON number (§5.2, README §3).
MONEY = re.compile(r"^-?\d+\.\d{2}$")

#: The one timestamp shape: ISO-8601 with seconds and the shop's offset, never a UTC `Z` (§5.2).
STAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{2}:\d{2}$")

#: The version-3 document's keys, in the order §5.2 prints them (ADR 0037).
KEYS = [
    "report",
    "version",
    "business_name",
    "currency",
    "session",
    "opened_at",
    "opened_by",
    "closed_at",
    "closed_by",
    "recounts",
    "denomination_set_version",
    "revenue",
    "sales_tax_included",
    "net_revenue",
    "discounts_extended",
    "cogs",
    "gross_profit",
    "gross_margin_percent",
    "takings",
    "cash_walk",
    "kept_float",
    "cash_removed",
    "difference",
    "categories",
    "generated_at",
]

#: The version-2 key set a record written before ADR 0037 still writes, unchanged (§5.2, K15).
LEGACY_KEYS = [
    "report",
    "version",
    "business_name",
    "currency",
    "session",
    "opened_at",
    "opened_by",
    "closed_at",
    "closed_by",
    "recounts",
    "denomination_set_version",
    "revenue",
    "cogs",
    "gross_profit",
    "takings",
    "cash_walk",
    "difference",
    "generated_at",
]


@pytest.fixture
def export_dir(tmp_path, settings):
    """The export directory in force: an empty one, with no stored destination overriding it."""
    directory = tmp_path / "export"
    directory.mkdir()
    settings.BACKUP_EXPORT_DIR = str(directory)
    return directory


def obstruct(export_dir: Path, where: str | Path = report.REPORTS_DIRECTORY) -> Path:
    """Put a file where a directory has to go, so the write's `mkdir` fails (spec §7).

    `where` defaults to the drop directory itself; the caller may name a stage above it
    (`reports/accounting`) to prove the parents-included walk fails the same way. The file is
    never created through the export directory itself — that one is the operator's to fix.
    """
    obstruction = export_dir / where
    obstruction.parent.mkdir(parents=True, exist_ok=True)
    obstruction.write_text("a file where a directory should be\n")
    return obstruction


def legacy_record(number: int = 13, *, cogs: Decimal | None = None) -> CloseRecord:
    """A record written before ADR 0037: inserted directly, as a close cannot be re-saved.

    Every ADR 0037 column is `NULL` and, unless `cogs` is given, so is the cost — the two eras the
    document distinguishes: a record with `cogs` writes version 2, one without writes no file.
    """
    actor = make_actor("MANAGER")
    session = make_session(number=number)
    moment = datetime(2026, 12, 10, 5, 0, tzinfo=UTC)
    return CloseRecord.objects.create(
        session=session,
        opened_at=session.opened_at,
        opened_by=actor,
        closed_by=actor,
        closed_at=moment,
        opening_float=Decimal("100.00"),
        counted_total=Decimal("100.00"),
        kept_float=Decimal("100.00"),
        cash_tendered=Decimal("50.00"),
        cash_refunded=Decimal("0.00"),
        payments_received=Decimal("0.00"),
        expected_cash=Decimal("150.00"),
        difference=Decimal("0.00"),
        direction="BALANCED",
        reason=None,
        recounts=0,
        takings=[
            {"method": "CASH", "tendered": "50.00", "refunded": "0.00", "net": "50.00", "count": 1},
            {"method": "CARD", "tendered": "25.00", "refunded": "0.00", "net": "25.00", "count": 1},
            {
                "method": "ON_ACCOUNT",
                "tendered": "0.00",
                "refunded": "0.00",
                "net": "0.00",
                "count": 0,
            },
        ],
        denomination_set_version=1,
        cogs=cogs,
    )


def shop_zone() -> ZoneInfo:
    """The shop's IANA zone, the offset every timestamp in the file must carry."""
    return ZoneInfo(str(StoreSettings.objects.get(pk=1).timezone))


def row_for(record: CloseRecord) -> ledger.RecordRow:
    """The record as a route reads it — a fresh instance, with its file row joined (spec §3.1)."""
    fresh = CloseRecord.objects.select_related("session", "report_file").get(pk=record.pk)
    return ledger.record_row(fresh)


# ------------------------------------------------------------------------ the accountant's file


def test_a_committed_close_writes_the_file_under_the_export_directory(
    export_dir, django_capture_on_commit_callbacks
):
    """Spec §7 "Accountant's file", first clause: the close writes it, and nothing else does."""
    with django_capture_on_commit_callbacks(execute=True):
        record = closed_record(lines={TenderMethod.CASH: ("2", "4.25")})

    path = export_dir / REPORT_PATH
    assert path.is_file()
    # A dump lands 0644 and this file is read the same way: by the host's own login account.
    assert stat.S_IMODE(path.stat().st_mode) == 0o644
    # No partial document is ever left behind under a temporary name.
    assert [entry.name for entry in path.parent.iterdir()] == ["close-S-000012.json"]

    row = CloseReportFile.objects.get(record=record)
    assert (row.status, row.filename, row.error) == (
        CloseReportStatus.WRITTEN,
        "close-S-000012.json",
        None,
    )


def test_the_file_carries_the_documented_keys_and_the_records_figures(export_dir):
    """Spec §5.2's example: every key, every figure, all of it from the record alone."""
    record = closed_record(lines={TenderMethod.CASH: ("2", "4.25")})
    document = report.document(record)

    assert list(document) == KEYS
    assert (document["report"], document["version"]) == ("close", 3)
    assert (document["business_name"], document["currency"]) == ("MY STORE", "USD")
    assert document["session"] == "S-000012"
    assert document["opened_at"] == "2026-12-11T12:30:00+11:00"  # 01:30 UTC, shop UTC+11
    assert document["opened_by"] == record.opened_by.display_name
    assert document["closed_by"] == record.closed_by.display_name
    assert document["closed_at"] == record.closed_at.astimezone(shop_zone()).isoformat(
        timespec="seconds"
    )
    # The document must not be stamped with the moment it was written: a retry writes these bytes.
    assert document["generated_at"] == document["closed_at"]
    assert (document["recounts"], document["denomination_set_version"]) == (0, 1)
    # Two cash at 4.25 each, plus a card sale with no costed line: revenue is the takings' net,
    # the fixture's lines carry no tax, and gross profit is net revenue less the frozen cost.
    assert (
        document["revenue"],
        document["sales_tax_included"],
        document["net_revenue"],
        document["discounts_extended"],
    ) == ("75.00", "0.00", "75.00", "0.00")
    assert (document["cogs"], document["gross_profit"]) == ("8.50", "66.50")
    assert document["gross_margin_percent"] == "88.7"  # 66.50 / 75.00, 1dp
    # The drawer outcome: 150.00 counted less the 100.00 kept.
    assert (document["kept_float"], document["cash_removed"]) == ("100.00", "50.00")
    assert document["takings"] == [
        {"method": "CASH", "tendered": "50.00", "refunded": "0.00", "net": "50.00"},
        {"method": "CARD", "tendered": "25.00", "refunded": "0.00", "net": "25.00"},
        {"method": "CHEQUE", "tendered": "0.00", "refunded": "0.00", "net": "0.00"},
        {"method": "ON_ACCOUNT", "tendered": "0.00", "refunded": "0.00", "net": "0.00"},
    ]
    assert document["cash_walk"] == {
        "opening_float": "100.00",
        "cash_tendered": "50.00",
        "cash_refunded": "0.00",
        "payments_received": "0.00",
        "expected_cash": "150.00",
        "counted_total": "150.00",
    }
    assert document["difference"] == {"amount": "0.00", "direction": "BALANCED", "reason": None}
    # The frozen category rows, in their stored order, without the paper's units (K15).
    assert document["categories"] == [
        {"name": "Uncategorised", "net_sales": "20.00", "cogs": "8.50", "gross_profit": "11.50"}
    ]
    # What is on disk is the document, not a second rendering of it.
    report.write(record)
    stored = json.loads((export_dir / REPORT_PATH).read_text(encoding="utf-8"))
    assert stored == document


def test_the_file_carries_no_activity_counts_counts_or_units(export_dir):
    """ADR 0037, K15: the counts, the average sale, the tender count and the units stay on paper."""
    record = closed_record(lines={TenderMethod.CASH: ("2", "4.25")})
    document = report.document(record)

    for key in ("sales_count", "void_count", "return_count", "average_sale"):
        assert key not in document
    for row in document["takings"]:
        assert set(row) == {"method", "tendered", "refunded", "net"}
    for row in document["categories"]:
        assert set(row) == {"name", "net_sales", "cogs", "gross_profit"}


def test_the_money_is_a_2dp_string_and_every_time_carries_the_shop_offset(export_dir):
    """Spec §5.2's two formatting rules, including a signed discrepancy."""
    record = closed_record(counted=SHORT_COUNT, reason="A note went missing.", lines={})
    document = report.document(record)

    money = [
        document["revenue"],
        document["sales_tax_included"],
        document["net_revenue"],
        document["discounts_extended"],
        document["cogs"],
        document["gross_profit"],
        document["kept_float"],
        document["cash_removed"],
        *(row[field] for row in document["takings"] for field in ("tendered", "refunded", "net")),
        *document["cash_walk"].values(),
        document["difference"]["amount"],
    ]
    assert money and all(MONEY.match(value) for value in money)
    # The margin is a percentage string to 1dp, never a `%` sign and never a number (§5.2).
    assert re.match(r"^-?\d+\.\d$", document["gross_margin_percent"])
    # The difference is the record's signed figure, so a short drawer reads negative.
    assert document["difference"] == {
        "amount": "-5.00",
        "direction": "SHORT",
        "reason": "A note went missing.",
    }

    offset = "+11:00"  # the seeded shop zone, Pacific/Pohnpei
    for field in ("opened_at", "closed_at", "generated_at"):
        assert document[field].endswith(offset), document[field]
        assert STAMP.match(document[field]), document[field]


def test_a_record_written_before_adr_0037_writes_the_version_2_document(export_dir):
    """close §7 "Accountant's file version": old columns keep the old shape and meaning (K15)."""
    record = legacy_record(number=14, cogs=Decimal("8.50"))

    document = report.document(record)

    assert list(document) == LEGACY_KEYS
    assert (document["report"], document["version"]) == ("close", 2)
    assert document["revenue"] == "75.00"  # the stored takings rows' net
    assert document["cogs"] == "8.50"
    # The version-2 meaning: gross profit on tax-inclusive revenue.
    assert document["gross_profit"] == "66.50"
    for key in (
        "sales_tax_included",
        "net_revenue",
        "discounts_extended",
        "gross_margin_percent",
        "kept_float",
        "cash_removed",
        "categories",
    ):
        assert key not in document

    row = report.write(record)
    assert row.status == CloseReportStatus.WRITTEN
    path = export_dir / report.REPORTS_DIRECTORY / "close-S-000014.json"
    assert json.loads(path.read_text(encoding="utf-8")) == document


def test_the_report_version_is_the_current_shape():
    """The module's contract number is the one §5.2 prints, and the old one is kept beside it."""
    assert report.REPORT_VERSION == 3
    assert report.LEGACY_REPORT_VERSION == 2


def test_a_second_write_from_the_same_record_is_the_same_bytes(export_dir):
    """Spec §5.2: the record is the only input, so a retry rewrites the identical file."""
    record = closed_record()

    first = report.write(record)
    path = export_dir / REPORT_PATH
    written = path.read_bytes()
    second = report.write(record)

    assert (first.status, second.status) == (CloseReportStatus.WRITTEN, CloseReportStatus.WRITTEN)
    assert path.read_bytes() == written
    assert CloseReportFile.objects.filter(record=record).count() == 1


def test_the_reports_directory_is_not_a_restorable_dump(export_dir):
    """Decision K9: `reports/` sits inside the export directory without appearing in its listing."""
    record = closed_record()
    report.write(record)
    (export_dir / "eixnpos-20261211-220000.sql").write_bytes(b"-- MySQL dump\n")

    assert [entry.name for entry in backups.files()] == ["eixnpos-20261211-220000.sql"]


# ------------------------------------------------------------------- the accountant's file fails


def test_a_reports_path_that_cannot_be_a_directory_leaves_the_close_committed(
    export_dir, django_capture_on_commit_callbacks
):
    """Spec §7 "Accountant's file failure": the close stands, the row says why."""
    obstruction = obstruct(export_dir)

    with django_capture_on_commit_callbacks(execute=True):
        record = closed_record()

    # The close is complete and final: the session is posted, the record and its lines exist.
    session = record.session
    assert session.state == "POSTED" and session.posted_at is not None
    assert CloseRecord.objects.filter(pk=record.pk).exists()
    assert record.lines.count() > 0
    assert obstruction.read_text() == "a file where a directory should be\n"

    row = CloseReportFile.objects.get(record=record)
    assert row.status == CloseReportStatus.FAILED
    assert row.error is not None
    assert row.error.startswith("could not write the accountant's file ")
    assert str(export_dir / REPORT_PATH) in row.error
    assert row_for(record).report_file_error == row.error


def test_a_written_file_leaves_the_screens_notice_null(export_dir):
    """A success says nothing: `report_file_error` is `null`, not a sentence about the file."""
    record = closed_record()

    assert report.write(record).status == CloseReportStatus.WRITTEN
    assert row_for(record).report_file_error is None


def test_the_failure_rides_every_record_read_and_a_written_file_clears_it(export_dir):
    """Spec §3.1: the entry, one session and the history answer the same record row."""
    record = closed_record()
    sentence = (
        "could not write the accountant's file "
        f"{export_dir / REPORT_PATH}: [Errno 28] No space left on device"
    )
    row = CloseReportFile.objects.create(
        record=record,
        status=CloseReportStatus.FAILED,
        filename="close-S-000012.json",
        error=sentence,
    )
    api = signed_in(make_user("MANAGER"))

    register = api.get("/api/close")
    detail = api.get(f"/api/close/{record.session_id}")
    history = api.get("/api/close/history")
    assert register.status_code == detail.status_code == history.status_code == 200
    assert register.json()["closed"]["results"][0]["report_file_error"] == sentence
    assert detail.json()["record"]["report_file_error"] == sentence
    assert history.json()["results"][0]["report_file_error"] == sentence

    # A retried write turns the row WRITTEN, and the notice is gone — nothing else changed.
    row.status = CloseReportStatus.WRITTEN
    row.error = None
    row.save(update_fields=["status", "error"])
    assert api.get(f"/api/close/{record.session_id}").json()["record"]["report_file_error"] is None


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_the_commit_response_carries_the_failure_of_its_own_write(export_dir):
    """Spec §4 step 9 before the screen reads it: the closed state renders the commit's own body."""
    obstruct(export_dir, "reports/accounting")  # a file where the drop directory's parent goes
    session = open_session()
    add_cash_sale(session, "50.00")
    api = signed_in(make_user("CASHIER"))
    drive_steps(api, session)

    response = api.post(
        f"/api/close/{session.pk}/commit", {}, format="json", HTTP_IDEMPOTENCY_KEY="file-fails"
    )

    assert response.status_code == 201
    body = response.json()["record"]
    assert body["report_file_error"].startswith("could not write the accountant's file ")
    record = CloseRecord.objects.get(session_id=session.pk)
    row = CloseReportFile.objects.get(record=record)
    assert row.status == CloseReportStatus.FAILED
    # The sentence names the record's own file in the new drop directory, not the old siting.
    assert str(export_dir / report.REPORTS_DIRECTORY / row.filename) in body["report_file_error"]


# ------------------------------------------------------------------------ the drop directory


def test_the_write_creates_the_drop_directory_and_no_other_stage(export_dir):
    """Spec §7 "Drop directory": `01-raw` is made, parents included; the later stages are not.

    ADR 0038 / K17: the app writes only its own stage of the accountant's pipeline. An export
    directory holding nothing at all must end up holding this one directory and the file.
    """
    record = closed_record()

    row = report.write(record)

    assert row.status == CloseReportStatus.WRITTEN
    drop = export_dir / report.REPORTS_DIRECTORY
    assert (drop / "close-S-000012.json").is_file()
    assert drop.parent.parent == export_dir / "reports"  # both parents were created here
    assert [entry.name for entry in drop.parent.iterdir()] == ["01-raw"]
    for stage in ("02-cleaned", "03-categorized", "04-reconciliations", "05-reports"):
        assert not (drop.parent / stage).exists()


def test_a_missing_export_directory_fails_and_is_never_created(export_dir):
    """Spec §7 "Drop directory": the drop directory is made, the export directory never is."""
    record = closed_record()

    export_dir.rmdir()  # the destination in force no longer exists
    row = report.write(record)

    assert row.status == CloseReportStatus.FAILED
    assert row.error is not None and "No such file or directory" in row.error
    assert str(export_dir / REPORT_PATH) in row.error
    assert not export_dir.exists()  # nothing was invented under the configured path
    assert not (export_dir / "reports").exists()


@pytest.mark.parametrize("where", [report.REPORTS_DIRECTORY, "reports/accounting"])
def test_a_file_where_the_drop_directory_belongs_is_a_failed_row(where, export_dir):
    """Spec §7 "Accountant's file failure": the sentence names the full path it could not reach.

    The obstruction may be the drop directory itself or a stage above it — creating the new
    directory walks its parents either way, so both fail and both say the same path.
    """
    obstruction = obstruct(export_dir, where)
    record = closed_record()

    row = report.write(record)

    assert row.status == CloseReportStatus.FAILED
    assert row.error is not None and str(export_dir / REPORT_PATH) in row.error
    assert obstruction.is_file()  # the operator's obstruction is left exactly as it was
    assert not (export_dir / report.REPORTS_DIRECTORY / "close-S-000012.json").exists()


def test_the_retry_writes_into_the_drop_directory(export_dir):
    """Spec §7 "Drop directory" and "Accountant's file retry": the command writes the new path."""
    record = closed_record()

    call_command("export_close_report", str(record.session_id), stdout=StringIO())

    row = CloseReportFile.objects.get(record=record)
    assert (row.status, row.filename) == (CloseReportStatus.WRITTEN, "close-S-000012.json")
    assert (export_dir / REPORT_PATH).is_file()
    # The retry never falls back to the pre-ADR-0038 siting or invents a later stage.
    assert not (export_dir / "reports" / "close-S-000012.json").exists()
    assert [entry.name for entry in (export_dir / "reports" / "accounting").iterdir()] == ["01-raw"]


# -------------------------------------------------------------- the accountant's file is retried


def test_export_close_report_writes_a_failed_records_file_and_clears_the_notice(export_dir):
    """Spec §7 "Accountant's file retry", first clause — the documented remedy."""
    obstruction = obstruct(export_dir)
    record = closed_record()
    assert report.write(record).status == CloseReportStatus.FAILED
    assert ledger.record_row(record).report_file_error is not None

    obstruction.unlink()  # the operator fixes the cause
    call_command("export_close_report", str(record.session_id), stdout=StringIO())

    row = CloseReportFile.objects.get(record=record)
    assert (row.status, row.filename, row.error) == (
        CloseReportStatus.WRITTEN,
        "close-S-000012.json",
        None,
    )
    assert (export_dir / REPORT_PATH).is_file()
    assert row_for(record).report_file_error is None


def test_export_close_report_all_covers_records_without_a_written_file(export_dir):
    """Spec §5.2: `--all` reaches a failed row *and* a record with no row at all."""
    written = closed_record(number=10)
    CloseReportFile.objects.create(
        record=written, status=CloseReportStatus.WRITTEN, filename="close-S-000010.json"
    )

    obstruction = obstruct(export_dir)
    failed = closed_record(number=12)
    assert report.write(failed).status == CloseReportStatus.FAILED
    untouched = closed_record(number=11)  # committed without the callback: no row at all
    assert not CloseReportFile.objects.filter(record=untouched).exists()
    obstruction.unlink()

    out = StringIO()
    call_command("export_close_report", "--all", stdout=out)

    for record in (failed, untouched):
        row = CloseReportFile.objects.get(record=record)
        assert (row.status, row.error) == (CloseReportStatus.WRITTEN, None)
    assert (export_dir / report.REPORTS_DIRECTORY / "close-S-000011.json").is_file()
    # A record already WRITTEN is not in scope: `--all` covers what has no written file.
    assert "close-S-000010.json" not in out.getvalue()
    assert row_for(untouched).report_file_error is None


def test_export_close_report_refuses_a_record_that_predates_the_costs(export_dir):
    """§5.2 keeps revenue, cogs and gross profit always present: such a record has no file."""
    record = legacy_record()

    row = report.write(record)
    assert row.status == CloseReportStatus.FAILED
    assert row.error is not None and "before the costs section existed" in row.error
    assert "close-S-000013.json" in row.filename
    assert not (export_dir / report.REPORTS_DIRECTORY / "close-S-000013.json").exists()
    assert row_for(record).report_file_error == row.error

    # `--all` reaches it too (it has no WRITTEN row) and says so instead of writing a short file.
    with pytest.raises(CommandError, match="1 of 1 accountant's file"):
        call_command("export_close_report", "--all", stdout=StringIO())
    assert CloseReportFile.objects.get(record=record).status == CloseReportStatus.FAILED


def test_export_close_report_needs_a_session_id_or_all(export_dir):
    """The operator's typos are the command's own refusals, never a silent no-op."""
    with pytest.raises(CommandError, match="name a session id"):
        call_command("export_close_report", stdout=StringIO())
    with pytest.raises(CommandError, match="is not a trading session id"):
        call_command("export_close_report", "S-000012", stdout=StringIO())
    with pytest.raises(CommandError, match="no close record for session 999"):
        call_command("export_close_report", "999", stdout=StringIO())


# ------------------------------------------------------- the accountant's file, written again


def failed_file(export_dir: Path) -> CloseRecord:
    """A closed record whose file's first write failed, the way the screen reads it (K8)."""
    obstruct(export_dir)
    record = closed_record()
    assert report.write(record).status == CloseReportStatus.FAILED
    return record


def test_write_again_rewrites_the_file_from_the_record_alone(export_dir):
    """Spec §7 "Write again": the route writes what the command would, and answers the row."""
    record = failed_file(export_dir)
    (export_dir / report.REPORTS_DIRECTORY).unlink()  # the operator fixes the cause
    api = signed_in(make_user("CASHIER"))

    response = api.post(f"/api/close/{record.session_id}/report-file")

    assert response.status_code == 200
    assert response["Cache-Control"] == "no-store"
    body = response.json()
    assert body["report_file_error"] is None
    # The answer is the record row every record route returns, this one included.
    assert body == api.get(f"/api/close/{record.session_id}").json()["record"]
    assert (body["ref"], body["report_filename"]) == ("S-000012", "close-S-000012.pdf")

    row = CloseReportFile.objects.get(record=record)
    assert (row.status, row.filename, row.error) == (
        CloseReportStatus.WRITTEN,
        "close-S-000012.json",
        None,
    )
    path = export_dir / REPORT_PATH
    assert path.read_bytes() == report.encode(report.document(record))

    # …and it is the bytes the documented remedy writes, byte for byte (spec §5.2).
    call_command("export_close_report", str(record.session_id), stdout=StringIO())
    assert path.read_bytes() == report.encode(report.document(record))


def test_a_second_failed_write_again_answers_the_new_sentence(export_dir):
    """Spec §7 "Write again": a failed retry leaves the notice carrying its new reason."""
    record = closed_record()
    export_dir.rmdir()  # the destination in force is gone: the first failure says "No such file"
    first = report.write(record)
    assert first is not None and first.status == CloseReportStatus.FAILED
    export_dir.mkdir()  # the operator restores it, and puts a file where the drop directory goes
    obstruct(export_dir)

    response = signed_in(make_user("MANAGER")).post(f"/api/close/{record.session_id}/report-file")

    assert response.status_code == 200
    sentence = response.json()["report_file_error"]
    assert sentence is not None
    row = CloseReportFile.objects.get(record=record)
    assert row.status == CloseReportStatus.FAILED
    assert sentence == row.error
    assert sentence != first.error  # the answer is this attempt's reason, not the old one
    assert sentence.startswith("could not write the accountant's file ")
    assert row_for(record).report_file_error == sentence


@pytest.mark.parametrize("role", ROLES)
def test_every_role_may_write_the_file_again(role, export_dir):
    """Spec §5.2: every role may call it — a retry writes only the derived file."""
    record = closed_record()

    response = signed_in(make_user(role)).post(f"/api/close/{record.session_id}/report-file")

    assert response.status_code == 200
    assert response.json()["report_file_error"] is None
    assert (export_dir / REPORT_PATH).is_file()


def test_an_open_session_has_no_file_to_write_again(export_dir):
    """Spec §5.2: an open session is the PDF's own 404 — there is no record to write from."""
    session = open_session()

    response = signed_in(make_user()).post(f"/api/close/{session.pk}/report-file")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == errors.REPORT_NOT_FOUND


def test_write_again_never_touches_the_close_record(export_dir):
    """Spec §5.2: the record is immutable and the only input; only the file's row moves."""
    record = failed_file(export_dir)
    (export_dir / report.REPORTS_DIRECTORY).unlink()
    before = CloseRecord.objects.values().get(pk=record.pk)
    lines = list(record.lines.order_by("pk").values())

    response = signed_in(make_user()).post(f"/api/close/{record.session_id}/report-file")

    assert response.status_code == 200
    assert CloseRecord.objects.values().get(pk=record.pk) == before
    assert list(record.lines.order_by("pk").values()) == lines
