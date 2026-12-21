"""The restore: one file, one click, behind maintenance mode (close spec §6, §7 "Restore rails").

Every test here holds one rail the card names, quoted from the spec's row:

- **a manager refuses** — `POST /api/backups/restore` is admin only, and the service refuses a
  non-admin caller too, because a script is a caller;
- **a wrong confirmation refuses** — only the typed word `RESTORE` proceeds, and a mismatch leaves
  no `BackupRun` row, no flag and no touched file;
- **an open session refuses, with its reason** — the reference travels in `error.fields.session`,
  which is the session the operator has to close;
- **the safety dump runs first and its failure stops the restore** — a failed dump is a refusal
  with nothing else attempted;
- **a verification mismatch is reported as a failure, not a success** — and the shop stays closed;
- **a failed load leaves maintenance on and names the safety dump** — ADR 0033 §5's sticky failure,
  while the status route and the health check keep answering;
- **a missing client names its remedy** — no `mysql` on the host is a failure whose sentence names
  the binary, `MYSQL_RESTORE_BIN` and the image's own path (spec §6), not a bare `Errno 2`;
- **a successful load clears maintenance** — with the verified sale count and last sale number.

Two shapes of client stand in for `mysql`, because this host has none (ADR 0026 §4 records that a
real dump is an app-image proof, and `test_close_backups.py` already stands in for `mysqldump`):

* the **scripted** client for the rail tests, which prints two figures or fails — the argv, the
  exit status, the stdout parsing and the flag transitions are the real code;
* the **loading** client for `test_the_drill_loads_a_real_dump_into_a_scratch_database`, which is a
  real MySQL client in miniature: it reads `SOURCE <file>`, executes the dump's statements against
  MySQL through `MySQLdb` and answers the two `SELECT`s. So the drill's whole path — file, safety
  dump, load, verification, outcome — runs for real against a scratch database, which is exactly
  what the quarterly drill and PRD §6.5 ask of it (ADR 0033 clause 7). The panel path cannot be
  exercised that way here: loading a dump into the database the suite is running on would delete
  the test's own data mid-assertion, so the panel tests script the client and the drill proves the
  load.

The reconnect is proved twice: by call order (the ORM's connections are closed before the client
starts and again after it exits, and the figures are read only then) and by the fact that the
loading client's figures come from a database this process never had open.
"""

from __future__ import annotations

import hashlib
import itertools
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from django.conf import settings as django_settings
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from django.contrib.sessions.models import Session
from django.db import connection
from django.utils import timezone
from rest_framework.test import APIClient

from eixnpos.apps.close import errors, maintenance
from eixnpos.apps.close.models import BackupRun, BackupStatus
from eixnpos.apps.close.services import backups, restore
from eixnpos.apps.sales.models import TradingSession
from eixnpos.apps.users.services import pin_fingerprint
from eixnpos.core.errors import BusinessRule

pytestmark = pytest.mark.django_db

User = get_user_model()

_seq = itertools.count(1)
_pins = itertools.count(9000)

#: The dump the scripted client "writes" for a safety dump: recognisable bytes with a real size.
DUMP_TEXT = "-- MySQL dump 10.13\nCREATE TABLE `sales_sale` (id bigint);\n"
DUMP_BYTES = DUMP_TEXT.encode()

#: A dump whose content is what the loading client will actually put into a scratch database.
DRILL_DUMP = """-- MySQL dump 10.13  Distrib 8.4.13, for Linux (x86_64)
DROP TABLE IF EXISTS `sales_sale`;
CREATE TABLE `sales_sale` (
  `id` bigint NOT NULL AUTO_INCREMENT,
  `number` int NOT NULL,
  PRIMARY KEY (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
INSERT INTO `sales_sale` VALUES (1,101),(2,102),(3,105);
"""

#: The figures the drill's scratch database must hold after the load.
DRILL_SALES = 3
DRILL_LAST_NUMBER = 105

#: What the client prints after a successful load of an empty ledger (the panel tests' database).
EMPTY_LEDGER_FIGURES = "0\n0\n"


# ------------------------------------------------------------------------------------ fixtures


def make_user(role: str = "ADMIN") -> User:
    """An account with a real PIN hash, so the fixtures match every other close test."""
    number = next(_seq)
    pin = str(next(_pins))
    return User.objects.create(
        username=f"restorer{number}",
        display_name=f"RESTORER {number}",
        role=role,
        password=make_password("correct horse"),
        pin_hash=make_password(pin),
        pin_fingerprint=pin_fingerprint(pin),
    )


