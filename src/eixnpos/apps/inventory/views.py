"""The Inventory API: products, categories, receiving, repack, valuation and adjustments.

Every view is thin. `require_role` is the only authority check and it runs before anything else,
so a cashier's direct URL to a write is a 403 rather than an empty screen. The rules — the SKU,
the FIFO layers, the optimistic-locking token, the archive state, the rounding of a repack cost,
the low-stock predicate and every rule of the adjustment flow — all live in
`inventory.services` and `inventory.adjustments`, which is what lets a script or a test receive
the same refusal as the screen (AGENTS.md §2).

Role split (PRD "Users and permissions", §4.5, §4.7; inventory-adjustments §7):

* every active account **reads** products, categories, receiving history, repack mappings and
  repack history, **executes** a repack, and **counts, resets and reads** a stock count sheet —
  staff must be able to serve a customer, or walk a shelf, when no manager is present;
* manager and admin **write** the catalogue, categories, receivings, opening stock, mappings,
  and **start, preview, post and cancel** an adjustment.

The deferred route is no longer deferred: `POST /api/contributions/{id}/settle` calls
`customers.services.apply_settlement_credit` and ships here, with the customers API, because the
owner contribution and the owner charge balance are one business fact split across two owners
(README §2.1 rule 6, inventory.md §7). The write locks the contribution row first and the
customer row second.
"""

from __future__ import annotations

from typing import Any

from django.http import Http404, HttpResponse
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from eixnpos.core import pagination
from eixnpos.core.auth import require_role

from . import adjustments, errors, serializers, services
from .models import AdjustmentState, Category, OwnerContribution, Product, ReceivingRecord

#: Every active account may read the inventory screens' data (PRD "Users and permissions").
READ_ROLES = ("CASHIER", "MANAGER", "ADMIN")
#: Catalogue, category, receiving, opening-stock and mapping writes (PRD §2.2, §4.5, §5).
WRITE_ROLES = ("MANAGER", "ADMIN")
#: Starting, previewing, posting and cancelling an adjustment (inventory-adjustments §7).
ADJUSTMENT_ROLES = adjustments.ADJUSTMENT_ROLES


# -------------------------------------------------------------------------------------- products


class ProductListView(APIView):
    """GET/POST `/api/products` — the catalogue list and the New product form (PRD §1.7, §1.3).

    The list answers the PRD's search (name/SKU) and its five filters: category, supplier, kind,
    active/archived and stock level (`stock=out|low|ok`; `low_stock=true` remains the older alias
    for low plus out), 25 per page by name. `tax_category` is the one extra filter the screen does
    not offer: it is the App Settings tax tab's archive-warning read (app-settings PRD §3), so the
    count comes from this list rather than a settings aggregate. Creation returns the detail shape
    so the screen can open the row it just made.
    """

    def get(self, request):
        require_role(request.user, *READ_ROLES)
        page, page_size = _page_params(request)
        rows = services.product_page(
            search=request.query_params.get("search"),
            category=request.query_params.get("category"),
            tax_category=request.query_params.get("tax_category"),
            supplier=request.query_params.get("supplier"),
            kind=request.query_params.get("kind"),
            status=request.query_params.get("status"),
            stock=request.query_params.get("stock"),
            low_stock=request.query_params.get("low_stock"),
            page=page,
            page_size=page_size,
        )
        return Response(_serialized_page(rows, serializers.ProductSerializer))

    def post(self, request):
        require_role(request.user, *WRITE_ROLES)
        product = services.create_product(
            request.user, _payload(request), idempotency_key=_idempotency_key(request)
        )
        return Response(_product(product), status=status.HTTP_201_CREATED)


class ProductSearchView(APIView):
    """GET `/api/products/search?search=…` — the receive screen's capped product search.

    PRD §2.6: at most 15 active hits, name order, archived excluded, minimum two characters. The
    cap and the exclusion are the service's; a client that forgot either still gets the PRD's
    list. The row is the full catalogue row so the screen can show name, SKU, stock and min.
    """

    def get(self, request):
        require_role(request.user, *READ_ROLES)
        rows = services.search_products(request.query_params.get("search"))
        return Response(serializers.ProductSerializer(rows, many=True).data)


