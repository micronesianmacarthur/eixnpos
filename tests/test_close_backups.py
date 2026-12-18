"""Backup runs, the dump command and the hash-verified export, proved against spec §7 (§6).

Every test here holds one note of this card, and the two acceptance rows the card names:

- **Backup** — one run at a time (the database's unique index, not a service flag), an export
  that verifies by hash and refuses when the bytes differ, and a missing export directory that
  fails loudly with the reason on the run;
- **Authority** — a manager or admin takes a copy directly, a cashier needs a manager/admin
  username and PIN through `users.services.verify_approver`, and the audit row names actor,
  approver and hash.

No test runs a real `mysqldump`. The success and failure paths use a two-line shell script as
`MYSQLDUMP_BIN`, so the real process runner is exercised (streaming, exit status, stderr) without
a database client or a database; the "missing binary" path is proved by pointing the setting at a
path that does not exist and requiring the run to fail with the remedy's sentence — the binary,
`MYSQLDUMP_BIN` and the image's own path (spec §6).

A failed dump leaves a closed session and its close record untouched — the PRD's "a failure never
affects the close" — and that is asserted against the stored record, not inferred from a status.
"""

import itertools
import re
import subprocess
import sys
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from eixnpos.apps.close import errors
from eixnpos.apps.close.models import (
    BackupAuditEntry,
    BackupRun,
    BackupStatus,
    CloseAuditEntry,
    CloseRecord,
    Direction,
)
from eixnpos.apps.close.services import backups
from eixnpos.apps.sales.models import SessionState, TradingSession
from eixnpos.apps.users import services as users_services
from eixnpos.core.errors import BusinessRule

pytestmark = pytest.mark.django_db

User = get_user_model()

_seq = itertools.count(1)

#: PINs are unique per account: `users_user_active_pin_uq` allows one live account per PIN.
_pins = itertools.count(1000)

#: What the fake client writes: recognisable bytes whose size and hash the tests can check.
DUMP_TEXT = "-- MySQL dump 10.13\nCREATE TABLE `sale` (id bigint);\nINSERT INTO `sale` VALUES (1);"
DUMP_BYTES = DUMP_TEXT.encode()

#: A client that exits non-zero with the sort of line `mysqldump` prints when it is refused.
FAILED_CLIENT = "#!/bin/sh\necho 'mysqldump: Got error: 1045: Access denied' >&2\nexit 2\n"


def next_id() -> int:
    return next(_seq)


def make_actor(role: str = "CASHIER", *, pin: str | None = None) -> User:
    """An account; `pin` is written as a real hash so `verify_approver` can check it."""
    username = f"backup{next_id()}"
    pin = pin or str(next(_pins))
    return User.objects.create(
        username=username,
        display_name=username.upper(),
        role=role,
        pin_hash=make_password(pin),
        pin_fingerprint=users_services.pin_fingerprint(pin),
    )


@pytest.fixture
def export_dir(tmp_path, settings) -> Path:
    """A real, empty export directory, with the setting pointing at it (spec §6)."""
    directory = tmp_path / "export"
    directory.mkdir()
    settings.BACKUP_EXPORT_DIR = str(directory)
    return directory


def fake_client(directory: Path, body: str) -> Path:
    """Write an executable that ignores argv and behaves like a client with the given body."""
    script = directory / f"client-{next_id()}.sh"
    script.write_text(body)
    script.chmod(0o755)
    return script


def success_client(tmp_path, settings) -> Path:
    """A client that streams the dump to stdout and exits zero."""
    script = fake_client(tmp_path, f"#!/bin/sh\nprintf '%s' '{DUMP_TEXT}'\n")
    settings.MYSQLDUMP_BIN = str(script)
    return script


def failure_client(tmp_path, settings) -> Path:
    """A client that refuses the connection and exits non-zero."""
    script = fake_client(tmp_path, FAILED_CLIENT)
    settings.MYSQLDUMP_BIN = str(script)
    return script


def finished_run(
    directory: Path,
    *,
    status: str = BackupStatus.SUCCEEDED,
    filename: str = "eixnpos-20261211-220000.sql",
    payload: bytes = DUMP_BYTES,
) -> BackupRun:
    """A finished run row plus its file on disk — the state `…/download` and `…/export` find.

    The row is inserted already finished: a `RUNNING` row first would collide with the one-run
    unique index when a test holds two runs at once, which is the point of that index.
    """
    values = {
        "filename": filename,
        "trigger_source": "SCHEDULE",
        "status": status,
        "finished_at": timezone.now(),
    }
    if status == BackupStatus.SUCCEEDED:
        (directory / filename).write_bytes(payload)
        values["size_bytes"] = len(payload)
    elif status == BackupStatus.FAILED:
        values["error"] = "mysqldump exited with status 2"
    return BackupRun.objects.create(**values)


