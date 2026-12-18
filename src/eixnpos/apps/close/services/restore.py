"""The restore: one file loaded into a database, behind maintenance mode (close spec §6, ADR 0033).

`POST /api/backups/restore` is the whole of this module. ADR 0033's seven clauses are the order of
operations, and the order is the safety:

1. **Authorise and confirm.** An admin, typing `RESTORE`. A manager and a wrong word are refused
   before anything is written anywhere.
2. **Refuse a busy shop.** An open trading session would take sales into a database that is about
   to be replaced, so it is a `409` naming the session, and the operator closes it first.
3. **Ask for a file** — one already in the export directory or one uploaded into it — and hash the
   bytes that will be loaded, so the record names the dump and not a name that may later point
   somewhere else.
4. **The safety dump comes first** (clause 4). It is a `BackupRun` with source `RESTORE`, taken
   through `backups.run_dump` — the same function the button and the cron entry use — and it runs
   **synchronously**, because a `RUNNING` row this module had to poll would be the same work with a
   race in the middle. Its failure stops everything: nothing has been touched, so the refusal is a
   plain answer and the shop keeps trading.
5. **Maintenance on** (clause 2). The flag is the file `close.maintenance` owns, written *before*
   the load, because a flag in the database would be destroyed by the load it is supposed to
   outlive.
6. **Close the ORM's connections, load with the client, reconnect** (clauses 1, 3). The load is a
   subprocess — `MYSQL_RESTORE_BIN`, default `mysql`, exactly as `MYSQLDUMP_BIN` writes the dump
   (ADR 0026 §4) — never SQL through the ORM: the process that is about to lose its database is
   not the process that should be holding it open. A pooled connection held across the load is
   reading a database that no longer exists, so `connections.close_all()` runs before the client
   starts and again after it exits.
7. **Verify** (clause 6). The figures the load reports are the dump's own: the client is asked for
   the sale count and the last sale number *after* it has loaded, so the answer comes from the
   bytes that were just loaded. The app then reads the same two figures through the ORM on its
   fresh connection (`,`sales.services.reporting.ledger_figures``, the ledger's owner), and the
   two must agree. Agreement is what proves the reconnect: a client that loaded a dump into one
   database while the app kept reading another is precisely the failure this check exists for, and
   it is reported as a failure rather than a success.
8. **Maintenance off** on success; on any failure after step 5 the flag **stays on** and names the
   safety dump (clause 5). Nothing retries, and nothing pretends to have worked.

**The audit is the flag file, not a row** (app-settings PRD §6.6). A row written before the load is
destroyed by it, and a row written after it would name an account the restored database may not
hold; the file carries the actor, the file name and hash, the safety dump, the verified figures and
the outcome, and it is what the panel shows and what an operator can `cat` on the volume.

**The drill is this code** (clause 7). `target_database` names a database other than the one in
force, and then the same safety dump, the same load and the same verification run against it while
the shop keeps trading: a restore into a scratch database is the drill's whole purpose
(`docs/ops/restore.md` §2), and it must not be a second implementation. Only two things change in
that mode — there is no maintenance flag (the database being loaded is not the one being served)
and there is no ORM cross-check (this process does not read the scratch database, so the client's
own report is the verification).

The module imports no other app's models. `sales.services` and `users` are reached inside the
functions that need them, the same way `backups.py` reaches `users` (README §2.1 rule 1). One
aggregate is expressed in SQL — the two sale figures — because it is read by the MySQL client, on
purpose outside the ORM; the ORM side of the same two figures is the ledger owner's function.
"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, NoReturn

from django.conf import settings
from django.db import connections
from django.utils import timezone

from .. import errors, maintenance
from ..errors import RESTORE_CONFIRMATION
from ..models import BackupRun, BackupStatus
from . import backups

#: The database table both verifications read: the ledger's sale rows (`sales.Sale`). Written as
#: SQL because the client-side read is deliberately outside the ORM; the ORM-side read is
#: `sales.services.reporting.ledger_figures`, so the two are the same fact from two paths.
SALES_TABLE = "sales_sale"

#: What `mysqldump` calls a statement it cannot replay by itself: the client's `SOURCE` reads the
#: dump from the app's own filesystem, which is where `backups` wrote it (restore.md §2, §4). It
#: is a client command, not SQL: it takes the rest of the line as the file name, so the path is
#: neither quoted nor semicolon-terminated, and a name cannot escape it (`_plain_name`).
SOURCE_STATEMENT = "SOURCE {path}"

#: The two figures the load reports, appended to the client's one invocation after the dump
#: statement, so the answer is read from the database the bytes were just written to (clause 6).
FIGURE_STATEMENTS = (
    f"SELECT COUNT(*) FROM `{SALES_TABLE}`;",
    f"SELECT COALESCE(MAX(`number`), 0) FROM `{SALES_TABLE}`;",
)

#: Anchored to the export directory: a dump's name is a plain file name, never a path (the same
#: rule `backups._path` applies to a run's filename).
MAX_UPLOAD_SUFFIX = 50

#: How long a `RUNNING` record is believed: past it, the load's process is gone (a killed worker —
#: gunicorn reaps a hung request (ADR 0034 §5) — or a container restart) and the record is history
#: rather than progress. Ten minutes is the same freshness rule the run list applies to a `RUNNING`
#: dump (app-settings §6.1), and no dump a shop this size loads takes longer than that.
STALE_AFTER = timedelta(minutes=10)


@dataclass(frozen=True, slots=True)
class RestoreStatus:
    """The panel's whole view of a restore: what is running, what the last one did (§6).

    `maintenance` is the trading gate, and it is **not** `state == RUNNING`: a failed load leaves
    it on while `state` reads `FAILED` (ADR 0033 §5), so the panel can say both "this attempt
    failed" and "the shop is still closed". The verified figures are the moment the shop returns
    to — the sale count and the last sale number read from the loaded database — and they are
    `None` until a load has succeeded.
    """

    state: str
    maintenance: bool
    filename: str | None
    started_at: datetime | None
    finished_at: datetime | None
    safety_dump: str | None
    sha256: str | None
    size_bytes: int | None
    actor: str | None
    error: str | None
    sale_count: int | None
    last_sale_number: int | None


# --------------------------------------------------------------------------------------- status


def status() -> RestoreStatus:
    """The flag file's contents in the shape the panel polls; no database read at all (§6).

    A missing record is `IDLE`, not a 404: "nothing has been restored since this install was
    written" is a state the panel renders, and the poll has to answer while the database is
    half-replaced, when a query would be the one thing that must not happen.
    """
    record = maintenance.read()
    if record is None:
        return RestoreStatus(
            state=maintenance.IDLE,
            maintenance=False,
            filename=None,
            started_at=None,
            finished_at=None,
            safety_dump=None,
            sha256=None,
            size_bytes=None,
            actor=None,
            error=None,
            sale_count=None,
            last_sale_number=None,
        )
    verified = record.get("verified") if isinstance(record.get("verified"), dict) else {}
    return RestoreStatus(
        state=str(record.get("state") or maintenance.IDLE),
        maintenance=bool(record.get("maintenance")),
        filename=record.get("filename"),
        started_at=_instant(record.get("started_at")),
        finished_at=_instant(record.get("finished_at")),
        safety_dump=record.get("safety_dump"),
        sha256=record.get("sha256"),
        size_bytes=record.get("size_bytes"),
        actor=record.get("actor"),
        error=record.get("error"),
        sale_count=verified.get("sale_count"),
        last_sale_number=verified.get("last_sale_number"),
    )


# --------------------------------------------------------------------------------------- the run


def restore(
    actor: Any,
    *,
    filename: Any = None,
    upload: Any = None,
    confirm: Any = None,
    target_database: str | None = None,
) -> RestoreStatus:
    """Load one dump into a database behind maintenance mode, and prove it loaded (§6, ADR 0033).

    `filename` names a file in the export directory in force; `upload` is a Django uploaded file,
    staged into that same directory so the run has a file with a name and a hash like any other
    (PRD §6.6, "a dump may also be uploaded"). Exactly one of the two, and neither is guessed.

    Every refusal before the safety dump leaves the shop exactly as it was: no `RUNNING` row, no
    flag, no maintenance. After it, a failure is loud and sticky — the flag stays on, the record
    names the safety dump, and the exception carries that sentence to the screen.
    """
    _require_admin(actor)
    _require_confirmation(confirm)
    drill = target_database is not None
    database = _target_database(target_database)
    if not drill:
        _refuse_running_restore()
        _refuse_open_session()

    source = _choose_source(filename=filename, upload=upload)
    size_bytes, digest = _fingerprint(source)
    safety = _safety_dump(actor)

    load_started = timezone.now()
    record = {
        "maintenance": True,
        "state": maintenance.RUNNING,
        "filename": source.name,
        "started_at": load_started.isoformat(),
        "finished_at": None,
        "safety_dump": safety.filename,
        "sha256": digest,
        "size_bytes": size_bytes,
        "actor": getattr(actor, "display_name", None) or getattr(actor, "username", None),
        "error": None,
        "verified": None,
    }
    if not drill:
        try:
            maintenance.write(record)
        except OSError as exc:
            raise errors.restore_unavailable(str(exc)) from None

    try:
        figures = _load(source, database=database, panel=not drill)
        _verify(figures, panel=not drill)
    except _LoadFailed as exc:
        _fail(record, str(exc), drill=drill, safety=safety.filename)
    except _Mismatch as exc:
        _fail(record, str(exc), drill=drill, safety=safety.filename)
    except Exception as exc:
        # Anything this module did not name is still a load that did not prove itself, so it takes
        # the same sticky path: the shop stays closed and the record names the way back (§5). An
        # interrupt is deliberately not caught — it leaves the flag on `RUNNING`, which is the safe
        # side of that trade.
        _fail(
            record,
            f"{type(exc).__name__}: {exc}",
            drill=drill,
            safety=safety.filename,
        )

    if not drill:
        _retire_overtaken_runs(load_started)

    record["state"] = maintenance.SUCCEEDED
    record["maintenance"] = False
    record["finished_at"] = timezone.now().isoformat()
    record["verified"] = {"sale_count": figures[0], "last_sale_number": figures[1]}
    if not drill:
        maintenance.write(record)
    return status_of(record)


def _retire_overtaken_runs(load_started: datetime) -> int:
    """Fail the dump runs this load overtook, so the next backup is not refused for ever.

    A run is `RUNNING` while its command works, and `running_marker` — the database's one-at-a-time
    index (decision K4) — is what makes a second backup a `409`. If the load replaces the database
    before that command writes its outcome, the dump's completion is lost with the database it was
    written to: the row comes back `RUNNING`, the marker never clears, and every later backup is
    refused with `backup_already_running`. A shop that restores a dump must still be able to take
    the next one, so the load retires what it overtook and says so on the row (§6, ADR 0033 §5).

    Only runs that began **before this load did** are retired: a dump started afterwards is not
    something this restore overtook, and the panel's own refusal keeps two restores apart.
    """
    return BackupRun.objects.filter(
        status=BackupStatus.RUNNING, started_at__lt=load_started
    ).update(
        status=BackupStatus.FAILED,
        finished_at=timezone.now(),
        error="Overtaken by a restore: the database was replaced before this dump finished.",
    )


def status_of(record: dict[str, Any]) -> RestoreStatus:
    """One record in the DTO the API renders — the POST's answer and the poll's, one shape."""
    verified = record.get("verified") if isinstance(record.get("verified"), dict) else {}
    return RestoreStatus(
        state=str(record.get("state") or maintenance.IDLE),
        maintenance=bool(record.get("maintenance")),
        filename=record.get("filename"),
        started_at=_instant(record.get("started_at")),
        finished_at=_instant(record.get("finished_at")),
        safety_dump=record.get("safety_dump"),
        sha256=record.get("sha256"),
        size_bytes=record.get("size_bytes"),
        actor=record.get("actor"),
        error=record.get("error"),
        sale_count=verified.get("sale_count"),
        last_sale_number=verified.get("last_sale_number"),
    )


# ---------------------------------------------------------------------------------- the refusal


class _LoadFailed(RuntimeError):
    """The client did not load the file; the sentence names what it said (§5)."""


class _Mismatch(RuntimeError):
    """The loaded database does not hold what the load reported — a failure, not a warning."""


def _fail(
    record: dict[str, Any],
    detail: str,
    *,
    drill: bool,
    safety: str,
) -> NoReturn:
    """Finish a failed attempt: sticky maintenance, the reason on the record, a loud exception.

    Nothing is retried and nothing is cleared (ADR 0033 §5): the shop stays closed, the record
    names the safety dump, and the exception carries the same sentence so the caller that is
    watching the POST does not have to poll to learn that it failed.
    """
    rule = errors.restore_failed(detail, safety=safety)
    record["state"] = maintenance.FAILED
    record["maintenance"] = not drill
    record["finished_at"] = timezone.now().isoformat()
    record["error"] = rule.message
    if not drill:
        maintenance.write(record)
    raise rule


# ---------------------------------------------------------------------------------- the answers


def _require_admin(actor: Any) -> None:
    """Only an admin restores the database (PRD §6.6) — the view's rule, and this one's.

    Both, not one: the route is the authority the client sees, and this check is what keeps a
    script, the drill or a future caller from reaching the load without it.
    """
    if getattr(actor, "role", None) != "ADMIN":
        raise errors.restore_forbidden()


def _require_confirmation(confirm: Any) -> None:
    """The typed word is the confirmation (PRD §6.6) — nothing else is accepted in its place."""
    if not isinstance(confirm, str) or confirm.strip() != RESTORE_CONFIRMATION:
        raise errors.restore_unconfirmed()


def _refuse_running_restore() -> None:
    """One restore at a time: a second request while one is loading is the documented 409 (§6).

    Read from the flag file rather than a database row, for the same reason the flag is a file:
    during a load there is no database to ask, and the state the second request needs is exactly
    the state the first one is in.

    A `RUNNING` record older than `STALE_AFTER` is not a load in progress but the record a killed
    process left behind — the same freshness rule the run list applies to a `RUNNING` dump
    (app-settings §6.1) — so it does not hold the panel hostage: the shop is still in maintenance
    (the record says so, and that flag is not cleared here), and an admin may try another dump.
    """
    record = maintenance.read()
    if record is None or record.get("state") != maintenance.RUNNING:
        return
    started = _instant(record.get("started_at"))
    if started is not None and timezone.now() - started > STALE_AFTER:
        return
    raise errors.restore_already_running()


def _refuse_open_session() -> None:
    """An open trading session is a busy shop, and a busy shop is not restored (§6, PRD §6.6).

    Sales' own read, not a query on a sales table (README §2.1 rule 2); the reference travels in
    `fields` so the screen can say which session to close instead of making the operator look.
    """
    from eixnpos.apps.sales.services import current_session

    session = current_session()
    if session is not None:
        raise errors.restore_session_open(session.reference)


def _target_database(target: str | None) -> str:
    """The database the client loads into: the configured one, or the drill's scratch name."""
    if target is None:
        return str(settings.DATABASES["default"].get("NAME") or "")
    name = str(target).strip()
    if not name:
        raise ValueError("a restore target must name a database")
    return name


