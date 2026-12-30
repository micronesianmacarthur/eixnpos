"""The close report PDF, proved against spec §7's PDF, Report contents and Old records rows (§5.1).

Every test here holds one acceptance note of this card: the bytes are a PDF and the document
names its session; the report prints the record's figures — masthead, meta rows, the activity
strip, takings with their tender counts, the seven-row costs section, the cash walk, difference
and reason, the drawer outcome, the category summary and the stamps — and never a denominations
table or a sign-off line; the whole document renders in at most three pages, with page 2 the
category summary; a record written before ADR 0037 prints page 1 as it was and no category page;
the figures survive a live sale or a renamed catalogue; and a renderer that fails answers the
documented `500 pdf_render_failed` and never an empty buffer.

The "no live sales" tests are two different proofs on purpose: one changes the live data and
requires the figures to stay identical, the other replaces the two sales aggregate functions
with failures and requires rendering to succeed without them. `frozen_record` inserts a record
directly — the renderer's only input is the record (K3), so a figure the close path cannot easily
produce (a voided-sale count, a tax that is not zero) is written the way the close would write it.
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
from eixnpos.apps.inventory.models import Category, Product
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


def tall_logo_png() -> bytes:
    """A valid grayscale PNG tall enough to reach the masthead's 20mm logo ceiling.

    The 1x1 fixture above never grows the masthead; a logo with real height is what can push
    the stamps off page 1 onto a near-blank page 2 (close §5.1).
    """
    import struct
    import zlib

    def chunk(kind: bytes, payload: bytes) -> bytes:
        return (
            struct.pack(">I", len(payload))
            + kind
            + payload
            + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)
        )

    width, height = 1, 80
    raw = b"".join(b"\x00\x00" for _ in range(height))
    header = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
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
    rate: str | None = None,
    category: Category | None = None,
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
        add_line(sale, *line, rate=rate, category=category)
    return sale


def add_line(
    sale: Sale,
    qty: str,
    unit_cost: str,
    *,
    rate: str | None = None,
    category: Category | None = None,
) -> SaleLine:
    """One sale line carrying the cost the sale froze — the only input `session_cogs` reads.

    `rate` is the tax rate the line snapshotted, which is what `session_breakdown` extracts the
    tax at; `category` files the line under a category on the record's summary page.
    """
    number = next_id()
    tax_category = TaxCategory.objects.create(name=f"REPORT {number}")
    product = Product.objects.create(
        sku=f"report-{number}",
        name=f"REPORT PRODUCT {number}",
        kind=Product.Kind.STOCKED,
        tax_category=tax_category,
        category=category,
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
        tax_category_id=tax_category.pk,
        tax_rate_applied=Decimal(rate or "0.00"),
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
    rates: dict[str, str] | None = None,
    categories: dict[str, Category] | None = None,
) -> CloseRecord:
    """A posted session with cash and card takings, closed for the figures above.

    `lines` gives a sale its one costed line — `{method: (qty, unit_cost)}` — so the session has a
    cost of goods sold the record freezes; without it both sales carry no line and the record's
    `cogs` is `0.00`. `rates` and `categories` are that line's tax rate and product category, so a
    test can ask for tax-exclusive takings or a summary page with named rows.
    """
    actor = make_actor("MANAGER")
    session = make_session(number=number, opened_at=opened_at)
    costed = lines or {}
    rated = rates or {}
    filed = categories or {}
    add_sale(
        session,
        TenderMethod.CASH,
        "50.00",
        line=costed.get(TenderMethod.CASH),
        rate=rated.get(TenderMethod.CASH),
        category=filed.get(TenderMethod.CASH),
    )
    add_sale(
        session,
        TenderMethod.CARD,
        "25.00",
        line=costed.get(TenderMethod.CARD),
        rate=rated.get(TenderMethod.CARD),
        category=filed.get(TenderMethod.CARD),
    )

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


def frozen_record(**fields: object) -> CloseRecord:
    """A record inserted directly with exactly the figures given — the renderer's only input.

    Everything the report prints is the record's own (decision K3), so a test that wants a figure
    the close path cannot easily produce — a voided-sale count, a tax that is not zero, a category
    that is not `Uncategorised` — writes the row the close would have written. Every Django write
    path refuses to edit a record once written, so this is the one exempt call the old-record tests
    already make: an insert (spec §1).
    """
    actor = make_actor("MANAGER")
    session = make_session(number=int(fields.pop("number", next_id())))  # type: ignore[arg-type]
    moment = fields.pop("closed_at", datetime(2026, 12, 11, 5, 30, tzinfo=UTC))
    # A record exists only for a posted session (spec §4 step 8), and the sales side refuses every
    # write to a written row — so the session is posted through the database, the same exempt path
    # `without_cogs` takes, which also keeps the one-open-session guard free.
    with connection.cursor() as cursor:
        cursor.execute(
            f"UPDATE {TradingSession._meta.db_table} SET state = %s, posted_by_id = %s, "
            "posted_at = %s WHERE id = %s",
            ["POSTED", actor.pk, moment, session.pk],
        )
    session.refresh_from_db()
    values: dict[str, object] = {
        "session": session,
        "opened_at": session.opened_at,
        "opened_by": actor,
        "closed_by": actor,
        "closed_at": moment,
        "opening_float": Decimal("100.00"),
        "counted_total": Decimal("150.00"),
        "kept_float": Decimal("100.00"),
        "cash_tendered": Decimal("50.00"),
        "cash_refunded": Decimal("0.00"),
        "payments_received": Decimal("0.00"),
        "expected_cash": Decimal("150.00"),
        "difference": Decimal("0.00"),
        "direction": "BALANCED",
        "reason": None,
        "recounts": 0,
        "takings": [
            {"method": "CASH", "tendered": "50.00", "refunded": "0.00", "net": "50.00", "count": 1},
            {"method": "CARD", "tendered": "25.00", "refunded": "0.00", "net": "25.00", "count": 1},
            {"method": "CHEQUE", "tendered": "0.00", "refunded": "0.00", "net": "0.00", "count": 0},
            {
                "method": "ON_ACCOUNT",
                "tendered": "0.00",
                "refunded": "0.00",
                "net": "0.00",
                "count": 0,
            },
        ],
        "denomination_set_version": 1,
        "cogs": Decimal("35.00"),
        "sales_count": 2,
        "void_count": 0,
        "return_count": 0,
        "tax_included": Decimal("0.00"),
        "discount_total": Decimal("0.00"),
        "categories": [],
    }
    values.update(fields)
    return CloseRecord.objects.create(**values)


def section(document: str, heading: str) -> str:
    """One section's own markup, so an assertion cannot be satisfied elsewhere on the page."""
    marker = f"<h2>{heading}</h2>"
    assert marker in document, f"the report prints no {heading!r} section"
    return document.split(marker, 1)[1].split("<h2>", 1)[0]


