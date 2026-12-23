"""The close report PDF, proved against spec §7's PDF and Report contents rows (§5 of close.md).

Every test here holds one acceptance note of this card: the bytes are a PDF and the document
names its session; the report prints the record's figures — masthead, takings, costs, cash walk,
difference, reason and stamps, and never a denominations table — and keeps printing them after a
live sale or the denomination set has moved; a renderer that fails answers the documented
`500 pdf_render_failed` and never an empty buffer; and rendering leaves no file behind under
`MEDIA_ROOT` or the system temp directory.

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
from django.db import connection

from eixnpos.apps.app_settings.models import StoreSettings, TaxCategory
from eixnpos.apps.close import errors, services
from eixnpos.apps.close.models import CloseRecord, Denomination
from eixnpos.apps.inventory.models import Product
from eixnpos.apps.sales import services as sales_services
from eixnpos.apps.sales.models import (
    Sale,
    SaleLine,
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
    session: TradingSession,
    method: str,
    amount: str,
    *,
    number: int | None = None,
    line: tuple[str, str] | None = None,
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
    if line is not None:
        add_line(sale, *line)
    return sale


def add_line(sale: Sale, qty: str, unit_cost: str) -> SaleLine:
    """One sale line carrying the cost the sale froze — the only input `session_cogs` reads."""
    number = next_id()
    category = TaxCategory.objects.create(name=f"REPORT {number}")
    product = Product.objects.create(
        sku=f"report-{number}",
        name=f"REPORT PRODUCT {number}",
        kind=Product.Kind.STOCKED,
        tax_category=category,
        cost_price=Decimal(unit_cost),
        retail_price=Decimal("10.00"),
    )
    quantity = Decimal(qty)
    return SaleLine.objects.create(
        sale=sale,
        product=product,
        sku_snapshot=product.sku,
        name_snapshot=product.name,
        qty=quantity,
        unit_price=Decimal("10.00"),
        discount_amount=Decimal("0.00"),
        line_total=quantity * Decimal("10.00"),
        tax_category_id=category.pk,
        tax_rate_applied=Decimal("0.00"),
        unit_cost=Decimal(unit_cost),
    )


def closed_record(
    *,
    counted: dict[str, int] | None = None,
    keep: str = "100.00",
    reason: str | None = None,
    number: int = 12,
    opened_at: datetime | None = None,
    lines: dict[str, tuple[str, str]] | None = None,
) -> CloseRecord:
    """A posted session with cash and card takings, closed for the figures above.

    `lines` gives a sale its one costed line — `{method: (qty, unit_cost)}` — so the session has a
    cost of goods sold the record freezes; without it both sales carry no line and the record's
    `cogs` is `0.00`.
    """
    actor = make_actor("MANAGER")
    session = make_session(number=number, opened_at=opened_at)
    costed = lines or {}
    add_sale(session, TenderMethod.CASH, "50.00", line=costed.get(TenderMethod.CASH))
    add_sale(session, TenderMethod.CARD, "25.00", line=costed.get(TenderMethod.CARD))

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


def test_the_report_carries_the_figures_and_no_denominations_table():
    """close §7 "Report contents": every printed section, no sheet, whatever the record's lines."""
    record = closed_record(counted=SHORT_COUNT, reason="Drawer was short at handover.")
    assert record.lines.count() > 0  # the record still holds the sheet

    document = services.report.html(record)

    # The masthead and the meta rows, including the record fact the sheet's version is.
    assert "Close report" in document
    assert "S-000012" in document
    assert "Opened by" in document and "Closed by" in document
    assert "Recounts" in document and "Denomination set" in document

    # Takings by method, with the record's rows.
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

    # The costs section, in its documented order.
    assert "Costs" in document
    assert "Revenue" in document
    assert "Cost of goods sold" in document
    assert "Gross profit" in document

    # The cash walk and the difference with its reason.
    assert "Opening float" in document
    assert "Expected cash" in document
    assert "Counted cash" in document
    assert "SHORT" in document
    assert "$5.00" in document
    assert "Drawer was short at handover." in document

    # The stamps.
    assert "Generated at" in document

    # No denominations table (ADR 0036): no heading and none of the sheet's columns.
    assert "Denominations" not in document
    for column in ("Counted qty", "Removed qty", "Kept qty"):
        assert column not in document
    assert 'class="sheet"' not in document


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