# --------------------------------------------------------------------------------- the file


def _choose_source(*, filename: Any, upload: Any) -> Path:
    """The dump to load: one named in the export directory, or an upload staged into it."""
    if (filename is None) == (upload is None):
        raise errors.restore_file_invalid("Choose a backup file or upload one, not both.")
    if filename is not None:
        return _listed_file(filename)
    return _staged_upload(upload)


def _listed_file(filename: Any) -> Path:
    """A file already in the export directory in force, by plain name (never a path)."""
    name = _plain_name(filename)
    path = backups.export_directory() / name
    if not path.is_file():
        raise errors.restore_file_not_found(name)
    return path


def _staged_upload(upload: Any) -> Path:
    """Write the uploaded bytes into the export directory so the run has a file, not a stream.

    The restore needs a path: the client reads from the filesystem (a `SOURCE` statement), the
    record names a file, and an operator needs the dump to still be there afterwards. An existing
    name is never overwritten — a dump already listed may be the only copy of a day — so the new
    file takes the next `-2`, `-3` … suffix beside it.
    """
    name = _plain_name(getattr(upload, "name", ""))
    directory = backups.export_directory()
    try:
        backups.assert_export_directory(directory)
    except backups.DumpFailed as exc:
        raise errors.restore_file_invalid(str(exc)) from None
    target = _free_name(directory / name)
    temporary = target.with_name(f".{target.name}.{os.getpid()}")
    try:
        with temporary.open("wb") as handle:
            for chunk in upload.chunks():
                handle.write(chunk)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    except OSError as exc:
        temporary.unlink(missing_ok=True)
        raise errors.restore_file_invalid(f"{name} could not be written: {exc}") from None
    except BaseException:
        # An interrupted upload leaves no half-file beside the real dumps, and no report either.
        temporary.unlink(missing_ok=True)
        raise
    return target


