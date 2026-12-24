"""The Inventory kernel: the SKU rule, FIFO, catalogue, receiving, repack and opening stock.

§2 and §3 of docs/spec/inventory.md put every rule about a product's code, a cost layer and a
stock movement here; §4 (receiving), §5 (repack) and §6 (opening stock) join it in this module,
with the catalogue lifecycle (§1's mutable Product and Category) alongside. Views check the
caller's role and shape a response; they never decide what a valid SKU is, which layer a sale
takes, or whether a product may be archived. That split is what lets a script or a test receive
the same refusal as the screen (AGENTS.md §2).

What this module imports is the coupling budget of docs/spec/README.md §2.1 and nothing more:

- this app's own `models` and the shared kernel (`eixnpos.core.money`, `core.pagination`,
  `core.idempotency`);
- `app_settings.services` for the seeded tax band and the default margin, `suppliers.services`
  for `assert_active`, and — from the settlement path only — `customers.services` for the owner
  charge balance and the credit write. All three are **function-local**. Those apps import their
  own models at module level, and the §9 "Coupling" row is that importing this module loads no
  other app's models, so each read is a call, not an import edge at load time.

Reads other apps consume return dataclasses, never a model of this app: a sale gets a `ProductDTO`
or a `MovementDTO`, and `suppliers.services.active_product_count` late-imports
`active_product_count_for_supplier` exactly as its own module documents.

Two things the spec's shorthand leaves to this implementation, both stated where they live:

- a `StockMovement` carries `operator` (§1's ledger, NOT NULL), so the three stock writers take
  the acting account as their last argument. Every caller — a sale, a void, a repack, an
  adjustment — already holds that account; a movement with no attribution is not a movement.
- `apply_stock_delta` is the guarded `UPDATE … WHERE on_hand_qty + :delta >= 0` of
  inventory-adjustments §4 (decision A3): the one statement that moves the denormalised quantity
  under the floor check. A **gain** also writes its single movement at the stated cost; a
  **loss** writes none there, because `consume_fifo` records one movement per layer consumed.
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, NamedTuple, cast

from django.core.exceptions import ObjectDoesNotExist
from django.db import IntegrityError, transaction
from django.db.models import (
    BigIntegerField,
    DecimalField,
    Exists,
    F,
    Max,
    OuterRef,
    Q,
    QuerySet,
    Sum,
)
from django.db.models.functions import Coalesce
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from eixnpos.core import idempotency
from eixnpos.core.auth import require_role
from eixnpos.core.errors import BusinessRule
from eixnpos.core.money import quantize_money, quantize_quantity
from eixnpos.core.pagination import DEFAULT_PAGE_SIZE, paginate

from . import errors, validation
from .models import (
    Category,
    CategoryAuditEntry,
    Direction,
    FifoLayer,
    InventoryAuditEntry,
    OwnerContribution,
    Product,
    ReceivingLine,
    ReceivingRecord,
    RepackMapping,
    SettlementApplication,
    Source,
    StockMovement,
)

#: Submission scopes, `<app>.<operation>` (README §6, §4 step 6, §6).
RECEIVE_SCOPE = "inventory.receive"
OPENING_STOCK_SCOPE = "inventory.opening_stock"
REPACK_SCOPE = "inventory.repack"
PRODUCT_CREATE_SCOPE = "inventory.product_create"
PRODUCT_ARCHIVE_SCOPE = "inventory.product_archive"
PRODUCT_RESTORE_SCOPE = "inventory.product_restore"
CATEGORY_CREATE_SCOPE = "inventory.category_create"
CATEGORY_ARCHIVE_SCOPE = "inventory.category_archive"
MAPPING_SCOPE = "inventory.repack_mapping"
SETTLEMENT_SCOPE = "inventory.settlement"

#: The three values an active/archived filter accepts; the default is the active view.
STATUS_FILTERS = ("active", "archived", "all")

#: The three states a `stock=` filter accepts (spec §7). `NA` is not one of them: a screen that
#: asked for "no stock level" would be asking for archived and non-stock rows, which neither
#: state describes.
STOCK_FILTERS = ("out", "low", "ok")

#: PRD §2.6: the receive screen's product search answers at most this many hits.
SEARCH_RESULT_LIMIT = 15

#: Defining a mapping is manager/admin; executing one is any active account (PRD §4.5).
MAPPING_ROLES = ("MANAGER", "ADMIN")

#: The opening-stock CSV columns, in PRD §5's order. The command refuses a file missing any.
OPENING_STOCK_COLUMNS = ("name", "category", "cost", "qty", "price", "min_stock")

#: The reason on every category the CSV import creates, and the two thresholds that make a name
#: "similar" to an existing one: the same first four characters, an edit distance of two or less
#: (PRD §5, spec §6).
CATEGORY_IMPORT_REASON = "opening-stock import"
_SIMILAR_PREFIX = 4
_SIMILAR_DISTANCE = 2

#: The fields a create may write. Stock and lifecycle are not among them: `on_hand_qty` comes
#: from receiving/opening stock, and `is_active` changes only through archive and restore.
_CREATE_FIELDS = frozenset(
    {
        "name",
        "kind",
        "is_pass_through",
        "category",
        "supplier",
        "tax_category",
        "cost_price",
        "retail_price",
        "min_stock_level",
    }
)

#: An edit adds the optional reason copied onto each changed field's audit row (PRD §5).
_UPDATE_FIELDS = _CREATE_FIELDS | {"reason"}

#: The keys a receiving header and a receiving line may carry (§4; header PRD §2.3, line §2.4).
_HEADER_FIELDS = frozenset({"supplier", "supplier_ref", "owner_contribution_amount"})
#: The keys a mapping definition may carry (spec §7: parent, ratio, child or child_id).
_MAPPING_FIELDS = frozenset({"parent", "ratio", "child_id", "child"})
_LINE_FIELDS = frozenset(
    {
        "product",
        "product_id",
        "name",
        "category",
        "qty",
        "unit_cost",
        "retail_price",
        "update_master",
        "min_stock_level",
    }
)

#: The SKU's alphabet: a "consonant" is a letter that is not one of these (PRD §1.5).
_VOWELS = frozenset("AEIOU")

#: A run of whitespace, collapsed to one space by `normalise_name` (the product duplicate key).
_WHITESPACE_RE = re.compile(r"\s+")

#: The width `Product.sku` allows. A temporary value fits so the insert can learn its id.
_PENDING_PREFIX = "pending-"


# --------------------------------------------------------------------------------------- reads


@dataclass(frozen=True, slots=True)
class ProductDTO:
    """A product as another app reads it: identity, pricing and current stock, no model import.

    `category_name` is resolved here so a caller that only holds the FK id can render the row;
    `tax_category_id` is the reference Sales snapshots the rate from. Money is `Decimal` at 2dp,
    quantities at 3dp — serializers decide presentation (README §3). `stock_status` is PRD §1.7's
    four-state level already decided, so a caller renders a chip instead of re-deriving the rule.
    """

    id: int
    sku: str
    name: str
    kind: str
    is_pass_through: bool
    category_id: int | None
    category_name: str | None
    supplier_id: int | None
    tax_category_id: int
    cost_price: Decimal | None
    retail_price: Decimal | None
    min_stock_level: Decimal | None
    on_hand_qty: Decimal
    is_active: bool
    stock_status: str
    version: int


@dataclass(frozen=True, slots=True)
class MovementDTO:
    """One ledger line as the product-detail screen and the dashboard read it (PRD §3.4).

    `operator_name` is the display name beside the id: the ledger is an audit trail, and a row
    that says "operator 3" names a database key rather than the person who moved the stock.
    """

    id: int
    at: datetime
    qty_delta: Decimal
    source_type: str
    source_id: int | None
    unit_cost: Decimal | None
    on_hand_after: Decimal
    operator_id: int
    operator_name: str
    note: str | None


@dataclass(frozen=True, slots=True)
class MovementDocumentDTO:
    """One ledger line as the product-detail screen reads it: a source document (PRD §3.4).

    The ledger is written per FIFO layer and read per document, so this row carries the
    document's summed `qty_delta`, the on-hand its **last** layer left behind, and the layer
    movements themselves, oldest first. `unit_cost` is the document's one cost and `null` when
    its layers differ — the screen renders that as "mixed" rather than an average; `note` follows
    the same rule for the free text the layers carry.
    """

    at: datetime
    qty_delta: Decimal
    source_type: str
    source_id: int | None
    on_hand_after: Decimal
    operator_id: int
    operator_name: str
    note: str | None
    unit_cost: Decimal | None
    movements: tuple[MovementDTO, ...]


@dataclass(frozen=True, slots=True)
class FifoValuation:
    """What is left in a product's layers and what it is worth, oldest cost included (§3)."""

    product_id: int
    sku: str
    qty: Decimal
    value: Decimal


@dataclass(frozen=True, slots=True)
class ReceivingSummary:
    """One posted delivery as the supplier's history renders it (spec §5, PRD §2.1).

    `total_cost` is the sum of the immutable line costs (`qty x unit_cost`, 2dp half-up), not a
    recalculation from today's master prices. `operator_name` is the account's display name so
    the history reads as a person, not an id; the id stays for a client that links to it.
    """

    id: int
    at: datetime
    supplier_id: int
    supplier_name: str
    supplier_ref: str | None
    operator_id: int
    operator_name: str
    line_count: int
    total_cost: Decimal


def get_product(product_id: int | Product) -> ProductDTO:
    """One product as a DTO. A missing id is the model's own `DoesNotExist` (README §6)."""
    product = Product.objects.select_related("category").get(pk=_pk(product_id))
    return _product_dto(product)


def category_names(product_ids: Iterable[int]) -> dict[int, str]:
    """`{product_id: category name}` for the products that have a category (ADR 0037).

    The one read `sales.services.reporting.session_breakdown` makes across this edge (README
    §2.1): the close record files each sold line under the category its product carries today,
    so a caller holding line product ids needs the labels and nothing else about the row — no
    stock, no price, no lifecycle. A product with **no** category, or an id the catalogue does
    not hold, is simply absent from the map: what an unlabelled line is filed under is the
    caller's vocabulary (`Uncategorised`), not a name this app invents.
    """
    ids = {int(pk) for pk in product_ids}
    if not ids:
        return {}
    rows = Product.objects.filter(pk__in=ids, category__isnull=False).values_list(
        "pk", "category__name"
    )
    return {pk: name for pk, name in rows}


def low_stock_queryset() -> QuerySet[Product]:
    """The authoritative **low** rows every list, count and the dashboard share (PRD §1.7).

    Low stock is a **stocked, active** product with a positive minimum that has reached it but is
    not empty: `min_stock_level > 0 AND on_hand_qty > 0 AND on_hand_qty <= min_stock_level`. The
    positive on-hand is what keeps zero out of this list — zero is **out**, which stops a sale and
    is its own state (`out_of_stock_queryset`); folding the two together told the operator "running
    low" about a product they could not sell at all. Archived products are excluded — they cannot
    be received, so alerting on one every day would train the operator to ignore the list.
    Non-stock products carry no stock and never appear. The route paginates this queryset (not a
    Python list) so the count and the page come from one statement, and the product list's
    `stock=low` filter reuses it rather than re-deriving the predicate.
    """
    return (
        Product.objects.filter(
            kind=Product.Kind.STOCKED,
            is_active=True,
            min_stock_level__gt=0,
            on_hand_qty__gt=0,
            on_hand_qty__lte=F("min_stock_level"),
        )
        .select_related("category")
        .order_by("name", "pk")
    )


def out_of_stock_queryset() -> QuerySet[Product]:
    """The authoritative **out** rows: active, stocked, nothing on hand (PRD §1.7, dashboard §Defs).

    `on_hand_qty <= 0` whatever the minimum — "zero is zero": a product with no minimum never goes
    low, but an empty one is still out, and that is the state that blocks a sale. Archived and
    non-stock rows are not stock that ran out, so neither appears.
    """
    return (
        Product.objects.filter(
            kind=Product.Kind.STOCKED,
            is_active=True,
            on_hand_qty__lte=0,
        )
        .select_related("category")
        .order_by("name", "pk")
    )


def low_or_out_queryset() -> QuerySet[Product]:
    """Low plus out — the two states that need the operator's attention (spec §7's alias).

    `low_stock=true` keeps its old meaning as one filter so a bookmark made against the previous
    build, and the dashboard's existing link, still land on the rows they named. The two halves are
    disjoint (`low` requires `on_hand_qty > 0`, `out` requires `<= 0`), which is what lets the
    dashboard report them as separate figures that add up.
    """
    return (
        Product.objects.filter(
            Q(pk__in=low_stock_queryset().values("pk"))
            | Q(pk__in=out_of_stock_queryset().values("pk"))
        )
        .select_related("category")
        .order_by("name", "pk")
    )


def low_stock() -> list[ProductDTO]:
    """The authoritative low-stock list every screen and the dashboard count (PRD §1.7)."""
    return [_product_dto(row) for row in low_stock_queryset()]


def out_of_stock() -> list[ProductDTO]:
    """The authoritative out-of-stock list the dashboard counts (PRD §1.7, dashboard §5)."""
    return [_product_dto(row) for row in out_of_stock_queryset()]


def low_stock_count() -> int:
    """The low-stock size the dashboard card renders (dashboard spec §5, PRD dashboard §Defs).

    One `COUNT(*)` over `low_stock_queryset()`: the dashboard uses the PRD's definition, not a
    second predicate, and it wants a number — walking the list to take its length would fetch
    and shape every row for an answer one statement already has.
    """
    return low_stock_queryset().count()


def out_of_stock_count() -> int:
    """The out-of-stock size beside it — one `COUNT(*)` over `out_of_stock_queryset()` (§5)."""
    return out_of_stock_queryset().count()


def stock_status(product: Product | ProductDTO) -> str:
    """One product's stock level as PRD §1.7 states it: `OUT`, `LOW`, `OK` or `NA`.

    In this order, because the states are exclusive and the order hides the overlap: archived and
    non-stock rows have no stock level at all (`NA`); an active stocked row with nothing on hand is
    `OUT` whatever its minimum; one at or below a positive minimum is `LOW`; every other active
    stocked row — including one with no minimum — is `OK`. The screens render this string and never
    re-derive it, so a chip and the `stock=` filter cannot disagree.
    """
    if not product.is_active or product.kind != Product.Kind.STOCKED:
        return "NA"
    if product.on_hand_qty <= 0:
        return "OUT"
    minimum = product.min_stock_level
    if minimum is not None and minimum > 0 and product.on_hand_qty <= minimum:
        return "LOW"
    return "OK"


def is_low_stock(product: Product | ProductDTO) -> bool:
    """One row's answer to the question `low_stock_queryset` answers in bulk (PRD §1.7).

    Deprecated by the row's `stock_status`: it survives so an older client that reads the boolean
    keeps working, and it spells "low" only — never out — so it agrees with the list it is named
    after. Nothing new should read it.
    """
    return stock_status(product) == "LOW"


def product_page(
    *,
    search: Any = None,
    category: Any = None,
    tax_category: Any = None,
    supplier: Any = None,
    kind: Any = None,
    status: Any = None,
    stock: Any = None,
    low_stock: Any = None,
    page: Any = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
) -> dict[str, Any]:
    """One page of the product list with PRD §1.7's search and filters.

    Search is over name and SKU, the filters are the PRD's five (category, supplier, kind,
    active/archived, stock level), and the default view is active rows by name. `tax_category`
    is the one filter the PRD does not put on the screen: it serves the App Settings tax tab's
    archive warning, which counts a category's active products from this list (app-settings
    PRD §3, spec §7). `stock` takes `out`, `low` or `ok` and reuses the very querysets the
    authoritative routes and the dashboard count, so a filtered page, the chip on each row and the
    card's figure cannot disagree; `ok` is the active stocked rows in neither of the other two, and
    no state ever names an archived or non-stock row (`NA`). `low_stock=true` is the older alias
    for `stock=low|out`. Every filter is a `pk__in`/column narrowing, so they compose in any
    combination. `results` holds `ProductDTO`s, never models.
    """
    rows = Product.objects.select_related("category")

    term = "" if search is None else str(search).strip()
    if term:
        rows = rows.filter(Q(name__icontains=term) | Q(sku__icontains=term))
    if not _blank(category):
        rows = rows.filter(category_id=_int_id(category, "category", "Choose a category."))
    if not _blank(tax_category):
        rows = rows.filter(
            tax_category_id=_int_id(tax_category, "tax_category", "Choose a tax category.")
        )
    if not _blank(supplier):
        rows = rows.filter(supplier_id=_int_id(supplier, "supplier", "Choose a supplier."))
    if not _blank(kind):
        rows = rows.filter(kind=validation.clean_kind(kind))

    chosen_status = _status(status)
    if chosen_status != "all":
        rows = rows.filter(is_active=chosen_status == "active")
    chosen_stock = _stock_filter(stock)
    if chosen_stock is not None:
        rows = rows.filter(pk__in=_stock_state_queryset(chosen_stock).values("pk"))
    if _filter_flag(low_stock, "low_stock"):
        rows = rows.filter(pk__in=low_or_out_queryset().values("pk"))

    return paginate(
        rows.order_by("name", "pk"),
        page=validation.clean_page(page),
        page_size=page_size,
        serialize=_product_dto,
    )


def low_stock_page(page: Any = 1, page_size: int = DEFAULT_PAGE_SIZE) -> dict[str, Any]:
    """One page of the authoritative low-stock rows the dashboard counts (PRD §1.7)."""
    return paginate(
        low_stock_queryset(),
        page=validation.clean_page(page),
        page_size=page_size,
        serialize=_product_dto,
    )


def search_products(term: Any) -> list[ProductDTO]:
    """The receive screen's server-side search: ≤ 15 active hits, name order (PRD §2.6).

    A term shorter than two characters returns nothing — the PRD's minimum — and archived
    products are excluded because they cannot be received (PRD §1.4). The cap lives here, not in
    the client: a screen that forgot it would still get the PRD's list.
    """
    text = "" if term is None else str(term).strip()
    if len(text) < 2:
        return []
    rows = (
        Product.objects.filter(is_active=True)
        .filter(Q(name__icontains=text) | Q(sku__icontains=text))
        .select_related("category")
        .order_by("name", "pk")[:SEARCH_RESULT_LIMIT]
    )
    return [_product_dto(row) for row in rows]