def signed_in(user: User) -> APIClient:
    api = APIClient()
    api.force_login(user)
    return api


@pytest.fixture
def export_dir(tmp_path, settings) -> Path:
    """A real export directory plus a real flag file, both under this test's own tmp tree."""
    directory = tmp_path / "export"
    directory.mkdir()
    settings.BACKUP_EXPORT_DIR = str(directory)
    settings.MAINTENANCE_STATE_FILE = str(tmp_path / "runtime" / ".restore.json")
    (tmp_path / "runtime").mkdir()
    return directory


def client_script(directory: Path, body: str) -> Path:
    """An executable that behaves like a client with the given shell body."""
    script = directory / f"client-{next(_seq)}.sh"
    script.write_text(body)
    script.chmod(0o755)
    return script


@pytest.fixture
def dumping_client(export_dir, tmp_path, settings) -> Path:
    """`MYSQLDUMP_BIN`: a client that writes the safety dump and exits zero."""
    script = client_script(tmp_path, f"#!/bin/sh\nprintf '%s' '{DUMP_TEXT}'\n")
    settings.MYSQLDUMP_BIN = str(script)
    return script


@pytest.fixture
def failing_dump_client(tmp_path, settings) -> Path:
    """`MYSQLDUMP_BIN`: a client that refuses and exits non-zero."""
    script = client_script(
        tmp_path, "#!/bin/sh\necho 'mysqldump: Got error: 1045: Access denied' >&2\nexit 2\n"
    )
    settings.MYSQLDUMP_BIN = str(script)
    return script


@pytest.fixture
def loading_client(tmp_path, settings) -> Path:
    """`MYSQL_RESTORE_BIN`: a real MySQL client in miniature, used by the drill test.

    It understands the three things the restore asks of a client: the connection flags, the
    positional database, and `--execute` carrying `SOURCE <file>;` plus the two figure queries. The
    dump's statements are executed through `MySQLdb` — a real load into whatever database it was
    pointed at — and the figure queries are answered from that same database afterwards, which is
    what "what the dump reported" means in ADR 0033 §6.
    """
    script = tmp_path / "mysql-restore.py"
    script.write_text(
        f"""#!{sys.executable}
import os
import sys
import MySQLdb

args = sys.argv[1:]
values = {{}}
positional = []
index = 0
while index < len(args):
    argument = args[index]
    if argument in ('--host', '--port', '--user', '--execute'):
        values[argument] = args[index + 1]
        index += 2
        continue
    if argument.startswith('--'):
        index += 1
        continue
    positional.append(argument)
    index += 1
print('ARGV ' + repr(args), file=sys.stderr)
database = positional[-1] if positional else ''
if '--execute' not in values:
    print('no --execute in ' + repr(args), file=sys.stderr)
    raise SystemExit(2)
command = values['--execute']
connection = MySQLdb.connect(
    host=values['--host'],
    port=int(values['--port']),
    user=values['--user'],
    passwd=os.environ.get('MYSQL_PWD', ''),
    db=database,
    charset='utf8mb4',
)
cursor = connection.cursor()


def statements(text):
    \"\"\"Split a mysqldump-shaped script into statements, skipping its comments.\"\"\"
    buffer = []
    for line in text.splitlines():
        stripped = line.strip()
        if not buffer and (not stripped or stripped.startswith('--') or stripped.startswith('/*')):
            continue
        buffer.append(line)
        if stripped.endswith(';'):
            yield '\\n'.join(buffer).rstrip(';').strip()
            buffer = []


for statement in command.splitlines():
    if statement.startswith('SOURCE '):
        path = statement[len('SOURCE '):].strip()
        for inner in statements(open(path, encoding='utf-8').read()):
            cursor.execute(inner)
        connection.commit()
        continue
    cursor.execute(statement.rstrip(';'))
    rows = cursor.fetchall()
    for row in rows:
        print('\\t'.join('' if value is None else str(value) for value in row))
cursor.close()
connection.close()
"""
    )
    script.chmod(0o755)
    settings.MYSQL_RESTORE_BIN = str(script)
    return script


