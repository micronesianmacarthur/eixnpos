"""Response shapes for the Sales API — the session bar, the search, the sale and the receipt (§6).

The split mirrors the rest of the project: serializers shape output, the services decide. Every
row here comes from a service DTO — none of these classes computes a total, a discount, a return
quantity or a document title of its own, so the till and a script read the same numbers. Field
names follow the DTO's own names, so a reader can move between the two without a translation
table; the receipt's `session_ref` is the one alias, because that is the key sales-manager §5.4
fixes for the shared render model.

Two output conventions come from `docs/spec/README.md`:

* §3 — money is a 2dp ``Decimal`` string, never a JSON number (`MoneyField`); quantities are 3dp
  strings (`QuantityField`). A missing amount stays ``null``: a card tender's change due is not
  0.00, it is absent.
* §4 — timestamps are ISO-8601 with the **shop offset** applied, so the frontend never converts.
  `ShopDateTimeField` reads the configured zone through `app_settings.services.shop_tz()`
  function-locally (the same field `customers.serializers` and `inventory.serializers` define for
  their payloads: the rule is shared, the app boundary is not).

`ReceiptSerializer` is the shared render model of PRD §8.1: the till prints it at completion and
Sales Manager re-displays a past sale through the same shape, so `RECEIPT`/`INVOICE` titles and
the change-due line cannot diverge between the two screens (sales-manager spec §5.4).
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


class QuantityField(serializers.DecimalField):
    """`DECIMAL(10,3)` quantities as 3dp strings (README §3)."""

    def __init__(self, **kwargs):
        kwargs.setdefault("max_digits", 10)
        kwargs.setdefault("decimal_places", 3)
        super().__init__(**kwargs)


# ---------------------------------------------------------------------------------- session (§6)


class SessionSerializer(serializers.Serializer):
    """The session bar's row: what is open, who opened it, when, how long ago and with what float.

    `age_minutes` is minutes since `opened_at`, computed by the service — the bar renders it as
    the visible evidence that a session was left open and never closed (PRD §1.4). `ref` is the
    session's public number (`S-000012`), the key Sales Manager's rows use for the same figure.
    """

    id = serializers.IntegerField()
    number = serializers.IntegerField()
    ref = serializers.CharField(source="reference")
    state = serializers.CharField()
    opened_by_id = serializers.IntegerField()
    opened_by = serializers.CharField()
    opened_at = ShopDateTimeField()
    age_minutes = serializers.IntegerField()
    opening_float = MoneyField()


# ----------------------------------------------------------------------------------- search (§6)


class SaleSearchHitSerializer(serializers.Serializer):
    """One product the till's search matched: enough to add a line, and no more.

    `retail_price` is the catalogue price the cart prefills with, and `kind` lets the screen open
    a quantity prompt for a variable-weight or token product (PRD §3.2). The catalogue's own list
    is `/api/products`; this row is deliberately narrower.
    """

    id = serializers.IntegerField()
    sku = serializers.CharField()
    name = serializers.CharField()
    retail_price = MoneyField(allow_null=True)
    on_hand_qty = QuantityField()
    kind = serializers.CharField()


# ------------------------------------------------------------------------ completion and receipt


class SaleLineSerializer(serializers.Serializer):
    """One completed line, at the snapshots the sale captured (PRD §4.1, §8.1)."""

    id = serializers.IntegerField()
    product_id = serializers.IntegerField()
    sku = serializers.CharField()
    name = serializers.CharField()
    qty = QuantityField()
    unit_price = MoneyField()
    discount_pct = serializers.DecimalField(max_digits=5, decimal_places=2, allow_null=True)
    discount_amount = MoneyField()
    line_total = MoneyField()
    tax_category_id = serializers.IntegerField()
    tax_rate_applied = serializers.DecimalField(max_digits=5, decimal_places=2)
    unit_cost = MoneyField()


class SaleTenderSerializer(serializers.Serializer):
    """One payment on a sale: how much, how, when and by whom (PRD §6.2)."""

    id = serializers.IntegerField()
    method = serializers.CharField()
    amount = MoneyField()
    change_due = MoneyField(allow_null=True)
    at = ShopDateTimeField()
    cashier_id = serializers.IntegerField()


class SaleApprovalSerializer(serializers.Serializer):
    """One supervisor approval recorded on the sale (decision S2, users PRD §4.4)."""

    id = serializers.IntegerField()
    action = serializers.CharField()
    actor_id = serializers.IntegerField()
    approver_id = serializers.IntegerField()
    reason = serializers.CharField()
    old_value = serializers.CharField(allow_null=True)
    new_value = serializers.CharField(allow_null=True)
    at = ShopDateTimeField()


class SaleSerializer(serializers.Serializer):
    """A completed sale: the header, its lines, its tenders and its approvals (spec §3).

    `reference` is the number as the screen shows it (`000123`) while `number` is the stored
    integer; the pad is presentation and continues past six digits (PRD "Sale number").
    """

    id = serializers.IntegerField()
    number = serializers.IntegerField()
    reference = serializers.CharField()
    session_id = serializers.IntegerField()
    session_reference = serializers.CharField()
    customer_id = serializers.IntegerField(allow_null=True)
    cashier_id = serializers.IntegerField()
    state = serializers.CharField()
    subtotal = MoneyField()
    discount_total = MoneyField()
    tax_total = MoneyField()
    total = MoneyField()
    completed_at = ShopDateTimeField()
    lines = SaleLineSerializer(many=True)
    tenders = SaleTenderSerializer(many=True)
    approvals = SaleApprovalSerializer(many=True)


class ReceiptLineSerializer(serializers.Serializer):
    """One itemised receipt line: name, qty, unit price and the line total as charged."""

    sku = serializers.CharField()
    name = serializers.CharField()
    qty = QuantityField()
    unit_price = MoneyField()
    discount = MoneyField()
    line_total = MoneyField()


class ReceiptTenderSerializer(serializers.Serializer):
    """One tender as the receipt prints it, change included on a cash line (PRD §8.1)."""

    method = serializers.CharField()
    label = serializers.CharField()
    amount = MoneyField()
    change_due = MoneyField(allow_null=True)


class ReceiptDocumentSerializer(serializers.Serializer):
    """One document a sale renders: `RECEIPT` for money taken, `INVOICE` for credit (PRD §8.1)."""

    title = serializers.CharField()
    total = MoneyField()


class ReceiptVoidSerializer(serializers.Serializer):
    """The marker a voided sale carries: when, by whom and why (PRD §9.4)."""

    at = ShopDateTimeField()
    by = serializers.CharField()
    reason = serializers.CharField()


class ReceiptSerializer(serializers.Serializer):
    """The shared receipt render model (PRD §8.1; spec §6; sales-manager §5.4).

    `number` is the padded number the document prints; `title` is its own name — `RECEIPT` when
    the sale was fully paid, `INVOICE` when any part was on account — and `documents` splits a
    mixed sale into the two documents it prints, each with the figure it totals. `subtotal` and
    `tax_included` are the sale's stored figures: the catalogue price includes tax, so the tax is
    an informational line extracted from the gross, not something added to it. `voided` is `null`
    until a void writes its reversal.
    """

    number = serializers.CharField()
    at = ShopDateTimeField()
    session_ref = serializers.CharField(source="session_reference")
    cashier = serializers.CharField()
    customer = serializers.CharField(allow_null=True)
    title = serializers.CharField()
    lines = ReceiptLineSerializer(many=True)
    subtotal = MoneyField()
    tax_included = MoneyField()
    discounts = MoneyField()
    total = MoneyField()
    tenders = ReceiptTenderSerializer(many=True)
    change_due = MoneyField()
    documents = ReceiptDocumentSerializer(many=True)
    voided = ReceiptVoidSerializer(allow_null=True)


# ------------------------------------------------------------------------------- reversals (§4-§5)


class ReversalLineSerializer(serializers.Serializer):
    """One reversed quantity of a sale line, at the cost the sale captured (spec §4-§5)."""

    id = serializers.IntegerField()
    sale_line_id = serializers.IntegerField()
    product_id = serializers.IntegerField()
    sku = serializers.CharField()
    name = serializers.CharField()
    qty = QuantityField()
    unit_cost = MoneyField()
    restock = serializers.BooleanField()


class RefundSerializer(serializers.Serializer):
    """One refund line: how the money went back, how much, and the note a forced cash refund has."""

    id = serializers.IntegerField()
    method = serializers.CharField()
    amount = MoneyField()
    note = serializers.CharField(allow_null=True)


class ReversalSerializer(serializers.Serializer):
    """A written void or return document, as its caller receives it (spec §4, §5).

    `number` and `reference` are `null` for a void, which is a document of the reversal but not a
    numbered one, and the `RET-` values for a return (spec §2).
    """

    id = serializers.IntegerField()
    kind = serializers.CharField()
    number = serializers.IntegerField(allow_null=True)
    reference = serializers.CharField(allow_null=True)
    original_sale_id = serializers.IntegerField()
    original_sale_reference = serializers.CharField()
    session_id = serializers.IntegerField()
    session_reference = serializers.CharField()
    reason = serializers.CharField()
    actor_id = serializers.IntegerField()
    approver_id = serializers.IntegerField(allow_null=True)
    refund_total = MoneyField()
    at = ShopDateTimeField()
    lines = ReversalLineSerializer(many=True)
    refunds = RefundSerializer(many=True)


class ReturnLinePreviewSerializer(serializers.Serializer):
    """One returnable line: what was sold, what has come back, what is left and what it is worth."""

    line_id = serializers.IntegerField()
    product_id = serializers.IntegerField()
    sku = serializers.CharField()
    name = serializers.CharField()
    qty_sold = QuantityField()
    qty_returned = QuantityField()
    qty_remaining = QuantityField()
    unit_price = MoneyField()
    unit_cost = MoneyField()
    remaining_value = MoneyField()


class RefundSuggestionSerializer(serializers.Serializer):
    """One line of the suggested refund split: the method and the money's share of it."""

    method = serializers.CharField()
    amount = MoneyField()