def retail_prefill_hint(cost: Any) -> dict[str, Any]:
    """The retail hint the receive form shows beside the price input (PRD §2.6, spec §4).

    `retail_prefill` already owns the arithmetic; this only shapes the payload with both amounts
    as 2dp money strings, so the browser never multiplies a margin itself.
    """
    cleaned = validation.clean_money(cost, "cost", required=True)
    assert cleaned is not None  # required=True: the helper returns a Decimal or raises
    return {
        "cost": str(quantize_money(cleaned)),
        "retail_price": str(retail_prefill(cleaned)),
    }


def product_movements(
    product_id: int | Product, page: int = 1, page_size: int = DEFAULT_PAGE_SIZE
) -> dict[str, Any]:
    """One page of a product's ledger, one row per source document (PRD §3.4, spec §7).

    The ledger is written per FIFO layer and read per document: the page groups the movements on
    `(source_type, source_id)` with `qty_delta` summed in SQL, newest document first, and each
    row then carries its layer movements, oldest first. Pagination counts **documents** — a sale
    that consumed four layers is one line, not four — while the envelope is still the shared
    `{count, page, page_size, pages, results}` (README §6).

    A movement with a null `source_id` (the opening-stock import) is never merged with another:
    its group key is `-pk`, which no real document id can collide with, so each stays its own
    line. The page costs two reads: the grouped page and one fetch of the layers behind it.
    """
    page_number = validation.clean_page(page)
    documents = (
        StockMovement.objects.filter(product_id=_pk(product_id))
        .annotate(document_key=Coalesce("source_id", -F("pk"), output_field=BigIntegerField()))
        .values("source_type", "document_key")
        .annotate(latest_at=Max("at"), total_qty=Sum("qty_delta"))
        .order_by("-latest_at", "-source_type", "-document_key")
    )
    envelope = paginate(
        documents, page=page_number, page_size=page_size, serialize=lambda document: document
    )
    layers = _movements_by_document(
        product_id,
        ((row["source_type"], row["document_key"]) for row in envelope["results"]),
    )
    envelope["results"] = [
        _document_dto(row, layers[(row["source_type"], row["document_key"])])
        for row in envelope["results"]
    ]
    return envelope


def fifo_valuation(
    product_id: int | Product | None = None, *, stocked_only: bool = False
) -> list[FifoValuation]:
    """Remaining layer quantity and value per product, or for one product (§3, PRD §3.1).

    Value is `Σ qty_remaining x unit_cost` at the 2dp money boundary. A product with no layer
    left is simply absent: zero stock is the absence of value, not a row of nothing. `stocked_only`
    is the §13 valuation report's rule — a surface that values inventory never lists a non-stock
    product, even one a hand-written fixture gave a layer to.
    """
    layers = FifoLayer.objects.filter(qty_remaining__gt=0)
    if stocked_only:
        layers = layers.filter(product__kind=Product.Kind.STOCKED)
    if product_id is not None:
        layers = layers.filter(product_id=_pk(product_id))
    rows = (
        layers.values("product_id", "product__sku")
        .annotate(
            qty=Sum("qty_remaining"),
            value=Sum(
                F("qty_remaining") * F("unit_cost"),
                output_field=DecimalField(max_digits=20, decimal_places=6),
            ),
        )
        .order_by("product_id")
    )
    return [
        FifoValuation(
            product_id=row["product_id"],
            sku=row["product__sku"],
            qty=quantize_quantity(row["qty"]),
            value=quantize_money(row["value"]),
        )
        for row in rows
    ]


@dataclass(frozen=True, slots=True)
class ValuationReport:
    """What the stock on hand is worth, per stocked product and in total (PRD §13).

    One row per product that still holds a layer, plus the total of those same rows, so the
    report's final line can never disagree with the items above it. `total` is summed from the
    per-product values (each already at the 2dp money boundary), not from the raw layer products.
    """

    rows: tuple[FifoValuation, ...]
    total: Decimal


def inventory_valuation(product_id: int | Product | None = None) -> ValuationReport:
    """Current remaining FIFO value by product and in total, non-stock excluded (PRD §13).

    This is the §13 **FIFO stock valuation** report: `get_weighted_average_cost`'s sibling for
    the FIFO world, reading the layers that still hold quantity. A product with nothing left is
    absent — zero stock is the absence of value, not a row of nothing — and a non-stock product
    is excluded by rule, whether or not a stray layer names it. `product_id` narrows the report
    to one product (the product page's valuation card); the total is then that product's total.
    """
    rows = tuple(fifo_valuation(product_id, stocked_only=True))
    return ValuationReport(
        rows=rows,
        total=quantize_money(sum((row.value for row in rows), Decimal("0"))),
    )


