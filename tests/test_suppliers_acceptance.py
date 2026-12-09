"""The spec §8 acceptance rows the §2/§4/§6 files do not already prove, mapped row by row.

Rows already owned elsewhere (verified against tests/test_suppliers_services.py,
test_suppliers_api.py and test_suppliers_coupling.py, not assumed):

- Name uniqueness — `test_create_refuses_a_normalised_duplicate_with_the_existing_id` (services)
  and `test_a_normalised_duplicate_post_is_409_with_the_existing_id` (API) prove the whitespace
  and case variants collide on the normalised key and answer 409 with the existing id. This file
  adds the half no single-connection test can prove: a concurrent double create leaves exactly
  one row, and when both threads pass the in-transaction check it is the unique index that wins.
- Quick-create — `test_quick_create_returns_201_and_records_the_source` and
  `test_quick_create_of_an_existing_name_is_409_and_creates_nothing` prove 201 from a name alone
  and `supplier_exists` with the existing id and no second row.
- Archive with products — `test_archive_returns_the_affected_count_and_writes_the_reason` and
  `test_archive_deactivates_audits_the_reason_and_returns_the_count`; the archived supplier still
  resolves by id via `test_get_returns_a_dto_with_the_archived_display_name`.
- Authority — `test_a_cashier_reads_the_list_and_a_detail_but_writes_nothing` covers every write
  403 for a cashier including the audit route, and
  `test_manager_and_admin_can_do_everything` the 200 side.
- Circular import / Coupling — tests/test_suppliers_coupling.py, subprocess and AST.

Deferrals, with their owning app (a criterion with no test here is a test owned elsewhere):

- the quick-create modal's "calling form survives" half — the frontend (spec §8 Quick-create,
  PRD AC 6-8);
- the active-product count on the archive warning and the receiving-side rejection of an
  archived supplier — inventory (spec §8 Archive with products / Archived selection, PRD AC 4-5);
- the products list and recent receiving records on detail — inventory (PRD AC 13);
- a rename changing what receiving records display without changing what they point at —
  inventory, which owns those records (spec §8 Rename, PRD AC 3).

What this file itself proves: the concurrency row, the archived-selection rename/restore cycle,
and that a rename's only write is the audit trail.
"""

from __future__ import annotations

import threading
from itertools import count

import pytest
from django.db import IntegrityError, connection

from eixnpos.apps.suppliers import errors, services
from eixnpos.apps.suppliers.models import Supplier, SupplierAuditEntry
from eixnpos.core.errors import BusinessRule

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)

USER_SEQUENCE = count(1)


def make_actor(role: str = "MANAGER"):
    from django.contrib.auth import get_user_model
    from django.contrib.auth.hashers import make_password

    number = next(USER_SEQUENCE)
    return get_user_model().objects.create(
        username=f"suppliers-acc{number}",
        display_name=f"SUPPLIERS ACC {number}",
        role=role,
        password=make_password("x"),
    )


