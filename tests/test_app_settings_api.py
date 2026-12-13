"""The settings API contract (docs/spec/app-settings.md §5; PRD §4, §9).

Every row of the PRD's tab/role matrix is exercised through the real URL stack, middleware and
`eixnpos.core.auth.require_role`: a cashier's direct URL is a 403 on every route, a manager
writes Business, Defaults, Interface and Security but only reads Localisation, Tax and Audit,
and an admin writes everything. The tab payloads are refused by the service — reasons, the
2dp money/percentage rule and the version token are all asserted here at the wire, because
that is where the SPA branches on them.

Money and percentages are asserted to be **strings** (`"30.00"`), never JSON numbers: the
convention is emission, and a float that survives into a response is a defect the screen
cannot see (spec/README §3).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from itertools import count

import pytest
from django.contrib.auth.hashers import make_password
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from eixnpos.apps.app_settings import errors
from eixnpos.apps.app_settings.models import (
    AppSettingsAuditEntry,
    ShortcutAction,
    ShortcutBinding,
    StoreSettings,
    TaxCategory,
)
from eixnpos.apps.close.models import CloseRecord, CloseRecordLine, Denomination, Direction
from eixnpos.apps.sales.models import TradingSession
from eixnpos.apps.users.models import Role, User
from eixnpos.core.events import session_posted

pytestmark = pytest.mark.django_db

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64
SVG = b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>"

USER_SEQUENCE = count(1)
BUSINESS = AppSettingsAuditEntry.Tab.BUSINESS
LOCALISATION = AppSettingsAuditEntry.Tab.LOCALISATION
TAX = AppSettingsAuditEntry.Tab.TAX
DEFAULTS = AppSettingsAuditEntry.Tab.DEFAULTS
INTERFACE = AppSettingsAuditEntry.Tab.INTERFACE
SECURITY = AppSettingsAuditEntry.Tab.SECURITY
DENOMINATIONS = AppSettingsAuditEntry.Tab.DENOMINATIONS

CASHIER = (Role.CASHIER.value,)
MANAGER = (Role.MANAGER.value,)
ADMIN = (Role.ADMIN.value,)
SETTINGS = (Role.MANAGER.value, Role.ADMIN.value)


@pytest.fixture(autouse=True)
def media_root(settings, tmp_path):
    """Every test writes logos into its own directory, never the checkout's `media/`."""
    settings.MEDIA_ROOT = tmp_path
    return tmp_path


def make_user(role: str) -> User:
    number = next(USER_SEQUENCE)
    return User.objects.create(
        username=f"settings{number}",
        display_name=f"SETTINGS {number}",
        role=role,
        password=make_password("correct horse"),
        pin_hash=make_password("1234"),
        is_staff=role == Role.ADMIN,
        is_superuser=role == Role.ADMIN,
    )


def signed_in(user: User) -> APIClient:
    api = APIClient()
    api.force_login(user)
    return api


def call(api: APIClient, method: str, path: str, data=None, *, fmt: str = "json", key: str = ""):
    """One request with the submission key a state-changing verb carries (README §6).

    `APIClient.generic` has no `format` argument — it defaults the content type to
    `application/octet-stream`, which DRF refuses — so each verb's own helper is used.
    """
    kwargs = {"HTTP_IDEMPOTENCY_KEY": key} if key else {}
    handler = getattr(api, method.lower())
    if data is None:
        return handler(path, **kwargs)
    return handler(path, data, format=fmt, **kwargs)


def upload(content: bytes, name: str = "logo.png") -> SimpleUploadedFile:
    return SimpleUploadedFile(name, content, content_type="image/png")


def store() -> StoreSettings:
    return StoreSettings.objects.get(pk=1)


# ------------------------------------------------------------------------------- the role matrix


@dataclass(frozen=True)
class Route:
    """One route of §5 with the roles that may write it and the success it answers."""

    method: str
    path: str | Callable[[], str]
    data: Callable[[], dict] | None
    writers: tuple[str, ...]
    ok: int
    fmt: str = "json"
    #: The roles that may read the route; Denominations is admin-only for reads too (PRD §4).
    readers: tuple[str, ...] = SETTINGS


