"""The export directory in force: shown, tested and saved (close spec §6/§7, app-settings §6.3).

One note per test, from the card's acceptance row:

- **Backup destination** — a missing path, a file and an unwritable path are each refused with
  the sentence the dump would fail with; a valid one saves and the next run writes there; the
  change is audited old → new.

The refusal is compared **string for string** with the `error` a run leaves on its `FAILED` row
for the same path: the panel and the dump call one helper, and this file is where that promise is
proved rather than assumed. The valid-path test asserts on the file `mysqldump` wrote, never on a
mock, and the export test proves the stored path is what the copy and its hash re-read resolve.

A `MYSQLDUMP_BIN` shell script stands in for the real client, exactly as `test_close_backups.py`
does, so the real process runner is exercised without a database client or a server.
"""

from __future__ import annotations

import itertools

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from django.core.management import call_command
from django.utils import timezone
from rest_framework.test import APIClient

from eixnpos.apps.close import errors
from eixnpos.apps.close.models import (
    BackupDestination,
    BackupDestinationAuditEntry,
    BackupRun,
    BackupStatus,
)
from eixnpos.apps.close.services import backups
from eixnpos.apps.users import services as users_services
from eixnpos.core.errors import BusinessRule

pytestmark = pytest.mark.django_db

User = get_user_model()

_seq = itertools.count(1)
_pins = itertools.count(2000)

#: What the stand-in client writes: recognisable bytes whose size and hash a test can check.
DUMP_BYTES = b"-- MySQL dump 10.13\nCREATE TABLE `sale` (id bigint);\n"


def next_id() -> int:
    return next(_seq)


def make_actor(role: str = "ADMIN") -> User:
    """An account; the PIN is a real hash so nothing here depends on a fake."""
    username = f"destination{next_id()}"
    pin = str(next(_pins))
    return User.objects.create(
        username=username,
        display_name=username.upper(),
        role=role,
        pin_hash=make_password(pin),
        pin_fingerprint=users_services.pin_fingerprint(pin),
    )


def signed_in(user: User) -> APIClient:
    api = APIClient()
    api.force_login(user)
    return api


def directory(tmp_path, name: str):
    """A real directory under the test's own temporary root."""
    path = tmp_path / name
    path.mkdir()
    return path


def dump_client(tmp_path, settings) -> None:
    """Point `MYSQLDUMP_BIN` at a script that streams `DUMP_BYTES` and exits zero."""
    script = tmp_path / f"client-{next_id()}.sh"
    script.write_text(f"#!/bin/sh\nprintf '%s' '{DUMP_BYTES.decode()}'\n")
    script.chmod(0o755)
    settings.MYSQLDUMP_BIN = str(script)


def finished_run(directory_path, *, filename: str = "eixnpos-20261214-120000.sql") -> BackupRun:
    """A `SUCCEEDED` run whose file is on disk in `directory_path` — no `RUNNING` row to collide."""
    (directory_path / filename).write_bytes(DUMP_BYTES)
    return BackupRun.objects.create(
        filename=filename,
        trigger_source="SCHEDULE",
        status=BackupStatus.SUCCEEDED,
        finished_at=timezone.now(),
        size_bytes=len(DUMP_BYTES),
    )


def run_error(directory_path, settings) -> str:
    """The sentence a run leaves on its `FAILED` row for `directory_path`."""
    settings.BACKUP_EXPORT_DIR = str(directory_path)
    run = BackupRun.objects.create(filename="failing.sql", trigger_source="SETTINGS")
    view = backups.run_dump(run)
    assert view.status == BackupStatus.FAILED
    assert view.error is not None
    return view.error


# ------------------------------------------------------------------------------ the path in force


def test_the_setting_is_in_force_until_a_row_exists(tmp_path, settings):
    """PRD §6.3: the deployment's `BACKUP_EXPORT_DIR` is the path in force on a fresh install."""
    default = directory(tmp_path, "deploy-export")
    settings.BACKUP_EXPORT_DIR = str(default)

    assert backups.export_directory() == default
    view = backups.destination()
    assert (view.path, view.source) == (str(default), backups.DEFAULT_SOURCE)
    assert (view.updated_at, view.updated_by) == (None, None)
    assert not BackupDestination.objects.exists(), "the default must not need a row"


# -------------------------------------------------------- the refusals the run agrees with


def test_a_missing_path_is_refused_with_the_runs_sentence(tmp_path, settings):
    """§7: a missing path is refused with the dump's sentence, and saved nowhere."""
    missing = tmp_path / "unmounted"
    admin = make_actor()
    expected = f"the export directory {missing} does not exist"
    assert run_error(missing, settings) == expected

    with pytest.raises(BusinessRule) as refused:
        backups.set_destination(str(missing), admin)

    assert refused.value.code == errors.BACKUP_DESTINATION_INVALID
    assert refused.value.status_code == 422
    assert refused.value.message == expected
    assert not BackupDestination.objects.exists(), "a refused path is never stored"


