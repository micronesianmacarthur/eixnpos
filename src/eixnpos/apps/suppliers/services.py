"""The Suppliers services: every rule about a supplier lives here (spec §2, §4, §5, PRD §1-§7).

Views check the caller's role and shape a response; they never decide what a valid name is, when
a version is stale, whether a supplier may be archived, or what a duplicate means. That split is
what lets a script or a test receive the same refusal as the screen (AGENTS.md §2, spec/README §2).

The module imports its own models, the shared kernel and nothing else at import time. Inventory
imports this app for the `Product.supplier` FK, and until its `services` module is built every
read that belongs to it — a product count, receiving history — is a **function-local** import of
`eixnpos.apps.inventory.services`; the spec's circular-import note (§5) and §8 rows "Circular
import" and "Coupling" are what that shape keeps true. Until that module lands those reads answer
`0`, `None` and `[]` with a comment naming the owner, never a fake aggregate over a table this
app does not own.

Uniqueness is decided on `name_normalised` (models.py). `create` and `update` re-check it inside
the transaction for the friendly 409; the unique index remains the backstop for a simultaneous
submit, and an `IntegrityError` from that race is translated into the same refusal.

`options()` is cached for 30 s (decision P4) and invalidated by create, archive, restore and a
rename — the writes that can change what a selector should offer.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass, is_dataclass
from datetime import datetime
from typing import Any, cast

from django.core.cache import cache
from django.db import IntegrityError, transaction
from rest_framework.exceptions import ValidationError

from eixnpos.core import idempotency

from . import errors, validation
from .models import Supplier, SupplierAuditEntry, normalise

#: Idempotency scope, `<app>.<operation>` (spec/README §6). Both create routes share it: they
#: write the same record through the same rule, so a replayed key returns one supplier.
CREATE_SCOPE = "suppliers.create"

#: The selector cache (decision P4). 30 s is short enough that a stale picker is harmless.
OPTIONS_CACHE_KEY = "suppliers.options"
OPTIONS_CACHE_SECONDS = 30

#: The fields a create or edit may write. Status is lifecycle, not an editable field.
_EDITABLE_FIELDS = ("name", "contact_person", "phone", "email", "address", "notes")


@dataclass(frozen=True, slots=True)
class SupplierDTO:
    """A supplier as other apps read it (spec §3): identity and status, never a model import.

    Inventory holds the FK column and may read `display_names()` or `get()`; it must not reach
    into `suppliers.models`. Timestamps are UTC instants — serializers decide presentation.
    """

    id: int
    name: str
    contact_person: str | None
    phone: str | None
    email: str | None
    address: str | None
    notes: str | None
    is_active: bool
    version: int
    created_at: datetime
    updated_at: datetime

    @property
    def display_name(self) -> str:
        """The name as a reference renders it: ``NAME`` or ``NAME (archived)`` (PRD §1.4)."""
        return _display(self.name, self.is_active)


@dataclass(frozen=True, slots=True)
class ArchiveResult:
    """An archive's outcome: the archived row and the count the warning asked for (spec §4)."""

    supplier: Supplier
    active_product_count: int


# --------------------------------------------------------------------------------------- reads


def display_name(supplier: Supplier | SupplierDTO) -> str:
    """The one rendering of a supplier's name: ``NAME`` or ``NAME (archived)`` (PRD §1.4).

    A reference to an archived supplier stays resolvable and must say so; the rule lives here so
    the list, the detail and any caller agree, rather than each serializer re-deriving it.
    """
    return _display(supplier.name, supplier.is_active)


def get(pk: int) -> SupplierDTO:
    """One supplier as a DTO for a caller that must not import this app's models (spec §3).

    Raises `Supplier.DoesNotExist`, the model's own lookup miss; a view turns that into the
    API's 404 (spec/README §6) and no HTTP status leaks into the service (AGENTS.md §2).
    """
    return _dto(Supplier.objects.get(pk=pk))