ROUTES = [
    Route("get", "/api/settings/business", None, SETTINGS, 200),
    Route(
        "patch",
        "/api/settings/business",
        lambda: {"business_name": "MATRIX STORE"},
        SETTINGS,
        200,
    ),
    Route(
        "post",
        "/api/settings/business/logo",
        lambda: {"logo": upload(PNG)},
        SETTINGS,
        200,
        fmt="multipart",
    ),
    Route("get", "/api/settings/localisation", None, SETTINGS, 200),
    Route(
        "patch",
        "/api/settings/localisation",
        lambda: {"currency": "EUR", "reason": "The shop trades in euros now."},
        ADMIN,
        200,
    ),
    Route("get", "/api/settings/localisation/options", None, SETTINGS, 200),
    Route("get", "/api/settings/tax/categories", None, SETTINGS, 200),
    Route(
        "post",
        "/api/settings/tax/categories",
        lambda: {"name": "MATRIX", "reason": "A new rate band."},
        ADMIN,
        201,
    ),
    Route(
        "post",
        lambda: tax_path("rates"),
        lambda: {"rate": "5", "reason": "A sales tax now applies."},
        ADMIN,
        201,
    ),
    Route(
        "post",
        lambda: tax_path("archive"),
        lambda: {"reason": "No longer sold."},
        ADMIN,
        200,
    ),
    Route("get", "/api/settings/defaults", None, SETTINGS, 200),
    Route(
        "patch",
        "/api/settings/defaults",
        lambda: {"default_margin": "35", "reason": "Supplier pricing moved."},
        SETTINGS,
        200,
    ),
    Route("get", "/api/settings/interface", None, SETTINGS, 200),
    Route(
        "patch",
        "/api/settings/interface",
        lambda: {"theme_default": "DARK"},
        SETTINGS,
        200,
    ),
    Route("post", "/api/settings/interface/reset", lambda: {}, SETTINGS, 200),
    Route("get", "/api/settings/security", None, SETTINGS, 200),
    Route(
        "patch",
        "/api/settings/security",
        lambda: {"idle_timeout_minutes": 30, "reason": "Tills are unattended."},
        SETTINGS,
        200,
    ),
    Route("get", "/api/settings/audit", None, SETTINGS, 200),
    Route("get", "/api/settings/first-run", None, SETTINGS, 200),
    Route("post", "/api/settings/first-run/skip", lambda: {}, SETTINGS, 200),
    Route("get", "/api/settings/denominations", None, ADMIN, 200, readers=ADMIN),
    Route(
        "post",
        "/api/settings/denominations",
        lambda: {
            "value": "3.00",
            "label": "$3",
            "kind": "BILL",
            "reason": "The bank over-ordered $3 notes.",
        },
        ADMIN,
        201,
        readers=ADMIN,
    ),
    Route(
        "post",
        lambda: denomination_path("retire"),
        lambda: {"reason": "Withdrawn from circulation."},
        ADMIN,
        200,
        readers=ADMIN,
    ),
]

ROUTE_IDS = [
    f"{route.method}-{route.path if isinstance(route.path, str) else 'tax-id'}" for route in ROUTES
]


def resolve(route: Route) -> str:
    return route.path() if callable(route.path) else route.path


def tax_path(suffix: str) -> str:
    """The seeded STANDARD category's route for one tax action."""
    pk = TaxCategory.objects.get(name="STANDARD").pk
    return f"/api/settings/tax/categories/{pk}/{suffix}"


def denomination_path(suffix: str) -> str:
    """The seeded $100 bill's route for one denomination action."""
    pk = Denomination.objects.get(value=Decimal("100.00"), kind="BILL").pk
    return f"/api/settings/denominations/{pk}/{suffix}"


@pytest.mark.parametrize("role", [Role.CASHIER.value, Role.MANAGER.value, Role.ADMIN.value])
@pytest.mark.parametrize("route", ROUTES, ids=ROUTE_IDS)
def test_the_tab_role_matrix(route: Route, role: str):
    """PRD §4: cashier 403 everywhere; manager read-only on Localisation/Tax/Audit; admin all."""
    api = signed_in(make_user(role))
    data = route.data() if route.data is not None else None
    response = call(
        api,
        route.method,
        resolve(route),
        data,
        fmt=route.fmt,
        key=f"matrix-{role}-{route.method}-{resolve(route)}",
    )

    if role == Role.CASHIER.value:
        expected = 403
    elif route.method in {"post", "patch"} and role not in route.writers:
        expected = 403
    elif route.method == "get" and role not in route.readers:
        expected = 403
    else:
        expected = route.ok

    assert response.status_code == expected, response.content
    if expected == 403:
        assert response.json()["error"]["code"] == "permission_denied"


# -------------------------------------------------------------------------------------- business


def test_get_business_reports_identity_logo_and_version():
    api = signed_in(make_user(Role.MANAGER.value))

    body = call(api, "get", "/api/settings/business").json()

    assert body["business_name"] == "MY STORE"
    assert body["phone"] == "—"
    assert body["email"] is None
    assert body["website"] is None
    assert body["logo_url"] is None
    assert body["version"] == store().version


def test_business_patch_is_audited_and_refuses_another_tabs_field():
    api = signed_in(make_user(Role.ADMIN.value))

    response = call(
        api,
        "patch",
        "/api/settings/business",
        {"business_name": "Acme Store", "email": "shop@example.com"},
    )

    assert response.status_code == 200, response.content
    assert store().business_name == "Acme Store"
    rows = AppSettingsAuditEntry.objects.filter(tab=BUSINESS, action="updated")
    assert {(row.field, row.new_value) for row in rows} == {
        ("business_name", "Acme Store"),
        ("email", "shop@example.com"),
    }

    refused = call(api, "patch", "/api/settings/business", {"timezone": "UTC"})
    assert refused.status_code == 400
    assert refused.json()["error"]["fields"] == {"timezone": "timezone is not a field of this tab."}


