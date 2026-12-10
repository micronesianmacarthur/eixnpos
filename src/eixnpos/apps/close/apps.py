"""The Close Register app as a Django app.

`label` is `close` — the label on every migration and on the FKs this app declares to
`sales.TradingSession`. It is installed after `sales` in build order (docs/spec/README.md §9):
the close record points at a trading session, so that table must exist before this app's first
migration runs.
"""

from django.apps import AppConfig


class CloseConfig(AppConfig):
    name = "eixnpos.apps.close"
    label = "close"
    verbose_name = "Close register"