class ProductRetailPrefillView(APIView):
    """GET `/api/products/retail-prefill?cost=…` — the suggested retail hint (PRD §2.6, spec §4).

    A prefill only: the service applies the App Settings default margin at the money boundary and
    stores nothing. The browser shows the number and never multiplies a margin itself.
    """

    def get(self, request):
        require_role(request.user, *READ_ROLES)
        return Response(services.retail_prefill_hint(request.query_params.get("cost")))


class ProductLowStockView(APIView):
    """GET `/api/products/low-stock` — the authoritative list the dashboard counts (PRD §1.7)."""

    def get(self, request):
        require_role(request.user, *READ_ROLES)
        page, page_size = _page_params(request)
        rows = services.low_stock_page(page=page, page_size=page_size)
        return Response(_serialized_page(rows, serializers.ProductSerializer))


class ProductDetailView(APIView):
    """GET/PATCH `/api/products/{id}` — the product page and its edit form (PRD §1.3, §7).

    PATCH carries the `version` the form loaded; a stale one is `409 version_conflict` and the
    row is unchanged. SKU and on-hand stock are not editable through this route — the service
    refuses them with a message that says why.
    """

    def get(self, request, pk):
        require_role(request.user, *READ_ROLES)
        return Response(_product(_target_product(pk)))

    def patch(self, request, pk):
        require_role(request.user, *WRITE_ROLES)
        payload = _payload(request)
        version = payload.pop("version", None)
        product = services.update_product(request.user, _target_product(pk), payload, version)
        return Response(_product(product))


class ProductArchiveView(APIView):
    """POST `/api/products/{id}/archive` — `{reason}` required; returns the archived row."""

    def post(self, request, pk):
        require_role(request.user, *WRITE_ROLES)
        product = services.archive_product(
            request.user,
            _target_product(pk),
            _payload(request).get("reason"),
            idempotency_key=_idempotency_key(request),
        )
        return Response(_product(product))


class ProductRestoreView(APIView):
    """POST `/api/products/{id}/restore` — `{reason}` required; reactivates unchanged."""

    def post(self, request, pk):
        require_role(request.user, *WRITE_ROLES)
        product = services.restore_product(
            request.user,
            _target_product(pk),
            _payload(request).get("reason"),
            idempotency_key=_idempotency_key(request),
        )
        return Response(_product(product))


class ProductOpeningStockView(APIView):
    """POST `/api/products/{id}/opening-stock` — the manual opening-stock path (PRD §5, spec §6).

    `{qty, unit_cost, note?}` on one existing active stocked product: one `OPENING_STOCK` layer,
    its movement, and on-hand under the product's row lock. The response is the layer it wrote
    and the product with its new on-hand, so the screen can confirm without a second read.
    """

    def post(self, request, pk):
        require_role(request.user, *WRITE_ROLES)
        payload = _payload(request)
        _target_product(pk)
        layer = services.add_opening_stock(
            request.user,
            pk,
            payload.get("qty"),
            payload.get("unit_cost"),
            payload.get("note"),
            idempotency_key=_idempotency_key(request),
        )
        return Response(
            {
                "product": _product(services.get_product(pk)),
                "layer": serializers.LayerSerializer(layer).data,
            },
            status=status.HTTP_201_CREATED,
        )


class ProductMovementsView(APIView):
    """GET `/api/products/{id}/movements` — the ledger read per document, newest first (PRD §3.4).

    One row per source document with its FIFO layers nested; the page counts documents, not
    layers, so a sale that drew on four layers is one line at `-4` (spec §7, §9).
    """

    def get(self, request, pk):
        require_role(request.user, *READ_ROLES)
        _target_product(pk)
        page, page_size = _page_params(request)
        rows = services.product_movements(pk, page=page, page_size=page_size)
        return Response(_serialized_page(rows, serializers.MovementDocumentSerializer))


# ------------------------------------------------------------------- opening-stock CSV (PRD §5)


