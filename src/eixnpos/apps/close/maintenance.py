"""Maintenance mode: the restore's flag and its progress, held in a file (ADR 0033 §2, §5).

Maintenance mode is **server-side state, not a screen state**: while it is on, the business
endpoints answer `503` with one plain sentence so a till mid-sale is stopped instead of writing
into a database that is being replaced. Two readers need it and neither can ask the other:

* `eixnpos.middleware.MaintenanceModeMiddleware` runs on every request and must answer without
  touching the database — the database is exactly what is missing while a load is running.
* The restore itself writes the flag, and it writes it **before** it loads the file, so the flag
  has to outlive the load. That rules out a database row: the load replaces the tables that would
  hold it, so a row written before the load is destroyed by it and a row written after it cannot
  be written by a database that is half-replaced.

So the flag is one small JSON file on the mounted export volume — somewhere writable by the app,
surviving a container restart, and readable by an operator with `cat` when the panel cannot help
(`settings.MAINTENANCE_STATE_FILE`, `/export/.restore.json` by default, beside the dumps).

The file carries the flag and the **outcome record** in one place, because they are one subject:
`state` is `IDLE`/`RUNNING`/`SUCCEEDED`/`FAILED`, `maintenance` says whether trading is blocked
(which is *not* the same thing — a failed load is sticky, ADR 0033 §5, so it stays on after
`state` has become `FAILED`), and the fact fields (`filename`, `safety_dump`, `sha256`,
`verified`, `error`, `actor`, `started_at`, `finished_at`) are what the panel states as the result.

The record is also the restore's audit trail (app-settings PRD §6.6). It cannot be a database
table for the reason above: a restore that succeeds replaces the database the audit row would
have been written to, and a row written afterwards would name an account the restored database
may no longer hold. The file is written atomically (temporary + rename), so a crash mid-write
leaves the previous record rather than half of two.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from django.conf import settings

#: The one sentence a blocked endpoint answers with (ADR 0033 §2). Written once here so the
#: middleware, the test and the panel cannot spell "the shop is being restored" three ways.
MESSAGE = "The shop is being restored — no sale is accepted until it finishes."

#: The states the panel polls. `IDLE` is "no restore has run since this install was written",
#: which is a normal answer rather than a 404: the panel renders it as "the last restore" empty.
IDLE = "IDLE"
RUNNING = "RUNNING"
SUCCEEDED = "SUCCEEDED"
FAILED = "FAILED"

#: The default flag file: the deployment's export volume (`BACKUP_EXPORT_DIR`'s default parent),
#: because that is the one path the app is already known to be able to write (ADR 0030).
DEFAULT_STATE_FILE = "/export/.restore.json"


def state_path() -> Path:
    """The flag file in force; read per call so a test can point it at its own temporary path."""
    return Path(str(getattr(settings, "MAINTENANCE_STATE_FILE", DEFAULT_STATE_FILE)))


def read() -> dict[str, Any] | None:
    """The record on disk, or `None` when no restore has ever written one.

    A corrupt or unreadable file is treated as **absent** here, deliberately: this function runs
    inside the request gate, and a gate that raises is a shop that cannot be served at all. The
    restore's own writer is what guarantees the file is whole (`write` renames), and a broken file
    is repaired by the next restore rather than by a crashing middleware.
    """
    try:
        payload = state_path().read_text(encoding="utf-8")
    except OSError:
        return None
    try:
        record = json.loads(payload)
    except ValueError:
        return None
    return record if isinstance(record, dict) else None


def write(record: dict[str, Any]) -> None:
    """Replace the record atomically; an unwritable path raises `OSError` at the caller.

    The temporary is created in the same directory — `os.replace` is only atomic within one
    filesystem — and the handle is flushed and `fsync`ed first, so a power cut leaves either the
    old record or the new one, never a truncated flag that would silently drop maintenance mode.
    """
    target = state_path()
    temporary = target.with_name(f".{target.name}.{os.getpid()}")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump(record, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, target)


def is_on() -> bool:
    """Whether trading is blocked right now; a missing flag file is not maintenance (§2)."""
    record = read()
    return bool(record and record.get("maintenance"))


__all__ = [
    "DEFAULT_STATE_FILE",
    "FAILED",
    "IDLE",
    "MESSAGE",
    "RUNNING",
    "SUCCEEDED",
    "is_on",
    "read",
    "state_path",
    "write",
]
