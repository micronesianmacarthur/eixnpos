"""Create the first admin account on a new deployment (PRD users.md §6.1, spec §5).

The command is interactive on purpose: PRD §6.1 forbids reading an admin password from the
environment, a compose file or an image layer, so the operator types it at the console once and
it goes straight into the hasher. The command refuses to run when an active admin already
exists, which is what makes it safe to leave in the image and rerun by mistake.

§1.1 gives every account a PIN, and §4.3 lets an admin approve an override only with that PIN,
so the first admin is asked for one here. Without it the bootstrapped admin could not act as an
approver until setting a PIN later, and a generated secret nobody knows would be worse.
"""

from __future__ import annotations

import getpass

from django.core.management.base import BaseCommand, CommandError
from rest_framework.exceptions import APIException

from eixnpos.apps.users import provisioning
from eixnpos.apps.users.management.commands._support import as_command_error


class Command(BaseCommand):
    help = "Create the first admin account for a new deployment (users.md §5, PRD §6.1)."

    def handle(self, *args: object, **options: object) -> None:
        if provisioning.active_admin_exists():
            raise CommandError(
                "An active admin already exists — this deployment has been bootstrapped."
            )

        username = input("Username: ")
        display_name = input("Display name: ")
        password = getpass.getpass("Password: ")
        confirmation = getpass.getpass("Password (again): ")
        if password != confirmation:
            raise CommandError("The passwords do not match.")
        pin = getpass.getpass("PIN (4-6 digits): ")

        try:
            user = provisioning.bootstrap_admin(
                username=username,
                display_name=display_name,
                password=password,
                pin=pin,
            )
        except (APIException, provisioning.ProvisioningRefused) as exc:
            raise as_command_error(exc) from exc

        self.stdout.write(self.style.SUCCESS(f"Created the admin account {user.username!r}."))