class OpeningStockImportView(APIView):
    """POST `/api/opening-stock/import` — the CSV screen's one route, two modes (PRD §5, spec §7).

    `?dry_run=1` answers the per-row verdicts and writes nothing; a plain POST commits the same
    file all-or-nothing in one transaction. Both modes call `services.opening_stock_import`, so
    the preview and the commit are one validation pass and the screen's Commit cannot fail for a
    reason the preview had the information to show. `new_categories` lists the distinct category
    names the file adds (with `similar_to` where a name has a near neighbour), so the operator
    sees the catalogue the file will create before committing (PRD §5). A refused file answers
    `422 opening_stock_invalid` carrying the same `rows` and `new_categories`, which is what
    keeps the preview on screen; re-submitting a file that already committed answers
    `replayed: true` with an empty batch, because the run is idempotent under
    `inventory.opening_stock` (§6).

    This screen is manager/admin (PRD "Users and permissions": Opening stock), so the route is
    as well — the client parses nothing and never decides a verdict.
    """

    def post(self, request):
        require_role(request.user, *WRITE_ROLES)
        upload = request.FILES.get("file")
        if upload is None:
            raise ValidationError({"file": ["Choose a CSV file."]})
        dry_run = (request.query_params.get("dry_run") or "").strip().lower() in {
            "1",
            "true",
            "yes",
        }
        try:
            result = services.opening_stock_import(
                request.user,
                upload.read(),
                dry_run=dry_run,
                idempotency_key=_idempotency_key(request),
            )
        except errors.OpeningStockCsvError as exc:
            raise ValidationError({"file": [str(exc)]}) from None

        payload: dict[str, Any] = {
            "rows": [row.as_dict() for row in result.rows],
            "new_categories": [category.as_dict() for category in result.new_categories],
            "ok_count": result.ok_count,
            "error_count": result.error_count,
        }
        if dry_run:
            return Response(payload)
        return Response(
            {
                **payload,
                "committed": not result.replayed,
                "replayed": result.replayed,
                "lines": [line.as_dict() for line in result.lines],
                "line_count": len(result.lines),
                "total_cost": str(result.total_cost),
            }
        )


class OpeningStockTemplateView(APIView):
    """GET `/api/opening-stock/template` — the importer's own header as a CSV download (§7).

    The body is `OPENING_STOCK_COLUMNS` joined as the header row and **nothing else**: an example
    row inside the template would import a fake product the first time someone filled the file in
    and pressed Commit. The header is generated from the parser's own list, never kept as a
    second copy beside it, so the template and the importer cannot disagree.

    `\\r\\n` endings are what Excel expects; UTF-8 without a BOM keeps the first column's name
    clean, and the parser strips a BOM if a spreadsheet adds one back.
    """

    def get(self, request):
        require_role(request.user, *WRITE_ROLES)
        body = ",".join(services.OPENING_STOCK_COLUMNS) + "\r\n"
        response = HttpResponse(body.encode("utf-8"), content_type="text/csv")
        response["Content-Disposition"] = 'attachment; filename="opening-stock-template.csv"'
        return response


# ------------------------------------------------------------------------------------ categories


class CategoryListView(APIView):
    """GET/POST `/api/categories` — the category list and the inline create (PRD §1.6, spec §7).

    The default view is all categories, archived included, because §7 defines no restore route:
    hiding an archived row would make it unreachable forever. A product form passes
    `status=active` to its selector.
    """

    def get(self, request):
        require_role(request.user, *READ_ROLES)
        page, page_size = _page_params(request)
        rows = services.category_page(
            status=request.query_params.get("status"),
            search=request.query_params.get("search"),
            page=page,
            page_size=page_size,
        )
        return Response(_serialized_page(rows, serializers.CategorySerializer))

    def post(self, request):
        require_role(request.user, *WRITE_ROLES)
        category = services.create_category(
            _payload(request).get("name"),
            actor=request.user,
            idempotency_key=_idempotency_key(request),
        )
        return Response(
            serializers.CategorySerializer(category).data, status=status.HTTP_201_CREATED
        )


class CategoryLookupView(APIView):
    """GET `/api/categories/lookup?name=…` — the live duplicate check behind **+ Category**.

    A read for the roles that may create a category, because it exists only to serve that
    dialog (spec §7, PRD §1.6). The answer is `{exists, id?, name?}`: a miss carries no id, and
    the comparison applies the trimmed, uppercased uniqueness rule the model enforces.
    """

    def get(self, request):
        require_role(request.user, *WRITE_ROLES)
        category = services.category_lookup(request.query_params.get("name"))
        if category is None:
            return Response({"exists": False})
        return Response({"exists": True, "id": category.pk, "name": category.name})


