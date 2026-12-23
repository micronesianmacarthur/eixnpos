"""Response shapes for the close register's API — the shelf of `/api/close` and `/api/backups`.

The split is the project's: serializers shape output, the services decide. Every field here comes
from a DTO in `close.services` (the attempt, the summary, the record rows, the backup runs) — none
of these classes computes a total, a difference or a filename of its own, so the screen, a script
and a test read the same numbers.

Two conventions come from `docs/spec/README.md`:

* §3 — money is a 2dp string (`core.money.MoneyField`), never a JSON number. A missing amount stays
  `null`. Quantities are whole numbers here, because the count sheet counts notes, not grams.
* §4 — timestamps are ISO-8601 with the **shop offset** applied, so the frontend never converts.

`AttemptSerializer` is the blind half of the surface. `AttemptView` carries no expected figure, no
difference and no direction (close spec §7 "Step 1 blind"), and this serializer adds no field of its
own — a client cannot show what the server never sent. `SummarySerializer` is the other half: the
same session's cash walk with the figure revealed once step 2 is saved.
"""

from __future__ import annotations

from datetime import UTC

from django.utils import timezone
from rest_framework import serializers

from eixnpos.core.money import MoneyField


class ShopDateTimeField(serializers.DateTimeField):
    """ISO-8601 with the shop offset applied (spec/README §4).

    DRF's own field renders in the process timezone, which is UTC by convention — right for
    storage, wrong for a screen that must not convert. A naive value can only come from a
    hand-written fixture, so it is read as UTC rather than guessed.
    """

    def to_representation(self, value):
        if value is None:
            return None
        # Function-local so this module never imports another app's modules at load (README §2.1).
        from eixnpos.apps.app_settings.services import shop_tz

        if timezone.is_naive(value):
            value = timezone.make_aware(value, UTC)
        return value.astimezone(shop_tz()).isoformat()


# ------------------------------------------------------------------------- the sheet and the entry


class SheetRowSerializer(serializers.Serializer):
    """One denomination of the count sheet (PRD §2, §18): what the row draws and its order."""

    id = serializers.IntegerField()
    label = serializers.CharField()
    kind = serializers.CharField()
    value = MoneyField()
    display_order = serializers.IntegerField()


class SessionRowSerializer(serializers.Serializer):
    """A session as the register lists it: open with its takings, closed from its record.

    `ref` is the public number (`S-000012`), the same key the session bar and Sales Manager use.
    `sales_count`/`revenue` and `age_minutes` are null for a posted session: the closed state
    reads the record's counted and expected figures instead (decision K3).
    """

    id = serializers.IntegerField()
    ref = serializers.CharField(source="reference")
    state = serializers.CharField()
    opened_by_id = serializers.IntegerField()
    opened_by = serializers.CharField()
    opened_at = ShopDateTimeField()
    age_minutes = serializers.IntegerField(allow_null=True)
    opening_float = MoneyField()
    sales_count = serializers.IntegerField(allow_null=True)
    revenue = MoneyField(allow_null=True)


class RecordRowSerializer(serializers.Serializer):
    """One close record: the session's times and names, the floats, the walk and the difference.

    Everything is the record's stored snapshot (PRD §5), including the signed difference and its
    direction restated — "SHORT 3.45" reads correctly without the client re-deriving a sign.
    `report_filename` is `close-S-000012.pdf`, the name the PDF route serves (PRD §6).

    `report_file_error` is the accountant's JSON file's failure sentence, or `null` when it was
    written — the closed state and the closed-session row show it only when it is set (spec §5.2,
    frontend §7 "a failed side-effect says so"). It rides every route that answers a record: the
    entry read, one session's detail, the history page and the commit response.
    """

    id = serializers.IntegerField()
    session_id = serializers.IntegerField()
    ref = serializers.CharField(source="reference")
    opened_at = ShopDateTimeField()
    opened_by_id = serializers.IntegerField()
    opened_by = serializers.CharField()
    closed_at = ShopDateTimeField()
    closed_by_id = serializers.IntegerField()
    closed_by = serializers.CharField()
    opening_float = MoneyField()
    counted_total = MoneyField()
    kept_float = MoneyField()
    expected_cash = MoneyField()
    difference = MoneyField()
    direction = serializers.CharField()
    reason = serializers.CharField(allow_null=True)
    recounts = serializers.IntegerField()
    report_filename = serializers.CharField()
    report_file_error = serializers.CharField(allow_null=True)


class RecordPageSerializer(serializers.Serializer):
    """One page of close records in the shared `§6` shape (README §6)."""

    count = serializers.IntegerField()
    page = serializers.IntegerField()
    page_size = serializers.IntegerField()
    pages = serializers.IntegerField()
    results = RecordRowSerializer(many=True)


