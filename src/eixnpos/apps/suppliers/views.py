"""The Suppliers API: list, detail, quick-create, lookup, options and the audit trail (spec §6).

Every view is thin. `require_role` is the only authority check and it runs before anything else,
so a cashier's direct URL to a write is a 403 rather than an empty screen. Names, uniqueness,
reasons, the optimistic-locking token and the archive/restore state rules all live in
`suppliers.services`, which is what lets a script or a test receive the same refusal as the
screen (spec §2, AGENTS.md §2).

Role split (PRD "Users and permissions", spec §6):

* a cashier may `GET /api/suppliers` and `GET /api/suppliers/{id}` and nothing else — the counter
  has to answer "who supplies this, and who do I ring" while the manager is off site;
* manager and admin do everything, including lookup, quick-create, options and the audit trail.

The audit route is Manager/Admin only because cashiers do not see the trail (PRD §4.2, §5).
"""

from __future__ import annotations

from typing import Any

from django.db.models import Q
from django.http import Http404
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from eixnpos.core import pagination
from eixnpos.core.auth import require_role

from . import serializers, services
from .models import Supplier, SupplierAuditEntry

#: The roles that may read the supplier list and a supplier detail (PRD §"Users and permissions").
READ_ROLES = ("CASHIER", "MANAGER", "ADMIN")
#: Everything else — writes, quick-create, lookup, options and the audit trail.
WRITE_ROLES = ("MANAGER", "ADMIN")
#: The list filter's three values; the default is the PRD's active view (PRD §4.1).
STATUS_FILTERS = {"active", "archived", "all"}


class SupplierListView(APIView):
    """GET/POST `/api/suppliers` — the list and the New supplier form (spec §6, PRD §1.2, §4.1).

    The list is the PRD's default view: active suppliers, name A-Z, 25 per page, with search over
    name, contact person and phone and a status filter of active/archived/all. Creation returns
    the detail shape so the screen can open the record it just made.
    """

    def get(self, request):
        require_role(request.user, *READ_ROLES)
        return Response(self._page(request))

    def post(self, request):
        require_role(request.user, *WRITE_ROLES)
        supplier = services.create(
            request.user,
            _payload(request),
            idempotency_key=_idempotency_key(request),
        )
        return Response(
            serializers.SupplierDetailSerializer(supplier).data,
            status=status.HTTP_201_CREATED,
        )

    def _page(self, request) -> dict[str, Any]:
        suppliers = Supplier.objects.all()

        search = request.query_params.get("search", "").strip()
        if search:
            suppliers = suppliers.filter(
                Q(name__icontains=search)
                | Q(contact_person__icontains=search)
                | Q(phone__icontains=search)
            )

        status_filter = request.query_params.get("status", "active").strip().lower()
        if status_filter not in STATUS_FILTERS:
            raise ValidationError({"status": ["Choose active, archived or all."]})
        if status_filter != "all":
            suppliers = suppliers.filter(is_active=status_filter == "active")

        page, page_size = pagination.page_params(
            request.query_params.get("page"), request.query_params.get("page_size")
        )
        return pagination.paginate(
            suppliers.order_by("name", "pk"),
            page=page,
            page_size=page_size,
            serialize=lambda supplier: serializers.SupplierListSerializer(supplier).data,
        )


class SupplierDetailView(APIView):
    """GET/PATCH `/api/suppliers/{id}` — the detail page and its edit form (PRD §1.3, §4.2).

    PATCH carries the `version` the form loaded; a stale one is `409 version_conflict` and the
    row is unchanged (PRD §7). Detail includes inventory's product count and receiving history
    through the late import, reading `0`/`null`/`[]` until that app lands (spec §5).
    """

    def get(self, request, pk):
        require_role(request.user, *READ_ROLES)
        return Response(serializers.SupplierDetailSerializer(_target(pk)).data)

    def patch(self, request, pk):
        require_role(request.user, *WRITE_ROLES)
        payload = _payload(request)
        version = payload.pop("version", None)
        supplier = services.update(request.user, _target(pk), payload, version)
        return Response(serializers.SupplierDetailSerializer(supplier).data)


