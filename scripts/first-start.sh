#!/usr/bin/env bash
# first-start.sh — bring a fresh install up in one command (docs/ops/deployment.md §6).
#
#   scripts/first-start.sh [deployment-dir]
#
# The deployment directory defaults to the repository root (the directory above scripts/). The
# script runs, in the only order that works on an empty database:
#
#   1. the app image — built here when the source tree is present, or a refusal naming `docker load`
#   2. `docker compose up -d`, then waits only for the app container to be *running*
#   3. `manage.py migrate` — the container does not migrate on start (deployment.md §7, ADR 0029 §3)
#   4. `manage.py bootstrap-admin` — only when no active admin exists; it prompts on the terminal
#   5. waits for the app to report healthy, and says so when it does not
#
# Steps 3 and 4 run before the health wait on purpose: a migration needs the container running, not
# gunicorn answering, and on a slow first boot the health check can lag by minutes — gating on it
# left a fresh VM install unmigrated (the login page loaded, the sign-in POST answered an HTML 500).
#
# Safe to run again: an image already on the host is not rebuilt, migrate answers "No migrations
# to apply", and an existing admin is left alone.
#
# Deliberately not done here: backups, seed data, business information. deployment.md §6 has the
# next steps; cutover.md's Phase 1 is the day-zero sequence.
#
# `docker compose up -d` on its own stays plain on purpose: a restart must not change the schema,
# and an upgrade's `up -d` must not migrate before its dump (ADR 0029). A first start is the one
# moment the schema is meant to move, and this script is that moment.
set -euo pipefail

DIR="${1:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
cd "$DIR"

if [ ! -f compose.yaml ]; then
  echo "first-start: no compose.yaml in $DIR — pass the deployment directory as the argument" >&2
  exit 1
fi
if [ ! -f .env ]; then
  echo "first-start: no .env in $DIR" >&2
  echo "  cp .env.example .env, then fill DB_PASSWORD, DJANGO_SECRET_KEY and DJANGO_ALLOWED_HOSTS" >&2
  echo "  (deployment.md §3)" >&2
  exit 1
fi

IMAGE="$(sed -n 's/^ *image: *\(eixnpos\/app:[^ ]*\).*/\1/p' compose.yaml | head -n 1)"
if [ -z "$IMAGE" ]; then
  echo "first-start: compose.yaml does not pin an eixnpos/app:<tag> image" >&2
  exit 1
fi

if docker image inspect "$IMAGE" >/dev/null 2>&1; then
  echo "== image $IMAGE is on this host"
elif [ -f Dockerfile ]; then
  echo "== building $IMAGE (docker compose build)"
  docker compose build </dev/null
else
  echo "first-start: $IMAGE is not on this host and there is no Dockerfile here to build it." >&2
  echo "  Carry it in: docker load -i eixnpos-<version>-images.tar.gz, then run this again" >&2
  echo "  (deployment.md §5)" >&2
  exit 1
fi

echo "== docker compose up -d"
docker compose up -d </dev/null

container="$(docker compose ps -q app </dev/null | head -n 1)"
status=""
for _ in $(seq 1 60); do
  status="$(docker inspect --format '{{.State.Status}}' "$container" 2>/dev/null || true)"
  [ "$status" = "running" ] && break
  if [ "$status" = "exited" ] || [ "$status" = "dead" ]; then
    echo "first-start: the app container stopped:" >&2
    docker compose logs --tail 20 app >&2
    exit 1
  fi
  sleep 2
done
if [ "$status" != "running" ]; then
  echo "first-start: the app container did not start:" >&2
  docker compose logs --tail 20 app >&2
  exit 1
fi

echo "== migrate"
docker compose exec -T app python manage.py migrate --noinput </dev/null

# `</dev/null`: Django's `shell -c` still reads a line from stdin when one is there, and that line
# would be the operator's first answer to bootstrap-admin, swallowed by the check.
if docker compose exec -T app python manage.py shell -c "import sys
from eixnpos.apps.users import provisioning
sys.exit(0 if provisioning.active_admin_exists() else 1)" </dev/null >/dev/null 2>&1; then
  echo "== an active admin exists — bootstrap-admin skipped"
else
  echo "== bootstrap-admin — prompts for username, display name, password twice and a PIN"
  # A real terminal keeps its TTY, so the password is not echoed. Piped input has no TTY to
  # allocate, and without `-T` compose hands the command no stdin at all (EOF on the first prompt).
  if [ -t 0 ]; then
    docker compose exec app python manage.py bootstrap-admin
  else
    docker compose exec -T app python manage.py bootstrap-admin
  fi
fi

echo "== waiting for the app to report healthy"
state=""
for _ in $(seq 1 150); do
  state="$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$container" 2>/dev/null || true)"
  [ "$state" = "healthy" ] && break
  sleep 2
done
if [ "$state" != "healthy" ]; then
  echo "first-start: migrations are applied and the admin exists, but the app is not reporting" >&2
  echo "  healthy yet (state: $state). Check 'docker compose ps' and 'docker compose logs --tail 30 app'." >&2
  exit 1
fi

# The published port is whatever compose resolved — 8080 unless APP_PORT was exported in this shell
# (deployment.md §4). Ask compose rather than assuming, and fall back when it cannot answer.
PORT="$(docker compose port app 8000 </dev/null 2>/dev/null | sed 's/.*://' | head -n 1 || true)"
case "$PORT" in
  '' | *[!0-9]*) PORT=8080 ;;
esac

echo
echo "First start complete. Open http://<host>:$PORT, sign in, and complete Business info."
echo "Next: categories and the opening-stock CSV are cutover.md's Phase 1."