def table_row(fragment: str, label: str) -> str:
    """The `<tr>` naming `label` — one row's cells, never the whole table."""
    for chunk in fragment.split("<tr>"):
        if label in chunk:
            return chunk
    raise AssertionError(f"no row is labelled {label!r}")


def pages(record: CloseRecord) -> int:
    """How many A4 pages WeasyPrint lays the record's document out in (ADR 0037, K12)."""
    from weasyprint import HTML

    return len(HTML(string=services.report.html(record)).render().pages)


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
    record = closed_record(
        counted=SHORT_COUNT,
        reason="Drawer was short at handover.",
        lines={TenderMethod.CASH: ("2", "4.25")},
    )
    assert record.lines.count() > 0  # the record still holds the sheet

    document = services.report.html(record)

    # The masthead and the meta rows, including the record fact the sheet's version is.
    assert "Close report" in document
    assert "S-000012" in document
    assert "Opened by" in document and "Closed by" in document
    assert "Recounts" in document and "Denomination set" in document

    # The activity strip (§5.1, ADR 0037).
    assert "Activity" in document
    for label in ("Sales", "Voided sales", "Returns", "Average sale"):
        assert label in section(document, "Activity")

    # Takings by method, with the record's rows and their tender counts.
    assert "Takings by method" in document
    assert "Tender count" in document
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
    assert "Sales tax included" in document
    assert "Net revenue" in document
    assert "Discounts extended" in document
    assert "Gross margin" in document

    # The cash walk and the difference with its reason.
    assert "Opening float" in document
    assert "Expected cash" in document
    assert "Counted cash" in document
    assert "SHORT" in document
    assert "$5.00" in document
    assert "Drawer was short at handover." in document

    # The drawer outcome boxes (ADR 0037): cash removed and the float kept back.
    assert "Drawer outcome" in document
    assert "Cash removed" in section(document, "Drawer outcome")
    assert "Kept float" in section(document, "Drawer outcome")

    # The category summary — this session sold two costed lines, so it has a page.
    assert "Category summary" in document
    assert record.categories

    # The stamps.
    assert "Generated at" in document

    # No denominations table (ADR 0036): no heading and none of the sheet's columns.
    assert "Denominations" not in document
    for column in ("Counted qty", "Removed qty", "Kept qty"):
        assert column not in document
    assert 'class="sheet"' not in document

    # No sign-off block: a signed cash count worksheet is deferred (ADR 0037, K12).
    for line in ("Signature", "Signed by", "Sign-off", "sign-off"):
        assert line not in document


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