def _plain_name(name: Any) -> str:
    """A file name, not a path: no directories, no `..`, nothing a `SOURCE` line could follow.

    Anchored to the export directory for the same reason `backups._path` anchors a run's
    filename: a name that can walk out of the directory is a name that can load anything.
    """
    if not isinstance(name, str) or not name.strip():
        raise errors.restore_file_invalid("Name the backup file to restore.")
    text = name.strip()
    if Path(text).name != text or text in {".", ".."} or "/" in text or "\\" in text:
        raise errors.restore_file_invalid(f"{text} is not a file name in the export directory.")
    return text


def _free_name(path: Path) -> Path:
    """`path`, or `stem-2.sql`, `stem-3.sql` … while the name is taken (never replaces a dump)."""
    if not path.exists():
        return path
    for index in range(2, MAX_UPLOAD_SUFFIX):
        candidate = path.with_name(f"{path.stem}-{index}{path.suffix}")
        if not candidate.exists():
            return candidate
    raise errors.restore_file_invalid(f"{path.name} and its numbered copies all exist.")


def _fingerprint(path: Path) -> tuple[int, str]:
    """The bytes' size and SHA-256 — what the record names, so the dump is identified by content."""
    try:
        size_bytes = path.stat().st_size
        digest = backups.sha256_of(path)
    except OSError as exc:
        raise errors.restore_file_invalid(f"{path.name} could not be read: {exc}") from None
    if size_bytes <= 0:
        raise errors.restore_file_invalid(f"{path.name} is empty, so there is nothing to load.")
    return size_bytes, digest