def audit_rows(run: BackupRun, action: str | None = None):
    rows = BackupAuditEntry.objects.filter(subject=run)
    return rows.filter(action=action) if action else rows


def audit_facts(run: BackupRun) -> dict[str, str]:
    """The audit trail as `field -> new_value`, which is how a reader sees who took what."""
    return {row.field: row.new_value for row in audit_rows(run)}


# ------------------------------------------------------------------- one run at a time (K4)


def test_start_writes_the_running_row_and_hands_the_dump_to_the_command(monkeypatch):
    """§6: the API writes a run and the command does the dump; the row is RUNNING meanwhile."""
    asked = []
    monkeypatch.setattr(backups, "_spawn_command", lambda run: asked.append(run.pk))
    actor = make_actor()

    view = backups.start("CLOSE", actor)

    stored = BackupRun.objects.get(pk=view.id)
    assert view.status == BackupStatus.RUNNING
    assert (stored.trigger_source, stored.triggered_by_id) == ("CLOSE", actor.pk)
    assert stored.started_at is not None and stored.finished_at is None
    assert re.fullmatch(r"eixnpos-\d{8}-\d{6}\.sql", stored.filename)
    # The dump was handed to the command for exactly this row — one trigger, one row.
    assert asked == [stored.pk]


def test_a_second_run_is_refused_by_the_database_and_no_row_is_written(monkeypatch):
    """K4: one run at a time is the unique index over `running_marker`, not a service flag."""
    monkeypatch.setattr(backups, "_spawn_command", lambda run: None)
    backups.start("CLOSE", make_actor())

    with pytest.raises(BusinessRule) as caught:
        backups.start("DASHBOARD", make_actor())

    assert caught.value.code == errors.BACKUP_ALREADY_RUNNING
    assert caught.value.status_code == 409
    assert BackupRun.objects.count() == 1
    # The index, not the service, is what would stop a caller that skipped `claim`.
    with pytest.raises(Exception) as refused:
        BackupRun.objects.create(filename="direct.sql", trigger_source="manual")
    assert "Duplicate" in str(refused.value) or "1062" in str(refused.value)


def test_a_finished_run_lets_the_next_one_start(monkeypatch):
    """A finished row carries a NULL marker, so the shop can take the next dump."""
    monkeypatch.setattr(backups, "_spawn_command", lambda run: None)
    first = backups.start("CLOSE", make_actor())
    BackupRun.objects.filter(pk=first.id).update(
        status=BackupStatus.SUCCEEDED, finished_at=timezone.now()
    )

    second = backups.start("CLOSE", make_actor())

    assert second.id != first.id
    assert BackupRun.objects.filter(status=BackupStatus.RUNNING).count() == 1


def test_start_refuses_an_empty_source():
    """§6: `{source}` is what asked for the dump; a blank one records nothing."""
    with pytest.raises(Exception) as caught:
        backups.start("  ", make_actor())
    assert "source" in str(caught.value)


def test_claim_adopts_the_named_running_row_and_refuses_the_rest():
    """`--run-id` is how the command keeps one trigger one row, and it may not rewrite history."""
    running = BackupRun.objects.create(filename="a.sql", trigger_source="DASHBOARD")
    finished = finished_run(Path("."), status=BackupStatus.FAILED, filename="b.sql")

    assert backups.claim(running.pk, source="ignored").pk == running.pk
    with pytest.raises(BusinessRule) as not_running:
        backups.claim(finished.pk)
    assert not_running.value.code == errors.BACKUP_NOT_RUNNING
    with pytest.raises(BusinessRule) as missing:
        backups.claim(999_999)
    assert missing.value.code == errors.BACKUP_NOT_FOUND


