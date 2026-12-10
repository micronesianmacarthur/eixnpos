"""The Customers API: the list, the detail, the actions, the ledgers and the owner panel (spec §4).

Every view is thin. `require_role` is the only authority check and it runs before anything else,
so a cashier's direct URL to a write is a 403 rather than an empty screen. Names, the credit
profile's state machine, the owner flag, the optimistic-locking token, the payment rules and the
settlement ceiling all live in `customers.services`, which is what lets a script or a test
receive the same refusal as the screen (spec §2, AGENTS.md §2).

Role split (PRD "Users and permissions", spec §4, §6):

* a cashier **reads** the list, a detail, the payments, the activity ledger, the owner panel and
  the till's search, and **records a payment** — staff must be able to take money when no
  manager is present (PRD §4.1);
* manager and admin do everything, including create, edit, archive, restore, the owner flag and
  the **audit trail**, which a cashier never sees (PRD §6.6, acceptance #18).

`GET /api/customers/{id}/purchases` is deliberately absent: a purchase history reads the sales
tables, so it is served from the sales manager's surface at
`/api/sales-manager/customers/{id}/purchases` rather than adding a second edge between the two
apps (customers spec §4; spec/README §2.1 rule 6). The same path `/api/customers/{id}/owner`
carries the panel (GET) and the flag action (POST).
"""

from __future__ import annotations

from typing import Any

from django.http import Http404
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from eixnpos.core import pagination
from eixnpos.core.auth import require_role

from . import serializers, services, validation
from .models import Customer

#: Every active account may read the customer screens' data (PRD "Users and permissions").
READ_ROLES = ("CASHIER", "MANAGER", "ADMIN")
#: Master data, the credit profile, the owner flag and the audit trail (PRD §1.2, §3, §9).
WRITE_ROLES = ("MANAGER", "ADMIN")


class CustomerListView(APIView):
    """GET/POST `/api/customers` — the list and the New customer form (PRD §1.2, §5).

    The list is the PRD's default view: active customers, name A-Z, 25 per page, with the name
    search and the status/owner/credit filters. Creation returns the detail shape, including the
    non-blocking duplicate-name warning, so the screen can open the record it just made.
    """

    def get(self, request):
        require_role(request.user, *READ_ROLES)
        page, page_size = _page_params(request)
        rows = services.customer_page(
            search=request.query_params.get("search"),
            status=request.query_params.get("status"),
            owner=request.query_params.get("owner"),
            credit=request.query_params.get("credit"),
            sort=request.query_params.get("sort"),
            page=page,
            page_size=page_size,
        )
        return Response(_serialized_page(rows, serializers.CustomerListSerializer))

    def post(self, request):
        require_role(request.user, *WRITE_ROLES)
        customer = services.create(
            request.user,
            _payload(request),
            idempotency_key=_idempotency_key(request),
        )
        return Response(
            serializers.CustomerDetailSerializer(customer).data,
            status=status.HTTP_201_CREATED,
        )


class CustomerSearchView(APIView):
    """GET `/api/customers/search?q=` — the till's F2 modal (PRD §7, spec §4).

    Name only, active only, about twenty hits, each with the credit hint the sale screen needs.
    A blank query answers nothing rather than the whole shop.
    """

    def get(self, request):
        require_role(request.user, *READ_ROLES)
        rows = services.search(request.query_params.get("q"))
        return Response(serializers.CustomerSearchHitSerializer(rows, many=True).data)


class CustomerDetailView(APIView):
    """GET/PATCH `/api/customers/{id}` — the detail page and its edit form (PRD §6, §11).

    PATCH carries the `version` the form loaded; a stale one is `409 version_conflict` and the
    row is unchanged. An archived customer is read-only, and the service says so.
    """

    def get(self, request, pk):
        require_role(request.user, *READ_ROLES)
        return Response(serializers.CustomerDetailSerializer(_target(pk)).data)

    def patch(self, request, pk):
        require_role(request.user, *WRITE_ROLES)
        payload = _payload(request)
        version = payload.pop("version", None)
        customer = services.update(request.user, _target(pk), payload, version=version)
        return Response(serializers.CustomerDetailSerializer(customer).data)


class CustomerArchiveView(APIView):
    """POST `/api/customers/{id}/archive` — `{reason}`; blocked by a balance or the owner flag."""

    def post(self, request, pk):
        require_role(request.user, *WRITE_ROLES)
        customer = services.archive(request.user, _target(pk), _payload(request).get("reason"))
        return Response(serializers.CustomerDetailSerializer(customer).data)