class CategoryDetailView(APIView):
    """PATCH `/api/categories/{id}` — rename; an existing SKU keeps the letters it was made with."""

    def patch(self, request, pk):
        require_role(request.user, *WRITE_ROLES)
        category = services.rename_category(_target_category(pk), _payload(request).get("name"))
        return Response(serializers.CategorySerializer(category).data)


class CategoryArchiveView(APIView):
    """POST `/api/categories/{id}/archive` — archive only; §7 defines no restore route."""

    def post(self, request, pk):
        require_role(request.user, *WRITE_ROLES)
        category = services.archive_category(
            _target_category(pk),
            actor=request.user,
            idempotency_key=_idempotency_key(request),
        )
        return Response(serializers.CategorySerializer(category).data)


# ------------------------------------------------------------------------------------ receiving


class ReceivingListView(APIView):
    """GET/POST `/api/receivings` — the receive screen's history and its post (PRD §2, spec §7).

    The list is newest first with the PRD's reporting filters (supplier, operator, product, a
    half-open `since`/`until` shop-day range). The post takes `{supplier, supplier_ref?,
    owner_contribution_amount?, lines: [...]}` and answers the immutable detail it wrote; every
    line's field error is addressed back at `lines[i].<field>` so the form rehydrates (§2.8).
    """

    def get(self, request):
        require_role(request.user, *READ_ROLES)
        page, page_size = _page_params(request)
        since, until = services.shop_date_range(
            request.query_params.get("since"), request.query_params.get("until")
        )
        supplier = _optional_id(request.query_params.get("supplier"), "supplier")
        rows = services.receiving_history(
            supplier_id=supplier,
            operator_id=request.query_params.get("operator"),
            product_id=request.query_params.get("product"),
            since=since,
            until=until,
            page=page,
            page_size=page_size,
        )
        return Response(_serialized_page(rows, serializers.ReceivingSummarySerializer))

    def post(self, request):
        require_role(request.user, *WRITE_ROLES)
        payload = _payload(request)
        lines = payload.pop("lines", None)
        if not isinstance(lines, list):
            raise ValidationError({"lines": ["Add at least one line."]})
        record = services.post_receiving(request.user, payload, lines, _idempotency_key(request))
        return Response(
            serializers.ReceivingDetailSerializer(services.receiving_detail(record)).data,
            status=status.HTTP_201_CREATED,
        )


class ReceivingDetailView(APIView):
    """GET `/api/receivings/{id}` — the immutable snapshot: supplier, lines, operator, at."""

    def get(self, request, pk):
        require_role(request.user, *READ_ROLES)
        try:
            detail = services.receiving_detail(pk)
        except ReceivingRecord.DoesNotExist:
            raise Http404 from None
        return Response(serializers.ReceivingDetailSerializer(detail).data)


# --------------------------------------------------------------------------------------- repack


class RepackMappingListView(APIView):
    """GET/POST `/api/repacks/mappings` — the picker's read and the definition (PRD §4.2, §4.7).

    Reading is open to every active account because the screen that executes a repack needs the
    mapping; defining one is manager/admin only, which the service enforces as well.
    """

    def get(self, request):
        require_role(request.user, *READ_ROLES)
        page, page_size = _page_params(request)
        rows = services.mapping_page(
            product_id=request.query_params.get("product"),
            page=page,
            page_size=page_size,
        )
        return Response(_serialized_page(rows, serializers.RepackMappingSerializer))

    def post(self, request):
        require_role(request.user, *WRITE_ROLES)
        mapping = services.define_mapping(
            request.user, _payload(request), idempotency_key=_idempotency_key(request)
        )
        return Response(
            serializers.RepackMappingSerializer(services.get_mapping(mapping)).data,
            status=status.HTTP_201_CREATED,
        )