# ------------------------------------------------------------ the combined document (ADR 0037)

#: The §5.2 sample's figures: 120.00 taken, 9.23 of tax in them, 73.50 of goods and two categories
#: whose net sales add up to the 110.77 net revenue.
SAMPLE_TAKINGS = [
    {"method": "CASH", "tendered": "120.00", "refunded": "0.00", "net": "120.00", "count": 3},
]

SAMPLE_CATEGORIES = [
    {
        "name": "BEVERAGES",
        "units": "2.500",
        "net_sales": "80.77",
        "cogs": "50.00",
        "gross_profit": "30.77",
    },
    {
        "name": "GROCERIES",
        "units": "10.000",
        "net_sales": "30.00",
        "cogs": "23.50",
        "gross_profit": "6.50",
    },
]


def sample_record(**fields: object) -> CloseRecord:
    """A record carrying the ADR 0037 block — the figures §5.2's example prints."""
    values: dict[str, object] = {
        "takings": SAMPLE_TAKINGS,
        "cogs": Decimal("73.50"),
        "tax_included": Decimal("9.23"),
        "discount_total": Decimal("5.00"),
        "sales_count": 3,
        "void_count": 1,
        "return_count": 2,
        "categories": SAMPLE_CATEGORIES,
        "counted_total": Decimal("160.00"),
        "kept_float": Decimal("100.00"),
        "cash_tendered": Decimal("120.00"),
        "expected_cash": Decimal("160.00"),
    }
    values.update(fields)
    return frozen_record(**values)


def test_the_activity_strip_prints_the_frozen_counts_and_the_average_sale():
    """close §7 "Report contents": sales, voided sales, returns and the average sale."""
    record = sample_record()  # 3 sales, 1 void, 2 returns, 120.00 taken

    strip = section(services.report.html(record), "Activity")

    assert '<span class="v">3</span>' in strip  # sales
    assert '<span class="v">1</span>' in strip  # voided sales
    assert '<span class="v">2</span>' in strip  # returns
    # 120.00 / 3 = 40.00, half-up to 2dp.
    assert '<span class="v">$40.00</span>' in strip


def test_the_average_sale_is_zero_when_the_session_sold_nothing():
    """ADR 0037 §3: `revenue / sales_count`, and `$0.00` when nothing was sold."""
    record = frozen_record(
        takings=[
            {"method": "CASH", "tendered": "0.00", "refunded": "0.00", "net": "0.00", "count": 0}
        ],
        sales_count=0,
        void_count=0,
        return_count=0,
        tax_included=Decimal("0.00"),
        cogs=Decimal("0.00"),
    )

    strip = section(services.report.html(record), "Activity")

    assert '<span class="v">0</span>' in strip
    assert '<span class="v">$0.00</span>' in strip


def test_the_takings_table_carries_each_methods_tender_count():
    """ADR 0037 §1: the tender count sits beside tendered, refunded and net."""
    record = frozen_record()  # cash 1, card 1, cheque 0, on account 0

    table = section(services.report.html(record), "Takings by method")

    assert "Tender count" in table
    assert '<td class="num">1</td>' in table_row(table, "Cash")
    assert '<td class="num">1</td>' in table_row(table, "Card")
    assert '<td class="num">0</td>' in table_row(table, "Cheque")