def display_names(ids: list[int] | tuple[int, ...] | set[int]) -> dict[int, str]:
    """`{id: "NAME"}`, with ``(archived)`` appended for inactive rows (spec §3, PRD §2.3).

    Archived suppliers stay resolvable — a posted receiving record keeps pointing at one — so
    this deliberately has no `is_active` filter. Unknown ids are simply absent from the map.
    """
    rows = Supplier.objects.filter(pk__in=ids)
    return {row.pk: _display(row.name, row.is_active) for row in rows}


def assert_active(supplier: Supplier | SupplierDTO | int) -> SupplierDTO:
    """The supplier DTO, or `422 supplier_inactive` when it is archived (spec §4 step 1).

    Inventory calls this as the first step of receiving (docs/spec/README.md §2.1's
    `inventory -> suppliers: assert_active` edge). An archived supplier is refused because new
    goods cannot arrive from a retired vendor; every old receiving record that names it still
    resolves. A missing id is the model's own `DoesNotExist`, the same lookup miss `get()`
    raises, so the caller answers one 404 rather than inventing a second shape.
    """
    dto = supplier if isinstance(supplier, SupplierDTO) else get(_pk(supplier))
    if not dto.is_active:
        raise errors.supplier_inactive(dto.name)
    return dto


def lookup(name: Any) -> SupplierDTO | None:
    """The supplier whose normalised name matches exactly, active or archived (PRD §1.5).

    The live check is exact on the normalised string — no fuzzy matching in v1 — and an archived
    supplier still reserves its name, so it answers here and the form can offer **Use this**.
    """
    key = normalise("" if name is None else str(name))
    if not key:
        return None
    row = Supplier.objects.filter(name_normalised=key).first()
    return None if row is None else _dto(row)


def options() -> list[tuple[int, str]]:
    """Active suppliers for selectors, as `(id, name)`, cached for 30 s (spec §6, decision P4).

    The receive selector is read on every line, so the one query is cached; create, archive,
    restore and a rename delete the entry, which is the only way the set can change. Archived
    suppliers are never offered (PRD §1.4, §3.1, §8 "Archived selection").
    """
    return cast(
        list[tuple[int, str]],
        cache.get_or_set(
            OPTIONS_CACHE_KEY,
            _active_options,
            timeout=OPTIONS_CACHE_SECONDS,
        ),
    )


def active_product_count(supplier: Supplier | SupplierDTO | int) -> int:
    """Active products defaulting to this supplier (spec §4, PRD §1.4).

    Inventory owns products and its `services` module is not built yet, so the honest answer is
    zero while that module is absent. The import is inside the function on purpose: inventory
    imports this app for the `Product.supplier` FK, and a module-level import would be the cycle
    spec §5 warns about. When inventory's services land, `active_product_count_for_supplier` is
    the owner's query and this function only relays it.
    """
    pk = _pk(supplier)
    try:
        from eixnpos.apps.inventory.services import active_product_count_for_supplier
    except ModuleNotFoundError as exc:
        if not _inventory_absent(exc):
            raise
        return 0
    return int(active_product_count_for_supplier(pk))


def last_receiving_at(supplier: Supplier | SupplierDTO | int) -> datetime | None:
    """The most recent receiving record's date, or `None` while inventory is absent (spec §5).

    Inventory owns receiving history; this reads the one row its DTO service returns, so the
    detail and list cards can render "Never" without joining another app's table.
    """
    rows = recent_receivings(supplier, limit=1)
    if not rows:
        return None
    return rows[0].get("at")


def recent_receivings(
    supplier: Supplier | SupplierDTO | int, limit: int = 10
) -> list[dict[str, Any]]:
    """The last ``limit`` receiving records for a supplier, from inventory (spec §5).

    Empty while inventory's services module is absent. Each row is relayed as a mapping:
    inventory's service owns the shape and this app must not re-implement its query
    (spec §2.1 coupling rules).
    """
    pk = _pk(supplier)
    inventory = _inventory_services()
    if inventory is None:
        return []
    # The receiving read itself lands with inventory's receiving card (§4). Until then the
    # module exists without it, and "no history yet" is the honest answer — the same answer this
    # function gave while the whole module was absent.
    history = getattr(inventory, "receiving_history_for_supplier", None)
    if history is None:
        return []
    rows = history(pk, limit)
    return [_as_mapping(row) for row in rows]


