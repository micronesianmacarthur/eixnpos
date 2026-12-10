"""The Sales app as a Django app.

`label` is `sales` — the label on every migration and on the FKs other apps declare to its
tables. It is installed after `customers` in build order (docs/spec/README.md §9): a sale points
at a customer and every line at an inventory product, so both must exist before its first
migration runs.
"""

from django.apps import AppConfig


class SalesConfig(AppConfig):
    name = "eixnpos.apps.sales"
    label = "sales"
    verbose_name = "Sales"
