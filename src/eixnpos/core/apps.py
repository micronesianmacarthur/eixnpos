"""The shared kernel as a Django app (docs/spec/core.md).

It is not a feature app — it owns no screens, endpoints or PRD — but it does own one concrete
table, `NumberSequence` (core.md §3, [`README.md`](README.md) §2 "core (shared kernel)"), so it
needs an app config for its models and migrations to be discovered.
"""

from django.apps import AppConfig


class CoreConfig(AppConfig):
    name = "eixnpos.core"
    label = "core"
    verbose_name = "Core"
