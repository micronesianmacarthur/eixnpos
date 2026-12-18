#!/bin/sh
# The container's start path (docs/ops/deployment.md §5, ADR 0034 §6).
#
# collectstatic → gunicorn, and nothing else. It does not migrate: migrations are an explicit step
# of a first start (deployment.md §6), a deploy and an upgrade, so a restart can never change the
# schema and an upgrade's `up -d` cannot apply a migration before the dump that guards it
# (deployment.md §7, ADR 0029 §3). Do not put a `migrate` step back here.
#
# With no way to skip a step, `set -e` means a failed collectstatic stops the container rather than
# serving without its static files. The server is `exec`'d, so gunicorn is this container's process
# and receives Docker's signals.
#
# Nothing here reads a secret: the image carries no default for one (ADR 0028) and the environment
# arrives from compose's `.env`.
set -eu

APP_DIR="${APP_DIR:-/app}"
# The image's virtualenv, where `uv sync` put both Django and gunicorn.
PATH="$APP_DIR/.venv/bin:$PATH"
export PATH
cd "$APP_DIR"

python manage.py collectstatic --noinput

# Three sync workers (ADR 0034 §2), overridable for a shop host with more cores. A hung request is
# killed by the worker timeout rather than holding a worker through the trading day (ADR 0034 §5).
# Logs go to stdout/stderr, which is where `docker compose logs` looks (deployment.md §8).
exec gunicorn eixnpos.wsgi:application \
    --bind 0.0.0.0:8000 \
    --worker-class sync \
    --workers "${GUNICORN_WORKERS:-3}" \
    --timeout 120 \
    --graceful-timeout 30 \
    --access-logfile - \
    --error-logfile -
