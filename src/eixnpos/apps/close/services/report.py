"""The close report — spec §5: one immutable record, two documents, WeasyPrint and JSON.

Every figure printed or written here comes from `CloseRecord` and its `CloseRecordLine`s. The
module never imports or queries a sales table (decision K3, spec §7 "Coupling"): the
takings-by-method rows, the cash walk, the difference, the activity strip, the tax and discount
figures, the category summary and — in the costs section — revenue, cost of goods sold and gross
profit were all frozen into the record by `services.commit()`. Rendering or rewriting the same
record twice therefore produces the same figures even after the session, a sale or the
denomination set has moved on. The report prints no denominations table (ADR 0036): the counted /
removed / kept sheet stays on `CloseRecordLine` and on the close screen.

The combined document is at most three pages (ADR 0037). Page 1 is the management page — meta,
activity strip, takings, costs, cash walk, difference and the drawer outcome. Page 2 is the
category summary, printed only when the record froze rows for it. A record written before ADR 0037
prints page 1 as it was then: no strip, no tax/net/discount/margin rows, no category page, and its
accountant's file stays version 2.

The only reads outside the record are the two facts a document needs and a close cannot own:
the shop's identity — business name, logo, currency and timezone — from App Settings' service,
and the session's number behind the record's `session` foreign key. Neither is a figure and
neither can change the report's arithmetic.

**The PDF (§5.1)** is produced on demand and never stored: `weasyprint.HTML(...).write_pdf()`
with no target returns the bytes (PRD §6, ADR 0008). A renderer failure is a logged exception and
a `500 pdf_render_failed`; an empty or non-PDF buffer is treated the same way, so a caller can
never receive a blank document.

**The accountant's file (§5.2)** is the one document this app writes: `write()` puts
`close-S-000012.json` under the export directory's `reports/accounting/01-raw/` after the close
transaction has committed, through a temporary file and `os.replace`, and records the outcome on
the record's `CloseReportFile` row — `WRITTEN`, or `FAILED` with the sentence. It never raises,
because a file that could not be written must not fail a close that already posted (ADR 0035 §6).
"""

from __future__ import annotations

import base64
import json
import logging
import mimetypes
import os
import tempfile
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from django.template.loader import render_to_string
from django.utils import timezone as dj_timezone

from eixnpos.core.money import quantize_money, quantize_quantity, round_half_up

from .. import errors
from ..models import CloseRecord, CloseReportFile, CloseReportStatus

logger = logging.getLogger(__name__)

#: The one template both the PDF and the summary's print view read (spec §5).
TEMPLATE = "close/report.html"

#: The drop directory the accountant's files land in, relative to the export directory (spec §5.2,
#: K9, K17): the till's `01-raw` stage of the agent's pipeline under `reports/accounting/`. It is
#: inside the volume the owner already copies off the machine, with no setting of its own, and the
#: stages after it — `02-cleaned` … `05-reports` — are the accountant's agent's: this app never
#: creates, reads or cleans them (ADR 0038).
REPORTS_DIRECTORY = "reports/accounting/01-raw"

#: The document's contract (§5.2): `report` names the shape, `version` its generation. A change to
#: a key or its meaning bumps the version, because the accountant's agent reads neither our docs.
#: Version 2 dropped the `denominations` array with the sheet (ADR 0036); version 3 adds the tax,
#: drawer outcome and category figures and moves gross profit to `net_revenue - cogs` (ADR 0037).
#: Older files keep their shape and are never rewritten.
REPORT_KIND = "close"
REPORT_VERSION = 3

#: The shape a record written before ADR 0037 still writes: its keys, `gross_profit = revenue -
#: cogs` (§5.2, decision K15). A record carries that era when `tax_included` is `NULL`.
LEGACY_REPORT_VERSION = 2

#: The longest sentence a `FAILED` row keeps — the same ceiling `BackupRun.error` uses.
ERROR_LIMIT = 4000

#: How a stored tender method reads on paper. The values are Sales' vocabulary, held here as
#: data so this module still imports no sales code; an unknown method falls back to its label.
_METHOD_LABELS = {
    "CASH": "Cash",
    "CARD": "Card",
    "CHEQUE": "Cheque",
    "ON_ACCOUNT": "On account",
}