def test_business_validation_answers_the_envelope_field_error():
    api = signed_in(make_user(Role.ADMIN.value))

    response = call(api, "patch", "/api/settings/business", {"email": "not-an-email"})

    assert response.status_code == 400
    error = response.json()["error"]
    assert error["code"] == "validation_error"
    assert error["fields"] == {"email": "Enter a valid email address."}


def test_a_stale_version_is_a_409_through_the_route():
    api = signed_in(make_user(Role.MANAGER.value))
    body = call(api, "get", "/api/settings/business").json()

    response = call(
        api,
        "patch",
        "/api/settings/business",
        {"business_name": "Acme", "version": body["version"] + 1},
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == errors.VERSION_CONFLICT
    assert store().business_name == "MY STORE"


def test_a_logo_is_stored_served_publicly_and_replaced_atomically(
    django_capture_on_commit_callbacks,
):
    """PRD §1: a PNG is accepted, the sign-in card can fetch it without a session, SVG is not."""
    api = signed_in(make_user(Role.MANAGER.value))

    response = call(
        api, "post", "/api/settings/business/logo", {"logo": upload(PNG)}, fmt="multipart"
    )

    assert response.status_code == 200, response.content
    assert response.json()["logo_url"] == "/media/logos/logo.png"

    # No session: the sign-in card renders the logo before anyone signs in.
    served = APIClient().get("/media/logos/logo.png")
    assert served.status_code == 200
    assert b"".join(served.streaming_content) == PNG
    assert served["Content-Type"] == "image/png"

    rejected = call(
        api,
        "post",
        "/api/settings/business/logo",
        {"logo": upload(SVG, "logo.png")},
        fmt="multipart",
    )
    assert rejected.status_code == 400
    assert rejected.json()["error"]["fields"] == {"logo": "Upload a PNG, JPEG or WebP image."}

    with django_capture_on_commit_callbacks(execute=True):
        replaced = call(
            api,
            "post",
            "/api/settings/business/logo",
            {"logo": upload(JPEG, "logo.jpg")},
            fmt="multipart",
        )
    assert replaced.json()["logo_url"] == "/media/logos/logo.jpg"
    assert APIClient().get("/media/logos/logo.png").status_code == 404


def test_an_unknown_logo_filename_is_a_404_not_a_path_traversal():
    response = APIClient().get("/media/logos/../secret.txt")

    assert response.status_code == 404


def test_the_logo_can_be_removed_leaving_the_business_name_alone(
    django_capture_on_commit_callbacks,
):
    """PRD §1: the logo is optional, and "absent" renders the business name alone.

    Removal clears `logo_url`, keeps every other Business field, deletes the file and writes one
    audit row for the field that changed; removing when there is no logo is a no-op.
    """
    api = signed_in(make_user(Role.MANAGER.value))
    call(api, "post", "/api/settings/business/logo", {"logo": upload(PNG)}, fmt="multipart")

    with django_capture_on_commit_callbacks(execute=True):
        removed = call(api, "delete", "/api/settings/business/logo")

    assert removed.status_code == 200, removed.content
    assert removed.json()["logo_url"] is None
    assert removed.json()["business_name"] == "MY STORE"
    assert APIClient().get("/media/logos/logo.png").status_code == 404
    row = (
        AppSettingsAuditEntry.objects.filter(tab=BUSINESS, field="logo", new_value__isnull=True)
        .order_by("-pk")
        .get()
    )
    assert row.old_value

    version = removed.json()["version"]
    again = call(api, "delete", "/api/settings/business/logo")
    assert again.status_code == 200
    assert again.json()["version"] == version, "removing nothing changes nothing"


def test_the_denomination_set_is_the_close_seed_in_sheet_order():
    """PRD §7 and spec §5: the editor reads the set the count sheet draws, admin only.

    The matrix test proves the manager's 403; this proves the payload — thirteen rows, coins
    before bills, money as a string, and the retired rows still listed once one is deactivated.
    """
    admin = signed_in(make_user(Role.ADMIN.value))

    body = call(admin, "get", "/api/settings/denominations").json()

    assert len(body) == 13
    assert [row["label"] for row in body[:6]] == ["1¢", "5¢", "10¢", "25¢", "50¢", "$1 coin"]
    assert body[6]["kind"] == "BILL"
    assert all(isinstance(row["value"], str) and "." in row["value"] for row in body)
    assert all(row["is_active"] for row in body)

    retired = Denomination.objects.get(label="$2")
    retired.is_active = False
    retired.save(update_fields=["is_active"])

    body = call(admin, "get", "/api/settings/denominations").json()
    assert body[-1]["label"] == "$2", "a retired row stays listed so history resolves"
    assert body[-1]["is_active"] is False


def test_a_new_denomination_is_appended_after_its_kind_and_audited():
    """PRD §7: add a row, give it a display order and one DENOMINATIONS history entry."""
    actor = make_user(Role.ADMIN.value)
    admin = signed_in(actor)
    before = call(admin, "get", "/api/settings/denominations").json()
    last_bill = max(row["display_order"] for row in before if row["kind"] == "BILL")

    created = call(
        admin,
        "post",
        "/api/settings/denominations",
        {
            "value": "3",
            "label": "$3",
            "kind": "BILL",
            "reason": "The bank over-ordered $3 notes.",
        },
        key="denomination-create-bill",
    )

    assert created.status_code == 201, created.content
    body = created.json()
    assert body["value"] == "3.00", "money leaves as a 2dp string, never a float"
    assert body["kind"] == "BILL"
    assert body["display_order"] == last_bill + 1, "after the last of its kind"
    assert body["is_active"] is True

    assert call(admin, "get", "/api/settings/denominations").json()[-1]["label"] == "$3"

    rows = AppSettingsAuditEntry.objects.filter(tab=DENOMINATIONS)
    assert rows.count() == 1, "one history row per add"
    entry = rows.get()
    assert entry.action == "created"
    assert entry.field == "denomination"
    assert entry.old_value is None
    assert entry.new_value == "$3 (BILL 3.00)"
    assert entry.reason == "The bank over-ordered $3 notes."
    assert entry.actor == actor


def test_a_new_coin_sits_with_the_coins_not_after_the_notes():
    """The seed's 60/110 gap: a coin added later keeps its place in the sheet order (PRD §7)."""
    admin = signed_in(make_user(Role.ADMIN.value))

    created = call(
        admin,
        "post",
        "/api/settings/denominations",
        {"value": "2", "label": "$2 coin", "kind": "COIN", "reason": "The mint issued one."},
        key="denomination-create-coin",
    )
    assert created.status_code == 201, created.content
    assert created.json()["display_order"] == 61

    listed = call(admin, "get", "/api/settings/denominations").json()
    assert [row["label"] for row in listed].index("$2 coin") < [
        row["label"] for row in listed
    ].index("$1")


def test_retiring_a_denomination_deactivates_it_and_audits_the_reason():
    """PRD §7: retire rather than delete, with a reason and one history row."""
    admin = signed_in(make_user(Role.ADMIN.value))
    row = next(
        row
        for row in call(admin, "get", "/api/settings/denominations").json()
        if row["label"] == "$2"
    )

    retired = call(
        admin,
        "post",
        f"/api/settings/denominations/{row['id']}/retire",
        {"reason": "The bank stopped issuing $2 notes."},
        key="denomination-retire-1",
    )

    assert retired.status_code == 200, retired.content
    assert retired.json()["is_active"] is False
    assert retired.json()["label"] == "$2"
    assert Denomination.objects.filter(pk=row["id"]).exists(), "retired, never deleted"

    listed = call(admin, "get", "/api/settings/denominations").json()
    assert listed[-1]["id"] == row["id"]
    assert listed[-1]["is_active"] is False

    entry = AppSettingsAuditEntry.objects.get(tab=DENOMINATIONS)
    assert entry.action == "retired"
    assert entry.old_value == "$2 (BILL 2.00)"
    assert entry.new_value is None
    assert entry.reason == "The bank stopped issuing $2 notes."

    again = call(admin, "post", f"/api/settings/denominations/{row['id']}/retire", {"reason": "x"})
    assert again.status_code == 200, "already retired is the state the caller asked for"
    assert again.json()["is_active"] is False
    assert AppSettingsAuditEntry.objects.filter(tab=DENOMINATIONS).count() == 1, "nothing changed"


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("-1", "The value must be greater than zero."),
        ("0", "The value must be greater than zero."),
        ("0.005", "Enter an amount with at most two decimal places."),
        ("1.005", "Enter an amount with at most two decimal places."),
    ],
)
def test_a_denomination_value_must_be_positive_money_at_two_decimals(value, message):
    admin = signed_in(make_user(Role.ADMIN.value))

    refused = call(
        admin,
        "post",
        "/api/settings/denominations",
        {"value": value, "label": "$9", "kind": "BILL", "reason": "A new note."},
    )

    assert refused.status_code == 400
    assert refused.json()["error"]["fields"] == {"value": message}
    assert Denomination.objects.count() == 13
    assert not AppSettingsAuditEntry.objects.filter(tab=DENOMINATIONS).exists()