def valuation_page(
    page: Any = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
    product: int | Product | None = None,
) -> dict[str, Any]:
    """One page of the §13 valuation report, with the whole report's total (README §6).

    The rows are a Python list (one aggregate row per product), so the page is cut here rather
    than by the shared queryset pager; the body is the shared shape with `totals` carrying the
    grand total as a 2dp money string (README §3), which is the number the report's last line
    shows and must never be a page sum. `product` narrows the report to one product, which is
    what the product page reads: its total is then that product's remaining value, not the shop's.
    """
    report = inventory_valuation(product)
    page_number = validation.clean_page(page)
    offset = (page_number - 1) * page_size
    count = len(report.rows)
    return {
        "count": count,
        "page": page_number,
        "page_size": page_size,
        "pages": -(-count // page_size),
        "totals": {"value": str(report.total)},
        "results": list(report.rows[offset : offset + page_size]),
    }


def active_product_count_for_supplier(supplier_id: int) -> int:
    """Active products defaulting to this supplier — the read `suppliers.services` relays.

    Archived products are not counted: the supplier archive warning asks what a manager would
    lose by retiring the vendor, and history does not count (PRD §1.4).
    """
    return Product.objects.filter(supplier_id=supplier_id, is_active=True).count()


def products_for_supplier(supplier_id: int) -> list[ProductDTO]:
    """Every active product whose default supplier this is, name order (PRD §4.2 card 2).

    `suppliers.services.default_products` relays this to the detail page's Products card, which
    lists the rows beside the count `active_product_count_for_supplier` already reports. The two
    use the same predicate — active rows only — so the card's list and its figure cannot disagree.
    Archived products keep the reference but are not "currently supplied" (PRD §1.4).
    """
    rows = (
        Product.objects.filter(supplier_id=supplier_id, is_active=True)
        .select_related("category")
        .order_by("name", "pk")
    )
    return [_product_dto(row) for row in rows]


def receiving_history(
    *,
    supplier_id: int | None = None,
    operator_id: Any = None,
    product_id: Any = None,
    since: datetime | None = None,
    until: datetime | None = None,
    page: Any = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
) -> dict[str, Any]:
    """One page of posted deliveries, newest first — the receive screen's history (spec §7).

    The rows are the same `ReceivingSummary` the supplier card relays, so the two surfaces can
    never disagree about a delivery's line count or total. `since` is inclusive and `until`
    exclusive (the two halves of a shop-day range, README §4); both are parsed UTC instants the
    route computed. The filters are the PRD's reporting ones — supplier, operator, product (a
    line it names) — and lines are prefetched, so a page costs one query for records and one for
    their lines rather than two per row.
    """
    records = ReceivingRecord.objects.select_related("supplier", "operator").prefetch_related(
        "lines"
    )
    if supplier_id is not None:
        records = records.filter(supplier_id=supplier_id)
    if not _blank(operator_id):
        records = records.filter(
            operator_id=_int_id(operator_id, "operator", "Choose an operator.")
        )
    if not _blank(product_id):
        records = records.filter(
            lines__product_id=_int_id(product_id, "product", "Choose a product.")
        ).distinct()
    if since is not None:
        records = records.filter(at__gte=since)
    if until is not None:
        records = records.filter(at__lt=until)

    page_number = validation.clean_page(page)
    return paginate(
        records.order_by("-at", "-pk"),
        page=page_number,
        page_size=page_size,
        serialize=_receiving_summary,
    )


def receiving_history_for_supplier(supplier_id: int, limit: int = 10) -> list[ReceivingSummary]:
    """The last ``limit`` deliveries from this supplier, newest first (spec §5, PRD §2.1).

    `suppliers.services.recent_receivings` relays this; it is a read of *our* table behind the
    supplier card, so the supplier app never joins it (README §2.1 rule 2). Archived suppliers
    keep their history — the records are append-only — and each row is a DTO with the batch
    timestamp, the supplier's own reference, the operator and the immutable line totals.
    """
    count = max(1, int(limit))
    records = (
        ReceivingRecord.objects.filter(supplier_id=supplier_id)
        .select_related("supplier", "operator")
        .prefetch_related("lines")
        .order_by("-at", "-pk")[:count]
    )
    return [_receiving_summary(record) for record in records]


def unapplied_contribution_total() -> Decimal:
    """The owner's unapplied contribution remainder as one money amount (README §2.1).

    Contributions and their `remaining` are inventory's table (PRD §6.3); the Customers owner
    panel and `customers.clear_owner` may only ask for the number, never read the rows. This is
    the read half of the declared `inventory ↔ customers` edge, and it is the fact that blocks
    the owner flag from moving: the flag cannot be cleared while any contribution is still
    unapplied (PRD §3.3). The caller locks the customer row first and reads this second, which
    is the lock order README §2.1 rule 6 writes down for the two-way edge.
    """
    total = OwnerContribution.objects.aggregate(total=Sum("remaining"))["total"]
    return quantize_money(total or Decimal("0.00"))


#: `CONTRIB-` + six digits; the only rendering of a contribution's reference (PRD §3.5, §3.6).
CONTRIBUTION_PREFIX = "CONTRIB-"
CONTRIBUTION_DIGITS = 6


def contribution_reference(contribution: OwnerContribution | int) -> str:
    """Render a contribution as `CONTRIB-000001`; the one place the format lives.

    The owner panel shows it beside each row and the settlement writes it onto the customer's
    account-activity row (PRD §3.5, §6.4), so the two must be the same string. `OwnerContribution`
    has no number of its own — its id is the reference the ledger uses.
    """
    pk = contribution if isinstance(contribution, int) else contribution.pk
    return f"{CONTRIBUTION_PREFIX}{int(pk):0{CONTRIBUTION_DIGITS}d}"


@dataclass(frozen=True, slots=True)
class OwnerContributionDTO:
    """One owner-funded receiving, as the Customers owner panel lists it (PRD §3.5).

    The contribution is inventory's row and stays here: the panel receives the amount, the
    remainder, when it was recorded, the receiving it belongs to and the operator who posted
    that receiving. `reference` is what the settlement history and the account ledger quote.
    """

    id: int
    reference: str
    amount: Decimal
    remaining: Decimal
    at: datetime
    receiving_id: int
    receiving_reference: str | None
    supplier_name: str
    operator_id: int
    operator_name: str


@dataclass(frozen=True, slots=True)
class OwnerSettlementDTO:
    """One immutable application of a contribution against the owner balance (PRD §3.5, §3.6).

    `contribution_reference` is the `CONTRIB-` text the panel and the account ledger share, and
    `operator_name` is the manager or admin who applied it.
    """

    id: int
    contribution_id: int
    contribution_reference: str
    amount: Decimal
    operator_id: int
    operator_name: str
    at: datetime


def owner_contributions() -> list[OwnerContributionDTO]:
    """Every owner contribution, newest first, for the owner panel (PRD §3.5).

    A read of *this* app's table behind the customers screen, so the caller never joins it
    (README §2.1 rule 2). The remaining amount is the live column, which only a settlement
    moves, so the panel's "unapplied" figure and the contribution rows cannot disagree. The
    screen defaults its **Apply settlement** picker to the oldest row with `remaining > 0`;
    newest-first is the list order every other history in this app uses.
    """
    rows = (
        OwnerContribution.objects.select_related("record__supplier", "record__operator")
        .order_by("-at", "-pk")
        .all()
    )
    return [
        OwnerContributionDTO(
            id=row.pk,
            reference=contribution_reference(row),
            amount=quantize_money(row.amount),
            remaining=quantize_money(row.remaining),
            at=row.at,
            receiving_id=row.record_id,
            receiving_reference=row.record.supplier_ref,
            supplier_name=row.record.supplier.name,
            operator_id=row.record.operator_id,
            operator_name=row.record.operator.display_name,
        )
        for row in rows
    ]


def owner_settlements() -> list[OwnerSettlementDTO]:
    """Every settlement application, newest first, for the owner panel (PRD §3.5).

    Immutable rows (PRD §3.6), written only by `settle_contribution`; the panel reads them and
    offers no edit path. A single-shop owner ledger is short, so this is the whole history
    rather than a page.
    """
    rows = SettlementApplication.objects.select_related("contribution", "operator").order_by(
        "-at", "-pk"
    )
    return [_settlement_dto(row) for row in rows]


def settle_contribution(
    actor: Any,
    contribution_id: OwnerContribution | int,
    amount: Any,
    idempotency_key: str | None = None,
) -> OwnerSettlementDTO:
    """Apply part or all of a contribution against the owner's charge balance (spec §7, PRD §3.6).

    One transaction, and the lock order README §2.1 rule 6 names for the two-way edge: this
    side takes the **contribution** row first and then the customer row (inside
    `customers.services.apply_settlement_credit`), which is the mirror of `clear_owner`'s
    customer-then-contribution read.

    Manager/admin only, `0 < amount`, and the two ceilings of PRD §3.6 are both enforced: the
    contribution's own remainder here, and the owner's charge balance — read unlocked as an early
    refusal through `customers.services.owner_balance` and then, authoritatively, re-checked
    under the owner row's lock inside `apply_settlement_credit`, so a concurrent payment cannot
    let the settlement through a bound that no longer holds.

    The application row is immutable and the contribution's `remaining` only ever decreases;
    an `Idempotency-Key` makes a double submit answer the first application
    (`inventory.settlement`).
    """
    require_role(actor, *MAPPING_ROLES)
    value = validation.clean_positive_money(amount, "amount")
    pk = _pk(contribution_id)

    if idempotency_key is None:
        return _settlement_dto(_settle(actor, pk, value))

    proof = idempotency.fingerprint(
        actor=actor, payload={"contribution_id": pk, "amount": str(value)}
    )
    with idempotency.guard(SETTLEMENT_SCOPE, idempotency_key, fingerprint=proof) as claim:
        if claim.replayed:
            return _settlement_dto(cast(SettlementApplication, claim.result(SettlementApplication)))
        application = _settle(actor, pk, value)
        claim.complete(application)
    return _settlement_dto(application)


def _settle(actor: Any, contribution_id: int, amount: Decimal) -> SettlementApplication:
    """The write itself: lock the contribution, credit the owner, apply, decrement, record."""
    # Function-local: the other side of the declared two-way edge (README §2.1 rule 6), and a
    # module-level import would load that app's models when this module is imported.
    from eixnpos.apps.customers.services import apply_settlement_credit, owner_balance

    with transaction.atomic():
        contribution = OwnerContribution.objects.select_for_update().get(pk=contribution_id)
        if amount > contribution.remaining:
            raise errors.settlement_exceeds_remaining(
                amount, quantize_money(contribution.remaining)
            )
        balance = owner_balance()
        if amount > balance:
            raise errors.settlement_exceeds_owner_balance(amount, balance)
        apply_settlement_credit(amount, contribution_reference(contribution), actor)
        contribution.remaining = quantize_money(contribution.remaining - amount)
        contribution.save(update_fields=["remaining"])
        return SettlementApplication.objects.create(
            contribution=contribution,
            amount=amount,
            operator=actor,
            at=timezone.now(),
        )


def _settlement_dto(application: SettlementApplication) -> OwnerSettlementDTO:
    """One application as the panel and the route answer it."""
    return OwnerSettlementDTO(
        id=application.pk,
        contribution_id=application.contribution_id,
        contribution_reference=contribution_reference(application.contribution_id),
        amount=quantize_money(application.amount),
        operator_id=application.operator_id,
        operator_name=application.operator.display_name,
        at=application.at,
    )


def _receiving_summary(record: ReceivingRecord) -> ReceivingSummary:
    """One record as the history's row: identity, operator and the immutable line totals (§4).

    The total is `Σ quantize_money(qty x unit_cost)` over the line snapshots — never a
    recalculation from today's master prices — and the line count is the prefetched `lines`.
    """
    lines = list(record.lines.all())
    return ReceivingSummary(
        id=record.pk,
        at=record.at,
        supplier_id=record.supplier_id,
        supplier_name=record.supplier.name,
        supplier_ref=record.supplier_ref,
        operator_id=record.operator_id,
        operator_name=record.operator.display_name,
        line_count=len(lines),
        total_cost=quantize_money(sum((line.line_cost for line in lines), Decimal("0"))),
    )


@dataclass(frozen=True, slots=True)
class ReceivingLineDTO:
    """One immutable line snapshot as the receiving detail shows it (PRD §2.4).

    `line_cost` is `qty x unit_cost` at the 2dp boundary, computed by the line model and never
    from today's product master.
    """

    id: int
    product_id: int
    sku: str
    name: str
    qty: Decimal
    unit_cost: Decimal
    retail_price: Decimal
    line_cost: Decimal
    update_master: bool


@dataclass(frozen=True, slots=True)
class ReceivingDetail:
    """One posted delivery in full: supplier, lines, operator and at (spec §7).

    The record is immutable (PRD §2.2), so this is a snapshot: the header's supplier and
    reference, the operator who posted it, the instant, every line at the cost and price it was
    received at, and the totals the history counts with.
    """

    id: int
    at: datetime
    supplier_id: int
    supplier_name: str
    supplier_ref: str | None
    operator_id: int
    operator_name: str
    owner_contribution_amount: Decimal | None
    total_cost: Decimal
    lines: tuple[ReceivingLineDTO, ...]


def receiving_detail(record_id: int | ReceivingRecord) -> ReceivingDetail:
    """One posted delivery with its immutable lines, in posting order (spec §7, PRD §2).

    A missing id is the model's own `DoesNotExist`, which the route turns into the API's 404.
    Lines are ordered by primary key — the order they were posted in — and their product's
    current SKU and name resolve even when that product has since been archived (PRD §1.4).
    """
    record = (
        ReceivingRecord.objects.select_related("supplier", "operator")
        .prefetch_related("lines__product")
        .get(pk=_pk(record_id))
    )
    lines = tuple(
        ReceivingLineDTO(
            id=line.pk,
            product_id=line.product_id,
            sku=line.product.sku,
            name=line.product.name,
            qty=line.qty,
            unit_cost=line.unit_cost,
            retail_price=line.retail_price,
            line_cost=line.line_cost,
            update_master=line.update_master,
        )
        for line in record.lines.all()
    )
    return ReceivingDetail(
        id=record.pk,
        at=record.at,
        supplier_id=record.supplier_id,
        supplier_name=record.supplier.name,
        supplier_ref=record.supplier_ref,
        operator_id=record.operator_id,
        operator_name=record.operator.display_name,
        owner_contribution_amount=record.owner_contribution_amount,
        total_cost=quantize_money(sum((line.line_cost for line in lines), Decimal("0"))),
        lines=lines,
    )


def shop_date_range(
    since_raw: Any = None, until_raw: Any = None
) -> tuple[datetime | None, datetime | None]:
    """Two `YYYY-MM-DD` filters as one half-open UTC range of shop days (README §4, §6).

    `since` starts at the shop-local midnight of the first day and `until` ends at the midnight
    *after* the last one, so a report's range never depends on a UTC `DATE()` and a DST day is
    exactly as long as the shop's clock made it. The `shop_day_bounds` read is function-local for
    the same reason every `app_settings` read in this module is (spec §9 Coupling).
    """
    from eixnpos.apps.app_settings.services import shop_day_bounds

    start = (
        None if _blank(since_raw) else shop_day_bounds(validation.clean_day(since_raw, "since"))[0]
    )
    end = (
        None if _blank(until_raw) else shop_day_bounds(validation.clean_day(until_raw, "until"))[1]
    )
    return start, end


def retail_prefill(cost: Any) -> Decimal:
    """The suggested retail price: ``cost x (1 + default_margin/100)``, half-up (spec §4).

    A **prefill only** (PRD §2.6): the client may show it beside the retail input and the operator
    decides what to save; this function stores nothing and the receiving line keeps whatever was
    entered. The margin comes from App Settings through its own service, function-locally so
    importing this module loads no other app's modules (§9 Coupling).
    """
    from eixnpos.apps.app_settings.services import get as get_settings

    amount = validation.clean_money(cost, "cost", required=True)
    margin = get_settings().default_margin
    return quantize_money(amount * (Decimal("1") + margin / Decimal("100")))


# ----------------------------------------------------------------------------------------- SKU


def sku(product_id: int, category_name: str | None) -> str:
    """The one SKU rule (§2; PRD §1.5): first letter + next two consonants + ``-`` + the id.

    ``BEVERAGES`` → ``bvr-0042``; ``OIL`` → ``olx-0042`` (one consonant, one ``X``); ``B`` →
    ``bxx-0042``. The 4-digit id is unique, so the code is deterministic with no uniqueness
    retry until ids pass 9 999 — then the number widens rather than truncating, and a test pins
    that (§2).

    `category_name` is the category's stored name, or the product name when it has no category
    (PRD §1.5). A source with no letter at all is the PRD's `gen` fallback. Only letters count as
    consonants: the spec's list comprehension as written would treat a space or a digit as one,
    and PRD §1.5 says "consonants", so the alphabetic filter is the PRD's word.
    """
    source = "" if category_name is None else str(category_name).strip().upper()
    letters = [character for character in source if character.isalpha()]
    if not letters:
        return f"gen-{product_id:04d}"
    first = letters[0]
    two = "".join(character for character in letters[1:] if character not in _VOWELS)[:2]
    return f"{first}{two.ljust(2, 'X')}-{product_id:04d}".lower()


# ----------------------------------------------------------------------------------- catalogue


def create_product(
    actor: Any, data: Mapping[str, Any], *, idempotency_key: str | None = None
) -> Product:
    """Insert an active product, assign its SKU once and audit the create (PRD §1.3, §1.5).

    The SKU is derived from the row's own id, so the insert writes a temporary unique value,
    learns the id it was given, and rewrites the column — all inside one transaction, which is
    the only moment the code is assignable. ``tax_category`` defaults to the seeded ``STANDARD``
    band (PRD §1.2). Cost, retail and minimum are optional: PRD §1.3 lets a non-stock item and a
    child product awaiting a mapping be created without prices.

    An `Idempotency-Key` makes a double-submitted create run once under
    `inventory.product_create` (README §6); a replay returns the product the first submission
    wrote and the same key with different details is a `409`.
    """
    _assert_fields(data, _CREATE_FIELDS)
    values = _clean_product(data)
    if values["is_pass_through"] and values["kind"] != Product.Kind.NON_STOCK:
        raise errors.pass_through_requires_non_stock()

    if idempotency_key is None:
        return _create_product(actor, values)

    proof = idempotency.fingerprint(actor=actor, payload=_product_payload(values))
    with idempotency.guard(PRODUCT_CREATE_SCOPE, idempotency_key, fingerprint=proof) as claim:
        if claim.replayed:
            return cast(Product, claim.result(Product))
        product = _create_product(actor, values)
        claim.complete(product)
    return product


def _create_product(actor: Any, values: Mapping[str, Any]) -> Product:
    """The insert itself; callers have cleaned the fields and own any idempotency claim."""
    with transaction.atomic():
        product = Product(sku=_pending_sku(), **values)
        try:
            with transaction.atomic():
                product.save()
        except IntegrityError:
            # The SKU column is unique; the temporary value colliding means a retry of the same
            # insert rather than bad input, so the client is told to retry, not to fix a field.
            raise errors.sku_conflict() from None
        source_name = values["category"].name if values["category"] else values["name"]
        product.sku = sku(product.pk, source_name)
        product.save(update_fields=["sku"])
        InventoryAuditEntry.record(actor, "created", product)
    return product


def update_product(
    actor: Any,
    product: Product | ProductDTO | int,
    data: Mapping[str, Any],
    expected_version: int,
) -> Product:
    """Edit the product master under optimistic locking, one audit row per changed field.

    The row is locked and `expected_version` is compared with the stored one (PRD §1.3): a stale
    form is ``409 version_conflict`` rather than a silent overwrite (PRD §7). Only changed fields
    are written and audited. SKU is never editable (PRD §1.5), and a stocked product holding
    quantity cannot become non-stock — its layers and on-hand would be orphaned (PRD §3.5).
    """
    version = validation.clean_expected_version(expected_version)
    _assert_fields(data, _UPDATE_FIELDS)
    reason = validation.clean_edit_reason(data.get("reason"))
    pk = _pk(product)

    with transaction.atomic():
        locked = Product.objects.select_for_update().select_related("category").get(pk=pk)
        if locked.version != version:
            raise errors.version_conflict()

        changes: dict[str, tuple[Any, Any]] = {}
        _change_name(locked, data, changes)
        _change_kind(locked, data, changes)
        _change_flag(locked, data, changes)
        _change_category(locked, data, changes)
        _change_supplier(locked, data, changes)
        _change_tax_category(locked, data, changes)
        for field in ("cost_price", "retail_price"):
            _change_money(locked, data, field, changes)
        _change_quantity(locked, data, "min_stock_level", changes)

        if locked.is_pass_through and locked.kind != Product.Kind.NON_STOCK:
            raise errors.pass_through_requires_non_stock()

        if not changes:
            return locked

        locked.version += 1
        locked.save(update_fields=[*changes, "version"])
        InventoryAuditEntry.record(actor, "updated", locked, changes, reason=reason)
    return locked


def archive_product(
    actor: Any,
    product: Product | ProductDTO | int,
    reason: str | None,
    *,
    idempotency_key: str | None = None,
) -> Product:
    """Archive a product, never delete it, with a reason on its audit row (PRD §1.4, §5).

    Archived products stay resolvable by every posted record that names them; they disappear
    from picking, receiving and low-stock lists. Archiving an already-archived product is the
    PRD's rejection, not a no-op, and the row lock serialises this with a concurrent edit. An
    `Idempotency-Key` makes a double-submitted archive run once under
    `inventory.product_archive` (README §6).
    """
    reason = validation.clean_reason(reason, action="archive")
    pk = _pk(product)
    if idempotency_key is None:
        return _archive_product(actor, pk, reason)
    proof = idempotency.fingerprint(actor=actor, payload={"product": pk, "reason": reason})
    with idempotency.guard(PRODUCT_ARCHIVE_SCOPE, idempotency_key, fingerprint=proof) as claim:
        if claim.replayed:
            return cast(Product, claim.result(Product))
        archived = _archive_product(actor, pk, reason)
        claim.complete(archived)
    return archived


def _archive_product(actor: Any, pk: int, reason: str) -> Product:
    with transaction.atomic():
        locked = Product.objects.select_for_update().get(pk=pk)
        if not locked.is_active:
            raise errors.product_already_archived()
        locked.is_active = False
        locked.version += 1
        locked.save(update_fields=["is_active", "version"])
        InventoryAuditEntry.record(actor, "archived", locked, reason=reason)
    return locked


def restore_product(
    actor: Any,
    product: Product | ProductDTO | int,
    reason: str | None,
    *,
    idempotency_key: str | None = None,
) -> Product:
    """Reactivate an archived product with a reason (PRD §1.4, §5).

    Restoring an active product is the PRD's rejection, not a silent no-op. The SKU is untouched:
    it was assigned once and history already refers to it (PRD §1.6). An `Idempotency-Key` makes
    a double-submitted restore run once under `inventory.product_restore` (README §6).
    """
    reason = validation.clean_reason(reason, action="restore")
    pk = _pk(product)
    if idempotency_key is None:
        return _restore_product(actor, pk, reason)
    proof = idempotency.fingerprint(actor=actor, payload={"product": pk, "reason": reason})
    with idempotency.guard(PRODUCT_RESTORE_SCOPE, idempotency_key, fingerprint=proof) as claim:
        if claim.replayed:
            return cast(Product, claim.result(Product))
        restored = _restore_product(actor, pk, reason)
        claim.complete(restored)
    return restored


def _restore_product(actor: Any, pk: int, reason: str) -> Product:
    with transaction.atomic():
        locked = Product.objects.select_for_update().get(pk=pk)
        if locked.is_active:
            raise errors.product_not_archived()
        locked.is_active = True
        locked.version += 1
        locked.save(update_fields=["is_active", "version"])
        InventoryAuditEntry.record(actor, "restored", locked, reason=reason)
    return locked


# ---------------------------------------------------------------------------------- categories


def create_category(
    name: Any, *, actor: Any = None, idempotency_key: str | None = None
) -> Category:
    """Create a category, uppercased by the model, refusing a duplicate name (PRD §1.6).

    A category has no audit table of its own — `InventoryAuditEntry`'s subject is a product — so
    there is no actor to record; the name and its uniqueness are the whole rule. An
    `Idempotency-Key` makes a double-submitted create run once under
    `inventory.category_create` (README §6), with the actor in the key's fingerprint.
    """
    cleaned = validation.clean_category_name(name)
    if idempotency_key is None:
        return _create_category(cleaned)
    proof = idempotency.fingerprint(actor=actor, payload={"name": cleaned})
    with idempotency.guard(CATEGORY_CREATE_SCOPE, idempotency_key, fingerprint=proof) as claim:
        if claim.replayed:
            return cast(Category, claim.result(Category))
        category = _create_category(cleaned)
        claim.complete(category)
    return category


def category_lookup(name: Any) -> Category | None:
    """The category whose name matches exactly after trimming and uppercasing (spec §7).

    This is the live check behind **+ Category** (PRD §1.6): the uniqueness rule the model
    enforces is the trimmed, uppercased name, so this comparison applies it too — `beverages `
    finds `BEVERAGES`. A blank name, or one longer than the column, cannot match any row and
    answers the miss shape, which lets the dialog ask on every keystroke. Archived categories
    still reserve their name, exactly as the create refusal says, so they answer here as well.
    """
    cleaned = "" if name is None else str(name).strip()
    if not cleaned or len(cleaned) > validation.CATEGORY_NAME_MAX:
        return None
    return Category.objects.filter(name=cleaned.upper()).first()


def _create_category(cleaned: str) -> Category:
    with transaction.atomic():
        existing = Category.objects.filter(name__iexact=cleaned).first()
        if existing is not None:
            raise errors.category_exists(existing.pk, existing.name)
        try:
            # A savepoint: a lost race leaves the outer transaction usable for the lookup that
            # names the winner; the unique index is the arbiter.
            with transaction.atomic():
                return Category.objects.create(name=cleaned)
        except IntegrityError:
            clash = Category.objects.select_for_update().get(name__iexact=cleaned)
            raise errors.category_exists(clash.pk, clash.name) from None


def rename_category(category: Category | int, name: Any) -> Category:
    """Rename a category. Existing SKUs keep the letters they were minted with (PRD §1.6).

    The rename is a display change only: a produced SKU embeds the *old* name's consonants and
    is never rewritten (§2), so this service touches no product.
    """
    cleaned = validation.clean_category_name(name)
    pk = _pk(category)
    with transaction.atomic():
        locked = Category.objects.select_for_update().get(pk=pk)
        if locked.name == cleaned.upper():
            return locked
        other = Category.objects.filter(name__iexact=cleaned).exclude(pk=locked.pk).first()
        if other is not None:
            raise errors.category_exists(other.pk, other.name)
        locked.name = cleaned
        try:
            # A savepoint: a lost race leaves the outer transaction usable for the lookup that
            # names the winner; the unique index is the arbiter.
            with transaction.atomic():
                locked.save(update_fields=["name"])
        except IntegrityError:
            clash = Category.objects.select_for_update().get(name__iexact=cleaned)
            raise errors.category_exists(clash.pk, clash.name) from None
    return locked


def archive_category(
    category: Category | int,
    *,
    actor: Any = None,
    idempotency_key: str | None = None,
) -> Category:
    """Archive a category, never delete it (spec §7: archive only; PRD §1.6).

    Archived categories stay resolvable by the products that reference them; they are refused as
    the category of a *new* product. Archiving an archived category is rejected, not a no-op.
    An `Idempotency-Key` makes a double-submitted archive run once under
    `inventory.category_archive` (README §6). The category has no audit table of its own, so the
    actor is part of the key's fingerprint rather than a row.
    """
    pk = _pk(category)
    if idempotency_key is None:
        return _archive_category(pk)
    proof = idempotency.fingerprint(actor=actor, payload={"category": pk})
    with idempotency.guard(CATEGORY_ARCHIVE_SCOPE, idempotency_key, fingerprint=proof) as claim:
        if claim.replayed:
            return cast(Category, claim.result(Category))
        archived = _archive_category(pk)
        claim.complete(archived)
    return archived


def _archive_category(pk: int) -> Category:
    with transaction.atomic():
        locked = Category.objects.select_for_update().get(pk=pk)
        if locked.is_archived:
            raise errors.category_already_archived()
        locked.is_archived = True
        locked.save(update_fields=["is_archived"])
    return locked


def category_page(
    *,
    status: Any = None,
    search: Any = None,
    page: Any = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
) -> dict[str, Any]:
    """One page of categories by name — the category management screen's list (PRD §1.6).

    The default view is **all** categories rather than only the active ones: §7 defines no
    restore route, so an archived row must still be visible or it could never be found again.
    `status=active` is what a product form passes to its selector. Search is on the name.
    """
    rows = Category.objects.all()
    chosen_status = _status(status, default="all")
    if chosen_status != "all":
        rows = rows.filter(is_archived=chosen_status == "archived")
    term = "" if search is None else str(search).strip()
    if term:
        rows = rows.filter(name__icontains=term)
    return paginate(
        rows.order_by("name", "pk"),
        page=validation.clean_page(page),
        page_size=page_size,
        serialize=lambda category: category,
    )


# ------------------------------------------------------------------------------ stock: consume


class ConsumedLayer(NamedTuple):
    """One layer's contribution to a consumption: the id, the quantity and the frozen cost.

    A `NamedTuple`, so a caller that only needs the total cost can unpack it as the spec writes
    it — `[(layer_id, qty, unit_cost)]` (§3) — while a reader sees named fields.
    """

    layer_id: int
    qty: Decimal
    unit_cost: Decimal


def assert_stockable(lines: Iterable[tuple[int | Product, Any]]) -> None:
    """Refuse a batch of take-from-stock requirements before the caller writes anything (§3).

    Sales calls this once per cart, before its first write, so an oversell on the third line
    leaves no sale, no number and no tender behind (sales spec §8 "Atomicity"). The
    requirements are **aggregated per product** first: two cart lines of the same product are
    one claim on the layers, and a per-line check would pass a cart that oversells the product
    across its own lines.

    The figure compared is the one `consume_fifo` refuses on — the sum of the layers that still
    hold stock, not the denormalised `on_hand_qty` — so the pre-check and the writer cannot
    disagree about what is available. It is a snapshot: `consume_fifo` re-locks the product and
    its layers and stays the arbiter when another till sells the same unit in between. Nothing
    is written here, and nothing is locked beyond the read.

    A missing product is the model's own `Product.DoesNotExist` (README §6: the caller's 404),
    and a shortfall raises the same `insufficient_stock` a refused consumption would, naming the
    product and the shortfall.
    """
    wanted: dict[int, Decimal] = {}
    for product, qty in lines:
        pk = _pk(product)
        wanted[pk] = wanted.get(pk, Decimal("0")) + validation.clean_positive_quantity(qty)

    if not wanted:
        return

    products = Product.objects.in_bulk(sorted(wanted))
    for pk in sorted(wanted):
        product = products.get(pk)
        if product is None:
            raise Product.DoesNotExist(f"product {pk} does not exist: nothing can be sold from it")
        available = FifoLayer.objects.filter(product_id=pk, qty_remaining__gt=0).aggregate(
            total=Sum("qty_remaining")
        )["total"] or Decimal("0")
        if available < wanted[pk]:
            raise errors.insufficient_stock(product, wanted[pk], available)


def consume_fifo(
    product_id: int | Product,
    qty: Any,
    source: tuple[str, int | None],
    operator: Any,
    *,
    at: datetime | None = None,
    note: str | None = None,
) -> list[ConsumedLayer]:
    """Take ``qty`` from the oldest layers first, or refuse before writing anything (§3).

    The lock is on the layers, not the product: `SELECT … FOR UPDATE` over ``qty_remaining > 0``
    ordered by ``(received_at, id)`` makes two concurrent consumers of one product serialise, so
    the same unit cannot be allocated twice (the §9 "Concurrency" row). The shortfall is totalled
    **before** the first write and raises `insufficient_stock`, naming the product and the
    shortfall — a rolled-back transaction would write nothing anyway, but a caller that catches
    the refusal must not find a half-consumed product.

    Each consumed layer writes one movement (decision: one per layer, so the ledger links layer to
    movement) and `on_hand_qty` falls by ``qty``. The ``operator`` is the movement's required
    attribution (§1); ``source`` is the caller's `(source_type, source_id)` document pair.
    ``at`` pins every movement to one instant. A repack sets it so its consumed rows and its
    created row share the exact timestamp the execution began, which is what makes the two halves
    of one execution one audit record in `repack_history` (§5); every other caller omits it.
    ``note`` rides every movement the call writes, so an adjustment's per-layer rows carry the
    line's cause and note and the product's history explains itself without a second lookup
    (PRD "Data and audit requirements").
    """
    wanted = validation.clean_positive_quantity(qty)
    source_type, source_id = validation.clean_source(source)
    posted_at = timezone.now() if at is None else at
    pk = _pk(product_id)

    with transaction.atomic():
        # The product row is locked for the duration: `on_hand_after` on each movement must be
        # the figure this transaction produced, not a value another writer moved underneath it.
        product = Product.objects.select_for_update().get(pk=pk)
        layers = list(
            FifoLayer.objects.select_for_update()
            .filter(product_id=product.pk, qty_remaining__gt=0)
            .order_by("received_at", "pk")
        )
        available = sum((layer.qty_remaining for layer in layers), Decimal("0"))
        if available < wanted:
            raise errors.insufficient_stock(product, wanted, available)

        plan: list[tuple[FifoLayer, Decimal]] = []
        needed = wanted
        for layer in layers:
            if needed <= 0:
                break
            take = min(layer.qty_remaining, needed)
            plan.append((layer, take))
            needed -= take

        on_hand = product.on_hand_qty
        consumed: list[ConsumedLayer] = []
        for layer, take in plan:
            layer.qty_remaining -= take
            layer.save(update_fields=["qty_remaining"])
            on_hand -= take
            StockMovement.objects.create(
                product=product,
                qty_delta=-take,
                source_type=source_type,
                source_id=source_id,
                unit_cost=layer.unit_cost,
                on_hand_after=on_hand,
                operator=operator,
                at=posted_at,
                note=note,
            )
            consumed.append(ConsumedLayer(layer.pk, take, layer.unit_cost))

        Product.objects.filter(pk=product.pk).update(on_hand_qty=F("on_hand_qty") - wanted)
    return consumed


# ------------------------------------------------------------------------------- stock: restore


def restore_stock(
    product_id: int | Product,
    qty: Any,
    unit_cost: Any,
    source: tuple[str, int | None],
    operator: Any,
) -> FifoLayer:
    """Put stock back as a **new** layer at the captured cost (decision I3, PRD §3.2).

    A void or a return restores the quantity it took at the exact unit cost the sale line
    captured. The old layer may already have been consumed downstream, so re-incrementing it
    would invent stock that has since been sold; a new layer at the supplied cost is the only
    honest record. One movement and an on-hand increment accompany it — `_stock_in` is the one
    writer both this and receiving use, so the layer, its movement and the product can never
    disagree about what happened.
    """
    return _stock_in(product_id, qty, unit_cost, source, operator)


# -------------------------------------------------------------------------- stock: guarded delta


def apply_stock_delta(
    product_id: int | Product,
    delta: Any,
    source: tuple[str, int | None],
    unit_cost: Any = None,
    *,
    operator: Any,
    note: str | None = None,
) -> Product:
    """Move on-hand by ``delta`` with the floor check and the write in one statement (A3).

    The guard is the compare-and-set of inventory-adjustments §4::

        UPDATE product SET on_hand_qty = on_hand_qty + :delta, version = version + 1
         WHERE id = :id AND on_hand_qty + :delta >= 0;

    so the check cannot race a concurrent sale's decrement and cannot deadlock against the
    `FifoLayer` locks `consume_fifo` takes. A zero-row update is `errors.StockBelowZero` carrying
    the product, the on-hand it saw and the delta — the adjustment post collects those as one
    blocked line rather than aborting on the first (its §4).

    A **gain** writes its one movement here at ``unit_cost``; a **loss** writes none, because
    `consume_fifo` records one movement per layer it consumed. This function never creates a
    layer: that is the caller's (the adjustment's positive line), so stock cannot be invented by
    a quantity update.
    """
    amount = validation.clean_signed_quantity(delta)
    source_type, source_id = validation.clean_source(source)
    pk = _pk(product_id)

    with transaction.atomic():
        if amount == 0:
            # A zero delta is a no-op, not a version bump: the adjustment skips such lines.
            return Product.objects.get(pk=pk)

        if amount < 0:
            updated = Product.objects.filter(pk=pk, on_hand_qty__gte=-amount).update(
                on_hand_qty=F("on_hand_qty") + amount,
                version=F("version") + 1,
            )
            if not updated:
                # A missing product raises its own DoesNotExist here; an existing one that
                # failed the floor is the documented blocker.
                product = Product.objects.get(pk=pk)
                raise errors.StockBelowZero(product, amount)
            return Product.objects.get(pk=pk)

        updated = Product.objects.filter(pk=pk).update(
            on_hand_qty=F("on_hand_qty") + amount,
            version=F("version") + 1,
        )
        if not updated:
            raise Product.DoesNotExist(f"Product {pk} no longer exists")
        product = Product.objects.get(pk=pk)

        cost = validation.clean_money(unit_cost, "unit_cost", required=False)
        StockMovement.objects.create(
            product=product,
            qty_delta=amount,
            source_type=source_type,
            source_id=source_id,
            unit_cost=cost,
            on_hand_after=product.on_hand_qty,
            operator=operator,
            note=note,
        )
    return product


# ---------------------------------------------------------------------------------- receiving


@dataclass(frozen=True, slots=True)
class _ReceivingHeader:
    """The cleaned header of one delivery: supplier, their reference and the owner's money."""

    supplier_id: int
    supplier_ref: str | None
    owner_contribution_amount: Decimal | None


@dataclass(frozen=True, slots=True)
class _ReceivingLineInput:
    """One cleaned line, before any row exists: an existing product or a new one's fields."""

    index: int
    product_id: int | None
    name: str | None
    category_id: int | None
    qty: Decimal
    unit_cost: Decimal
    retail_price: Decimal
    update_master: bool
    min_stock_level: Decimal | None
    min_stock_provided: bool


def post_receiving(
    actor: Any,
    header: Mapping[str, Any],
    lines: Iterable[Mapping[str, Any]],
    idempotency_key: str | None = None,
) -> ReceivingRecord:
    """Post one delivery: record, lines, a layer and a movement each, one transaction (§4).

    The header is ``{supplier, supplier_ref?, owner_contribution_amount?}`` — the supplier id, the
    supplier's own document number (PRD §2.6) and the amount the owner personally funded. A line
    is either an existing product (``product``/``product_id``) or a new one (``name`` and
    ``category``), with ``qty``, ``unit_cost``, ``retail_price``, optional ``min_stock_level`` and
    ``update_master`` (default checked, PRD §2.7).

    One transaction covers everything §4 asks for: the supplier is asserted active, every line is
    validated, the record and its immutable lines are written, each line gets exactly one FIFO
    layer and one ``RECEIVE`` movement, and on-hand rises **under a row lock** so two concurrent
    receivings of one product both commit with the right total. A ticked line with an existing
    product rewrites the master (cost, retail, supplier, minimum) inside the same transaction and
    audits each changed field; an unticked one leaves the master alone. An owner-funded header
    writes an `OwnerContribution(remaining=amount)` capped at the delivery total — recording it
    never settles anything (PRD §6.3).

    `Idempotency-Key` under `inventory.receive` makes the post run once; a replay returns the
    record the first submission wrote, and the same key with different details is a `409`.
    """
    cleaned_header = _clean_header(header)
    cleaned_lines = _clean_lines(lines)
    _assert_contribution_within_total(cleaned_header, cleaned_lines)

    if idempotency_key is None:
        return _post_receiving(actor, cleaned_header, cleaned_lines)

    proof = idempotency.fingerprint(
        actor=actor, payload=_receiving_payload(cleaned_header, cleaned_lines)
    )
    with idempotency.guard(RECEIVE_SCOPE, idempotency_key, fingerprint=proof) as claim:
        if claim.replayed:
            return cast(ReceivingRecord, claim.result(ReceivingRecord))
        record = _post_receiving(actor, cleaned_header, cleaned_lines)
        claim.complete(record)
    return record


def _post_receiving(
    actor: Any, header: _ReceivingHeader, lines: list[_ReceivingLineInput]
) -> ReceivingRecord:
    """The write itself; callers have cleaned the inputs, this owns the lock and the transaction."""
    from eixnpos.apps.suppliers.services import assert_active

    posted_at = timezone.now()
    with transaction.atomic():
        try:
            supplier = assert_active(header.supplier_id)
        except ObjectDoesNotExist:
            raise _field_error("supplier", "Select a supplier that exists.") from None

        locked = _lock_received_products(lines)
        for line in lines:
            if line.product_id is None:
                continue
            product = locked[line.product_id]
            if not product.is_active:
                raise errors.product_archived(product)
            if product.kind != Product.Kind.STOCKED:
                raise errors.product_not_stocked(product)

        record = ReceivingRecord.objects.create(
            supplier_id=supplier.id,
            supplier_ref=header.supplier_ref,
            operator=actor,
            at=posted_at,
            owner_contribution_amount=header.owner_contribution_amount,
        )

        resolved: list[tuple[_ReceivingLineInput, Product]] = []
        for line in lines:
            if line.product_id is None:
                product = _create_received_product(actor, line, supplier.id)
            else:
                product = locked[line.product_id]
            resolved.append((line, product))

        for line, product in resolved:
            ReceivingLine.objects.create(
                record=record,
                product=product,
                qty=line.qty,
                unit_cost=line.unit_cost,
                retail_price=line.retail_price,
                update_master=line.update_master,
            )
            _stock_in(
                product,
                line.qty,
                line.unit_cost,
                (Source.RECEIVE, record.pk),
                actor,
                at=posted_at,
            )

        for line, product in resolved:
            if line.product_id is not None and line.update_master:
                _apply_master_update(actor, product, line, supplier.id)

        if header.owner_contribution_amount is not None:
            OwnerContribution.objects.create(
                record=record,
                amount=header.owner_contribution_amount,
                remaining=header.owner_contribution_amount,
                at=posted_at,
            )
    return record


def _lock_received_products(lines: list[_ReceivingLineInput]) -> dict[int, Product]:
    """Lock every existing product a delivery names, in id order, before any stock moves.

    Ordering by primary key is what stops two multi-line deliveries naming the same products in
    opposite orders from deadlocking each other: both transactions walk the same sequence.
    """
    ids = sorted({line.product_id for line in lines if line.product_id is not None})
    if not ids:
        return {}
    locked = {
        product.pk: product
        for product in Product.objects.select_for_update().filter(pk__in=ids).order_by("pk")
    }
    for line in lines:
        if line.product_id is not None and line.product_id not in locked:
            raise _line_error(line.index, "product", "Select a product that exists.")
    return locked


def _create_received_product(actor: Any, line: _ReceivingLineInput, supplier_id: int) -> Product:
    """Create a new-product line's catalogue row, SKU from its category (PRD §1.5, §2.4).

    New-product lines establish the master from the entered values (PRD §2.7), so the product is
    created already stocked, with the header's supplier and the line's cost, retail and minimum.
    The category must be a real active one; the SKU is minted from the name it has right now.
    """
    if line.category_id is not None:
        category = Category.objects.filter(pk=line.category_id).first()
        if category is None:
            raise _line_error(line.index, "category", "Select a category that exists.")
        if category.is_archived:
            raise _line_error(
                line.index,
                "category",
                f"The category {category.name} is archived; choose an active one.",
            )
    try:
        return create_product(
            actor,
            {
                "name": line.name,
                "kind": Product.Kind.STOCKED,
                "category": line.category_id,
                "supplier": supplier_id,
                "cost_price": line.unit_cost,
                "retail_price": line.retail_price,
                "min_stock_level": line.min_stock_level,
            },
        )
    except ValidationError as exc:
        raise _rekey(exc, line.index) from None


def _apply_master_update(
    actor: Any, product: Product, line: _ReceivingLineInput, supplier_id: int
) -> None:
    """Write a ticked line's values onto the product master and audit each changed field (§4).

    Only fields that actually moved are written and audited (README §7). The supplier is the
    header's — a delivery always says who it came from — and the minimum is only considered when
    the line carried the key, so an untouched minimum is not silently cleared. The version bumps
    so an edit form opened before the delivery gets a `409` rather than overwriting it.
    """
    changes: dict[str, tuple[Any, Any]] = {}
    columns: list[str] = []

    def take(field: str, column: str, new: Any) -> None:
        old = getattr(product, column)
        if new != old:
            changes[field] = (old, new)
            setattr(product, column, new)
            columns.append(column)

    take("cost_price", "cost_price", line.unit_cost)
    take("retail_price", "retail_price", line.retail_price)
    take("supplier", "supplier_id", supplier_id)
    if line.min_stock_provided:
        take("min_stock_level", "min_stock_level", line.min_stock_level)

    if not changes:
        return
    product.version += 1
    product.save(update_fields=[*columns, "version"])
    InventoryAuditEntry.record(actor, "updated", product, changes)


# ----------------------------------------------------------------------------- opening stock


@dataclass(frozen=True, slots=True)
class _OpeningRow:
    """One cleaned CSV row: the product to create and the layer its quantity lands on.

    The row carries the category's **name** as well as the resolved `Category`, because an
    unknown name is created by the commit rather than refused (PRD §5): `category` is `None` for
    a name the file adds, and that name is what the commit creates once. One plan drives both the
    preview and the commit, so neither can disagree about which categories a file brings.
    """

    row: int
    name: str
    category: Category | None
    category_name: str
    cost: Decimal
    qty: Decimal
    price: Decimal
    min_stock: Decimal


def add_opening_stock(
    actor: Any,
    product_id: int | Product,
    qty: Any,
    unit_cost: Any,
    note: str | None,
    *,
    idempotency_key: str | None = None,
) -> FifoLayer:
    """Add opening stock to an existing active stocked product — the manual path (PRD §5).

    The §6 CSV import creates *new* products; this is the one-off path for a product already in
    the catalogue. It writes one `OPENING_STOCK` layer, one movement (the note rides it) and
    increments on-hand, all in one transaction under the product's row lock. A non-stock product
    has nothing to add to and an archived one is out of every stock flow, so both are refused.

    `Idempotency-Key` under `inventory.opening_stock` makes the post run once; a replay returns
    the layer the first call wrote. There is no opening-stock header table in §1, so the layer's
    `source_id` is null: the operator and timestamp on the layer and its movement are the audit.
    """
    quantity = validation.clean_positive_quantity(qty)
    cost = validation.clean_money(unit_cost, "unit_cost", required=True)
    assert cost is not None  # required=True: the helper returns a Decimal or raises
    cleaned_note = validation.clean_note(note)
    pk = _pk(product_id)

    if idempotency_key is None:
        return _add_opening_stock(actor, pk, quantity, cost, cleaned_note)

    proof = idempotency.fingerprint(
        actor=actor,
        payload={
            "product": pk,
            "qty": str(quantity),
            "unit_cost": str(cost),
            "note": cleaned_note,
        },
    )
    with idempotency.guard(OPENING_STOCK_SCOPE, idempotency_key, fingerprint=proof) as claim:
        if claim.replayed:
            return cast(FifoLayer, claim.result(FifoLayer))
        layer = _add_opening_stock(actor, pk, quantity, cost, cleaned_note)
        claim.complete(layer)
    return layer


def _add_opening_stock(
    actor: Any, pk: int, qty: Decimal, cost: Decimal, note: str | None
) -> FifoLayer:
    with transaction.atomic():
        product = Product.objects.select_for_update().get(pk=pk)
        if not product.is_active:
            raise errors.product_archived(product)
        if product.kind != Product.Kind.STOCKED:
            raise errors.product_not_stocked(product)
        return _stock_in(product, qty, cost, (Source.OPENING_STOCK, None), actor, note=note)


@dataclass(frozen=True, slots=True)
class OpeningStockRowError:
    """One column of one CSV row that the import refuses, as the preview names it (PRD §5)."""

    field: str | None
    message: str

    def as_dict(self) -> dict[str, str | None]:
        return {"field": self.field, "message": self.message}


@dataclass(frozen=True, slots=True)
class OpeningStockRowVerdict:
    """One data row of the CSV: what it says, and every reason it cannot be imported.

    `line` is the 1-based data row — the header is line 1 — the number the operator finds in a
    spreadsheet. `values` is the six cells as typed, so the preview shows the file's own figures
    beside the verdict; `plan` is the cleaned plan entry and is present only on a clean row, which
    is what lets the commit reuse the preview's work instead of validating a second time.

    `new_category` is the name this row makes the import create, and `similar_to` the existing
    category it resembles — the warning the preview shows, never a refusal (PRD §5). Both stay
    `None` on a refused row: a row that is not imported adds nothing.
    """

    line: int
    values: dict[str, str]
    errors: tuple[OpeningStockRowError, ...] = ()
    plan: _OpeningRow | None = None
    new_category: str | None = None
    similar_to: str | None = None

    @property
    def ok(self) -> bool:
        return not self.errors

    def refused(self, error: OpeningStockRowError) -> OpeningStockRowVerdict:
        """This row with one more refusal — the duplicate checks run after its fields pass."""
        return OpeningStockRowVerdict(self.line, self.values, (*self.errors, error))

    def as_dict(self) -> dict[str, Any]:
        return {
            "line": self.line,
            "values": dict(self.values),
            "errors": [error.as_dict() for error in self.errors],
            "new_category": self.new_category,
            "similar_to": self.similar_to,
        }


@dataclass(frozen=True, slots=True)
class NewCategory:
    """One category the file will add, as the preview lists it above the rows (PRD §5)."""

    name: str
    similar_to: str | None = None

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"name": self.name}
        if self.similar_to is not None:
            payload["similar_to"] = self.similar_to
        return payload