class ReturnPreviewSerializer(serializers.Serializer):
    """What the return mode renders before the operator types a quantity (PRD §10.3)."""

    sale_id = serializers.IntegerField()
    sale_reference = serializers.CharField()
    session_id = serializers.IntegerField()
    session_reference = serializers.CharField()
    lines = ReturnLinePreviewSerializer(many=True)
    returnable_value = MoneyField()
    suggested_refunds = RefundSuggestionSerializer(many=True)


# ------------------------------------------------------------------- sales manager (§4-§5)


class LedgerSessionSerializer(serializers.Serializer):
    """A session as a ledger row and a detail name it: `S-000012` and its `OPEN`/`POSTED` badge."""

    ref = serializers.CharField()
    state = serializers.CharField()


class LedgerTotalsSerializer(serializers.Serializer):
    """The footer's four figures over the whole filtered set (sales-manager §4.3)."""

    sales = serializers.IntegerField()
    gross = MoneyField()
    returns = serializers.IntegerField()
    return_total = MoneyField()


class LedgerRowSerializer(serializers.Serializer):
    """One line of the Sales Manager list: a sale or a return document (sales-manager §5.1).

    `returned_value` is the money the returns against a sale gave back and is absent on a return
    row; `original_sale` is the sale a return document reverses and is absent on a sale row.
    """

    kind = serializers.CharField()
    number = serializers.CharField()
    occurred_at = ShopDateTimeField()
    session = LedgerSessionSerializer()
    customer = serializers.CharField(allow_null=True)
    cashier = serializers.CharField()
    payments = serializers.ListField(child=serializers.CharField())
    total = MoneyField()
    state = serializers.CharField()
    returned_value = MoneyField(allow_null=True)
    original_sale = serializers.CharField(allow_null=True)


