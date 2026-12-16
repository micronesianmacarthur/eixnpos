"""Opening stock: the manual entry path and the create-only CSV import (§6, PRD §5).

Both PRD §5 entry paths are exercised through the services and through `manage.py
import_opening_stock` — the command parses the file, the service owns the transaction. The §9
rows this file owns are the opening-stock half of **Opening stock** (audited layers and movements)
and decision I4's all-or-nothing import; the receiving rows live in
`tests/test_inventory_receiving.py`.
"""

import hashlib
import io
from decimal import Decimal
from itertools import count
from pathlib import Path

import pytest
from django.contrib.auth import get_user_model
from django.core.management import CommandError, call_command
from rest_framework.exceptions import ValidationError

from eixnpos.apps.app_settings.models import TaxCategory
from eixnpos.apps.inventory import errors, services
from eixnpos.apps.inventory.models import (
    Category,
    CategoryAuditEntry,
    FifoLayer,
    Product,
    Source,
    StockMovement,
)
from eixnpos.core.errors import BusinessRule

pytestmark = pytest.mark.django_db

User = get_user_model()

_seq = count(1)


def make_actor() -> User:
    username = f"opener{next(_seq)}"
    return User.objects.create(
        username=username,
        display_name=username.upper(),
        pin_hash=f"hash-{username}",
        pin_fingerprint=f"fingerprint-{username}",
    )


def make_product(**overrides) -> Product:
    values = {
        "sku": f"gen-{next(_seq):04d}",
        "name": f"TEST PRODUCT {next(_seq)}",
        "kind": Product.Kind.STOCKED,
        "tax_category": TaxCategory.objects.get(name="STANDARD"),
    }
    values.update(overrides)
    return Product.objects.create(**values)


def make_category(name: str) -> Category:
    return Category.objects.create(name=name)


def write_csv(tmp_path, rows: list[str], header: str | None = None) -> Path:
    header = header or "name,category,cost,qty,price,min_stock"
    path = tmp_path / "opening-stock.csv"
    path.write_text("\n".join([header, *rows]) + "\n", encoding="utf-8")
    return path


def import_csv(path, operator: User) -> str:
    out = io.StringIO()
    call_command(
        "import_opening_stock",
        "--csv",
        str(path),
        "--operator",
        operator.username,
        stdout=out,
    )
    return out.getvalue()


def refused(call) -> BusinessRule:
    with pytest.raises(BusinessRule) as info:
        call()
    return info.value


# ------------------------------------------------------------------------------- manual path


def test_manual_opening_stock_writes_a_layer_a_movement_and_the_note():
    """PRD §5: existing-product opening stock is an OPENING_STOCK layer at the entered cost."""
    actor = make_actor()
    product = make_product()

    layer = services.add_opening_stock(actor, product.pk, "4", "1.25", "Counted on 1 Dec")

    assert (layer.qty_received, layer.qty_remaining) == (Decimal("4.000"), Decimal("4.000"))
    assert layer.unit_cost == Decimal("1.25")
    assert layer.source_type == Source.OPENING_STOCK
    assert layer.source_id is None, "§6 has no header table for opening stock"
    (movement,) = StockMovement.objects.filter(product=product)
    assert movement.qty_delta == Decimal("4.000")
    assert movement.on_hand_after == Decimal("4.000")
    assert movement.source_type == Source.OPENING_STOCK
    assert movement.note == "Counted on 1 Dec"
    assert movement.operator == actor
    product.refresh_from_db()
    assert product.on_hand_qty == Decimal("4.000")


def test_manual_opening_stock_refuses_archived_and_non_stock_products():
    """PRD §5: only an existing active stocked product can take a manual opening batch."""
    actor = make_actor()
    archived = make_product()
    services.archive_product(actor, archived, "Discontinued")
    assert (
        refused(lambda: services.add_opening_stock(actor, archived.pk, "1", "1", None)).code
        == errors.PRODUCT_ARCHIVED
    )

    non_stock = make_product(kind=Product.Kind.NON_STOCK)
    assert (
        refused(lambda: services.add_opening_stock(actor, non_stock.pk, "1", "1", None)).code
        == errors.PRODUCT_NOT_STOCKED
    )

    assert FifoLayer.objects.count() == 0
    assert StockMovement.objects.count() == 0