@dataclass(frozen=True, slots=True)
class OpeningStockLine:
    """One row of a committed batch: the product it created and the figures it stored."""

    product_id: int
    sku: str
    name: str
    qty: Decimal
    unit_cost: Decimal
    line_cost: Decimal

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.product_id,
            "sku": self.sku,
            "name": self.name,
            "qty": str(quantize_quantity(self.qty)),
            "cost": str(quantize_money(self.unit_cost)),
            "line_cost": str(quantize_money(self.line_cost)),
        }


@dataclass(frozen=True, slots=True)
class OpeningStockImport:
    """What one pass over an opening-stock CSV found, and what a commit wrote (PRD §5).

    `dry_run` answers with the rows and nothing else; a commit answers with them too, so a screen
    that commits trusts exactly the verdicts it previewed. `lines` is empty on a dry run and on a
    replay: a replay changed nothing, and the batch it would describe was never written now.
    """

    rows: tuple[OpeningStockRowVerdict, ...]
    lines: tuple[OpeningStockLine, ...] = ()
    replayed: bool = False

    @property
    def ok_count(self) -> int:
        return sum(1 for row in self.rows if row.ok)

    @property
    def error_count(self) -> int:
        return len(self.rows) - self.ok_count

    @property
    def total_cost(self) -> Decimal:
        return quantize_money(sum((line.line_cost for line in self.lines), Decimal("0.00")))

    @property
    def new_categories(self) -> tuple[NewCategory, ...]:
        """The categories the file adds, in first-appearance order (PRD §5, spec §7).

        Derived from the verdicts rather than tracked beside them, so the preview, the commit and
        `manage.py` all read the same answer: a row that adds a name contributes it once, at the
        position of its first row; a refused row contributes nothing, because it is not imported;
        and a replay (no verdicts) adds nothing.
        """
        return _new_category_plan(self.rows)


