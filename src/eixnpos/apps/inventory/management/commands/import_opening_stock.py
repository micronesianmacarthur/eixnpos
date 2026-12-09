"""Import opening stock from a CSV: the create-only migration path of spec §6 (PRD §5).

Every data row becomes one **new stocked product** plus its `OPENING_STOCK` FIFO layer and
movement, all in one transaction: a bad row leaves no product, no layer and no movement behind
(decision I4). The columns are PRD §5's six — ``name,category,cost,qty,price,min_stock`` — and a
file missing one, carrying an unknown one, or naming a category that does not exist is refused
before anything is written. Names are create-only: a duplicate inside the file or against the
catalogue (archived rows included) is an error, never a merge.

The run is idempotent under `inventory.opening_stock`. Without `--idempotency-key` the key is the
file's SHA-256, so re-running the same file replays the first run instead of duplicating it; the
key may be given explicitly when the operator wants a different one.

Usage::

    manage.py import_opening_stock --csv opening-stock.csv --operator manager

`--operator` is required because every movement carries the account that caused it
(`StockMovement.operator` is NOT NULL, §1); the account is credited with all of this file's rows.
"""

from __future__ import annotations

import csv
import hashlib
import io
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from rest_framework.exceptions import ValidationError

from eixnpos.apps.inventory import errors, services
from eixnpos.apps.inventory.models import Product
from eixnpos.core import idempotency


def read_rows(path: Path) -> tuple[list[dict[str, str]], str]:
    """Parse the file into stripped column mappings and its SHA-256.

    The digest covers the bytes as written, so the default idempotency key is the file's identity
    rather than the moment it ran. A completely blank line is skipped; a short or long row is
    refused with its physical line number, because silently shifting columns would create the
    wrong products.
    """
    try:
        content = path.read_bytes()
    except OSError as exc:
        raise CommandError(f"cannot read {path}: {exc}") from exc
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise CommandError(f"{path} is not UTF-8 text: {exc}") from exc

    reader = csv.DictReader(io.StringIO(text))
    fieldnames = list(reader.fieldnames or [])
    expected = list(services.OPENING_STOCK_COLUMNS)
    if len(fieldnames) != len(expected) or set(fieldnames) != set(expected):
        raise CommandError(
            f"{path} must have exactly the columns {','.join(expected)}; found "
            f"{','.join(fieldnames) or 'no header'}"
        )

    rows: list[dict[str, str]] = []
    for raw in reader:
        extra = raw.pop(None, None)
        if extra and any(cell.strip() for cell in extra if cell):
            raise CommandError(
                f"line {reader.line_num}: expected {len(expected)} columns, found more"
            )
        row = {name: (raw.get(name) or "").strip() for name in expected}
        if not any(row.values()):
            continue
        rows.append(row)

    if not rows:
        raise CommandError(f"{path} has no data rows")
    return rows, hashlib.sha256(content).hexdigest()


class Command(BaseCommand):
    help = "Create products and their opening-stock layers from a CSV (spec §6, PRD §5)."

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "--csv",
            dest="csv_path",
            type=Path,
            required=True,
            help="The CSV file with name,category,cost,qty,price,min_stock.",
        )
        parser.add_argument(
            "--operator",
            required=True,
            help="Username credited with every movement this file writes.",
        )
        parser.add_argument(
            "--idempotency-key",
            default=None,
            help="Defaults to a key derived from the file's SHA-256.",
        )

    def handle(self, *args: object, **options: object) -> None:
        path: Path = options["csv_path"]
        if not path.is_file():
            raise CommandError(f"{path} is not a file")

        actor = self._operator(str(options["operator"]))
        rows, digest = read_rows(path)
        key = options["idempotency_key"] or f"opening-stock-{digest}"
        proof = idempotency.fingerprint(actor=actor, payload={"sha256": digest})

        try:
            with idempotency.guard(
                services.OPENING_STOCK_SCOPE, str(key), fingerprint=proof
            ) as claim:
                if claim.replayed:
                    first = claim.result(Product)
                    self.stdout.write(
                        f"This file was already imported (first product {first.sku}); "
                        "nothing was changed."
                    )
                    return
                products = services.import_opening_stock_rows(actor, rows)
                claim.complete(products[0])
        except errors.OpeningStockImportError as exc:
            raise CommandError(f"{exc} (CSV line {exc.row + 1})") from None
        except ValidationError as exc:
            raise CommandError(f"{path} was rejected: {exc.detail}") from None

        self.stdout.write(
            self.style.SUCCESS(
                f"Imported {len(products)} products and wrote {len(products)} "
                f"opening-stock layers: {', '.join(product.sku for product in products)}"
            )
        )

    def _operator(self, username: str):
        """The account the movements are attributed to; a missing username is a refusal."""
        user_model = get_user_model()
        actor = user_model.objects.filter(username__iexact=username.strip()).first()
        if actor is None:
            raise CommandError(f"no account has the username {username!r}")
        return actor