def test_a_duplicate_value_and_kind_is_refused_even_after_retirement():
    """The pair is the table's identity: a $1 bill already exists next to the $1 coin (PRD §7)."""
    admin = signed_in(make_user(Role.ADMIN.value))
    bill = Denomination.objects.get(value=Decimal("1.00"), kind="BILL")
    call(
        admin,
        "post",
        f"/api/settings/denominations/{bill.pk}/retire",
        {"reason": "Withdrawn."},
        key="denomination-retire-dup",
    )

    refused = call(
        admin,
        "post",
        "/api/settings/denominations",
        {"value": "1.00", "label": "$1 (new)", "kind": "BILL", "reason": "Reissuing it."},
    )

    assert refused.status_code == 400
    assert refused.json()["error"]["fields"] == {
        "value": "A denomination with this value and kind already exists."
    }
    assert Denomination.objects.filter(value=Decimal("1.00"), kind="BILL").count() == 1


def test_every_denomination_write_requires_a_reason():
    admin = signed_in(make_user(Role.ADMIN.value))
    row = next(
        row
        for row in call(admin, "get", "/api/settings/denominations").json()
        if row["label"] == "$2"
    )

    for data in ({}, {"reason": "   "}):
        created = call(
            admin,
            "post",
            "/api/settings/denominations",
            {"value": "3", "label": "$3", "kind": "BILL", **data},
        )
        expected = {"reason": "A reason is required for this change."}
        assert created.status_code == 400
        assert created.json()["error"]["fields"] == expected

        retired = call(
            admin,
            "post",
            f"/api/settings/denominations/{row['id']}/retire",
            data,
        )
        assert retired.status_code == 400
        assert retired.json()["error"]["fields"] == expected

    assert Denomination.objects.count() == 13
    assert Denomination.objects.filter(pk=row["id"], is_active=True).exists()
    assert not AppSettingsAuditEntry.objects.filter(tab=DENOMINATIONS).exists()