class RegisterSerializer(serializers.Serializer):
    """PRD §1's entry payload: the open session, the sheet's denominations and the closed page.

    `open` is null when the shop is not trading — the blocking state, not an error (PRD §1). The
    denominations come with the entry read so the count sheet is drawn from reference data without
    a second round-trip (PRD §18).
    """

    open = SessionRowSerializer(allow_null=True)
    denominations = SheetRowSerializer(many=True)
    closed = RecordPageSerializer()


class AttemptStatusSerializer(serializers.Serializer):
    """Where a session's draft close stands, without creating one (PRD §8)."""

    step = serializers.IntegerField()
    recounts = serializers.IntegerField()
    started_by_id = serializers.IntegerField()
    started_by = serializers.CharField()
    started_at = ShopDateTimeField()


class SessionDetailSerializer(serializers.Serializer):
    """One session's close detail: its row, its record once posted, and what it offers.

    `can_close` is the fact PRD acceptance 2 turns on: an open session may be closed, a posted one
    may not. `record` (and with it `report_filename`) is present exactly when the session is posted.
    """

    session = SessionRowSerializer()
    record = RecordRowSerializer(allow_null=True)
    attempt = AttemptStatusSerializer(allow_null=True)
    can_close = serializers.BooleanField()


class SuggestedFloatSerializer(serializers.Serializer):
    """Sales' opening-float prefill: the last close's kept float, or 0.00 before the first close."""

    suggested_float = MoneyField()


# --------------------------------------------------------------------------------- the attempt


class RemovalProposalLineSerializer(serializers.Serializer):
    """One line of the largest-first removal proposal (PRD §3) — a suggestion, never a check."""

    denomination_id = serializers.IntegerField()
    label = serializers.CharField()
    kind = serializers.CharField()
    value = MoneyField()
    qty = serializers.IntegerField()
    amount = MoneyField()


class AttemptSerializer(serializers.Serializer):
    """Steps 1 and 2: the attempt's own numbers, and deliberately nothing else (PRD §2, §UI).

    There is no expected figure, difference or direction here, and there must never be: the
    server's blind count is only blind if the response is. `keep_float` is the stored one from
    step 2, else the session's opening float — the prefill PRD §3 asks for — and `proposal` is the
    largest-first breakdown for it.
    """

    session_id = serializers.IntegerField()
    ref = serializers.CharField(source="session_reference", allow_null=True)
    step = serializers.IntegerField()
    recounts = serializers.IntegerField()
    started_by_id = serializers.IntegerField()
    started_by = serializers.CharField()
    started_at = ShopDateTimeField()
    started_by_another_user = serializers.BooleanField()
    opening_float = MoneyField()
    counted = serializers.DictField(child=serializers.IntegerField())
    counted_total = MoneyField()
    keep_float = MoneyField()
    removed = serializers.DictField(child=serializers.IntegerField())
    removed_total = MoneyField()
    kept_total = MoneyField()
    removal_target = MoneyField()
    proposal = RemovalProposalLineSerializer(many=True)


class MethodTakingsRowSerializer(serializers.Serializer):
    """One method's takings in the summary (PRD §4.1); non-cash is informational only."""

    method = serializers.CharField()
    tendered = MoneyField()
    refunded = MoneyField()
    net = MoneyField()
    count = serializers.IntegerField()
    informational = serializers.BooleanField()


class DenominationLineSerializer(serializers.Serializer):
    """One row of the summary's denomination table: counted, removed and kept (PRD §4.1)."""

    denomination_id = serializers.IntegerField()
    label = serializers.CharField()
    kind = serializers.CharField()
    value = MoneyField()
    counted_qty = serializers.IntegerField()
    removed_qty = serializers.IntegerField()
    kept_qty = serializers.IntegerField()
    counted_amount = MoneyField()
    removed_amount = MoneyField()
    kept_amount = MoneyField()


class SummarySerializer(serializers.Serializer):
    """Step 3: the cash walk, takings by method and the denomination table (PRD §4.1).

    The expected figure appears here for the first time, with the counted total carried through
    unadjusted and the difference shown as `counted - expected` (PRD §10). `as_of` is the instant
    the payments window closed, so at matching commit and summary agree.
    """

    session_id = serializers.IntegerField()
    ref = serializers.CharField(source="session_reference", allow_null=True)
    opened_at = ShopDateTimeField()
    opened_by = serializers.CharField()
    step = serializers.IntegerField()
    recounts = serializers.IntegerField()
    opening_float = MoneyField()
    cash_tendered = MoneyField()
    cash_refunded = MoneyField()
    payments_received = MoneyField()
    payments_count = serializers.IntegerField()
    expected_cash = MoneyField()
    counted_total = MoneyField()
    difference = MoneyField()
    direction = serializers.CharField()
    takings = MethodTakingsRowSerializer(many=True)
    denominations = DenominationLineSerializer(many=True)
    as_of = ShopDateTimeField()


# ------------------------------------------------------------------------------------- backups


