"""Import opening stock from a CSV: the same parser the Opening Stock screen calls (PRD §5, §6).

Every data row becomes one **new stocked product** plus its `OPENING_STOCK` FIFO layer and
movement, all in one transaction: a bad row leaves no product, no layer and no movement behind
(decision I4). The parse, the column list and the validation live in
`inventory.services.opening_stock_import` — this command is the terminal's way in, not a second
copy of the rules. The columns are PRD §5's six — ``name,category,cost,qty,price,min_stock`` —
and a file missing one or carrying an unknown one is refused before anything is written. A
category the file names and the catalogue does not have is **created**, once per name, inside the
same transaction and audited against the operator and the file (PRD §5); an **archived** category
is refused, because its name is taken and restoring it is an Inventory decision. Names are
create-only: a duplicate inside the file or against the catalogue (archived rows included) is an
error, never a merge.

The run is idempotent under `inventory.opening_stock`. Without `--idempotency-key` the key is the
file's SHA-256, so re-running the same file replays the first run instead of duplicating it; the
key may be given explicitly when the operator wants a different one.

Usage::

    manage.py import_opening_stock --csv opening-stock.csv --operator manager

`--operator` is required because every movement carries the account that caused it
(`StockMovement.operator` is NOT NULL, §1); the account is credited with all of this file's rows.
"""

from __future__ import annotations

from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from rest_framework.exceptions import ValidationError

from eixnpos.apps.inventory import errors, services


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
        try:
            content = path.read_bytes()
        except OSError as exc:
            raise CommandError(f"cannot read {path}: {exc}") from exc

        try:
            result = services.opening_stock_import(
                actor,
                content,
                idempotency_key=_optional_key(options["idempotency_key"]),
            )
        except errors.OpeningStockCsvError as exc:
            raise CommandError(f"{path}: {exc}") from None
        except errors.OpeningStockInvalid as exc:
            line, _field, message = exc.first_refusal()
            raise CommandError(f"row {line}: {message} (CSV line {line + 1})") from None
        except errors.OpeningStockImportError as exc:
            raise CommandError(f"{exc} (CSV line {exc.row + 1})") from None
        except ValidationError as exc:
            raise CommandError(f"{path} was rejected: {exc.detail}") from None

        if result.replayed:
            self.stdout.write(f"This file was already imported ({path!s}); nothing was changed.")
            return

        created = result.new_categories
        if created:
            count = len(created)
            self.stdout.write(
                f"Created {count} {'category' if count == 1 else 'categories'}: "
                f"{', '.join(category.name for category in created)}"
            )
        self.stdout.write(
            self.style.SUCCESS(
                f"Imported {len(result.lines)} products and wrote {len(result.lines)} "
                f"opening-stock layers: {', '.join(line.sku for line in result.lines)}"
            )
        )

    def _operator(self, username: str):
        """The account the movements are attributed to; a missing username is a refusal."""
        user_model = get_user_model()
        actor = user_model.objects.filter(username__iexact=username.strip()).first()
        if actor is None:
            raise CommandError(f"no account has the username {username!r}")
        return actor


def _optional_key(raw: object) -> str | None:
    """`--idempotency-key` as Django parsed it: a string, or nothing for the digest default."""
    if raw is None:
        return None
    key = str(raw).strip()
    return key or None