# ------------------------------------------------------------------------------ the safety dump


def _safety_dump(actor: Any) -> Any:
    """The dump that makes the restore reversible, taken **first** of all (clause 4).

    A `BackupRun` with source `RESTORE`, finished synchronously: `claim` writes the `RUNNING` row
    and `run_dump` does the work, so this is the same function the nightly entry and the button
    use. A failure here stops the restore — the run's own `error` is passed through — because a
    restore with no way back is not a restore (PRD §6.6).

    The row this writes is in the database the load will replace, so a *successful* restore takes
    the row with it; the file, its name and its hash stay on the volume and in this module's
    record, which is what the operator needs to get back to where they were.
    """
    run = backups.claim(None, source=backups.RESTORE_SOURCE, actor=actor)
    finished = backups.run_dump(run)
    if finished.status != BackupStatus.SUCCEEDED:
        raise errors.restore_safety_dump_failed(finished.filename, finished.error)
    return finished


# ------------------------------------------------------------------------------------ the load


def _load(source: Path, *, database: str, panel: bool) -> tuple[int, int]:
    """Load the dump with the MySQL client and report the figures it finds (clauses 3 and 6).

    `SOURCE` and the two `SELECT`s in one invocation: the client reads the file, writes it to the
    database, and answers the verification query against the database it has just written, so the
    figures are the dump's and not a second opinion on the app's side (ADR 0033 §6). `--batch
    --skip-column-names` makes the answer two bare lines, and the last two non-empty lines are
    taken — a dump's own statements print nothing, but a stray notice must not become a figure.

    In panel mode the ORM's pooled connections are closed before the client starts and again after
    it exits: after the load they are sockets to tables that no longer exist, and Django would go
    on answering from them (ADR 0033, last consequence). A drill (`panel=False`) touches a
    database this process does not use, so it neither closes nor reopens anything.
    """
    argv, env = _restore_invocation(database)
    argv = [*argv, "--batch", "--skip-column-names", "--default-character-set=utf8mb4"]
    argv += ["--execute", _load_script(source)]
    if panel:
        connections.close_all()
    try:
        completed = subprocess.run(
            argv,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )
    except FileNotFoundError as exc:
        raise _LoadFailed(
            backups.missing_client_message(
                argv[0], "MYSQL_RESTORE_BIN", backups.MYSQL_IMAGE_PATH, exc
            )
        ) from None
    except OSError as exc:
        raise _LoadFailed(f"could not run {argv[0]!r}: {exc}") from None
    finally:
        if panel:
            connections.close_all()
    if completed.returncode != 0:
        detail = completed.stderr.strip() or completed.stdout.strip()
        raise _LoadFailed(
            f"the load exited with status {completed.returncode}: {detail}"
            if detail
            else f"the load exited with status {completed.returncode}"
        )
    return _figures(completed.stdout)


