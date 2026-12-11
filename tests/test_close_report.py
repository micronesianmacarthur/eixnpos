"""The close report PDF, proved against spec §7's PDF row (§5 of close.md).

Every test here holds one acceptance note of this card: the bytes are a PDF and the document
names its session; the report prints the record's figures — takings, walk, denominations and
the reason — and keeps printing them after a live sale or the denomination set has moved; a
renderer that fails answers the documented `500 pdf_render_failed` and never an empty buffer;
and rendering leaves no file behind under `MEDIA_ROOT` or the system temp directory.

The "no live sales" tests are two different proofs on purpose: one changes the live data and
requires the figures to stay identical, the other replaces the two sales aggregate functions
with failures and requires rendering to succeed without them.
"""

import base64
import itertools
import re
import tempfile
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model

from eixnpos.apps.app_settings.models import StoreSettings
from eixnpos.apps.close import errors, services
from eixnpos.apps.close.models import CloseRecord, Denomination
from eixnpos.apps.sales import services as sales_services
from eixnpos.apps.sales.models import (
    Sale,
    SaleState,
    TenderLine,
    TenderMethod,
    TradingSession,
)
from eixnpos.core.errors import BusinessRule

pytestmark = pytest.mark.django_db

User = get_user_model()

_seq = itertools.count(1000)

#: 1 x $100 + 2 x $20 + 1 x $10 = 150.00, the fixture's expected cash.
BALANCED_COUNT = {"$100": 1, "$20": 2, "$10": 1}

#: 145.00 against the same expected cash: 5.00 SHORT.
SHORT_COUNT = {"$100": 1, "$20": 2, "$5": 1}

#: A valid 1x1 PNG, enough for WeasyPrint to embed a logo.
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def next_id() -> int:
    return next(_seq)


def make_actor(role: str = "CASHIER") -> User:
    username = f"reporter{next_id()}"
    return User.objects.create(
        username=username,
        display_name=username.upper(),
        pin_hash=f"hash-{username}",
        pin_fingerprint=f"fingerprint-{username}",
        role=role,
    )


def make_session(
    number: int = 12,
    opening_float: str = "100.00",
    *,
    opened_at: datetime | None = None,
) -> TradingSession:
    return TradingSession.objects.create(
        number=number,
        opened_by=make_actor(),
        opening_float=Decimal(opening_float),
        opened_at=opened_at or datetime(2026, 12, 11, 1, 30, tzinfo=UTC),
    )


def dto(session: TradingSession):
    return sales_services.session_dto(session)


def denomination(label: str) -> Denomination:
    return Denomination.objects.get(label=label)


def counting(quantities: dict[str, int]) -> dict[int, int]:
    return {denomination(label).pk: qty for label, qty in quantities.items()}


def add_sale(
    session: TradingSession, method: str, amount: str, *, number: int | None = None
) -> Sale:
    value = Decimal(amount)
    sale = Sale.objects.create(
        number=number or next_id(),
        session=session,
        cashier=make_actor(),
        state=SaleState.COMPLETED,
        subtotal=value,
        discount_total=Decimal("0.00"),
        tax_total=Decimal("0.00"),
        total=value,
    )
    TenderLine.objects.create(
        sale=sale,
        method=method,
        amount=value,
        cashier=sale.cashier,
        change_due=Decimal("0.00") if method == TenderMethod.CASH else None,
    )
    return sale


def closed_record(
    *,
    counted: dict[str, int] | None = None,
    keep: str = "100.00",
    reason: str | None = None,
    number: int = 12,
    opened_at: datetime | None = None,
) -> CloseRecord:
    """A posted session with cash and card takings, closed for the figures above."""
    actor = make_actor("MANAGER")
    session = make_session(number=number, opened_at=opened_at)
    add_sale(session, TenderMethod.CASH, "50.00")
    add_sale(session, TenderMethod.CARD, "25.00")

    view = dto(session)
    services.start_or_resume(view, actor)
    counted_view = services.save_count(view, actor, counting(counted or BALANCED_COUNT))
    target = counted_view.counted_total - Decimal(keep)
    removed = {line.denomination_id: line.qty for line in services.proposal_for(view, keep)}
    reached = sum(
        (Denomination.objects.get(pk=pk).value * qty for pk, qty in removed.items()),
        Decimal("0"),
    )
    assert reached == target, f"the fixture's removal must reach {target}, reached {reached}"
    services.save_removal(view, actor, Decimal(keep), removed)
    return services.commit(view, actor, reason=reason)


def without_generated_stamp(document: str) -> str:
    """The same document with the one line that legitimately moves between renders removed."""
    return re.sub(r"Generated at [^<]*", "Generated at <fixed>", document)


# ----------------------------------------------------------------------------------- the bytes


def test_the_report_is_a_pdf_naming_the_session():
    record = closed_record()

    pdf = services.report.render(record)

    assert pdf.startswith(b"%PDF")
    document = services.report.html(record)
    assert "S-000012" in document