class RepackPreviewView(APIView):
    """POST `/api/repacks/preview` — the server-computed preview Confirm approves (PRD §4.7).

    Read-only and open to every active account. It reports every blocker instead of raising, so
    the screen can disable Confirm and say why; the cost field is output only, never an input.
    """

    def post(self, request):
        require_role(request.user)
        payload = _payload(request)
        plan = services.preview_repack(
            request.user,
            payload.get("mapping_id"),
            payload.get("qty"),
            payload.get("direction"),
        )
        return Response(serializers.RepackPlanSerializer(plan).data)


class RepackExecuteView(APIView):
    """POST `/api/repacks/execute` — `{mapping_id, qty, direction}`; the audit record back.

    Every active account may execute (PRD §4.5). The response is the execution's immutable audit
    record — the `REPACK_CREATE` movement's id and the same row the history lists — which is what
    the confirm dialog shows on success (PRD §4.7).
    """

    def post(self, request):
        require_role(request.user)
        payload = _payload(request)
        layer = services.execute_repack(
            request.user,
            payload.get("mapping_id"),
            payload.get("qty"),
            payload.get("direction"),
            _idempotency_key(request),
        )
        # An action route answers the execution's audit document with the default 200, the way
        # the catalogue's archive/restore actions do; only a collection create answers 201.
        return Response(serializers.RepackHistorySerializer(services.repack_execution(layer)).data)


class RepackHistoryView(APIView):
    """GET `/api/repacks` — executed repacks, newest first, with the PRD's filters (§13, §4.5)."""

    def get(self, request):
        require_role(request.user, *READ_ROLES)
        page, page_size = _page_params(request)
        since, until = services.shop_date_range(
            request.query_params.get("since"), request.query_params.get("until")
        )
        rows = services.repack_history(
            direction=request.query_params.get("direction"),
            mapping_id=request.query_params.get("mapping"),
            product_id=request.query_params.get("product"),
            operator_id=request.query_params.get("operator"),
            since=since,
            until=until,
            page=page,
            page_size=page_size,
        )
        return Response(_serialized_page(rows, serializers.RepackHistorySerializer))


# ------------------------------------------------------------------------------------ settlement


class ContributionSettleView(APIView):
    """POST `/api/contributions/{id}/settle` — apply a contribution to the owner balance (§7).

    Manager/admin only, `{amount}` greater than zero and no more than the contribution's
    remainder or the owner's charge balance (PRD §6.4). One transaction: the contribution row is
    locked here, `customers.services.apply_settlement_credit` locks the owner row inside it, and
    the immutable application plus the reduced remainder commit together — a refusal leaves both
    sides untouched. `Idempotency-Key` scope `inventory.settlement`; no cash-out, and a remainder
    that exceeds the balance simply stays unapplied.
    """

    def post(self, request, pk):
        require_role(request.user, *WRITE_ROLES)
        payload = _payload(request)
        try:
            application = services.settle_contribution(
                request.user,
                pk,
                payload.get("amount"),
                _idempotency_key(request),
            )
        except OwnerContribution.DoesNotExist:
            raise Http404 from None
        return Response(serializers.SettlementApplicationSerializer(application).data)


# ------------------------------------------------------------------------------------ valuation


class InventoryValuationView(APIView):
    """GET `/api/inventory/valuation` — remaining FIFO value by product and in total (§13)."""

    def get(self, request):
        require_role(request.user, *READ_ROLES)
        page, page_size = _page_params(request)
        rows = services.valuation_page(
            page=page,
            page_size=page_size,
            product=_optional_id(request.query_params.get("product"), "product"),
        )
        return Response(
            _serialized_page(rows, serializers.ValuationRowSerializer, keep_totals=True)
        )


# -------------------------------------------------------------------------------- adjustments