def test_the_missing_client_names_its_remedy_on_the_run(tmp_path, export_dir, settings):
    """§6: no `mysqldump` is a FAILED run whose sentence names the binary, the setting and the path.

    The pair of tests — this one and `test_close_restore.py`'s missing `mysql` — covers both
    settings a host can point at a client (`MYSQLDUMP_BIN`, `MYSQL_RESTORE_BIN`) and both paths
    the deployed image carries, because the sentence is the whole difference between "backups are
    broken" and "this machine has no MySQL client" (spec §6).
    """
    binary = tmp_path / "no-such-mysqldump"
    settings.MYSQLDUMP_BIN = str(binary)

    run = backups.claim(None, source="CLOSE", actor=make_actor())
    view = backups.run_dump(run)

    expected = (
        f"could not run '{binary}': the MySQL client is not on PATH. "
        "Install it (package 'mysql-client' or 'mariadb-client'), or point MYSQLDUMP_BIN at it "
        "(docs/ops/deployment.md §3); the deployed image carries /usr/local/bin/mysqldump."
    )
    assert view.status == BackupStatus.FAILED
    assert view.error.startswith(expected)
    # The operating system's own words stay, at the end in parentheses: they are the evidence.
    assert view.error.endswith(f"([Errno 2] No such file or directory: '{binary}')")
    assert view.size_bytes is None
    assert not any(export_dir.iterdir()), "a failed dump must leave no file behind"


def test_a_present_client_that_cannot_start_keeps_its_own_sentence(tmp_path, export_dir, settings):
    """§6: the remedy is for a missing binary; a file that cannot execute is not "not on PATH"."""
    script = fake_client(tmp_path, "#!/bin/sh\nexit 0\n")
    script.chmod(0o644)  # present, and not executable: an OSError, not a FileNotFoundError
    settings.MYSQLDUMP_BIN = str(script)

    run = backups.claim(None, source="CLOSE", actor=make_actor())
    view = backups.run_dump(run)

    assert view.status == BackupStatus.FAILED
    assert view.error.startswith(f"could not run '{script}': ")
    assert "the MySQL client is not on PATH" not in view.error
    assert "MYSQLDUMP_BIN" not in view.error


# ------------------------------------------------------------------------ the command (§6)


def test_the_command_writes_the_dump_and_finishes_the_run(tmp_path, export_dir, settings):
    """§6: the dump lands in the export directory; the row carries size, file and finish time."""
    success_client(tmp_path, settings)
    actor = make_actor()

    call_command("backup_database", "--source", "CLOSE", "--user", actor.username)

    run = BackupRun.objects.get()
    assert run.status == BackupStatus.SUCCEEDED
    assert run.finished_at is not None and run.error is None
    assert run.trigger_source == "CLOSE" and run.triggered_by_id == actor.pk
    written = export_dir / run.filename
    assert written.read_bytes() == DUMP_BYTES
    assert run.size_bytes == len(DUMP_BYTES) == written.stat().st_size
    # A finished run leaves nothing RUNNING behind (ADR 0009's honest dashboard state).
    assert not BackupRun.objects.filter(status=BackupStatus.RUNNING).exists()


def test_the_command_records_an_unknown_user_as_a_typo(tmp_path, export_dir, settings):
    """`--user` names an account or the command stops; no run is written for a typo."""
    success_client(tmp_path, settings)

    with pytest.raises(CommandError):
        call_command("backup_database", "--user", "nobody-by-that-name")

    assert not BackupRun.objects.exists()


def test_a_failed_dump_is_recorded_with_the_clients_message_and_no_file(
    tmp_path, export_dir, settings
):
    """§6: a non-zero exit is a FAILED run carrying `mysqldump`'s own sentence."""
    failure_client(tmp_path, settings)

    with pytest.raises(CommandError) as caught:
        call_command("backup_database")

    run = BackupRun.objects.get()
    assert run.status == BackupStatus.FAILED
    assert "status 2" in run.error and "Access denied" in run.error
    assert "Access denied" in str(caught.value)
    assert not any(export_dir.iterdir()), "the partial file is removed, never left as a dump"


def test_a_missing_export_directory_fails_loudly_with_the_path(tmp_path, settings):
    """§6: the missing directory is on the run's error, named, not a client exit status."""
    settings.BACKUP_EXPORT_DIR = str(tmp_path / "missing-export")
    success_client(tmp_path, settings)

    with pytest.raises(CommandError):
        call_command("backup_database")

    run = BackupRun.objects.get()
    assert run.status == BackupStatus.FAILED
    assert str(tmp_path / "missing-export") in run.error


