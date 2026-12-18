"""Backup runs: the dump, its verified export and the download (close spec §6).

`docs/spec/close.md` §6 is the whole contract:

- **A run is a row, not a flag.** Every attempt writes a `BackupRun` that starts `RUNNING` and is
  finished in place, so the dashboard can answer "did last night's backup work" without a log
  reader (ADR 0009). "One run at a time" is the unique index over the generated `running_marker`
  column (decision K4) — this module catches the `IntegrityError` that index raises; it does not
  read a flag, hold a lock or keep a module-level boolean that a crash could leave set.
- **The dump is the app container's job.** `mysqldump` lives in `app`, not in `db` (ADR 0026 §4),
  and writes straight into the export directory **in force** — `settings.BACKUP_EXPORT_DIR` unless
  an admin has stored a `BackupDestination` from the panel (app-settings §6.3) — the mounted
  export volume the runbook names (`/export`, `<deployment-dir>/export` on the host, ADR 0030), so
  the nightly cron entry puts a file on the host without a second call. The connection settings
  come from the environment through Django's `DATABASES`; the password travels in `MYSQL_PWD`,
  never in argv, because a command line is readable by every process on the host.
- **A copy is only a copy once it has been read back.** `export()` copies the file, re-reads the
  copy and compares SHA-256 before reporting success (decision K5): "'copied' must mean the bytes
  arrived, not that a write call returned". A dump's bytes are already on the volume, so the
  export is a verified re-write of that file through a temporary in the same directory — what
  lands in place is the copy that was just hashed, not the file the first write happened to
  leave.
- **A copy needs a supervisor unless the caller is one.** Managers and admins take one directly;
  a cashier's export or download verifies a manager/admin username and PIN through
  `users.services.verify_approver` (README §2.1's `close → users` row), and the audit row names
  actor, approver and the file's hash.

Failures are loud and recorded, never silent: a missing `mysqldump`, a missing or unwritable
export directory, a non-zero exit and an empty file each finish the run `FAILED` with the reason
on the row, and the partial file is removed so nobody restores a broken dump. Nothing here touches
a close: a failed dump leaves a closed, reconciled session exactly as it was (PRD §7, ADR 0009 §4).

The module imports no other app's models. `users.services` is imported inside the function that
needs it, the same way `close.services` reaches `sales` and `customers`.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, BinaryIO

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from eixnpos.core.pagination import DEFAULT_PAGE_SIZE, page_params, paginate

from .. import errors
from ..models import (
    BackupAuditEntry,
    BackupDestination,
    BackupDestinationAuditEntry,
    BackupRun,
    BackupStatus,
)

#: The roles that take a copy without a second signature (users PRD §4.2; app-settings §6.4
#: has managers and admins exporting and downloading directly). Role strings, not an imported
#: enum: `users.models` is another app's model module (README §2.1 rule 1).
MANAGER_ROLES = ("MANAGER", "ADMIN")

#: Where the path in force came from: the deployment's `BACKUP_EXPORT_DIR`, or the stored row.
DEFAULT_SOURCE = "DEFAULT"
STORED_SOURCE = "STORED"

#: `BackupDestination`'s primary key; the singleton CHECK constraint is what makes it the only
#: one, so the service names it rather than querying for "the" row.
DESTINATION_PK = 1

#: What the nightly cron entry records as its source (`docs/ops/deployment.md` §8, ADR 0030).
SCHEDULE_SOURCE = "SCHEDULE"

#: The safety dump a restore takes before it loads one (`POST /api/backups/restore`, ADR 0033 §4).
#: Recorded as a run like any other, so the panel's list says "a restore asked for this dump".
RESTORE_SOURCE = "RESTORE"

#: Read size for hashing and copying: large enough that a few-hundred-megabyte dump is a few
#: thousand reads rather than a million, small enough to never hold the dump in memory.
CHUNK = 1024 * 1024

#: The file name's stem: `eixnpos-YYYYmmdd-HHMMSS.sql`, UTC, from the run's own start instant —
#: what the operator sees on the host and copies off the machine (ADR 0030).
NAME_PREFIX = "eixnpos"

#: `BackupRun.error` is a `TEXT` column; the tail of a `mysqldump` traceback is not worth storing.
ERROR_LIMIT = 4000

#: Where the deployed image keeps the MySQL client (ADR 0026 §4). The dump and the load run the
#: client copied into `app`, so a sentence about a missing one can name the path it would have had.
MYSQLDUMP_IMAGE_PATH = "/usr/local/bin/mysqldump"
MYSQL_IMAGE_PATH = "/usr/local/bin/mysql"


class DumpFailed(RuntimeError):
    """The dump did not produce a usable file, with the sentence the run's `error` records.

    Internal to this module: the run row and the command's exit status are the surface, and
    neither is expressed by raising at the caller. Recorded, not raised, so a failed dump can
    never take a close (or any other work) down with it (PRD §7).
    """


# --------------------------------------------------------------------------------------- reads


@dataclass(frozen=True, slots=True)
class BackupRunView:
    """One run as the backup list and the close prompt render it (spec §6, app-settings §6.1).

    `triggered_by` is a display name or `None` for a run nobody signed for (the cron entry);
    `size_bytes`, `finished_at` and `error` are `None` on the states that do not have them yet.
    A `RUNNING` row older than ten minutes reads "did not finish" on the screen — that is the
    client's rule about freshness, and the row stays honestly `RUNNING` here (ADR 0009).
    """

    id: int
    started_at: datetime
    finished_at: datetime | None
    status: str
    size_bytes: int | None
    filename: str
    trigger_source: str
    triggered_by_id: int | None
    triggered_by: str | None
    error: str | None


@dataclass(frozen=True, slots=True)
class BackupExport:
    """A verified copy: the file that was re-read and the hash it was proven to carry (K5)."""

    run_id: int
    filename: str
    size_bytes: int
    sha256: str


@dataclass(frozen=True, slots=True)
class BackupDownload:
    """A streamable handle plus the facts the audit trail records (spec §6).

    `handle` is an open binary file positioned at the start; the caller streams it and closes it
    (`FileResponse` does both). The hash is computed before the handle is returned, so the audit
    row can never name a hash of bytes nobody read.
    """

    run_id: int
    filename: str
    size_bytes: int
    sha256: str
    handle: BinaryIO


@dataclass(frozen=True, slots=True)
class BackupDestinationView:
    """The export directory in force and where it came from (close spec §6, app-settings §6.3).

    `source` is `DEFAULT` while the deployment's `BACKUP_EXPORT_DIR` is in force and `STORED` once
    an admin has saved a path here; the panel says which, so "set here" and "the deployment's"
    cannot be confused. `updated_at`/`updated_by` are null on the default, because nobody has
    changed anything yet.
    """

    path: str
    source: str
    updated_at: datetime | None
    updated_by: str | None


@dataclass(frozen=True, slots=True)
class BackupFileView:
    """One dump sitting in the export directory, as the restore list renders it (§6, PRD §6.6).

    The hash is of the bytes on disk, computed when the list is read: the point of showing it is
    that an operator can compare a file against the copy they keep off the machine (ADR 0030)
    before choosing it, and a name and a size cannot tell two dumps apart.
    """

    name: str
    size_bytes: int
    modified_at: datetime
    sha256: str


# ------------------------------------------------------------------------------------ the run


def start(source: Any, actor: Any = None) -> BackupRunView:
    """Begin a run: write the `RUNNING` row and hand the dump to the management command.

    `POST /api/backups`'s whole job. The row is written **here**, synchronously, so the response
    the client polls can name a real run; the dump itself runs in the command, in its own session,
    because a request thread must not stream a database dump (spec §6).

    A second caller while one run is `RUNNING` is the database's refusal, surfaced as
    `409 backup_already_running` (decision K4): the insert loses against the unique index and the
    row it would have written never exists. If the command cannot even be spawned — no Python, a
    broken install — the run is finished `FAILED` with the reason instead of being left `RUNNING`.
    """
    run = claim(None, source=source, actor=actor)
    _spawn_command(run)
    return view(run)


def claim(
    run_id: Any = None,
    *,
    source: Any = SCHEDULE_SOURCE,
    actor: Any = None,
) -> BackupRun:
    """The `RUNNING` row this process owns: a new one, or the one `--run-id` names.

    Two entry points, one rule. `start()` creates a run and spawns the command; the command then
    **adopts** that row instead of writing a second one, which is what keeps one trigger one row.
    A named row that is not `RUNNING` is refused (`409 backup_not_running`): re-dumping a finished
    run in place would rewrite history the dashboard has already shown.

    Creation is arbitrated by `running_marker`'s unique index — the `IntegrityError` is the
    database answering "one at a time", and it is translated into the documented 409 rather than
    left to become a 500.
    """
    if run_id is not None:
        run = BackupRun.objects.filter(pk=_pk(run_id)).first()
        if run is None:
            raise errors.backup_not_found(run_id)
        if run.status != BackupStatus.RUNNING:
            raise errors.backup_not_running(run)
        return run

    cleaned = _clean_source(source)
    started_at = timezone.now()
    try:
        with transaction.atomic():
            return BackupRun.objects.create(
                started_at=started_at,
                filename=_filename(started_at),
                trigger_source=cleaned,
                triggered_by=actor,
            )
    except IntegrityError:
        raise errors.backup_already_running() from None


def run_dump(run: BackupRun) -> BackupRunView:
    """Run `mysqldump` into the export directory and finish the row whatever happens.

    The whole of the command's work, in one function so it can be proved without a real database
    server and without a real dump. Every failure path lands on the row: `DumpFailed` for the
    reasons this module can name (no binary, no directory, non-zero exit, empty output), `OSError`
    for the filesystem's own refusals. The partial file is removed before the row is marked
    `FAILED`, because a truncated `.sql` on the volume is worse than no file at all — somebody
    will eventually restore it.

    The row is finished on every exit path — the named failures, the filesystem's own refusals and
    an interrupt alike — so no exception leaves a `RUNNING` row behind: the dashboard's "backup
    did not finish" state is reserved for a process that was killed, not for a bug in this
    function (ADR 0009).
    """
    directory = export_directory()
    target = _path(run)
    try:
        assert_export_directory(directory)
        with target.open("wb") as output:
            _dump(output)
        size_bytes = target.stat().st_size
        if size_bytes <= 0:
            raise DumpFailed("mysqldump produced an empty file")
    except (DumpFailed, OSError) as exc:
        _discard(target)
        return _finish(run, BackupStatus.FAILED, error=str(exc))
    except BaseException as exc:
        # KeyboardInterrupt and friends: the dump is abandoned, so the row must not stay RUNNING.
        _discard(target)
        _finish(run, BackupStatus.FAILED, error=f"{type(exc).__name__}: the dump was interrupted")
        raise
    return _finish(run, BackupStatus.SUCCEEDED, size_bytes=size_bytes)


def view(run: Any) -> BackupRunView:
    """One run in the shape the screen renders; a model instance, never a fresh query."""
    triggered_by = run.triggered_by
    return BackupRunView(
        id=run.pk,
        started_at=run.started_at,
        finished_at=run.finished_at,
        status=run.status,
        size_bytes=run.size_bytes,
        filename=run.filename,
        trigger_source=run.trigger_source,
        triggered_by_id=run.triggered_by_id,
        triggered_by=None if triggered_by is None else triggered_by.display_name,
        error=run.error,
    )


def list_runs(page: Any = 1, page_size: Any = DEFAULT_PAGE_SIZE) -> dict[str, Any]:
    """One page of runs, newest first — the App Settings backup panel's list (app-settings §6.1).

    Pagination is the shared `§6` shape (`count`, `page`, `page_size`, `pages`, `results`), so the
    panel's table and every other list in the product answer the same body. A run whose process
    was killed stays `RUNNING` here: the row is the truth, and the screen is what says it did not
    finish.
    """
    page, size = page_params(page, page_size)
    return paginate(
        BackupRun.objects.select_related("triggered_by"),
        page=page,
        page_size=size,
        serialize=view,
    )


# ----------------------------------------------------------------------- the export directory


def export_directory() -> Path:
    """The export directory **in force**: the stored override when set, else the setting (§6).

    One answer for every reader and writer — the dump, the export copy, the hash re-read, the
    download and the panel's own test — so a corrected destination takes effect on the next run
    without a redeploy, and the panel's refusal is worded by the same helper the run fails with
    (app-settings PRD §6.3). Read per call, never cached at import: a run started a second after
    the save must see the new path.
    """
    stored = _stored_destination()
    return _setting_directory() if stored is None else Path(stored.path)


def destination() -> BackupDestinationView:
    """The path in force and where it came from — `GET /api/backups/destination` (spec §6)."""
    stored = _stored_destination()
    if stored is None:
        return BackupDestinationView(
            path=str(_setting_directory()),
            source=DEFAULT_SOURCE,
            updated_at=None,
            updated_by=None,
        )
    return _stored_view(stored)


def set_destination(path: Any, actor: Any) -> BackupDestinationView:
    """Test an absolute export path with the dump's helper, then store and audit it (§6).

    The refusal **is** the run's: `assert_export_directory` is the same function `run_dump`
    calls, so its `DumpFailed` sentence is passed to the caller unchanged (PRD §6.3, "refused
    with the sentence the run would have failed with"). Only a path that passes is written, and
    the write is audited old → new, where "old" is the path that was in force — the deployment's
    setting when no row existed yet.

    Saving the path already in force is a no-op: nothing changed, so no row is created and no
    audit line claims a move that did not happen. The admin is told the same thing either way.
    """
    target = _clean_destination(path)
    try:
        assert_export_directory(target)
    except DumpFailed as exc:
        raise errors.destination_invalid(str(exc)) from None
    resolved = str(target)
    with transaction.atomic():
        stored = BackupDestination.objects.select_for_update().filter(pk=DESTINATION_PK).first()
        current = str(_setting_directory()) if stored is None else stored.path
        if current == resolved:
            return destination()
        if stored is None:
            stored = BackupDestination(pk=DESTINATION_PK, path=resolved, updated_by=actor)
        else:
            stored.path = resolved
            stored.updated_by = actor
        stored.save()
        BackupDestinationAuditEntry.record(actor, "updated", stored, {"path": (current, resolved)})
    return _stored_view(stored)


# ------------------------------------------------------------------------------- the dumps on disk


def files() -> tuple[BackupFileView, ...]:
    """The dumps in the export directory in force, newest first (spec §6, app-settings PRD §6.6).

    This is the restore panel's list: for each regular file, the name, the size, when it was last
    written and the SHA-256 of the bytes — the facts that let an operator pick the right dump and
    compare it with the copy kept off the machine (ADR 0030). Dot-files are skipped, so the
    restore's own flag (`close.maintenance`) never appears as a backup somebody could load.

    A directory that cannot take a dump cannot be listed either, and it says so with the run's own
    sentence: an empty list would read as "there are no backups", which is the one thing it must
    never mean.
    """
    directory = export_directory()
    try:
        assert_export_directory(directory)
        entries = sorted(
            (
                entry
                for entry in directory.iterdir()
                if entry.is_file() and not entry.name.startswith(".")
            ),
            key=lambda entry: entry.stat().st_mtime,
            reverse=True,
        )
        listed = [
            BackupFileView(
                name=entry.name,
                size_bytes=entry.stat().st_size,
                modified_at=datetime.fromtimestamp(entry.stat().st_mtime, UTC),
                sha256=sha256_of(entry),
            )
            for entry in entries
        ]
    except (DumpFailed, OSError) as exc:
        raise errors.backup_files_unavailable(str(exc)) from None
    return tuple(listed)


# --------------------------------------------------------------------- export and download


def export(
    run: Any,
    actor: Any,
    *,
    approver_username: Any = None,
    approver_pin: Any = None,
    client_ip: str | None = None,
) -> BackupExport:
    """Re-write the run's dump into the export directory and prove the copy by hash (K5).

    The file is copied through a temporary in the same directory, the copy is **re-read** from
    disk and hashed again, and only a matching SHA-256 lets the verified copy take the file's
    place. A mismatch, an unreadable file or a directory that is not there answer
    `422 export_unverified` with the reason, and the dump that was there is left untouched — a
    failed export must not destroy the only copy of last night's backup.

    Audited with the actor, the approving supervisor when a cashier asked, the filename, the size
    and the hash (app-settings §6.3).
    """
    entity = _run(run)
    approver = _authorise(actor, approver_username, approver_pin, client_ip)
    if entity.status != BackupStatus.SUCCEEDED:
        raise errors.backup_not_ready(entity)
    source = _path(entity)
    if not source.is_file():
        raise errors.export_unverified(f"{entity.filename} is not in {source.parent}.", entity)
    try:
        digest = sha256_of(source)
    except OSError as exc:
        raise errors.export_unverified(str(exc), entity) from None
    temporary = source.with_name(f".{source.name}.copy-{os.getpid()}")
    try:
        _copy(source, temporary)
        written = sha256_of(temporary)
        if written != digest:
            raise errors.export_unverified(
                f"{entity.filename} read back as {written}, not {digest}.", entity
            )
        # What stays in place is the copy just hashed, not whatever the first write left behind.
        os.replace(temporary, source)
    except OSError as exc:
        raise errors.export_unverified(str(exc), entity) from None
    finally:
        temporary.unlink(missing_ok=True)

    size_bytes = source.stat().st_size
    _audit(actor, "exported", entity, size_bytes=size_bytes, digest=digest, approver=approver)
    return BackupExport(
        run_id=entity.pk, filename=entity.filename, size_bytes=size_bytes, sha256=digest
    )


def download(
    run: Any,
    actor: Any,
    *,
    approver_username: Any = None,
    approver_pin: Any = None,
    client_ip: str | None = None,
) -> BackupDownload:
    """Open the run's dump for streaming, after the authority check and before the audit row.

    Managers and admins stream directly; a cashier needs a manager/admin username and PIN, and
    `users.services.verify_approver` owns that rule, the lockout counter and the auth trail
    (README §2.1's `close → users` row). With no approver present the cashier's copy is
    unavailable — `403 approval_required`, never a quiet no-file.

    The hash is computed from the bytes about to be streamed, and the audit row is written before
    the handle is returned: a copy cannot leave without a line naming who took it, who approved it
    and what it was (spec §6).
    """
    entity = _run(run)
    approver = _authorise(actor, approver_username, approver_pin, client_ip)
    path = _ready_file(entity)
    digest = sha256_of(path)
    size_bytes = path.stat().st_size
    try:
        handle = path.open("rb")
    except OSError as exc:
        raise errors.backup_not_ready(entity) from exc
    _audit(actor, "downloaded", entity, size_bytes=size_bytes, digest=digest, approver=approver)
    return BackupDownload(
        run_id=entity.pk,
        filename=entity.filename,
        size_bytes=size_bytes,
        sha256=digest,
        handle=handle,
    )


# ---------------------------------------------------------------------------------- the dump


def _spawn_command(run: BackupRun) -> None:
    """Hand the run to the management command in its own session, and record a failed start.

    The command is the documented entry point (`docs/ops/deployment.md` §8 calls it from cron),
    so the API path uses it too: one implementation of the dump, two triggers. Its output goes to
    the container's stdout — `docker compose logs` is where an operator looks — and a new session
    keeps a web worker's restart from killing a dump already half-written.

    A spawn that fails (no interpreter, no `manage.py`) finishes the row `FAILED` with the reason:
    a run the client polls must never sit `RUNNING` because the process never started.
    """
    argv = _command_argv(run)
    try:
        subprocess.Popen(
            argv,
            cwd=str(settings.BASE_DIR),
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError as exc:
        _finish(run, BackupStatus.FAILED, error=f"could not start the backup command: {exc}")


def _command_argv(run: BackupRun) -> list[str]:
    """The command line: this interpreter, this install's `manage.py`, and the run it adopts."""
    return [
        sys.executable,
        str(Path(settings.BASE_DIR) / "manage.py"),
        "backup_database",
        "--run-id",
        str(run.pk),
    ]


def _dump(output: BinaryIO) -> None:
    """Run `mysqldump` and stream its stdout into `output`, raising `DumpFailed` on any failure.

    The dump is streamed in chunks — never held in memory — because the file is a whole database.
    `stderr` goes to a temporary file rather than a pipe: a pipe nobody reads fills up and the
    dump deadlocks, and a chatty `mysqldump` warning is exactly the situation where that happens.
    A non-zero exit carries the client's own message onto the run's `error`, which is the only
    place an operator will look. A binary that is not there gets the one sentence this module
    translates (`missing_client_message`): the run's `error` leads with the remedy and keeps the
    operating system's words in parentheses (spec §6).
    """
    argv, env = _dump_invocation()
    diagnostics = tempfile.TemporaryFile()
    try:
        try:
            process = subprocess.Popen(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=diagnostics,
                env=env,
            )
        except FileNotFoundError as exc:
            raise DumpFailed(
                missing_client_message(argv[0], "MYSQLDUMP_BIN", MYSQLDUMP_IMAGE_PATH, exc)
            ) from None
        except OSError as exc:
            raise DumpFailed(f"could not run {argv[0]!r}: {exc}") from None
        stdout = process.stdout
        if stdout is None:  # pragma: no cover - PIPE was requested just above
            raise DumpFailed("mysqldump did not open a pipe to read from")
        try:
            for chunk in iter(lambda: stdout.read(CHUNK), b""):
                output.write(chunk)
                output.flush()
        finally:
            stdout.close()
        status = process.wait()
        diagnostics.seek(0)
        detail = diagnostics.read().decode("utf-8", "replace").strip()
    finally:
        diagnostics.close()
    if status != 0:
        message = f"mysqldump exited with status {status}"
        raise DumpFailed(f"{message}: {detail}" if detail else message)


def _dump_invocation() -> tuple[list[str], dict[str, str]]:
    """The `mysqldump` argv and environment, from the deployment's own connection settings.

    `--single-transaction` takes a consistent snapshot without locking the live till, which is
    what makes a dump during trading hours safe; routines, events and triggers are part of the
    database a restore has to reproduce. `--no-tablespaces` and `--set-gtid-purged=OFF` keep a
    dump of a single-server install loadable without privileges it does not need. The password
    is `MYSQL_PWD` in the environment: argv is world-readable in `ps`, and a backup that leaks the
    database password to every process on the host is a worse trade than a warning about
    `MYSQL_PWD` in a client changelog.
    """
    database = settings.DATABASES["default"]
    binary = str(getattr(settings, "MYSQLDUMP_BIN", "mysqldump") or "mysqldump")
    argv = [
        binary,
        "--host",
        str(database.get("HOST") or "127.0.0.1"),
        "--port",
        str(database.get("PORT") or "3306"),
        "--user",
        str(database.get("USER") or ""),
        "--single-transaction",
        "--quick",
        "--routines",
        "--events",
        "--triggers",
        "--no-tablespaces",
        "--set-gtid-purged=OFF",
        "--default-character-set=utf8mb4",
        str(database.get("NAME") or ""),
    ]
    env = dict(os.environ)
    password = database.get("PASSWORD")
    if password:
        env["MYSQL_PWD"] = str(password)
    return argv, env


def assert_export_directory(directory: Path) -> None:
    """Refuse a dump destination that cannot take one, with a sentence naming the path.

    Checked before `mysqldump` starts rather than after it fails: the run's `error` should say
    "the export directory /export does not exist", not a client's exit status the operator has to
    translate (spec §6, "a missing directory fails loudly").

    This is also the panel's test (PRD §6.3): `set_destination` calls it before storing a path and
    passes its sentence through, so a refused save and the FAILED run that would have followed
    word the same rule the same way. The absolute rule lives here for the same reason — a
    relative path is the run's failure to name, not the panel's.
    """
    if not directory.is_absolute():
        raise DumpFailed(f"the export directory {directory} is not an absolute path")
    if not directory.exists():
        raise DumpFailed(f"the export directory {directory} does not exist")
    if not directory.is_dir():
        raise DumpFailed(f"the export path {directory} is not a directory")
    if not os.access(directory, os.W_OK):
        raise DumpFailed(f"the export directory {directory} is not writable")


def missing_client_message(binary: str, setting: str, image_path: str, detail: OSError) -> str:
    """The sentence a run (or a load) records when the MySQL client cannot be started (spec §6).

    The bare `FileNotFoundError` is true and useless to the person who meets it: "backups are
    broken" instead of "this machine has no MySQL client", and every FAILED row on a host without
    one reads that way. So the sentence leads with the remedy — the binary it could not run, the
    two packages that install one, the setting that points at one and the path the deployed image
    carries (ADR 0026 §4) — because a developer running the app straight from the host meets this
    first, and the sentence is the whole difference for them. The operating system's own words
    stay at the end in parentheses: they are the evidence, not the instruction.

    Only a binary that is not there gets this remedy. A client that exists but cannot start (no
    execute bit, a broken interpreter) keeps its own `OSError` sentence, because "not on PATH"
    would be false for it.
    """
    return (
        f"could not run {binary!r}: the MySQL client is not on PATH. "
        "Install it (package 'mysql-client' or 'mariadb-client'), "
        f"or point {setting} at it (docs/ops/deployment.md §3); "
        f"the deployed image carries {image_path}. ({detail})"
    )


# --------------------------------------------------------------------------------- plumbing


def _finish(
    run: BackupRun,
    status: str,
    *,
    size_bytes: int | None = None,
    error: str | None = None,
) -> BackupRunView:
    """Write the run's outcome and answer the finished shape; the row is never left `RUNNING`."""
    run.status = status
    run.finished_at = timezone.now()
    run.size_bytes = size_bytes
    run.error = None if error is None else error[:ERROR_LIMIT]
    run.save(update_fields=["status", "finished_at", "size_bytes", "error"])
    return view(run)


def _discard(path: Path) -> None:
    """Remove a partial dump: a truncated `.sql` looks restorable and is not (spec §6)."""
    try:
        path.unlink(missing_ok=True)
    except OSError:  # pragma: no cover - the row already records the failure that got us here
        pass


def _run(run: Any) -> BackupRun:
    """The run by instance or id, re-read so its status is the database's, or the API's 404."""
    pk = _pk(run)
    entity = BackupRun.objects.select_related("triggered_by").filter(pk=pk).first()
    if entity is None:
        raise errors.backup_not_found(pk)
    return entity


def _pk(run: Any) -> int:
    """A run's primary key from a model instance or a bare id; anything else is a caller bug."""
    if isinstance(run, bool):
        raise TypeError(f"expected a backup run or its id, got {type(run).__name__}")
    if isinstance(run, int):
        return run
    for attribute in ("pk", "id"):
        value = getattr(run, attribute, None)
        if value is not None:
            return int(value)
    try:
        return int(run)
    except TypeError, ValueError:
        raise TypeError(f"expected a backup run or its id, got {type(run).__name__}") from None


def _ready_file(run: BackupRun) -> Path:
    """The run's dump, present and finished — otherwise the documented 409, never a silent 404."""
    if run.status != BackupStatus.SUCCEEDED:
        raise errors.backup_not_ready(run)
    path = _path(run)
    if not path.is_file():
        raise errors.backup_not_ready(run)
    return path


def _path(run: BackupRun) -> Path:
    """The dump's path inside the export directory in force; the file name may never escape it."""
    return export_directory() / Path(run.filename).name


def _setting_directory() -> Path:
    """The deployment's `BACKUP_EXPORT_DIR` — the default a stored row overrides (§6)."""
    return Path(str(getattr(settings, "BACKUP_EXPORT_DIR", "/export")))


def _stored_destination() -> BackupDestination | None:
    """The one stored override, or `None` while the deployment's setting is in force."""
    return BackupDestination.objects.select_related("updated_by").filter(pk=DESTINATION_PK).first()


def _stored_view(stored: BackupDestination) -> BackupDestinationView:
    """The stored row in the shape the API renders; a display name, never an account."""
    updated_by = stored.updated_by
    return BackupDestinationView(
        path=stored.path,
        source=STORED_SOURCE,
        updated_at=stored.updated_at,
        updated_by=None if updated_by is None else updated_by.display_name,
    )


def _clean_destination(path: Any) -> Path:
    """The submitted path as a `Path`: text and not empty. Absolute is the dump's own rule.

    Only "not empty" is checked here because that is the one thing the run's helper cannot say:
    a blank path is not a path at all, while a relative one is refused with the same
    `_assert_export_directory` sentence a run would fail with (spec §6, PRD §6.3).
    """
    if not isinstance(path, str) or not path.strip():
        raise errors.destination_invalid("Enter the export directory's absolute path.")
    return Path(path.strip())


def _filename(started_at: datetime) -> str:
    """`eixnpos-YYYYmmdd-HHMMSS.sql`, with a counter only if that second already has a dump.

    One run at a time makes a collision almost impossible, but a retry seconds after a failure
    must not overwrite a file whose row says `SUCCEEDED`; the suffix keeps both dumps addressable.
    """
    stem = f"{NAME_PREFIX}-{started_at:%Y%m%d-%H%M%S}"
    directory = export_directory()
    name = f"{stem}.sql"
    counter = 1
    while (directory / name).exists():
        counter += 1
        name = f"{stem}-{counter}.sql"
    return name


def sha256_of(path: Path) -> str:
    """The file's SHA-256, read in chunks — the digest K5 demands is of the bytes on disk."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _copy(source: Path, target: Path) -> None:
    """Copy byte for byte, then `fsync` — a write that a crash undoes has not arrived (K5)."""
    with source.open("rb") as reader, target.open("wb") as writer:
        shutil.copyfileobj(reader, writer, CHUNK)
        writer.flush()
        os.fsync(writer.fileno())


def _authorise(
    actor: Any,
    approver_username: Any,
    approver_pin: Any,
    client_ip: str | None,
) -> Any:
    """The approver a cashier's copy needs, or `None` when the caller may take one directly.

    A manager or an admin needs no second signature (users PRD §4.2). A cashier — or anyone who
    is not a supervisor, including an unauthenticated caller — must supply the modal's username
    and PIN, and `users.services.verify_approver` decides whether they name an eligible account
    other than the actor. Imported here, not at module scope, so importing this module loads no
    other app's models (close spec §7 "Coupling").
    """
    role = getattr(actor, "role", None)
    if role in MANAGER_ROLES:
        return None
    if not approver_username and not approver_pin:
        raise errors.download_approval_required()
    from eixnpos.apps.users.services import verify_approver

    return verify_approver(actor, approver_username, approver_pin, client_ip=client_ip)


def _audit(
    actor: Any,
    action: str,
    run: BackupRun,
    *,
    size_bytes: int,
    digest: str,
    approver: Any,
) -> None:
    """Write the trail for a copy: actor, approver when there is one, name, size and hash (§6.3).

    One row per fact, so the history reads as the facts it records (README §7) and a supervisor's
    name is a value on a row rather than prose inside a reason.
    """
    changes: dict[str, tuple[Any, Any]] = {
        "filename": (None, run.filename),
        "size_bytes": (None, size_bytes),
        "sha256": (None, digest),
    }
    if approver is not None:
        changes["approved_by"] = (None, getattr(approver, "username", str(approver)))
    BackupAuditEntry.record(actor, action, run, changes)


def _clean_source(source: Any) -> str:
    """The trigger's own word for what asked, trimmed and bounded by the column (spec §6)."""
    if source is None or (isinstance(source, str) and not source.strip()):
        raise ValidationError({"source": ["Say what asked for the backup."]})
    if not isinstance(source, str):
        raise ValidationError({"source": ["Send the source as text."]})
    text = source.strip()
    if len(text) > BackupRun._meta.get_field("trigger_source").max_length:
        raise ValidationError({"source": ["The source is too long."]})
    return text


__all__ = [
    "DEFAULT_SOURCE",
    "MANAGER_ROLES",
    "MYSQLDUMP_IMAGE_PATH",
    "MYSQL_IMAGE_PATH",
    "RESTORE_SOURCE",
    "SCHEDULE_SOURCE",
    "STORED_SOURCE",
    "BackupDestinationView",
    "BackupDownload",
    "BackupExport",
    "BackupFileView",
    "BackupRunView",
    "DumpFailed",
    "assert_export_directory",
    "claim",
    "destination",
    "download",
    "export",
    "export_directory",
    "files",
    "list_runs",
    "missing_client_message",
    "run_dump",
    "set_destination",
    "sha256_of",
    "start",
    "view",
]
