"""Development: DEBUG on, a fallback secret key, hosts open. Never used in the shop."""

from .base import *

DEBUG = True  # dev is DEBUG regardless of the environment
SECRET_KEY = SECRET_KEY or "dev-only-insecure-key"
ALLOWED_HOSTS = ["*"]

# Test-only app carrying a concrete AuditBase subclass so the §5 append-only and admin rules
# run against a real migrated table. It lives under tests/ and is never installed in prod.
INSTALLED_APPS = [*INSTALLED_APPS, "tests.auditapp"]
