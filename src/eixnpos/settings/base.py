"""Settings shared by every environment (docs/spec/README.md §4-§7)."""

import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent.parent.parent
# dev convenience; on the shop host these come from compose (ADR 0028)
load_dotenv(BASE_DIR / ".env")

DEBUG = os.environ.get("DJANGO_DEBUG", "0") == "1"

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "")

ALLOWED_HOSTS = [h for h in os.environ.get("DJANGO_ALLOWED_HOSTS", "").split(",") if h]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    # The shared kernel owns NumberSequence and its migrations, but is not a feature app.
    "eixnpos.core",
    # apps are added here as they are built, in the order of docs/spec/README.md §9.
    "eixnpos.apps.users",
    # Second in the build order: everything reads its timezone, currency and tax rates.
    "eixnpos.apps.app_settings",
    # Third: inventory and customers point at a supplier, so it must exist before they migrate.
    "eixnpos.apps.suppliers",
    # Fourth: the catalogue points at a supplier and an App Settings tax category (§1).
    "eixnpos.apps.inventory",
    # Fifth: sales, inventory settlement and close all point at a customer (§9).
    "eixnpos.apps.customers",
    # Sixth: the sale points at a customer and its lines at inventory products (§1).
    "eixnpos.apps.sales",
    # Seventh: the close register's record points at a trading session, and it is the only path
    # from OPEN to POSTED (ADR 0007, §9).
    "eixnpos.apps.close",
    # Eighth and last: the dashboard owns no tables, it only reads the apps above (§9).
    "eixnpos.apps.dashboard",
]

# The custom user model ships in the users app's first migration — a now-or-never decision
# (ADR 0001, docs/spec/README.md §9).
AUTH_USER_MODEL = "users.User"

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    # Serves the collected SPA assets from this same container, hashed and cached for a year; there
    # is no second web server in v1 (ADR 0014 §4).
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    # The restore's gate, before the session gates and after authentication (ADR 0033 §2): while a
    # dump is being loaded the shop answers one maintenance sentence instead of trading into a
    # database that is being replaced, and the session rules do not get to answer first.
    "eixnpos.middleware.MaintenanceModeMiddleware",
    # The session gates run after authentication (they read request.user) and before the views:
    # no session is a 401/redirect, a 12-hour-old session ends, and the forced-change flag
    # blocks every other route (users.md §3, PRD §3.6).
    "eixnpos.apps.users.middleware.SessionPolicyMiddleware",
    "eixnpos.apps.users.middleware.MustChangePasswordMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    # Last in the list, so it also stamps the HTML that a redirect or 404 handler produced.
    "eixnpos.middleware.ContentSecurityPolicyMiddleware",
]

ROOT_URLCONF = "eixnpos.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "eixnpos.wsgi.application"
ASGI_APPLICATION = "eixnpos.asgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.mysql",
        "NAME": os.environ.get("DB_NAME", "eixnpos"),
        "USER": os.environ.get("DB_USER", "eixnpos"),
        "PASSWORD": os.environ.get("DB_PASSWORD", ""),
        "HOST": os.environ.get("DB_HOST", "127.0.0.1"),
        "PORT": os.environ.get("DB_PORT", "3306"),
        "OPTIONS": {"charset": "utf8mb4"},
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 8},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"  # every timestamp is stored UTC (base.md "Time conventions")
USE_I18N = False  # English only in v1
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

# The SPA, built by Vite and served from `staticfiles` on this origin (ADR 0014 §4,
# deployment.md §5):
#   * `web/dist` is a staticfiles source, so `collectstatic` in the image build collects the shell
#     and its hashed assets into STATIC_ROOT;
#   * `SPA_INDEX_FILE` is the collected shell the fallback view returns for every client route.
# Vite hashes its own filenames, so the plain storage is the right one: a manifest storage would
# rewrite the hashed paths out from under index.html.
SPA_DIST = BASE_DIR / "web" / "dist"
if SPA_DIST.is_dir():
    STATICFILES_DIRS = [SPA_DIST]
SPA_INDEX_FILE = Path(os.environ.get("SPA_INDEX_FILE") or STATIC_ROOT / "index.html")

STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}

# Vite's asset names carry a content hash, so a year of caching is safe; the shell itself is sent
# `no-cache` by the fallback view.
WHITENOISE_MAX_AGE = 0 if DEBUG else 60 * 60 * 24 * 365

# Uploaded files (today: the business logo) live on local disk so they render offline (PRD §1).
# The directory is gitignored; tests override it with a temporary one.
MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"

# Backups (close spec §6). The dump runs inside this container, which carries the MySQL client
# (ADR 0026 §4), and is written to the export volume the deployment maps to the host
# (`/export` in the container, `<deployment-dir>/export` on the host — docs/ops/deployment.md
# §3, ADR 0030). Both are environment facts of a deployment, not code, so both are overridable
# from the environment and the defaults are the runbook's.
MYSQLDUMP_BIN = os.environ.get("MYSQLDUMP_BIN", "mysqldump")
#: The client a restore loads a dump with (ADR 0026 §4, ADR 0033 §3): the client that can dump is
#: the client that can load, so one prerequisite in the image covers both directions.
MYSQL_RESTORE_BIN = os.environ.get("MYSQL_RESTORE_BIN", "mysql")
BACKUP_EXPORT_DIR = os.environ.get("BACKUP_EXPORT_DIR", "/export")
#: The restore's maintenance flag and its outcome, as one JSON file (ADR 0033 §2). It sits on the
#: export volume rather than in a table because the database is exactly what a restore replaces;
#: `close.maintenance` owns the file and `eixnpos.middleware` reads it on every request.
MAINTENANCE_STATE_FILE = os.environ.get("MAINTENANCE_STATE_FILE", "/export/.restore.json")

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = False  # no TLS on the shop LAN (ADR 0027); moves with the origin
CSRF_COOKIE_SECURE = False
X_FRAME_OPTIONS = "DENY"

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["rest_framework.authentication.SessionAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "EXCEPTION_HANDLER": "eixnpos.core.errors.exception_handler",
}
