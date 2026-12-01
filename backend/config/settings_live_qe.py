"""Live-server settings for QE's real-stack end-to-end probes.

Same behaviour as ``config.settings`` but pointed at a throwaway SQLite file
so a live ``runserver`` can be driven against a fresh database without
touching the developer database. Mirrors the ``tests/settings_pg.py`` pattern
(an override module, not a settings fork).

Usage::

    DJANGO_SETTINGS_MODULE=config.settings_live_qe \
        EIXNPOS_LIVE_QE_DB=/tmp/live_qe.sqlite3 \
        python manage.py migrate --noinput
"""

import os
from pathlib import Path

from config.settings import *  # noqa: F401,F403
from config.settings import BASE_DIR

_DB_PATH = Path(
    os.environ.get('EIXNPOS_LIVE_QE_DB', str(BASE_DIR / 'live_qe.sqlite3'))
)

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': str(_DB_PATH),
    }
}

# The live probe drives the built frontend from the Playwright preview server
# (:4173) while Django answers on another port, so the preview origin must be
# trusted for the CSRF check on every POST/PATCH/PUT the browser sends.
CSRF_TRUSTED_ORIGINS = list(CSRF_TRUSTED_ORIGINS) + [
    'http://127.0.0.1:4173',
    'http://localhost:4173',
]
