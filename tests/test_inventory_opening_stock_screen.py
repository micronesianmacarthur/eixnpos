"""The Opening Stock CSV screen's routes, and their one-parser promise (PRD §5, spec §6-§9).

§9's two rows live here — **CSV screen** and **CSV template** — plus the promise the card makes
beyond them: `manage.py import_opening_stock` and `POST /api/opening-stock/import` answer the same
verdicts for the same file, because both call `services.opening_stock_import`. The template is
generated from that service's own `OPENING_STOCK_COLUMNS`, so this file also proves the header the
operator downloads is the header the parser accepts, with no example row that would import itself.
"""

from __future__ import annotations

import io
from itertools import count

import pytest
from django.contrib.auth.hashers import make_password
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import CommandError, call_command
from rest_framework.test import APIClient

from eixnpos.apps.app_settings.models import TaxCategory
from eixnpos.apps.inventory import services
from eixnpos.apps.inventory.models import (
    Category,
    CategoryAuditEntry,
    FifoLayer,
    Product,
    Source,
    StockMovement,
)
from eixnpos.apps.users.models import Role, User

pytestmark = pytest.mark.django_db

SEQUENCE = count(1)

HEADER = ",".join(services.OPENING_STOCK_COLUMNS)


# ------------------------------------------------------------------------------- fixtures/helpers


def make_user(role: str = Role.MANAGER.value) -> User:
    number = next(SEQUENCE)
    return User.objects.create(
        username=f"csvscreen{number}",
        display_name=f"CSV {number}",
        role=role,
        password=make_password("correct horse"),
        pin_hash=make_password("1234"),
    )


def signed_in(user: User) -> APIClient:
    api = APIClient()
    api.force_login(user)
    return api


def make_category(name: str) -> Category:
    return Category.objects.create(name=name)


def make_product(name: str, category: Category, **overrides) -> Product:
    values = {
        "sku": f"gen-{next(SEQUENCE):04d}",
        "name": name,
        "kind": Product.Kind.STOCKED,
        "category": category,
        "tax_category": TaxCategory.objects.get(name="STANDARD"),
    }
    values.update(overrides)
    return Product.objects.create(**values)


def csv_bytes(rows: list[str], *, header: str = HEADER, newline: str = "\n") -> bytes:
    """A file as the operator would save it: the parser accepts both endings (§7)."""
    return (newline.join([header, *rows]) + newline).encode("utf-8")


def upload(content: bytes, name: str = "opening-stock.csv") -> SimpleUploadedFile:
    return SimpleUploadedFile(name, content, content_type="text/csv")


def post_import(api: APIClient, content: bytes, *, dry_run: bool = False, key: str | None = None):
    """One POST at the wire; `dry_run` is the query param the screen's preview sends."""
    if key is not None:
        api.credentials(HTTP_IDEMPOTENCY_KEY=key)
    path = "/api/opening-stock/import"
    if dry_run:
        path = f"{path}?dry_run=1"
    try:
        return api.post(path, {"file": upload(content)}, format="multipart")
    finally:
        api.credentials()


def run_command(content: bytes, tmp_path, operator: User) -> str:
    path = tmp_path / "opening-stock.csv"
    path.write_bytes(content)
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


def first_route_error(api: APIClient, content: bytes) -> tuple[int, str | None, str]:
    """The preview's first refusal, in the same three pieces the command renders."""
    response = post_import(api, content, dry_run=True)
    assert response.status_code == 200, response.data
    for row in response.data["rows"]:
        if row["errors"]:
            first = row["errors"][0]
            return row["line"], first["field"], first["message"]
    raise AssertionError("the preview reported no error")


def command_refusal(content: bytes, tmp_path, operator: User) -> str:
    path = tmp_path / "opening-stock.csv"
    path.write_bytes(content)
    with pytest.raises(CommandError) as info:
        call_command(
            "import_opening_stock",
            "--csv",
            str(path),
            "--operator",
            operator.username,
            stdout=io.StringIO(),
        )
    return str(info.value)


# --------------------------------------------------------------------------------- the template


def test_template_is_the_parser_s_header_and_nothing_else():
    """§9 / PRD §5: the download's header equals the importer's own column list, bare."""
    manager = make_user()
    response = signed_in(manager).get("/api/opening-stock/template")

    assert response.status_code == 200
    assert response["Content-Type"].startswith("text/csv")
    assert response["Content-Disposition"] == 'attachment; filename="opening-stock-template.csv"'
    body = response.content
    assert not body.startswith(b"\xef\xbb\xbf"), "UTF-8 without a BOM keeps the first column clean"
    assert body.endswith(b"\r\n"), "Excel expects CRLF"
    assert body.decode("utf-8").splitlines() == [HEADER]
    assert HEADER == ",".join(services.OPENING_STOCK_COLUMNS)
    assert body.decode("utf-8") == f"{HEADER}\r\n"