def parse_opening_stock_csv(content: bytes) -> tuple[list[dict[str, str]], str]:
    """Parse the file into stripped column mappings and its SHA-256 (PRD §5, spec §6).

    The digest covers the bytes as written, so the default idempotency key is the file's identity
    rather than the moment it ran. A completely blank line is skipped; a short or long row is
    refused with its physical line number, because silently shifting columns would create the
    wrong products. `errors.OpeningStockCsvError` means the file itself is unusable; a bad *row*
    is `validate_opening_stock_rows`' business and does not stop the parse.
    """
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise errors.OpeningStockCsvError(f"the file is not UTF-8 text: {exc}") from None

    reader = csv.DictReader(io.StringIO(text))
    fieldnames = list(reader.fieldnames or [])
    expected = list(OPENING_STOCK_COLUMNS)
    if len(fieldnames) != len(expected) or set(fieldnames) != set(expected):
        raise errors.OpeningStockCsvError(
            f"the file must have exactly the columns {','.join(expected)}; found "
            f"{','.join(fieldnames) or 'no header'}"
        )

    rows: list[dict[str, str]] = []
    for raw in reader:
        extra = raw.pop(None, None)
        if extra and any(cell.strip() for cell in extra if cell):
            raise errors.OpeningStockCsvError(
                f"line {reader.line_num}: expected {len(expected)} columns, found more"
            )
        row = {name: (raw.get(name) or "").strip() for name in expected}
        if not any(row.values()):
            continue
        rows.append(row)

    if not rows:
        raise errors.OpeningStockCsvError("the file has no data rows")
    return rows, hashlib.sha256(content).hexdigest()


def validate_opening_stock_rows(
    rows: Iterable[Mapping[str, Any]],
) -> list[OpeningStockRowVerdict]:
    """Judge every row of the file without writing, one verdict per row (PRD §5, §9).

    This is the one validator: the CSV screen's dry run, its commit and `manage.py
    import_opening_stock` all read its answer, so a file cannot preview clean and fail on commit
    for a reason the preview had the information to show. Unlike the commit, it never stops at the
    first bad row — the operator is looking at a whole spreadsheet, not one form.
    """
    if isinstance(rows, (str, bytes, Mapping)) or not isinstance(rows, Iterable):
        raise TypeError("rows must be an iterable of column mappings")

    verdicts: list[OpeningStockRowVerdict] = []
    seen: dict[tuple[str, str], int] = {}
    known_names: dict[str, set[str]] = {}
    # The catalogue, keyed by upper-cased name: one read answers both "does this name exist?" and
    # "what does a new name look like?" for every row (PRD §5's similarity warning).
    categories: dict[str, Category | None] = {
        category.name.upper(): category for category in Category.objects.all()
    }

    for index, raw in enumerate(rows, start=1):
        verdict = _opening_verdict(index, raw, categories)
        plan = verdict.plan
        if plan is not None:
            verdict = _check_opening_duplicate(verdict, plan, seen, known_names)
        verdicts.append(verdict)
    return verdicts


def opening_stock_import(
    actor: Any,
    content: bytes,
    *,
    dry_run: bool = False,
    idempotency_key: str | None = None,
) -> OpeningStockImport:
    """Import an opening-stock CSV — the one parser behind the command and the screen (§6, §7).

    `dry_run` answers the per-row verdicts and writes nothing; a plain call commits the same file
    all-or-nothing in one transaction, and a file with any refused row writes nothing and raises
    `errors.opening_stock_invalid` carrying those same verdicts.

    The run is idempotent under `inventory.opening_stock`. Without `idempotency_key` the key is the
    file's SHA-256, so re-submitting the same file replays the first run instead of duplicating
    it (`replayed=True`, no lines); the caller may pass its own key instead. The key is claimed
    before the rows are judged, because a retry of a file that already committed would otherwise
    be refused for the duplicates that same commit created.
    """
    rows, digest = parse_opening_stock_csv(content)
    if dry_run:
        return OpeningStockImport(tuple(validate_opening_stock_rows(rows)))

    key = idempotency_key or f"opening-stock-{digest}"
    proof = idempotency.fingerprint(actor=actor, payload={"sha256": digest})
    with idempotency.guard(OPENING_STOCK_SCOPE, str(key), fingerprint=proof) as claim:
        if claim.replayed:
            return OpeningStockImport((), replayed=True)

        verdicts = validate_opening_stock_rows(rows)
        result = OpeningStockImport(tuple(verdicts))
        if result.error_count:
            raise errors.opening_stock_invalid(
                [verdict.as_dict() for verdict in verdicts],
                result.ok_count,
                result.error_count,
                new_categories=[category.as_dict() for category in result.new_categories],
            )

        plan = [cast(_OpeningRow, verdict.plan) for verdict in verdicts]
        products = _commit_plan(actor, plan, batch=digest)
        claim.complete(products[0])

    return OpeningStockImport(
        tuple(verdicts),
        tuple(
            OpeningStockLine(
                product_id=product.pk,
                sku=product.sku,
                name=product.name,
                qty=row.qty,
                unit_cost=row.cost,
                line_cost=quantize_money(row.qty * row.cost),
            )
            for row, product in zip(plan, products, strict=True)
        ),
    )


def import_opening_stock_rows(actor: Any, rows: Iterable[Mapping[str, Any]]) -> list[Product]:
    """Create one stocked product and its opening layer per CSV row, all or nothing (§6).

    Rows carry the six columns of `OPENING_STOCK_COLUMNS` as strings (the command has parsed and
    stripped them). The import is **create-only** (decision I4): a category the file names and
    the catalogue does not have is created here, once per name, and audited; an **archived**
    category is still an error. A name that already exists in that category — in the file or in
    the catalogue, archived included — is refused, and the whole file is one transaction, so a
    bad row leaves no product, no category, no layer and no movement behind.

    `errors.OpeningStockImportError` names the 1-based data row (the header is line 1) and the
    column at fault; the command renders it as a `CommandError`, and a caller that runs the import
    from code gets the same detail. The command claims `inventory.opening_stock` around this call
    (its default key is the file's digest); a direct caller owns its own guard. There is no file
    here, so the categories this path creates carry no batch.
    """
    return _commit_plan(actor, _plan_opening_rows(rows))


def _commit_plan(actor: Any, plan: list[_OpeningRow], *, batch: str | None = None) -> list[Product]:
    """Write a validated plan: the categories it adds, then one product per row, in one transaction.

    PRD §5: the categories the file names are created **once per distinct name, before the
    products that reference them, inside this transaction**, so a row that fails while writing
    takes the categories with it. Each creation is audited against the operator, the category, the
    reason `CATEGORY_IMPORT_REASON` and the batch — the file's digest, the same identity the
    replay guard keys on, so the trail names which import a name came in.
    """
    posted_at = timezone.now()
    products: list[Product] = []
    with transaction.atomic():
        created = _resolve_import_categories(actor, plan, batch)
        for row in plan:
            category = (
                row.category if row.category is not None else created[row.category_name.upper()]
            )
            product = create_product(
                actor,
                {
                    "name": row.name,
                    "kind": Product.Kind.STOCKED,
                    "category": category.pk,
                    "cost_price": row.cost,
                    "retail_price": row.price,
                    "min_stock_level": row.min_stock,
                },
            )
            _stock_in(
                product,
                row.qty,
                row.cost,
                (Source.OPENING_STOCK, None),
                actor,
                at=posted_at,
            )
            products.append(product)
    return products


def _resolve_import_categories(
    actor: Any, plan: list[_OpeningRow], batch: str | None
) -> dict[str, Category]:
    """Resolve or create every category the plan names, keyed by its upper-cased name (§6).

    The commit re-resolves rather than trusting an id the preview held: a name the catalogue
    gained between preview and commit is used, not duplicated, and only a name still missing is
    created — and audited — here.
    """
    resolved: dict[str, Category] = {}
    for row in plan:
        key = row.category_name.upper()
        if row.category is not None or key in resolved:
            continue
        category = Category.objects.filter(name__iexact=row.category_name).first()
        if category is None:
            category = _create_category(row.category_name)
            CategoryAuditEntry.record(
                actor,
                "created",
                category,
                reason=CATEGORY_IMPORT_REASON,
                source=CategoryAuditEntry.Source.OPENING_STOCK_IMPORT,
                batch=batch,
            )
        resolved[key] = category
    return resolved


def _plan_opening_rows(rows: Iterable[Mapping[str, Any]]) -> list[_OpeningRow]:
    """Validate every row and refuse the first bad one before a single product is written (§6).

    The verdicts come from `validate_opening_stock_rows` — the same pass the CSV screen's preview
    renders — so the command and the route cannot disagree about a file, and the row and column
    the command names are the ones the preview names.
    """
    verdicts = validate_opening_stock_rows(rows)
    plan: list[_OpeningRow] = []
    for verdict in verdicts:
        if verdict.errors:
            first = verdict.errors[0]
            raise errors.OpeningStockImportError(verdict.line, first.message, first.field)
        plan.append(cast(_OpeningRow, verdict.plan))

    if not plan:
        raise ValueError("the opening-stock import has no rows")
    return plan


def _check_opening_duplicate(
    verdict: OpeningStockRowVerdict,
    plan: _OpeningRow,
    seen: dict[tuple[str, str], int],
    known_names: dict[str, set[str]],
) -> OpeningStockRowVerdict:
    """Refuse a name that repeats in the file or already exists in that category (PRD §5).

    Create-only means no silent merge: a match against the catalogue — archived rows included —
    is an error, not an update. The category half of the key is its name, not its id, because a
    category the file adds has no id until the commit creates it; the name is what the import
    groups by either way.
    """
    category_key = plan.category_name.upper()
    # An existing category is named as the catalogue stores it; one the file adds as it will be
    # created (uppercased), so both messages read the way the screen shows the name.
    label = plan.category.name if plan.category is not None else category_key
    key = (category_key, normalise_name(plan.name))
    first = seen.get(key)
    if first is not None:
        return verdict.refused(
            OpeningStockRowError(
                "name",
                f"{plan.name} already appears on row {first} in category {label}.",
            )
        )
    names = known_names.get(category_key)
    if names is None:
        names = set()
        if plan.category is not None:
            names = {
                normalise_name(product.name)
                for product in Product.objects.filter(category=plan.category).only("name")
            }
        known_names[category_key] = names
    if key[1] in names:
        return verdict.refused(
            OpeningStockRowError(
                "name",
                f"{plan.name} already exists in category {label}; the import is create-only.",
            )
        )
    seen[key] = verdict.line
    names.add(key[1])
    return verdict


def _opening_verdict(
    index: int, raw: Mapping[str, Any], categories: dict[str, Category | None]
) -> OpeningStockRowVerdict:
    """Clean one CSV row, keeping **every** field error it produced (PRD §5's preview).

    `categories` is the catalogue keyed by upper-cased name, read once per pass. An unknown name
    is not an error any more: the verdict carries the plan with `new_category` set and, when the
    name has a near neighbour, `similar_to` — the warning that never blocks (PRD §5).
    """
    if not isinstance(raw, Mapping):
        return OpeningStockRowVerdict(
            index, {}, (OpeningStockRowError(None, "the row is not a mapping"),)
        )

    values = {
        column: ("" if raw.get(column) is None else str(raw.get(column)).strip())
        for column in OPENING_STOCK_COLUMNS
    }
    found: list[OpeningStockRowError] = []

    name = _opening_field(found, "name", lambda: validation.clean_name(raw.get("name")))
    category_name = _opening_field(
        found, "category", lambda: validation.clean_category_name(raw.get("category"))
    )
    cost = _opening_field(
        found, "cost", lambda: validation.clean_money(raw.get("cost"), "cost", required=True)
    )
    qty = _opening_field(found, "qty", lambda: validation.clean_positive_quantity(raw.get("qty")))
    price = _opening_field(
        found, "price", lambda: validation.clean_money(raw.get("price"), "price", required=True)
    )
    min_stock = _opening_field(
        found,
        "min_stock",
        lambda: validation.clean_quantity(raw.get("min_stock"), "min_stock", required=True),
    )

    category: Category | None = None
    new_category: str | None = None
    similar_to: str | None = None
    if category_name is not None:
        stored = category_name.upper()
        category = categories.get(stored)
        if category is None:
            # PRD §5: the import creates a name the catalogue does not have — once, in the same
            # transaction as the products. A name that looks like an existing one is flagged.
            new_category = stored
            similar_to = _similar_category(stored, _catalogue_names(categories))
        elif category.is_archived:
            found.append(
                OpeningStockRowError(
                    "category",
                    f"the category {category.name} is archived; restore it in Inventory first.",
                )
            )

    if found:
        return OpeningStockRowVerdict(index, values, tuple(found))

    return OpeningStockRowVerdict(
        index,
        values,
        (),
        _OpeningRow(
            row=index,
            name=cast(str, name),
            category=category,
            category_name=cast(str, category_name),
            cost=cast(Decimal, cost),
            qty=cast(Decimal, qty),
            price=cast(Decimal, price),
            min_stock=cast(Decimal, min_stock),
        ),
        new_category,
        similar_to,
    )


def _opening_field(found: list[OpeningStockRowError], column: str, clean: Callable[[], Any]) -> Any:
    """Run one column's clean helper, recording its refusal under the CSV's own column name."""
    try:
        return clean()
    except ValidationError as exc:
        found.append(OpeningStockRowError(column, _validation_message(exc)))
        return None


def _catalogue_names(categories: Mapping[str, Category | None]) -> list[str]:
    """The names the catalogue already has — the neighbours a new name is measured against."""
    return [name for name, category in categories.items() if category is not None]


def _similar_category(name: str, existing_names: Iterable[str]) -> str | None:
    """The existing category a new name looks like, or `None` — a warning, never a refusal (§6).

    Two cleaned names are similar when they share their first four characters **and** their edit
    distance is at most two: `BEVERAGES` beside `BEVERAGE` and `SPICES` beside `SPICE` warn,
    `BREAD` beside `BED` does not (three characters cannot share a four-character prefix). The
    nearest neighbour wins, alphabetical order breaking a tie, so the same file warns the same
    way every time it is previewed.
    """
    cleaned = name.strip().upper()
    best: tuple[int, str] | None = None
    for candidate in existing_names:
        other = candidate.strip().upper()
        if other == cleaned:
            continue
        if len(other) < _SIMILAR_PREFIX or len(cleaned) < _SIMILAR_PREFIX:
            continue
        if other[:_SIMILAR_PREFIX] != cleaned[:_SIMILAR_PREFIX]:
            continue
        distance = _edit_distance(cleaned, other)
        if distance > _SIMILAR_DISTANCE:
            continue
        if best is None or (distance, other) < best:
            best = (distance, other)
    return None if best is None else best[1]


def _edit_distance(left: str, right: str) -> int:
    """Levenshtein distance between two strings, one row of the matrix at a time."""
    if left == right:
        return 0
    if not left:
        return len(right)
    if not right:
        return len(left)
    previous = list(range(len(right) + 1))
    for row, character in enumerate(left, start=1):
        current = [row]
        for column, other in enumerate(right, start=1):
            current.append(
                min(
                    previous[column] + 1,
                    current[column - 1] + 1,
                    previous[column - 1] + (character != other),
                )
            )
        previous = current
    return previous[-1]


def _new_category_plan(rows: Iterable[OpeningStockRowVerdict]) -> tuple[NewCategory, ...]:
    """The distinct categories a clean file adds, in first-appearance order (PRD §5, spec §7)."""
    seen: set[str] = set()
    plan: list[NewCategory] = []
    for row in rows:
        if not row.ok or row.new_category is None or row.new_category in seen:
            continue
        seen.add(row.new_category)
        plan.append(NewCategory(row.new_category, row.similar_to))
    return tuple(plan)