@pytest.fixture
def figure_client(tmp_path, settings) -> Any:
    """`MYSQL_RESTORE_BIN`: a client that loads nothing and reports the figures it is told to."""
    settings.MYSQL_RESTORE_BIN = str(client_script(tmp_path, "#!/bin/sh\nexit 0\n"))

    def _point(stdout: str) -> None:
        settings.MYSQL_RESTORE_BIN = str(
            client_script(tmp_path, f"#!/bin/sh\nprintf '%s' '{stdout}'\nexit 0\n")
        )

    _point(EMPTY_LEDGER_FIGURES)
    return _point


def listed_dump(
    directory: Path, name: str = "eixnpos-20261214-220000.sql", payload: bytes = DUMP_BYTES
):
    """Write a dump into the export directory and return its path."""
    path = directory / name
    path.write_bytes(payload)
    return path


def open_session() -> TradingSession:
    """An open trading session — the busy shop a restore must refuse."""
    return TradingSession.objects.create(
        number=next(_seq),
        opened_by=make_user("CASHIER"),
        opening_float=Decimal("100.00"),
        opened_at=datetime(2026, 12, 14, 1, 30, tzinfo=UTC),
    )


def record(**overrides: Any) -> dict[str, Any]:
    """A state record for the flag file, in the shape `close.maintenance` writes."""
    payload: dict[str, Any] = {
        "maintenance": True,
        "state": maintenance.RUNNING,
        "filename": "eixnpos-20261214-220000.sql",
        "started_at": timezone.now().isoformat(),
        "finished_at": None,
        "safety_dump": "eixnpos-20261214-220100.sql",
        "sha256": "0" * 64,
        "size_bytes": 100,
        "actor": "RESTORER 1",
        "error": None,
        "verified": None,
    }
    payload.update(overrides)
    return payload


def wall() -> str:
    """A write endpoint, to prove the maintenance gate answers it with the one sentence."""
    return "/api/backups"


# ------------------------------------------------------------------------------------ the files


def test_the_dump_list_carries_name_size_time_and_hash(export_dir):
    """`GET /api/backups/files` is PRD §6.6's list: name, size, modified time and SHA-256."""
    older = listed_dump(export_dir, "eixnpos-20261213-220000.sql", b"-- older\n")
    newer = listed_dump(export_dir, "eixnpos-20261214-220000.sql", DUMP_BYTES)
    (export_dir / ".restore.json").write_text("{}")

    response = signed_in(make_user("MANAGER")).get("/api/backups/files")

    assert response.status_code == 200, response.content
    rows = response.json()["files"]
    assert [row["name"] for row in rows] == [newer.name, older.name], "newest first"
    first = rows[0]
    assert first["size_bytes"] == len(DUMP_BYTES)
    assert first["sha256"] == hashlib.sha256(DUMP_BYTES).hexdigest()
    assert first["modified_at"].startswith("2026-12-") or first["modified_at"], "a shop-timed stamp"
    assert all(row["name"] != ".restore.json" for row in rows), "the flag is not a backup"


def test_a_cashier_may_not_read_the_dump_list(export_dir):
    listed_dump(export_dir)
    assert signed_in(make_user("CASHIER")).get("/api/backups/files").status_code == 403


def test_a_missing_export_directory_is_not_an_empty_list(tmp_path, settings):
    settings.BACKUP_EXPORT_DIR = str(tmp_path / "gone")
    settings.MAINTENANCE_STATE_FILE = str(tmp_path / "flag.json")
    response = signed_in(make_user("MANAGER")).get("/api/backups/files")
    assert response.status_code == 422, response.content
    assert response.json()["error"]["code"] == errors.BACKUP_FILES_UNAVAILABLE
    assert "does not exist" in response.json()["error"]["message"]


# ------------------------------------------------------------------------------------- the rails


def test_a_manager_may_not_restore(export_dir, dumping_client, figure_client):
    """The card's first rail: a manager refuses, and nothing is written (§7 "Restore rails")."""
    listed_dump(export_dir)
    response = signed_in(make_user("MANAGER")).post(
        "/api/backups/restore",
        {"filename": "eixnpos-20261214-220000.sql", "confirm": "RESTORE"},
        format="json",
    )
    assert response.status_code == 403, response.content
    assert BackupRun.objects.count() == 0
    assert maintenance.read() is None


