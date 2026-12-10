"""The Sales API: the till's session bar, search, completion, receipt and the two reversals (§6).

Every view is thin. `require_role` is the only authority check and it runs before anything else,
so a cashier's direct URL to a manager's action is a 403 rather than an empty screen. The rules —
which session may be opened, what a sale costs, whether it may be voided or returned, how the
refund split is computed and what the receipt is called — all live in `sales.services`, which is
what lets a script or a test receive the same refusal as the sale screen (spec §6, AGENTS.md §2).

Role split (PRD "Users and permissions", spec §6):

* cashier, manager and admin **open** a session, **complete** a sale, **void** one, read the
  session, the search and any receipt — the shop often trades without a manager on site;
* manager and admin **return** a posted sale and **preview** that return, because it pays money
  back against takings that have already been counted.

Two absences are deliberate. There is **no session-post route**: posting is the close register's
act and the only path to it is `POST /api/close/{session}/commit` (PRD §1.3, ADR 0007), which is
why `test_sales_api.py` asserts that `/api/session/post` does not exist. There is no sale list
either: looking up past sales is Sales Manager's surface (PRD Purpose).
"""

from __future__ import annotations

from typing import Any

from django.http import Http404
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from eixnpos.apps.inventory.services import search_products
from eixnpos.core.auth import require_role

from . import serializers, services
from .models import Sale

#: Every active account reads the session, the search and a receipt, and may ring, void and open
#: a session (PRD "Users and permissions", §1.2, §9.2).
TILL_ROLES = ("CASHIER", "MANAGER", "ADMIN")
#: Paying money back against counted takings, and previewing that payout (PRD §10.2, spec §6).
REFUND_ROLES = ("MANAGER", "ADMIN")


class SessionView(APIView):
    """POST `/api/session` — open the trading session with its opening float (PRD §1.2).

    Any signed-in account may open (PRD §1.2), so the gate is authentication and the audited
    `opened` row is the service's. A second session is `409 already_open` naming the one in the
    way, which is the service's rule and not a view's check. The response is the same shape the
    session bar polls, so the screen replaces the bar from either call.

    The opening float is the cash already in the drawer. Its prefill — the previous close's kept
    float — is a read of the last `CloseRecord` and belongs to the `close` app's service; it is not
    invented here (spec §6).
    """

    def post(self, request):
        require_role(request.user)
        payload = _payload(request)
        session = services.open_session(request.user, payload.get("opening_float"))
        return Response(
            {"session": serializers.SessionSerializer(services.session_dto(session)).data},
            status=status.HTTP_201_CREATED,
        )


class SessionCurrentView(APIView):
    """GET `/api/session/current` — the open session with its age, or `{"session": null}`.

    The session bar polls this. Age is the count of minutes since opening, so a forgotten session
    is visible rather than silent (PRD §1.4). No session is open is a normal answer, not a 404:
    the till shows the blocking state and offers the open action (PRD §1.5).
    """

    def get(self, request):
        require_role(request.user)
        session = services.current_session()
        return Response(
            {"session": (None if session is None else serializers.SessionSerializer(session).data)}
        )


class SaleSearchView(APIView):
    """GET `/api/sales/search?q=` — the till's capped product search (PRD §3.1).

    Delegates to `inventory.services.search_products`, which owns the cap (≤ 15 active hits, name
    order) and the two-character minimum, so a client that forgot either still gets the PRD's
    list. An empty term answers nothing — never the whole catalogue (PRD §3.1).
    """

    def get(self, request):
        require_role(request.user)
        hits = search_products(request.query_params.get("q"))
        return Response(serializers.SaleSearchHitSerializer(hits, many=True).data)


