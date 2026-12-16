"""The Close domain's stable refusals (close spec §3, §4; PRD §3, §4.3, §10).

Every error builder here travels through `eixnpos.core.errors.exception_handler`, so an endpoint
answers the one API envelope (docs/spec/README.md §6)::

    {"error": {"code": "…", "message": "…", "fields": {…}?}}

Three sentences are the PRD's own and are written once here so the sheet, the test and the
report cannot spell the same rule three ways: the two removal rules of PRD §3 and the
"cannot keep more than was counted" rule beside them. They are the sentences the operator reads
while standing at the drawer, so their wording is surface, not decoration.

Codes are API surface: snake_case, stable, never reused for a different rule. `session_posted`
is the same code Sales answers with (sales/errors.py): one state conflict, one code, whichever
app the caller asked.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from rest_framework import status

from eixnpos.core.errors import BusinessRule

ATTEMPT_NOT_FOUND = "attempt_not_found"
SESSION_NOT_FOUND = "session_not_found"
REPORT_NOT_FOUND = "report_not_found"
STEP_NOT_REACHED = "step_not_reached"
RECOUNT_REQUIRED = "recount_required"
REMOVAL_EXCEEDS_COUNT = "removal_exceeds_count"
REMOVAL_MISMATCH = "removal_mismatch"
KEEP_EXCEEDS_COUNT = "keep_exceeds_count"
REASON_REQUIRED = "reason_required"
SESSION_POSTED = "session_posted"
PDF_RENDER_FAILED = "pdf_render_failed"
BACKUP_ALREADY_RUNNING = "backup_already_running"
BACKUP_NOT_FOUND = "backup_not_found"
BACKUP_NOT_RUNNING = "backup_not_running"
BACKUP_NOT_READY = "backup_not_ready"
EXPORT_UNVERIFIED = "export_unverified"
#: One code for every way a submitted export directory is refused (spec §6, PRD §6.3).
BACKUP_DESTINATION_INVALID = "backup_destination_invalid"
#: The restore's own refusals (spec §6, PRD §6.6). Each names one rail, so the screen can say
#: which one an operator met rather than "the restore failed".
RESTORE_FORBIDDEN = "restore_forbidden"
RESTORE_UNCONFIRMED = "restore_unconfirmed"
RESTORE_ALREADY_RUNNING = "restore_already_running"
RESTORE_SESSION_OPEN = "restore_session_open"
RESTORE_FILE_INVALID = "restore_file_invalid"
RESTORE_FILE_NOT_FOUND = "restore_file_not_found"
RESTORE_SAFETY_DUMP_FAILED = "restore_safety_dump_failed"
RESTORE_UNAVAILABLE = "restore_unavailable"
RESTORE_FAILED = "restore_failed"
BACKUP_FILES_UNAVAILABLE = "backup_files_unavailable"

#: The word an admin types to confirm a restore (PRD §6.6, `POST /api/backups/restore`).
RESTORE_CONFIRMATION = "RESTORE"
#: The sales app's code for "a supervisor must approve this" (sales/errors.py), reused because
#: it is the same rule: one refusal, one code, whichever app the caller asked.
APPROVAL_REQUIRED = "approval_required"

#: The reason column's width (close spec §1); a longer reason cannot be stored (`DECIMAL` no —
#: `VARCHAR(500)`), so it is refused rather than silently cut.
REASON_MAX_LENGTH = 500


def session_reference(session: Any) -> str | None:
    """The session's public reference when the caller already carries one (`S-000012`)."""
    reference = getattr(session, "reference", None)
    if reference:
        return str(reference)
    number = getattr(session, "number", None)
    return None if number is None else f"S-{int(number):06d}"


def session_posted(session: Any) -> BusinessRule:
    """409: the session is already `POSTED`, so there is nothing left to close (PRD §1, §4.4).

    Sales' own lock raises this condition with the till's sentence ("this sale was not
    completed"); the register's caller gets the same code with a sentence that reads correctly on
    the close screen. The code is shared on purpose — one state conflict, one code.
    """
    reference = session_reference(session)
    fields = {"session": reference} if reference else None
    return BusinessRule(
        SESSION_POSTED,
        "This session is already posted — a closed session has no further close.",
        fields=fields,
        status_code=status.HTTP_409_CONFLICT,
    )


def attempt_not_found() -> BusinessRule:
    """404: the session has no saved cash count, so the named step has nothing to act on."""
    return BusinessRule(
        ATTEMPT_NOT_FOUND,
        "No cash count is saved for this session.",
        status_code=status.HTTP_404_NOT_FOUND,
    )