def _load_script(source: Path) -> str:
    """`SOURCE <dump>` then the two figure statements, as the client's one script.

    The dump's directory can hold a space (`/mnt/my backups`), and `SOURCE` takes the rest of the
    line as the file name, so the path is interpolated as-is with any newline removed — it is not
    a SQL string and quoting it would only make the client look for a file with quotes in its name.
    """
    document = str(source).replace("\n", "").replace("\r", "")
    lines = [SOURCE_STATEMENT.format(path=document), *FIGURE_STATEMENTS]
    return "\n".join(lines)


def _restore_invocation(database: str) -> tuple[list[str], dict[str, str]]:
    """The `mysql` argv and environment, from the deployment's own connection settings.

    `MYSQL_RESTORE_BIN` (default `mysql`) is the counterpart of `MYSQLDUMP_BIN` (ADR 0026 §4,
    ADR 0033 §3): the client that can dump is the client that can load, so one prerequisite in the
    image covers both. The password travels in `MYSQL_PWD`, never in argv — a command line is
    readable by every process on the host.
    """
    settings_default = settings.DATABASES["default"]
    binary = str(getattr(settings, "MYSQL_RESTORE_BIN", "mysql") or "mysql")
    argv = [
        binary,
        "--host",
        str(settings_default.get("HOST") or "127.0.0.1"),
        "--port",
        str(settings_default.get("PORT") or "3306"),
        "--user",
        str(settings_default.get("USER") or ""),
        database,
    ]
    env = dict(os.environ)
    password = settings_default.get("PASSWORD")
    if password:
        env["MYSQL_PWD"] = str(password)
    return argv, env


