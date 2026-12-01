#!/usr/bin/env bash
# Provision the throwaway live backend used by QE's real-stack e2e probes
# (frontend/tests/on-account-limit-live.spec.ts).
#
# Creates a fresh SQLite database (settings: backend/config/settings_live_qe.py),
# migrates it, and seeds:
#   - admin   qe_live_admin   / password EIXNPOS_LIVE_QE_ADMIN_PASSWORD
#             (default 'Qe-live!2026-pos', role admin)
#   - cashier qe_live_cashier / password EIXNPOS_LIVE_QE_CASHIER_PASSWORD
#             (default 'Qe-cash!2026-pos', role cashier)
#   - BusinessInfo marked complete so the app guards let the pages render.
#
# Usage:
#   scripts/provision_live_qe.sh                     # seed ./backend/live_qe.sqlite3
#   EIXNPOS_LIVE_QE_DB=/tmp/live.sqlite3 scripts/provision_live_qe.sh
#
# Then start the server and run the spec:
#   DJANGO_SETTINGS_MODULE=config.settings_live_qe \
#     EIXNPOS_LIVE_QE_DB=... python backend/manage.py runserver 127.0.0.1:8001
#   cd frontend && EIXNPOS_LIVE_QE_PASSWORD=... EIXNPOS_LIVE_QE_CASHIER_PASSWORD=... \
#     npx playwright test tests/on-account-limit-live.spec.ts
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BACKEND="$ROOT/backend"
DB="${EIXNPOS_LIVE_QE_DB:-$BACKEND/live_qe.sqlite3}"
ADMIN_USER="${EIXNPOS_LIVE_QE_USER:-qe_live_admin}"
ADMIN_PASSWORD="${EIXNPOS_LIVE_QE_PASSWORD:-Qe-live!2026-pos}"
CASHIER_USER="${EIXNPOS_LIVE_QE_CASHIER:-qe_live_cashier}"
CASHIER_PASSWORD="${EIXNPOS_LIVE_QE_CASHIER_PASSWORD:-Qe-cash!2026-pos}"

export DJANGO_SETTINGS_MODULE=config.settings_live_qe
export EIXNPOS_LIVE_QE_DB="$DB"

rm -f "$DB"

cd "$BACKEND"
uv run python manage.py migrate --noinput

export DJANGO_SUPERUSER_USERNAME="$ADMIN_USER"
export DJANGO_SUPERUSER_EMAIL='qe@live.test'
export DJANGO_SUPERUSER_PASSWORD="$ADMIN_PASSWORD"
uv run python manage.py createsuperuser --noinput

uv run python manage.py shell -c "
from django.contrib.auth import get_user_model
from business.models import BusinessInfo
User = get_user_model()
admin = User.objects.get(username='$ADMIN_USER')
admin.role = 'admin'
admin.must_change_password = False
admin.save()
if not User.objects.filter(username='$CASHIER_USER').exists():
    User.objects.create_user(username='$CASHIER_USER', password='$CASHIER_PASSWORD', role='cashier', must_change_password=False)
bi = BusinessInfo.get()
bi.company_name = 'QE Live Store'
bi.phone = '555-0199'
bi.email = 'store@qe.live'
bi.save()
assert bi.is_complete(), 'BusinessInfo must be complete for the app guards'
print('provisioned', '$DB')
"
