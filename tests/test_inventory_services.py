"""The catalogue kernel of docs/spec/inventory.md §2 and the reads §3 exposes (PRD §1).

The §9 acceptance rows this file owns are **SKU**, the read half of **Archived product** and the
"returns DTOs, never another app's model" rule the card names. Everything is exercised through
`inventory.services` — the same door a view, a management command and another app's service call
use — so a passing test is a statement about the contract, not about an internal helper.
"""

from decimal import Decimal
from itertools import count

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from eixnpos.apps.app_settings import services as app_settings
from eixnpos.apps.app_settings.models import TaxCategory
from eixnpos.apps.inventory import errors, services
from eixnpos.apps.inventory.models import (
    Category,
    FifoLayer,
    InventoryAuditEntry,
    Product,
    Source,
    StockMovement,
)
from eixnpos.core.errors import BusinessRule

pytestmark = pytest.mark.django_db

User = get_user_model()

_seq = count(1)


def make_actor() -> User:
    username = f"actor{next(_seq)}"
    return User.objects.create(
        username=username,
        display_name=username.upper(),
        pin_hash=f"hash-{username}",
        pin_fingerprint=f"fingerprint-{username}",
    )


def standard_tax() -> TaxCategory:
    return TaxCategory.objects.get(name="STANDARD")


def make_category(name: str | None = None) -> Category:
    return Category.objects.create(name=name or f"CATEGORY {next(_seq)}")


def make_product(**overrides) -> Product:
    """A catalogue row written straight to the ORM; the services are what this file tests."""
    values = {
        "sku": f"gen-{next(_seq):04d}",
        "name": "TEST PRODUCT",
        "kind": Product.Kind.STOCKED,
        "tax_category": standard_tax(),
    }
    values.update(overrides)
    return Product.objects.create(**values)


def stocked_product(actor: User, **overrides):
    values = {
        "name": "GREEN TEA",
        "kind": Product.Kind.STOCKED,
        "cost_price": "2.50",
        "retail_price": "4.00",
    }
    values.update(overrides)
    return services.create_product(actor, values)


def refused(call):
    with pytest.raises(BusinessRule) as info:
        call()
    return info.value


# ---------------------------------------------------------------------------------------- SKU


def test_sku_is_the_first_letter_and_the_next_two_consonants():
    """§9 "SKU": `BEVERAGES #42 -> bvr-0042`, `OIL -> olx-…`, one letter -> `bxx-…`."""
    assert services.sku(42, "BEVERAGES") == "bvr-0042"
    assert services.sku(42, "OIL") == "olx-0042"
    assert services.sku(42, "B") == "bxx-0042"
    assert services.sku(42, "tea") == "txx-0042"
    assert services.sku(42, "Beverages") == "bvr-0042"


def test_sku_widens_past_four_digits_instead_of_truncating():
    """§2: the 4-digit id is padded, and past 9 999 it widens rather than wrapping."""
    assert services.sku(7, "OIL") == "olx-0007"
    assert services.sku(9_999, "OIL") == "olx-9999"
    assert services.sku(10_000, "OIL") == "olx-10000"


def test_sku_falls_back_to_gen_when_the_source_has_no_letter():
    """PRD §1.5: no alphabetic source (no category, no name) is the `gen` fallback."""
    assert services.sku(5, None) == "gen-0005"
    assert services.sku(5, "") == "gen-0005"
    assert services.sku(5, "123") == "gen-0005"


# ------------------------------------------------------------------------------------- create


def test_create_assigns_the_sku_once_from_the_category_and_never_rewrites_it():
    """§2 and PRD §1.6: the code is minted at creation; a rename is a display change."""
    actor = make_actor()
    category = make_category("BEVERAGES")

    product = stocked_product(actor, category=category.pk)

    assert product.sku == f"bvr-{product.pk:04d}"
    assert product.name == "GREEN TEA"
    assert product.is_active is True
    assert product.on_hand_qty == Decimal("0.000")

    services.rename_category(category, "DRINKS")
    services.update_product(actor, product, {"name": "BLACK TEA"}, product.version)

    assert Product.objects.get(pk=product.pk).sku == f"bvr-{product.pk:04d}"


