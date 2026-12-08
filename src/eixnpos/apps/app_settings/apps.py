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
