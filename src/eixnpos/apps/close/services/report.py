"""The close report PDF — spec §5: one immutable record, one template, WeasyPrint.

Every figure printed here comes from `CloseRecord` and its `CloseRecordLine`s. The module never
imports or queries a sales table (decision K3, spec §7 "Coupling"): the takings-by-method rows,
the cash walk, the counted/removed/kept counts, the difference and — in the costs section —
revenue, cost of goods sold and gross profit were all frozen into the record by `services.commit()`.
Rendering the same record twice therefore prints the same figures even after the session, a sale
or the denomination set has moved on.

The only reads outside the record are the two facts a document needs and a close cannot own:
the shop's identity — business name, logo and currency formatting — from App Settings'
service, and the session's number behind the record's `session` foreign key. Neither is a
figure and neither can change the report's arithmetic.

Nothing is written: `weasyprint.HTML(...).write_pdf()` with no target returns the bytes, so a
report is produced on demand and never stored (PRD §6, ADR 0008). A renderer failure is a logged
exception and a `500 pdf_render_failed`; an empty or non-PDF buffer is treated the same way, so
a caller can never receive a blank document.
"""

from __future__ import annotations

import base64
import logging
import mimetypes
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from django.template.loader import render_to_string
from django.utils import timezone as dj_timezone

from eixnpos.core.money import quantize_money

from .. import errors
from ..models import CloseRecord

logger = logging.getLogger(__name__)

#: The one template both the PDF and the summary's print view read (spec §5).
TEMPLATE = "close/report.html"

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
    """Everything the template prints, already formatted; the template does no arithmetic."""
    from zoneinfo import ZoneInfo

    shop_tz = ZoneInfo(str(store.timezone))
    symbol = _currency_symbol(store.currency)
    direction = str(record.direction)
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
        "takings": [
            {
                "label": _method_label(str(row.get("method", ""))),
                "tendered": _money(_decimal(row.get("tendered")), symbol),
                "refunded": _money(_decimal(row.get("refunded")), symbol),
                "net": _money(_decimal(row.get("net")), symbol),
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
        "difference_word": direction,
        "difference_amount": _money(abs(record.difference), symbol),
        "reason": record.reason or "",
        "show_reason": direction != "BALANCED",
        "lines": [
            {
                "label": line.label,
                "kind": line.get_kind_display(),
                "counted_qty": line.counted_qty,
                "counted_amount": _money(line.value * line.counted_qty, symbol),
                "removed_qty": line.removed_qty,
                "removed_amount": _money(line.value * line.removed_qty, symbol),
                "kept_qty": line.kept_qty,
                "kept_amount": _money(line.value * line.kept_qty, symbol),
            }
            for line in record.lines.all()
        ],
        "generated_at": _stamp(dj_timezone.now(), shop_tz),
    }


def _costs(record: CloseRecord, symbol: str) -> list[dict[str, str]] | None:
    """The costs section — revenue, cost of goods sold, gross profit, in that order (§5.1).

    All three figures come from the record (decision K3): revenue is the stored takings rows'
    `net` summed, the cost is the `cogs` frozen at commit, and the gross profit is the
    difference. `None` when the record carries no `cogs` — a close written before the column
    existed — which omits the section from the document entirely; a closed session that sold
    nothing carries `0.00` and prints zeros (§1).
    """
    if record.cogs is None:
        return None
    revenue = _revenue(record)
    cogs = quantize_money(record.cogs)
    return [
        {"label": "Revenue", "amount": _money(revenue, symbol)},
        {"label": "Cost of goods sold", "amount": _money(cogs, symbol)},
        {"label": "Gross profit", "amount": _money(revenue - cogs, symbol)},
    ]


def _revenue(record: CloseRecord) -> Decimal:
    """The record's takings rows' `net` summed — the revenue the report prints (§5.1)."""
    return quantize_money(
        sum(
            (_decimal(row.get("net")) for row in record.takings if isinstance(row, dict)),
            _ZERO,
        )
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
    """A 2dp amount with the configured currency symbol, grouped for reading."""
    return f"{symbol}{quantize_money(value):,.2f}"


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


__all__ = ["TEMPLATE", "html", "render"]
