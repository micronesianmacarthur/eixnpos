"""The Dashboard app as a Django app.

It has no `models.py` and no migrations: the dashboard owns no tables (spec §2.1). It is
installed last in build order (docs/spec/README.md §9) because every figure it shows is
another app's.
"""

from django.apps import AppConfig


class DashboardConfig(AppConfig):
    name = "eixnpos.apps.dashboard"
    label = "dashboard"
    verbose_name = "Dashboard"