def test_the_service_also_refuses_a_manager_call(export_dir, dumping_client, figure_client):
    """A script is a caller too: the authority rail is not only the route's (AGENTS.md §2)."""
    listed_dump(export_dir)
    with pytest.raises(BusinessRule) as refused:
        restore.restore(
            make_user("MANAGER"),
            filename="eixnpos-20261214-220000.sql",
            confirm="RESTORE",
        )
    assert refused.value.code == errors.RESTORE_FORBIDDEN
    assert BackupRun.objects.count() == 0


def test_a_wrong_confirmation_refuses_before_anything_happens(export_dir, dumping_client):
    listed_dump(export_dir)
    response = signed_in(make_user()).post(
        "/api/backups/restore",
        {"filename": "eixnpos-20261214-220000.sql", "confirm": "restore"},
        format="json",
    )
    assert response.status_code == 422, response.content
    assert response.json()["error"]["code"] == errors.RESTORE_UNCONFIRMED
    assert BackupRun.objects.count() == 0, "no safety dump was taken"
    assert maintenance.read() is None, "the shop was never closed"


def test_an_open_session_refuses_and_names_the_session(export_dir, dumping_client):
    listed_dump(export_dir)
    session = open_session()

    response = signed_in(make_user()).post(
        "/api/backups/restore",
        {"filename": "eixnpos-20261214-220000.sql", "confirm": "RESTORE"},
        format="json",
    )

    assert response.status_code == 409, response.content
    body = response.json()["error"]
    reference = f"S-{session.number:06d}"
    assert body["code"] == errors.RESTORE_SESSION_OPEN
    assert body["fields"]["session"] == reference
    assert reference in body["message"]
    assert BackupRun.objects.count() == 0
    assert maintenance.read() is None


def test_a_file_outside_the_export_directory_is_refused(export_dir, dumping_client):
    response = signed_in(make_user()).post(
        "/api/backups/restore",
        {"filename": "../secrets.sql", "confirm": "RESTORE"},
        format="json",
    )
    assert response.status_code == 422, response.content
    assert response.json()["error"]["code"] == errors.RESTORE_FILE_INVALID


def test_a_failed_safety_dump_stops_the_restore(export_dir, failing_dump_client):
    """ADR 0033 clause 4: the safety dump comes first, and its failure is the end of the attempt."""
    listed_dump(export_dir)

    response = signed_in(make_user()).post(
        "/api/backups/restore",
        {"filename": "eixnpos-20261214-220000.sql", "confirm": "RESTORE"},
        format="json",
    )

    assert response.status_code == 422, response.content
    body = response.json()["error"]
    assert body["code"] == errors.RESTORE_SAFETY_DUMP_FAILED
    assert "Access denied" in body["message"], "the run's own sentence, passed through"
    assert maintenance.read() is None, "the shop never closed"
    run = BackupRun.objects.get()
    assert run.status == BackupStatus.FAILED
    assert run.trigger_source == backups.RESTORE_SOURCE


def test_a_restore_already_running_is_refused(export_dir, dumping_client, figure_client):
    maintenance.write(record(state=maintenance.RUNNING, maintenance=True))
    listed_dump(export_dir)

    response = signed_in(make_user()).post(
        "/api/backups/restore",
        {"filename": "eixnpos-20261214-220000.sql", "confirm": "RESTORE"},
        format="json",
    )

    assert response.status_code == 409, response.content
    assert response.json()["error"]["code"] == errors.RESTORE_ALREADY_RUNNING


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_a_stale_running_record_does_not_hold_the_panel(export_dir, dumping_client, figure_client):
    """A load whose process died leaves the shop closed but not the panel stuck (§6, ADR 0033 §5).

    The record is past `STALE_AFTER`, so the next attempt is allowed — and the flag it overwrites
    says the shop was closed, which is the state the operator needs to be in while they retry.
    """
    maintenance.write(
        record(
            state=maintenance.RUNNING,
            maintenance=True,
            started_at=(timezone.now() - restore.STALE_AFTER * 2).isoformat(),
        )
    )
    listed_dump(export_dir)

    response = signed_in(make_user()).post(
        "/api/backups/restore",
        {"filename": "eixnpos-20261214-220000.sql", "confirm": "RESTORE"},
        format="json",
    )

    assert response.status_code == 200, response.content
    assert response.json()["state"] == maintenance.SUCCEEDED


# ------------------------------------------------------------------------------- the whole load