def normalise_name(name: str) -> str:
    """The duplicate key for a product name: trimmed, spaces collapsed, uppercased (PRD §5).

    The catalogue stores the name trimmed and uppercased but keeps its internal spacing, so the
    import compares on this form on both sides — the same answer `suppliers.models.normalise`
    gives, in the one place a product's duplicate rule lives.
    """
    return _WHITESPACE_RE.sub(" ", name.strip()).upper()


# -------------------------------------------------------------------------------------- repack


@dataclass(frozen=True, slots=True)
class RepackLayerDTO:
    """One layer in a repack plan: the id to consume, or `None` for the layer about to be made.

    A consumed layer carries the quantity this execution takes from it and the frozen unit cost;
    the destination layer has no id yet and carries the quantity and the cost that will be
    written. Both sides read the same shape so the screen can list them without branching.
    """

    layer_id: int | None
    qty: Decimal
    unit_cost: Decimal


@dataclass(frozen=True, slots=True)
class RepackBlocker:
    """One reason the preview's Confirm stays disabled (PRD §4.7).

    `field` names the control to put the message beside (``qty``, ``ratio``, ``child``), and
    `product_id` the product a state blocker is about. The codes are the `inventory.errors`
    constants, so a client branches on the same word the service would raise.
    """

    code: str
    message: str
    field: str | None = None
    product_id: int | None = None


@dataclass(frozen=True, slots=True)
class RepackPlan:
    """What one repack would do, computed by the code that would do it (spec §5, PRD §4.7).

    Preview hands this to the operator; execution builds it again under the product and layer
    locks it then holds and refuses if it carries a blocker, which is what makes the numbers the
    operator approved the numbers written. `qty_parent` is always the packs figure and
    `qty_child` the pieces figure — the two readings of the same mapping, in both directions.
    """

    direction: str
    qty_parent: Decimal
    mapping_id: int | None = None
    parent: ProductDTO | None = None
    child: ProductDTO | None = None
    ratio: Decimal | None = None
    qty_child: Decimal | None = None
    source_qty: Decimal | None = None
    destination_qty: Decimal | None = None
    source_available: Decimal | None = None
    consumed: tuple[RepackLayerDTO, ...] = ()
    created: RepackLayerDTO | None = None
    consumed_total_cost: Decimal | None = None
    destination_unit_cost: Decimal | None = None
    remainder: Decimal | None = None
    parent_on_hand_after: Decimal | None = None
    child_on_hand_after: Decimal | None = None
    blockers: tuple[RepackBlocker, ...] = ()


@dataclass(frozen=True, slots=True)
class RepackHistoryRow:
    """One executed repack as the history report reads it back (PRD §13, §4.5).

    The execution's head is its `REPACK_CREATE` movement; `id` is that movement's id, which is
    the immutable audit record the confirm dialog reports (PRD §4.7) and the key a detail screen
    would ask for. The consumed rows join the head by `(mapping, at)` — the instant every row of
    one execution shares. `consumed` therefore knows each movement's quantity and cost but not
    the layer id: the ledger records what was taken and at what cost, while the layer itself only
    carries the document that created it (§1).
    """

    id: int
    direction: str
    mapping_id: int
    parent_id: int
    parent_name: str
    child_id: int
    child_name: str
    ratio: Decimal
    qty_parent: Decimal
    qty_child: Decimal
    consumed: tuple[RepackLayerDTO, ...]
    consumed_total_cost: Decimal
    destination_unit_cost: Decimal
    remainder: Decimal
    operator_id: int
    operator_name: str
    at: datetime


@dataclass(frozen=True, slots=True)
class MappingSide:
    """One product of a mapping as the picker lists it: identity only, no stock or prices."""

    id: int
    sku: str
    name: str


@dataclass(frozen=True, slots=True)
class RepackMappingDTO:
    """A defined conversion, readable from both directions (PRD §4.2, §4.6).

    `forward_label` and `reverse_label` are the PRD §4.6 wording — ``1 X = N Y`` and ``N Y = 1 X``
    — built here from the one stored ratio, so the two directions can never be rendered from two
    numbers that disagree. The screen shows them; it never composes a ratio itself.
    """

    id: int
    parent: MappingSide
    child: MappingSide
    ratio: Decimal
    forward_label: str
    reverse_label: str


def get_mapping(mapping_id: int | RepackMapping) -> RepackMappingDTO:
    """One mapping by id, or the API's 404 when nothing in the table names it (spec §5)."""
    pk = _pk(mapping_id)
    mapping = RepackMapping.objects.select_related("parent", "child").filter(pk=pk).first()
    if mapping is None:
        raise errors.repack_mapping_not_found()
    return _mapping_dto(mapping)


def mapping_page(
    *, product_id: Any = None, page: Any = 1, page_size: int = DEFAULT_PAGE_SIZE
) -> dict[str, Any]:
    """One page of mappings by parent name — the repack screen's MappingPicker read (spec §8).

    `product_id` narrows to the mappings that name the product on either side, which is what the
    picker asks once an item is chosen. A product with no mapping answers an empty page; the
    screen then offers the inline create (PRD §4.7).
    """
    rows = RepackMapping.objects.select_related("parent", "child")
    if not _blank(product_id):
        pk = _int_id(product_id, "product", "Choose a product.")
        rows = rows.filter(Q(parent_id=pk) | Q(child_id=pk))
    return paginate(
        rows.order_by("parent__name", "parent__pk"),
        page=validation.clean_page(page),
        page_size=page_size,
        serialize=_mapping_dto,
    )


def _mapping_dto(mapping: RepackMapping) -> RepackMappingDTO:
    parent = MappingSide(mapping.parent_id, mapping.parent.sku, mapping.parent.name)
    child = MappingSide(mapping.child_id, mapping.child.sku, mapping.child.name)
    ratio = decimal_text(mapping.ratio)
    return RepackMappingDTO(
        id=mapping.pk,
        parent=parent,
        child=child,
        ratio=mapping.ratio,
        forward_label=f"1 {parent.name} = {ratio} {child.name}",
        reverse_label=f"{ratio} {child.name} = 1 {parent.name}",
    )


def define_mapping(
    actor: Any, data: Mapping[str, Any], *, idempotency_key: str | None = None
) -> RepackMapping:
    """Define a mapping from the route's payload: `{parent, ratio, child_id | child}` (spec §7).

    The payload shape — exactly one of `child_id` and `child` — is the screen's, so it is checked
    here rather than in a view; the rule itself is `create_mapping`'s (PRD §4.2).
    """
    _assert_fields(data, _MAPPING_FIELDS)
    return create_mapping(
        actor,
        data.get("parent"),
        data.get("ratio"),
        child_id=data.get("child_id"),
        child=data.get("child"),
        idempotency_key=idempotency_key,
    )


def create_mapping(
    actor: Any,
    parent: Any,
    ratio: Any,
    child_id: int | None = None,
    child: Mapping[str, Any] | Product | ProductDTO | None = None,
    *,
    idempotency_key: str | None = None,
) -> RepackMapping:
    """Define one parent ↔ one child conversion, manager/admin only (PRD §4.2, spec §5).

    `parent` is an existing product (id, instance or DTO). The child is either `child_id` — an
    existing product, linked non-destructively: this writes one mapping row and touches none of
    the child's stock, cost or history — or `child`, a mapping of new-product fields from which
    the child is created as a **stocked** product (`name`, `category`, prices), the screen's
    inline create. Exactly one of the two is required.

    Both product rows are locked in id order: the lock on the **child** is what makes "at most
    one parent" hold under two simultaneous submits, and locking the parent as well is what makes
    the chain walk that refuses a cycle safe when two managers define opposite edges at once.
    Chains are allowed (a child may be a parent of another mapping); a loop is not. The duplicate
    pair is refused as a 409 and the unique index stays the backstop for a race. An
    `Idempotency-Key` makes a double-submitted definition run once under
    `inventory.repack_mapping` (README §6).
    """
    require_role(actor, *MAPPING_ROLES)
    cleaned_ratio = validation.clean_ratio(ratio)
    parent_pk = _int_id(parent, "parent", "Select a parent product that exists.")
    creating_child = child is not None and isinstance(child, Mapping)
    if child_id is not None and child is not None:
        raise _field_error("child", "Choose an existing child or create a new one, not both.")
    if child_id is None and child is None:
        raise _field_error("child", "Choose or create the child product.")
    child_pk = (
        None
        if creating_child
        else _int_id(
            child if child is not None else child_id, "child", "Select a child product that exists."
        )
    )

    if idempotency_key is None:
        return _create_mapping(actor, parent_pk, cleaned_ratio, child_pk, creating_child, child)

    proof = idempotency.fingerprint(
        actor=actor,
        payload={
            "parent": parent_pk,
            "ratio": str(cleaned_ratio),
            "child_id": child_pk,
            "child": dict(child) if creating_child else None,
        },
    )
    with idempotency.guard(MAPPING_SCOPE, idempotency_key, fingerprint=proof) as claim:
        if claim.replayed:
            return cast(RepackMapping, claim.result(RepackMapping))
        mapping = _create_mapping(actor, parent_pk, cleaned_ratio, child_pk, creating_child, child)
        claim.complete(mapping)
    return mapping


def _create_mapping(
    actor: Any,
    parent_pk: int,
    ratio: Decimal,
    child_pk: int | None,
    creating_child: bool,
    child: Any,
) -> RepackMapping:
    """The write itself, under both product locks; callers have cleaned the arguments."""
    with transaction.atomic():
        if creating_child:
            child_pk = create_product(actor, _child_fields(cast(Mapping[str, Any], child))).pk
        assert child_pk is not None  # one of the two branches at the caller always produces an id
        parent_row, child_row = _lock_mapping_pair(parent_pk, child_pk)
        for row in (parent_row, child_row):
            if row.kind != Product.Kind.STOCKED:
                raise errors.product_not_stocked(row)
            if not row.is_active:
                raise errors.product_archived(row)

        if RepackMapping.objects.filter(parent_id=parent_pk, child_id=child_pk).exists():
            raise errors.repack_mapping_exists(parent_row, child_row)
        current = RepackMapping.objects.select_related("parent").filter(child_id=child_pk).first()
        if current is not None:
            raise errors.repack_child_already_mapped(child_row, current.parent)
        _assert_acyclic(parent_pk, child_pk, parent_row, child_row)

        try:
            with transaction.atomic():
                mapping = RepackMapping.objects.create(
                    parent=parent_row, child=child_row, ratio=ratio
                )
        except IntegrityError:
            raise errors.repack_mapping_exists(parent_row, child_row) from None
    return mapping


def preview_repack(actor: Any, mapping_id: Any, qty: Any, direction: Any) -> RepackPlan:
    """The server-computed preview: layers, resulting cost and on-hand, and every blocker (§5).

    Read-only — it writes nothing and takes no lock — and it runs `_plan_repack`, the same code
    `execute_repack` runs, so the numbers the operator approves are the numbers the execution
    writes. The three blockers PRD §4.7 disables Confirm on are always reported rather than
    raised: no mapping, a zero quantity, and insufficient stock (plus an archived or non-stock
    product, and a ratio that turns the quantity into less than 0.001 of the other side).
    """
    require_role(actor)
    cleaned_direction = validation.clean_direction(direction)
    quantity = validation.clean_quantity(qty, "qty", required=True)
    assert quantity is not None  # required=True: the helper returns a Decimal or raises

    mapping = _find_mapping(mapping_id)
    if mapping is None:
        return RepackPlan(
            direction=cleaned_direction,
            qty_parent=quantity,
            blockers=(_blocker(errors.repack_no_mapping()),),
        )
    parent = Product.objects.select_related("category").get(pk=mapping.parent_id)
    child = Product.objects.select_related("category").get(pk=mapping.child_id)
    return _plan_repack(mapping, parent, child, quantity, cleaned_direction, lock=False)


def execute_repack(
    actor: Any,
    mapping_id: Any,
    qty: Any,
    direction: Any,
    idempotency_key: str | None = None,
) -> FifoLayer:
    """Run one repack in one transaction and return the destination layer (§5, PRD §4.3, §4.4).

    Forward consumes the parent's oldest layers (`REPACK_CONSUME`) and creates one child layer at
    `round_half_up(total_consumed_cost / child_qty)` with a `REPACK_CREATE` movement; reverse is
    the mirror image. The rounding remainder — the cost the 2dp unit cannot carry — is written
    into the created movement's note (`remainder 0.0013`) rather than dropped (PRD §3.3). Both
    product rows are locked in id order first, so an execution and its mirror cannot deadlock on
    each other, and the plan is rebuilt under those locks: a blocked plan — insufficient stock
    above all — is refused **before** the first write.

    Execution is open to every active account (PRD §4.5); defining the mapping is not.
    `Idempotency-Key` under `inventory.repack` makes a replay return the same layer rather than
    repack twice, and the same key with different details is a 409.
    """
    require_role(actor)
    cleaned_direction = validation.clean_direction(direction)
    quantity = validation.clean_positive_quantity(qty, "qty")
    if mapping_id is None or (isinstance(mapping_id, str) and not mapping_id.strip()):
        raise errors.repack_no_mapping()
    mapping = _find_mapping(mapping_id)
    if mapping is None:
        raise errors.repack_mapping_not_found()

    if idempotency_key is None:
        return _execute_repack(actor, mapping, quantity, cleaned_direction)

    proof = idempotency.fingerprint(
        actor=actor,
        payload={"mapping": mapping.pk, "qty": str(quantity), "direction": cleaned_direction},
    )
    with idempotency.guard(REPACK_SCOPE, idempotency_key, fingerprint=proof) as claim:
        if claim.replayed:
            return cast(FifoLayer, claim.result(FifoLayer))
        layer = _execute_repack(actor, mapping, quantity, cleaned_direction)
        claim.complete(layer)
    return layer


def repack_history(
    *,
    direction: Any = None,
    mapping_id: Any = None,
    product_id: Any = None,
    operator_id: Any = None,
    since: datetime | None = None,
    until: datetime | None = None,
    page: Any = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
) -> dict[str, Any]:
    """One page of executed repacks, newest first — the PRD §13 repack-history report.

    One row per execution, read from its `REPACK_CREATE` movement: its id, direction (which side
    the movement names), the mapping and its two products, the packs/pieces quantities, the
    layers consumed with their costs, the resulting unit cost, the rounding remainder, the
    operator and the instant. Filters are the ones the screen offers (PRD "Reporting
    requirements"): direction, a mapping, a product on either side, an operator, and a half-open
    date range. The range is the caller's parsed UTC instants — the route reads the two date
    fields through `shop_date_range` and passes them, `since` inclusive and `until` exclusive.
    """
    created = StockMovement.objects.filter(
        source_type=Source.REPACK_CREATE, source_id__isnull=False
    ).select_related("operator")
    created = created.annotate(
        is_forward=Exists(
            RepackMapping.objects.filter(pk=OuterRef("source_id"), child_id=OuterRef("product_id"))
        )
    )
    if direction is not None and str(direction).strip():
        chosen = validation.clean_direction(direction)
        created = created.filter(is_forward=chosen == Direction.FORWARD)
    if mapping_id is not None and str(mapping_id).strip():
        created = created.filter(
            source_id=_int_id(mapping_id, "mapping", "Choose a repack mapping.")
        )
    if product_id is not None and str(product_id).strip():
        sides = RepackMapping.objects.filter(
            Q(parent_id=_int_id(product_id, "product", "Choose a product."))
            | Q(child_id=_int_id(product_id, "product", "Choose a product."))
        ).values("pk")
        created = created.filter(source_id__in=sides)
    if operator_id is not None and str(operator_id).strip():
        created = created.filter(
            operator_id=_int_id(operator_id, "operator", "Choose an operator.")
        )
    if since is not None:
        created = created.filter(at__gte=since)
    if until is not None:
        created = created.filter(at__lt=until)

    page_number = validation.clean_page(page)
    return paginate(
        created.order_by("-at", "-pk"),
        page=page_number,
        page_size=page_size,
        serialize=_history_serializer(),
    )


def repack_execution(layer: FifoLayer) -> RepackHistoryRow:
    """The execution an `execute_repack` call just wrote, as its immutable audit record (§4.5).

    `execute_repack` returns the created destination layer; the execution's head is the
    `REPACK_CREATE` movement written beside it at the same instant for the same product. Reading
    it back gives the route the audit id PRD §4.7's confirm dialog shows, and the same row shape
    the history lists, so confirm and history can never disagree about what was executed.
    """
    movement = (
        StockMovement.objects.select_related("operator")
        .filter(
            source_type=Source.REPACK_CREATE,
            source_id=layer.source_id,
            product_id=layer.product_id,
            at=layer.received_at,
        )
        .first()
    )
    if movement is None or layer.source_id is None:
        raise RuntimeError("the repack execution's REPACK_CREATE movement is missing")
    mapping = RepackMapping.objects.select_related("parent", "child").get(pk=layer.source_id)
    return _history_row(movement, mapping)


# ------------------------------------------------------------------------------------ internals


def _pending_sku() -> str:
    """A unique placeholder that fits ``Product.sku`` until the insert yields the real id."""
    return f"{_PENDING_PREFIX}{uuid.uuid4().hex}"[:32]


def _stock_in(
    product_id: int | Product,
    qty: Any,
    unit_cost: Any,
    source: tuple[str, int | None],
    operator: Any,
    *,
    at: datetime | None = None,
    note: str | None = None,
) -> FifoLayer:
    """Add stock at a cost: one new layer, one movement, one on-hand increment, under the lock.

    The single writer behind receiving, opening stock, repack and `restore_stock` (§3, §4, §5,
    §6). The lock is on the product row, so `on_hand_after` on the movement is the figure this
    transaction produced and two concurrent writers serialise; the increment is an `F()` update
    so it is applied to the locked row's committed value rather than to a stale instance. A
    restore never grows an old layer (decision I3) — every call inserts a new one.
    """
    quantity = validation.clean_positive_quantity(qty)
    cost = validation.clean_money(unit_cost, "unit_cost", required=True)
    assert cost is not None  # required=True: the helper returns a Decimal or raises
    source_type, source_id = validation.clean_source(source)
    posted_at = timezone.now() if at is None else at
    pk = _pk(product_id)

    with transaction.atomic():
        locked = Product.objects.select_for_update().get(pk=pk)
        layer = FifoLayer.objects.create(
            product=locked,
            qty_received=quantity,
            qty_remaining=quantity,
            unit_cost=cost,
            received_at=posted_at,
            source_type=source_type,
            source_id=source_id,
        )
        StockMovement.objects.create(
            product=locked,
            qty_delta=quantity,
            source_type=source_type,
            source_id=source_id,
            unit_cost=cost,
            on_hand_after=locked.on_hand_qty + quantity,
            operator=operator,
            at=posted_at,
            note=note,
        )
        Product.objects.filter(pk=locked.pk).update(on_hand_qty=F("on_hand_qty") + quantity)
    return layer


