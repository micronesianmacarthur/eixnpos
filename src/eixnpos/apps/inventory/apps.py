"""The Inventory app as a Django app.

`label` is `inventory` — the label on every migration and on the FKs other apps declare to its
tables. It is installed after `suppliers` in build order (docs/spec/README.md §9): the catalogue
points at a supplier and at an App Settings tax category, so both must have migrated first.
"""

from django.apps import AppConfig


class InventoryConfig(AppConfig):
    name = "eixnpos.apps.inventory"
    label = "inventory"
    verbose_name = "Inventory"