def test_create_without_a_category_uses_the_product_name_for_the_sku():
    """PRD §1.5's fallback: no category means the product name is the consonant source."""
    product = stocked_product(make_actor(), name="OIL", category=None)

    assert product.sku == f"olx-{product.pk:04d}"


def test_create_defaults_the_tax_category_to_the_seeded_standard_band():
    """PRD §1.2: every product references a tax band; the service supplies STANDARD."""
    product = stocked_product(make_actor())

    assert product.tax_category_id == standard_tax().pk
    assert services.get_product(product.pk).tax_category_id == standard_tax().pk


def test_a_non_stock_product_is_creatable_without_prices_or_stock():
    """PRD §1.3: a non-stock item needs identity only; cost, retail and minimum stay null."""
    product = stocked_product(
        make_actor(),
        name="IFTIKHAR TOKEN",
        kind=Product.Kind.NON_STOCK,
        cost_price=None,
        retail_price=None,
        min_stock_level=None,
    )

    assert product.kind == Product.Kind.NON_STOCK
    assert product.cost_price is None
    assert product.retail_price is None
    assert product.min_stock_level is None


def test_a_stocked_product_can_be_a_draft_for_a_later_mapping():
    """PRD §1.3: a stocked child product may be created before its cost is known."""
    product = stocked_product(make_actor(), name="CHILD BAG", cost_price=None, retail_price=None)

    assert product.cost_price is None
    assert product.retail_price is None


def test_pass_through_is_only_meaningful_on_a_non_stock_product():
    """PRD §1.1: the token flag is a non-stock concept; a stocked row carrying it is refused."""
    error = refused(lambda: stocked_product(make_actor(), is_pass_through=True))

    assert error.code == errors.PASS_THROUGH_REQUIRES_NON_STOCK


def test_create_refuses_stock_sku_and_status_as_payload_fields():
    """Stock is not typed in: it comes from receiving (§4); SKU and status are service-owned."""
    actor = make_actor()
    for field in ("on_hand_qty", "sku", "is_active"):
        with pytest.raises(ValidationError) as info:
            services.create_product(actor, {"name": "X", "kind": "STOCKED", field: "1"})
        assert field in info.value.detail, field


def test_create_audits_the_creation_as_one_row_level_fact():
    """PRD §1.3: a create is one audit row with no field and no values."""
    actor = make_actor()
    product = stocked_product(actor)

    (entry,) = InventoryAuditEntry.objects.filter(subject=product).order_by("pk")

    assert entry.action == "created"
    assert entry.field is None
    assert entry.actor == actor


# ------------------------------------------------------------------------------------- update


def test_update_writes_one_audit_row_per_changed_field():
    """PRD §1.3: each changed field is one row with old and new as text."""
    actor = make_actor()
    product = stocked_product(actor)

    services.update_product(
        actor,
        product,
        {"name": "JASMINE TEA", "retail_price": "5.25", "min_stock_level": "3"},
        product.version,
    )

    entries = {
        entry.field: entry
        for entry in InventoryAuditEntry.objects.filter(subject=product, action="updated")
    }
    assert set(entries) == {"name", "retail_price", "min_stock_level"}
    assert (entries["name"].old_value, entries["name"].new_value) == ("GREEN TEA", "JASMINE TEA")
    assert (entries["retail_price"].old_value, entries["retail_price"].new_value) == (
        "4.00",
        "5.25",
    )
    assert (entries["min_stock_level"].old_value, entries["min_stock_level"].new_value) == (
        None,
        "3.000",
    )


def test_update_ignores_unchanged_fields_and_does_not_bump_the_version():
    """PRD §7: a save that changed nothing is not a new version and writes no audit row."""
    actor = make_actor()
    product = stocked_product(actor)

    same = services.update_product(actor, product, {"name": "green tea"}, product.version)

    assert same.version == 1
    assert not InventoryAuditEntry.objects.filter(subject=product, action="updated").exists()