def test_the_report_prints_the_record_not_a_fresh_query(monkeypatch):
    record = closed_record()

    def refused(*args, **kwargs):
        raise AssertionError("the report must not read a live sales aggregate")

    monkeypatch.setattr("eixnpos.apps.sales.reporting.session_totals", refused)
    monkeypatch.setattr("eixnpos.apps.sales.reporting.cash_flow_in_session", refused)

    assert services.report.render(record).startswith(b"%PDF")


def test_a_sale_added_after_the_close_changes_no_figure():
    record = closed_record()
    before = without_generated_stamp(services.report.html(record))

    add_sale(TradingSession.objects.get(pk=record.session_id), TenderMethod.CASH, "999.00")

    assert without_generated_stamp(services.report.html(record)) == before


# -------------------------------------------------------------------------------- the contents


def test_the_report_carries_takings_the_cash_walk_and_the_denominations():
    record = closed_record()

    document = services.report.html(record)

    assert "Takings by method" in document
    for method in ("Cash", "Card", "Cheque", "On account"):
        assert method in document
    rows = {row["method"]: row for row in record.takings}
    assert rows["CASH"] == {
        "method": "CASH",
        "tendered": "50.00",
        "refunded": "0.00",
        "net": "50.00",
        "count": 1,
    }
    assert rows["CARD"]["net"] == "25.00"
    assert rows["ON_ACCOUNT"]["tendered"] == "0.00"

    # The cash walk, in money: 100 float + 50 cash tendered = 150 expected, 150 counted.
    assert "Opening float" in document
    assert "Expected cash" in document
    assert "Counted cash" in document
    assert "$100.00" in document
    assert "$150.00" in document
    assert "BALANCED" in document

    # The denomination table: counted, removed and kept, with the amounts.
    assert "$100" in document
    assert "$20" in document
    assert "$10" in document
    assert "Kept" in document
    # 2 x $20 removed and 1 x $10 removed, so $50.00 left the drawer.
    assert "$50.00" in document


def test_the_report_prints_the_reason_of_a_discrepancy():
    record = closed_record(counted=SHORT_COUNT, reason="Drawer was short at handover.")

    document = services.report.html(record)

    assert record.direction == "SHORT"
    assert record.difference == Decimal("-5.00")
    assert "SHORT" in document
    assert "$5.00" in document
    assert "Drawer was short at handover." in document


def test_a_balanced_report_has_no_reason_line():
    record = closed_record()

    document = services.report.html(record)

    assert "Reason for the difference" not in document


def test_the_times_are_printed_in_the_shop_timezone():
    record = closed_record()

    document = services.report.html(record)

    # The fixture opened at 01:30 UTC; the seeded shop zone is Pacific/Pohnpei (UTC+11).
    assert "2026-12-11 12:30" in document
    assert "Pacific/Pohnpei" in document


def test_the_business_name_and_logo_come_from_app_settings(tmp_path, settings):
    media = tmp_path / "media"
    (media / "logos").mkdir(parents=True)
    (media / "logos" / "logo.png").write_bytes(PNG)
    settings.MEDIA_ROOT = media
    store = StoreSettings.objects.get(pk=1)
    store.business_name = "CORNER SHOP"
    store.logo.name = "logos/logo.png"
    store.save(update_fields=["business_name", "logo"])
    record = closed_record()

    document = services.report.html(record)

    assert "CORNER SHOP" in document
    assert "data:image/png;base64," in document
    assert services.report.render(record).startswith(b"%PDF")


def test_the_report_prints_the_stored_denomination_snapshots():
    record = closed_record()

    Denomination.objects.filter(label="$20").update(label="CHANGED", value=Decimal("999.00"))

    document = services.report.html(record)
    assert "$20" in document
    assert "CHANGED" not in document
    # 999.00 never multiplies the stored quantity: the report prints the snapshot's amounts.
    assert "$999.00" not in document


# ------------------------------------------------------------------------------ the boundaries


def test_rendering_writes_no_file(tmp_path, settings, monkeypatch):
    media = tmp_path / "media"
    scratch = tmp_path / "scratch"
    media.mkdir()
    scratch.mkdir()
    settings.MEDIA_ROOT = media
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    record = closed_record()

    services.report.render(record)

    assert list(media.rglob("*")) == []
    assert list(scratch.iterdir()) == []


def test_a_failing_renderer_is_the_documented_500(caplog):
    record = closed_record()

    class BrokenHTML:
        def __init__(self, **kwargs):
            pass

        def write_pdf(self):
            raise RuntimeError("pango was not found")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("weasyprint.HTML", BrokenHTML)
        with pytest.raises(BusinessRule) as caught:
            services.report.render(record)

    assert caught.value.code == errors.PDF_RENDER_FAILED
    assert caught.value.status_code == 500
    assert "pango was not found" in caplog.text
    assert "pango was not found" not in caught.value.message


def test_an_empty_render_is_a_failure_not_a_blank_pdf():
    record = closed_record()

    class EmptyHTML:
        def __init__(self, **kwargs):
            pass

        def write_pdf(self):
            return b""

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("weasyprint.HTML", EmptyHTML)
        with pytest.raises(BusinessRule) as caught:
            services.report.render(record)

    assert caught.value.code == errors.PDF_RENDER_FAILED
    assert caught.value.status_code == 500