def test_an_empty_dump_is_a_failure_not_a_success(tmp_path, export_dir, settings):
    """A client that exits zero with no bytes has not made a backup anyone can restore."""
    settings.MYSQLDUMP_BIN = str(fake_client(tmp_path, "#!/bin/sh\nexit 0\n"))

    with pytest.raises(CommandError):
        call_command("backup_database")

    run = BackupRun.objects.get()
    assert run.status == BackupStatus.FAILED
    assert "empty" in run.error
    assert not any(export_dir.iterdir())


def test_the_command_adopts_the_row_the_api_wrote(tmp_path, export_dir, settings, monkeypatch):
    """`--run-id`: one trigger, one row — the API's RUNNING row is the one that gets finished."""
    monkeypatch.setattr(backups, "_spawn_command", lambda run: None)
    success_client(tmp_path, settings)
    started = backups.start("DASHBOARD", make_actor())

    call_command("backup_database", "--run-id", str(started.id))

    run = BackupRun.objects.get()
    assert run.pk == started.id
    assert run.status == BackupStatus.SUCCEEDED
    assert run.trigger_source == "DASHBOARD"
    assert (export_dir / run.filename).read_bytes() == DUMP_BYTES


def test_the_command_refuses_a_run_that_already_finished(tmp_path, export_dir, settings):
    """Adopting a finished row would rewrite a dump the dashboard already showed."""
    success_client(tmp_path, settings)
    finished = finished_run(export_dir)

    with pytest.raises(CommandError):
        call_command("backup_database", "--run-id", str(finished.pk))

    finished.refresh_from_db()
    assert finished.status == BackupStatus.SUCCEEDED


def test_the_password_never_travels_on_the_command_line(settings, monkeypatch):
    """The connection settings come from the environment; the password goes in `MYSQL_PWD`."""
    database = dict(settings.DATABASES["default"])
    database.update(
        {
            "NAME": "eixnpos",
            "USER": "shop",
            "PASSWORD": "s3cret-value",
            "HOST": "db",
            "PORT": "3306",
        }
    )
    monkeypatch.setitem(settings.DATABASES, "default", database)

    argv, env = backups._dump_invocation()

    assert "eixnpos" in argv and "shop" in argv
    assert not any("s3cret-value" in argument for argument in argv)
    assert env["MYSQL_PWD"] == "s3cret-value"
    assert "--single-transaction" in argv


# ------------------------------------------------------------- a failed dump and the close


def make_closed_session() -> CloseRecord:
    """A posted session with its immutable record — the state a failed dump must not touch."""
    actor = make_actor()
    session = TradingSession.objects.create(
        number=next_id(),
        opened_by=actor,
        opening_float=Decimal("100.00"),
        state=SessionState.POSTED,
    )
    return CloseRecord.objects.create(
        session=session,
        opened_at=session.opened_at,
        opened_by=actor,
        closed_by=actor,
        closed_at=timezone.now(),
        opening_float=Decimal("100.00"),
        counted_total=Decimal("150.00"),
        kept_float=Decimal("100.00"),
        cash_tendered=Decimal("50.00"),
        cash_refunded=Decimal("0.00"),
        payments_received=Decimal("0.00"),
        expected_cash=Decimal("150.00"),
        difference=Decimal("0.00"),
        direction=Direction.BALANCED,
        recounts=0,
        denomination_set_version=1,
    )


def test_a_failed_dump_changes_nothing_about_the_close(tmp_path, export_dir, settings):
    """PRD §7: the backup prompt never blocks and a failed dump leaves the close as it was."""
    record = make_closed_session()
    before = CloseRecord.objects.values().get(pk=record.pk)
    failure_client(tmp_path, settings)

    with pytest.raises(CommandError):
        call_command("backup_database", "--source", "CLOSE")

    assert CloseRecord.objects.values().get(pk=record.pk) == before
    session = TradingSession.objects.get(pk=record.session_id)
    assert session.state == SessionState.POSTED
    assert not CloseAuditEntry.objects.exists()


# ------------------------------------------------------------------------------- the export


def test_export_rewrites_the_dump_verifies_the_copy_and_audits_the_hash(export_dir):
    """K5: the export succeeds only because the copy was re-read and hashed again."""
    manager = make_actor("MANAGER")
    run = finished_run(export_dir)

    result = backups.export(run, manager)

    assert result.sha256 == backups.sha256_of(export_dir / run.filename)
    assert result.size_bytes == len(DUMP_BYTES)
    assert (export_dir / run.filename).read_bytes() == DUMP_BYTES
    assert not any(path.name.startswith(".") for path in export_dir.iterdir()), "no temp files"
    facts = audit_facts(run)
    assert facts["filename"] == run.filename
    assert facts["size_bytes"] == str(len(DUMP_BYTES))
    assert facts["sha256"] == result.sha256
    assert "approved_by" not in facts
    entry = audit_rows(run, "exported").first()
    assert entry is not None and entry.actor_id == manager.pk