def test_editing_the_denomination_set_changes_no_figure():
    """ADR 0036 and K3: the sheet is not on the paper, and the record froze what it prints."""
    record = closed_record()
    before = without_generated_stamp(services.report.html(record))

    Denomination.objects.filter(label="$20").update(label="CHANGED", value=Decimal("999.00"))

    after = without_generated_stamp(services.report.html(record))
    assert after == before
    assert "CHANGED" not in after


# --------------------------------------------------------------------------------- the costs


def costs_section(document: str) -> str:
    """The costs section's own markup, so an assertion cannot be satisfied elsewhere on the page."""
    assert "<h2>Costs</h2>" in document
    return document.split("<h2>Costs</h2>", 1)[1].split("<h2>Cash walk</h2>", 1)[0]


def without_cogs(record: CloseRecord) -> CloseRecord:
    """Make the row read like one written before the column existed: `cogs` is `NULL`.

    Every Django write path refuses to touch a written record (spec §1, decision K8), so the one
    way to reproduce a pre-migration row is the database itself — the state an install upgrading
    past this column really has.
    """
    with connection.cursor() as cursor:
        cursor.execute(
            f"UPDATE {CloseRecord._meta.db_table} SET cogs = NULL WHERE id = %s", [record.pk]
        )
    record.refresh_from_db()
    return record


def unsold_record() -> CloseRecord:
    """A closed session that sold nothing: `cogs` is `0.00`, and the PDF prints zeros."""
    actor = make_actor("MANAGER")
    session = make_session(number=next_id())
    view = dto(session)
    services.start_or_resume(view, actor)
    services.save_count(view, actor, counting({"$100": 1}))
    services.save_removal(view, actor, Decimal("100.00"), {})
    return services.commit(view, actor)


def test_the_report_prints_revenue_costs_and_gross_profit_in_that_order():
    """close §7 "Costs on the report": revenue, then the frozen cost, then the difference."""
    # 50.00 cash at 15.00 a unit for two units = 30.00; 25.00 card at 5.00 for one = 5.00.
    record = closed_record(
        lines={TenderMethod.CASH: ("2", "15.00"), TenderMethod.CARD: ("1", "5.00")}
    )

    assert record.cogs == Decimal("35.00")
    section = costs_section(services.report.html(record))

    assert (
        section.index("Revenue")
        < section.index("Cost of goods sold")
        < section.index("Gross profit")
    )
    assert "$75.00" in section  # the takings rows' net sum
    assert "$35.00" in section  # the record's cogs
    assert "$40.00" in section  # 75.00 - 35.00


def test_the_costs_come_from_the_record_alone():
    """close §8 K3: no live sales read, and a second render prints the same three figures."""
    record = closed_record(lines={TenderMethod.CASH: ("3", "4.00")})
    first = costs_section(services.report.html(record))

    add_sale(TradingSession.objects.get(pk=record.session_id), TenderMethod.CASH, "999.00")

    assert costs_section(services.report.html(record)) == first
    assert "$12.00" in first


def test_a_closed_session_that_sold_nothing_prints_zero_costs():
    """close §5.1: `0.00` prints as zeros — it is not the "no column" case."""
    record = unsold_record()

    assert record.cogs == Decimal("0.00")
    section = costs_section(services.report.html(record))
    assert section.count("$0.00") == 3  # revenue, cost of goods sold, gross profit


def test_a_record_written_before_the_column_prints_no_costs_section():
    """close §7 "COGS frozen": `NULL` omits the section entirely, with no notice anywhere."""
    record = without_cogs(closed_record(lines={TenderMethod.CASH: ("2", "15.00")}))

    document = services.report.html(record)

    assert "<h2>Costs</h2>" not in document
    assert "Cost of goods sold" not in document
    assert "Gross profit" not in document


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