def session_not_found() -> BusinessRule:
    """404: no such trading session — the route names one the store never opened.

    A session that is posted is *not* this refusal; it answers `session_posted` from whichever
    service owns the rule. This is the id that matches nothing at all.
    """
    return BusinessRule(
        SESSION_NOT_FOUND,
        "That trading session does not exist.",
        status_code=status.HTTP_404_NOT_FOUND,
    )


def report_not_found() -> BusinessRule:
    """404: the session has no report, because it has not been closed yet (close spec §5).

    The report is rendered from the immutable close record, so before a close there is nothing to
    render — and an open session has no report rather than an empty one (PRD §6).
    """
    return BusinessRule(
        REPORT_NOT_FOUND,
        "This session has no close report until it is closed.",
        status_code=status.HTTP_404_NOT_FOUND,
    )


def step_not_reached() -> BusinessRule:
    """409: the caller asked for a step the attempt has not reached (PRD §UI "no skipping")."""
    return BusinessRule(
        STEP_NOT_REACHED,
        "Complete the cash removal step before reconciling.",
        status_code=status.HTTP_409_CONFLICT,
    )


def recount_required() -> BusinessRule:
    """409: the count is saved at a later step; only Recount returns to step 1 (PRD §4.3).

    Saving a fresh count on top of a removal would silently leave a breakdown that no longer adds
    up, so the documented way back — Recount, which increments the counter — is the only one.
    """
    return BusinessRule(
        RECOUNT_REQUIRED,
        "The count is saved — recount to change the quantities.",
        status_code=status.HTTP_409_CONFLICT,
    )


def removal_exceeds_count(denomination: Any, counted_qty: int, removed_qty: int) -> BusinessRule:
    """422: one denomination removes more than was counted — PRD §3's sentence, to the letter.

    The denomination's label and kind pick the noun, so the message reads `$5 bills` or `25¢
    coins` from the reference row rather than from a hard-coded list (PRD §18).
    """
    noun = "coins" if getattr(denomination, "kind", "") == "COIN" else "bills"
    return BusinessRule(
        REMOVAL_EXCEEDS_COUNT,
        f"You cannot remove more {denomination.label} {noun} than were counted.",
        fields={
            "denomination_id": denomination.pk,
            "counted_qty": counted_qty,
            "removed_qty": removed_qty,
        },
    )


def removal_mismatch(target: Decimal, remaining: Decimal) -> BusinessRule:
    """422: the removal does not total `counted - kept` — PRD §3's sentence.

    `remaining` is `target - sum(removed)`, which is what the operator still has to assign. A
    negative figure means the breakdown totals too much; the PRD's sentence only describes the
    unaccounted direction, so that case says "too much" rather than printing a minus sign the
    operator has to interpret.
    """
    if remaining < 0:
        message = f"Removal must total {target} — {abs(remaining)} too much."
    else:
        message = f"Removal must total {target} — {remaining} still unaccounted."
    return BusinessRule(
        REMOVAL_MISMATCH,
        message,
        fields={"target": str(target), "remaining": str(remaining)},
    )


def keep_exceeds_count(counted_total: Decimal, keep_float: Decimal) -> BusinessRule:
    """422: the kept float is larger than the drawer — PRD §3's sentence.

    Checked against the denominations, not the expected figure, so the blind count stays blind.
    """
    return BusinessRule(
        KEEP_EXCEEDS_COUNT,
        "You cannot keep more cash than was counted.",
        fields={"counted_total": str(counted_total), "keep_float": str(keep_float)},
    )


def reason_required(difference: Decimal | None = None) -> BusinessRule:
    """422: a non-zero difference needs a written reason before it can be accepted (PRD §4.3).

    `difference` is carried in `fields` because the dialog states the amount being accepted; the
    client does not have to re-read the summary to render the sentence.
    """
    return BusinessRule(
        REASON_REQUIRED,
        "Enter a reason for the difference before closing.",
        fields=None if difference is None else {"difference": str(difference)},
    )


def reason_too_long() -> BusinessRule:
    """422: the reason is longer than the column and the PRD's 500-character limit.

    The same code as a missing reason: from the operator's side it is one field failing one rule
    ("write a reason, up to 500 characters"), and the message says which half failed.
    """
    return BusinessRule(
        REASON_REQUIRED,
        f"A reason must be {REASON_MAX_LENGTH} characters or fewer.",
    )


