"""The Suppliers domain's stable refusals (docs/spec/suppliers.md §2, §4; PRD §1.5, §1.4, §7).

Every error raised here travels through `eixnpos.core.errors.exception_handler`, so an endpoint
answers the one API envelope (docs/spec/README.md §6)::

    {"error": {"code": "…", "message": "…", "fields": {…}?}}

Input rules — a missing name, a bad email, a missing reason — are DRF `ValidationError`s from
`suppliers.validation` and answer ``400``. The builders here are state rules: a duplicate name
and a stale optimistic-locking token answer ``409`` (state moved underneath the caller), and
archive/restore of a supplier already in the requested state answers ``422``.
"""

from __future__ import annotations

from rest_framework import status

from eixnpos.core.errors import BusinessRule

# Codes are API surface: snake_case, stable, never reused for a different rule.
SUPPLIER_EXISTS = "supplier_exists"
VERSION_CONFLICT = "version_conflict"
SUPPLIER_ALREADY_ARCHIVED = "supplier_already_archived"
SUPPLIER_NOT_ARCHIVED = "supplier_not_archived"
SUPPLIER_INACTIVE = "supplier_inactive"


def supplier_exists(pk: int, name: str) -> BusinessRule:
    """409: the normalised name belongs to another supplier (PRD §1.5, spec §2).

    ``existing`` is in ``error.fields`` because the client's **Use this supplier** action needs
    the id, not only the message: the quick-create modal closes and selects it. ``fields`` is
    otherwise reserved for validation errors (README §6), so this is the one state rule that
    carries a payload, and it carries exactly what the PRD names.
    """
    return BusinessRule(
        SUPPLIER_EXISTS,
        "A supplier with this name already exists.",
        fields={"existing": {"id": pk, "name": name}},
        status_code=status.HTTP_409_CONFLICT,
    )


def version_conflict() -> BusinessRule:
    """409: the edit form was opened before another save changed the same supplier (PRD §7)."""
    return BusinessRule(
        VERSION_CONFLICT,
        "This supplier was updated by someone else — reload and retry.",
        status_code=status.HTTP_409_CONFLICT,
    )


def already_archived() -> BusinessRule:
    """422: archiving an archived supplier is rejected, not a silent no-op (PRD §1.4, §6)."""
    return BusinessRule(
        SUPPLIER_ALREADY_ARCHIVED,
        "This supplier is already archived.",
    )


def not_archived() -> BusinessRule:
    """422: restoring an active supplier is rejected, not a silent no-op (PRD §1.4, §6)."""
    return BusinessRule(
        SUPPLIER_NOT_ARCHIVED,
        "This supplier is not archived.",
    )


def supplier_inactive(name: str) -> BusinessRule:
    """422: an archived supplier cannot be the source of new goods (spec §9, PRD §1.4).

    The supplier stays resolvable on every receiving record that already names it; what it may
    not do is take a *new* receiving record. The code is inventory's cue to re-open the picker
    on an active supplier, so it is stable surface like every other refusal here.
    """
    return BusinessRule(
        SUPPLIER_INACTIVE,
        f"{name} is archived; choose an active supplier.",
    )
