#!/usr/bin/env bash
#
# mysqldump-dev.sh - the pinned MySQL image's own client, for a host that has none.
#
# The developer's machine runs the app straight from the repository (`uv run python
# manage.py runserver`) and carries no MySQL client, so `MYSQLDUMP_BIN=mysqldump` fails
# with "could not run 'mysqldump': ... No such file or directory". This wrapper runs the
# client out of the pinned `db` image (mysql:8.4.13) instead - the same binary the deployed
# app image carries (ADR 0026 §4) - so a dump taken here goes through the same client, with
# the same flags, as one taken in the shop.
#
# --network host reaches a MySQL listening on the host's 127.0.0.1 (which is where the
# development database answers). That is a Linux-host convenience: Docker Desktop does not
# put the container on the host's network, so on macOS or Windows point MYSQLDUMP_BIN at a
# client installed there instead (or replace --network host with --add-host and the
# host.docker.internal address). Every argument the app passes is passed straight through.
#
# --env MYSQL_PWD is the app's own password channel (never argv, which is world-readable):
# `docker run` does not inherit the client's environment, so without this line the container
# would connect with no password at all. The name-only form copies the host's value in.
#
#   scripts/dev.sh sets MYSQLDUMP_BIN to this script when `mysqldump` is absent and docker
#   is present; set it yourself to use it without dev.sh (README "Backups on a dev machine").
#
set -euo pipefail

exec docker run --rm --network host --env MYSQL_PWD --entrypoint mysqldump mysql:8.4.13 "$@"