def test_a_stale_version_is_409_and_leaves_the_row_alone():
    """PRD §1.3, §7: the second form rendered at version 1 cannot overwrite the first save."""
    actor = make_actor()
    product = stocked_product(actor)
    services.update_product(actor, product, {"name": "FIRST SAVE"}, product.version)

    error = refused(
        lambda: services.update_product(actor, product, {"name": "STALE SAVE"}, product.version)
    )

    assert error.code == errors.VERSION_CONFLICT
    assert error.status_code == 409
    assert Product.objects.get(pk=product.pk).name == "FIRST SAVE"


def test_a_stocked_product_holding_quantity_cannot_become_non_stock():
    """PRD §3.5: the kind change would orphan layers and on-hand stock."""
    actor = make_actor()
    product = stocked_product(actor)
    Product.objects.filter(pk=product.pk).update(on_hand_qty=Decimal("2.000"))

    error = refused(
        lambda: services.update_product(
            actor, product, {"kind": Product.Kind.NON_STOCK}, product.version
        )
    )

    assert error.code == errors.PRODUCT_IN_STOCK
    assert Product.objects.get(pk=product.pk).kind == Product.Kind.STOCKED


def test_a_pass_through_product_cannot_become_stocked():
    """PRD §1.1: the flag is meaningful only on a non-stock row, whichever field changes."""
    actor = make_actor()
    product = stocked_product(make_actor(), name="TOKEN", kind=Product.Kind.NON_STOCK)
    product = services.update_product(actor, product, {"is_pass_through": True}, product.version)

    error = refused(
        lambda: services.update_product(
            actor, product, {"kind": Product.Kind.STOCKED}, product.version
        )
    )

    assert error.code == errors.PASS_THROUGH_REQUIRES_NON_STOCK


def test_an_edit_records_the_reason_on_every_changed_field():
    """PRD §5: when a reason is supplied it rides the audit rows, one per change."""
    actor = make_actor()
    product = stocked_product(actor)

    services.update_product(
        actor,
        product,
        {"name": "NEW NAME", "retail_price": "9.99", "reason": "Supplier repriced."},
        product.version,
    )

    reasons = set(
        InventoryAuditEntry.objects.filter(subject=product, action="updated").values_list(
            "reason", flat=True
        )
    )
    assert reasons == {"Supplier repriced."}


# --------------------------------------------------------------------------- archive & restore


def test_archive_requires_a_reason_never_deletes_and_audits():
    """PRD §1.4, §5: archived, not deleted; the reason is on the row-level audit entry."""
    actor = make_actor()
    product = stocked_product(actor)

    with pytest.raises(ValidationError) as info:
        services.archive_product(actor, product, None)
    assert info.value.detail["reason"][0] == "A reason is required to archive a product."

    archived = services.archive_product(actor, product, "Discontinued line")

    assert archived.is_active is False
    assert Product.objects.filter(pk=product.pk).exists()
    (entry,) = InventoryAuditEntry.objects.filter(subject=product, action="archived")
    assert entry.reason == "Discontinued line"
    assert entry.field is None


def test_archiving_twice_and_restoring_an_active_product_are_rejected():
    """PRD §1.4: the transitions are refused, not silent no-ops."""
    actor = make_actor()
    product = stocked_product(actor)

    assert refused(lambda: services.restore_product(actor, product, "Nothing to do")).code == (
        errors.PRODUCT_NOT_ARCHIVED
    )
    services.archive_product(actor, product, "Old stock")
    assert refused(lambda: services.archive_product(actor, product, "Again")).code == (
        errors.PRODUCT_ALREADY_ARCHIVED
    )

    restored = services.restore_product(actor, product, "Back in the catalogue")

    assert restored.is_active is True
    assert restored.pk == product.pk
    (entry,) = InventoryAuditEntry.objects.filter(subject=product, action="restored")
    assert entry.reason == "Back in the catalogue"