class AdjustmentListView(APIView):
    """GET/POST `/api/adjustments` — the Adjustments tab and the start dialog (spec §6, §7).

    The list is 25 per page with the open sheet pinned first and the filters §6 names: state, a
    shop-day range over when the sheet was started, and the two operators. Starting is
    manager/admin; a cashier's `POST` is the 403 the view raises before the body is read, and
    the service refuses the same caller again if a script reaches it (ADR 0016).

    The start payload is `{scope:{kind, category_id?}, default_cause, note?}` and a second start
    while a sheet is open is the 409 `open_adjustment_exists` naming that sheet.
    """

    def get(self, request):
        require_role(request.user, *READ_ROLES)
        page, page_size = _page_params(request)
        rows = adjustments.page(
            state=request.query_params.get("state"),
            date_from=request.query_params.get("from"),
            date_to=request.query_params.get("to"),
            started_by=request.query_params.get("started_by"),
            posted_by=request.query_params.get("posted_by"),
            page=page,
            page_size=page_size,
        )
        return Response(_serialized_page(rows, serializers.AdjustmentSummarySerializer))

    def post(self, request):
        require_role(request.user, *ADJUSTMENT_ROLES)
        payload = _payload(request)
        adjustment = adjustments.start(
            request.user,
            payload.get("scope"),
            payload.get("default_cause"),
            payload.get("note"),
        )
        return Response(_adjustment_detail(adjustment), status=status.HTTP_201_CREATED)


class AdjustmentReportView(APIView):
    """GET `/api/adjustments/report` — variance by cause, product and period (spec §6, A10).

    Every role may read it: a variance a cashier cannot see is one they cannot report (PRD
    "Users and permissions"). The summary is the service's own quantized shape over the **whole
    filtered period**, so the strip and the page of lines below it cannot disagree; the rows are
    the only part a serializer shapes.
    """

    def get(self, request):
        require_role(request.user, *READ_ROLES)
        page, page_size = _page_params(request)
        found = adjustments.report(
            request.query_params.get("from"),
            request.query_params.get("to"),
            cause=request.query_params.get("cause"),
            product_id=request.query_params.get("product"),
            direction=request.query_params.get("direction"),
            page=page,
            page_size=page_size,
        )
        return Response(
            {
                "summary": found.summary,
                "count": found.count,
                "page": found.page,
                "page_size": found.page_size,
                "pages": found.pages,
                "results": serializers.AdjustmentReportLineSerializer(
                    found.results, many=True
                ).data,
            }
        )


class AdjustmentDetailView(APIView):
    """GET `/api/adjustments/{id}` — the sheet or the posted/cancelled document (spec §2, §6).

    One route, two payloads: an `OPEN` sheet is blind for every role — no `expected_qty`, no
    `difference_qty`, no `unit_cost` on any line, only coverage counts — and a final document
    publishes all three (ADR 0024).
    """

    def get(self, request, pk):
        require_role(request.user, *READ_ROLES)
        return Response(_adjustment_detail(adjustments.get_adjustment(pk)))


class AdjustmentLineCountView(APIView):
    """POST `/api/adjustments/{id}/lines` — count one product on the open sheet (spec §3, §6).

    Any active account counts: the service gates on the sheet being `OPEN`, not on the role
    (§7). `{product_id, counted_qty, cause_code?, note?}` upserts that product's single line and
    the answer is the sheet as the blind payload now stands, so the table can show coverage
    without a second read.

    `unit_cost` is accepted beside those fields because found stock enters at a cost the manager
    states (ADR 0020) and this is the only route that writes a line; the open payload never
    echoes it back (ADR 0024), while `preview` shows it to the manager who posts.
    """

    def post(self, request, pk):
        require_role(request.user)
        payload = _payload(request)
        adjustments.count(
            request.user,
            pk,
            payload.get("product_id"),
            payload.get("counted_qty"),
            payload.get("cause_code"),
            payload.get("note"),
            unit_cost=payload.get("unit_cost"),
        )
        return Response(_adjustment_detail(adjustments.get_adjustment(pk)))


class AdjustmentLineResetView(APIView):
    """POST `/api/adjustments/{id}/lines/{line_id}/reset` — back to `NOT COUNTED` (spec §3).

    Any active account may reset; `OPEN` is the gate. The response is the sheet again, so the
    row leaves the counted list and the coverage counts move together. A line that belongs to a
    different sheet than the path names is the same 404 an unknown line gets.
    """

    def post(self, request, pk, line_id):
        require_role(request.user)
        adjustments.reset(request.user, line_id, adjustment_id=pk)
        return Response(_adjustment_detail(adjustments.get_adjustment(pk)))


