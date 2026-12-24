"""The close tables: denominations, the disposable attempt, the immutable record and backups.

`docs/spec/close.md` §1 fixes these columns; the PRD's "Data and audit requirements" fixes what
must be immutable. The conventions they inherit are docs/spec/README.md §3 (money
`DECIMAL(12,2)`, quantities are integers) and §7 (audit tables).

Four shapes of ownership, enforced here rather than left to a service to remember:

- `Denomination` is **reference data**: the US set is seeded by a data migration and administered
  in Django admin in v1 (PRD §Non-goals, §Data). `version` is what `CloseRecord`'s
  `denomination_set_version` names, so a report rendered years later knows which sheet produced
  it.
- `CloseAttempt` is a **draft** and is disposable: one row per session, written on every step,
  deleted on commit, on discard or after 24 hours of inactivity (spec §3).
- `CloseRecord` and `CloseRecordLine` are **written once and never again**: a close is the
  immutability boundary (PRD §5 "never edited, never deleted"), so they refuse `save()` on an
  existing row, `delete()`, and the queryset writes that would skip both — the admin registers
  them read-only on top of that.
- `CloseReportFile` is the *other* half of a close: the accountant's JSON file's outcome, one row
  per record, rewritten by a retry. It is a separate table because a file's fate is not a close
  fact and the record it describes may never be edited (close spec §8 K8).
- `BackupRun` is operational history: it starts `RUNNING` and is finished in place. "One run at a
  time" is `running_marker`, a stored generated column carrying `1` only while the row is
  `RUNNING`, with a unique index over it — MySQL has no partial unique index (README §1,
  decision K4). Repeated `NULL`s do not collide, so any number of finished runs coexist with at
  most one running one. `BackupAuditEntry` is its trail: the run records the dump, that table
  records the copies taken out of the export directory (§6.3).

Nothing here imports another app's models: `sales.TradingSession` and the signed-in account are
string references, and a reference is data, not behaviour (README §2.1 rule 1).
"""

from __future__ import annotations

from typing import Any, ClassVar

from django.conf import settings
from django.db import models
from django.utils import timezone

from eixnpos.core.audit import AuditBase


class DenominationKind(models.TextChoices):
    """The sheet's two rows kinds, in the order the count sheet draws them (PRD §2)."""

    COIN = "COIN", "Coin"
    BILL = "BILL", "Bill"


class CloseStep(models.IntegerChoices):
    """The three steps of the register (spec §3): count, remove, preview."""

    COUNT = 1, "Count"
    REMOVE = 2, "Remove"
    PREVIEW = 3, "Preview"


class Direction(models.TextChoices):
    """How the drawer sits against expected cash (PRD §4.1, §Definition "Difference")."""

    OVER = "OVER", "Over"
    SHORT = "SHORT", "Short"
    BALANCED = "BALANCED", "Balanced"


class BackupStatus(models.TextChoices):
    """A dump's lifecycle; only `RUNNING` may exist once at a time (spec §6, decision K4)."""

    RUNNING = "RUNNING", "Running"
    SUCCEEDED = "SUCCEEDED", "Succeeded"
    FAILED = "FAILED", "Failed"


class CloseReportStatus(models.TextChoices):
    """The accountant's file's fate for one record — written, or failed with its reason (§5.2)."""

    WRITTEN = "WRITTEN", "Written"
    FAILED = "FAILED", "Failed"


class CloseRecordImmutable(RuntimeError):
    """A written close record is append-only; a write to one is a programming error.

    Raised by the instance and queryset write paths. Not a validation error: nothing an
    operator types can make a close record editable, so a caller that hits this has a bug, not
    bad input (PRD §5, §Data and audit requirements).
    """


class CloseRecordQuerySet(models.QuerySet):
    """A queryset that can read and insert but never rewrite a closed register.

    `save()` guards an existing instance; `update()`, `bulk_update()` and `delete()` would
    change rows without ever calling it, so they raise here too. Creation is untouched, so
    `create()` and `bulk_create()` still work.
    """

    def update(self, **kwargs: Any) -> int:
        raise CloseRecordImmutable("close records are append-only: QuerySet.update() is refused")

    def bulk_update(self, objs: Any, fields: Any, batch_size: int | None = None) -> int:
        raise CloseRecordImmutable("close records are append-only: bulk_update() is refused")

    def delete(self) -> tuple[int, dict[str, int]]:
        raise CloseRecordImmutable("close records are append-only: QuerySet.delete() is refused")