class BackupRunSerializer(serializers.Serializer):
    """One backup run as the list, the close prompt and the dashboard card render it (§6).

    `triggered_by` is null for the nightly run nobody signed for (ADR 0009); `size_bytes`,
    `finished_at` and `error` are null on the states that do not have them yet.
    """

    id = serializers.IntegerField()
    started_at = ShopDateTimeField()
    finished_at = ShopDateTimeField(allow_null=True)
    status = serializers.CharField()
    size_bytes = serializers.IntegerField(allow_null=True)
    filename = serializers.CharField()
    trigger_source = serializers.CharField()
    triggered_by_id = serializers.IntegerField(allow_null=True)
    triggered_by = serializers.CharField(allow_null=True)
    error = serializers.CharField(allow_null=True)


class BackupPageSerializer(serializers.Serializer):
    """One page of backup runs in the shared `§6` shape (README §6)."""

    count = serializers.IntegerField()
    page = serializers.IntegerField()
    page_size = serializers.IntegerField()
    pages = serializers.IntegerField()
    results = BackupRunSerializer(many=True)


class BackupExportSerializer(serializers.Serializer):
    """A verified export: the file that was re-read and the SHA-256 it was proven to carry (K5)."""

    run_id = serializers.IntegerField()
    filename = serializers.CharField()
    size_bytes = serializers.IntegerField()
    sha256 = serializers.CharField()


class BackupDestinationSerializer(serializers.Serializer):
    """The export directory in force and where it came from (close spec §6, app-settings §6.3).

    `source` is `DEFAULT` while the deployment's `BACKUP_EXPORT_DIR` is in force and `STORED` once
    an admin saved this one; the panel says which rather than guessing. `updated_at` and
    `updated_by` are null on the default — nobody has changed anything yet.
    """

    path = serializers.CharField()
    source = serializers.CharField()
    updated_at = ShopDateTimeField(allow_null=True)
    updated_by = serializers.CharField(allow_null=True)


class BackupFileSerializer(serializers.Serializer):
    """One dump in the export directory: name, size, when it was written and its SHA-256 (§6).

    The restore panel's list (app-settings PRD §6.6). The hash is the server's, of the bytes on
    disk, because the point of showing it is that an operator can compare the file with the copy
    kept off the machine before choosing it to restore (ADR 0030).
    """

    name = serializers.CharField()
    size_bytes = serializers.IntegerField()
    modified_at = ShopDateTimeField()
    sha256 = serializers.CharField()


class BackupFileListSerializer(serializers.Serializer):
    """The dumps the restore may pick from, newest first — a plain list, not a page (§6).

    The export directory is a volume an operator prunes by hand (ADR 0030, 30 days), not a table
    that grows without bound, so paging it would only hide a file somebody is looking for.
    """

    files = BackupFileSerializer(many=True)


class RestoreStatusSerializer(serializers.Serializer):
    """One restore, as the panel polls it — and as the POST answers it (§6, ADR 0033).

    `state` is `IDLE` before the first restore, then `RUNNING`, `SUCCEEDED` or `FAILED`.
    `maintenance` is the trading gate and is deliberately *not* `state == RUNNING`: a failed load
    leaves it on (ADR 0033 §5), so the screen can say both "this attempt failed" and "the shop is
    still closed". `sale_count`/`last_sale_number` are the verified figures — the moment the shop
    returns to — and are null until a load has succeeded. `error` names the safety dump on a
    failure, which is the sentence the operator acts on.
    """

    state = serializers.CharField()
    maintenance = serializers.BooleanField()
    filename = serializers.CharField(allow_null=True)
    started_at = ShopDateTimeField(allow_null=True)
    finished_at = ShopDateTimeField(allow_null=True)
    safety_dump = serializers.CharField(allow_null=True)
    sha256 = serializers.CharField(allow_null=True)
    size_bytes = serializers.IntegerField(allow_null=True)
    actor = serializers.CharField(allow_null=True)
    error = serializers.CharField(allow_null=True)
    sale_count = serializers.IntegerField(allow_null=True)
    last_sale_number = serializers.IntegerField(allow_null=True)


__all__ = [
    "AttemptSerializer",
    "AttemptStatusSerializer",
    "BackupDestinationSerializer",
    "BackupExportSerializer",
    "BackupFileListSerializer",
    "BackupFileSerializer",
    "BackupPageSerializer",
    "BackupRunSerializer",
    "DenominationLineSerializer",
    "MethodTakingsRowSerializer",
    "RecordPageSerializer",
    "RecordRowSerializer",
    "RegisterSerializer",
    "RemovalProposalLineSerializer",
    "RestoreStatusSerializer",
    "SessionDetailSerializer",
    "SessionRowSerializer",
    "SheetRowSerializer",
    "ShopDateTimeField",
    "SuggestedFloatSerializer",
    "SummarySerializer",
]