# A repack's internals keep the plan, the write and the history read in one place: the plan is
# the shared arithmetic, the write is one transaction, and the history recovers a plan from the
# ledger after the fact.


def _child_fields(child: Mapping[str, Any]) -> dict[str, Any]:
    """Clean an inline-created child's fields; a repack child is always a stocked product.

    The screen's inline create sends a catalogue row's fields, not a kind: a mapping between
    things that cannot hold stock is meaningless, so a caller that names a non-stock kind is
    refused rather than silently corrected.
    """
    values = dict(child)
    if "kind" in values and validation.clean_kind(values["kind"]) != Product.Kind.STOCKED:
        raise _field_error("child", "A repack child must be a stocked product.")
    values["kind"] = Product.Kind.STOCKED
    return values


def _lock_mapping_pair(parent_id: int, child_id: int) -> tuple[Product, Product]:
    """Lock both products of a mapping, in id order, or refuse the id that does not exist.

    `SELECT … FOR UPDATE` in primary-key order is the deadlock-free order two mapping definitions
    can both take: the child lock is what serialises "at most one parent", and the parent lock is
    what stops two simultaneous definitions from each walking a chain that the other is closing.
    """
    ids = sorted({parent_id, child_id})
    rows = {
        row.pk: row for row in Product.objects.select_for_update().filter(pk__in=ids).order_by("pk")
    }
    parent = rows.get(parent_id)
    if parent is None:
        raise _field_error("parent", "Select a parent product that exists.")
    child = rows.get(child_id)
    if child is None:
        raise _field_error("child", "Select a child product that exists.")
    return parent, child


def _assert_acyclic(parent_id: int, child_id: int, parent: Product, child: Product) -> None:
    """Walk up from the new parent; meeting the new child means the edge closes a loop (PRD §4.2).

    Chains are the allowed case: `A -> B` and `B -> C` both exist and neither walk meets its own
    child. The walk is bounded by the products already in mappings and raises if it ever revisits
    one, so a loop that somehow exists in the table cannot spin this check forever.
    """
    seen = {child_id}
    cursor = parent_id
    while cursor not in seen:
        seen.add(cursor)
        above = RepackMapping.objects.filter(child_id=cursor).values_list("parent_id", flat=True)
        next_parent = above.first()
        if next_parent is None:
            return
        cursor = next_parent
    raise errors.repack_cycle(parent, child)


def _find_mapping(mapping_id: Any) -> RepackMapping | None:
    """The mapping a payload names, or `None` when it names nothing that exists."""
    if mapping_id is None or (isinstance(mapping_id, str) and not mapping_id.strip()):
        return None
    raw = getattr(mapping_id, "pk", mapping_id)
    try:
        pk = int(raw)
    except TypeError, ValueError:
        raise _field_error("mapping", "Choose a repack mapping.") from None
    return RepackMapping.objects.filter(pk=pk).first()


def _source_layers(product: Product, *, lock: bool) -> QuerySet[FifoLayer]:
    """The source product's layers with stock left, oldest first — the FIFO order (§3).

    `lock` is the execution's: it takes `FOR UPDATE` on exactly the rows the consumption will
    take, so the plan built from them cannot move underneath the write.
    """
    rows = FifoLayer.objects.filter(product_id=product.pk, qty_remaining__gt=0).order_by(
        "received_at", "pk"
    )
    return rows.select_for_update() if lock else rows


def _allocate(layers: Iterable[FifoLayer], needed: Decimal) -> list[tuple[FifoLayer, Decimal]]:
    """Take `needed` from the oldest layer forward; returns the partial plan when stock is short.

    The shortfall is not hidden here — the caller totals what is available and reports it — so
    the preview can still show which layers exist while the blocker refuses the execution.
    """
    allocation: list[tuple[FifoLayer, Decimal]] = []
    remaining = needed
    for layer in layers:
        if remaining <= 0:
            break
        take = min(layer.qty_remaining, remaining)
        allocation.append((layer, take))
        remaining -= take
    return allocation


def _blocker(
    rule: BusinessRule, *, field: str | None = None, product: Any | None = None
) -> RepackBlocker:
    """Turn a refusal into the preview's blocker row, keeping the code the API would raise."""
    return RepackBlocker(
        code=rule.code,
        message=rule.message,
        field=field,
        product_id=None if product is None else product.pk,
    )


def _plan_repack(
    mapping: RepackMapping,
    parent: Product,
    child: Product,
    qty_parent: Decimal,
    direction: str,
    *,
    lock: bool,
) -> RepackPlan:
    """Everything one repack would do: the layers, their cost, the result and the blockers (§5).

    One arithmetic for both the preview and the execution. Forward consumes `qty_parent` and
    creates `qty_parent x ratio`; reverse consumes the pieces and creates the packs (PRD §4.4).
    The destination cost is `round_half_up(total_consumed_cost / destination_qty)` — the money
    boundary of PRD §3.3 — and the remainder is what the 2dp unit could not carry, kept exact
    for the caller to record rather than dropped.
    """
    forward = direction == Direction.FORWARD
    source = parent if forward else child
    qty_child = quantize_quantity(qty_parent * mapping.ratio)
    source_qty = qty_parent if forward else qty_child
    destination_qty = qty_child if forward else qty_parent

    layers = list(_source_layers(source, lock=lock))
    available = sum((layer.qty_remaining for layer in layers), Decimal("0"))
    allocation = _allocate(layers, source_qty)

    blockers: list[RepackBlocker] = []
    for product in (parent, child):
        if not product.is_active:
            blockers.append(_blocker(errors.product_archived(product), product=product))
        elif product.kind != Product.Kind.STOCKED:
            blockers.append(_blocker(errors.product_not_stocked(product), product=product))
    if qty_parent <= 0:
        empty = errors.repack_zero_quantity()
        blockers.append(RepackBlocker(empty.code, empty.message, "qty"))
    elif destination_qty <= 0:
        blockers.append(_blocker(errors.repack_qty_too_small(mapping.ratio), field="ratio"))
    if source_qty > 0 and available < source_qty:
        blockers.append(
            _blocker(
                errors.insufficient_stock(source, source_qty, available),
                field="qty",
                product=source,
            )
        )

    consumed = tuple(RepackLayerDTO(layer.pk, take, layer.unit_cost) for layer, take in allocation)
    parent_after = parent.on_hand_qty - qty_parent if forward else parent.on_hand_qty + qty_parent
    child_after = child.on_hand_qty + qty_child if forward else child.on_hand_qty - qty_child

    created: RepackLayerDTO | None = None
    total_cost: Decimal | None = None
    unit_cost: Decimal | None = None
    remainder: Decimal | None = None
    if not blockers:
        total_cost = sum((take * layer.unit_cost for layer, take in allocation), Decimal("0"))
        unit_cost = quantize_money(total_cost / destination_qty)
        remainder = total_cost - destination_qty * unit_cost
        created = RepackLayerDTO(None, destination_qty, unit_cost)

    return RepackPlan(
        direction=direction,
        qty_parent=qty_parent,
        mapping_id=mapping.pk,
        parent=_product_dto(parent),
        child=_product_dto(child),
        ratio=mapping.ratio,
        qty_child=qty_child,
        source_qty=source_qty,
        destination_qty=destination_qty,
        source_available=available,
        consumed=consumed,
        created=created,
        consumed_total_cost=total_cost,
        destination_unit_cost=unit_cost,
        remainder=remainder,
        parent_on_hand_after=parent_after,
        child_on_hand_after=child_after,
        blockers=tuple(blockers),
    )


def _refuse(plan: RepackPlan, parent: Product, child: Product) -> None:
    """Raise the refusal behind a blocked plan, in the shape the API already uses for it."""
    blocker = plan.blockers[0]
    products = {parent.pk: parent, child.pk: child}
    product = products.get(blocker.product_id)
    if blocker.code == errors.INSUFFICIENT_STOCK and plan.source_qty is not None:
        source = parent if plan.direction == Direction.FORWARD else child
        available = plan.source_available or Decimal("0")
        raise errors.insufficient_stock(source, plan.source_qty, available)
    if blocker.code == errors.PRODUCT_ARCHIVED and product is not None:
        raise errors.product_archived(product)
    if blocker.code == errors.PRODUCT_NOT_STOCKED and product is not None:
        raise errors.product_not_stocked(product)
    if blocker.code == errors.REPACK_ZERO_QUANTITY:
        raise errors.repack_zero_quantity()
    if blocker.code == errors.REPACK_QTY_TOO_SMALL and plan.ratio is not None:
        raise errors.repack_qty_too_small(plan.ratio)
    raise BusinessRule(blocker.code, blocker.message)


def _lock_repack_pair(mapping: RepackMapping) -> tuple[Product, Product]:
    """Lock a mapping's parent and child in id order for the execution's transaction.

    Id order, not direction order, is the point: a forward repack locks parent then child and its
    mirror locks child then parent, so without a shared order the two could deadlock each other.
    """
    parent, child = _lock_mapping_pair(mapping.parent_id, mapping.child_id)
    return parent, child


def _execute_repack(
    actor: Any, mapping: RepackMapping, qty_parent: Decimal, direction: str
) -> FifoLayer:
    """The write: plan under the locks, refuse a blocker, consume FIFO, create one layer (§5)."""
    with transaction.atomic():
        parent, child = _lock_repack_pair(mapping)
        plan = _plan_repack(mapping, parent, child, qty_parent, direction, lock=True)
        if plan.blockers:
            _refuse(plan, parent, child)

        forward = direction == Direction.FORWARD
        source = parent if forward else child
        destination = child if forward else parent
        posted_at = timezone.now()
        taken = consume_fifo(
            source.pk,
            cast(Decimal, plan.source_qty),
            (Source.REPACK_CONSUME, mapping.pk),
            actor,
            at=posted_at,
        )
        # The plan was built from the rows this transaction holds locked, so the kernel must take
        # exactly the plan: if it did not, the cost the operator approved would not be the cost
        # written and the ledger would carry a plan that never happened.
        if [(row.layer_id, row.qty) for row in taken] != [
            (row.layer_id, row.qty) for row in plan.consumed
        ]:
            raise RuntimeError("the repack plan and the FIFO consumption disagree")
        return _stock_in(
            destination.pk,
            cast(Decimal, plan.destination_qty),
            cast(Decimal, plan.destination_unit_cost),
            (Source.REPACK_CREATE, mapping.pk),
            actor,
            at=posted_at,
            note=_remainder_note(cast(Decimal, plan.remainder)),
        )


def decimal_text(value: Decimal) -> str:
    """A quantity or remainder as plain decimal text: `0.0013`, `0.01`, `0` — no exponent."""
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _remainder_note(remainder: Decimal) -> str:
    """The created movement's note, exactly the spec's shape: ``remainder 0.0013`` (§5)."""
    return f"remainder {decimal_text(remainder)}"


def _history_serializer() -> Callable[[StockMovement], RepackHistoryRow]:
    """A one-page serializer that re-reads each row's mapping once per distinct id."""
    mappings: dict[int, RepackMapping] = {}

    def serialize(movement: StockMovement) -> RepackHistoryRow:
        mapping = mappings.get(movement.source_id)
        if mapping is None:
            assert movement.source_id is not None  # the queryset filters nulls out
            mapping = RepackMapping.objects.select_related("parent", "child").get(
                pk=movement.source_id
            )
            mappings[movement.source_id] = mapping
        return _history_row(movement, mapping)

    return serialize


def _history_row(movement: StockMovement, mapping: RepackMapping) -> RepackHistoryRow:
    """One execution's row: its head movement plus the consumed rows that share its instant.

    The created movement names the destination, so it also names the direction. The consumed
    rows are the `REPACK_CONSUME` movements for the same mapping at the same instant — the one
    timestamp `consume_fifo` pins them to so the halves cannot drift apart.
    """
    forward = movement.product_id == mapping.child_id
    source_id = mapping.parent_id if forward else mapping.child_id
    consumed_rows = list(
        StockMovement.objects.filter(
            source_type=Source.REPACK_CONSUME,
            source_id=mapping.pk,
            at=movement.at,
            product_id=source_id,
        ).order_by("pk")
    )
    consumed = tuple(RepackLayerDTO(None, -row.qty_delta, row.unit_cost) for row in consumed_rows)
    produced = movement.qty_delta
    unit_cost = movement.unit_cost or Decimal("0")
    if consumed:
        moved = sum((row.qty for row in consumed), Decimal("0"))
        total_cost = sum((row.qty * row.unit_cost for row in consumed), Decimal("0"))
    else:
        # No consumed row can only mean the ledger was written by something other than
        # `execute_repack`; fall back to the arithmetic so the report still reads coherently.
        moved = (
            quantize_quantity(produced / mapping.ratio)
            if forward
            else quantize_quantity(produced * mapping.ratio)
        )
        total_cost = produced * unit_cost
    qty_parent, qty_child = (moved, produced) if forward else (produced, moved)
    return RepackHistoryRow(
        id=movement.pk,
        direction=Direction.FORWARD if forward else Direction.REVERSE,
        mapping_id=mapping.pk,
        parent_id=mapping.parent_id,
        parent_name=mapping.parent.name,
        child_id=mapping.child_id,
        child_name=mapping.child.name,
        ratio=mapping.ratio,
        qty_parent=qty_parent,
        qty_child=qty_child,
        consumed=consumed,
        consumed_total_cost=total_cost,
        destination_unit_cost=unit_cost,
        remainder=total_cost - produced * unit_cost,
        operator_id=movement.operator_id,
        operator_name=movement.operator.display_name,
        at=movement.at,
    )


def _product_dto(product: Product) -> ProductDTO:
    return ProductDTO(
        id=product.pk,
        sku=product.sku,
        name=product.name,
        kind=product.kind,
        is_pass_through=product.is_pass_through,
        category_id=product.category_id,
        category_name=product.category.name if product.category_id else None,
        supplier_id=product.supplier_id,
        tax_category_id=product.tax_category_id,
        cost_price=product.cost_price,
        retail_price=product.retail_price,
        min_stock_level=product.min_stock_level,
        on_hand_qty=product.on_hand_qty,
        is_active=product.is_active,
        stock_status=stock_status(product),
        version=product.version,
    )


def _movement_dto(movement: StockMovement) -> MovementDTO:
    return MovementDTO(
        id=movement.pk,
        at=movement.at,
        qty_delta=movement.qty_delta,
        source_type=movement.source_type,
        source_id=movement.source_id,
        unit_cost=movement.unit_cost,
        on_hand_after=movement.on_hand_after,
        operator_id=movement.operator_id,
        operator_name=movement.operator.display_name,
        note=movement.note,
    )


def _movements_by_document(
    product_id: int | Product, keys: Iterable[tuple[str, int]]
) -> dict[tuple[str, int], list[MovementDTO]]:
    """The layer rows behind one page's documents, oldest first, in one query (PRD §3.4).

    `keys` are the page's `(source_type, document_key)` pairs; a negative key is a null
    `source_id` movement and therefore its own document, fetched by its primary key.
    """
    wanted = Q()
    wanted_keys = list(keys)
    if not wanted_keys:
        return {}
    for source_type, key in wanted_keys:
        if key > 0:
            wanted |= Q(source_type=source_type, source_id=key)
        else:
            wanted |= Q(source_type=source_type, source_id__isnull=True, pk=-key)
    grouped: dict[tuple[str, int], list[MovementDTO]] = {}
    rows = (
        StockMovement.objects.filter(product_id=_pk(product_id))
        .filter(wanted)
        .select_related("operator")
        .order_by("at", "pk")
    )
    for movement in rows:
        key = movement.source_id if movement.source_id is not None else -movement.pk
        grouped.setdefault((movement.source_type, key), []).append(_movement_dto(movement))
    return grouped


def _document_dto(row: Any, layers: list[MovementDTO]) -> MovementDocumentDTO:
    """Fold one grouped document row and its layers into the single ledger line it reads as.

    The layers are oldest first, so the last one is the document's latest movement: its instant
    is the row's `at` and its `on_hand_after` is the resulting quantity. `note` and `unit_cost`
    are the document's own only when every layer agrees; otherwise they are `null`, which the
    screen renders as "mixed" rather than inventing a majority.
    """
    last = layers[-1]
    notes = {layer.note for layer in layers}
    costs = {layer.unit_cost for layer in layers}
    return MovementDocumentDTO(
        at=last.at,
        qty_delta=row["total_qty"],
        source_type=row["source_type"],
        source_id=None if row["document_key"] < 0 else row["document_key"],
        on_hand_after=last.on_hand_after,
        operator_id=last.operator_id,
        operator_name=last.operator_name,
        note=notes.pop() if len(notes) == 1 else None,
        unit_cost=costs.pop() if len(costs) == 1 else None,
        movements=tuple(layers),
    )


def _pk(target: Any) -> int:
    """The id of a model instance or a DTO, or an int passed straight through."""
    if isinstance(target, int) and not isinstance(target, bool):
        return target
    pk = getattr(target, "pk", None)
    if pk is None:
        pk = target.id
    return int(pk)


def _clean_product(data: Mapping[str, Any]) -> dict[str, Any]:
    """Clean every writable catalogue field for a create (an edit cleans only what it submits)."""
    values: dict[str, Any] = {
        "name": validation.clean_name(data.get("name")),
        "kind": validation.clean_kind(data.get("kind")),
        "is_pass_through": validation.clean_flag(data.get("is_pass_through"), "is_pass_through"),
        "category": _resolve_category(data.get("category")),
        "supplier_id": _resolve_supplier_id(data.get("supplier")),
        "tax_category_id": _resolve_tax_category(data.get("tax_category")),
    }
    for field in ("cost_price", "retail_price"):
        values[field] = validation.clean_money(data.get(field), field, required=False)
    values["min_stock_level"] = validation.clean_quantity(
        data.get("min_stock_level"), "min_stock_level", required=False
    )
    return values