class ImmutableCloseRecord(models.Model):
    """A table written once: insert is allowed, update and delete are not (spec §1)."""

    objects = CloseRecordQuerySet.as_manager()

    class Meta:
        abstract = True

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Insert a new row; refuse to update a written one. A correction is impossible."""
        if not self._state.adding:
            raise CloseRecordImmutable(
                f"{type(self).__name__} is append-only: save() cannot update a written row"
            )
        super().save(*args, **kwargs)

    def delete(self, *args: Any, **kwargs: Any) -> None:
        """Refuse: there is no delete path for a close record, including the Django admin."""
        raise CloseRecordImmutable(f"{type(self).__name__} is append-only: delete() is refused")


class Denomination(models.Model):
    """One coin or note in the configured set (spec §1, PRD §Definition "Denomination").

    Reference data, not code: the sheet is built from these rows (PRD §18 "No currency or
    denomination hardcoding"), so swapping the set changes the screens without a change here.
    `display_order` carries coins before bills and largest-last within each kind — the seed
    migration's ordering is the one the sheet draws. `(value, kind)` is unique because the US set
    legitimately holds a $1 coin next to a $1 bill and nothing else may repeat. `version` is
    bumped when a row's face changes; a close record snapshots the set's maximum so a report can
    say which sheet it was counted against.
    """

    value = models.DecimalField(
        max_digits=12, decimal_places=2, help_text="Money, 2dp: the denomination's face value."
    )
    label = models.CharField(
        max_length=32, help_text="How the row reads on the count sheet, e.g. `25¢` or `$20`."
    )
    kind = models.CharField(
        max_length=8, choices=DenominationKind.choices, help_text="`COIN` or `BILL`."
    )
    display_order = models.PositiveIntegerField(
        help_text="Sort key for the sheet; the seeded set puts coins first (PRD §2)."
    )
    is_active = models.BooleanField(
        default=True,
        help_text="Inactive rows stay in history but are not offered on a new count (PRD §7).",
    )
    version = models.PositiveIntegerField(
        default=1,
        help_text="Bumped when the row's face changes; snapshotted by `CloseRecord` (PRD §5).",
    )

    class Meta:
        verbose_name = "denomination"
        verbose_name_plural = "denominations"
        ordering = ("display_order", "pk")
        constraints: ClassVar[list[models.BaseConstraint]] = [
            # §1: a $1 coin and a $1 bill are two rows; nothing else may repeat.
            models.UniqueConstraint(
                fields=["value", "kind"], name="close_denomination_value_kind_uq"
            ),
            models.CheckConstraint(
                condition=models.Q(value__gt=0), name="close_denomination_value_positive_ck"
            ),
        ]

    def __str__(self) -> str:
        return self.label


class CloseAttempt(models.Model):
    """A saved, resumable close for one session — a draft, not a document (spec §1, §3).

    One row per session: the register keeps the operator's quantities in `payload` so a
    half-finished count survives a refresh or a different device (PRD §8). `step` only moves
    forward except for a recount, which returns to step 1 preserving the quantities (PRD §4.3).
    `keep_float` is null until step 2 writes it. `updated_at` is what the 24-hour staleness read
    measures, so nothing has to keep a separate clock true.
    """

    session = models.OneToOneField(
        "sales.TradingSession",
        on_delete=models.CASCADE,
        related_name="close_attempt",
        help_text="The session being closed; one attempt per session (PRD §8).",
    )
    started_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="+",
        help_text="The account that started the attempt; a second user is told who (PRD §8).",
    )
    step = models.PositiveSmallIntegerField(
        choices=CloseStep.choices,
        default=CloseStep.COUNT,
        help_text="The furthest step reached: 1 count, 2 remove, 3 preview (spec §3).",
    )
    keep_float = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Money, 2dp: the float kept for tomorrow; null until step 2 writes it.",
    )
    recounts = models.PositiveIntegerField(
        default=0, help_text="How many times the operator went back to step 1 (PRD §4.3)."
    )
    payload = models.JSONField(
        default=dict,
        help_text=(
            '`{denomination_id: qty}` counted, plus `{"removed": {…}}` from step 2 (decision K1).'
        ),
    )
    updated_at = models.DateTimeField(
        auto_now=True, help_text="When the draft last changed, UTC; 24-hour staleness (PRD §8)."
    )

    class Meta:
        verbose_name = "close attempt"
        verbose_name_plural = "close attempts"
        ordering = ("-updated_at",)
        constraints: ClassVar[list[models.BaseConstraint]] = [
            # spec §3: the three steps only; a fourth state is a bug, not data.
            models.CheckConstraint(
                condition=models.Q(step__gte=1) & models.Q(step__lte=3),
                name="close_attempt_step_range_ck",
            ),
        ]

    def __str__(self) -> str:
        return f"attempt on {self.session_id} at step {self.step}"


class CloseRecord(ImmutableCloseRecord):
    """The immutable result of one close — the report regenerates from this row alone (PRD §5).

    Every figure is stored, not recomputed: the cash walk's components, the denomination set's
    version and the difference all belong to the moment of posting, and regenerating the PDF
    years later must produce the same numbers (decision K3). `direction` is stored with the
    amount because "SHORT 3.45" reads correctly in the negative and a client that only sees the
    signed number can render the wrong sentence. `takings` snapshots the revenue view —
    tendered, refunded and net per method — because PRD §5 lists "takings by method" as part of
    the record, and the report may not read a sale to rebuild it.

    `opened_by`/`opened_at` snapshot the session's opener so the record can describe the session
    without reading a sales table; the FK is `PROTECT` because a session named by a close record
    must never disappear.

    `cogs` freezes the session's cost of goods sold at commit (ADR 0035 §1), so the report's
    revenue, cost and gross profit all come from this row. It is `NULL` on a record written
    before the column existed — the PDF then prints no costs section — and `0.00` on a closed
    session that sold nothing; the two read differently on purpose (close spec §1, §5.1).

    The ADR 0037 block is frozen beside it: the activity counts (`sales_count`, `void_count`,
    `return_count`), `tax_included`, `discount_total` and the `categories` summary, so the
    report's activity strip, costs section and category page are all the record's own figures.
    Every one of them is `NULL` on a record written before the decision, and the report then omits
    what it cannot draw (§5.1, §5.2).
    """

    session = models.OneToOneField(
        "sales.TradingSession",
        on_delete=models.PROTECT,
        related_name="close_record",
        help_text="The session this close posted; one record per session (PRD §5).",
    )
    opened_at = models.DateTimeField(help_text="When the session opened, UTC (snapshot).")
    opened_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="+",
        help_text="The account that opened the session (snapshot).",
    )
    closed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="+",
        help_text="The account that closed it (PRD §17: the operator and closer are recorded).",
    )
    closed_at = models.DateTimeField(help_text="When it closed, UTC; the same instant is posted.")
    opening_float = models.DecimalField(
        max_digits=12, decimal_places=2, help_text="Money, 2dp: the float declared at open."
    )
    counted_total = models.DecimalField(
        max_digits=12, decimal_places=2, help_text="Money, 2dp: the step-1 count's total (PRD §10)."
    )
    kept_float = models.DecimalField(
        max_digits=12, decimal_places=2, help_text="Money, 2dp: `counted_total - removed`."
    )
    cash_tendered = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        help_text="Money, 2dp: cash tenders in the session, net of voids (close spec §2).",
    )
    cash_refunded = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        help_text="Money, 2dp: cash refunded by voids and returns in the session.",
    )
    payments_received = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        help_text="Money, 2dp: cash paid against customer accounts in the session.",
    )
    expected_cash = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        help_text="Money, 2dp: float + tenders - refunds + payments.",
    )
    difference = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        help_text="Money, 2dp: `counted_total - expected_cash`, signed; never adjusted (PRD §10).",
    )
    direction = models.CharField(
        max_length=8,
        choices=Direction.choices,
        help_text="`OVER`, `SHORT` or `BALANCED` — the sign restated for the report (PRD §4.1).",
    )
    reason = models.CharField(  # noqa: DJ001 - "no reason" is not the empty string
        max_length=500,
        null=True,
        blank=True,
        help_text="Required when the difference is non-zero (PRD §4.3); null when balanced.",
    )
    recounts = models.PositiveIntegerField(
        help_text="How many times the operator recounted before closing (PRD §5)."
    )
    takings = models.JSONField(
        default=list,
        help_text=(
            "Takings by method at close, as an ordered list of "
            '`{"method", "tendered", "refunded", "net", "count"}` with money as 2dp strings; '
            "PRD §5's 'takings by method' snapshot, so the report never reads a sale (K3)."
        ),
    )
    denomination_set_version = models.PositiveIntegerField(
        help_text="The highest `Denomination.version` the sheet was built from (PRD §5).",
    )
    cogs = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        help_text=(
            "Money, 2dp: the session's cost of goods sold, frozen at commit (ADR 0035 §1); "
            "null on a record written before the costs section existed (close spec §5.1)."
        ),
    )
    sales_count = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text=(
            "How many sales the session rung up, frozen at commit (ADR 0037); null on a record "
            "written before it."
        ),
    )
    void_count = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="How many of them were voided, frozen at commit (ADR 0037); null before it.",
    )
    return_count = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text=(
            "How many returns were posted into the session, frozen at commit (ADR 0037); null "
            "before it."
        ),
    )
    tax_included = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        help_text=(
            "Money, 2dp: the sales tax included in the session's net takings, frozen at commit "
            "(ADR 0037); null on a record written before it."
        ),
    )
    discount_total = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        help_text=(
            "Money, 2dp: the discounts the session extended on its non-voided sales, frozen at "
            "commit (ADR 0037); null on a record written before it."
        ),
    )
    categories = models.JSONField(
        null=True,
        blank=True,
        default=None,
        help_text=(
            "The category summary at close, as an ordered list of "
            '`{"name", "units", "net_sales", "cogs", "gross_profit"}` with money as 2dp strings '
            "and units as a 3dp string (ADR 0037); null on a record written before it."
        ),
    )

    class Meta:
        verbose_name = "close record"
        verbose_name_plural = "close records"
        ordering = ("-closed_at", "-pk")
        indexes: ClassVar[list[models.Index]] = [
            # The closed-session list reads newest-first; `session` carries Django's own FK index.
            models.Index(fields=["closed_at", "id"], name="close_record_closed_at_id"),
        ]

    def __str__(self) -> str:
        return f"close of {self.session_id}"


class CloseRecordLine(ImmutableCloseRecord):
    """One denomination's line on a close record: counted, removed and kept (PRD §5).

    The label, the value and the kind are **snapshots**: the sheet that produced the close may
    be renamed, re-valued or deactivated in admin later, and the report must still print what
    the operator counted (decision K3).
    """

    record = models.ForeignKey(
        CloseRecord,
        on_delete=models.PROTECT,
        related_name="lines",
        help_text="The close record this line belongs to.",
    )
    kind = models.CharField(
        max_length=8,
        choices=DenominationKind.choices,
        help_text="`COIN` or `BILL`, as the sheet drew it (snapshot).",
    )
    label = models.CharField(max_length=32, help_text="The denomination's label (snapshot).")
    value = models.DecimalField(
        max_digits=12, decimal_places=2, help_text="Money, 2dp: the face value (snapshot)."
    )
    counted_qty = models.PositiveIntegerField(help_text="Whole notes/coins counted in step 1.")
    removed_qty = models.PositiveIntegerField(help_text="Whole notes/coins removed in step 2.")
    kept_qty = models.PositiveIntegerField(help_text="`counted_qty - removed_qty`.")

    class Meta:
        verbose_name = "close record line"
        verbose_name_plural = "close record lines"
        ordering = ("pk",)

    def __str__(self) -> str:
        return f"{self.counted_qty} x {self.label}"


class CloseReportFile(models.Model):
    """The accountant's JSON file's outcome for one close record (spec §1, §5.2).

    One row per record, written after the close transaction commits, and deliberately **not**
    immutable: a retry rewrites this row, which is why a file's fate is not a column on the close
    record (decision K8). `WRITTEN` carries the file's name and no error; `FAILED` carries the
    sentence the write raised, so the closed screen and the closed-session row can show why
    (`RecordRowSerializer.report_file_error`) and say nothing when the file was written.
    """

    record = models.OneToOneField(
        CloseRecord,
        on_delete=models.PROTECT,
        related_name="report_file",
        help_text="The close record this file describes; one row per record (spec §1).",
    )
    status = models.CharField(
        max_length=16,
        choices=CloseReportStatus.choices,
        help_text="`WRITTEN`, or `FAILED` with the reason in `error` (spec §5.2).",
    )
    filename = models.CharField(
        max_length=255,
        help_text=(
            "`close-S-000012.json` — the name inside the export directory's "
            "`reports/accounting/01-raw/`."
        ),
    )
    error = models.TextField(  # noqa: DJ001 - "no error" is not the empty string
        null=True, blank=True, help_text="Why the write failed, as text; null when written."
    )
    at = models.DateTimeField(
        default=timezone.now, help_text="When the outcome was last written, UTC."
    )

    class Meta:
        verbose_name = "close report file"
        verbose_name_plural = "close report files"
        ordering = ("-at", "-pk")

    def __str__(self) -> str:
        return f"{self.filename} ({self.status})"


class BackupRun(models.Model):
    """One database dump and its outcome — operational history, never on the close record.

    ADR 0009 makes the backup a `BackupRun` row so the dashboard can answer "did last night's
    backup work" without a log reader. It is not immutable: it starts `RUNNING` and is finished
    in place. `running_marker` is the database's "one run at a time" (decision K4), the same
    generated-column trick as the session's `open_guard`.
    """

    started_at = models.DateTimeField(default=timezone.now, help_text="When the dump started, UTC.")
    finished_at = models.DateTimeField(
        null=True, blank=True, help_text="When it ended, UTC; null while `RUNNING`."
    )
    status = models.CharField(
        max_length=16,
        choices=BackupStatus.choices,
        default=BackupStatus.RUNNING,
        help_text="`RUNNING` until the command exits, then `SUCCEEDED` or `FAILED` (spec §6).",
    )
    size_bytes = models.BigIntegerField(
        null=True, blank=True, help_text="The written file's size; null until it finishes."
    )
    filename = models.CharField(
        max_length=255, help_text="The dump's file name in the configured export directory."
    )
    triggered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        help_text="The account that asked for it; null for a system-triggered run.",
    )
    trigger_source = models.CharField(
        max_length=32,
        help_text="What asked for the dump: the API's `source` string, e.g. `manual` or `close`.",
    )
    error = models.TextField(  # noqa: DJ001 - "no error" is not the empty string
        null=True, blank=True, help_text="Why it failed, as text; null on success."
    )
    running_marker = models.GeneratedField(
        expression=models.Case(
            models.When(status=BackupStatus.RUNNING, then=models.Value(1)),
            default=models.Value(None, output_field=models.IntegerField(null=True)),
            output_field=models.IntegerField(null=True),
        ),
        output_field=models.IntegerField(null=True),
        db_persist=True,
        help_text=(
            "1 while `RUNNING`, NULL otherwise — the unique index behind one run at a time "
            "(decision K4)."
        ),
    )

    class Meta:
        verbose_name = "backup run"
        verbose_name_plural = "backup runs"
        ordering = ("-started_at", "-pk")
        constraints: ClassVar[list[models.BaseConstraint]] = [
            # spec §6, decision K4: at most one `RUNNING` row, enforced by the database.
            models.UniqueConstraint(
                fields=["running_marker"], name="close_backuprun_running_marker_uq"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.filename} ({self.status})"


class BackupAuditEntry(AuditBase):
    """One immutable line of a backup's history — who took a copy and what they took (spec §6).

    The `BackupRun` row is the record of the dump itself (ADR 0009), so this table exists for the
    one act that row cannot describe: a *copy* leaving the export directory. App Settings §6.3
    requires an export to be audited with the actor, the approving supervisor (when there is one)
    and the file's name, size and hash, and §6.4 makes a cashier's copy the same second-person
    rule as an override. The app that owns `BackupRun` therefore owns its trail, exactly as
    `CloseAuditEntry` exists beside the session it describes.

    Written as rows keyed by fact — `filename`, `size_bytes`, `sha256`, and `approved_by` when a
    supervisor signed — rather than one blob, so the history reads as the facts it records
    (README §7).
    """

    subject = models.ForeignKey(
        BackupRun,
        on_delete=models.PROTECT,
        related_name="audit_entries",
        help_text="The run whose file was exported or downloaded; PROTECT keeps the trail.",
    )

    class Meta:
        verbose_name = "backup audit entry"
        verbose_name_plural = "backup audit entries"
        ordering = ("-at", "-pk")


class BackupDestination(models.Model):
    """The one stored export directory, when an admin has overridden the deployment's (spec §6).

    A missing row means "use `settings.BACKUP_EXPORT_DIR`", so a fresh install needs no seed and
    the environment value stays the default for it (app-settings PRD §6.3). The row is a
    singleton guarded by `CHECK (id = 1)`, exactly like `StoreSettings` (decision A1): the schema,
    not a service, is what keeps there being one. It lives in `close` because this app owns
    backups; nothing in `app_settings` writes it (spec §6).
    """

    # A plain column, not an `AutoField`: MySQL refuses a CHECK constraint that refers to an
    # auto-increment column (error 3818), and `CHECK (id = 1)` is the singleton's rule.
    id = models.PositiveSmallIntegerField(
        primary_key=True,
        editable=False,
        help_text="Always 1; the singleton CHECK constraint is the rule.",
    )
    path = models.CharField(
        max_length=1024,
        help_text="Absolute POSIX path the dump writes to; tested before it is stored (PRD §6.3).",
    )
    updated_at = models.DateTimeField(auto_now=True, help_text="When an admin last saved it, UTC.")
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="+",
        help_text="The admin who saved it; PROTECT keeps the record of who moved the backups.",
    )

    class Meta:
        verbose_name = "backup destination"
        verbose_name_plural = "backup destination"
        constraints: ClassVar[list[models.BaseConstraint]] = [
            # The singleton is the schema's job, not the service's (spec §6, decision A1).
            models.CheckConstraint(
                condition=models.Q(id=1), name="close_backupdestination_singleton_ck"
            ),
        ]

    def __str__(self) -> str:
        return self.path


class BackupDestinationAuditEntry(AuditBase):
    """One immutable line of the export directory's history (app-settings PRD §6.3, §9).

    The change is audited old → new, one row naming the field and both values, so the trail
    answers "who moved the backups, from where to where" without reading prose. The table is
    `close`'s because `close` owns `BackupDestination` — no app writes another app's tables
    (spec §6).
    """

    subject = models.ForeignKey(
        BackupDestination,
        on_delete=models.PROTECT,
        related_name="audit_entries",
        help_text="The destination row this entry describes; PROTECT keeps the trail.",
    )

    class Meta:
        verbose_name = "backup destination audit entry"
        verbose_name_plural = "backup destination audit entries"
        ordering = ("-at", "-pk")


class CloseAuditEntry(AuditBase):
    """One immutable line of a session's *close* history (README §7, close spec §1).

    The row §1 did not list, added by the card that built the tables: the PRD's "Data and audit
    requirements" make close started, committed and discarded audited, so the register needs its
    own append-only history table, exactly like every other audited record in the project. It is
    separate from `sales.TradingSessionAuditEntry` because that table is Sales' trail of opening
    and posting; this one is the register's trail of attempts and closes. `subject` is `PROTECT`
    so a session with close history cannot be hard-deleted.
    """

    subject = models.ForeignKey(
        "sales.TradingSession",
        on_delete=models.PROTECT,
        related_name="close_audit_entries",
        help_text="The trading session this entry is about.",
    )

    class Meta:
        verbose_name = "close audit entry"
        verbose_name_plural = "close audit entries"
        ordering = ("-at", "-pk")
