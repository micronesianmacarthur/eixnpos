"""The close report — spec §5: one immutable record, two documents, WeasyPrint and JSON.

Every figure printed or written here comes from `CloseRecord` and its `CloseRecordLine`s. The
module never imports or queries a sales table (decision K3, spec §7 "Coupling"): the
takings-by-method rows, the cash walk, the counted/removed/kept counts, the difference and — in
the costs section — revenue, cost of goods sold and gross profit were all frozen into the record
by `services.commit()`. Rendering or rewriting the same record twice therefore produces the same
figures even after the session, a sale or the denomination set has moved on.

The only reads outside the record are the two facts a document needs and a close cannot own:
the shop's identity — business name, logo, currency and timezone — from App Settings' service,
and the session's number behind the record's `session` foreign key. Neither is a figure and
neither can change the report's arithmetic.

**The PDF (§5.1)** is produced on demand and never stored: `weasyprint.HTML(...).write_pdf()`
with no target returns the bytes (PRD §6, ADR 0008). A renderer failure is a logged exception and
a `500 pdf_render_failed`; an empty or non-PDF buffer is treated the same way, so a caller can
never receive a blank document.

**The accountant's file (§5.2)** is the one document this app writes: `write()` puts
`close-S-000012.json` under the export directory's `reports/` after the close transaction has
committed, through a temporary file and `os.replace`, and records the outcome on the record's
`CloseReportFile` row — `WRITTEN`, or `FAILED` with the sentence. It never raises, because a file
that could not be written must not fail a close that already posted (ADR 0035 §6).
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

from eixnpos.core.money import quantize_money

from .. import errors
from ..models import CloseRecord, CloseReportFile, CloseReportStatus

logger = logging.getLogger(__name__)

#: The one template both the PDF and the summary's print view read (spec §5).
TEMPLATE = "close/report.html"

#: The subdirectory of the export directory the accountant's files live in (spec §5.2, K9). It is
#: inside the volume the owner already copies off the machine, with no setting of its own.
REPORTS_DIRECTORY = "reports"

#: The document's contract (§5.2): `report` names the shape, `version` its generation. A change to
#: a key or its meaning bumps the version, because the accountant's agent reads neither our docs.
REPORT_KIND = "close"
REPORT_VERSION = 1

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


# ------------------------------------------------------------------------ the accountant's file


def document(record: CloseRecord) -> dict[str, Any]:
    """The accountant's JSON document, built from `record` alone — the keys of spec §5.2.

    Every figure is the record's own snapshot (decision K3): the takings rows in their stored
    order, the cash walk's stored components, the signed difference with its direction restated
    and the denomination lines. Money leaves as a 2dp **string** and timestamps as ISO-8601 with
    the shop's offset, so the accountant's agent parses neither a float nor a UTC guess.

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
    return {
        "report": REPORT_KIND,
        "version": REPORT_VERSION,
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
        "cogs": _amount(cogs),
        "gross_profit": _amount(revenue - cogs),
        "takings": [
            {
                "method": str(row.get("method", "")),
                "tendered": _amount(_decimal(row.get("tendered"))),
                "refunded": _amount(_decimal(row.get("refunded"))),
                "net": _amount(_decimal(row.get("net"))),
            }
            for row in record.takings
            if isinstance(row, dict)
        ],
        "cash_walk": {
            "opening_float": _amount(record.opening_float),
            "cash_tendered": _amount(record.cash_tendered),
            "cash_refunded": _amount(record.cash_refunded),
            "payments_received": _amount(record.payments_received),
            "expected_cash": _amount(record.expected_cash),
            "counted_total": _amount(record.counted_total),
        },
        "difference": {
            "amount": _amount(record.difference),
            "direction": str(record.direction),
            "reason": record.reason,
        },
        "denominations": [
            {
                "kind": str(line.kind),
                "label": line.label,
                "value": _amount(line.value),
                "counted_qty": int(line.counted_qty),
                "removed_qty": int(line.removed_qty),
                "kept_qty": int(line.kept_qty),
            }
            for line in record.lines.all()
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
    """`close-S-000012.json` — the file's name inside the export directory's `reports/` (§5.2)."""
    return f"close-{_session_reference(record)}.json"


def write(record: CloseRecord) -> CloseReportFile | None:
    """Write the accountant's file and record its outcome; never raise (spec §4 step 9, §5.2).

    The caller is `transaction.on_commit`, so the close has already committed: a failure here
    changes nothing about it (ADR 0035 §6). The file goes under the export directory **in force**
    — `backups.export_directory()`, the stored destination or the deployment's setting — into
    `reports/`, created if missing, through a temporary file and `os.replace` so a reader never
    sees a partial document. The outcome lands on the record's one `CloseReportFile` row: `WRITTEN`
    with the file's name, or `FAILED` with the sentence, which is what the screen shows.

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
    """`<export directory>/reports` — read per call, so a moved destination is honoured (§5.2).

    Imported inside the function for the same reason every cross-module call is: this module loads
    no other app's modules, and `close.services` loads this one before `backups`.
    """
    from .backups import export_directory

    return export_directory() / REPORTS_DIRECTORY


def _replace(target: Path, payload: bytes) -> None:
    """Put `payload` at `target` atomically, creating `reports/` when it is missing (§5.2).

    The temporary file lives in the same directory as the target, because `os.replace` is only
    atomic within one filesystem, and it is made 0644 before the bytes go in: the accountant's
    agent reads this directory from the host, and a file the shop's own login account cannot read
    is not delivered (deployment.md §3 — a dump lands 0644 for the same reason).

    Only `reports/` is created, never the export directory above it: a missing export directory is
    the operator's fact to fix — the dump refuses it with its own sentence (spec §6) — so the write
    fails here and says which path it could not reach.
    """
    target.parent.mkdir(exist_ok=True)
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
    """A 2dp amount with the configured currency symbol, grouped for reading."""
    return f"{symbol}{quantize_money(value):,.2f}"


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