_ZERO = Decimal("0.00")


def render(record: CloseRecord) -> bytes:
    """Render `record` to PDF bytes with WeasyPrint; any failure becomes `500 pdf_render_failed`.

    The buffer is checked before it is returned: an empty result or a payload that does not
    begin `%PDF` is a renderer failure, not an empty report to serve. The exception — template,
    system library or PDF writer — is logged with its traceback here and never travels in the
    response body (spec §5).
    """
    try:
        document = html(record)
        from weasyprint import HTML

        pdf = HTML(string=document).write_pdf()
        if not pdf or not pdf.startswith(b"%PDF"):
            raise RuntimeError("WeasyPrint returned no PDF payload")
        return bytes(pdf)
    except Exception as exc:  # the boundary: every renderer error is this 500
        logger.exception("close report render failed for record %s", getattr(record, "pk", None))
        raise errors.pdf_render_failed() from exc


def html(record: CloseRecord) -> str:
    """The report's HTML — the seam the tests read, and the same document the PDF renders.

    App Settings is reached through its service rather than its model, and imported here so
    `import close.services` still imports no other app's models (spec §7 "Coupling").
    """
    from eixnpos.apps.app_settings import services as settings_services

    store = settings_services.get()
    return render_to_string(TEMPLATE, _context(record, store))


def _context(record: CloseRecord, store: Any) -> dict[str, Any]:
    """Everything the template prints, already formatted; the template does no arithmetic.

    No lines are passed: the report prints no denominations table (ADR 0036). The record's
    `CloseRecordLine`s still exist for the close screen, which is where the sheet is read.

    `modern` is the ADR 0037 era: a record that froze `tax_included` prints the activity strip,
    the seven-row costs section, the tender count column and the category page. An older record
    prints page 1 as it was written, and the drawer outcome boxes — `counted_total` and
    `kept_float` were always on the record — print either way (§5.1 "Old records").
    """
    from zoneinfo import ZoneInfo

    shop_tz = ZoneInfo(str(store.timezone))
    symbol = _currency_symbol(store.currency)
    direction = str(record.direction)
    modern = record.tax_included is not None
    return {
        "business_name": store.business_name,
        "logo_data_uri": _logo_data_uri(store),
        "timezone_name": str(store.timezone),
        "session_reference": _session_reference(record),
        "opened_by": _display_name(record.opened_by),
        "opened_at": _stamp(record.opened_at, shop_tz),
        "closed_by": _display_name(record.closed_by),
        "closed_at": _stamp(record.closed_at, shop_tz),
        "recounts": record.recounts,
        "set_version": record.denomination_set_version,
        "modern": modern,
        "activity": _activity(record, symbol) if modern else None,
        "takings": [
            {
                "label": _method_label(str(row.get("method", ""))),
                "tendered": _money(_decimal(row.get("tendered")), symbol),
                "refunded": _money(_decimal(row.get("refunded")), symbol),
                "net": _money(_decimal(row.get("net")), symbol),
                "count": int(row.get("count") or 0),
                "informational": str(row.get("method", "")) != "CASH",
            }
            for row in record.takings
            if isinstance(row, dict)
        ],
        "cash_walk": [
            {"label": "Opening float", "amount": _money(record.opening_float, symbol), "sign": ""},
            {
                "label": "Cash tenders",
                "amount": _money(record.cash_tendered, symbol),
                "sign": "+",
            },
            {
                "label": "Cash refunded",
                "amount": _money(record.cash_refunded, symbol),
                "sign": "-",
            },
            {
                "label": "Cash payments received on account",
                "amount": _money(record.payments_received, symbol),
                "sign": "+",
            },
            {
                "label": "Expected cash",
                "amount": _money(record.expected_cash, symbol),
                "sign": "=",
            },
            {
                "label": "Counted cash",
                "amount": _money(record.counted_total, symbol),
                "sign": "",
            },
        ],
        "costs": _costs(record, symbol),
        "drawer": [
            {"label": "Cash removed", "amount": _money(_cash_removed(record), symbol)},
            {"label": "Kept float", "amount": _money(record.kept_float, symbol)},
        ],
        "categories": _categories(record, symbol),
        "difference_word": direction,
        "difference_amount": _money(abs(record.difference), symbol),
        "reason": record.reason or "",
        "show_reason": direction != "BALANCED",
        "generated_at": _stamp(dj_timezone.now(), shop_tz),
    }


