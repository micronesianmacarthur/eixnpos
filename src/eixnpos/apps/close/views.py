"""The close register's API: `/api/close` and `/api/backups` (close spec §3, §5, §6).

Every view here does the same three things: it authorises the caller, it asks `close.services`
(or the read DTOs in `close.services.ledger`) for what happened, and it shapes the answer. No view
decides what is blind, how a removal totals, whether a session may be posted, or what a backup
export must prove — those rules live in the services so a script and a test receive the same
refusal as the screen (AGENTS.md §2).

Role split (PRD "Users and permissions", spec §7 "Authority"):

* **Every role** runs the register — the entry read, the prefill, the three steps, the commit, the
  close records, the history and a report — because the shop trades without a manager on site.
* **The backup list** is manager/admin, the operational view app-settings §6.1 gives them.
* **A cashier's copy** of the database needs a supervisor's approval; managers and admins take one
  directly. That rule is `backups.export`/`backups.download`, not a role check here: the view
  passes the modal's credentials through and lets the service refuse with `403 approval_required`.

One absence is deliberate. Nothing on this surface posts a session except `POST …/commit`, which
is the one door ADR 0007 leaves open; `GET …/{session}` says `can_close: false` for a posted
session rather than offering a second close (PRD acceptance 2).
"""

from __future__ import annotations

from typing import Any

from django.http import FileResponse, HttpResponse
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from eixnpos.core.auth import require_role

from . import maintenance, serializers, services

#: The roles that read the operational backup list (app-settings §6.1, close spec §7 "Authority").
BACKUP_LIST_ROLES = ("MANAGER", "ADMIN")


class RegisterView(APIView):
    """Base for the register's routes: every answer is `Cache-Control: no-store`.

    The register shows live money — the drawer's count, the session's takings, a run's status —
    so a cached response is worse than a slow one, the same rule Sales Manager's reads follow.
    Set here once rather than remembered on every route.
    """

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "no-store"
        return response


# --------------------------------------------------------------------------------- the register


class CloseRegisterView(RegisterView):
    """GET `/api/close` — the open session, the sheet's denominations and the closed sessions.

    PRD §1's entry state in one read: the open session with its age, float and sales so far, the
    configured denominations the count sheet is drawn from, and the closed sessions with their
    records, paginated. `open` is null — not a 404 — when the shop is not trading, because the
    screen's blocking state is a normal answer.
    """

    def get(self, request):
        require_role(request.user)
        page = services.ledger.register(
            request.query_params.get("page"), request.query_params.get("page_size")
        )
        return Response(serializers.RegisterSerializer(page).data)


class CloseSuggestedFloatView(RegisterView):
    """GET `/api/close/suggested-float` — the opening float sales prefills with (PRD §1.2).

    The last close's kept float, or 0.00 before the shop's first close. It is here because the
    session's opening float is declared by Sales, and the only honest source for its default is
    the newest `CloseRecord` — a read this app owns.
    """

    def get(self, request):
        require_role(request.user)
        return Response(
            serializers.SuggestedFloatSerializer(
                {"suggested_float": services.ledger.suggested_float()}
            ).data
        )


class CloseSessionView(RegisterView):
    """GET `/api/close/{session}` — one session's close detail, posted or open.

    A posted session answers with its record and `can_close: false`: the closed state offers the
    report and never a Close action (PRD acceptance 2). An open session answers its live row plus
    the draft's step when one exists, so a second user is told whose attempt they are holding.
    """

    def get(self, request, session):
        require_role(request.user)
        return Response(serializers.SessionDetailSerializer(services.ledger.detail(session)).data)


class CloseHistoryView(RegisterView):
    """GET `/api/close/history` — the PRD's close history, one page of close records.

    Open/close times, who closed, counted, expected and difference, newest first, in the shared
    `§6` page shape (PRD "Reporting requirements"). It reads the records alone, so a closed
    session's figures cannot drift with live sales (decision K3).
    """

    def get(self, request):
        require_role(request.user)
        page = services.ledger.history(
            request.query_params.get("page"), request.query_params.get("page_size")
        )
        return Response(serializers.RecordPageSerializer(page).data)


# ------------------------------------------------------------------------------------ the steps