def test_export_is_refused_when_the_copy_does_not_carry_the_bytes(export_dir, monkeypatch):
    """§6/K5: differing bytes are `422 export_unverified` and the original dump is untouched."""
    manager = make_actor("MANAGER")
    run = finished_run(export_dir)

    def tampered_copy(source, target):
        target.write_bytes(b"not the same bytes at all")

    monkeypatch.setattr(backups, "_copy", tampered_copy)

    with pytest.raises(BusinessRule) as caught:
        backups.export(run, manager)

    assert caught.value.code == errors.EXPORT_UNVERIFIED
    assert caught.value.status_code == 422
    assert (export_dir / run.filename).read_bytes() == DUMP_BYTES
    assert not any(path.name.startswith(".") for path in export_dir.iterdir())
    assert not audit_rows(run).exists(), "a refused export leaves no success in the trail"


def test_export_names_the_missing_directory_and_refuses(export_dir, settings):
    """§6: a directory that is not there fails loudly with the reason, not a quiet success."""
    manager = make_actor("MANAGER")
    run = finished_run(export_dir)
    settings.BACKUP_EXPORT_DIR = str(export_dir / "unmounted")

    with pytest.raises(BusinessRule) as caught:
        backups.export(run, manager)

    assert caught.value.code == errors.EXPORT_UNVERIFIED
    assert "unmounted" in caught.value.message


def test_export_needs_a_finished_run(export_dir):
    """A FAILED run has no bytes to copy; 409 says so instead of exporting nothing."""
    manager = make_actor("MANAGER")
    run = finished_run(export_dir, status=BackupStatus.FAILED)

    with pytest.raises(BusinessRule) as caught:
        backups.export(run, manager)

    assert caught.value.code == errors.BACKUP_NOT_READY
    assert caught.value.status_code == 409


# ----------------------------------------------------------------------------- the download


def test_a_manager_downloads_the_file_and_the_trail_carries_the_hash(export_dir):
    """§6: managers take a copy directly; the audit row carries actor, name, size and hash."""
    manager = make_actor("MANAGER")
    run = finished_run(export_dir)

    download = backups.download(run, manager)
    try:
        assert download.handle.read() == DUMP_BYTES
    finally:
        download.handle.close()

    assert download.filename == run.filename
    assert download.sha256 == backups.sha256_of(export_dir / run.filename)
    facts = audit_facts(run)
    assert facts["sha256"] == download.sha256
    assert facts["size_bytes"] == str(len(DUMP_BYTES))
    assert "approved_by" not in facts
    assert audit_rows(run, "downloaded").first().actor_id == manager.pk


def test_a_cashier_needs_an_approver_and_the_trail_names_them(export_dir):
    """§6/§7 Authority: a cashier's download is a second-person rule, with both names recorded."""
    cashier = make_actor("CASHIER")
    manager = make_actor("MANAGER", pin="4321")
    run = finished_run(export_dir)

    with pytest.raises(BusinessRule) as refused:
        backups.download(run, cashier)
    assert refused.value.code == errors.APPROVAL_REQUIRED
    assert refused.value.status_code == 403
    assert not audit_rows(run).exists(), "a refused copy leaves no trail claiming one was taken"

    download = backups.download(
        run, cashier, approver_username=manager.username, approver_pin="4321"
    )
    try:
        assert download.handle.read() == DUMP_BYTES
    finally:
        download.handle.close()

    facts = audit_facts(run)
    assert facts["approved_by"] == manager.username
    entry = audit_rows(run, "downloaded").first()
    assert entry is not None and entry.actor_id == cashier.pk


def test_a_wrong_pin_takes_no_copy(export_dir):
    """The approval rule is `users.services.verify_approver`'s; a bad PIN is its refusal."""
    cashier = make_actor("CASHIER")
    manager = make_actor("MANAGER", pin="4321")
    run = finished_run(export_dir)

    with pytest.raises(BusinessRule):
        backups.download(run, cashier, approver_username=manager.username, approver_pin="0000")

    assert not audit_rows(run).exists()


