"""The App Settings app as a Django app.

`label` is the app label every migration and every `settings.AUTH_USER_MODEL`-style reference
uses: `app_settings`. It is installed after `users` because that app owns `AUTH_USER_MODEL`
(docs/spec/README.md §9).
"""

from django.apps import AppConfig


class AppSettingsConfig(AppConfig):
    name = "eixnpos.apps.app_settings"
    label = "app_settings"
    verbose_name = "App Settings"

    def ready(self) -> None:
        """Connect the localisation freeze to `core.events.session_posted` (spec §2, §3).

        Wiring belongs to the installed app, not to an import side effect of `services`, and
        `dispatch_uid` makes a second `ready()` a no-op instead of a second freeze receiver
        (core.md §4: one receiver in v1).
        """
        from eixnpos.core.events import session_posted

        from .services import RECEIVER_DISPATCH_UID, on_session_posted

        session_posted.connect(
            on_session_posted,
            weak=False,
            dispatch_uid=RECEIVER_DISPATCH_UID,
        )