class CloseAttemptView(RegisterView):
    """The attempt at one session: steps 1 and 2, blind by construction (spec §3).

    GET resumes — the furthest step, the quantities, who started it and when (PRD §8); a session
    with no draft starts one under the caller's name, because entering the flow *is* starting it.
    PUT saves the counted quantities (step 1) and PATCH the kept float and removal (step 2). The
    responses carry the attempt's own numbers and never the expected figure or a hint of it
    (PRD §2, §UI "The blind count is absolute"); the summary is where the figure first appears.
    """

    def get(self, request, session):
        require_role(request.user)
        target = services.ledger.open_attempt_session(session)
        attempt = services.start_or_resume(target, request.user)
        return Response(serializers.AttemptSerializer(attempt).data)

    def put(self, request, session):
        require_role(request.user)
        target = services.ledger.open_attempt_session(session)
        attempt = services.save_count(target, request.user, _payload(request).get("counted"))
        return Response(serializers.AttemptSerializer(attempt).data)

    def patch(self, request, session):
        require_role(request.user)
        target = services.ledger.open_attempt_session(session)
        payload = _payload(request)
        attempt = services.save_removal(
            target,
            request.user,
            payload.get("keep_float"),
            payload.get("removed"),
        )
        return Response(serializers.AttemptSerializer(attempt).data)


class CloseRecountView(RegisterView):
    """POST `/api/close/{session}/attempt/recount` — back to step 1, quantities intact (PRD §4.3).

    The only step that moves backwards; it increments the recount counter and changes nothing
    else. Any role may ask (PRD "Users and permissions").
    """

    def post(self, request, session):
        require_role(request.user)
        target = services.ledger.open_attempt_session(session)
        return Response(serializers.AttemptSerializer(services.recount(target, request.user)).data)


class CloseDiscardView(RegisterView):
    """POST `/api/close/{session}/attempt/discard` — let the draft go; the session stays sellable.

    The confirmation is the client's (PRD §8); the deletion and its audit row are the service's.
    Nothing is left to return, so the answer is `204`.
    """

    def post(self, request, session):
        require_role(request.user)
        target = services.ledger.open_attempt_session(session)
        services.discard(target, request.user)
        return Response(status=status.HTTP_204_NO_CONTENT)


class CloseSummaryView(RegisterView):
    """GET `/api/close/{session}/attempt/summary` — step 3's reveal (PRD §4.1).

    The cash walk, the takings by method and the denomination table, with expected cash and the
    difference appearing here for the first time. Step 2 must be saved first; asking earlier is
    the service's `409 step_not_reached`, never a summary with invented zeros.
    """

    def get(self, request, session):
        require_role(request.user)
        target = services.ledger.open_attempt_session(session)
        return Response(serializers.SummarySerializer(services.summary(target)).data)


class CloseCommitView(RegisterView):
    """POST `/api/close/{session}/commit` — the one path to `POSTED` (PRD §4.4, ADR 0007).

    The body is `{reason?}`; a non-zero difference without one is `422 reason_required`. An
    `Idempotency-Key` claims `close.commit`, so a retried submission returns the record the first
    one wrote while a different submission on the same session is `409 session_posted` — the
    service's lock, not a view's check.
    """

    def post(self, request, session):
        require_role(request.user)
        target = services.ledger.commit_session(session)
        record = services.commit(
            target,
            request.user,
            _payload(request).get("reason"),
            idempotency_key=_idempotency_key(request),
        )
        return Response(
            {"record": serializers.RecordRowSerializer(services.ledger.record_row(record)).data},
            status=status.HTTP_201_CREATED,
        )


class CloseReportView(RegisterView):
    """GET `/api/close/{session}/report.pdf` — the server-generated report (close spec §5).

    The bytes are rendered from the close record alone (decision K3) and never stored, and the
    three headers are PRD §6's: `application/pdf`, an inline `close-S-000012.pdf` and `no-store`.
    A session that has not closed has no report — that is a 404, not a blank document.
    """

    def get(self, request, session):
        require_role(request.user)
        record = services.ledger.report_record(session)
        payload = services.report.render(record)
        response = HttpResponse(payload, content_type="application/pdf")
        response["Content-Disposition"] = (
            f'inline; filename="{services.ledger.report_filename(record)}"'
        )
        response["Cache-Control"] = "no-store"
        return response


