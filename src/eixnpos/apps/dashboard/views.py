"""The dashboard's API: one read route, no writes (dashboard spec §1, §6).

The view does the three things every view in this project does: it authorises the caller, it
asks the service for what happened, and it shapes the answer. It decides no figure — every card
comes from `dashboard.services`, which in turn calls the apps that own the data.

There is no second verb on the path. Closing the register and running or exporting a backup are
`close`'s routes (§6); this endpoint answers `GET` and DRF's own 405 answers everything else.
Every role may read, cashier included: the screen is read-only, so nothing here is hidden per
role (PRD "Users and permissions").
"""

from __future__ import annotations

from rest_framework.response import Response
from rest_framework.views import APIView

from eixnpos.core.auth import require_role

from . import serializers, services


class DashboardView(APIView):
    """GET `/api/dashboard` — every card in one read (§1, decision D1).

    `Cache-Control: no-store` is set once here: the open session's figures change with every
    sale, so a cached dashboard is a wrong one (decision D5).
    """

    def get(self, request):
        require_role(request.user)
        return Response(serializers.DashboardSerializer(services.build()).data)

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "no-store"
        return response