def test_retiring_an_unknown_denomination_is_a_404():
    admin = signed_in(make_user(Role.ADMIN.value))

    missing = call(
        admin,
        "post",
        "/api/settings/denominations/999999/retire",
        {"reason": "Gone."},
    )

    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "not_found"


def test_a_retired_denomination_still_resolves_on_an_old_close_record():
    """PRD criterion 15: deactivating never invalidates a close that counted the row."""
    admin = signed_in(make_user(Role.ADMIN.value))
    denomination = Denomination.objects.get(value=Decimal("2.00"), kind="BILL")
    record, line = posted_close_record(counting=denomination)

    retired = call(
        admin,
        "post",
        f"/api/settings/denominations/{denomination.pk}/retire",
        {"reason": "The bank stopped issuing $2 notes."},
    )
    assert retired.status_code == 200, retired.content

    line = CloseRecordLine.objects.get(pk=line.pk)
    assert (line.label, line.value, line.counted_qty) == ("$2", Decimal("2.00"), 3)
    assert record.lines.count() == 1

    from eixnpos.apps.close.services import ledger

    offered = {row.id for row in ledger.sheet()}
    assert denomination.pk not in offered, "a new count stops offering it"


def posted_close_record(counting: Denomination) -> tuple[CloseRecord, CloseRecordLine]:
    """One posted close whose single line counted `counting` — written before retirement."""
    actor = make_user(Role.CASHIER.value)
    session = TradingSession.objects.create(
        number=TradingSession.objects.count() + 1,
        opened_by=actor,
        opening_float=Decimal("200.00"),
    )
    record = CloseRecord.objects.create(
        session=session,
        opened_at=session.opened_at,
        opened_by=actor,
        closed_by=actor,
        closed_at=datetime(2026, 12, 6, 2, 0, tzinfo=UTC),
        opening_float=Decimal("200.00"),
        counted_total=Decimal("6.00"),
        kept_float=Decimal("2.00"),
        cash_tendered=Decimal("0.00"),
        cash_refunded=Decimal("0.00"),
        payments_received=Decimal("0.00"),
        expected_cash=Decimal("200.00"),
        difference=Decimal("-194.00"),
        direction=Direction.SHORT,
        reason="The drawer was short.",
        recounts=0,
        denomination_set_version=1,
    )
    line = CloseRecordLine.objects.create(
        record=record,
        kind=counting.kind,
        label=counting.label,
        value=counting.value,
        counted_qty=3,
        removed_qty=2,
        kept_qty=1,
    )
    return record, line


# ---------------------------------------------------------------------------------- localisation


def test_localisation_options_are_the_server_lists():
    api = signed_in(make_user(Role.MANAGER.value))

    body = call(api, "get", "/api/settings/localisation/options").json()

    zone_ids = {zone["id"] for zone in body["timezones"]}
    assert "Pacific/Pohnpei" in zone_ids
    assert "Pacific/Ponape" not in zone_ids
    currency_codes = {currency["code"] for currency in body["currencies"]}
    assert {"USD", "EUR"} <= currency_codes


def test_localisation_patch_needs_a_reason_while_unfrozen():
    api = signed_in(make_user(Role.ADMIN.value))

    refused = call(api, "patch", "/api/settings/localisation", {"timezone": "America/New_York"})
    assert refused.status_code == 400
    assert refused.json()["error"]["fields"] == {"reason": "A reason is required for this change."}

    accepted = call(
        api,
        "patch",
        "/api/settings/localisation",
        {"timezone": "America/New_York", "reason": "The shop moved."},
    )
    assert accepted.status_code == 200, accepted.content
    assert call(api, "get", "/api/settings/localisation").json()["timezone"] == "America/New_York"


