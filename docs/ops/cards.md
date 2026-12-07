# Board cards — the contract

The board is not a to-do list. On this machine the gateway **auto-decomposes a triage card and dispatches workers within a minute**, with no confirmation and no pause switch. A card body is an instruction to an agent, and an ambiguous one produces work nobody asked for — which is exactly what happened on 2026-12-07, when a card whose body read `docs/prd/inventory.md + docs/spec/inventory.md` was decomposed into "Write inventory PRD at docs/prd/inventory.md", a document that already existed.

This page is the contract. [`scripts/check_kanban_cards.py`](../../scripts/check_kanban_cards.py) enforces it mechanically; run it before creating or dispatching anything.

## 1. The pointer block

Every card body begins with these four lines, in this order, and nothing above them:

```
app: inventory-adjustments
prd: docs/prd/inventory-adjustments.md
spec: docs/spec/inventory-adjustments.md
read-first: docs/spec/inventory-adjustments.md §3–§5, docs/spec/core.md §3
```

- `app` is the Django app under `src/eixnpos/apps/`, or one of the two kernel surfaces: `core`, `frontend`.
- `prd` is the owning PRD, or `none` for `core` and `frontend` (they have no PRD).
- `spec` is the spec the card implements. It must exist; a card that needs a spec it does not have belongs in triage, not in todo.
- `read-first` names the **sections** this card implements. Naming a whole document is not enough — a card that says only "read the spec" is how an agent decides what the spec should contain.
- Both documents are **inputs**. A card whose parent names an existing spec must say so:

```
existing: PRD and spec are final — implement against them; do not create or rewrite documentation
```

## 2. What the checker enforces

| Rule | Fails when |
| --- | --- |
| Pointers present | a card body lacks `app`, `prd`, `spec` or `read-first` |
| Pointers resolve | a `spec` or `prd` path does not exist (relative to the repo root) |
| Sections named | `read-first` contains no `§` reference |
| Inheritance | a child's `app` or `spec` differs from its parent's |
| No greenfield rewrite | the body says "write `<path>`" or "file exists at `<path>`" and that path already exists |
| Shape | a root card (no parent) has no children |

A card that fails any rule is **not dispatched**. The checker reads the board database read-only and never writes.

## 3. Triage, or straight to todo

- **Spec exists → create to `todo`.** `hermes kanban create` with the pointer block; no triage, no LLM decomposition. Break the work into one card per spec section (`§3`, `§4`, …) yourself, using the spec's own headings.
- **No spec, work genuinely unknown → `--triage`.** That starts a specifier; expect it to write a spec and propose children. Everything it produces must then pass the checker before dispatch.
- **Never triage an app that has a PRD and a spec.** It is already specified; triage only asks an agent to invent the layer that exists.

The decomposition sentence that belongs in such a card, in the body, below the pointer block:

```
decomposition: one child per spec section; each child repeats this pointer block and names its section; do not create or rewrite documents
```

## 4. Running the checker

```sh
python3 scripts/check_kanban_cards.py --board eixnpos-dev          # human output, exit 1 on violations
python3 scripts/check_kanban_cards.py --board eixnpos-dev --json   # machine output
```

Run it **before every `hermes kanban dispatch`**, before switching a board back to active, and after any decomposition. A board is only safe to dispatch when this exits 0.

## 5. A card, complete

```
app: core
prd: none
spec: docs/spec/core.md
read-first: docs/spec/core.md §3, §7 (sequences and their tests)
existing: spec is final — implement against it; do not rewrite it
decomposition: leaf; no children

Task: implement NumberSequence and next_number(name) exactly as §3 describes, with the five
names seeded by a data migration, and the tests in §7.

Acceptance: the §7 sequence rows pass under MySQL 8.4; a rolled-back allocation leaves no gap;
`uv run pytest tests/core/test_sequences.py` is green.

Branch: wt/<task-id>; merge into main with --no-ff, then run migrate.
```
