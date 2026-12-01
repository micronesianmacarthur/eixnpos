#!/usr/bin/env python3
"""Inspect the eixnpos SQLite DB (no -c flag, script file)."""
import sqlite3
import sys

path = sys.argv[1] if len(sys.argv) > 1 else "backend/db.sqlite3"
con = sqlite3.connect(path)
cur = con.cursor()
cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
print("tables:", [r[0] for r in cur.fetchall()])
try:
    cur.execute("SELECT id, skunet_id, price, cost, markup_margin, price_null FROM products_product")
    rows = cur.fetchall()
    print("products (id, skunet_id, price, cost, markup_margin, price_null):", rows)
except Exception as e:
    print("products query error:", e)
try:
    cur.execute("SELECT id, name FROM suppliers_supplier")
    print("suppliers:", cur.fetchall())
except Exception as e:
    print("suppliers query error:", e)