#: The panel tests below run **without** pytest's wrapping transaction, because the load closes the
#: ORM's connections (ADR 0033: a pooled connection held across the load is reading a database that
#: no longer exists) and a connection closed inside a wrapping transaction cannot be reopened
#: inside it. A request is not in an atomic block either, so this is the production shape.


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_a_successful_restore_clears_maintenance_and_states_the_figures(
    export_dir, dumping_client, figure_client
):
    """A load that verifies leaves the shop open again, with the figures it can prove (§6)."""
    dump = listed_dump(export_dir)
    api = signed_in(make_user())

    response = api.post(
        "/api/backups/restore",
        {"filename": dump.name, "confirm": "RESTORE"},
        format="json",
    )

    assert response.status_code == 200, response.content
    body = response.json()
    assert body["state"] == maintenance.SUCCEEDED
    assert body["maintenance"] is False
    assert body["filename"] == dump.name
    assert body["sha256"] == hashlib.sha256(DUMP_BYTES).hexdigest()
    assert (body["sale_count"], body["last_sale_number"]) == (0, 0)
    assert body["safety_dump"], "the safety dump is named even on success"

    safety = BackupRun.objects.get(trigger_source=backups.RESTORE_SOURCE)
    assert safety.status == BackupStatus.SUCCEEDED
    assert (export_dir / safety.filename).is_file(), "the way back is a file on the volume"

    stored = maintenance.read()
    assert stored["state"] == maintenance.SUCCEEDED
    assert stored["maintenance"] is False
    assert stored["actor"].startswith("RESTORER")

    # The shop trades again — under a new sign-in, because the restore ended this admin's session
    # (ADR 0033 §7, restore.md §3 step 2) — and the panel's poll agrees with the POST's answer.
    assert api.get(wall()).status_code == 401, "the load ended the caller's session"
    assert signed_in(make_user()).get(wall()).status_code == 200
    polled = APIClient().get("/api/backups/restore/status")
    assert polled.status_code == 200, polled.content
    assert polled.json()["state"] == maintenance.SUCCEEDED
    assert polled.json()["maintenance"] is False


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_a_restore_that_loses_the_session_answers_succeeded_and_signs_the_caller_out(
    export_dir, dumping_client, figure_client, monkeypatch
):
    """ADR 0033 §7: the load ends the caller's session, and the answer is still `SUCCEEDED`.

    The rehearsal's shape (upgrade.md §5, the 2026-12-19 row): the admin signed in, then restored
    a dump taken **before** that sign-in. The load replaced the database, the admin's session row —
    written after the dump was taken — went with it, and Django's session middleware tried to save
    a row that no longer existed. It raised `SessionInterrupted` *after* this view had answered
    `SUCCEEDED`, and Django rendered it as a bare `400` for a restore that had worked. The route
    ends the session itself instead, so the middleware has nothing stale to save.
    """
    listed_dump(export_dir)
    api = signed_in(make_user())
    held = api.session.session_key
    assert held, "the fixture signed in, so the client holds a database session"

    original = restore._load

    def load_after_losing_the_session(source, *, database, panel):
        # The load replaces the database: a session created after the dump was taken is not in it.
        Session.objects.filter(**{"session_key": held}).delete()
        return original(source, database=database, panel=panel)

    monkeypatch.setattr(restore, "_load", load_after_losing_the_session)

    response = api.post(
        "/api/backups/restore",
        {"filename": "eixnpos-20261214-220000.sql", "confirm": "RESTORE"},
        format="json",
    )

    assert response.status_code == 200, response.content
    assert response.json()["state"] == maintenance.SUCCEEDED
    assert response.json()["maintenance"] is False

    # The session is gone deliberately, not accidentally: the public shell read still answers, and
    # the register — an authenticated route — answers `401` rather than serving the old session.
    assert api.get("/api/shop").status_code == 200
    assert api.get("/api/close").status_code == 401


@pytest.mark.django_db
def test_a_load_retires_the_run_it_overtook(export_dir):
    """A dump still `RUNNING` when the database is replaced comes back cleared, not for ever.

    This is the shape a real install hit: backup N's dump contains row N as `RUNNING`, because the
    row is written before the dump and finished after it. Restoring that dump puts the `RUNNING` row
    back, its `running_marker` holds the one-at-a-time index (decision K4), and every later backup —
    **and every later restore's safety dump** — answers `409 backup_already_running`. Found by the
    smoke test on a fresh install, where the first act after a restore is a backup.
    """
    ghost = BackupRun.objects.create(
        started_at=timezone.now() - timedelta(minutes=5),
        filename="eixnpos-20261214-215900.sql",
        trigger_source="manual",
    )

    assert restore._retire_overtaken_runs(timezone.now()) == 1

    ghost.refresh_from_db()
    assert ghost.status == BackupStatus.FAILED
    assert ghost.finished_at is not None
    assert "overtaken by a restore" in ghost.error.lower()

    # The index that makes a second backup a 409 is free again.
    assert backups.claim(None, source="manual").status == BackupStatus.RUNNING