def test_a_file_filled_from_the_template_previews_clean_and_commits(tmp_path):
    """§9: the template's header plus rows previews clean and commits unchanged."""
    manager = make_user()
    api = signed_in(manager)
    make_category("BEVERAGES")
    content = csv_bytes(
        ["Green Tea,BEVERAGES,1.20,10,2.00,3", "Crisps,BEVERAGES,0.75,4,1.50,0"],
        newline="\r\n",
    )

    preview = post_import(api, content, dry_run=True)

    assert preview.status_code == 200
    assert preview.data["ok_count"] == 2
    assert preview.data["error_count"] == 0
    assert [row["line"] for row in preview.data["rows"]] == [1, 2]
    assert [row["values"]["name"] for row in preview.data["rows"]] == ["Green Tea", "Crisps"]
    assert Product.objects.count() == 0, "a dry run writes nothing"

    committed = post_import(api, content, key="csv-screen-1")

    assert committed.status_code == 200
    assert committed.data["committed"] is True
    assert committed.data["replayed"] is False
    assert committed.data["line_count"] == 2
    assert committed.data["total_cost"] == "15.00"
    assert [line["name"] for line in committed.data["lines"]] == ["GREEN TEA", "CRISPS"]
    assert Product.objects.count() == 2
    assert FifoLayer.objects.filter(source_type=Source.OPENING_STOCK).count() == 2
    assert StockMovement.objects.filter(source_type=Source.OPENING_STOCK).count() == 2


def test_same_file_committed_again_replays_instead_of_duplicating():
    """§6: the route is idempotent under `inventory.opening_stock`, like the command."""
    manager = make_user()
    api = signed_in(manager)
    make_category("BEVERAGES")
    content = csv_bytes(["Green Tea,BEVERAGES,1.20,1,2.00,0"])

    assert post_import(api, content, key="csv-once").status_code == 200
    replay = post_import(api, content, key="csv-once")

    assert replay.status_code == 200
    assert replay.data["replayed"] is True
    assert replay.data["committed"] is False
    assert replay.data["lines"] == []
    assert Product.objects.count() == 1
    assert FifoLayer.objects.count() == 1


# ----------------------------------------------------------------------------------- the preview


def test_dry_run_reports_each_row_verdict_and_names_the_failing_field():
    """§9: one row per line with its verdict; the failing field is named, not just "invalid"."""
    manager = make_user()
    api = signed_in(manager)
    make_category("BEVERAGES")
    content = csv_bytes(
        [
            "Green Tea,BEVERAGES,abc,10,2.00,3",
            "Crisps,BEVERAGES,0.75,4,1.50,0",
            "Mystery,BEVERAGES,1.00,1,abc,0",
        ]
    )

    response = post_import(api, content, dry_run=True)

    assert response.status_code == 200
    assert (response.data["ok_count"], response.data["error_count"]) == (1, 2)
    first, second, third = response.data["rows"]
    assert first["line"] == 1
    assert first["errors"] == [{"field": "cost", "message": "Enter a number."}]
    assert first["new_category"] is None and first["similar_to"] is None
    assert second["line"] == 2 and second["errors"] == []
    assert second["values"] == {
        "name": "Crisps",
        "category": "BEVERAGES",
        "cost": "0.75",
        "qty": "4",
        "price": "1.50",
        "min_stock": "0",
    }
    assert third["errors"] == [{"field": "price", "message": "Enter a number."}]
    assert response.data["new_categories"] == []
    assert Product.objects.count() == 0