def test_an_archived_product_still_resolves_on_the_records_that_name_it():
    """§9 "Archived product": history resolves it; only picking excludes it (PRD §1.4)."""
    actor = make_actor()
    product = stocked_product(actor, name="OLD OIL")
    FifoLayer.objects.create(
        product=product,
        qty_received=Decimal("4.000"),
        qty_remaining=Decimal("4.000"),
        unit_cost=Decimal("1.25"),
        source_type=Source.OPENING_STOCK,
    )
    StockMovement.objects.create(
        product=product,
        qty_delta=Decimal("4.000"),
        source_type=Source.OPENING_STOCK,
        unit_cost=Decimal("1.25"),
        on_hand_after=Decimal("4.000"),
        operator=actor,
    )
    Product.objects.filter(pk=product.pk).update(
        on_hand_qty=Decimal("4.000"), min_stock_level=Decimal("10.000")
    )
    services.archive_product(actor, product, "No longer stocked")

    dto = services.get_product(product.pk)

    assert dto.is_active is False
    assert dto.sku == product.sku
    assert services.product_movements(product.pk)["count"] == 1
    assert [row.product_id for row in services.fifo_valuation(product.pk)] == [product.pk]
    assert services.low_stock() == []


# -------------------------------------------------------------------------------------- reads


def test_low_stock_is_stocked_positive_minimum_and_at_or_below_it():
    """PRD §1.7: `stocked AND min > 0 AND on_hand > 0 AND on_hand <= min`; zero is out, not low."""
    below = make_product(
        name="B", kind=Product.Kind.STOCKED, min_stock_level=Decimal("5"), on_hand_qty=Decimal("2")
    )
    at = make_product(
        name="A", kind=Product.Kind.STOCKED, min_stock_level=Decimal("5"), on_hand_qty=Decimal("5")
    )
    make_product(
        name="C", kind=Product.Kind.STOCKED, min_stock_level=Decimal("0"), on_hand_qty=Decimal("0")
    )
    make_product(
        name="D",
        kind=Product.Kind.STOCKED,
        min_stock_level=Decimal("5"),
        on_hand_qty=Decimal("9"),
    )
    make_product(
        name="E",
        kind=Product.Kind.NON_STOCK,
        min_stock_level=Decimal("5"),
        on_hand_qty=Decimal("0"),
    )
    archived = make_product(
        name="F",
        kind=Product.Kind.STOCKED,
        min_stock_level=Decimal("5"),
        on_hand_qty=Decimal("1"),
        is_active=False,
    )
    empty = make_product(
        name="G", kind=Product.Kind.STOCKED, min_stock_level=Decimal("5"), on_hand_qty=Decimal("0")
    )

    rows = services.low_stock()

    assert [row.id for row in rows] == [at.pk, below.pk]
    assert archived.pk not in [row.id for row in rows]
    assert empty.pk not in [row.id for row in rows], "a product at zero is out, never low"
    assert all(isinstance(row, services.ProductDTO) for row in rows)


def test_out_of_stock_is_active_stocked_at_zero_whatever_the_minimum():
    """PRD §1.7, dashboard §Defs: "zero is zero" — no minimum still counts as out."""
    no_minimum = make_product(name="A", min_stock_level=None, on_hand_qty=Decimal("0"))
    with_minimum = make_product(
        name="B",
        kind=Product.Kind.STOCKED,
        min_stock_level=Decimal("5"),
        on_hand_qty=Decimal("0"),
    )
    make_product(
        name="C",
        kind=Product.Kind.STOCKED,
        min_stock_level=Decimal("5"),
        on_hand_qty=Decimal("1"),
    )
    make_product(
        name="D",
        kind=Product.Kind.NON_STOCK,
        min_stock_level=Decimal("5"),
        on_hand_qty=Decimal("0"),
    )
    make_product(
        name="E",
        kind=Product.Kind.STOCKED,
        min_stock_level=Decimal("5"),
        on_hand_qty=Decimal("0"),
        is_active=False,
    )

    rows = services.out_of_stock()

    assert [row.id for row in rows] == [no_minimum.pk, with_minimum.pk]
    assert [row.stock_status for row in rows] == ["OUT", "OUT"]
    assert all(isinstance(row, services.ProductDTO) for row in rows)