class StubSession:
    """The live session shape close emits; this app reads attributes, never a dict (core.md §4)."""

    pk = 1
    number = "S-000001"
    posted_at = datetime(2026, 12, 6, 2, 0, tzinfo=UTC)
    closed_at = None

    def __init__(self, posted_by: User) -> None:
        self.posted_by = posted_by
        self.opened_by = posted_by


def test_the_freeze_is_a_409_through_the_route_and_names_the_session():
    """§7 Freeze: PATCH succeeds before the first post, 409 after, and the tab reports it."""
    actor = make_user(Role.ADMIN.value)
    session = StubSession(actor)
    session_posted.send(sender=session, session=session)
    api = signed_in(actor)

    response = call(
        api,
        "patch",
        "/api/settings/localisation",
        {"timezone": "UTC", "reason": "The shop moved."},
        key="frozen-patch",
    )

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == errors.LOCALISATION_FROZEN
    assert "S-000001 closed 2026-12-06" in error["message"]
    assert store().timezone == "Pacific/Pohnpei"

    body = call(api, "get", "/api/settings/localisation").json()
    assert body["frozen"] is True
    assert body["frozen_reference"] == "S-000001 closed 2026-12-06"
    assert body["frozen_at"].endswith("+11:00")


# ------------------------------------------------------------------------------------------- tax


def test_tax_categories_report_the_rate_in_force_as_a_two_dp_string():
    api = signed_in(make_user(Role.MANAGER.value))

    body = call(api, "get", "/api/settings/tax/categories").json()

    assert body["count"] == 2
    standard = next(row for row in body["results"] if row["name"] == "STANDARD")
    assert standard["current_rate"] == "0.00"
    assert standard["is_archived"] is False
    assert "active_product_count" not in standard, "the count is the screen's inventory read"
    assert standard["rates"][0]["rate"] == "0.00"


def test_a_new_category_starts_without_a_rate_and_accepts_the_first_version():
    api = signed_in(make_user(Role.ADMIN.value))

    created = call(
        api,
        "post",
        "/api/settings/tax/categories",
        {"name": "  wholesale  ", "reason": "A new rate band."},
        key="tax-cat-1",
    )
    assert created.status_code == 201, created.content
    category = created.json()
    assert category["name"] == "WHOLESALE"
    assert category["current_rate"] is None

    added = call(
        api,
        "post",
        f"/api/settings/tax/categories/{category['id']}/rates",
        {"rate": "12", "reason": "Wholesale rate applies."},
        key="tax-rate-1",
    )
    assert added.status_code == 201, added.content
    assert added.json()["rate"] == "12.00"

    listed = call(api, "get", "/api/settings/tax/categories").json()
    wholesale = next(row for row in listed["results"] if row["name"] == "WHOLESALE")
    assert wholesale["current_rate"] == "12.00"

    second = call(
        api,
        "post",
        f"/api/settings/tax/categories/{category['id']}/rates",
        {"rate": "15", "reason": "Changed my mind."},
    )
    assert second.status_code == 409
    assert second.json()["error"]["code"] == errors.TAX_RATE_EFFECTIVE_TODAY


def test_archiving_answers_the_warning_count_and_keeps_the_band_readable():
    api = signed_in(make_user(Role.ADMIN.value))
    category = TaxCategory.objects.get(name="STANDARD")

    response = call(
        api,
        "post",
        f"/api/settings/tax/categories/{category.pk}/archive",
        {"reason": "No longer sold."},
        key="tax-archive-1",
    )

    assert response.status_code == 200, response.content
    body = response.json()
    assert body["is_archived"] is True
    assert "active_product_count" not in body
    assert body["current_rate"] == "0.00", "an archived band still resolves old rates"


def test_tax_archive_requires_a_reason_and_an_unknown_category_is_a_404():
    api = signed_in(make_user(Role.ADMIN.value))
    category = TaxCategory.objects.get(name="STANDARD")

    refused = call(
        api,
        "post",
        f"/api/settings/tax/categories/{category.pk}/archive",
        {"reason": ""},
    )
    assert refused.status_code == 400
    assert refused.json()["error"]["fields"] == {"reason": "A reason is required for this change."}

    missing = call(
        api,
        "post",
        "/api/settings/tax/categories/999999/archive",
        {"reason": "Gone."},
    )
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "not_found"


# -------------------------------------------------------------------------------------- defaults


def test_money_and_percentages_leave_the_api_as_strings_never_floats():
    api = signed_in(make_user(Role.MANAGER.value))

    body = call(api, "get", "/api/settings/defaults").json()

    assert body["default_margin"] == "30.00"
    assert body["default_credit_limit"] == "100.00"
    assert isinstance(body["default_margin"], str)
    assert isinstance(body["default_credit_limit"], str)

    changed = call(
        api,
        "patch",
        "/api/settings/defaults",
        {"default_margin": "35.5", "default_credit_limit": "250", "reason": "Pricing moved."},
        key="defaults-1",
    )
    assert changed.status_code == 200, changed.content
    assert changed.json()["default_margin"] == "35.50"
    assert changed.json()["default_credit_limit"] == "250.00"