def test_the_drawer_outcome_prints_what_was_removed_and_what_was_kept():
    """ADR 0037 §1: cash removed is `counted_total - kept_float`; the float is printed too."""
    record = sample_record()  # 160.00 counted, 100.00 kept

    outcome = section(services.report.html(record), "Drawer outcome")

    assert "Cash removed" in outcome and "$60.00" in outcome
    assert "Kept float" in outcome and "$100.00" in outcome


def test_the_category_page_prints_the_frozen_rows_and_the_total():
    """close §7 "Report contents": the summary page, its columns, its total row and footnote."""
    record = sample_record()

    page = section(services.report.html(record), "Category summary")

    for column in (
        "Category",
        "Units",
        "Net sales",
        "% of sales",
        "Cost of goods sold",
        "Gross profit",
        "Margin",
    ):
        assert column in page

    # Stored order, units trimmed of their trailing zeros, percentages at 1dp.
    beverages = table_row(page, "BEVERAGES")
    assert '<td class="num">2.5</td>' in beverages
    assert '<td class="num">$80.77</td>' in beverages
    assert '<td class="num">72.9%</td>' in beverages  # 80.77 / 110.77
    assert '<td class="num">38.1%</td>' in beverages  # 30.77 / 80.77
    groceries = table_row(page, "GROCERIES")
    assert '<td class="num">10</td>' in groceries  # 10.000 trimmed
    assert '<td class="num">27.1%</td>' in groceries  # 30.00 / 110.77
    assert '<td class="num">21.7%</td>' in groceries  # 6.50 / 30.00

    # The total row is the record's net revenue, cogs and their difference (K13).
    total = table_row(page, "Total")
    assert '<td class="num">12.5</td>' in total  # 2.5 + 10 units
    assert '<td class="num">$110.77</td>' in total  # 120.00 - 9.23
    assert '<td class="num">100.0%</td>' in total
    assert '<td class="num">$73.50</td>' in total
    assert '<td class="num">$37.27</td>' in total
    assert '<td class="num">33.6%</td>' in total  # 37.27 / 110.77

    # The footnote says what "net sales" means and that it agrees with net revenue.
    assert "excludes the sales tax" in page
    assert "agrees with net revenue" in page


def test_a_session_with_no_categories_prints_no_category_page():
    """close §5.1: `categories` `[]` and `NULL` both print no category page."""
    empty = frozen_record(categories=[])
    assert "Category summary" not in services.report.html(empty)

    old = frozen_record(categories=None)
    assert "Category summary" not in services.report.html(old)


def test_a_committed_session_that_sold_nothing_froze_no_category_page():
    """close §5.1: a session with no sales has `categories` `[]`, so it prints no page."""
    record = unsold_record()

    assert record.categories == []
    assert "Category summary" not in services.report.html(record)


def test_the_report_renders_in_at_most_three_pages():
    """ADR 0037 K12: one combined document, page 1 management and page 2 the category summary."""
    record = closed_record(
        lines={TenderMethod.CASH: ("2", "15.00"), TenderMethod.CARD: ("1", "5.00")}
    )
    assert record.categories  # this session has a summary page
    assert pages(record) == 2

    # A reason long enough to run over still leaves the document inside the ceiling.
    long_reason = (
        "Drawer was short at handover because a note went missing between the till and the safe. "
        * 5
    )
    overrun = closed_record(
        number=13,
        counted=SHORT_COUNT,
        reason=long_reason,
        lines={TenderMethod.CASH: ("2", "15.00")},
    )
    assert 2 <= pages(overrun) <= 3


def test_a_full_height_logo_keeps_the_management_page_on_one_page(tmp_path, settings):
    """ADR 0037 K12 / close §5.1: page 1 runs masthead through stamps; page 2 is the summary.

    The masthead's 20mm logo ceiling is enough to push the stamps onto a near-blank second
    page. The document is not capped at two pages — a long reason may still take a third —
    but routine records with a logo must not grow a blank page before the category summary.
    """
    media = tmp_path / "media"
    (media / "logos").mkdir(parents=True)
    (media / "logos" / "logo.png").write_bytes(tall_logo_png())
    settings.MEDIA_ROOT = media
    store = StoreSettings.objects.get(pk=1)
    store.logo.name = "logos/logo.png"
    store.save(update_fields=["logo"])
    category = Category.objects.create(name="DIGITAL KEY")
    record = closed_record(
        lines={TenderMethod.CASH: ("2", "10.00")},
        categories={TenderMethod.CASH: category},
    )

    assert record.categories
    assert pages(record) == 2