def _product_payload(values: Mapping[str, Any]) -> dict[str, Any]:
    """Cleaned create fields as a JSON-able payload for the idempotency fingerprint."""
    category = values.get("category")
    return {
        "name": values["name"],
        "kind": values["kind"],
        "is_pass_through": values["is_pass_through"],
        "category": getattr(category, "pk", category),
        "supplier": values["supplier_id"],
        "tax_category": values["tax_category_id"],
        "cost_price": values["cost_price"],
        "retail_price": values["retail_price"],
        "min_stock_level": values["min_stock_level"],
    }


def _resolve_category(value: Any, *, current_id: int | None = None) -> Category | None:
    """The category a payload names, or `None`; an archived one cannot take a new product."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    raw = getattr(value, "pk", value)
    try:
        pk = int(raw)
    except TypeError, ValueError:
        raise _field_error("category", "Select a category that exists.") from None
    category = Category.objects.filter(pk=pk).first()
    if category is None:
        raise _field_error("category", "Select a category that exists.")
    if category.is_archived and category.pk != current_id:
        raise errors.category_archived(category.name)
    return category


def _resolve_supplier_id(value: Any) -> int | None:
    """The supplier id a payload names, or `None`.

    Suppliers are another app's table, so this cannot check that the id exists without reaching
    into it: the `PROTECT` FK is the guard, and the serializer validates the selector it offered.
    """
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    raw = getattr(value, "pk", value)
    try:
        return int(raw)
    except TypeError, ValueError:
        raise _field_error("supplier", "Select a supplier that exists.") from None


def _resolve_tax_category(value: Any) -> int:
    """Resolve a tax band by name or id, defaulting a create to the seeded `STANDARD` band.

    The read is `app_settings.services.tax_category_id`, function-local on purpose: importing
    App Settings at module level would load another app's models with this module, which
    docs/spec/inventory.md §9's "Coupling" row forbids (README §2.1 rule 1).
    """
    from eixnpos.apps.app_settings.services import tax_category_id

    raw = "STANDARD" if value is None else getattr(value, "pk", value)
    resolved = tax_category_id(raw)
    if resolved is None:
        raise errors.unknown_tax_category()
    return resolved


def _field_error(field: str, message: str) -> ValidationError:
    """A one-field DRF refusal in the shape the envelope renders as ``error.fields``."""
    return ValidationError({field: [message]})


def _line_error(index: int, field: str, message: str) -> ValidationError:
    """A refusal addressed at one submitted receiving line, so the form can rehydrate it.

    The key is the client row's position — ``lines[2].qty`` — because the rows are untrusted
    client state and the server never renders Django form widgets for them (spec §8).
    """
    key = f"lines[{index}].{field}" if field else f"lines[{index}]"
    return ValidationError({key: [message]})


def _rekey(exc: ValidationError, index: int) -> ValidationError:
    """Re-address a helper's field error at the line that carried the bad value."""
    detail = exc.detail if isinstance(exc.detail, dict) else {"": exc.detail}
    rekeyed: dict[str, Any] = {}
    for field, messages in detail.items():
        key = str(field)
        if key.startswith("lines["):
            rekeyed[key] = messages
        elif key:
            rekeyed[f"lines[{index}].{key}"] = messages
        else:
            rekeyed[f"lines[{index}]"] = messages
    return ValidationError(rekeyed)


def _blank(value: Any) -> bool:
    """True when a payload value means "not supplied": `None` or a whitespace-only string."""
    return value is None or (isinstance(value, str) and not value.strip())


def _status(value: Any, *, default: str = "active") -> str:
    """An active/archived/all filter value, refusing anything the PRD does not name (§1.7)."""
    if _blank(value):
        return default
    chosen = str(value).strip().lower()
    if chosen not in STATUS_FILTERS:
        raise _field_error("status", "Choose active, archived or all.")
    return chosen


def _stock_filter(value: Any) -> str | None:
    """A `stock=` filter value, refusing anything the spec does not name (§7).

    Absent means "not supplied" and filters nothing; `out`, `low` and `ok` are the three states a
    screen can ask for. `NA` is deliberately not one: it would have to name archived and non-stock
    rows, which no one filters a stock level by.
    """
    if _blank(value):
        return None
    chosen = str(value).strip().lower()
    if chosen not in STOCK_FILTERS:
        raise _field_error("stock", "Choose out, low or ok.")
    return chosen


def _stock_state_queryset(state: str) -> QuerySet[Product]:
    """The rows one `stock=` state names, straight from the definitions that decide it.

    `out` and `low` are their authoritative querysets. `ok` is what is left of the active stocked
    catalogue once both are removed — the same three-way split `stock_status` gives a single row,
    so a filtered page and a row's chip agree by construction. An archived or non-stock row is in
    no state (`NA`) and so is in none of these.
    """
    if state == "out":
        return out_of_stock_queryset()
    if state == "low":
        return low_stock_queryset()
    return (
        Product.objects.filter(kind=Product.Kind.STOCKED, is_active=True)
        .exclude(pk__in=low_or_out_queryset().values("pk"))
        .select_related("category")
        .order_by("name", "pk")
    )


def _filter_flag(value: Any, field: str) -> bool:
    """A boolean query filter (`low_stock=true`), refusing a value that is neither."""
    if _blank(value):
        return False
    if isinstance(value, bool):
        return value
    chosen = str(value).strip().lower()
    if chosen in {"true", "1", "yes"}:
        return True
    if chosen in {"false", "0", "no"}:
        return False
    raise _field_error(field, "Enter true or false.")


def _int_id(value: Any, field: str, message: str) -> int:
    """An id from a payload, accepting a model/DTO or an int; anything else is a field error."""
    raw = getattr(value, "pk", None)
    if raw is None:
        raw = getattr(value, "id", value)
    if isinstance(raw, bool):
        raise _field_error(field, message)
    try:
        return int(raw)
    except TypeError, ValueError:
        raise _field_error(field, message) from None


def _clean_header(header: Mapping[str, Any]) -> _ReceivingHeader:
    """Clean the delivery header: an active supplier's id, their reference and the owner's money."""
    if not isinstance(header, Mapping):
        raise TypeError("header must be a mapping of field names to values")
    unknown = sorted(set(header) - _HEADER_FIELDS)
    if unknown:
        raise _field_error(unknown[0], "This field cannot be set on a receiving record.")
    if _blank(header.get("supplier")):
        raise _field_error("supplier", "Select an active supplier.")

    supplier_id = _int_id(header["supplier"], "supplier", "Select an active supplier.")
    supplier_ref = validation.clean_supplier_ref(header.get("supplier_ref"))
    amount = validation.clean_money(
        header.get("owner_contribution_amount"), "owner_contribution_amount", required=False
    )
    if amount is not None and amount <= 0:
        raise _field_error("owner_contribution_amount", "Enter an amount greater than zero.")
    return _ReceivingHeader(
        supplier_id=supplier_id,
        supplier_ref=supplier_ref,
        owner_contribution_amount=amount,
    )


def _clean_lines(lines: Iterable[Mapping[str, Any]]) -> list[_ReceivingLineInput]:
    """Clean every submitted line, keeping the client's row order for its field-error keys."""
    if isinstance(lines, (str, bytes, Mapping)) or not isinstance(lines, Iterable):
        raise TypeError("lines must be an iterable of row mappings")
    cleaned = [_clean_line(index, raw) for index, raw in enumerate(lines)]
    if not cleaned:
        raise _field_error("lines", "Add at least one line.")
    return cleaned


def _clean_line(index: int, raw: Mapping[str, Any]) -> _ReceivingLineInput:
    """Validate one line; every refusal is addressed at ``lines[index].<field>``."""
    if not isinstance(raw, Mapping):
        raise _line_error(index, "", "Enter this line again.")
    unknown = sorted(set(raw) - _LINE_FIELDS)
    if unknown:
        raise _line_error(index, unknown[0], "This field cannot be set on a receiving line.")

    product_raw = raw["product"] if "product" in raw else raw.get("product_id")
    has_product = not _blank(product_raw)
    has_name = not _blank(raw.get("name"))
    if has_product and has_name:
        raise _line_error(
            index,
            "product",
            "Choose an existing product or enter a new one, not both.",
        )
    if not has_product and not has_name:
        raise _line_error(index, "product", "Choose a product or enter a new one.")
    if has_product and not _blank(raw.get("category")):
        raise _line_error(
            index,
            "category",
            "Only a new-product line sets a category; edit the existing product instead.",
        )

    try:
        product_id = (
            _int_id(product_raw, f"lines[{index}].product", "Select a product that exists.")
            if has_product
            else None
        )
        name = None if not has_name else validation.clean_name(raw.get("name"))
        category_id = (
            None
            if _blank(raw.get("category"))
            else _int_id(
                raw.get("category"), f"lines[{index}].category", "Select a category that exists."
            )
        )
        qty = validation.clean_positive_quantity(raw.get("qty"))
        unit_cost = validation.clean_money(raw.get("unit_cost"), "unit_cost", required=True)
        retail_price = validation.clean_money(
            raw.get("retail_price"), "retail_price", required=True
        )
        update_master = (
            True
            if "update_master" not in raw or raw.get("update_master") is None
            else validation.clean_flag(raw["update_master"], "update_master")
        )
        min_stock_level = validation.clean_quantity(
            raw.get("min_stock_level"), "min_stock_level", required=False
        )
    except ValidationError as exc:
        raise _rekey(exc, index) from None

    return _ReceivingLineInput(
        index=index,
        product_id=product_id,
        name=name,
        category_id=category_id,
        qty=qty,
        unit_cost=cast(Decimal, unit_cost),
        retail_price=cast(Decimal, retail_price),
        # A new-product line always establishes its master, so the flag is true by definition.
        update_master=update_master or not has_product,
        min_stock_level=min_stock_level,
        min_stock_provided="min_stock_level" in raw,
    )


def _receiving_total(lines: list[_ReceivingLineInput]) -> Decimal:
    """The delivery's cost: the sum of its immutable line costs, each 2dp half-up (PRD §2.4)."""
    return quantize_money(
        sum((quantize_money(line.qty * line.unit_cost) for line in lines), Decimal("0"))
    )


def _assert_contribution_within_total(
    header: _ReceivingHeader, lines: list[_ReceivingLineInput]
) -> None:
    """A funded amount is > 0 and never more than the delivery it is funding (PRD §6.3)."""
    if header.owner_contribution_amount is None:
        return
    total = _receiving_total(lines)
    if header.owner_contribution_amount > total:
        raise _field_error(
            "owner_contribution_amount",
            f"The contribution cannot exceed the receiving total of {total}.",
        )


def _receiving_payload(
    header: _ReceivingHeader, lines: list[_ReceivingLineInput]
) -> dict[str, Any]:
    """The idempotency fingerprint's body: the cleaned request, Decimals as strings."""
    return {
        "header": {
            "supplier": header.supplier_id,
            "supplier_ref": header.supplier_ref,
            "owner_contribution_amount": _text(header.owner_contribution_amount),
        },
        "lines": [
            {
                "product": line.product_id,
                "name": line.name,
                "category": line.category_id,
                "qty": str(line.qty),
                "unit_cost": str(line.unit_cost),
                "retail_price": str(line.retail_price),
                "update_master": line.update_master,
                "min_stock_level": _text(line.min_stock_level),
            }
            for line in lines
        ],
    }


def _text(value: Any) -> str | None:
    """A cleaned value as the stable text the idempotency fingerprint hashes, or `None`."""
    return None if value is None else str(value)


def _validation_message(exc: ValidationError) -> str:
    """The one message a helper's field refusal carries, for the CSV preview's verdict."""
    detail = exc.detail
    if isinstance(detail, dict):
        field = next(iter(detail), None)
        messages = detail.get(field) if field is not None else None
    else:
        messages = detail
    if isinstance(messages, (list, tuple)) and messages:
        return str(messages[0])
    if messages is None:
        return "Enter a valid value."
    return str(messages)


def _assert_fields(data: Mapping[str, Any], allowed: frozenset[str]) -> None:
    """Refuse a key the service does not write, instead of dropping it silently."""
    if not isinstance(data, Mapping):
        raise TypeError("data must be a mapping of field names to values")
    unknown = sorted(set(data) - allowed)
    if not unknown:
        return
    field = unknown[0]
    if field == "sku":
        raise _field_error("sku", "The SKU is generated at creation and never edited.")
    if field == "on_hand_qty":
        raise _field_error("on_hand_qty", "Stock changes through receiving and adjustments.")
    if field == "is_active":
        raise _field_error(
            "is_active", "Status cannot be edited directly; archive or restore the product."
        )
    raise _field_error(field, "This field cannot be set here.")


# The per-field change helpers keep `update_product` readable: each sets the value, records the
# audit pair when it actually moved, and never writes an unchanged column.


def _change_name(locked: Product, data: Mapping[str, Any], changes: dict) -> None:
    if "name" not in data:
        return
    name = validation.clean_name(data["name"]).upper()
    if name != locked.name:
        changes["name"] = (locked.name, name)
        locked.name = name


def _change_kind(locked: Product, data: Mapping[str, Any], changes: dict) -> None:
    if "kind" not in data:
        return
    kind = validation.clean_kind(data["kind"])
    if kind == locked.kind:
        return
    if kind == Product.Kind.NON_STOCK and locked.on_hand_qty != 0:
        raise errors.product_in_stock(locked.on_hand_qty)
    changes["kind"] = (locked.kind, kind)
    locked.kind = kind


def _change_flag(locked: Product, data: Mapping[str, Any], changes: dict) -> None:
    if "is_pass_through" not in data:
        return
    flag = validation.clean_flag(data["is_pass_through"], "is_pass_through")
    if flag != locked.is_pass_through:
        changes["is_pass_through"] = (locked.is_pass_through, flag)
        locked.is_pass_through = flag


def _change_category(locked: Product, data: Mapping[str, Any], changes: dict) -> None:
    if "category" not in data:
        return
    category = _resolve_category(data["category"], current_id=locked.category_id)
    new_id = category.pk if category is not None else None
    if new_id == locked.category_id:
        return
    old_name = locked.category.name if locked.category_id else None
    changes["category"] = (old_name, category.name if category is not None else None)
    locked.category = category


def _change_supplier(locked: Product, data: Mapping[str, Any], changes: dict) -> None:
    if "supplier" not in data:
        return
    supplier_id = _resolve_supplier_id(data["supplier"])
    if supplier_id != locked.supplier_id:
        changes["supplier"] = (locked.supplier_id, supplier_id)
        locked.supplier_id = supplier_id


def _change_tax_category(locked: Product, data: Mapping[str, Any], changes: dict) -> None:
    if "tax_category" not in data:
        return
    tax_category_id = _resolve_tax_category(data["tax_category"])
    if tax_category_id != locked.tax_category_id:
        changes["tax_category"] = (locked.tax_category_id, tax_category_id)
        locked.tax_category_id = tax_category_id


def _change_money(locked: Product, data: Mapping[str, Any], field: str, changes: dict) -> None:
    if field not in data:
        return
    value = validation.clean_money(data.get(field), field, required=False)
    if value != getattr(locked, field):
        changes[field] = (getattr(locked, field), value)
        setattr(locked, field, value)


def _change_quantity(locked: Product, data: Mapping[str, Any], field: str, changes: dict) -> None:
    if field not in data:
        return
    value = validation.clean_quantity(data.get(field), field, required=False)
    if value != getattr(locked, field):
        changes[field] = (getattr(locked, field), value)
        setattr(locked, field, value)


__all__ = [
    "CATEGORY_ARCHIVE_SCOPE",
    "CATEGORY_CREATE_SCOPE",
    "MAPPING_ROLES",
    "MAPPING_SCOPE",
    "OPENING_STOCK_COLUMNS",
    "OPENING_STOCK_SCOPE",
    "PRODUCT_ARCHIVE_SCOPE",
    "PRODUCT_CREATE_SCOPE",
    "PRODUCT_RESTORE_SCOPE",
    "RECEIVE_SCOPE",
    "REPACK_SCOPE",
    "SEARCH_RESULT_LIMIT",
    "SETTLEMENT_SCOPE",
    "STATUS_FILTERS",
    "STOCK_FILTERS",
    "ConsumedLayer",
    "FifoValuation",
    "MappingSide",
    "MovementDTO",
    "MovementDocumentDTO",
    "OpeningStockImport",
    "OpeningStockLine",
    "OpeningStockRowError",
    "OpeningStockRowVerdict",
    "OwnerContributionDTO",
    "OwnerSettlementDTO",
    "ProductDTO",
    "ReceivingDetail",
    "ReceivingLineDTO",
    "ReceivingSummary",
    "RepackBlocker",
    "RepackHistoryRow",
    "RepackLayerDTO",
    "RepackMappingDTO",
    "RepackPlan",
    "ValuationReport",
    "active_product_count_for_supplier",
    "add_opening_stock",
    "apply_stock_delta",
    "archive_category",
    "archive_product",
    "category_lookup",
    "category_page",
    "consume_fifo",
    "contribution_reference",
    "create_category",
    "create_mapping",
    "create_product",
    "define_mapping",
    "execute_repack",
    "fifo_valuation",
    "get_mapping",
    "get_product",
    "import_opening_stock_rows",
    "inventory_valuation",
    "low_or_out_queryset",
    "low_stock",
    "low_stock_page",
    "mapping_page",
    "normalise_name",
    "opening_stock_import",
    "out_of_stock",
    "out_of_stock_count",
    "out_of_stock_queryset",
    "owner_contributions",
    "owner_settlements",
    "parse_opening_stock_csv",
    "post_receiving",
    "preview_repack",
    "product_movements",
    "product_page",
    "products_for_supplier",
    "receiving_detail",
    "receiving_history",
    "receiving_history_for_supplier",
    "rename_category",
    "repack_execution",
    "repack_history",
    "restore_product",
    "restore_stock",
    "retail_prefill",
    "retail_prefill_hint",
    "search_products",
    "settle_contribution",
    "shop_date_range",
    "sku",
    "stock_status",
    "update_product",
    "validate_opening_stock_rows",
    "valuation_page",
]