def test_out_of_stock_count_is_one_count_query_over_the_out_queryset():
    """Dashboard spec §5: the out figure is one `COUNT(*)`, not a list shaped and measured."""
    make_product(name="A", min_stock_level=None, on_hand_qty=Decimal("0"))
    make_product(name="B", min_stock_level=Decimal("5"), on_hand_qty=Decimal("0"))
    make_product(name="C", min_stock_level=Decimal("5"), on_hand_qty=Decimal("1"))

    with CaptureQueriesContext(connection) as captured:
        count = services.out_of_stock_count()

    assert count == len(services.out_of_stock()) == 2
    assert len(captured.captured_queries) == 1, captured.captured_queries
    assert "COUNT(" in captured.captured_queries[0]["sql"].upper()


def test_stock_status_states_each_row_and_reads_na_where_there_is_no_level():
    """PRD §1.7: OUT at zero (no minimum too), LOW at a positive minimum, OK above it, else NA."""
    out = make_product(name="OUT", min_stock_level=None, on_hand_qty=Decimal("0"))
    low = make_product(name="LOW", min_stock_level=Decimal("5"), on_hand_qty=Decimal("5"))
    ok = make_product(name="OK", min_stock_level=Decimal("5"), on_hand_qty=Decimal("6"))
    no_minimum = make_product(name="NO MINIMUM", min_stock_level=None, on_hand_qty=Decimal("3"))
    non_stock = make_product(
        name="SERVICE", kind=Product.Kind.NON_STOCK, min_stock_level=None, on_hand_qty=Decimal("0")
    )
    archived = make_product(
        name="GONE",
        min_stock_level=Decimal("5"),
        on_hand_qty=Decimal("0"),
        is_active=False,
    )

    assert services.stock_status(out) == "OUT"
    assert services.stock_status(low) == "LOW"
    assert services.stock_status(ok) == "OK"
    assert services.stock_status(no_minimum) == "OK"
    assert services.stock_status(non_stock) == "NA"
    assert services.stock_status(archived) == "NA"

    dto = services.get_product(low.pk)
    assert dto.stock_status == "LOW"
    assert services.stock_status(dto) == "LOW"
    assert services.is_low_stock(dto) is True
    assert services.is_low_stock(services.get_product(out.pk)) is False


def test_out_and_low_are_disjoint_and_add_up_to_the_low_stock_alias():
    """Spec §9 "Stock level": the counts partition `low_stock=true`, so no row is counted twice."""
    make_product(name="OUT A", min_stock_level=None, on_hand_qty=Decimal("0"))
    make_product(name="OUT B", min_stock_level=Decimal("5"), on_hand_qty=Decimal("0"))
    make_product(name="LOW A", min_stock_level=Decimal("5"), on_hand_qty=Decimal("1"))
    make_product(name="LOW B", min_stock_level=Decimal("5"), on_hand_qty=Decimal("5"))
    make_product(name="OK", min_stock_level=Decimal("5"), on_hand_qty=Decimal("6"))
    make_product(name="NO MINIMUM", min_stock_level=None, on_hand_qty=Decimal("3"))
    make_product(
        name="SERVICE", kind=Product.Kind.NON_STOCK, min_stock_level=None, on_hand_qty=Decimal("0")
    )
    make_product(
        name="ARCHIVED",
        min_stock_level=Decimal("5"),
        on_hand_qty=Decimal("0"),
        is_active=False,
    )

    out_rows = services.out_of_stock()
    low_rows = services.low_stock()
    alias = services.product_page(low_stock=True)

    out_ids = {row.id for row in out_rows}
    low_ids = {row.id for row in low_rows}

    assert out_ids.isdisjoint(low_ids)
    assert len(out_ids) == len(low_ids) == 2
    assert services.out_of_stock_count() + services.low_stock_count() == alias["count"] == 4
    assert {row.id for row in alias["results"]} == out_ids | low_ids
    assert {row.stock_status for row in alias["results"]} == {"OUT", "LOW"}