def test_a_rename_of_the_category_after_the_close_changes_no_figure():
    """K14: the record snapshotted the label, so page 2 does not read the catalogue."""
    category = Category.objects.create(name="BEVERAGES")
    record = closed_record(
        lines={TenderMethod.CASH: ("2", "4.25")},
        categories={TenderMethod.CASH: category},
    )
    before = without_generated_stamp(services.report.html(record))
    assert "BEVERAGES" in before

    Category.objects.filter(pk=category.pk).update(name="RENAMED")

    after = without_generated_stamp(services.report.html(record))
    assert after == before
    assert "RENAMED" not in after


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


def test_the_costs_section_prints_the_seven_rows_in_order():
    """close §7 "Costs on the report": seven rows, in the documented order, from the record."""
    record = sample_record()

    costs = costs_section(services.report.html(record))

    order = [
        "Revenue",
        "Sales tax included",
        "Net revenue",
        "Discounts extended",
        "Cost of goods sold",
        "Gross profit",
        "Gross margin",
    ]
    assert costs.count("<tr") == len(order)  # seven rows and nothing else
    positions = [costs.index(label) for label in order]
    assert positions == sorted(positions), "the costs rows are out of their documented order"

    assert "$120.00" in table_row(costs, "Revenue")  # the takings rows' net sum
    assert "-$9.23" in table_row(costs, "Sales tax included")  # printed as a subtraction
    assert "$110.77" in table_row(costs, "Net revenue")  # 120.00 - 9.23
    assert "$5.00" in table_row(costs, "Discounts extended")  # the record's discount_total
    assert "$73.50" in table_row(costs, "Cost of goods sold")
    assert "$37.27" in table_row(costs, "Gross profit")  # 110.77 - 73.50
    assert "33.6%" in table_row(costs, "Gross margin")  # 37.27 / 110.77, 1dp


def test_the_gross_margin_is_zero_when_net_revenue_is_zero():
    """ADR 0037 §3: `0.0%` on a zero net revenue, never a division or a blank cell."""
    record = frozen_record(
        takings=[
            {"method": "CASH", "tendered": "0.00", "refunded": "0.00", "net": "0.00", "count": 0}
        ],
        tax_included=Decimal("0.00"),
        cogs=Decimal("0.00"),
        sales_count=0,
    )

    costs = costs_section(services.report.html(record))

    assert "0.0%" in table_row(costs, "Gross margin")


def test_a_record_written_before_adr_0037_prints_page_one_as_before():
    """close §7 "Old records": the three old costs rows, the drawer outcome, nothing new."""
    record = frozen_record(
        sales_count=None,
        void_count=None,
        return_count=None,
        tax_included=None,
        discount_total=None,
        categories=None,
    )

    document = services.report.html(record)

    # No activity strip, no tender count column, no summary page.
    assert "Activity" not in document
    assert "Average sale" not in document
    assert "Tender count" not in document
    assert "Category summary" not in document

    costs = costs_section(document)
    assert costs.count("<tr") == 3
    assert costs.index("Revenue") < costs.index("Cost of goods sold") < costs.index("Gross profit")
    assert "$75.00" in table_row(costs, "Revenue")
    assert "$35.00" in table_row(costs, "Cost of goods sold")
    # The old meaning of gross profit: revenue - cogs, with no tax split.
    assert "$40.00" in table_row(costs, "Gross profit")
    for gone in ("Sales tax included", "Net revenue", "Discounts extended", "Gross margin"):
        assert gone not in costs

    # The drawer outcome prints on old records too: the two figures were always on the record.
    outcome = section(document, "Drawer outcome")
    assert "Cash removed" in outcome and "$50.00" in outcome
    assert "Kept float" in outcome and "$100.00" in outcome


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
    # Revenue, tax, net revenue, discounts, cost of goods sold and gross profit all read zero.
    assert section.count("$0.00") == 6
    assert "0.0%" in table_row(section, "Gross margin")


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