def run_concurrently(*functions):
    """Each callable on its own connection behind one barrier; results and errors collected."""
    barrier = threading.Barrier(len(functions))
    results: list = [None] * len(functions)
    failures: list = [None] * len(functions)

    def run(index: int, function):
        try:
            barrier.wait(timeout=30)
            results[index] = function()
        except BaseException as exc:  # keep the thread alive; assert on the main thread
            failures[index] = exc
        finally:
            connection.close()

    threads = [threading.Thread(target=run, args=(i, fn)) for i, fn in enumerate(functions)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    return results, failures


# ------------------------------------------------------------------------------- Name uniqueness


def test_a_concurrent_double_create_leaves_exactly_one_row():
    """§8 Name uniqueness / PRD AC 2 & 14: two simultaneous creates cannot both succeed.

    When both threads pass the in-transaction check, the unique index rejects the second
    commit — the index, not the check, is what wins — so the loser surfaces as either the
    service's `supplier_exists` or the raw IntegrityError, and the table holds one row.
    """
    actor = make_actor()

    results, failures = run_concurrently(
        lambda: services.create(actor, {"name": "ACME"}, idempotency_key="race-0"),
        lambda: services.create(actor, {"name": "acme"}, idempotency_key="race-1"),
    )

    winners = [r for r in results if r is not None]
    losers = [f for f in failures if f is not None]
    assert len(winners) == 1, (results, failures)
    assert len(losers) == 1, (results, failures)
    assert isinstance(losers[0], (BusinessRule, IntegrityError))
    if isinstance(losers[0], BusinessRule):
        assert losers[0].code == errors.SUPPLIER_EXISTS

    assert Supplier.objects.count() == 1
    assert Supplier.objects.get().name == "ACME"
    assert SupplierAuditEntry.objects.filter(action="created").count() == 1


# --------------------------------------------------------------------------- Archived selection


def test_the_options_rename_restore_cycle_brings_an_archived_supplier_back():
    """§8 Archived selection: /options drops an archived supplier; the cycle returns it.

    The §6 API file proves archive drops the row; here the full cycle is the invariant —
    an archived supplier renamed while archived reappears in /options under its new name
    once restored, so a manager can always select it again.
    """
    from django.core.cache import cache
    from rest_framework.test import APIClient

    from eixnpos.apps.users.models import Role

    manager = make_actor(Role.MANAGER.value)
    beta = services.create(manager, {"name": "BETA"})
    client = APIClient()
    client.force_login(manager)
    cache.clear()  # the options cache is process-wide; no other test's rows may leak in

    def options():
        response = client.get("/api/suppliers/options")
        assert response.status_code == 200, response.content
        return {row["name"] for row in response.json()}

    services.archive(manager, beta, "Paused")
    assert options() == set()  # dropped while archived

    renamed = client.patch(
        f"/api/suppliers/{beta.pk}",
        {"name": "BETA LOGISTICS", "version": beta.version + 1},
        format="json",
    )
    assert renamed.status_code == 200, renamed.content
    assert options() == set()  # a rename does not resurrect it

    restored = client.post(
        f"/api/suppliers/{beta.pk}/restore", {"reason": "Trading again"}, format="json"
    )
    assert restored.status_code == 200, restored.content
    assert options() == {"BETA LOGISTICS"}


# -------------------------------------------------------------------------------------- Rename


def test_a_rename_writes_the_audit_trail_and_nothing_else():
    """§8 Rename: one audit row with old and new, and that audit trail is the only write.

    No receiving records exist yet — they are inventory's, and the §8 deferral above names
    where their display behaviour is proven — so "the audit trail is the only write" is
    provable here in full: the supplier row changes only its name and version, and the
    only other table touched is SupplierAuditEntry, by exactly one row.
    """
    actor = make_actor()
    supplier = services.create(actor, {"name": "ACME", "phone": "111", "email": "a@x.io"})
    audits_before = SupplierAuditEntry.objects.count()
    supplier.refresh_from_db()

    renamed = services.update(
        actor, supplier, {"name": "acme holdings", "reason": "Company renamed"}, supplier.version
    )

    renamed.refresh_from_db()
    # The supplier row: name and version and nothing else.
    assert renamed.name == "ACME HOLDINGS"
    assert renamed.version == supplier.version + 1
    assert renamed.phone == "111"
    assert renamed.email == "a@x.io"
    assert renamed.is_active is True
    assert Supplier.objects.count() == 1

    # The audit trail: one row, old and new, the reason copied on.
    rows = SupplierAuditEntry.objects.filter(subject=renamed, action="updated")
    assert rows.count() == 1
    row = rows.get()
    assert row.field == "name"
    assert row.old_value == "ACME"
    assert row.new_value == "ACME HOLDINGS"
    assert row.reason == "Company renamed"
    assert SupplierAuditEntry.objects.count() == audits_before + 1