def _figures(stdout: str) -> tuple[int, int]:
    """The last two numbers the client printed: the sale count, then the last sale number."""
    lines = [line.strip() for line in stdout.splitlines() if line.strip()]
    if len(lines) < 2:
        raise _LoadFailed("the load finished but reported no figures to verify.")
    try:
        return int(lines[-2]), int(lines[-1])
    except ValueError:
        raise _LoadFailed(f"the load reported {lines[-2:]!r}, which are not figures.") from None


# ----------------------------------------------------------------------------- the verification


def _verify(figures: tuple[int, int], *, panel: bool) -> None:
    """Compare the loaded figures with the app's own read, on a connection opened after the load.

    A mismatch is a **failure** (ADR 0033 §6): the two reads are the same database, so a
    difference means the app and the load are not talking to the same tables — the stale
    connection, a client pointed at another database, a half-finished load. There is no "warning"
    path here on purpose; a restore that cannot prove itself leaves the shop in maintenance.

    A drill loads a database this process does not read, so it has no second read to compare
    against and the load's own report is the verification (clause 7).
    """
    if not panel:
        return
    expected_count, expected_number = _ledger_figures()
    if (expected_count, expected_number) != figures:
        raise _Mismatch(
            "the restored database does not match the load: it reports "
            f"{expected_count} sales and last sale {expected_number}, the dump reported "
            f"{figures[0]} sales and last sale {figures[1]}."
        )


def _ledger_figures() -> tuple[int, int]:
    """The sale count and last sale number through the ORM — the ledger owner's read (README §2.1).

    Imported here rather than at module scope so importing this module still loads no other app's
    models (close spec §7 "Coupling"), and a `0` rather than `None` for the last number, which is
    what the client's `COALESCE(MAX(number), 0)` reports on an empty ledger.
    """
    from eixnpos.apps.sales.services import reporting

    figures = reporting.ledger_figures()
    return figures.sale_count, figures.last_sale_number or 0


def _instant(value: Any) -> datetime | None:
    """The record's ISO instant as a datetime, or `None` when it has not happened yet."""
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


__all__ = [
    "FIGURE_STATEMENTS",
    "SALES_TABLE",
    "STALE_AFTER",
    "RestoreStatus",
    "restore",
    "status",
    "status_of",
]