def default_products(supplier: Supplier | SupplierDTO | int) -> list[dict[str, Any]]:
    """The active products whose default supplier this is — the detail's Products card (§5).

    PRD §4.2's second card lists those products beside the count, each linking to the Inventory
    product screen, so the detail reads them with the identity in one `GET /api/suppliers/{id}`.
    Inventory owns the rows; this relays its DTOs the same way `recent_receivings` relays the
    delivery history, and answers `[]` while that service is absent (spec §5).
    """
    pk = _pk(supplier)
    inventory = _inventory_services()
    if inventory is None:
        return []
    rows = getattr(inventory, "products_for_supplier", None)
    if rows is None:
        return []
    return [_as_mapping(row) for row in rows(pk)]


# ------------------------------------------------------------------------------------- writing


def create(
    actor: Any,
    data: Mapping[str, Any],
    source: str | None = None,
    *,
    idempotency_key: str | None = None,
) -> Supplier:
    """Create an active supplier, audit it and return it (spec §2, PRD §1.2, §1.5).

    The name is required and 2-150 characters after trimming; every other field is optional.
    The normalised-name check runs inside the create transaction, so the friendly 409 names the
    row the unique index would have collided with. ``source`` records a quick-create as a
    `created` audit row whose source says `receiving` or `product` (PRD §5).

    An `Idempotency-Key` makes the submission run once under `suppliers.create` (PRD §7,
    spec/README §6); a replay returns the supplier the first submission created.
    """
    _assert_fields(data)
    source = validation.clean_source(source)
    if idempotency_key is None:
        return _create(actor, data, source)

    proof = idempotency.fingerprint(actor=actor, payload={**dict(data), "source": source})
    with idempotency.guard(CREATE_SCOPE, idempotency_key, fingerprint=proof) as claim:
        if claim.replayed:
            return cast(Supplier, claim.result(Supplier))
        supplier = _create(actor, data, source)
        claim.complete(supplier)
    return supplier


def update(
    actor: Any,
    supplier: Supplier | SupplierDTO,
    data: Mapping[str, Any],
    expected_version: int,
) -> Supplier:
    """Edit every field except status, one audit row per change, under optimistic locking.

    The row is locked and `expected_version` is compared with the stored version (PRD §1.3); a
    stale form is `409 version_conflict` rather than a silent overwrite (PRD §7). Only fields
    present in ``data`` are considered, and only changed ones are written and audited — a rename
    is just a `name` row with old and new values (PRD §5). A rename re-checks the normalised key,
    since the unique index is global and a rename can collide exactly as a create can. An
    optional ``reason`` is copied onto every changed field's audit row (PRD §5).
    """
    version = _expected_version(expected_version)
    _assert_fields(data, allow_reason=True)
    reason = validation.clean_edit_reason(data.get("reason"))
    values = _clean_identity(data, partial=True)
    pk = _pk(supplier)

    with transaction.atomic():
        locked = Supplier.objects.select_for_update().get(pk=pk)
        if locked.version != version:
            raise errors.version_conflict()

        changes: dict[str, tuple[Any, Any]] = {}
        for field, new in values.items():
            if field == "name":
                new_name = new.upper()
                if new_name == locked.name:
                    continue
                other = (
                    Supplier.objects.filter(name_normalised=normalise(new_name))
                    .exclude(pk=locked.pk)
                    .first()
                )
                if other is not None:
                    raise errors.supplier_exists(other.pk, other.name)
                changes["name"] = (locked.name, new_name)
                locked.name = new_name
            else:
                old = getattr(locked, field)
                if new != old:
                    changes[field] = (old, new)
                    setattr(locked, field, new)

        if not changes:
            return locked

        locked.version += 1
        try:
            with transaction.atomic():
                locked.save(update_fields=[*changes, "version"])
        except IntegrityError:
            # Two renames to the same new name raced past the check; the index is the arbiter.
            clash = Supplier.objects.select_for_update().get(name_normalised=normalise(locked.name))
            raise errors.supplier_exists(clash.pk, clash.name) from None
        SupplierAuditEntry.record(actor, "updated", locked, changes, reason=reason)

    if "name" in changes:
        _invalidate_options()
    return locked