def _activity(record: CloseRecord, symbol: str) -> dict[str, str]:
    """The activity strip — sales, voided sales, returns, average sale (§5.1, ADR 0037 §3).

    The counts are the record's own frozen integers; the average sale is `revenue / sales_count`,
    half-up to 2dp, and `$0.00` when the session sold nothing (a voided sale was still rung up,
    so it is counted).
    """
    sales = int(record.sales_count or 0)
    revenue = _revenue(record)
    average = round_half_up(revenue / sales, 2) if sales else _ZERO
    return {
        "sales": str(sales),
        "voided": str(int(record.void_count or 0)),
        "returns": str(int(record.return_count or 0)),
        "average_sale": _money(average, symbol),
    }


def _costs(record: CloseRecord, symbol: str) -> list[dict[str, Any]] | None:
    """The costs section — seven rows on an ADR 0037 record, three on an older one (§5.1).

    All figures come from the record (decision K3): revenue is the stored takings rows' `net`
    summed, the tax, the discounts and the cost are `tax_included`, `discount_total` and `cogs` as
    frozen at commit, and net revenue, gross profit and gross margin are their differences. `None`
    when the record carries no `cogs` — a close written before the column existed — which omits the
    section from the document entirely; a closed session that sold nothing carries `0.00` and
    prints zeros (§1). A record with `cogs` but no ADR 0037 columns prints the three rows it
    always did, with gross profit measured on tax-inclusive revenue, exactly as it was written.
    """
    if record.cogs is None:
        return None
    revenue = _revenue(record)
    cogs = quantize_money(record.cogs)
    if record.tax_included is None:
        return [
            _cost_row("Revenue", _money(revenue, symbol)),
            _cost_row("Cost of goods sold", _money(cogs, symbol)),
            _cost_row("Gross profit", _money(revenue - cogs, symbol), total=True),
        ]
    tax = quantize_money(record.tax_included)
    net = _net_revenue(record)
    gross = quantize_money(net - cogs)
    discount = quantize_money(record.discount_total or _ZERO)
    return [
        _cost_row("Revenue", _money(revenue, symbol)),
        _cost_row("Sales tax included", _money(-tax, symbol)),
        _cost_row("Net revenue", _money(net, symbol), subtotal=True),
        _cost_row("Discounts extended", _money(discount, symbol)),
        _cost_row("Cost of goods sold", _money(cogs, symbol)),
        _cost_row("Gross profit", _money(gross, symbol), total=True),
        _cost_row("Gross margin", _percent_text(_share(gross, net)), muted=True),
    ]


def _cost_row(
    label: str, amount: str, *, subtotal: bool = False, total: bool = False, muted: bool = False
) -> dict[str, Any]:
    """One costs row and the class its line carries: a subtotal, a total, or a muted figure."""
    return {
        "label": label,
        "amount": amount,
        "subtotal": subtotal,
        "total": total,
        "muted": muted,
    }


def _categories(record: CloseRecord, symbol: str) -> dict[str, Any] | None:
    """The category summary page, or `None` when the record has none to print (§5.1).

    Rows come from `CloseRecord.categories` in their stored order (net sales descending, then
    name) — a rename in the catalogue cannot reach them (K14). Units print with trailing zeros
    trimmed; `% of sales` is `net_sales / net_revenue` and `Margin` is `gross_profit / net_sales`,
    both at 1dp with `0.0%` on a zero denominator. The total row is the record's own
    `revenue - tax_included`, `cogs` and their difference, so it agrees with page 1's costs
    section to the cent (K13). A record whose `categories` is `NULL` or `[]` — a session that
    sold nothing — prints no category page at all.
    """
    frozen = record.categories
    if record.cogs is None or not isinstance(frozen, list) or not frozen:
        # A record with no `cogs` has no total row to print, and a session that sold nothing froze
        # `[]`: both print no page (§5.1).
        return None
    net = _net_revenue(record)
    rows: list[dict[str, str]] = []
    units = _ZERO
    for row in frozen:
        if not isinstance(row, dict):
            continue
        net_sales = quantize_money(_decimal(row.get("net_sales")))
        cogs = quantize_money(_decimal(row.get("cogs")))
        gross = quantize_money(_decimal(row.get("gross_profit")))
        units += quantize_quantity(_decimal(row.get("units")))
        rows.append(
            {
                "name": str(row.get("name", "")),
                "units": _units(row.get("units")),
                "net_sales": _money(net_sales, symbol),
                "share": _percent_text(_share(net_sales, net)),
                "cogs": _money(cogs, symbol),
                "gross_profit": _money(gross, symbol),
                "margin": _percent_text(_share(gross, net_sales)),
            }
        )
    if not rows:
        return None
    cogs_total = quantize_money(record.cogs)  # not `None`: the guard above returned already
    gross_total = quantize_money(net - cogs_total)
    return {
        "rows": rows,
        "total": {
            "name": "Total",
            "units": _units(units),
            "net_sales": _money(net, symbol),
            "share": _percent_text(Decimal("100") if net else _ZERO),
            "cogs": _money(cogs_total, symbol),
            "gross_profit": _money(gross_total, symbol),
            "margin": _percent_text(_share(gross_total, net)),
        },
    }


