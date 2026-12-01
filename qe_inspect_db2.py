#!/usr/bin/env python3
import sqlite3
import sys

path = sys.argv[1] if len(sys.argv) > 1 else "backend/db.sqlite3"
con = sqlite3.connect(path)
cur = con.cursor()
cur.execute("PRAGMA table_info(products_product)")
print("products columns:", [r[1] for r in cur.fetchall()])
try:
    cur.execute("SELECT id, name, price, cost, markup_margin, quantity FROM products_product")
    for r in cur.fetchall():
        print("product:", r)
except Exception as e:
    print("products query error:", e)
try:
    cur.execute("PRAGMA table_info(inventory_receiptline)")
    print("receiptline columns:", [r[1] for r in cur.fetchall()])
    cur.execute("SELECT id, product_id, unit_cost, retail_price FROM inventory_receiptline")
    for r in cur.fetchall():
        print("receiptline:", r)
except Exception as e:
    print("receiptline query error:", e)