def test_an_unknown_category_previews_clean_and_commits_once(tmp_path):
    """§9 CSV categories: the preview names the category, and the commit creates it once."""
    manager = make_user()
    api = signed_in(manager)
    make_category("BEVERAGE")
    content = csv_bytes(
        [
            "Green Tea,BEVERAGES,1.20,10,2.00,3",
            "Apple Juice,BEVERAGES,2.00,4,3.50,0",
            "Crisps,SNACKS,0.75,4,1.50,0",
        ]
    )

    preview = post_import(api, content, dry_run=True)

    assert preview.status_code == 200
    assert (preview.data["ok_count"], preview.data["error_count"]) == (3, 0)
    assert preview.data["new_categories"] == [
        {"name": "BEVERAGES", "similar_to": "BEVERAGE"},
        {"name": "SNACKS"},
    ]
    assert [row["new_category"] for row in preview.data["rows"]] == [
        "BEVERAGES",
        "BEVERAGES",
        "SNACKS",
    ]
    assert preview.data["rows"][0]["similar_to"] == "BEVERAGE"
    assert preview.data["rows"][2]["similar_to"] is None
    assert Category.objects.count() == 1, "a dry run creates nothing"

    committed = post_import(api, content, key="csv-new-category")

    assert committed.status_code == 200
    assert committed.data["line_count"] == 3
    assert committed.data["new_categories"] == preview.data["new_categories"]
    assert set(Category.objects.values_list("name", flat=True)) == {
        "BEVERAGE",
        "BEVERAGES",
        "SNACKS",
    }
    assert CategoryAuditEntry.objects.count() == 2
    assert set(CategoryAuditEntry.objects.values_list("action", "reason", "source")) == {
        ("created", services.CATEGORY_IMPORT_REASON, "opening_stock_import")
    }

    replay = post_import(api, content, key="csv-new-category")

    assert replay.data["replayed"] is True
    assert Category.objects.count() == 3, "the same file replayed creates no second category"
    assert CategoryAuditEntry.objects.count() == 2


def test_a_refused_commit_carries_the_new_categories_its_ready_rows_would_add():
    """§7: the 422 keeps the preview whole — the rows and the categories a clean row adds.

    A refused row adds nothing (it is not imported), so the name only a refused row mentions is
    absent from the list until that row is fixed; the rows that are ready still name theirs.
    """
    manager = make_user()
    api = signed_in(manager)
    content = csv_bytes(["Green Tea,BOTTLED,1.20,10,2.00,3", "Zero Qty,SNACKS,1.00,0,2.00,0"])

    response = post_import(api, content)

    assert response.status_code == 422
    fields = response.data["error"]["fields"]
    assert fields["new_categories"] == [{"name": "BOTTLED"}]
    assert fields["rows"][0]["new_category"] == "BOTTLED"
    assert fields["rows"][1]["new_category"] is None
    assert Category.objects.count() == 0, "a refused file creates no category"
    assert CategoryAuditEntry.objects.count() == 0


def test_a_file_with_one_bad_row_commits_nothing_and_the_refusal_keeps_the_preview():
    """§9 / decision I4: committing a dirty file writes nothing and names the row and field."""
    manager = make_user()
    api = signed_in(manager)
    make_category("BEVERAGES")
    content = csv_bytes(["Green Tea,BEVERAGES,1.20,10,2.00,3", "Zero Qty,BEVERAGES,1.00,0,2.00,0"])

    response = post_import(api, content)

    assert response.status_code == 422
    assert response.data["error"]["code"] == "opening_stock_invalid"
    fields = response.data["error"]["fields"]
    assert (fields["ok_count"], fields["error_count"]) == (1, 1)
    bad = fields["rows"][1]
    assert bad["line"] == 2
    assert bad["errors"] == [{"field": "qty", "message": "Enter a quantity greater than zero."}]
    assert Product.objects.count() == 0
    assert FifoLayer.objects.count() == 0
    assert StockMovement.objects.count() == 0


def test_duplicate_names_are_refused_in_the_preview_not_merged():
    """PRD §5: create-only — a repeat inside the file or against the catalogue is an error."""
    manager = make_user()
    api = signed_in(manager)
    make_category("BEVERAGES")
    snacks = make_category("SNACKS")
    make_product("GREEN TEA", snacks, is_active=False)

    inside = post_import(
        api,
        csv_bytes(["Green  Tea,BEVERAGES,1.20,1,2.00,0", "green tea,BEVERAGES,1.30,1,2.10,0"]),
        dry_run=True,
    )
    assert inside.data["rows"][1]["errors"] == [
        {
            "field": "name",
            "message": "green tea already appears on row 1 in category BEVERAGES.",
        }
    ]

    against_catalogue = post_import(
        api, csv_bytes(["Green Tea,SNACKS,1.20,1,2.00,0"]), dry_run=True
    )
    assert against_catalogue.data["rows"][0]["errors"] == [
        {
            "field": "name",
            "message": "Green Tea already exists in category SNACKS; the import is create-only.",
        }
    ]
    assert Product.objects.count() == 1, "the archived row is untouched"


