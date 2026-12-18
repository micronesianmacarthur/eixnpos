#!/usr/bin/env bash
#
# mysql-dev.sh - the pinned MySQL image's own client, for a host that has none.
#
# The counterpart of scripts/mysqldump-dev.sh for the load: a restore runs `MYSQL_RESTORE_BIN`
# (default `mysql`), and the developer's machine has no client on PATH. This wrapper runs the
# client out of the pinned `db` image (mysql:8.4.13) - the same binary the deployed app image
# carries (ADR 0026 §4) - so a restore performed here is the one the shop would perform.
#
# --network host reaches a MySQL listening on the host's 127.0.0.1 (which is where the
# development database answers). That is a Linux-host convenience: Docker Desktop does not
# put the container on the host's network, so on macOS or Windows point MYSQL_RESTORE_BIN at
# a client installed there instead (or replace --network host with --add-host and the
# host.docker.internal address). Every argument the app passes is passed straight through.
#
# --env MYSQL_PWD is the app's own password channel (never argv, which is world-readable):
# `docker run` does not inherit the client's environment, so without this line the container
# would connect with no password at all. The name-only form copies the host's value in.
#
# The export directory is mounted read-only at the same path, because a load names its file
# (`SOURCE /…/dump.sql`, ADR 0033 §3) and the container can only open paths it can see. The
# runbook's db-container restore copies the dump in (`docker compose cp`); this mount is the
# dev-host equivalent, and it is only added when the directory is really there, so a missing
# one is the app's own loud refusal rather than a root-owned empty directory.
#
#   scripts/dev.sh sets MYSQL_RESTORE_BIN to this script when `mysqldump` is absent and docker
#   is present; set it yourself to use it without dev.sh (README "Backups on a dev machine").
#
set -euo pipefail

mount=()
if [[ -n "${BACKUP_EXPORT_DIR:-}" && -d "${BACKUP_EXPORT_DIR}" ]]; then
  mount=(--volume "${BACKUP_EXPORT_DIR}:${BACKUP_EXPORT_DIR}:ro")
fi

exec docker run --rm --network host --env MYSQL_PWD ${mount[@]+"${mount[@]}"} \
  --entrypoint mysql mysql:8.4.13 "$@"