def archive(actor: Any, supplier: Supplier | SupplierDTO, reason: str | None) -> ArchiveResult:
    """Archive a supplier, never delete it, and report the count the warning needs (spec §4).

    A reason is required and stored on the audit row (PRD §1.4, §5). Archiving is allowed while
    active products default to the supplier; they keep the reference and render it as
    ``NAME (archived)``. `select_for_update` serialises this with a concurrent restore/rename,
    and archiving an already-archived supplier is the PRD's rejection, not a no-op.
    """
    reason = validation.clean_reason(reason, action="archive")
    pk = _pk(supplier)

    with transaction.atomic():
        locked = Supplier.objects.select_for_update().get(pk=pk)
        if not locked.is_active:
            raise errors.already_archived()
        count = active_product_count(locked)
        locked.is_active = False
        locked.version += 1
        locked.save(update_fields=["is_active", "version"])
        SupplierAuditEntry.record(
            actor,
            "archived",
            locked,
            {"active_product_count": (None, count)},
            reason=reason,
        )

    _invalidate_options()
    return ArchiveResult(supplier=locked, active_product_count=count)


def restore(actor: Any, supplier: Supplier | SupplierDTO, reason: str | None) -> Supplier:
    """Reactivate an archived supplier with its details unchanged, with a reason (spec §4).

    Restoring an active supplier is the PRD's rejection (PRD §1.4, §6). The normalised name is
    re-checked anyway: uniqueness is global, so no other row can hold it, but the check makes
    that a stated invariant rather than an assumption (spec §4).
    """
    reason = validation.clean_reason(reason, action="restore")
    pk = _pk(supplier)

    with transaction.atomic():
        locked = Supplier.objects.select_for_update().get(pk=pk)
        if locked.is_active:
            raise errors.not_archived()
        other = (
            Supplier.objects.filter(name_normalised=locked.name_normalised)
            .exclude(pk=locked.pk)
            .first()
        )
        if other is not None:
            raise errors.supplier_exists(other.pk, other.name)
        locked.is_active = True
        locked.version += 1
        locked.save(update_fields=["is_active", "version"])
        SupplierAuditEntry.record(actor, "restored", locked, reason=reason)

    _invalidate_options()
    return locked


# ------------------------------------------------------------------------------------ internals


def _create(actor: Any, data: Mapping[str, Any], source: str | None) -> Supplier:
    """The write itself, inside the transaction the unique-index race is settled in."""
    values = _clean_identity(data, partial=False)
    key = normalise(values["name"])

    with transaction.atomic():
        existing = Supplier.objects.filter(name_normalised=key).first()
        if existing is not None:
            raise errors.supplier_exists(existing.pk, existing.name)

        supplier = Supplier(**values)
        try:
            # A savepoint: a lost race leaves the outer transaction usable for the lookup that
            # names the winner. The friendly check above is not enough on its own.
            with transaction.atomic():
                supplier.save()
        except IntegrityError:
            clash = Supplier.objects.select_for_update().get(name_normalised=key)
            raise errors.supplier_exists(clash.pk, clash.name) from None

        SupplierAuditEntry.record(actor, "created", supplier, source=source)

    # Both create routes — the full form and the quick create — come through here, and a cached
    # list from before the write would hide the new supplier for up to 30 s (decision P4).
    _invalidate_options()
    return supplier


def _clean_identity(data: Mapping[str, Any], *, partial: bool) -> dict[str, Any]:
    """Clean the editable fields, all of them for a create and only submitted ones for an edit."""
    values: dict[str, Any] = {}
    if not partial or "name" in data:
        values["name"] = validation.clean_name(data.get("name"))
    for field in validation.TEXT_MAX:
        if not partial or field in data:
            values[field] = validation.clean_optional_text(field, data.get(field))
    if not partial or "email" in data:
        values["email"] = validation.clean_email(data.get("email"))
    return values


