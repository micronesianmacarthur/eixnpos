"""Dump the database with `mysqldump` and record the run (close spec §6).

The one implementation of the dump. Two things call it: the nightly cron entry on the shop host
(`docs/ops/deployment.md` §8 — cron or Task Scheduler beside the compose file, never a scheduler
inside Django) and `POST /api/backups`, which starts it in its own session and hands it the
`RUNNING` row it already wrote. `--run-id` is how the second path stays one trigger, one row:
without it the command writes the row itself, so an operator can run it by hand exactly as cron
does.

Behaviour, in the order it happens:

1. **Claim the row** — the existing `RUNNING` one when `--run-id` names it, otherwise a new one.
   A second run while one is `RUNNING` is the database's unique index refusing the insert
   (`409 backup_already_running`, decision K4), reported as a command error and a non-zero exit.
2. **Run the dump** into `settings.BACKUP_EXPORT_DIR` (the `/export` volume), streaming
   `mysqldump`'s stdout into the file and its stderr into the run's `error` if it fails.
3. **Finish the row** — `SUCCEEDED` with the file's size, or `FAILED` with the reason, deleting
   the partial file on the way. A missing binary, a missing directory, a non-zero exit and an
   empty file are all `FAILED` with the reason recorded: never a success nobody can explain.

The exit status is the operator's signal: non-zero on a failed dump, so cron's own logging and
mail-on-failure keep working. A failure changes nothing about the close (PRD §7): this command
touches only `BackupRun` and the export directory.

Usage:
    manage.py backup_database                      # the nightly entry: source SCHEDULE
    manage.py backup_database --source DASHBOARD --user cashier
    manage.py backup_database --run-id 42          # adopt the row POST /api/backups wrote
"""

from __future__ import annotations

from typing import Any

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from rest_framework.exceptions import APIException

from eixnpos.apps.close.models import BackupStatus
from eixnpos.apps.close.services import backups
from eixnpos.apps.users.management.commands._support import as_command_error


class Command(BaseCommand):
    """Run the dump once and record it; exit non-zero when the dump did not succeed."""

    help = "Dump the database to the export directory and record the run (close spec §6)."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument(
            "--source",
            default=backups.SCHEDULE_SOURCE,
            help=(
                "What asked for the dump, recorded on the run: CLOSE, DASHBOARD, SETTINGS or "
                "SCHEDULE (the nightly entry's default)."
            ),
        )
        parser.add_argument(
            "--user",
            default=None,
            help="Username to record as the run's trigger; omit for a system-triggered run.",
        )
        parser.add_argument(
            "--run-id",
            type=int,
            default=None,
            help="Adopt the RUNNING row with this id instead of creating one (POST /api/backups).",
        )

    def handle(self, *args: object, **options: object) -> None:
        try:
            run = backups.claim(
                options["run_id"],
                source=options["source"],
                actor=_actor(options["user"]),
            )
        except APIException as exc:
            raise as_command_error(exc) from exc

        finished = backups.run_dump(run)
        if finished.status != BackupStatus.SUCCEEDED:
            raise CommandError(f"backup {finished.filename} failed: {finished.error}")

        self.stdout.write(
            f"backup {finished.filename} succeeded: {finished.size_bytes} bytes "
            f"in {finished.finished_at:%Y-%m-%d %H:%M:%S} UTC"
        )


def _actor(username: Any) -> Any:
    """The account `--user` names, or `None`; an unknown username is the operator's typo."""
    if username is None or not str(username).strip():
        return None
    account = get_user_model().objects.filter(username__iexact=str(username).strip()).first()
    if account is None:
        raise CommandError(f"no account named {username!r}")
    return account
