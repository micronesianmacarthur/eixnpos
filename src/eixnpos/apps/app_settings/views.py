"""The settings API: one tab per route (docs/spec/app-settings.md §5; PRD §4).

Every view is thin. `require_role` is the only authority check and it runs before anything
else, so a cashier's direct URL is a 403 on every route rather than an empty screen. The tab
validation, the reason rule, the freeze check, the tax versioning and the audit trail all live
in `app_settings.services`, which is what lets a script or a test receive the same refusal as
the screen (spec §2, PRD §9).

Roles are the `users.User.role` values (ADR 0002). They are written as strings because
`require_role` compares role values and this app must not import another app's models
(spec/README §2.1):

* every route is Manager/Admin — the area is hidden from a cashier (PRD §4);
* Business, Defaults, Interface and Security are written by both;
* Localisation and Tax are written by Admin only, read by both (PRD §4);
* the audit and the first-run card are read by both, and the card is skipped by both.

`GET /localisation/options` is a read. The §5 table's `GET/PATCH` row is a typo against §4,
which defines the reference data as served rather than edited; implementing a PATCH on a
compiled fixture would invent a write path the spec does not describe.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import ClassVar

from django.conf import settings
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from eixnpos.core import pagination
from eixnpos.core.auth import require_role

from . import denominations, serializers, services
from .models import AppSettingsAuditEntry, TaxCategory

#: The two roles that may see App Settings at all (PRD §4). A cashier is refused everywhere.
SETTINGS_ROLES = ("MANAGER", "ADMIN")
#: Tax and localisation writes are admin-only; both roles read them (PRD §4).
TAX_WRITE_ROLES = ("ADMIN",)

BUSINESS = AppSettingsAuditEntry.Tab.BUSINESS
LOCALISATION = AppSettingsAuditEntry.Tab.LOCALISATION
DEFAULTS = AppSettingsAuditEntry.Tab.DEFAULTS
INTERFACE = AppSettingsAuditEntry.Tab.INTERFACE
SECURITY = AppSettingsAuditEntry.Tab.SECURITY

#: The only logo files the service writes, and the content type each is served with.
LOGO_TYPES = {
    "logo.png": "image/png",
    "logo.jpg": "image/jpeg",
    "logo.webp": "image/webp",
}


# ------------------------------------------------------------------------------ the shell read


class ShopView(APIView):
    """GET `/api/shop` — the public shell read (ADR 0032; spec §5).

    The sign-in card renders the business name and logo before a session exists, and a cashier
    on the till needs the currency; neither can call a management route, which stays
    MANAGER/ADMIN. This is the one public read — four fields of the same singleton, no version,
    no audit and no write path. DRF's default `IsAuthenticated` is cleared here so it cannot
    answer 401 before `AllowAny` runs; the session gate is opened for this path in
    `users.middleware`.
    """

    authentication_classes: ClassVar[list] = []
    permission_classes: ClassVar[list] = [AllowAny]

    def get(self, request):
        return Response(
            serializers.ShopSerializer(services.get()).data,
            headers={"Cache-Control": "no-store"},
        )


# ----------------------------------------------------------------------------------- business


class BusinessView(APIView):
    """GET/PATCH `/api/settings/business` — identity, contact and the logo (PRD §1)."""

    def get(self, request):
        require_role(request.user, *SETTINGS_ROLES)
        return Response(serializers.BusinessSerializer(services.get()).data)

    def patch(self, request):
        require_role(request.user, *SETTINGS_ROLES)
        store = _update_tab(request, BUSINESS)
        return Response(serializers.BusinessSerializer(store).data)


class LogoView(APIView):
    """POST `/api/settings/business/logo` (multipart `logo`) and DELETE to remove it.

    The file is read by `app_settings.services.set_logo`, which refuses an SVG renamed `.png`
    (spec §8 A4), a file over 5 MB, and writes atomically (PRD §1); removal clears the column and
    retires the file (`services.remove_logo`). Both answer the Business tab, so the screen never
    needs a second read to redraw the logo block.
    """

    def post(self, request):
        require_role(request.user, *SETTINGS_ROLES)
        store = services.set_logo(
            request.FILES.get("logo"),
            request.user,
            idempotency_key=_idempotency_key(request),
        )
        return Response(serializers.BusinessSerializer(store).data)

    def delete(self, request):
        require_role(request.user, *SETTINGS_ROLES)
        store = services.remove_logo(request.user, idempotency_key=_idempotency_key(request))
        return Response(serializers.BusinessSerializer(store).data)


# ------------------------------------------------------------------------------- localisation


class LocalisationView(APIView):
    """GET/PATCH `/api/settings/localisation` — timezone and currency (PRD §2).

    The 409 `localisation_frozen` comes from `services.update`, never from this view: the check
    runs again inside the transaction under the row lock, so a close that wins the race is seen
    here (spec §3).
    """

    def get(self, request):
        require_role(request.user, *SETTINGS_ROLES)
        return Response(serializers.LocalisationSerializer(services.get()).data)

    def patch(self, request):
        require_role(request.user, *TAX_WRITE_ROLES)
        store = _update_tab(request, LOCALISATION)
        return Response(serializers.LocalisationSerializer(store).data)


class LocalisationOptionsView(APIView):
    """GET `/api/settings/localisation/options` — the server's zone and currency lists (§4).

    A read of the committed fixtures: the frontend never derives these from
    `Intl.supportedValuesOf` and never parses tzdata (PRD §2.1, §2.2).
    """

    def get(self, request):
        require_role(request.user, *SETTINGS_ROLES)
        return Response(
            {
                "timezones": services.timezone_choices(),
                "currencies": services.currency_choices(),
            }
        )


# ---------------------------------------------------------------------------------------- tax


class TaxCategoryListView(APIView):
    """GET/POST `/api/settings/tax/categories` — the bands and a new one (PRD §3).

    Reads are Manager/Admin; a new category is Admin only. The category's rate is versioned,
    so creation takes the name and a reason and the first rate is a separate POST (spec §2).
    """

    def get(self, request):
        require_role(request.user, *SETTINGS_ROLES)
        page, page_size = pagination.page_params(
            request.query_params.get("page"), request.query_params.get("page_size")
        )
        return Response(
            pagination.paginate(
                TaxCategory.objects.order_by("name"),
                page=page,
                page_size=page_size,
                serialize=lambda category: serializers.TaxCategorySerializer(category).data,
            )
        )

    def post(self, request):
        require_role(request.user, *TAX_WRITE_ROLES)
        form = serializers.TaxCategoryCreateSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        category = services.create_tax_category(
            request.user,
            form.validated_data.get("name", ""),
            form.validated_data.get("reason"),
            idempotency_key=_idempotency_key(request),
        )
        return Response(
            serializers.TaxCategorySerializer(category).data,
            status=status.HTTP_201_CREATED,
        )


class TaxRateView(APIView):
    """POST `/api/settings/tax/categories/{id}/rates` — a new version effective today (PRD §3).

    Never an in-place edit and never back-dated: the service owns both rules, so the screen
    cannot send an `effective_from` at all.
    """

    def post(self, request, pk):
        require_role(request.user, *TAX_WRITE_ROLES)
        category = _category(pk)
        form = serializers.TaxRateCreateSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        rate = services.add_tax_rate(
            category,
            request.user,
            form.validated_data.get("rate"),
            form.validated_data.get("reason"),
            idempotency_key=_idempotency_key(request),
        )
        return Response(
            serializers.TaxRateSerializer(rate).data,
            status=status.HTTP_201_CREATED,
        )


class TaxArchiveView(APIView):
    """POST `/api/settings/tax/categories/{id}/archive` — `{reason}` (PRD §3).

    The response is the archived row. The warning's active-product count is not part of it:
    Inventory owns products and this app does not query its tables, so the screen renders the
    number from the product list it reads for the category (spec §2, §7).
    """

    def post(self, request, pk):
        require_role(request.user, *TAX_WRITE_ROLES)
        category = _category(pk)
        form = serializers.ReasonSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        category = services.archive_tax_category(
            category,
            request.user,
            form.validated_data.get("reason"),
            idempotency_key=_idempotency_key(request),
        )
        return Response(serializers.TaxCategorySerializer(category).data)


# ----------------------------------------------------------------------------------- defaults


class DefaultsView(APIView):
    """GET/PATCH `/api/settings/defaults` — margin and credit limit (PRD §4)."""

    def get(self, request):
        require_role(request.user, *SETTINGS_ROLES)
        return Response(serializers.DefaultsSerializer(services.get()).data)

    def patch(self, request):
        require_role(request.user, *SETTINGS_ROLES)
        store = _update_tab(request, DEFAULTS)
        return Response(serializers.DefaultsSerializer(store).data)


# ---------------------------------------------------------------------------------- interface


class InterfaceView(APIView):
    """GET/PATCH `/api/settings/interface` — theme default and the shortcut map (PRD §5)."""

    def get(self, request):
        require_role(request.user, *SETTINGS_ROLES)
        return Response(serializers.InterfaceSerializer(services.get()).data)

    def patch(self, request):
        require_role(request.user, *SETTINGS_ROLES)
        store = _update_tab(request, INTERFACE)
        return Response(serializers.InterfaceSerializer(store).data)


class InterfaceResetView(APIView):
    """POST `/api/settings/interface/reset` — `{action?}`; all actions when omitted (PRD §5).

    Reset is a delete because storage is sparse (spec §8 A5); the response is the effective
    map, so the tab can render the restored defaults without a second read.
    """

    def post(self, request):
        require_role(request.user, *SETTINGS_ROLES)
        form = serializers.InterfaceResetSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        store = services.reset_shortcuts(
            request.user,
            form.validated_data.get("action") or None,
            idempotency_key=_idempotency_key(request),
        )
        return Response(serializers.InterfaceSerializer(store).data)


# ----------------------------------------------------------------------------------- security


class SecurityView(APIView):
    """GET/PATCH `/api/settings/security` — the idle timeout (PRD §5, ADR 0012)."""

    def get(self, request):
        require_role(request.user, *SETTINGS_ROLES)
        return Response(serializers.SecuritySerializer(services.get()).data)

    def patch(self, request):
        require_role(request.user, *SETTINGS_ROLES)
        store = _update_tab(request, SECURITY)
        return Response(serializers.SecuritySerializer(store).data)


class DenominationListView(APIView):
    """GET/POST `/api/settings/denominations` — the set the close screens count (PRD §7).

    Denominations are `close`'s table and this area edits them (PRD §4 "each tab is
    independently permitted": Denominations is admin-only, read and write). Both verbs relay
    through `app_settings.denominations`, which imports `close.services` inside each function so
    this app still imports no other app's models (spec §2, coupling row). A new row needs a
    reason and answers the Business-style payload the tab redraws from, audited in
    `AppSettingsAuditEntry` under the DENOMINATIONS tab.
    """

    def get(self, request):
        require_role(request.user, "ADMIN")
        return Response(
            serializers.DenominationSerializer(denominations.denomination_set(), many=True).data
        )

    def post(self, request):
        require_role(request.user, "ADMIN")
        form = serializers.DenominationCreateSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        row = denominations.create_denomination(
            request.user,
            form.validated_data.get("value"),
            form.validated_data.get("label"),
            form.validated_data.get("kind"),
            form.validated_data.get("reason"),
            idempotency_key=_idempotency_key(request),
        )
        return Response(
            serializers.DenominationSerializer(row).data,
            status=status.HTTP_201_CREATED,
        )


class DenominationRetireView(APIView):
    """POST `/api/settings/denominations/{id}/retire` — `{reason}`; never a delete (PRD §7).

    The row is deactivated, not removed, so a historical close record keeps resolving. The path
    mirrors the tax archive action (`…/archive` with `{reason}`), which is the shape §5 already
    uses for "retire this reference row, with a reason and an audit entry".
    """

    def post(self, request, pk):
        require_role(request.user, "ADMIN")
        form = serializers.ReasonSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        row = denominations.retire_denomination(
            request.user,
            pk,
            form.validated_data.get("reason"),
            idempotency_key=_idempotency_key(request),
        )
        return Response(serializers.DenominationSerializer(row).data)


# -------------------------------------------------------------------------------------- audit


class AuditView(APIView):
    """GET `/api/settings/audit` — the settings history, newest first (PRD §9, §17).

    `tab` filters one tab; `from` and `to` are inclusive **shop-local** days, turned into the
    half-open UTC range by `services.shop_day_bounds` so a report never buckets on a UTC date
    (spec/README §4). Pagination is the shared §6 shape, clamped at 100.
    """

    def get(self, request):
        require_role(request.user, *SETTINGS_ROLES)
        entries = AppSettingsAuditEntry.objects.select_related("actor").order_by("-at", "-pk")

        tab = _tab_filter(request.query_params.get("tab"))
        if tab is not None:
            entries = entries.filter(tab=tab)
        start = _shop_day(request.query_params.get("from"), "from")
        if start is not None:
            entries = entries.filter(at__gte=start)
        end = _shop_day(request.query_params.get("to"), "to", next_day=True)
        if end is not None:
            entries = entries.filter(at__lt=end)

        page, page_size = pagination.page_params(
            request.query_params.get("page"), request.query_params.get("page_size")
        )
        return Response(
            pagination.paginate(
                entries,
                page=page,
                page_size=page_size,
                serialize=lambda entry: serializers.AuditEntrySerializer(entry).data,
            )
        )


# ----------------------------------------------------------------------------------- first run


class FirstRunView(APIView):
    """GET `/api/settings/first-run` — the Business info card and banner state (PRD §8).

    A read for a manager or admin; a cashier is refused like every other settings route. The
    card never blocks the till: this endpoint only reports whether it is due.
    """

    def get(self, request):
        require_role(request.user, *SETTINGS_ROLES)
        return Response(serializers.FirstRunSerializer(services.get()).data)


class FirstRunSkipView(APIView):
    """POST `/api/settings/first-run/skip` — dismiss the card, leaving defaults (PRD §8)."""

    def post(self, request):
        require_role(request.user, *SETTINGS_ROLES)
        store = services.skip_first_run(request.user, idempotency_key=_idempotency_key(request))
        return Response(serializers.FirstRunSerializer(store).data)


# ------------------------------------------------------------------------------------- the logo


def logo_file(request, filename: str):
    """Serve the stored business logo from `MEDIA_ROOT` (PRD §1).

    A plain Django view, not a DRF one: the sign-in card shows the logo before there is a
    session, so this path is public (the middleware's public prefixes name `/media/`) and is
    not part of the `/api/*` contract. Only the three names the service writes are reachable —
    a path is never taken from the request — and the response is uncached so a replacement
    shows up on the next page load.
    """
    content_type = LOGO_TYPES.get(filename)
    if content_type is None:
        raise Http404
    path = Path(settings.MEDIA_ROOT) / "logos" / filename
    try:
        handle = path.open("rb")
    except FileNotFoundError:
        raise Http404 from None
    # `FileResponse` owns the handle and closes it after streaming; closing it here would
    # turn every response into "read of closed file".
    response = FileResponse(handle, content_type=content_type)
    response["Cache-Control"] = "no-cache"
    return response


# ------------------------------------------------------------------------------------- helpers


def _update_tab(request, tab: str):
    """Hand one tab's payload to the service, with `reason` beside it (PRD §9).

    The payload is forwarded as sent: `services.update` refuses a field that does not belong
    to the tab, which a serializer with declared fields would silently drop. The submission
    key is the header, exactly as `users.views` forwards it (spec/README §6).
    """
    data = request.data
    if hasattr(data, "dict"):
        data = data.dict()
    payload = dict(data)
    reason = payload.pop("reason", None)
    return services.update(
        tab,
        request.user,
        payload,
        reason,
        idempotency_key=_idempotency_key(request),
    )


def _idempotency_key(request) -> str | None:
    """The state-changing submission's key, if the client sent one (spec/README §6)."""
    return request.headers.get("Idempotency-Key")


def _category(pk: int) -> TaxCategory:
    """The band a tax action names; an unknown id is the API's 404, not a 500."""
    return get_object_or_404(TaxCategory, pk=pk)


def _tab_filter(raw: str | None) -> str | None:
    """One tab name for the audit filter, or a 400 naming the parameter."""
    if raw is None or raw.strip() == "":
        return None
    tab = raw.strip().upper()
    if tab not in AppSettingsAuditEntry.Tab.values:
        raise ValidationError({"tab": ["Choose a settings tab."]})
    return tab


def _shop_day(raw: str | None, field: str, *, next_day: bool = False):
    """One `YYYY-MM-DD` history bound as a UTC instant, on the shop's calendar (README §4).

    `from` is the local midnight itself; `to` is the next local midnight, so both days are
    inclusive and the query uses `__gte`/`__lt`. A DST day stays 23 or 25 hours long because
    the range comes from `shop_day_bounds`, never from adding 24 hours.
    """
    if raw is None or raw.strip() == "":
        return None
    try:
        day = datetime.strptime(raw.strip(), "%Y-%m-%d").date()
    except ValueError:
        raise ValidationError({field: ["Enter a date as YYYY-MM-DD."]}) from None
    start, end = services.shop_day_bounds(day)
    return end if next_day else start