def test_low_stock_count_is_the_low_stock_queryset_size_in_one_count_query():
    """Dashboard spec §5/§7: the card counts Inventory's definition, and that costs one COUNT(*).

    The fixture is the same mix the list test uses — below, at and above the level, a zero
    minimum, a non-stock product and an archived one — so the count and the list can only agree
    if both read `low_stock_queryset()`; a second predicate would drift from the list.
    """
    make_product(name="B", min_stock_level=Decimal("5"), on_hand_qty=Decimal("2"))
    make_product(name="A", min_stock_level=Decimal("5"), on_hand_qty=Decimal("5"))
    make_product(name="C", min_stock_level=Decimal("5"), on_hand_qty=Decimal("9"))
    make_product(name="D", min_stock_level=Decimal("0"), on_hand_qty=Decimal("0"))
    make_product(name="E", kind=Product.Kind.NON_STOCK, min_stock_level=Decimal("5"))
    make_product(
        name="F",
        min_stock_level=Decimal("5"),
        on_hand_qty=Decimal("1"),
        is_active=False,
    )

    with CaptureQueriesContext(connection) as captured:
        count = services.low_stock_count()

    assert count == len(services.low_stock()) == 2
    assert len(captured.captured_queries) == 1, captured.captured_queries
    assert "COUNT(" in captured.captured_queries[0]["sql"].upper()


def test_active_product_count_for_supplier_counts_only_active_rows():
    """The read `suppliers.services.active_product_count` relays (spec §3, §4)."""
    from eixnpos.apps.suppliers.models import Supplier

    supplier = Supplier.objects.create(name=f"SUPPLIER {next(_seq)}")
    other = Supplier.objects.create(name=f"SUPPLIER {next(_seq)}")
    make_product(supplier=supplier, is_active=True)
    make_product(supplier=supplier, is_active=True)
    make_product(supplier=supplier, is_active=False)
    make_product(supplier=other, is_active=True)

    assert services.active_product_count_for_supplier(supplier.pk) == 2
    assert services.active_product_count_for_supplier(other.pk) == 1
    assert services.active_product_count_for_supplier(supplier.pk + 999) == 0


def test_product_movements_paginate_documents_newest_first_twenty_five_at_a_time():
    """README §6's pagination shape over the ledger, one row per document, newest first."""
    actor = make_actor()
    product = make_product()
    for index in range(30):
        StockMovement.objects.create(
            product=product,
            qty_delta=Decimal("1.000"),
            source_type=Source.OPENING_STOCK,
            on_hand_after=Decimal(index + 1),
            operator=actor,
            at=timezone.now(),
        )

    first = services.product_movements(product.pk, 1)
    second = services.product_movements(product.pk, 2)

    assert first["count"] == 30
    assert first["page_size"] == 25
    assert first["pages"] == 2
    assert len(first["results"]) == 25
    # Each opening-stock movement has no source_id, so it is a document of its own.
    assert all(row.source_id is None and len(row.movements) == 1 for row in first["results"])
    assert first["results"][0].at >= first["results"][-1].at  # newest first
    assert len(second["results"]) == 5
    with pytest.raises(ValidationError):
        services.product_movements(product.pk, 0)


def test_fifo_valuation_sums_what_is_left_at_each_layer_cost():
    """§3, PRD §3.1: remaining quantity and its cost value, per product."""
    product = make_product()
    other = make_product()
    FifoLayer.objects.create(
        product=product,
        qty_received=Decimal("3.000"),
        qty_remaining=Decimal("3.000"),
        unit_cost=Decimal("1.25"),
        source_type=Source.OPENING_STOCK,
    )
    FifoLayer.objects.create(
        product=product,
        qty_received=Decimal("2.000"),
        qty_remaining=Decimal("2.000"),
        unit_cost=Decimal("2.00"),
        source_type=Source.OPENING_STOCK,
    )
    FifoLayer.objects.create(
        product=other,
        qty_received=Decimal("1.000"),
        qty_remaining=Decimal("0.000"),
        unit_cost=Decimal("9.99"),
        source_type=Source.OPENING_STOCK,
    )

    whole = {row.product_id: row for row in services.fifo_valuation()}
    assert whole[product.pk].qty == Decimal("5.000")
    assert whole[product.pk].value == Decimal("7.75")
    assert other.pk not in whole  # nothing remaining is absent, not a zero row

    only = services.fifo_valuation(product.pk)
    assert [row.product_id for row in only] == [product.pk]