class LedgerRowsSerializer(serializers.Serializer):
    """One page of the list with its footer, in the shared §6 pagination shape (spec §5.1)."""

    count = serializers.IntegerField()
    page = serializers.IntegerField()
    page_size = serializers.IntegerField()
    pages = serializers.IntegerField()
    totals = LedgerTotalsSerializer()
    results = LedgerRowSerializer(many=True)


class SaleDetailLineSerializer(serializers.Serializer):
    """One line of a past sale, with the quantity the returns have already taken back (§5.2)."""

    id = serializers.IntegerField()
    product_id = serializers.IntegerField()
    sku = serializers.CharField()
    name = serializers.CharField()
    qty = QuantityField()
    unit_price = MoneyField()
    discount = MoneyField()
    line_total = MoneyField()
    returned_qty = QuantityField()


class SaleDetailTenderSerializer(serializers.Serializer):
    """One tender of a past sale: how much, how, when, by whom and the change it produced."""

    id = serializers.IntegerField()
    method = serializers.CharField()
    amount = MoneyField()
    at = ShopDateTimeField()
    cashier = serializers.CharField()
    change_due = MoneyField(allow_null=True)


class SaleDetailReversalSerializer(serializers.Serializer):
    """One return against the sale, as the detail's linked reversals list shows it (§5.2)."""

    number = serializers.CharField()
    posted_at = ShopDateTimeField()
    amount = MoneyField()
    actor = serializers.CharField()