class CustomerRestoreView(APIView):
    """POST `/api/customers/{id}/restore` — `{reason}`; reactivates, never restores the flag."""

    def post(self, request, pk):
        require_role(request.user, *WRITE_ROLES)
        customer = services.restore(request.user, _target(pk), _payload(request).get("reason"))
        return Response(serializers.CustomerDetailSerializer(customer).data)


class CustomerOwnerView(APIView):
    """GET `/api/customers/{id}/owner` (the panel) and POST (set or clear the flag).

    One path, two readings of the same fact (PRD §3.5): GET is the owner account panel — charge
    balance, unapplied contribution remainder, contributions and settlement history, readable by
    every role; POST is `{owner: true|false, reason?}`, manager/admin only, which sets the single
    owner (enabling the credit profile in the same transaction) or clears it once the owner is
    fully settled (PRD §3.2, §3.3).
    """

    def get(self, request, pk):
        require_role(request.user, *READ_ROLES)
        panel = services.owner_panel(_target(pk))
        return Response(serializers.OwnerPanelSerializer(panel).data)

    def post(self, request, pk):
        require_role(request.user, *WRITE_ROLES)
        payload = _payload(request)
        if "owner" not in payload:
            raise ValidationError({"owner": ["Enter true or false."]})
        flag = validation.clean_bool("owner", payload.get("owner"))
        reason = payload.get("reason")
        if flag:
            customer = services.set_owner(request.user, _target(pk), reason)
        else:
            customer = services.clear_owner(request.user, _target(pk), reason)
        return Response(serializers.CustomerDetailSerializer(customer).data)


class CustomerPaymentsView(APIView):
    """GET/POST `/api/customers/{id}/payments` — the receipt list and Pay on account (§4).

    Both roles may pay down debt (PRD §4.1); `CHEQUE` stays manager/admin-only, the same gate the
    sale screen applies, and the service enforces it again for a script. The post answers the
    immutable receipt with its `PAY-` number and the balance it left.
    """

    def get(self, request, pk):
        require_role(request.user, *READ_ROLES)
        page, page_size = _page_params(request)
        rows = services.payments_page(_target(pk), page=page, page_size=page_size)
        return Response(_serialized_page(rows, serializers.PaymentSerializer))

    def post(self, request, pk):
        require_role(request.user, *READ_ROLES)
        payload = _payload(request)
        payment = services.record_payment(
            request.user,
            _target(pk),
            payload.get("amount"),
            payload.get("method"),
            payload.get("note"),
            idempotency_key=_idempotency_key(request),
        )
        return Response(
            serializers.PaymentSerializer(payment).data,
            status=status.HTTP_201_CREATED,
        )


class CustomerActivityView(APIView):
    """GET `/api/customers/{id}/activity` — the ledger with a running balance (PRD §6.4).

    Newest first by default (the PRD's screen); `?order=asc` reads it chronologically for a
    reconciliation. Every row carries the balance stored when it was written, so history is not
    recomputed from today's numbers.
    """

    def get(self, request, pk):
        require_role(request.user, *READ_ROLES)
        page, page_size = _page_params(request)
        rows = services.activity_page(
            _target(pk),
            page=page,
            page_size=page_size,
            order=request.query_params.get("order"),
        )
        return Response(_serialized_page(rows, serializers.ActivitySerializer))


class CustomerAuditView(APIView):
    """GET `/api/customers/{id}/audit` — the append-only history, Manager/Admin only (§6.6)."""

    def get(self, request, pk):
        require_role(request.user, *WRITE_ROLES)
        page, page_size = _page_params(request)
        rows = services.audit_page(_target(pk), page=page, page_size=page_size)
        return Response(_serialized_page(rows, serializers.CustomerAuditSerializer))


# ------------------------------------------------------------------------------------- helpers


def _target(pk: int):
    """The customer a route names; an unknown id is the API's 404, not a 500 (README §6)."""
    try:
        return services.get(pk)
    except Customer.DoesNotExist:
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


def _page_params(request) -> tuple[int, int]:
    """The shared `page`/`page_size` pair, clamped and validated once for every list (README §6)."""
    return pagination.page_params(
        request.query_params.get("page"), request.query_params.get("page_size")
    )


def _serialized_page(page: dict[str, Any], serializer: type) -> dict[str, Any]:
    """Shape one service page's DTOs through a serializer, keeping the list envelope (§6)."""
    body = {key: value for key, value in page.items() if key != "results"}
    body["results"] = serializer(page["results"], many=True).data
    return body
