"""Test-only app: a concrete `AuditBase` subclass so the §5 rules run against a real table.

It lives under `tests/` and is installed only by the dev settings, so no shop database ever
sees it. Its migration is real — the append-only and admin rules must hold on MySQL, not only
on a model class that was never migrated.
"""

from django.apps import AppConfig


class AuditTestAppConfig(AppConfig):
    name = "tests.auditapp"
    label = "audit_test"
    verbose_name = "Audit test app"