def test_manual_opening_stock_validates_quantity_cost_and_note():
    """§6: a batch moves stock, so qty > 0 and cost >= 0; the note fits its column."""
    actor = make_actor()
    product = make_product()

    with pytest.raises(ValidationError) as info:
        services.add_opening_stock(actor, product.pk, "0", "1", None)
    assert "qty" in info.value.detail

    with pytest.raises(ValidationError) as info:
        services.add_opening_stock(actor, product.pk, "1", "-0.01", None)
    assert "unit_cost" in info.value.detail

    with pytest.raises(ValidationError) as info:
        services.add_opening_stock(actor, product.pk, "1", "1", "x" * 501)
    assert "note" in info.value.detail

    assert FifoLayer.objects.count() == 0


def test_manual_opening_stock_is_idempotent_under_its_scope():
    """§6: a retried submission writes one layer, not two."""
    actor = make_actor()
    product = make_product()

    first = services.add_opening_stock(
        actor, product.pk, "2", "1.50", "Opening", idempotency_key="open-1"
    )
    replay = services.add_opening_stock(
        actor, product.pk, "2", "1.50", "Opening", idempotency_key="open-1"
    )

    assert replay.pk == first.pk
    assert FifoLayer.objects.filter(product=product).count() == 1
    product.refresh_from_db()
    assert product.on_hand_qty == Decimal("2.000")


# ------------------------------------------------------------------------------ CSV import


def test_csv_import_creates_products_layers_and_movements(tmp_path):
    """PRD §5: each row is a new stocked product plus its opening layer, in one batch."""
    actor = make_actor()
    make_category("BEVERAGES")
    make_category("SNACKS")
    path = write_csv(
        tmp_path,
        [
            "Green Tea,BEVERAGES,1.20,10,2.00,3",
            "Crisps,SNACKS,0.75,4,1.50,0",
        ],
    )

    output = import_csv(path, actor)

    assert "Imported 2 products" in output
    tea = Product.objects.get(name="GREEN TEA")
    crisps = Product.objects.get(name="CRISPS")
    assert tea.sku == f"bvr-{tea.pk:04d}"
    assert crisps.sku == f"snc-{crisps.pk:04d}"
    assert tea.kind == Product.Kind.STOCKED
    assert (tea.cost_price, tea.retail_price) == (Decimal("1.20"), Decimal("2.00"))
    assert tea.min_stock_level == Decimal("3.000")
    assert crisps.min_stock_level == Decimal("0.000")
    assert tea.on_hand_qty == Decimal("10.000")
    assert crisps.on_hand_qty == Decimal("4.000")
    assert FifoLayer.objects.filter(source_type=Source.OPENING_STOCK).count() == 2
    assert StockMovement.objects.filter(source_type=Source.OPENING_STOCK).count() == 2
    assert set(StockMovement.objects.values_list("operator_id", flat=True)) == {actor.pk}


def test_csv_import_creates_an_unknown_category_once_and_audits_it():
    """§9 CSV categories: an unknown name previews clean, is created once, and is audited."""
    actor = make_actor()
    content = (
        b"name,category,cost,qty,price,min_stock\n"
        b"Green Tea,BOTTLED,1.20,10,2.00,3\n"
        b"Apple Juice,BOTTLED,2.00,4,3.50,0\n"
        b"Crisps,SNACKS,0.75,4,1.50,0\n"
    )

    preview = services.opening_stock_import(actor, content, dry_run=True)

    assert (preview.ok_count, preview.error_count) == (3, 0)
    assert [row.as_dict()["new_category"] for row in preview.rows] == [
        "BOTTLED",
        "BOTTLED",
        "SNACKS",
    ]
    assert [row.as_dict()["similar_to"] for row in preview.rows] == [None, None, None]
    assert [category.as_dict() for category in preview.new_categories] == [
        {"name": "BOTTLED"},
        {"name": "SNACKS"},
    ]
    assert Category.objects.count() == 0, "a dry run creates nothing"

    result = services.opening_stock_import(actor, content)

    assert {line.name for line in result.lines} == {"GREEN TEA", "APPLE JUICE", "CRISPS"}
    assert set(Category.objects.values_list("name", flat=True)) == {"BOTTLED", "SNACKS"}
    assert Product.objects.get(name="GREEN TEA").category.name == "BOTTLED"
    audit = CategoryAuditEntry.objects.get(subject__name="BOTTLED")
    assert audit.actor == actor
    assert audit.action == "created"
    assert audit.reason == services.CATEGORY_IMPORT_REASON == "opening-stock import"
    assert audit.source == CategoryAuditEntry.Source.OPENING_STOCK_IMPORT
    assert audit.batch == hashlib.sha256(content).hexdigest()
    assert CategoryAuditEntry.objects.count() == 2

    replay = services.opening_stock_import(actor, content)

    assert replay.replayed is True
    assert Category.objects.count() == 2, "the replay creates no second category"
    assert CategoryAuditEntry.objects.count() == 2


