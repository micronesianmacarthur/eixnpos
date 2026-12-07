"""Development: DEBUG on, a fallback secret key, hosts open. Never used in the shop."""

from .base import *

DEBUG = True  # dev is DEBUG regardless of the environment
SECRET_KEY = SECRET_KEY or "dev-only-insecure-key"
ALLOWED_HOSTS = ["*"]