def test_an_unusable_file_is_a_400_on_the_file_field():
    """PRD §5: the header is the contract; the screen shows the server's sentence on the input."""
    manager = make_user()
    api = signed_in(manager)

    response = post_import(api, csv_bytes(["x,y"], header="name,category,cost"))

    assert response.status_code == 400
    assert response.data["error"]["code"] == "validation_error"
    assert "must have exactly the columns" in response.data["error"]["fields"]["file"]


def test_an_upload_without_a_file_is_refused():
    manager = make_user()
    api = signed_in(manager)

    response = api.post("/api/opening-stock/import?dry_run=1", {}, format="multipart")

    assert response.status_code == 400
    assert response.data["error"]["fields"]["file"] == "Choose a CSV file."


def test_the_template_route_accepts_lf_endings_like_the_command_does():
    """§7: the template is CRLF for Excel, but the parser must not care how it came back."""
    manager = make_user()
    api = signed_in(manager)
    make_category("BEVERAGES")
    content = csv_bytes(["Green Tea,BEVERAGES,1.20,1,2.00,0"], newline="\n")

    preview = post_import(api, content, dry_run=True)
    committed = post_import(api, content)

    assert preview.data["ok_count"] == 1
    assert committed.status_code == 200
    assert Product.objects.count() == 1


# ------------------------------------------------------------------------------ roles and parity


def test_csv_import_and_template_are_manager_admin_only():
    """PRD "Users and permissions": Opening stock is manager/admin, cashier is not."""
    cashier = signed_in(make_user(Role.CASHIER.value))
    make_category("BEVERAGES")
    content = csv_bytes(["Green Tea,BEVERAGES,1.20,1,2.00,0"])

    assert (
        cashier.post(
            "/api/opening-stock/import?dry_run=1", {"file": upload(content)}, format="multipart"
        ).status_code
        == 403
    )
    assert (
        cashier.post(
            "/api/opening-stock/import", {"file": upload(content)}, format="multipart"
        ).status_code
        == 403
    )
    assert cashier.get("/api/opening-stock/template").status_code == 403
    assert Product.objects.count() == 0

    assert (
        signed_in(make_user(Role.ADMIN.value)).get("/api/opening-stock/template").status_code == 200
    )


@pytest.mark.parametrize(
    ("rows", "expected"),
    [
        (["Green Tea,BEVERAGES,abc,1,2.00,0"], (1, "cost")),
        ([",BEVERAGES,1.00,1,2.00,0"], (1, "name")),
        (["Green Tea,BEVERAGES,1.00,0,2.00,0"], (1, "qty")),
        (["Green Tea,BEVERAGES,1.00,1,2.00,"], (1, "min_stock")),
        (["Green Tea,BEVERAGES,1.00,1,,0"], (1, "price")),
        (
            ["Green Tea,BEVERAGES,1.00,1,2.00,0", "Green Tea,BEVERAGES,1.10,1,2.10,0"],
            (2, "name"),
        ),
    ],
)
def test_the_command_and_the_route_report_the_same_row_and_field(tmp_path, rows, expected):
    """The card's parity test: one service, so the terminal and the screen cannot disagree."""
    manager = make_user()
    api = signed_in(manager)
    make_category("BEVERAGES")
    content = csv_bytes(rows)

    line, field, message = first_route_error(api, content)
    refusal = command_refusal(content, tmp_path, manager)

    assert (line, field) == expected
    assert refusal.startswith(f"row {line}: {message}"), refusal
    assert f"(CSV line {line + 1})" in refusal, "the operator gets the spreadsheet's line number"
    assert Product.objects.count() == 0


def test_a_clean_file_imports_the_same_products_through_command_and_route(tmp_path):
    """The parity is not only refusals: the same file writes the same rows either way."""
    manager = make_user()
    api = signed_in(manager)
    make_category("BEVERAGES")
    content = csv_bytes(["Green Tea,BEVERAGES,1.20,10,2.00,3", "Crisps,BEVERAGES,0.75,4,1.50,0"])

    preview = post_import(api, content, dry_run=True)
    output = run_command(content, tmp_path, manager)

    assert preview.data["ok_count"] == 2
    assert "Imported 2 products" in output
    assert set(Product.objects.values_list("name", flat=True)) == {"GREEN TEA", "CRISPS"}
    assert FifoLayer.objects.count() == 2

    # The command's own idempotency covers the replay the route would answer next.
    second = run_command(content, tmp_path, manager)
    assert "already imported" in second
    assert Product.objects.count() == 2

    replay = post_import(api, content, dry_run=True)
    assert replay.data["error_count"] == 2, (
        "after the import the same names exist in the catalogue, so a re-preview refuses them"
    )
