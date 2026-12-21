#!/usr/bin/env python3
"""Smoke-test a fresh install of the till, end to end, in about a minute.

    python3 scripts/smoke-test.py --url http://127.0.0.1:8080 --user owner

Run it against a **throwaway** install — the one you just brought up to prove the image — not
against the shop's own database. It creates the rows a shop day creates (category, product,
backup, restore, session, sale, close): an install whose restore has not been proven is an
install whose backups are a rumour, so the dump is loaded back over the live database before
anything else is trusted. Tear the throwaway stack down with `docker compose down -v` afterwards.

It asks for the admin's password on the console (never a flag: a password in argv is in the
process list and the shell history). Every check runs; the script prints PASS or FAIL per line
and exits non-zero if any failed.

The order matters. A restore is refused while a register session is open (ADR 0033 §4), so the
backup drill runs on a fresh catalogue, and the trading day is rehearsed after it.
"""

from __future__ import annotations

import argparse
import getpass
import http.cookiejar
import json
import sys
import time
import urllib.error
import urllib.request
import uuid
from decimal import Decimal

CHECKS: list[tuple[str, bool, str]] = []


def record(name: str, ok: bool, detail: str = "") -> None:
    CHECKS.append((name, ok, detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}{f' — {detail}' if detail else ''}")


class Till:
    """A tiny browser: one cookie jar, CSRF on every write, JSON in and out."""

    def __init__(self, base: str) -> None:
        self.base = base.rstrip("/")
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def _csrf(self) -> str:
        for cookie in self.jar:
            if cookie.name == "csrftoken" and cookie.value:
                return cookie.value
        return ""

    def raw(self, method: str, path: str, body: bytes | None = None, headers: dict | None = None):
        h = {"Accept": "application/json"}
        h.update(headers or {})
        token = self._csrf()
        if token:
            h["X-CSRFToken"] = token
        if "Idempotency-Key" not in h:
            h["Idempotency-Key"] = str(uuid.uuid4())
        request = urllib.request.Request(self.base + path, data=body, headers=h, method=method)
        try:
            response = self.opener.open(request, timeout=30)
            text = response.read().decode()
            return response.status, (json.loads(text) if text.strip() else None)
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode()[:400]
        except urllib.error.URLError as exc:
            return 0, f"cannot reach {self.base}: {exc.reason}"

    def call(self, method: str, path: str, payload=None):
        if payload is None:
            return self.raw(method, path)
        return self.raw(
            method, path, json.dumps(payload).encode(), {"Content-Type": "application/json"}
        )

    def upload(self, path: str, filename: str, content: bytes, query: str = ""):
        boundary = "----smoke" + uuid.uuid4().hex
        body = (
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
                f"Content-Type: text/csv\r\n\r\n"
            ).encode()
            + content
            + f"\r\n--{boundary}--\r\n".encode()
        )
        return self.raw(
            "POST",
            path + query,
            body,
            {"Content-Type": f"multipart/form-data; boundary={boundary}"},
        )


def latest_run(till: Till, seconds: int = 120) -> dict:
    """Poll the backup list until the newest run leaves RUNNING; returns the last body."""
    deadline = time.monotonic() + seconds
    body: dict = {}
    while time.monotonic() < deadline:
        status, body = till.call("GET", "/api/backups")
        rows = (body or {}).get("results") or []
        if status != 200 or not rows or rows[0].get("status") != "RUNNING":
            return body
        time.sleep(2)
    return body