def test_a_file_is_refused_with_the_runs_sentence(tmp_path, settings):
    """§7: a path that is a file is refused with the run's own sentence."""
    target = tmp_path / "eixnpos-20261214.sql"
    target.write_bytes(DUMP_BYTES)
    admin = make_actor()
    expected = f"the export path {target} is not a directory"
    assert run_error(target, settings) == expected

    with pytest.raises(BusinessRule) as refused:
        backups.set_destination(str(target), admin)

    assert refused.value.message == expected
    assert refused.value.code == errors.BACKUP_DESTINATION_INVALID
    assert not BackupDestination.objects.exists()


def test_an_unwritable_path_is_refused_with_the_runs_sentence(tmp_path, settings):
    """§7: a directory the app cannot write to is refused with the run's own sentence."""
    locked = directory(tmp_path, "read-only-export")
    admin = make_actor()
    locked.chmod(0o555)
    try:
        expected = f"the export directory {locked} is not writable"
        assert run_error(locked, settings) == expected

        with pytest.raises(BusinessRule) as refused:
            backups.set_destination(str(locked), admin)

        assert refused.value.message == expected
        assert refused.value.code == errors.BACKUP_DESTINATION_INVALID
        assert not BackupDestination.objects.exists()
    finally:
        locked.chmod(0o755)


def test_a_relative_path_is_refused_with_the_runs_sentence(tmp_path, settings):
    """§6: the path is absolute, and the run says so too — one helper, one sentence."""
    admin = make_actor()
    settings.BACKUP_EXPORT_DIR = "export"
    run = BackupRun.objects.create(filename="relative.sql", trigger_source="SETTINGS")
    expected = backups.run_dump(run).error
    assert expected == "the export directory export is not an absolute path"

    with pytest.raises(BusinessRule) as refused:
        backups.set_destination("export", admin)

    assert refused.value.message == expected


def test_a_blank_path_is_refused_before_anything_is_tested(tmp_path):
    """PRD §6.3: "not empty" is the one rule the panel and the service share before the test."""
    admin = make_actor()

    with pytest.raises(BusinessRule) as refused:
        backups.set_destination("   ", admin)

    assert refused.value.message == "Enter the export directory's absolute path."
    assert refused.value.code == errors.BACKUP_DESTINATION_INVALID
    assert not BackupDestination.objects.exists()


# --------------------------------------------------------------------- a valid path takes effect


def test_a_valid_path_saves_and_the_next_dump_writes_there(tmp_path, settings):
    """§7: a valid path saves, and the next run puts the file there — asserted on the file."""
    deployed = directory(tmp_path, "deploy-export")
    chosen = directory(tmp_path, "chosen-export")
    settings.BACKUP_EXPORT_DIR = str(deployed)
    admin = make_actor()
    dump_client(tmp_path, settings)

    view = backups.set_destination(str(chosen), admin)

    assert (view.path, view.source, view.updated_by) == (
        str(chosen),
        backups.STORED_SOURCE,
        admin.display_name,
    )
    assert view.updated_at is not None

    call_command("backup_database", "--source", "SETTINGS", "--user", admin.username)

    run = BackupRun.objects.get()
    written = chosen / run.filename
    assert written.read_bytes() == DUMP_BYTES
    assert run.size_bytes == len(DUMP_BYTES) == written.stat().st_size
    assert not any(deployed.iterdir()), "the deployment default is no longer where dumps land"


def test_the_stored_path_is_what_the_export_copy_and_hash_resolve(tmp_path, settings):
    """§6/K5: the copy is made in the stored directory, and its hash is of the bytes read back."""
    deployed = directory(tmp_path, "deploy-export")
    chosen = directory(tmp_path, "chosen-export")
    settings.BACKUP_EXPORT_DIR = str(deployed)
    admin = make_actor()
    run = finished_run(chosen)

    backups.set_destination(str(chosen), admin)
    result = backups.export(run, admin)

    assert result.filename == run.filename
    assert result.size_bytes == len(DUMP_BYTES)
    assert result.sha256 == backups.sha256_of(chosen / run.filename)
    assert (chosen / run.filename).read_bytes() == DUMP_BYTES
    assert not any(deployed.iterdir())