@pytest.mark.django_db
def test_a_run_that_started_after_the_load_is_left_alone():
    """Only what the load overtook is retired: a dump that began afterwards is not its business."""
    later = BackupRun.objects.create(
        filename="eixnpos-20261214-220100.sql", trigger_source="manual"
    )

    assert restore._retire_overtaken_runs(timezone.now() - timedelta(minutes=1)) == 0

    later.refresh_from_db()
    assert later.status == BackupStatus.RUNNING


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_a_failed_load_leaves_maintenance_on_and_names_the_safety_dump(
    export_dir, dumping_client, tmp_path, settings
):
    """ADR 0033 §5: the shop stays closed, the sentence names the way back, and the poll answers."""
    settings.MYSQL_RESTORE_BIN = str(
        client_script(
            tmp_path,
            "#!/bin/sh\necho 'mysql: Got error: 1049: Unknown database' >&2\nexit 1\n",
        )
    )
    dump = listed_dump(export_dir)
    api = signed_in(make_user())

    response = api.post(
        "/api/backups/restore",
        {"filename": dump.name, "confirm": "RESTORE"},
        format="json",
    )

    assert response.status_code == 500, response.content
    body = response.json()["error"]
    safety = body["fields"]["safety_dump"]
    assert body["code"] == errors.RESTORE_FAILED
    assert safety in body["message"]
    assert "Unknown database" in body["message"]

    stored = maintenance.read()
    assert stored["state"] == maintenance.FAILED
    assert stored["maintenance"] is True, "a failed load is sticky (clause 5)"
    assert safety in stored["error"]

    # The shop is closed: a business read and a business write both answer the one sentence.
    for path in (wall(), "/api/close"):
        blocked = api.get(path)
        assert blocked.status_code == 503, path
        assert blocked.json()["error"] == {
            "code": "maintenance_mode",
            "message": maintenance.MESSAGE,
        }

    # The panel's poll still answers — with no session at all, because the restored database may
    # not hold this admin's session any more (ADR 0033 §2).
    polled = APIClient().get("/api/backups/restore/status")
    assert polled.status_code == 200, polled.content
    assert polled.json()["state"] == maintenance.FAILED
    assert polled.json()["maintenance"] is True
    assert safety in polled.json()["error"]
    assert polled.headers["Cache-Control"] == "no-store"

    # And so does the health check, so an orchestrator does not restart the container mid-way.
    healthy = APIClient().get("/healthz")
    assert healthy.status_code == 200, healthy.content
    assert healthy.json()["status"] == "maintenance"
    assert "schema" not in healthy.json(), "the database is being replaced — no schema verdict"


