"""Development: DEBUG on, a fallback secret key, hosts open. Never used in the shop."""

from .base import *  # noqa: F403

DEBUG = True
SECRET_KEY = SECRET_KEY or "dev-only-insecure-key"  # noqa: F405
ALLOWED_HOSTS = ["*"]