def _net_revenue(record: CloseRecord) -> Decimal:
    """`revenue - tax_included`, 2dp — tax-inclusive takings net of the tax they carry (K16)."""
    revenue = _revenue(record)
    if record.tax_included is None:
        return revenue
    return quantize_money(revenue - quantize_money(record.tax_included))


def _cash_removed(record: CloseRecord) -> Decimal:
    """`counted_total - kept_float` — the cash that left the drawer with the operator (ADR 0037)."""
    return quantize_money(record.counted_total - record.kept_float)


def _share(part: Decimal, whole: Decimal) -> Decimal:
    """`part / whole` as a percentage, half-up to 1dp; `0.0` when the denominator is zero.

    A figure that rounds to zero prints `0.0`, never `-0.0`: the paper should not read minus a
    nought.
    """
    if not whole:
        return _ZERO
    percent = round_half_up(part * 100 / whole, 1)
    return _ZERO if percent == 0 else percent


def _percent_text(percent: Decimal) -> str:
    """A percentage on paper: 1dp with its sign — `33.6%`, `0.0%`."""
    return f"{percent:.1f}%"


def _units(value: Any) -> str:
    """A quantity on paper, 3dp stored, trailing zeros trimmed — `2`, `2.5`, `0`."""
    text = f"{quantize_quantity(_decimal(value)):.3f}"
    return text.rstrip("0").rstrip(".") or "0"


def _revenue(record: CloseRecord) -> Decimal:
    """The record's takings rows' `net` summed — the revenue the report prints (§5.1)."""
    return quantize_money(
        sum(
            (_decimal(row.get("net")) for row in record.takings if isinstance(row, dict)),
            _ZERO,
        )
    )


# ------------------------------------------------------------------------ the accountant's file