def main() -> int:
    parser = argparse.ArgumentParser(description="Smoke-test a fresh install of the till.")
    parser.add_argument("--url", default="http://127.0.0.1:8080", help="the install's base URL")
    parser.add_argument("--user", default="owner", help="an ADMIN account (bootstrap-admin's)")
    args = parser.parse_args()

    password = getpass.getpass(f"password for {args.user}: ")
    till = Till(args.url)
    print(f"\nsmoke test — {args.url} as {args.user}\n")

    # 1. The container is alive, its database answers and its schema is applied — what the compose
    # healthcheck asks. A connection alone is not a working till (deployment.md §8).
    status, health = till.call("GET", "/healthz")
    record(
        "health",
        status == 200
        and (health or {}).get("status") == "ok"
        and health.get("db") is True
        and health.get("schema") is True,
        f"{status} {health}",
    )

    # 2. The admin can sign in. Wrong-password refusal is the suite's job; this proves the door.
    status, body = till.call("POST", "/api/auth/login", {"username": args.user, "secret": password})
    if status != 200:
        record("login", False, f"{status} {body}")
        print("\nthe rest needs a signed-in session — stopping here.")
        return 1
    record("login", True, (body or {}).get("user", {}).get("role", ""))

    # 3. The shell reads: the shop's identity and money settings come from the seeded singleton.
    status, shop = till.call("GET", "/api/shop")
    record(
        "shop settings",
        status == 200 and bool(shop.get("business_name")) and bool(shop.get("currency")),
        f"{shop.get('business_name')} · {shop.get('currency')}"
        if isinstance(shop, dict)
        else str(shop),
    )

    # 4. A manager-only read, to prove the role gate lets this account through.
    status, business = till.call("GET", "/api/settings/business")
    record(
        "business info",
        status == 200 and isinstance(business, dict) and "version" in business,
        str(status),
    )

    # 5-6. The operator's own bulk path: one CSV row with a new category. Exercises the parser, the
    # category auto-create, the opening layer and the product's money fields in one call.
    stamp = time.strftime("%H%M%S")
    category = f"SMOKE {stamp}"
    csv = (
        f"name,category,cost,qty,price,min_stock\nSMOKE BREAD {stamp},{category},1.20,5,3.00,2\n"
    ).encode()
    status, preview = till.upload("/api/opening-stock/import", "smoke.csv", csv, "?dry_run=1")
    record(
        "CSV preview",
        status == 200 and preview.get("ok_count") == 1 and preview.get("error_count") == 0,
        f"ready {preview.get('ok_count')} to fix {preview.get('error_count')}"
        if isinstance(preview, dict)
        else str(preview),
    )
    status, imported = till.upload("/api/opening-stock/import", "smoke.csv", csv)
    record(
        "CSV committed",
        status == 200 and not any(r["errors"] for r in imported.get("rows", [])),
        str(status),
    )

    status, listing = till.call("GET", "/api/products?page=1&page_size=100")
    product = next(
        (p for p in (listing or {}).get("results", []) if p["name"] == f"SMOKE BREAD {stamp}"), None
    )
    record(
        "product and its layer",
        product is not None
        and product["on_hand_qty"] == "5.000"
        and product["retail_price"] == "3.00",
        f"on hand {product['on_hand_qty']}" if product else "not found",
    )
    if product is None:
        print("\nthe catalogue did not take the import — stopping before the drill.")
        return 1

    # 7-8. A backup inside the image, then that dump loaded back over the live database. This is the
    # check the drills exist for: an install that can dump but not load has no backups at all.
    status, run = till.call("POST", "/api/backups", {"source": "MANUAL"})
    record(
        "backup started",
        status == 201,
        run.get("filename", "") if isinstance(run, dict) else str(run),
    )
    rows = (latest_run(till) or {}).get("results") or []
    latest = rows[0] if rows else {}
    good_dump = latest.get("status") == "SUCCEEDED" and (latest.get("size_bytes") or 0) > 0
    record(
        "backup finished",
        good_dump,
        f"{latest.get('status')} {latest.get('size_bytes')} bytes "
        f"{(latest.get('error') or '')[:80]}",
    )
    if good_dump:
        status, restored = till.call(
            "POST", "/api/backups/restore", {"filename": latest["filename"], "confirm": "RESTORE"}
        )
        state = (restored or {}).get("state", "") if isinstance(restored, dict) else ""
        record(
            "restore finished",
            status in (200, 201)
            and state.upper() == "SUCCEEDED"
            and not (restored or {}).get("maintenance"),
            f"{state} maintenance off" if state else json.dumps(restored)[:160],
        )
        # The database was swapped underneath us: a fresh sign-in and a read prove it is whole.
        status, _signin = till.call(
            "POST", "/api/auth/login", {"username": args.user, "secret": password}
        )
        status2, again = till.call("GET", "/api/products?page=1&page_size=100")
        survived = any(
            p["name"] == f"SMOKE BREAD {stamp}" for p in (again or {}).get("results") or []
        )
        record(
            "readable after restore",
            status == 200 and status2 == 200 and survived,
            "the product survived its own dump",
        )
    else:
        record("restore finished", False, "skipped: there is no good dump to restore")

    # 9-10. A session with a float, then one cash sale: $3.00 against a $5.00 note, $2.00 change.
    status, session = till.call("POST", "/api/session", {"opening_float": "20.00"})
    open_session = (session or {}).get("session") if isinstance(session, dict) else None
    record(
        "session opened",
        status == 201 and open_session is not None,
        str((open_session or {}).get("ref", status)),
    )
    if not open_session:
        print("\nno session, so there is no sale to ring — stopping.")
        return 1

    status, receipt = till.call(
        "POST",
        "/api/sales/complete",
        {
            "cart": {"customer": None, "lines": [{"product_id": product["id"], "qty": "1"}]},
            "tenders": [{"method": "CASH", "amount": "5.00", "change_due": "2.00"}],
        },
    )
    doc = (receipt or {}).get("receipt", receipt) if isinstance(receipt, dict) else {}
    record(
        "cash sale",
        status == 201 and doc.get("total") == "3.00" and doc.get("change_due") == "2.00",
        f"{doc.get('number')} total {doc.get('total')} change {doc.get('change_due')}",
    )

    # 11. Close the session as a shop does: count the drawer, keep the float, hand back the rest.
    status, entry = till.call("GET", "/api/close")
    open_row = (entry or {}).get("open") if isinstance(entry, dict) else None
    if not open_row:
        record("close register", False, "no open session to close")
        return 1
    sid = open_row["id"]
    drawer = f"{Decimal('20.00') + Decimal('3.00'):.2f}"  # float + the sale's net cash
    denominations = entry["denominations"]
    twenty = next(d["id"] for d in denominations if d["value"] == "20.00")
    one = next(
        d["id"] for d in denominations if d["value"] == "1.00" and "coin" not in d["label"].lower()
    )
    # $23.00 as one $20 and three $1 — a plausible drawer, not the only one.
    counted = {str(twenty): 1, str(one): 3}
    till.call("GET", f"/api/close/{sid}/attempt")
    status, attempt = till.call("PUT", f"/api/close/{sid}/attempt", {"counted": counted})
    counted_total = (attempt or {}).get("counted_total") if isinstance(attempt, dict) else None
    record(
        "count entered",
        status == 200 and counted_total == drawer,
        f"counted {counted_total}, drawer {drawer}",
    )
    status, _ = till.call(
        "PATCH", f"/api/close/{sid}/attempt", {"keep_float": "20.00", "removed": {str(one): 3}}
    )
    record("float kept, takings removed", status == 200, str(status))
    status, closed_body = till.call("POST", f"/api/close/{sid}/commit", {})
    closed = (closed_body or {}).get("record", {}) if isinstance(closed_body, dict) else {}
    record(
        "register closed",
        status == 201 and closed.get("difference") == "0.00",
        f"{closed.get('ref')} difference {closed.get('difference')}",
    )

    failed = [name for name, ok, _ in CHECKS if not ok]
    print(f"\n{len(CHECKS) - len(failed)}/{len(CHECKS)} passed")
    if failed:
        print("failed: " + ", ".join(failed))
        print(
            "\nThis install is not ready. Read the failing line's detail, "
            "then docs/ops/deployment.md §12."
        )
        return 1
    print("This install can take a sale, take a backup, load that dump back, and close a day.")
    print("Tear the throwaway stack down with `docker compose down -v` before the real install.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