def test_an_export_by_a_cashier_is_the_same_second_person_rule(export_dir):
    """App Settings §6.3-§6.4: a cashier's export carries the approver as well as the actor."""
    cashier = make_actor("CASHIER")
    manager = make_actor("ADMIN", pin="9999")
    run = finished_run(export_dir)

    with pytest.raises(BusinessRule) as refused:
        backups.export(run, cashier)
    assert refused.value.code == errors.APPROVAL_REQUIRED

    backups.export(run, cashier, approver_username=manager.username, approver_pin="9999")
    facts = audit_facts(run)
    assert facts["approved_by"] == manager.username
    assert audit_rows(run, "exported").first().actor_id == cashier.pk


def test_download_refuses_a_run_with_no_file_in_the_directory(export_dir, settings):
    """A row whose bytes are gone is a 409, not a stream of nothing."""
    manager = make_actor("MANAGER")
    run = finished_run(export_dir)
    settings.BACKUP_EXPORT_DIR = str(export_dir / "rotated-away")

    with pytest.raises(BusinessRule) as caught:
        backups.download(run, manager)

    assert caught.value.code == errors.BACKUP_NOT_READY


# ------------------------------------------------------------------------------- the list


def test_list_runs_is_newest_first_and_paginated():
    """app-settings §6.1: the last runs, newest first, in the shared page shape."""
    oldest = BackupRun.objects.create(
        filename="eixnpos-20261209-220000.sql",
        trigger_source="SCHEDULE",
        started_at=timezone.now() - timedelta(days=2),
        status=BackupStatus.SUCCEEDED,
    )
    middle = BackupRun.objects.create(
        filename="eixnpos-20261210-220000.sql",
        trigger_source="CLOSE",
        started_at=timezone.now() - timedelta(days=1),
        status=BackupStatus.FAILED,
        error="disk full",
    )
    newest = BackupRun.objects.create(
        filename="eixnpos-20261211-220000.sql", trigger_source="DASHBOARD"
    )

    first = backups.list_runs(1, 2)

    assert (first["count"], first["page"], first["page_size"], first["pages"]) == (3, 1, 2, 2)
    assert [row.id for row in first["results"]] == [newest.pk, middle.pk]
    assert first["results"][1].error == "disk full"
    assert first["results"][0].status == BackupStatus.RUNNING

    second = backups.list_runs(2, 2)
    assert [row.id for row in second["results"]] == [oldest.pk]


# ------------------------------------------------------------------------- no new coupling


def test_the_settings_default_to_the_runbooks_paths():
    """§6: `/export` and `mysqldump` are the deployment's defaults, overridable by environment.

    Read in a clean interpreter so the assertion is about `settings/base.py`, not about whatever
    the test process inherited: the runbook names both, and a deployment that mounts the volume
    elsewhere is the only reason to set them (docs/ops/deployment.md §3).
    """
    script = "\n".join(
        [
            "import django",
            "django.setup()",
            "from django.conf import settings",
            "print(settings.BACKUP_EXPORT_DIR)",
            "print(settings.MYSQLDUMP_BIN)",
        ]
    )
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(Path.home()),
        "PYTHONPATH": "src",
        "DJANGO_SETTINGS_MODULE": "eixnpos.settings.dev",
    }
    proc = subprocess.run(
        [sys.executable, "-c", script], env=env, capture_output=True, text=True, check=True
    )
    assert proc.stdout.splitlines() == ["/export", "mysqldump"]


def test_importing_the_backup_services_pulls_in_no_other_app():
    """spec §7 Coupling: what this module reaches for is a function call, never another app."""
    script = "\n".join(
        [
            "import sys",
            "import django",
            "django.setup()",
            "import json",
            "baseline = set(sys.modules)",
            "import eixnpos.apps.close.services",
            "leaks = sorted(",
            "    m for m in sys.modules",
            "    if m.startswith('eixnpos.apps.')",
            "    and not m.startswith('eixnpos.apps.close')",
            "    and m not in baseline",
            ")",
            "print(json.dumps(leaks))",
        ]
    )
    proc = subprocess.run(
        [sys.executable, "-c", script],
        env={
            "PATH": "/usr/bin:/bin",
            "HOME": str(Path.home()),
            "PYTHONPATH": "src",
            "DJANGO_SETTINGS_MODULE": "eixnpos.settings.dev",
        },
        capture_output=True,
        text=True,
        check=True,
    )
    assert proc.stdout.strip() == "[]", f"close.services imported app modules: {proc.stdout}"