def test_defaults_require_a_reason_and_refuse_a_float_or_a_zero_credit_limit():
    api = signed_in(make_user(Role.ADMIN.value))

    no_reason = call(api, "patch", "/api/settings/defaults", {"default_margin": "35"})
    assert no_reason.status_code == 400
    assert no_reason.json()["error"]["fields"]["reason"] == "A reason is required for this change."

    zero = call(
        api,
        "patch",
        "/api/settings/defaults",
        {"default_credit_limit": "0", "reason": "Free credit."},
    )
    assert zero.status_code == 400
    assert zero.json()["error"]["fields"]["default_credit_limit"] == (
        "The amount must be greater than zero."
    )

    floating = call(
        api,
        "patch",
        "/api/settings/defaults",
        {"default_margin": 35.5, "reason": "A JSON float."},
    )
    assert floating.status_code == 400
    assert "default_margin" in floating.json()["error"]["fields"]


# ------------------------------------------------------------------------------------- interface


def test_the_interface_reports_every_documented_action_with_its_effective_combo():
    api = signed_in(make_user(Role.MANAGER.value))

    body = call(api, "get", "/api/settings/interface").json()

    assert body["theme_default"] == "LIGHT"
    combos = {row["action"]: row for row in body["shortcuts"]}
    assert set(combos) == set(ShortcutAction.values)
    assert combos[ShortcutAction.FOCUS_PRODUCT_SEARCH.value] == {
        "action": "focus_product_search",
        "label": "Focus product search",
        "combo": "F1",
        "default": "F1",
        "is_default": True,
    }


def test_rebinding_a_shortcut_stores_it_and_reset_restores_the_default():
    api = signed_in(make_user(Role.MANAGER.value))

    rebound = call(
        api,
        "patch",
        "/api/settings/interface",
        {"shortcuts": {ShortcutAction.FOCUS_CART.value: "ctrl + shift + k"}},
        key="interface-1",
    )
    assert rebound.status_code == 200, rebound.content
    row = next(
        row for row in rebound.json()["shortcuts"] if row["action"] == ShortcutAction.FOCUS_CART
    )
    assert row["combo"] == "Ctrl+Shift+K"
    assert row["is_default"] is False
    assert ShortcutBinding.objects.get(action=ShortcutAction.FOCUS_CART).combo == "Ctrl+Shift+K"

    reset = call(
        api,
        "post",
        "/api/settings/interface/reset",
        {"action": ShortcutAction.FOCUS_CART.value},
        key="interface-reset-1",
    )
    assert reset.status_code == 200, reset.content
    row = next(
        row for row in reset.json()["shortcuts"] if row["action"] == ShortcutAction.FOCUS_CART
    )
    assert row["combo"] == "F3"
    assert row["is_default"] is True
    assert not ShortcutBinding.objects.exists()


def test_a_duplicate_against_an_untouched_default_is_refused_through_the_route():
    """The effective map includes code defaults, so F2 is taken before any row exists."""
    api = signed_in(make_user(Role.MANAGER.value))

    response = call(
        api,
        "patch",
        "/api/settings/interface",
        {"shortcuts": {ShortcutAction.CONFIRM.value: "F2"}},
    )

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == errors.SHORTCUT_DUPLICATE
    assert "Focus customer search" in error["message"]
    assert "Confirm" in error["message"]
    assert not ShortcutBinding.objects.exists()


def test_theme_and_shortcuts_need_no_reason_and_a_bad_theme_is_a_field_error():
    api = signed_in(make_user(Role.MANAGER.value))

    accepted = call(api, "patch", "/api/settings/interface", {"theme_default": "DARK"})
    assert accepted.status_code == 200
    assert accepted.json()["theme_default"] == "DARK"

    refused = call(api, "patch", "/api/settings/interface", {"theme_default": "SEPIA"})
    assert refused.status_code == 400
    assert refused.json()["error"]["fields"] == {"theme_default": "Choose Light or Dark."}


# -------------------------------------------------------------------------------------- security


def test_the_idle_timeout_is_integer_minutes_with_a_reason():
    api = signed_in(make_user(Role.MANAGER.value))

    accepted = call(
        api,
        "patch",
        "/api/settings/security",
        {"idle_timeout_minutes": 30, "reason": "Tills are unattended."},
        key="security-1",
    )
    assert accepted.status_code == 200, accepted.content
    assert accepted.json()["idle_timeout_minutes"] == 30

    no_reason = call(api, "patch", "/api/settings/security", {"idle_timeout_minutes": 20})
    assert no_reason.status_code == 400
    assert no_reason.json()["error"]["fields"]["reason"] == "A reason is required for this change."

    for refused in (0, -5, 121):
        response = call(
            api,
            "patch",
            "/api/settings/security",
            {"idle_timeout_minutes": refused, "reason": "Trying it."},
        )
        assert response.status_code == 400
        assert response.json()["error"]["fields"]["idle_timeout_minutes"].startswith(
            "The idle timeout must be between 1 and 120 minutes."
        )


