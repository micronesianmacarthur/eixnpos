"""The Suppliers app as a Django app.

`label` is `suppliers` — the label on every migration and on the FK inventory declares to it. It
is installed after `app_settings` in build order (docs/spec/README.md §9) and before inventory,
which is the app that points at a supplier.
"""

from django.apps import AppConfig


class SuppliersConfig(AppConfig):
    name = "eixnpos.apps.suppliers"
    label = "suppliers"
    verbose_name = "Suppliers"