class CloseReportFileView(RegisterView):
    """POST `/api/close/{session}/report-file` — write the accountant's JSON again (§5.2).

    The screen's **Write again**: the record is immutable and is the file's only input, so a
    retry is a write and never a repair of the close. Every role may ask, because the retry
    writes only the derived file (PRD §6, spec §5.2); an open session is the same 404 the PDF
    answers. The outcome lands on the record's `CloseReportFile` row, and the answer is the record
    row every record route returns — `report_file_error` is `null` when the write succeeded and
    the new sentence when it failed again.
    """

    def post(self, request, session):
        require_role(request.user)
        record = services.ledger.report_record(session)
        services.report.write(record)
        return Response(serializers.RecordRowSerializer(services.ledger.record_row(record)).data)


# ------------------------------------------------------------------------------------- backups


class BackupFilesView(RegisterView):
    """GET `/api/backups/files` — the dumps in the export directory in force (spec §6, PRD §6.6).

    Managers read it because the Backups panel is their operational view (app-settings §6.1) and
    it is the list the restore picks from; only an admin restores, which `BackupRestoreView`
    decides. The facts are the server's — name, size, modified time and SHA-256 of the bytes on
    disk — so an operator can compare a file with the copy kept off the machine (ADR 0030) before
    choosing it.
    """

    def get(self, request):
        require_role(request.user, *BACKUP_LIST_ROLES)
        return Response(
            serializers.BackupFileListSerializer({"files": services.backups.files()}).data
        )


class BackupRestoreView(RegisterView):
    """POST `/api/backups/restore` — one file, one confirmation, behind maintenance (§6, ADR 0033).

    The body is `{filename | upload, confirm: "RESTORE"}`. Every rail is the service's: who may
    ask, the typed word, the open session, the safety dump, the load, the verification and the
    flag. This view only authorises the route and shapes the answer — so a script and a test meet
    the same refusals the panel does (AGENTS.md §2).

    The request **runs the restore**: it answers when the load has finished, with the same shape
    the status route polls, and a failure answers `error.fields.safety_dump` naming the way back.

    **A successful load ends the caller's session** (ADR 0033 §7). The database that answers is
    not the one this session's row lived in — a session created after the dump was taken is gone
    with the load — so the session middleware would try to save a row that no longer exists and
    turn a restore that worked into a bare `400 SessionInterrupted`, answered *after* this view had
    already returned its `SUCCEEDED`. Ending the session here leaves the middleware nothing to
    save; the operator signs in again (`docs/ops/restore.md` §3 step 2). A **failed** restore
    leaves the session alone, which is what keeps the admin signed in to read the error naming the
    safety dump.
    """

    def post(self, request):
        require_role(request.user, "ADMIN")
        payload = _payload(request)
        restored = services.restore.restore(
            request.user,
            filename=payload.get("filename"),
            upload=_uploaded(request, payload),
            confirm=payload.get("confirm"),
        )
        data = serializers.RestoreStatusSerializer(restored).data
        if restored.state == maintenance.SUCCEEDED:
            request.session.flush()
        return Response(data)


class BackupRestoreStatusView(APIView):
    """GET `/api/backups/restore/status` — what the panel polls, from inside maintenance (§6).

    Two deliberate departures from every other route on this surface, both needed to keep the
    answer available exactly while a load is replacing the database:

    * **No session and no authentication.** The restored database may no longer hold the admin's
      session, and a middleware or DRF authentication step would query a database that is
      half-replaced. With no authenticator the request touches no table at all (ADR 0033 §2 —
      "the restore's own status endpoint answers so the panel can poll").
    * **No cache.** It is live progress; a cached 200 would be the one thing a polling screen can
      be fooled by (this view cannot use `RegisterView`, which is where the header is set).
    """

    authentication_classes: tuple = ()
    permission_classes: tuple = (AllowAny,)

    def get(self, request):
        response = Response(serializers.RestoreStatusSerializer(services.restore.status()).data)
        response["Cache-Control"] = "no-store"
        return response