# ----------------------------------------------------------------------------------- idempotency


def test_a_replayed_submission_returns_the_first_result_and_one_audit_row():
    api = signed_in(make_user(Role.ADMIN.value))
    payload = {"business_name": "ACME"}

    first = call(api, "patch", "/api/settings/business", payload, key="replay-1")
    second = call(api, "patch", "/api/settings/business", payload, key="replay-1")

    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()
    assert (
        AppSettingsAuditEntry.objects.filter(
            tab=BUSINESS, action="updated", field="business_name"
        ).count()
        == 1
    )

    reused = call(
        api,
        "patch",
        "/api/settings/business",
        {"business_name": "OTHER"},
        key="replay-1",
    )
    assert reused.status_code == 409
    assert reused.json()["error"]["code"] == "idempotency_key_reused"
    assert store().business_name == "ACME"


def test_a_replayed_denomination_write_returns_the_first_row_and_one_audit_row():
    """A retried add with one key inserts one row and writes one history entry (README §6)."""
    api = signed_in(make_user(Role.ADMIN.value))
    payload = {
        "value": "3.00",
        "label": "$3",
        "kind": "BILL",
        "reason": "The bank over-ordered $3 notes.",
    }

    first = call(api, "post", "/api/settings/denominations", payload, key="denom-replay")
    second = call(api, "post", "/api/settings/denominations", payload, key="denom-replay")

    assert first.status_code == second.status_code == 201
    assert first.json() == second.json()
    assert Denomination.objects.filter(value=Decimal("3.00"), kind="BILL").count() == 1
    assert AppSettingsAuditEntry.objects.filter(tab=DENOMINATIONS).count() == 1


def test_a_replayed_retirement_returns_the_first_row_and_one_audit_row():
    """Retiring twice with one key deactivates once and writes one history entry (README §6)."""
    api = signed_in(make_user(Role.ADMIN.value))
    row = Denomination.objects.get(value=Decimal("2.00"), kind="BILL")
    path = f"/api/settings/denominations/{row.pk}/retire"
    payload = {"reason": "The bank stopped issuing $2 notes."}

    first = call(api, "post", path, payload, key="denom-retire-replay")
    second = call(api, "post", path, payload, key="denom-retire-replay")

    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()
    assert Denomination.objects.get(pk=row.pk).is_active is False
    assert AppSettingsAuditEntry.objects.filter(tab=DENOMINATIONS).count() == 1


def test_a_denomination_key_reused_with_a_different_reason_is_a_conflict():
    """The reason is part of the submission's identity (README §6)."""
    api = signed_in(make_user(Role.ADMIN.value))
    payload = {"value": "3.00", "label": "$3", "kind": "BILL", "reason": "The bank ordered them."}
    call(api, "post", "/api/settings/denominations", payload, key="denom-reason")

    reused = call(
        api,
        "post",
        "/api/settings/denominations",
        {**payload, "reason": "A different explanation."},
        key="denom-reason",
    )

    assert reused.status_code == 409
    assert reused.json()["error"]["code"] == "idempotency_key_reused"
    assert Denomination.objects.filter(value=Decimal("3.00"), kind="BILL").count() == 1
    assert AppSettingsAuditEntry.objects.filter(tab=DENOMINATIONS).count() == 1


def test_a_retirement_key_reused_with_a_different_reason_is_a_conflict():
    """Same rule for the retire verb: a different reason is a different submission (README §6)."""
    api = signed_in(make_user(Role.ADMIN.value))
    row = Denomination.objects.get(value=Decimal("2.00"), kind="BILL")
    path = f"/api/settings/denominations/{row.pk}/retire"
    call(api, "post", path, {"reason": "The bank stopped issuing them."}, key="denom-retire-reason")

    reused = call(
        api,
        "post",
        path,
        {"reason": "A different explanation."},
        key="denom-retire-reason",
    )

    assert reused.status_code == 409
    assert reused.json()["error"]["code"] == "idempotency_key_reused"
    assert AppSettingsAuditEntry.objects.filter(tab=DENOMINATIONS).count() == 1


def test_the_service_and_the_route_agree_on_two_decimal_percentages():
    """A belt-and-braces check: the stored row is a Decimal and the wire value is its string."""
    api = signed_in(make_user(Role.MANAGER.value))

    call(api, "patch", "/api/settings/defaults", {"default_margin": "12.3", "reason": "Exact."})

    assert store().default_margin == Decimal("12.30")
    assert call(api, "get", "/api/settings/defaults").json()["default_margin"] == "12.30"
