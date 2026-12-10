"""The Close Register app as a Django app.

`label` is `close` — the label on every migration and on the FKs other apps declare to its
tables. It is installed after `sales` in build order (docs/spec/README.md §9): the close record
points at a trading session and the audit trail at that same session, so Sales must have
migrated first.

The close register is the only path from `OPEN` to `POSTED` (ADR 0007), which is why the tables
here are the register's own evidence and why it never writes a sales table directly: the session
lock and the post are `sales.services` owner functions (README §2.1).
"""
