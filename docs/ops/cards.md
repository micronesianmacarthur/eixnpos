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
| No greenfield rewrite | the body says "write `<path>`" or "file exists at `<path>`" and that path already exists |

The checker deliberately does **not** validate the task tree: a parent link on this board means a dependency as often as it means a decomposition, and the link table carries no kind. It validates that every card names its inputs; the tree is a person's job.

A card that fails any rule is **not dispatched**. The checker reads the board database read-only and never writes.

## 3. Triage, or straight to todo

- **Spec exists → create to `todo`.** `hermes kanban create` with the pointer block; no triage, no LLM decomposition. Break the work into one card per spec section (`§3`, `§4`, …) yourself, using the spec's own headings. This is how the Core work order was built: six cards, one per section, with `--parent` links only where one section genuinely waits on another.
- **No spec, work genuinely unknown → `--triage`.** That starts a specifier; expect it to write a spec and propose children. Everything it produces must then pass the checker before dispatch.
- **A decomposer's children inherit nothing.** The block lives in the parent body only; children arrive as prose with an assignee and start running. After any decomposition, edit each child to prepend the block with its own `read-first: §n`, link the section that must land first as a parent of the rest, and run the checker until it exits 0.
- **Never triage an app that has a PRD and a spec.** It is already specified; triage only asks an agent to invent the layer that exists.

The `decomposition:` line stays in the body as documentation of intent — `leaf` for a card that stands alone, one sentence otherwise — but the checker no longer enforces it, because it cannot tell a decomposition edge from a dependency edge.

## 4. Running the checker

```sh
python3 scripts/check_kanban_cards.py --board eixnpos-dev          # human output, exit 1 on violations
python3 scripts/check_kanban_cards.py --board eixnpos-dev --json   # machine output
```

**Create the card without `--assignee`, run the checker, then `hermes kanban assign <id> <profile>`.** Dispatch fires the moment a card has an assignee — the active board does not gate it — so an assigned card is a started card. The only safe order is: create unassigned, check, assign.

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