class BackupCollectionView(RegisterView):
    """`/api/backups` — start a run (every role), then read the list (manager/admin).

    A POST writes the `RUNNING` row synchronously and hands the dump to the management command, so
    the client that polls has a real run to name; a second run while one is going is the
    database's `409 backup_already_running` (decision K4). The list is app-settings §6.1's
    operational view: managers and admins only, newest first, in the shared page shape.
    """

    def get(self, request):
        require_role(request.user, *BACKUP_LIST_ROLES)
        page = services.backups.list_runs(
            request.query_params.get("page"), request.query_params.get("page_size")
        )
        return Response(serializers.BackupPageSerializer(page).data)

    def post(self, request):
        require_role(request.user)
        run = services.backups.start(_payload(request).get("source"), request.user)
        return Response(serializers.BackupRunSerializer(run).data, status=status.HTTP_201_CREATED)


class BackupDestinationView(RegisterView):
    """`/api/backups/destination` — the export directory in force, and an admin's change (§6).

    Reading is the Backups panel's, so it is managers and admins (app-settings §6.1, §6.3);
    changing it is admin only, and the path is tested with the dump's own
    `_assert_export_directory` before it is stored. A refused path answers `422
    backup_destination_invalid` with the sentence the run would have failed with, and the change
    is audited old → new (PRD §6.3).
    """

    def get(self, request):
        require_role(request.user, *BACKUP_LIST_ROLES)
        return Response(
            serializers.BackupDestinationSerializer(services.backups.destination()).data
        )

    def patch(self, request):
        require_role(request.user, "ADMIN")
        changed = services.backups.set_destination(_payload(request).get("path"), request.user)
        return Response(serializers.BackupDestinationSerializer(changed).data)


class BackupExportView(RegisterView):
    """POST `/api/backups/{run}/export` — a copy proven by re-reading and hashing it (K5).

    A manager or admin exports directly; a cashier's request carries the approval modal's
    `approver_username`/`approver_pin` and is either approved or refused with
    `403 approval_required`. A copy whose hash does not match is `422 export_unverified`, and the
    dump that was there is left untouched.
    """

    def post(self, request, run):
        require_role(request.user)
        payload = _payload(request)
        exported = services.backups.export(
            run,
            request.user,
            approver_username=payload.get("approver_username"),
            approver_pin=payload.get("approver_pin"),
            client_ip=_client_ip(request),
        )
        return Response(serializers.BackupExportSerializer(exported).data)


class BackupDownloadView(RegisterView):
    """GET `/api/backups/{run}/download` — stream the dump, with the authority on the way out.

    The service computes the hash of the bytes about to be streamed and writes the audit row
    before the handle is returned, so no copy leaves without a line naming who took it and who
    approved it (spec §6). A cashier's approval travels on the query string, because the route is
    a GET the browser navigates to; the response is `no-store`, and the LAN has no TLS anyway
    (ADR 0027), so the PIN is not exposed to anything a POST would have protected it from.
    """

    def get(self, request, run):
        require_role(request.user)
        download = services.backups.download(
            run,
            request.user,
            approver_username=request.query_params.get("approver_username"),
            approver_pin=request.query_params.get("approver_pin"),
            client_ip=_client_ip(request),
        )
        response = FileResponse(
            download.handle,
            as_attachment=True,
            filename=download.filename,
        )
        response["Cache-Control"] = "no-store"
        return response


# ------------------------------------------------------------------------------------- helpers


def _payload(request) -> dict[str, Any]:
    """The request body as a plain mapping; the service refuses unknown keys itself."""
    data = request.data
    if hasattr(data, "dict"):
        data = data.dict()
    return dict(data)


def _idempotency_key(request) -> str | None:
    """The state-changing submission's key, if the client sent one (README §6)."""
    return request.headers.get("Idempotency-Key")


def _uploaded(request, payload: dict[str, Any]) -> Any:
    """The multipart `upload` field, if the request carried one (PRD §6.6's uploaded dump).

    A file travels as multipart, where DRF's `request.data` holds the `UploadedFile` itself, and
    a JSON body cannot carry bytes at all — so both places are checked and the service is what
    decides whether exactly one of `filename`/`upload` was given.
    """
    uploaded = request.FILES.get("upload") or payload.get("upload")
    return uploaded if hasattr(uploaded, "chunks") else None


def _client_ip(request) -> str | None:
    """The caller's address for the approval trail, or `None` when the test client has none."""
    return request.META.get("REMOTE_ADDR") or None