def document(record: CloseRecord) -> dict[str, Any]:
    """The accountant's JSON document, built from `record` alone — the keys of spec §5.2.

    Every figure is the record's own snapshot (decision K3): the takings rows in their stored
    order, the cash walk's stored components and the signed difference with its direction
    restated. Money leaves as a 2dp **string** and timestamps as ISO-8601 with the shop's offset,
    so the accountant's agent parses neither a float nor a UTC guess. There is no `denominations`
    array: the sheet is the record's detail, not the accountant's (ADR 0036).

    **Which shape.** A record carrying the ADR 0037 columns (`tax_included` not `NULL`) writes
    version 3: it adds `sales_tax_included`, `net_revenue`, `discounts_extended`,
    `gross_margin_percent`, `kept_float`, `cash_removed` and `categories`, and gross profit is
    `net_revenue - cogs` (K16). A record that has `cogs` but predates those columns writes the
    version-2 document unchanged, with `gross_profit = revenue - cogs`; files already written under
    either shape are never rewritten (K15). Neither version carries the activity counts, the
    average sale, a per-method tender count or category units — those are the paper's (ADR 0037).

    `generated_at` is the record's `closed_at` rather than the moment of writing: the document's
    bytes must not depend on when a retry ran, and §5.2 makes a second write from the same record
    byte-identical. The instant the close committed *is* when this document was produced.

    A record written before the costs section existed has no `cogs`, and §5.2 keeps `revenue`,
    `cogs` and `gross_profit` always present — so such a record has no complete document, and
    `write()` refuses it with a sentence instead of inventing a figure here.
    """
    from zoneinfo import ZoneInfo

    from eixnpos.apps.app_settings import services as settings_services

    if record.cogs is None:
        raise ValueError(f"close record {record.pk} predates the costs section and has no cogs")

    store = settings_services.get()
    shop_tz = ZoneInfo(str(store.timezone))
    revenue = _revenue(record)
    cogs = quantize_money(record.cogs)
    takings = [
        {
            "method": str(row.get("method", "")),
            "tendered": _amount(_decimal(row.get("tendered"))),
            "refunded": _amount(_decimal(row.get("refunded"))),
            "net": _amount(_decimal(row.get("net"))),
        }
        for row in record.takings
        if isinstance(row, dict)
    ]
    cash_walk = {
        "opening_float": _amount(record.opening_float),
        "cash_tendered": _amount(record.cash_tendered),
        "cash_refunded": _amount(record.cash_refunded),
        "payments_received": _amount(record.payments_received),
        "expected_cash": _amount(record.expected_cash),
        "counted_total": _amount(record.counted_total),
    }
    difference = {
        "amount": _amount(record.difference),
        "direction": str(record.direction),
        "reason": record.reason,
    }
    opening = {
        "report": REPORT_KIND,
        "version": LEGACY_REPORT_VERSION if record.tax_included is None else REPORT_VERSION,
        "business_name": store.business_name,
        "currency": str(store.currency),
        "session": _session_reference(record),
        "opened_at": _instant(record.opened_at, shop_tz),
        "opened_by": _display_name(record.opened_by),
        "closed_at": _instant(record.closed_at, shop_tz),
        "closed_by": _display_name(record.closed_by),
        "recounts": int(record.recounts),
        "denomination_set_version": int(record.denomination_set_version),
        "revenue": _amount(revenue),
    }
    if record.tax_included is None:
        # Version 2, exactly as it was written: its keys, its tax-inclusive gross profit.
        return {
            **opening,
            "cogs": _amount(cogs),
            "gross_profit": _amount(quantize_money(revenue - cogs)),
            "takings": takings,
            "cash_walk": cash_walk,
            "difference": difference,
            "generated_at": _instant(record.closed_at, shop_tz),
        }
    tax = quantize_money(record.tax_included)
    net = quantize_money(revenue - tax)
    gross = quantize_money(net - cogs)
    return {
        **opening,
        "sales_tax_included": _amount(tax),
        "net_revenue": _amount(net),
        "discounts_extended": _amount(quantize_money(record.discount_total or _ZERO)),
        "cogs": _amount(cogs),
        "gross_profit": _amount(gross),
        "gross_margin_percent": f"{_share(gross, net):.1f}",
        "takings": takings,
        "cash_walk": cash_walk,
        "kept_float": _amount(record.kept_float),
        "cash_removed": _amount(_cash_removed(record)),
        "difference": difference,
        "categories": [
            {
                "name": str(row.get("name", "")),
                "net_sales": _amount(_decimal(row.get("net_sales"))),
                "cogs": _amount(_decimal(row.get("cogs"))),
                "gross_profit": _amount(_decimal(row.get("gross_profit"))),
            }
            for row in (record.categories or [])
            if isinstance(row, dict)
        ],
        "generated_at": _instant(record.closed_at, shop_tz),
    }