def pdf_render_failed() -> BusinessRule:
    """500: the report renderer raised, so there is no PDF to serve (close spec §5).

    A 500 rather than a 4xx because nothing the operator did caused it and nothing they retype
    fixes it; the exception is logged by `close.services.report.render`, never put in the body —
    a template path or a system-library traceback is not the operator's error message.
    """
    return BusinessRule(
        PDF_RENDER_FAILED,
        "The close report could not be generated. Try again or contact an administrator.",
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
    )


# ------------------------------------------------------------------------------- backup runs


def backup_already_running() -> BusinessRule:
    """409: the database already holds a `RUNNING` run, so this one may not start (spec §6 K4).

    The refusal comes from the unique index over `running_marker`, not from a flag this module
    could forget to clear: two requests a millisecond apart cannot both win the insert.
    """
    return BusinessRule(
        BACKUP_ALREADY_RUNNING,
        "A backup is already running — wait for it to finish.",
        status_code=status.HTTP_409_CONFLICT,
    )


def backup_not_found(run: Any) -> BusinessRule:
    """404: no such run, so there is nothing to export or download."""
    return BusinessRule(
        BACKUP_NOT_FOUND,
        "That backup run does not exist.",
        fields={"backup": _run_id(run)},
        status_code=status.HTTP_404_NOT_FOUND,
    )


def backup_not_running(run: Any) -> BusinessRule:
    """409: the command was handed a run that is already finished, so it may not adopt it.

    Only the API's `POST /api/backups` path could produce this: it names an id, and a finished
    row named that way would be re-dumped in place.
    """
    return BusinessRule(
        BACKUP_NOT_RUNNING,
        "That backup run has already finished.",
        fields={"backup": _run_id(run)},
        status_code=status.HTTP_409_CONFLICT,
    )


def backup_not_ready(run: Any) -> BusinessRule:
    """409: the run has no verified file to hand out — it failed, is still running, or is gone.

    A finished run whose file is missing is the same refusal: the row is the record of a dump
    that no longer exists on the volume, and pretending otherwise would be the silent success
    decision K5 exists to prevent.
    """
    return BusinessRule(
        BACKUP_NOT_READY,
        "That backup has no file in the export directory.",
        fields={"backup": _run_id(run), "status": getattr(run, "status", None)},
        status_code=status.HTTP_409_CONFLICT,
    )


def export_unverified(reason: str, run: Any = None) -> BusinessRule:
    """422: the copy does not carry the bytes that were read, or could not be written at all.

    One code for every way an export fails to prove itself (spec §6, decision K5): a hash that
    differs, an export directory that is missing or unwritable, a file that cannot be re-read.
    The message names which, because "the export failed" is not something an operator can act on.
    """
    return BusinessRule(
        EXPORT_UNVERIFIED,
        f"The export could not be verified: {reason}",
        fields=None if run is None else {"backup": _run_id(run)},
    )


def destination_invalid(reason: str) -> BusinessRule:
    """422: the submitted export directory cannot take a dump (spec §6, app-settings §6.3).

    `reason` is the sentence the run itself records: `set_destination` catches the dump's own
    `_assert_export_directory` refusal and passes its message through unchanged, so the panel's
    refusal and the FAILED run's `error` cannot drift apart (PRD §6.3, "refused with the
    sentence the run would have failed with").
    """
    return BusinessRule(
        BACKUP_DESTINATION_INVALID,
        reason,
        fields={"path": reason},
    )


def download_approval_required() -> BusinessRule:
    """403: a cashier may not take a copy of the database without a supervisor's PIN (spec §6).

    403 rather than 422 because the request is refused for who is asking, not for what it
    contains: with a manager's approval the same call answers the file (users PRD §4.1). The
    code is the sales app's `approval_required` for the same reason `session_posted` is shared —
    one rule, one code, whichever app the caller asked.
    """
    return BusinessRule(
        APPROVAL_REQUIRED,
        "A backup download needs a manager's or an admin's approval.",
        fields={"action": "BACKUP_DOWNLOAD"},
        status_code=status.HTTP_403_FORBIDDEN,
    )


# ----------------------------------------------------------------------------------- the restore


def restore_forbidden() -> BusinessRule:
    """403: only an admin restores the database (app-settings PRD §6.6, close spec §6).

    403 rather than 422 for the same reason a cashier's download is: the request is refused for
    *who is asking*, and nothing they retype changes it.
    """
    return BusinessRule(
        RESTORE_FORBIDDEN,
        "Only an admin can restore the database.",
        status_code=status.HTTP_403_FORBIDDEN,
    )