class AdjustmentPreviewView(APIView):
    """POST `/api/adjustments/{id}/preview` — the posting confirmation (spec §3, A8, §7).

    Manager/admin only and read-only: it writes nothing and takes no lock. Every blocker the
    post would hit is in the answer, so the screen can render them against their rows before
    anyone confirms.
    """

    def post(self, request, pk):
        require_role(request.user, *ADJUSTMENT_ROLES)
        plan = adjustments.preview(request.user, pk)
        return Response(serializers.AdjustmentPreviewSerializer(plan).data)


class AdjustmentPostView(APIView):
    """POST `/api/adjustments/{id}/post` — post the sheet, or refuse it in full (spec §4, §6).

    Manager/admin only. `Idempotency-Key` (`inventory.adjustment`) makes a replay answer the
    document the first submit posted; without one the service still refuses a second post with
    the `not_open` 409. A blocked sheet is the 422 `adjustment_blocked` with one entry per
    offending line, and the sheet is still `OPEN`.
    """

    def post(self, request, pk):
        require_role(request.user, *ADJUSTMENT_ROLES)
        adjustment = adjustments.post(request.user, pk, _idempotency_key(request))
        return Response(_adjustment_detail(adjustments.get_adjustment(adjustment.pk)))


class AdjustmentCancelView(APIView):
    """POST `/api/adjustments/{id}/cancel` — `{reason?}`; final, lines kept (spec §3, §7)."""

    def post(self, request, pk):
        require_role(request.user, *ADJUSTMENT_ROLES)
        adjustments.cancel(request.user, pk, _payload(request).get("reason"))
        return Response(_adjustment_detail(adjustments.get_adjustment(pk)))


# ------------------------------------------------------------------------------------- helpers


def _payload(request) -> dict[str, Any]:
    """The request body as a plain mapping; the service refuses unknown keys itself."""
    data = request.data
    if hasattr(data, "dict"):
        data = data.dict()
    return dict(data)


def _idempotency_key(request) -> str | None:
    """The state-changing submission's key, if the client sent one (README §6)."""
    return request.headers.get("Idempotency-Key")


def _page_params(request) -> tuple[int, int]:
    """The shared `page`/`page_size` pair, clamped and validated once for every list (README §6)."""
    return pagination.page_params(
        request.query_params.get("page"), request.query_params.get("page_size")
    )


def _serialized_page(
    page: dict[str, Any], serializer: type, *, keep_totals: bool = False
) -> dict[str, Any]:
    """Shape one service page's DTOs through a serializer, keeping the shared list envelope.

    `totals` (the valuation report's grand total) is present only where the report defines one.
    """
    body = {key: value for key, value in page.items() if key != "results"}
    if not keep_totals:
        body.pop("totals", None)
    body["results"] = serializer(page["results"], many=True).data
    return body


def _product(product: Any) -> dict[str, Any]:
    """The detail document for a product the service just wrote (it returns the model)."""
    return serializers.ProductSerializer(services.get_product(product)).data


def _adjustment_detail(adjustment: Any) -> dict[str, Any]:
    """One adjustment's full payload: header, coverage counts and rows (§2, §6).

    The blind rule is applied here by naming the document's state once: the summary carries only
    counts whatever the state, and the line serializer drops the three figures while it is
    `OPEN`. There is no role input to this function — the payload is the same for a cashier, a
    manager and an admin (ADR 0024).
    """
    return serializers.AdjustmentDetailSerializer(
        {
            "adjustment": adjustments.summary_of(adjustment),
            "lines": adjustments.read_lines(adjustment),
        },
        context={"blind": adjustment.state == AdjustmentState.OPEN},
    ).data


def _target_product(pk: int) -> services.ProductDTO:
    """The product a route names; an unknown id is the API's 404, not a 500 (spec/README §6)."""
    try:
        return services.get_product(pk)
    except Product.DoesNotExist:
        raise Http404 from None


def _target_category(pk: int) -> Category:
    """The category a route names; an unknown id is the API's 404, not a 500."""
    try:
        return Category.objects.get(pk=pk)
    except Category.DoesNotExist:
        raise Http404 from None


def _optional_id(raw: Any, field: str) -> int | None:
    """An optional integer query filter; a non-number is a field error naming the parameter."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    try:
        return int(str(raw).strip())
    except ValueError:
        raise ValidationError({field: ["Enter a whole number."]}) from None