def encode(document: dict[str, Any]) -> bytes:
    """The document's bytes: indented UTF-8 with a trailing newline, stable for one record.

    Byte-identity is the contract (§5.2): the keys are inserted in the documented order, every
    figure is already a string, and `generated_at` comes from the record — so a retry rewrites the
    same file rather than a new one carrying a new stamp.
    """
    return (json.dumps(document, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def report_file(record: CloseRecord) -> str:
    """`close-S-000012.json` — the file's name inside the export directory's
    `reports/accounting/01-raw/` (§5.2)."""
    return f"close-{_session_reference(record)}.json"


def write(record: CloseRecord) -> CloseReportFile | None:
    """Write the accountant's file and record its outcome; never raise (spec §4 step 9, §5.2).

    The caller is `transaction.on_commit`, so the close has already committed: a failure here
    changes nothing about it (ADR 0035 §6). The file goes under the export directory **in force**
    — `backups.export_directory()`, the stored destination or the deployment's setting — into
    `reports/accounting/01-raw/`, created if missing, parents included, through a temporary file
    and `os.replace` so a reader never sees a partial document. The outcome lands on the record's
    one `CloseReportFile` row: `WRITTEN` with the file's name, or `FAILED` with the sentence, which
    is what the screen shows.

    A record with no frozen `cogs` (written before the costs section existed) has no complete
    document to write, so its row is `FAILED` with that sentence rather than a file missing three
    of its documented keys — the same reason `--all` reaches it as a record without a `WRITTEN` row.

    `None` is answered only when even the outcome row could not be written; the exception is logged
    and the close stands, because the operator's session is already posted.
    """
    name = report_file(record)
    target = _reports_directory() / name
    if record.cogs is None:
        return _record(record, CloseReportStatus.FAILED, name, _predates_costs(record))
    try:
        _replace(target, encode(document(record)))
    except Exception as exc:  # the boundary: every write failure is this FAILED row
        return _record(record, CloseReportStatus.FAILED, name, _sentence(target, exc))
    return _record(record, CloseReportStatus.WRITTEN, name, None)


def _reports_directory() -> Path:
    """`<export directory>/reports/accounting/01-raw` — read per call, so a moved destination is
    honoured (§5.2).

    Imported inside the function for the same reason every cross-module call is: this module loads
    no other app's modules, and `close.services` loads this one before `backups`.
    """
    from .backups import export_directory

    return export_directory() / REPORTS_DIRECTORY


def _replace(target: Path, payload: bytes) -> None:
    """Put `payload` at `target` atomically, creating `reports/accounting/01-raw/` if missing.

    The temporary file lives in the same directory as the target, because `os.replace` is only
    atomic within one filesystem, and it is made 0644 before the bytes go in: the accountant's
    agent reads this directory from the host, and a file the shop's own login account cannot read
    is not delivered (deployment.md §3 — a dump lands 0644 for the same reason).

    Only the drop directory is created, parents included, never the export directory above it: a
    missing export directory is the operator's fact to fix — the dump refuses it with its own
    sentence (spec §6) — so the write fails here and says which path it could not reach. Nothing
    else under `reports/` is created: `02-cleaned` … `05-reports` are the accountant's agent's
    stages (K17).
    """
    _make_drop_directory(target.parent)
    descriptor, temporary = tempfile.mkstemp(
        dir=target.parent, prefix=f".{target.name}.", suffix=".tmp"
    )
    try:
        with os.fdopen(descriptor, "wb") as handle:
            os.fchmod(handle.fileno(), 0o644)
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def _make_drop_directory(directory: Path) -> None:
    """Create `directory` and its missing parents below the export directory — never the root.

    `mkdir(parents=True)` would invent the export directory too when it is gone, and that one is
    the operator's to fix: the dump refuses it with its own sentence (spec §6). So the walk starts
    at the export directory and creates only the stages under it — `reports/`,
    `reports/accounting/` and `01-raw/` — so a missing export directory fails on the first step,
    exactly as it did when the drop directory was one level deep.
    """
    from .backups import export_directory

    root = export_directory()
    for part in directory.relative_to(root).parts:
        root = root / part
        root.mkdir(exist_ok=True)


def _record(
    record: CloseRecord,
    status: str,
    filename: str,
    error: str | None,
) -> CloseReportFile | None:
    """Write the outcome on the record's one row, replacing what a retry found there (K8)."""
    try:
        row, _ = CloseReportFile.objects.update_or_create(
            record=record,
            defaults={
                "status": status,
                "filename": filename,
                "error": None if error is None else str(error)[:ERROR_LIMIT],
                "at": dj_timezone.now(),
            },
        )
    except Exception:  # pragma: no cover - the row is the outcome; losing it must not fail a close
        logger.exception("close report file: could not record the outcome for record %s", record.pk)
        return None
    # `update_or_create` does not refresh the reverse one-to-one cache on a record instance the
    # caller already holds, so a retry would leave that instance reading the previous outcome.
    record.report_file = row
    if error is not None:
        logger.warning("close report file %s was not written: %s", filename, error)
    return row


def _sentence(target: Path, exc: Exception) -> str:
    """The reason a failed write records — the path it could not write and the system's words."""
    return f"could not write the accountant's file {target}: {exc}"


def _predates_costs(record: CloseRecord) -> str:
    """The reason a record from before the costs section has no complete document (§5.2)."""
    return (
        f"the close record of {_session_reference(record)} was written before the costs section "
        "existed, so the accountant's file would carry no cost of goods sold"
    )


def _session_reference(record: CloseRecord) -> str:
    """`S-000012` from the record's session — the one sales fact the record names by key."""
    session = record.session
    reference = getattr(session, "reference", None)
    if reference:
        return str(reference)
    return f"S-{int(session.number):06d}"


def _display_name(account: Any) -> str:
    """The account's display name, falling back to its username for a bare fixture user."""
    return str(getattr(account, "display_name", "") or getattr(account, "username", ""))


def _stamp(value: datetime, shop_tz: Any) -> str:
    """One instant on paper: shop-local date, minute and zone abbreviation (PRD §6)."""
    local = dj_timezone.localtime(value, shop_tz)
    return local.strftime("%Y-%m-%d %H:%M %Z")


def _money(value: Decimal, symbol: str) -> str:
    """A 2dp amount with the configured currency symbol, grouped for reading.

    A negative amount carries its sign before the symbol — `-$9.23` for a tax subtracted from
    revenue — because the report prints subtraction rows as the amounts they are.
    """
    amount = quantize_money(value)
    sign = "-" if amount < 0 else ""
    return f"{sign}{symbol}{abs(amount):,.2f}"


def _amount(value: Decimal) -> str:
    """A 2dp money string for the JSON — `"73.50"`, never a number or a symbol (§5.2)."""
    return f"{quantize_money(value):.2f}"


def _instant(value: datetime, shop_tz: Any) -> str:
    """One instant for the JSON: ISO-8601 carrying the shop's offset (§5.2), never a UTC `Z`.

    Whole seconds, as §5.2's example prints them (`2026-12-22T14:35:00+11:00`): a document an
    accountant's agent parses should not need to care about the microsecond a row was written.
    """
    if dj_timezone.is_naive(value):  # a hand-written fixture is UTC rather than a guess
        value = dj_timezone.make_aware(value, UTC)
    return value.astimezone(shop_tz).isoformat(timespec="seconds")


def _decimal(value: Any) -> Decimal:
    """A stored JSON amount back to `Decimal`; absent or unreadable reads as zero."""
    try:
        return Decimal(str(value))
    except TypeError, ValueError, ArithmeticError:
        return _ZERO


def _currency_symbol(code: str) -> str:
    """The configured ISO code's symbol from App Settings' own fixture list (PRD §Dependencies)."""
    from eixnpos.apps.app_settings import services as settings_services

    for choice in settings_services.currency_choices():
        if choice["code"] == code:
            return str(choice["symbol"])
    return f"{code} "


def _method_label(method: str) -> str:
    return _METHOD_LABELS.get(method, method.replace("_", " ").title())


def _logo_data_uri(store: Any) -> str | None:
    """The business logo as an inline data URI, or `None` when App Settings has none.

    Inlining the bytes keeps the PDF self-contained and offline: WeasyPrint neither fetches a
    URL nor resolves `MEDIA_ROOT`. A logo row whose file has gone missing is a logged warning
    and a report without a logo — the document still prints its figures.
    """
    logo = getattr(store, "logo", None)
    name = getattr(logo, "name", "") if logo else ""
    path = getattr(logo, "path", None) if logo else None
    if not name or path is None:
        return None
    try:
        content = Path(path).read_bytes()
    except OSError, ValueError, NotImplementedError:
        logger.warning("close report: logo %r is unreadable; rendering without it", name)
        return None
    media_type = mimetypes.guess_type(name)[0] or "application/octet-stream"
    return f"data:{media_type};base64,{base64.b64encode(content).decode('ascii')}"


__all__ = [
    "LEGACY_REPORT_VERSION",
    "REPORTS_DIRECTORY",
    "REPORT_KIND",
    "REPORT_VERSION",
    "TEMPLATE",
    "document",
    "encode",
    "html",
    "render",
    "report_file",
    "write",
]