@pytest.mark.parametrize(
    ("name", "existing", "expected"),
    [
        ("BEVERAGES", ["BEVERAGE"], "BEVERAGE"),
        ("SPICES", ["SPICE"], "SPICE"),
        ("BREAD", ["BED"], None),
        ("BEVERAGES", ["SNACKS", "BEVERAGE", "BEVERAGES LINE"], "BEVERAGE"),
        ("BUTCHER", ["BUTCHERY"], "BUTCHERY"),
        ("DELICATESSEN", ["DELI"], None),
    ],
)
def test_similar_category_is_the_shared_prefix_and_two_edits(name, existing, expected):
    """§6: similar = the same first four characters and an edit distance of at most two."""
    assert services._similar_category(name, existing) == expected


def test_csv_similarity_warns_and_never_refuses():
    """§9 CSV similarity: `BEVERAGES`/`BEVERAGE` warns and still commits; `BREAD`/`BED` does not."""
    actor = make_actor()
    make_category("BEVERAGE")
    make_category("BED")
    content = (
        b"name,category,cost,qty,price,min_stock\n"
        b"Green Tea,BEVERAGES,1.20,1,2.00,0\n"
        b"Bread,BREAD,1.00,1,2.00,0\n"
    )

    preview = services.opening_stock_import(actor, content, dry_run=True)

    first, second = preview.rows
    assert (first.new_category, first.similar_to) == ("BEVERAGES", "BEVERAGE")
    assert (second.new_category, second.similar_to) == ("BREAD", None)
    assert preview.error_count == 0
    assert [category.as_dict() for category in preview.new_categories] == [
        {"name": "BEVERAGES", "similar_to": "BEVERAGE"},
        {"name": "BREAD"},
    ]

    # The warning is a warning: the commit goes through and creates both names.
    committed = services.opening_stock_import(actor, content)

    assert {line.name for line in committed.lines} == {"GREEN TEA", "BREAD"}
    assert set(Category.objects.values_list("name", flat=True)) == {
        "BEVERAGE",
        "BED",
        "BEVERAGES",
        "BREAD",
    }


def test_csv_import_refuses_an_archived_name_with_its_own_message():
    """§9 CSV similarity: an archived name is still refused — there is nothing to create."""
    actor = make_actor()
    services.archive_category(make_category("BEVERAGES"))
    content = b"name,category,cost,qty,price,min_stock\nGreen Tea,BEVERAGES,1.20,1,2.00,0\n"

    preview = services.opening_stock_import(actor, content, dry_run=True)

    (row,) = preview.rows
    assert row.ok is False
    assert [error.message for error in row.errors] == [
        "the category BEVERAGES is archived; restore it in Inventory first."
    ]
    assert row.new_category is None, "an archived name is not a new category"
    assert preview.new_categories == ()


def test_csv_import_commits_nothing_on_a_bad_row(tmp_path):
    """§9 CSV rollback: one bad row rolls the whole file back — the category it would add too."""
    actor = make_actor()
    make_category("BEVERAGES")
    path = write_csv(
        tmp_path,
        [
            "Green Tea,BEVERAGES,1.20,10,2.00,3",
            "Mystery Item,DELICATESSEN,abc,1,2.00,0",
        ],
    )

    with pytest.raises(CommandError, match=r"row 2.*Enter a number"):
        import_csv(path, actor)

    assert Product.objects.count() == 0
    assert FifoLayer.objects.count() == 0
    assert StockMovement.objects.count() == 0
    assert not Category.objects.filter(name="DELICATESSEN").exists()
    assert CategoryAuditEntry.objects.count() == 0


@pytest.mark.parametrize(
    ("row", "message"),
    [
        ("Bad Cost,BEVERAGES,abc,1,2.00,0", "row 1"),
        ("No Qty,BEVERAGES,1.00,,2.00,0", "row 1"),
        ("Negative Cost,BEVERAGES,-1.00,1,2.00,0", "row 1"),
        ("Zero Qty,BEVERAGES,1.00,0,2.00,0", "row 1"),
        ("No Min,BEVERAGES,1.00,1,2.00,", "row 1"),
    ],
)
def test_csv_import_refuses_invalid_values(tmp_path, row, message):
    """PRD §5: every one of the six columns is required and bounded; the row is named."""
    actor = make_actor()
    make_category("BEVERAGES")
    path = write_csv(tmp_path, [row])

    with pytest.raises(CommandError, match=message):
        import_csv(path, actor)

    assert Product.objects.count() == 0


