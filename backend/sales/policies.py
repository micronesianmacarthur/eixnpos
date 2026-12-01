"""Authorization policy for invoicing a customer on account.

Single source of truth for *who may book an invoice charge* against a
registered customer. Historically this required a manager/admin approval
(PIN) on every invoice; the v1 owner decision removes that gate so a Cashier
can here-and-now invoice a **registered** customer without approval, with the
customer's ``allow_on_account_charge`` flag and ``on_account_limit`` ceiling
(enforced by ``LedgerService``) remaining the credit controls.

Everything else stays restricted: walk-in (unregistered) customers cannot be
invoiced at all, and discount / refund / void / credit-override actions
remain gated by their existing manager/admin rules. This module grants only
the single invoicing action described above.
"""

#: Roles entitled to invoice a registered customer on account. This is the
#: policy grant; the customer's on-account controls / ``LedgerService`` remain
#: the ceiling.
INVOICE_ROLES = frozenset({'cashier', 'manager', 'admin'})


def customer_allows_on_account_charge(customer) -> bool:
    """Return True if *customer* is permitted to be charged on account.

    The per-customer ``allow_on_account_charge`` toggle is authoritative for
    every invoicing role: a registered customer with the toggle off behaves
    like a walk-in for invoicing (cash/card/split still work).
    """
    return customer is not None and bool(
        getattr(customer, 'allow_on_account_charge', False)
    )


def can_invoice_on_account(user, customer) -> bool:
    """Return True if *user* may invoice *customer* on account, by policy.

    A user may invoice a registered customer when they are authenticated,
    active and hold a role in ``INVOICE_ROLES`` (or are a superuser, which
    bypasses role), **and** the customer has on-account charging enabled.
    ``customer`` must be a real ``Customer`` instance — walk-in / unregistered
    (``None``) is never allowed, so the invoice requires a customer row
    selected by the caller.

    This is purely the *authorization* predicate. The addressable credit
    beyond the customer's ``on_account_limit`` is a separate, hard guard
    enforced in ``LedgerService`` (the ceiling stays the only credit control).
    """
    if not user or not getattr(user, 'is_authenticated', False):
        return False
    if not getattr(user, 'is_active', True):
        return False
    if not customer_allows_on_account_charge(customer):
        return False
    if getattr(user, 'is_superuser', False):
        return True
    return getattr(user, 'role', '') in INVOICE_ROLES