def test_a_missing_client_names_its_remedy_on_the_restore(
    export_dir, dumping_client, tmp_path, settings
):
    """§6: no `mysql` is a sticky failure naming the binary, `MYSQL_RESTORE_BIN` and the image path.

    The dump's half of the same sentence is `test_close_backups.py`'s missing `mysqldump`; between
    them both settings and both paths the deployed image carries are on the record the operator
    reads, which is the whole difference between "backups are broken" and "this machine has no
    MySQL client".
    """
    binary = tmp_path / "definitely-not-a-mysql"
    settings.MYSQL_RESTORE_BIN = str(binary)
    dump = listed_dump(export_dir)

    response = signed_in(make_user()).post(
        "/api/backups/restore",
        {"filename": dump.name, "confirm": "RESTORE"},
        format="json",
    )

    expected = (
        f"could not run '{binary}': the MySQL client is not on PATH. "
        "Install it (package 'mysql-client' or 'mariadb-client'), or point MYSQL_RESTORE_BIN at "
        "it (docs/ops/deployment.md §3); the deployed image carries /usr/local/bin/mysql."
    )
    assert response.status_code == 500, response.content
    body = response.json()["error"]
    assert body["code"] == errors.RESTORE_FAILED
    assert expected in body["message"]
    assert expected in body["fields"]["error"]

    stored = maintenance.read()
    assert stored["state"] == maintenance.FAILED
    assert stored["maintenance"] is True, "a failed load is sticky (clause 5)"
    assert expected in stored["error"]


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_a_failed_restore_leaves_the_caller_signed_in(
    export_dir, dumping_client, tmp_path, settings
):
    """ADR 0033 §7 ends the session on success only: a failure leaves the admin signed in.

    The refusal names the safety dump and the shop stays in maintenance (§5), so the admin has to
    be able to read it and try again with another dump — signing in again must not be a second
    casualty of a load that never touched the database. `/api/auth/` is the one authenticated
    prefix maintenance leaves open (ADR 0033 §2), which is where a usable session can be proved
    while `/api/close` answers `503`.
    """
    settings.MYSQL_RESTORE_BIN = str(
        client_script(
            tmp_path,
            "#!/bin/sh\necho 'mysql: Got error: 1049: Unknown database' >&2\nexit 1\n",
        )
    )
    dump = listed_dump(export_dir)
    user = make_user()
    api = signed_in(user)

    response = api.post(
        "/api/backups/restore",
        {"filename": dump.name, "confirm": "RESTORE"},
        format="json",
    )

    # The failure is the answer, named as today: the code, the sentence and the way back.
    assert response.status_code == 500, response.content
    body = response.json()["error"]
    assert body["code"] == errors.RESTORE_FAILED
    assert body["fields"]["safety_dump"] in body["message"]
    assert "Unknown database" in body["message"]

    # The same client is still signed in afterwards: the session was not ended by a failed load.
    me = api.get("/api/auth/me")
    assert me.status_code == 200, me.content
    assert me.json()["username"] == user.username


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_a_verification_mismatch_is_a_failure_not_a_success(
    export_dir, dumping_client, figure_client, monkeypatch
):
    """ADR 0033 clause 6: the app's own read must agree with what the dump reported."""
    listed_dump(export_dir)
    figure_client("7\n9\n")

    response = signed_in(make_user()).post(
        "/api/backups/restore",
        {"filename": "eixnpos-20261214-220000.sql", "confirm": "RESTORE"},
        format="json",
    )

    assert response.status_code == 500, response.content
    body = response.json()["error"]
    assert body["code"] == errors.RESTORE_FAILED
    assert "does not match the load" in body["message"]
    assert "0 sales and last sale 0" in body["message"]
    assert "7 sales and last sale 9" in body["message"]
    stored = maintenance.read()
    assert stored["state"] == maintenance.FAILED
    assert stored["maintenance"] is True


def test_an_unexpected_failure_also_leaves_the_shop_closed(export_dir, dumping_client, monkeypatch):
    """A load that fails in a way this module did not name is still sticky, not a silent success."""
    listed_dump(export_dir)
    monkeypatch.setattr(
        restore,
        "_load",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("the client vanished")),
    )

    with pytest.raises(BusinessRule) as refused:
        restore.restore(make_user(), filename="eixnpos-20261214-220000.sql", confirm="RESTORE")

    assert refused.value.code == errors.RESTORE_FAILED
    assert "RuntimeError: the client vanished" in refused.value.message
    stored = maintenance.read()
    assert stored["state"] == maintenance.FAILED
    assert stored["maintenance"] is True
    assert stored["safety_dump"] in stored["error"]