def test_csv_import_rolls_back_when_a_row_fails_while_writing(tmp_path, monkeypatch):
    """Decision I4 / §9 CSV rollback: the transaction covers the writes, categories included."""
    actor = make_actor()
    rows = [
        {
            "name": "GREEN TEA",
            "category": "DELICATESSEN",
            "cost": "1.20",
            "qty": "1",
            "price": "2.00",
            "min_stock": "0",
        },
        {
            "name": "BLACK TEA",
            "category": "DELICATESSEN",
            "cost": "1.30",
            "qty": "2",
            "price": "2.50",
            "min_stock": "0",
        },
    ]
    real = services.create_product
    calls = count(1)

    def flaky(actor_, data):
        if next(calls) == 2:
            raise RuntimeError("the second insert failed")
        return real(actor_, data)

    monkeypatch.setattr(services, "create_product", flaky)
    with pytest.raises(RuntimeError):
        services.import_opening_stock_rows(actor, rows)

    assert Product.objects.count() == 0
    assert FifoLayer.objects.count() == 0
    assert StockMovement.objects.count() == 0
    assert not Category.objects.filter(name="DELICATESSEN").exists(), (
        "the category the commit created goes back with the products it referenced"
    )
    assert CategoryAuditEntry.objects.count() == 0


def test_csv_import_refuses_a_duplicate_inside_the_file(tmp_path):
    """PRD §5: same normalised name + category twice in the file is an error, not a merge."""
    actor = make_actor()
    make_category("BEVERAGES")
    path = write_csv(
        tmp_path,
        [
            "Green  Tea,BEVERAGES,1.20,1,2.00,0",
            "green tea,BEVERAGES,1.30,1,2.10,0",
        ],
    )

    with pytest.raises(CommandError, match=r"row 2.*already appears on row 1"):
        import_csv(path, actor)

    assert Product.objects.count() == 0


def test_csv_import_refuses_a_duplicate_against_an_archived_product(tmp_path):
    """PRD §5: the duplicate check covers the whole catalogue, archived rows included."""
    actor = make_actor()
    category = make_category("BEVERAGES")
    make_product(name="GREEN TEA", category=category, is_active=False)
    path = write_csv(tmp_path, ["Green Tea,BEVERAGES,1.20,1,2.00,0"])

    with pytest.raises(CommandError, match="already exists in category BEVERAGES"):
        import_csv(path, actor)

    assert Product.objects.count() == 1


def test_csv_import_refuses_an_archived_category(tmp_path):
    """PRD §1.6: an archived category cannot take a new product."""
    actor = make_actor()
    category = make_category("BEVERAGES")
    services.archive_category(category)
    path = write_csv(tmp_path, ["Green Tea,BEVERAGES,1.20,1,2.00,0"])

    with pytest.raises(CommandError, match="archived"):
        import_csv(path, actor)

    assert Product.objects.count() == 0


def test_csv_import_requires_the_exact_header_and_at_least_one_row(tmp_path):
    """PRD §5's six columns are the contract; a template missing one cannot be guessed."""
    actor = make_actor()
    make_category("BEVERAGES")

    missing = write_csv(
        tmp_path, ["Green Tea,BEVERAGES,1.20,1,2.00"], header="name,category,cost,qty,price"
    )
    with pytest.raises(CommandError, match="must have exactly the columns"):
        import_csv(missing, actor)

    empty = write_csv(tmp_path, [])
    with pytest.raises(CommandError, match="no data rows"):
        import_csv(empty, actor)


def test_re_running_the_same_file_replays_instead_of_duplicating(tmp_path):
    """§6 idempotency: the default key is the file's digest, so a second run changes nothing."""
    actor = make_actor()
    make_category("BEVERAGES")
    path = write_csv(tmp_path, ["Green Tea,BEVERAGES,1.20,1,2.00,0"])

    first = import_csv(path, actor)
    second = import_csv(path, actor)

    assert "Imported 1 products" in first
    assert "already imported" in second
    assert Product.objects.count() == 1
    assert FifoLayer.objects.count() == 1
    assert StockMovement.objects.count() == 1


def test_a_missing_operator_account_is_a_refusal(tmp_path):
    """Every movement carries an operator (§1), so the command cannot invent one."""
    make_category("BEVERAGES")
    path = write_csv(tmp_path, ["Green Tea,BEVERAGES,1.20,1,2.00,0"])

    out = io.StringIO()
    with pytest.raises(CommandError, match="no account has the username"):
        call_command(
            "import_opening_stock",
            "--csv",
            str(path),
            "--operator",
            "nobody",
            stdout=out,
        )
