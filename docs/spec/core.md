# Core — Implementation Spec

- **Implements:** no PRD — this is the shared kernel every app imports ([`README.md`](README.md) §1, §2.1 "every app → core"). It has no screens and no endpoints of its own.
- **Conventions:** [`README.md`](README.md) · **Used by:** every app

## 1. Module map

| Module | Holds | Referenced elsewhere as |
| --- | --- | --- |
| `eixnpos/core/money.py` | `round_half_up`, quantisers, the `MoneyField` serializer | `money` ([`README.md`](README.md) §3) |
| `eixnpos/core/sequences.py` | `NumberSequence` model, `next_number(name)` | `core.sequences` |
| `eixnpos/core/events.py` | the `session_posted` signal | `core.events.session_posted` |
| `eixnpos/core/audit.py` | `AuditBase` abstract model, `record(...)` helper | `AuditBase` ([`README.md`](README.md) §7) |
| `eixnpos/core/auth.py` | `require_role(user, *roles)` | `core.auth` ([`README.md`](README.md) §5) |
| `eixnpos/core/errors.py` | `BusinessRule` (422) and the single `exception_handler` | `REST_FRAMEWORK` ([`README.md`](README.md) §6) |

Everything in `eixnpos.core.*`; no app imports another app to reach any of it.

## 2. Money

- `round_half_up(value: Decimal, places=2) -> Decimal` — `quantize(Decimal("0.01"), ROUND_HALF_UP)`. The **only** rounding helper; a second one is a defect.
- Quantisers: money 2dp, quantity 3dp (`"0.001"`), percentage 2dp. All take `Decimal`, raise `TypeError` on `float`, and are the boundary where a value is stored or serialised.
- `MoneyField(serializers.DecimalField)` writes `str(quantized)` — the API never emits a number for money ([ADR 0013](../adr/0013-money-storage.md)).
- Parsing is the caller's: `Decimal("1234.50")` from the request string, never `float(...)`.

## 3. Number sequences

`NumberSequence(name varchar(32) primary key, next_value int)`.

```python
def next_number(name: str) -> int:  # inside the caller's transaction
    row = NumberSequence.objects.select_for_update().get(name=name)
    row.next_value += 1
    row.save(update_fields=["next_value"])
    return row.next_value
```

- Names: `sale`, `return`, `payment`, `session`, `adjustment`. Adding one is a migration plus a row.
- **Gapless per store except for rolled-back transactions**, which reuse nothing and leave no gap: the increment rolls back with the caller ([`sales.md`](sales.md) §2).
- `next_number` refuses to run outside a transaction (`TransactionManagementError`): under autocommit MySQL releases the row lock at the end of the statement, so the read and the write could straddle another caller and hand out a number twice. Every caller already allocates inside its own `transaction.atomic()`.
- Display pads are presentation only: `000123` for a sale, `RET-000123`, `PAY-000001`, `ADJ-000001`, `S-000012`. The stored value is an integer and widens past six digits rather than wrapping.

## 4. Events

- `session_posted = django.dispatch.Signal()` in `events.py`, sent by the close register inside its posting transaction.
- **Receivers run inside the emitting transaction.** A receiver that raises rolls the post back; that is what makes the settings freeze atomic with the post ([ADR 0007](../adr/0007-close-is-the-only-posting-path.md), [`README.md`](README.md) §2.1 rule 4).
- Senders pass the session; receivers must not import the sender's models.
- v1 has exactly one receiver: `app_settings` freezing localisation. A second one is a document change, not a quiet addition.

## 5. Audit base

`AuditBase` — abstract, one concrete subclass per app (`InventoryAuditEntry`, `SaleAuditEntry`, …):

| Column | Type | Notes |
| --- | --- | --- |
| `actor` | FK to the user | the signed-in account |
| `at` | datetime | UTC, default now |
| `action` | varchar | `created`, `updated`, `archived`, `posted`, … stable snake_case |
| `field` | varchar, null | null for row-level actions |
| `old_value`, `new_value` | text, null | values as text, one row per changed field |
| `reason` | varchar(500), null | required by the service where the PRD says so |
| subject | FK | declared on the concrete subclass |

- `record(actor, action, subject, changes: dict[str, tuple[str, str]], reason=None)` writes one row per changed field, inside the caller's transaction.
- **Append-only**: `save()` refuses an update to an existing row, `delete()` raises, and every audit model is registered read-only in the admin.
- Credential values and hashes never enter an audit row ([`../prd/users.md`](../prd/users.md) §7).

## 6. Authorisation

- `require_role(user, *roles)` raises `PermissionDenied` (the 403 envelope, [`README.md`](README.md) §6) when the user is unauthenticated, archived, or not in `roles`.
- **Services call it, views call services.** A serializer may use it only to shape output.
- There is no `has_perm` path and no second authorisation helper ([ADR 0002](../adr/0002-fixed-role-capabilities.md)).

## 7. Tests

| Invariant | Test |
| --- | --- |
| Rounding | `0.005 → 0.01`, `2.675 → 2.68` from `Decimal("2.675")` (not from a float), negative half-up away from zero |
| Type discipline | `round_half_up(1.5)` raises; `MoneyField` emits `"1.50"`, never `1.5` |
| Sequences | five allocations in one transaction are consecutive; a rolled-back allocation leaves no gap; concurrent allocations never collide |
| Sequence names | an unknown name is an error, not an implicit row |
| Events | a receiver that raises rolls the posting transaction back; a receiver sees the posted row |
| Audit | update and delete raise; one row per changed field; admin is read-only |
| Auth | each role combination on `require_role`; archived user is 403, not 401 |
| Coupling | `import eixnpos.core.*` imports no app module |

## 8. Decisions where the PRD is silent

| # | Decision | Why |
| --- | --- | --- |
| K1 | The kernel is `eixnpos.core.*`, and the three paths written as `eixnpos.money`, `eixnpos.auth`, `eixnpos.audit` now read `eixnpos.core.*` | one package matching the layout in [`README.md`](README.md) §1; three top-level modules would be a second kernel |
| K2 | One `NumberSequence` table, row-locked per allocation | gapless-ish with one mechanism for five sequences ([`sales.md`](sales.md) D1) |
| K3 | A raising receiver rolls the post back | the alternative is a posted session with a half-frozen configuration |
| K4 | Audit values are stored as text, one row per field | the audit table must survive a column type change |
| K5 | `require_role` raises rather than returning a boolean | a boolean is a check someone forgets to branch on |