class SupplierArchiveView(APIView):
    """POST `/api/suppliers/{id}/archive` — `{reason}`; returns the affected count (spec §4).

    The count is the one the confirmation dialog warned with, and the same value is written to
    the audit row. Archiving is allowed while active products default to the supplier; it never
    touches them (PRD §1.4).
    """

    def post(self, request, pk):
        require_role(request.user, *WRITE_ROLES)
        result = services.archive(request.user, _target(pk), _reason(request))
        return Response(
            {
                "supplier": serializers.SupplierDetailSerializer(result.supplier).data,
                "active_product_count": result.active_product_count,
            }
        )


class SupplierRestoreView(APIView):
    """POST `/api/suppliers/{id}/restore` — `{reason}`; reactivates with details unchanged."""

    def post(self, request, pk):
        require_role(request.user, *WRITE_ROLES)
        supplier = services.restore(request.user, _target(pk), _reason(request))
        return Response(
            {
                "supplier": serializers.SupplierDetailSerializer(supplier).data,
                "active_product_count": services.active_product_count(supplier),
            }
        )


class SupplierLookupView(APIView):
    """GET `/api/suppliers/lookup?name=…` — the live duplicate check (spec §2, PRD §1.5).

    Exact on the normalised name, active or archived: an archived supplier still reserves its
    name, so the form can offer **Use this supplier** instead of letting a second row appear.
    """

    def get(self, request):
        require_role(request.user, *WRITE_ROLES)
        supplier = services.lookup(request.query_params.get("name"))
        if supplier is None:
            return Response({"exists": False})
        return Response(
            {
                "exists": True,
                "id": supplier.id,
                "display_name": supplier.display_name,
            }
        )


class SupplierQuickCreateView(APIView):
    """POST `/api/suppliers/quick` — name-only creation for the receive header and product form.

    `201 {supplier}` on success. A duplicate is `409 supplier_exists` carrying the existing
    supplier in `error.fields.existing`; the client's **Use this supplier** action selects it and
    the server never merges two records (spec §2, PRD §3.2).
    """

    def post(self, request):
        require_role(request.user, *WRITE_ROLES)
        payload = _payload(request)
        supplier = services.create(
            request.user,
            {"name": payload.get("name")},
            source=payload.get("source"),
            idempotency_key=_idempotency_key(request),
        )
        return Response(
            {"supplier": serializers.SupplierDetailSerializer(supplier).data},
            status=status.HTTP_201_CREATED,
        )


class SupplierOptionsView(APIView):
    """GET `/api/suppliers/options` — active suppliers for selectors (spec §6, decision P4).

    The service caches the pair list for 30 s and invalidates it on create, archive, restore and
    a rename.
    Archived suppliers never appear (PRD §1.4, §8 "Archived selection").
    """

    def get(self, request):
        require_role(request.user, *WRITE_ROLES)
        rows = [{"id": pk, "name": name} for pk, name in services.options()]
        return Response(serializers.SupplierOptionSerializer(rows, many=True).data)


class SupplierAuditView(APIView):
    """GET `/api/suppliers/{id}/audit` — the append-only trail, Manager/Admin only (PRD §5).

    One row per changed field, newest first, in the shared pagination shape. Values are text
    because history is evidence; the actor is identity only, so an archived account's rows stay
    readable.
    """

    def get(self, request, pk):
        require_role(request.user, *WRITE_ROLES)
        supplier = _target(pk)
        entries = SupplierAuditEntry.objects.filter(subject_id=supplier.id).select_related("actor")
        page, page_size = pagination.page_params(
            request.query_params.get("page"), request.query_params.get("page_size")
        )
        return Response(
            pagination.paginate(
                entries.order_by("-at", "-pk"),
                page=page,
                page_size=page_size,
                serialize=lambda entry: serializers.SupplierAuditSerializer(entry).data,
            )
        )


# ------------------------------------------------------------------------------------- helpers


def _target(pk: int):
    """The supplier a route names; an unknown id is the API's 404, not a 500 (spec/README §6)."""
    try:
        return services.get(pk)
    except Supplier.DoesNotExist:
        raise Http404 from None


def _payload(request) -> dict[str, Any]:
    """The request body as a plain mapping; the service refuses unknown keys itself."""
    data = request.data
    if hasattr(data, "dict"):
        data = data.dict()
    return dict(data)


def _reason(request) -> str | None:
    """The `{reason}` a dangerous action carries; the service owns the required check."""
    return _payload(request).get("reason")


def _idempotency_key(request) -> str | None:
    """The state-changing submission's key, if the client sent one (spec/README §6)."""
    return request.headers.get("Idempotency-Key")