class SaleVoidSerializer(serializers.Serializer):
    """The void record a voided sale carries: when, by whom and why (§5.2)."""

    at = ShopDateTimeField()
    by = serializers.CharField()
    reason = serializers.CharField()


class SaleDetailSerializer(serializers.Serializer):
    """A sale as the drawer renders it: header, lines, tenders, reversals and void marker (§5.2)."""

    number = serializers.CharField()
    state = serializers.CharField()
    occurred_at = ShopDateTimeField()
    session = LedgerSessionSerializer()
    cashier = serializers.CharField()
    customer = serializers.CharField(allow_null=True)
    lines = SaleDetailLineSerializer(many=True)
    tenders = SaleDetailTenderSerializer(many=True)
    reversals = SaleDetailReversalSerializer(many=True)
    void = SaleVoidSerializer(allow_null=True)


class ReturnDetailLineSerializer(serializers.Serializer):
    """One returned quantity with its restock tick, at the cost the sale captured (§5.3)."""

    id = serializers.IntegerField()
    product_id = serializers.IntegerField()
    sku = serializers.CharField()
    name = serializers.CharField()
    qty = QuantityField()
    unit_cost = MoneyField()
    restock = serializers.BooleanField()


class ReturnRefundSerializer(serializers.Serializer):
    """One refund line: the method, the money and the note a forced cash refund carries."""

    id = serializers.IntegerField()
    method = serializers.CharField()
    amount = MoneyField()
    note = serializers.CharField(allow_null=True)


class ReturnDetailSerializer(serializers.Serializer):
    """A return document as the drawer renders it (spec §5.3)."""

    number = serializers.CharField()
    posted_at = ShopDateTimeField()
    session = LedgerSessionSerializer()
    original_sale = serializers.CharField()
    lines = ReturnDetailLineSerializer(many=True)
    refunds = ReturnRefundSerializer(many=True)
    reason = serializers.CharField()
    actor = serializers.CharField()
    approver = serializers.CharField(allow_null=True)


class PurchaseRowSerializer(serializers.Serializer):
    """One sale on a customer's history: the PRD §6.5 columns, from the ledger's own row."""

    number = serializers.CharField()
    occurred_at = ShopDateTimeField()
    session = LedgerSessionSerializer()
    cashier = serializers.CharField()
    line_count = serializers.IntegerField()
    total = MoneyField()
    payments = serializers.ListField(child=serializers.CharField())
    state = serializers.CharField()
    returned_value = MoneyField()


class PurchasePageSerializer(serializers.Serializer):
    """One page of a customer's purchase history, in the shared §6 shape (customers spec §4)."""

    count = serializers.IntegerField()
    page = serializers.IntegerField()
    page_size = serializers.IntegerField()
    pages = serializers.IntegerField()
    results = PurchaseRowSerializer(many=True)


class HandoffSerializer(serializers.Serializer):
    """The till action a sale offers and where it goes, or why neither is available (§5.5)."""

    action = serializers.CharField(allow_null=True)
    url = serializers.CharField(allow_null=True)
    reason = serializers.CharField(allow_null=True)
