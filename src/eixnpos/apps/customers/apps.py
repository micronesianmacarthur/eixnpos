"""The Customers app as a Django app.

`label` is `customers` — the label on every migration and on the FK other apps declare to it.
It is installed after inventory in build order (docs/spec/README.md §9); sales, inventory
(owner settlement) and close all point at it, so it must exist before theirs migrate.
"""

from django.apps import AppConfig


class CustomersConfig(AppConfig):
    name = "eixnpos.apps.customers"
    label = "customers"
    verbose_name = "Customers"