class SaleCompleteView(APIView):
    """POST `/api/sales/complete` — cart, tenders and approvals become a sale (PRD §6, §7).

    One response carries the sale **and** its receipt, both read back from the row that was just
    written: the screen cannot show a total the sale does not have, because it never computes one.
    `Idempotency-Key` claims `sales.complete`, so a double submit returns the same sale instead of
    ringing a second one (PRD §7, README §6); a replay rebuilds the receipt from the same sale, so
    the second response is the first one.
    """

    def post(self, request):
        require_role(request.user)
        payload = _payload(request)
        sale = services.complete_sale(
            request.user,
            payload.get("cart"),
            payload.get("tenders"),
            payload.get("approvals"),
            idempotency_key=_idempotency_key(request),
        )
        return Response(
            {
                "sale": serializers.SaleSerializer(sale).data,
                "receipt": serializers.ReceiptSerializer(services.receipt(sale.id)).data,
            },
            status=status.HTTP_201_CREATED,
        )


class SaleReceiptView(APIView):
    """GET `/api/sales/{number}/receipt` — the shared receipt render model (PRD §8.1).

    Readable by every role, including for a sale in a posted session: the receipt is what the
    customer was given, and re-displaying it changes nothing. The title and the tender split are
    the service's, so this payload and the one completion returns cannot drift.
    """

    def get(self, request, number):
        require_role(request.user)
        return Response(serializers.ReceiptSerializer(services.receipt(_sale(number).pk)).data)


class SaleVoidView(APIView):
    """POST `/api/sales/{number}/void` — reverse a sale still in the open session (PRD §9).

    Any signed-in account may void and a reason is required (PRD §9.2); both are the service's
    rules. `Idempotency-Key` claims `sales.void`, so a double submit returns the first reversal
    rather than failing on the second `already_voided`.
    """

    def post(self, request, number):
        require_role(request.user)
        sale = _sale(number)
        reversal = services.void_sale(
            request.user,
            sale,
            _payload(request).get("reason"),
            idempotency_key=_idempotency_key(request),
        )
        return Response(serializers.ReversalSerializer(reversal).data)


class SaleReturnPreviewView(APIView):
    """POST `/api/sales/{number}/return/preview` — eligibility, remaining qty and the split.

    Manager/admin only, and read-only: nothing is locked, written or reserved, because
    `return_sale` re-reads every figure under its own locks and is the control (spec §5). A POST
    because it answers a question about a proposed document, not because it changes one, so it
    takes no `Idempotency-Key`.
    """

    def post(self, request, number):
        require_role(request.user, *REFUND_ROLES)
        preview = services.return_preview(request.user, _sale(number))
        return Response(serializers.ReturnPreviewSerializer(preview).data)


class SaleReturnView(APIView):
    """POST `/api/sales/{number}/return` — post a `RET-` document into the current session (§5).

    Manager/admin only (PRD §10.2). The body is `{lines, refunds?, reason}`: an omitted `refunds`
    accepts the suggested pro-rata split, and an empty list means no refund at all. The quantities,
    the split, the credit ceiling and the `RET-` number are all the service's, under its locks.
    """

    def post(self, request, number):
        require_role(request.user, *REFUND_ROLES)
        payload = _payload(request)
        reversal = services.return_sale(
            request.user,
            _sale(number),
            payload.get("lines"),
            payload.get("refunds"),
            payload.get("reason"),
            idempotency_key=_idempotency_key(request),
        )
        return Response(
            serializers.ReversalSerializer(reversal).data,
            status=status.HTTP_201_CREATED,
        )


# ------------------------------------------------------------------------------------- helpers


def _sale(number: int) -> Sale:
    """The sale a route names; an unknown number is the API's 404, not a 500 (README §6)."""
    try:
        return services.get_sale(number)
    except Sale.DoesNotExist:
        raise Http404 from None


def _payload(request) -> dict[str, Any]:
    """The request body as a plain mapping; the service refuses unknown keys itself."""
    data = request.data
    if hasattr(data, "dict"):
        data = data.dict()
    return dict(data)


def _idempotency_key(request) -> str | None:
    """The state-changing submission's key, if the client sent one (README §6)."""
    return request.headers.get("Idempotency-Key")