def test_saving_the_path_already_in_force_writes_nothing(tmp_path, settings):
    """A "test and save" that changes nothing creates no row and claims no move in the trail."""
    deployed = directory(tmp_path, "deploy-export")
    settings.BACKUP_EXPORT_DIR = str(deployed)
    admin = make_actor()

    view = backups.set_destination(str(deployed), admin)

    assert (view.path, view.source) == (str(deployed), backups.DEFAULT_SOURCE)
    assert not BackupDestination.objects.exists()
    assert not BackupDestinationAuditEntry.objects.exists()


# ------------------------------------------------------------------------------------ the audit


def test_the_change_is_audited_old_to_new(tmp_path, settings):
    """PRD §6.3: the change is audited with the old path (the setting) and the new one."""
    deployed = directory(tmp_path, "deploy-export")
    first = directory(tmp_path, "first-export")
    second = directory(tmp_path, "second-export")
    settings.BACKUP_EXPORT_DIR = str(deployed)
    admin = make_actor()

    backups.set_destination(str(first), admin)
    backups.set_destination(str(second), admin)

    stored = BackupDestination.objects.get(pk=backups.DESTINATION_PK)
    assert stored.path == str(second)
    assert stored.updated_by_id == admin.pk

    rows = list(BackupDestinationAuditEntry.objects.filter(subject=stored).order_by("pk"))
    assert len(rows) == 2
    assert [(row.action, row.field) for row in rows] == [("updated", "path")] * 2
    assert (rows[0].old_value, rows[0].new_value) == (str(deployed), str(first))
    assert (rows[1].old_value, rows[1].new_value) == (str(first), str(second))
    assert {row.actor_id for row in rows} == {admin.pk}


# ------------------------------------------------------------------------------------- the API


def test_a_manager_reads_the_destination_in_force(tmp_path, settings):
    """Appendix §6: the panel's read is manager/admin, and it names where the path came from."""
    deployed = directory(tmp_path, "deploy-export")
    settings.BACKUP_EXPORT_DIR = str(deployed)
    manager = make_actor("MANAGER")

    response = signed_in(manager).get("/api/backups/destination")

    assert response.status_code == 200
    assert response.json() == {
        "path": str(deployed),
        "source": backups.DEFAULT_SOURCE,
        "updated_at": None,
        "updated_by": None,
    }


def test_a_cashier_cannot_read_or_write_the_destination(tmp_path, settings):
    """§7 Authority: the destination is the supervisors' view; a cashier is refused both verbs."""
    deployed = directory(tmp_path, "deploy-export")
    settings.BACKUP_EXPORT_DIR = str(deployed)
    cashier = make_actor("CASHIER")
    api = signed_in(cashier)

    assert api.get("/api/backups/destination").status_code == 403
    assert (
        api.patch("/api/backups/destination", {"path": str(deployed)}, format="json").status_code
        == 403
    )


def test_a_manager_reads_but_does_not_change_the_destination(tmp_path, settings):
    """PRD §6.3: only an admin changes it; a manager's PATCH is refused before any test runs."""
    deployed = directory(tmp_path, "deploy-export")
    other = directory(tmp_path, "other-export")
    settings.BACKUP_EXPORT_DIR = str(deployed)
    manager = make_actor("MANAGER")

    refused = signed_in(manager).patch(
        "/api/backups/destination", {"path": str(other)}, format="json"
    )

    assert refused.status_code == 403
    assert not BackupDestination.objects.exists()


def test_an_admin_saves_a_valid_path_through_the_api(tmp_path, settings):
    """§6: PATCH saves only on success and answers the path in force, now `STORED`."""
    deployed = directory(tmp_path, "deploy-export")
    chosen = directory(tmp_path, "chosen-export")
    settings.BACKUP_EXPORT_DIR = str(deployed)
    admin = make_actor("ADMIN")

    response = signed_in(admin).patch(
        "/api/backups/destination", {"path": str(chosen)}, format="json"
    )

    assert response.status_code == 200
    body = response.json()
    assert (body["path"], body["source"], body["updated_by"]) == (
        str(chosen),
        backups.STORED_SOURCE,
        admin.display_name,
    )
    assert body["updated_at"] is not None
    assert BackupDestination.objects.get(pk=backups.DESTINATION_PK).path == str(chosen)


def test_a_refused_path_answers_422_with_the_runs_sentence(tmp_path, settings):
    """§6: the wire carries the dump's own sentence, and nothing is stored."""
    deployed = directory(tmp_path, "deploy-export")
    settings.BACKUP_EXPORT_DIR = str(deployed)
    missing = tmp_path / "unmounted"
    admin = make_actor("ADMIN")
    expected = f"the export directory {missing} does not exist"

    response = signed_in(admin).patch(
        "/api/backups/destination", {"path": str(missing)}, format="json"
    )

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == errors.BACKUP_DESTINATION_INVALID
    assert error["message"] == expected
    assert error["fields"] == {"path": expected}
    assert not BackupDestination.objects.exists()
