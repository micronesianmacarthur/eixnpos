#!/usr/bin/env python3
"""Check kanban card bodies against the card contract in docs/ops/cards.md.

Read-only: opens the board database with mode=ro and never writes.

Usage:
    python3 scripts/check_kanban_cards.py --board eixnpos-dev
    python3 scripts/check_kanban_cards.py --board eixnpos-dev --json
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
KEYS = ("app", "prd", "spec", "read-first")
BLOCK_RE = re.compile(r"^(app|prd|spec|read-first|existing|decomposition)\s*:\s*(.+)$")
GREENFIELD_RE = re.compile(r"(?:write|file exists at)\s+`?(docs/[\w./-]+\.md)`?", re.I)


def board_db(slug: str, override: str | None) -> Path:
    if override:
        return Path(override)
    return Path.home() / ".hermes" / "kanban" / "boards" / slug / "kanban.db"


def parse_block(body: str | None) -> dict[str, str]:
    found: dict[str, str] = {}
    for line in (body or "").splitlines()[:15]:
        match = BLOCK_RE.match(line.strip())
        if match:
            found.setdefault(match.group(1), match.group(2).strip())
    return found


def check(db_path: Path) -> tuple[list[tuple[str, str, str]], int]:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    tasks = {r["id"]: r for r in con.execute("SELECT id, title, body, status FROM tasks")}
    parents: dict[str, set[str]] = {}
    children: dict[str, set[str]] = {}
    for r in con.execute("SELECT parent_id, child_id FROM task_links"):
        parents.setdefault(r["child_id"], set()).add(r["parent_id"])
        children.setdefault(r["parent_id"], set()).add(r["child_id"])

    problems: list[tuple[str, str, str]] = []
    checked = 0
    for tid, task in tasks.items():
        if task["status"] in ("archived", "done"):
            continue
        checked += 1
        body = task["body"] or ""
        block = parse_block(body)

        missing = [k for k in KEYS if k not in block]
        if missing:
            problems.append((tid, "pointers", f"missing {', '.join(missing)}"))
        for key in ("spec", "prd"):
            path = block.get(key)
            if path and path != "none" and not (REPO / path).exists():
                problems.append((tid, key, f"{path} does not exist"))
        if "read-first" in block and "§" not in block["read-first"]:
            problems.append((tid, "sections", "read-first names no § section"))

        for pid in parents.get(tid, ()):
            parent_block = parse_block(tasks[pid]["body"])
            for key in ("app", "spec"):
                mine, theirs = block.get(key), parent_block.get(key)
                if mine and theirs and mine != theirs:
                    problems.append(
                        (tid, "inheritance", f"{key} '{mine}' != parent {pid} '{theirs}'")
                    )

        for match in GREENFIELD_RE.finditer(body):
            if (REPO / match.group(1)).exists():
                problems.append(
                    (tid, "greenfield", f"asks to write {match.group(1)}, which already exists")
                )

        if tid in children and "decomposition" not in block:
            problems.append((tid, "shape", "has children but no 'decomposition:' line"))
        if (
            tid not in parents
            and tid not in children
            and block.get("decomposition", "").lower() != "leaf"
        ):
            problems.append((tid, "shape", "standalone card must say 'decomposition: leaf'"))

    return problems, checked


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--board", default="eixnpos-dev", help="board slug")
    parser.add_argument("--db", default=None, help="path to kanban.db (overrides --board)")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args()

    db_path = board_db(args.board, args.db)
    if not db_path.exists():
        print(f"board database not found: {db_path}", file=sys.stderr)
        return 2

    problems, checked = check(db_path)
    if args.json:
        print(
            json.dumps(
                {
                    "checked": checked,
                    "violations": [
                        {"task": t, "rule": rule, "detail": detail} for t, rule, detail in problems
                    ],
                },
                indent=2,
            )
        )
    else:
        for tid, rule, detail in problems:
            print(f"{tid}  {rule:12}  {detail}")
        by_rule: dict[str, int] = {}
        for _, rule, _ in problems:
            by_rule[rule] = by_rule.get(rule, 0) + 1
        summary = ", ".join(f"{k} {v}" for k, v in sorted(by_rule.items())) or "none"
        print(f"\n{checked} cards checked, {len(problems)} violations ({summary})")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
