"""The users app as a Django app.

`label` is the app label every migration and `AUTH_USER_MODEL` reference uses: `users`.
"""

from django.apps import AppConfig


class UsersConfig(AppConfig):
    name = "eixnpos.apps.users"
    label = "users"
    verbose_name = "Users"
