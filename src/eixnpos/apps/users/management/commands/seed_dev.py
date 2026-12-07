"""Create the three development accounts (PRD users.md §6.2, spec §5).

`admin`, `manager` and `cashier` exist so role gating can be exercised immediately, each with
the password, PIN and role the PRD's table documents. The command is idempotent: an existing
account is reported and left alone unless `--reset-password` asks for its two credentials to
return to the documented values.

It refuses to run with `DEBUG` off because `admin/admin` on the shop's server would be a
back door; `--force` is the operator's explicit override. It is development scaffolding, never
a migration, and it seeds no other app's data — each app seeds its own.
"""

from __future__ import annotations

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from rest_framework.exceptions import APIException

from eixnpos.apps.users import provisioning
from eixnpos.apps.users.management.commands._support import as_command_error


class Command(BaseCommand):
    help = "Create the three development accounts (users.md §5, PRD §6.2)."

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "--force",
            action="store_true",
            help="Run even when DEBUG is off.",
        )
        parser.add_argument(
            "--reset-password",
            action="store_true",
            help="Reset existing seed accounts' password and PIN to the documented values.",
        )

    def handle(self, *args: object, **options: object) -> None:
        if not settings.DEBUG and not options["force"]:
            raise CommandError(
                "seed_dev refuses to run with DEBUG off — pass --force to create admin/admin "
                "anyway."
            )

        try:
            results = provisioning.seed_dev(reset_password=options["reset_password"])
        except (APIException, provisioning.ProvisioningRefused) as exc:
            raise as_command_error(exc) from exc

        for result in results:
            self.stdout.write(f"{result.action}: {result.account.username} ({result.account.role})")
