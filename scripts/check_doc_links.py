#!/usr/bin/env python3
"""Check that every relative markdown link in a docs tree resolves.

Usage:
    python3 check_doc_links.py <docs-dir>      # default: .

Skips http(s)/mailto links and pure "#anchor" links. Prints one line per broken
target and a summary; exits 1 when anything is broken, 2 when the path is not a
directory. Run it after writing or moving docs — new documents are where broken
relative links come from, and a rendered diff hides them.
"""

import pathlib
import re
import sys

LINK = re.compile(r"\[[^\]]*\]\(([^)#]+)(?:#[^)]*)?\)")
SKIP_PREFIXES = ("http://", "https://", "mailto:", "#")


def main(root: str) -> int:
    base = pathlib.Path(root).resolve()
    if not base.is_dir():
        print(f"not a directory: {base}")
        return 2

    total = 0
    broken = []
    for md in sorted(base.rglob("*.md")):
        text = md.read_text(encoding="utf-8")
        for match in LINK.finditer(text):
            target = match.group(1).strip()
            if target.startswith(SKIP_PREFIXES):
                continue
            total += 1
            if not (md.parent / target).exists():
                broken.append((md.relative_to(base), target))

    for doc, target in broken:
        print(f"broken: {doc} -> {target}")
    files = len(list(base.rglob("*.md")))
    print(f"{total} relative links checked in {files} files, {len(broken)} broken")
    return 1 if broken else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "."))
