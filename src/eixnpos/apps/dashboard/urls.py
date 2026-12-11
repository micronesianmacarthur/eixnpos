"""The `/api` route of the dashboard slice: one `GET`, exactly as spec §1 spells it.

This module is included under `api/`, so the pattern carries no leading slash and matches
`/api/dashboard`. There is no trailing-slash sibling and no write route: the two actions on the
screen are links and calls owned by `close` (spec §6).
"""

from django.urls import path

from . import views

urlpatterns = [
    path("dashboard", views.DashboardView.as_view(), name="dashboard"),
]