def _assert_fields(data: Mapping[str, Any], *, allow_reason: bool = False) -> None:
    """Refuse a key the service does not write, instead of dropping it silently.

    Status is the one key with its own wording: it is lifecycle, changed only through archive and
    restore (PRD §1.3, §1.4). An edit may also carry an optional `reason` for its audit rows
    (PRD §5); create may not, because a create has no reason to give.
    """
    if not isinstance(data, Mapping):
        raise TypeError("data must be a mapping of field names to values")
    allowed = set(_EDITABLE_FIELDS)
    if allow_reason:
        allowed.add("reason")
    unknown = sorted(set(data) - allowed)
    if not unknown:
        return
    field = unknown[0]
    if field == "is_active":
        raise ValidationError(
            {"is_active": ["Status cannot be edited directly; archive or restore the supplier."]}
        )
    raise ValidationError({field: ["This field cannot be edited."]})


def _expected_version(value: Any) -> int:
    """The optimistic-locking token the form loaded; a missing or non-integer one is a 400."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError({"version": ["The version must be a whole number."]})
    return value


def _active_options() -> list[tuple[int, str]]:
    rows = Supplier.objects.filter(is_active=True).order_by("name", "pk")
    return [(row.pk, row.name) for row in rows]


def _invalidate_options() -> None:
    """Drop the 30 s selector cache after create, archive, restore or rename (decision P4)."""
    cache.delete(OPTIONS_CACHE_KEY)


def _dto(supplier: Supplier) -> SupplierDTO:
    return SupplierDTO(
        id=supplier.pk,
        name=supplier.name,
        contact_person=supplier.contact_person,
        phone=supplier.phone,
        email=supplier.email,
        address=supplier.address,
        notes=supplier.notes,
        is_active=supplier.is_active,
        version=supplier.version,
        created_at=supplier.created_at,
        updated_at=supplier.updated_at,
    )


def _display(name: str, is_active: bool) -> str:
    return name if is_active else f"{name} (archived)"


def _pk(supplier: Supplier | SupplierDTO | int) -> int:
    return supplier if isinstance(supplier, int) else getattr(supplier, "pk", supplier.id)


def _inventory_services():
    """Inventory's `services` module, or `None` while that app is not installed (spec §5).

    A function-local import on purpose: inventory imports this app for the `Product.supplier`
    FK, so a module-level import here would be the cycle spec §5 warns about. `importlib` rather
    than a from-import because the package can exist before its `services` module does, and a
    plain `ImportError` would read as a broken install (see `_inventory_absent`).
    """
    try:
        import importlib

        return importlib.import_module("eixnpos.apps.inventory.services")
    except ModuleNotFoundError as exc:
        if not _inventory_absent(exc):
            raise
        return None


def _inventory_absent(exc: ModuleNotFoundError) -> bool:
    """True only when it is inventory itself that is missing, not a module inventory imports.

    A `ModuleNotFoundError` for a dependency *inside* an existing inventory service is a real
    fault and must propagate; swallowing it would turn a broken install into a silent zero.
    """
    name = exc.name or ""
    return name == "eixnpos.apps.inventory" or name.startswith("eixnpos.apps.inventory.")


def _as_mapping(row: Any) -> dict[str, Any]:
    """Relay one inventory history row as a mapping, whichever DTO shape it uses."""
    if isinstance(row, Mapping):
        return dict(row)
    if is_dataclass(row) and not isinstance(row, type):
        return asdict(row)
    return dict(vars(row))


__all__ = [
    "ArchiveResult",
    "SupplierDTO",
    "active_product_count",
    "archive",
    "assert_active",
    "create",
    "default_products",
    "display_names",
    "get",
    "last_receiving_at",
    "lookup",
    "options",
    "recent_receivings",
    "restore",
    "update",
]