def test_the_tax_category_read_resolves_a_name_or_a_pk():
    """The App Settings read inventory uses to default `tax_category` (README §2.1)."""
    band = standard_tax()

    assert app_settings.tax_category_id("STANDARD") == band.pk
    assert app_settings.tax_category_id("standard") == band.pk
    assert app_settings.tax_category_id(band.pk) == band.pk
    assert app_settings.tax_category_id("NOPE") is None
    assert app_settings.tax_category_id(None) is None


# ----------------------------------------------------------------------------------- categories


def test_category_create_stores_the_canonical_name_and_refuses_a_duplicate():
    """PRD §1.6: categories are managed in inventory; a duplicate is a 409, not a second row."""
    category = services.create_category("  beverages ")

    assert category.name == "BEVERAGES"
    error = refused(lambda: services.create_category("beverages"))
    assert error.code == errors.CATEGORY_EXISTS
    assert error.status_code == 409
    # **Use this category** needs the id, not only the name (spec §7, §8).
    assert error.fields == {"existing": {"id": category.pk, "name": "BEVERAGES"}}
    assert Category.objects.count() == 1


def test_category_lookup_applies_the_trimmed_uppercased_rule_and_misses_without_a_row():
    """Spec §9 "Category lookup": trims and uppercases before comparing; a miss has no row."""
    category = make_category("BEVERAGES")
    archived = make_category("SNACKS")
    services.archive_category(archived)

    def found(name: str) -> Category:
        row = services.category_lookup(name)
        assert row is not None, name
        return row

    assert found("  beverages ").pk == category.pk
    assert found("BEVERAGES").pk == category.pk
    # An archived category still reserves its name, exactly as the create refusal says.
    assert found(" snacks").pk == archived.pk
    assert services.category_lookup("DRINKS") is None
    assert services.category_lookup(None) is None
    assert services.category_lookup("   ") is None
    # Longer than the column: it can never match a row, so the dialog gets a miss, not a 400.
    assert services.category_lookup("X" * 101) is None


def test_category_rename_never_rewrites_a_produced_sku_and_refuses_a_duplicate():
    """PRD §1.6: a rename is a display change; the SKU keeps the letters it was minted with."""
    first = make_category("BEVERAGES")
    second = make_category("SNACKS")
    product = make_product(sku="bvr-0001", category=first)

    renamed = services.rename_category(first, "DRINKS")

    assert renamed.name == "DRINKS"
    assert Product.objects.get(pk=product.pk).sku == "bvr-0001"
    assert services.rename_category(first, "  drinks ").name == "DRINKS"  # no-op, no error
    error = refused(lambda: services.rename_category(first, "SNACKS"))
    assert error.code == errors.CATEGORY_EXISTS
    assert error.fields == {"existing": {"id": second.pk, "name": "SNACKS"}}
    assert Category.objects.get(pk=second.pk).name == "SNACKS"


def test_category_archive_is_the_only_retirement_and_is_rejected_twice():
    """Spec §7: archive only, never delete; and an archived category cannot take a product."""
    category = make_category("BEVERAGES")

    archived = services.archive_category(category)

    assert archived.is_archived is True
    assert Category.objects.filter(pk=category.pk).exists()
    assert refused(lambda: services.archive_category(category)).code == (
        errors.CATEGORY_ALREADY_ARCHIVED
    )
    error = refused(lambda: stocked_product(make_actor(), category=category.pk))
    assert error.code == errors.CATEGORY_ARCHIVED


def test_category_names_answers_the_label_per_product_and_omits_the_unlabelled():
    """ADR 0037 §4, README §2.1: the one read `session_breakdown` makes to file its rows."""
    drinks = make_category("BEVERAGES")
    labelled = make_product(category=drinks)
    unlabelled = make_product()

    assert services.category_names([labelled.pk, unlabelled.pk]) == {labelled.pk: "BEVERAGES"}
    # No ids, or ids the catalogue does not hold, answer an empty map rather than raising: a
    # sale line's product can be gone from a restored catalogue and the line still has to file.
    assert services.category_names([]) == {}
    assert services.category_names([unlabelled.pk]) == {}
    assert services.category_names([10**9]) == {}