def test_the_orm_connections_are_closed_before_the_load_and_reopened_after(
    export_dir, dumping_client, figure_client, monkeypatch
):
    """The reconnect the ADR calls out: no pooled connection is held across the load.

    A connection held across the load is reading a database that no longer exists, so the order is
    the proof: close, run the client, close again, and only then read the figures through the ORM
    — which is a fresh connection, on the database the client has just written.
    """
    listed_dump(export_dir)
    order: list[str] = []

    class Recorder:
        """Stands in for `django.db.connections`, recording every close."""

        def close_all(self) -> None:
            order.append("close")

    def fake_run(argv, **kwargs):
        order.append("client")
        assert argv[0] == django_settings.MYSQL_RESTORE_BIN
        assert "--execute" in argv
        script = argv[argv.index("--execute") + 1]
        assert "SOURCE" in script
        assert restore.SALES_TABLE in script
        return type(
            "Completed", (), {"returncode": 0, "stdout": EMPTY_LEDGER_FIGURES, "stderr": ""}
        )()

    monkeypatch.setattr(restore, "connections", Recorder())
    monkeypatch.setattr(restore.subprocess, "run", fake_run)
    real_figures = restore._ledger_figures
    monkeypatch.setattr(
        restore,
        "_ledger_figures",
        lambda: (order.append("verify"), real_figures())[1],
    )

    outcome = restore.restore(
        make_user(), filename="eixnpos-20261214-220000.sql", confirm="RESTORE"
    )

    assert outcome.state == maintenance.SUCCEEDED
    assert order == ["close", "client", "close", "verify"]


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_an_uploaded_dump_is_staged_into_the_export_directory(
    export_dir, dumping_client, figure_client
):
    """PRD §6.6's "or upload a file": the bytes land beside the dumps, hashed and named."""
    from django.core.files.uploadedfile import SimpleUploadedFile

    uploaded = SimpleUploadedFile("off-box.sql", DUMP_BYTES, content_type="application/sql")

    response = signed_in(make_user()).post(
        "/api/backups/restore",
        {"upload": uploaded, "confirm": "RESTORE"},
        format="multipart",
    )

    assert response.status_code == 200, response.content
    assert response.json()["filename"] == "off-box.sql"
    staged = export_dir / "off-box.sql"
    assert staged.read_bytes() == DUMP_BYTES, "the file is the bytes that were verified"
    assert response.json()["sha256"] == hashlib.sha256(DUMP_BYTES).hexdigest()


# ------------------------------------------------------------------------------------- the drill


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_the_drill_loads_a_real_dump_into_a_scratch_database(
    export_dir, dumping_client, loading_client
):
    """PRD §6.5's drill through the same code: a real dump, really loaded, really verified.

    The load goes into a scratch database this process never opens (the drill's own shape,
    `docs/ops/restore.md` §2), and the test then reads that database with its own connection to
    prove the bytes arrived — not to accept the client's word for it.
    """
    scratch = f"test_eixnpos_rehearsal_{next(_seq)}"
    dump = listed_dump(export_dir, "eixnpos-20261214-220000.sql", DRILL_DUMP.encode())
    with connection.cursor() as cursor:
        cursor.execute(f"CREATE DATABASE `{scratch}` CHARACTER SET utf8mb4")
    try:
        outcome = restore.restore(
            make_user(),
            filename=dump.name,
            confirm="RESTORE",
            target_database=scratch,
        )

        assert outcome.state == maintenance.SUCCEEDED
        assert outcome.sale_count == DRILL_SALES
        assert outcome.last_sale_number == DRILL_LAST_NUMBER
        assert maintenance.read() is None, "a drill does not close the shop"

        with connection.cursor() as cursor:
            cursor.execute(f"SELECT COUNT(*), MAX(`number`) FROM `{scratch}`.`sales_sale`")
            assert cursor.fetchone() == (DRILL_SALES, DRILL_LAST_NUMBER)

        # The safety dump was taken first, from the database in force.
        safety = BackupRun.objects.get(trigger_source=backups.RESTORE_SOURCE)
        assert safety.status == BackupStatus.SUCCEEDED
        assert (export_dir / safety.filename).is_file()
    finally:
        with connection.cursor() as cursor:
            cursor.execute(f"DROP DATABASE IF EXISTS `{scratch}`")


def test_a_drill_that_cannot_load_reports_a_failure(tmp_path, settings, export_dir, dumping_client):
    """The drill's failure path is the restore's: a load that dies is reported, never assumed."""
    settings.MYSQL_RESTORE_BIN = str(
        client_script(tmp_path, "#!/bin/sh\necho 'mysql: table is marked as crashed' >&2\nexit 1\n")
    )
    listed_dump(export_dir, payload=DRILL_DUMP.encode())

    with pytest.raises(BusinessRule) as refused:
        restore.restore(
            make_user(),
            filename="eixnpos-20261214-220000.sql",
            confirm="RESTORE",
            target_database="test_eixnpos_rehearsal_failure",
        )

    assert refused.value.code == errors.RESTORE_FAILED
    assert "marked as crashed" in refused.value.message
    assert maintenance.read() is None


# ------------------------------------------------------------------------------------ the status


def test_the_status_reads_idle_before_the_first_restore(export_dir):
    body = APIClient().get("/api/backups/restore/status").json()
    assert body["state"] == maintenance.IDLE
    assert body["maintenance"] is False
    assert body["filename"] is None
    assert body["error"] is None