def restore_unconfirmed() -> BusinessRule:
    """422: the typed confirmation is missing or wrong (PRD §6.6, "requires typing RESTORE").

    The rail the PRD calls out by name. It is checked before anything is written anywhere, so a
    mistyped word costs a round trip and nothing else.
    """
    return BusinessRule(
        RESTORE_UNCONFIRMED,
        f"Type {RESTORE_CONFIRMATION} to confirm the restore.",
        fields={"confirm": f"Type {RESTORE_CONFIRMATION}."},
    )


def restore_already_running() -> BusinessRule:
    """409: a restore is loading right now, so this one may not start (spec §6).

    Read from the maintenance record, which is also what the panel polls: it is the only state
    available while the database is being replaced.
    """
    return BusinessRule(
        RESTORE_ALREADY_RUNNING,
        "A restore is already running — wait for it to finish.",
        status_code=status.HTTP_409_CONFLICT,
    )


def restore_session_open(reference: Any = None) -> BusinessRule:
    """409: the shop is trading, so the database may not be replaced under it (§6, PRD §6.6).

    The reference travels in `fields` because the operator's next action is to close *that*
    session; "close the session first" without naming it makes them go and look.
    """
    name = f" session {reference}" if reference else " trading session"
    return BusinessRule(
        RESTORE_SESSION_OPEN,
        f"Close the open{name} first — the shop cannot be restored while it is trading.",
        fields={"session": reference} if reference else None,
        status_code=status.HTTP_409_CONFLICT,
    )


def restore_file_invalid(reason: str) -> BusinessRule:
    """422: no usable dump was named or uploaded, with the reason the caller can act on."""
    return BusinessRule(
        RESTORE_FILE_INVALID,
        reason,
        fields={"file": reason},
    )


def restore_file_not_found(name: str) -> BusinessRule:
    """404: the named file is not in the export directory in force (spec §6)."""
    return BusinessRule(
        RESTORE_FILE_NOT_FOUND,
        f"{name} is not in the export directory.",
        fields={"file": name},
        status_code=status.HTTP_404_NOT_FOUND,
    )


def restore_safety_dump_failed(filename: str, reason: Any) -> BusinessRule:
    """422: the safety dump did not finish, so nothing was restored (ADR 0033 clause 4).

    The run's own `error` is passed through: the operator needs to know whether the directory is
    missing, the client is absent or the database refused the dump, and this module would only be
    paraphrasing whatever `run_dump` already wrote on the row.
    """
    detail = str(reason) if reason else "the run recorded no reason"
    return BusinessRule(
        RESTORE_SAFETY_DUMP_FAILED,
        f"The safety dump {filename} did not finish, so nothing was restored: {detail}",
        fields={"safety_dump": filename, "error": detail},
    )


def restore_unavailable(reason: str) -> BusinessRule:
    """500: the maintenance flag could not be written, so the restore never started (§2).

    Refused *before* the load, deliberately: a restore whose 503 gate cannot be raised would
    replace the database of a shop that goes on trading into it.
    """
    return BusinessRule(
        RESTORE_UNAVAILABLE,
        f"The restore could not start: maintenance mode could not be set ({reason}).",
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
    )


def restore_failed(reason: str, *, safety: str) -> BusinessRule:
    """500: the load did not complete or did not verify — the shop stays in maintenance (§5).

    500 rather than 4xx because nothing the operator types fixes it: the sentence names the safety
    dump, which is the way back, and the panel keeps saying so until a later restore succeeds.
    """
    return BusinessRule(
        RESTORE_FAILED,
        f"The restore did not complete: {reason} The safety dump is {safety}; "
        "the shop stays in maintenance mode.",
        fields={"safety_dump": safety, "error": reason},
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
    )


def backup_files_unavailable(reason: str) -> BusinessRule:
    """422: the export directory cannot be listed, with the sentence a run would fail with (§6).

    Not an empty list: "there are no backups" and "the export directory is not there" are
    different facts, and only one of them means somebody should look at the mount.
    """
    return BusinessRule(
        BACKUP_FILES_UNAVAILABLE,
        reason,
        fields={"path": reason},
    )


def _run_id(run: Any) -> Any:
    """The run's id from a model instance or a bare id, for the `fields` mapping."""
    for attribute in ("pk", "id"):
        value = getattr(run, attribute, None)
        if value is not None:
            return value
    return run if isinstance(run, int) else None
