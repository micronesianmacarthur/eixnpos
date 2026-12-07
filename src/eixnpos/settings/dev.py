"""Development: DEBUG on, a fallback secret key, hosts open. Never used in the shop."""

from .base import *

DEBUG = True
SECRET_KEY = SECRET_KEY or "dev-only-insecure-key"
ALLOWED_HOSTS = ["*"]
