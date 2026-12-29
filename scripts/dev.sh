#!/usr/bin/env bash
#
# dev.sh - start the eixnpos development servers, each in its own terminal.
#
#   backend : uv run python manage.py runserver   -> http://127.0.0.1:8000
#   frontend: npm run dev (in ./web)              -> http://127.0.0.1:5173
#
# Vite proxies /api, /admin, /media and /healthz to Django on :8000, so the
# browser talks to one origin (:5173) exactly as it does in the deployed image.
#
# Both servers are launched in separate terminal windows, so each keeps its
# own logs and can be restarted independently. This script returns as soon as
# they are started.
#
# Each server runs under a small supervisor inside its terminal: the server is
# put in its own process group, and when the terminal closes (SIGHUP) or you
# press Ctrl+C the whole group is sent SIGTERM and then SIGKILL. That stops
# Django's autoreloader and Vite/esbuild being orphaned and frees the port,
# even if a server ignores SIGHUP.
#
# Prerequisites (see README "Develop"): `uv sync`, `.env` copied from
# `.env.example`, and Node >= 22. If web/node_modules is missing this script
# runs `npm ci` first.
#
# If no terminal emulator can be found, both servers run in the background of
# this script instead, which then waits until Ctrl+C.
#
set -euo pipefail

SELF="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)/${BASH_SOURCE[0]##*/}"
ROOT="$(cd -- "$(dirname -- "$SELF")/.." && pwd)"

# --- backups: give the host a client and somewhere to write ----------------
#
# The app can run straight from the host, where there is no MySQL client on PATH and no
# /export on the filesystem: a backup there fails with "could not run 'mysqldump'".
# When docker is present the wrappers in scripts/ run the pinned image's own client
# (ADR 0026 §4) and backups use the existing BACKUP_EXPORT_DIR (from the caller's
# environment or .env), defaulting to ./export when unset. Nothing here overwrites
# a value that is already set.
configure_backups() {
  local note=""
  if ! command -v mysqldump >/dev/null 2>&1 && command -v docker >/dev/null 2>&1; then
    if [[ -z "${MYSQLDUMP_BIN:-}" ]]; then
      MYSQLDUMP_BIN="$ROOT/scripts/mysqldump-dev.sh"
      note="no mysqldump on PATH; using the pinned image's client $MYSQLDUMP_BIN"
    fi
    MYSQL_RESTORE_BIN="${MYSQL_RESTORE_BIN:-$ROOT/scripts/mysql-dev.sh}"
    export MYSQLDUMP_BIN MYSQL_RESTORE_BIN
  fi
  if [[ -z "${BACKUP_EXPORT_DIR:-}" && -f "$ROOT/.env" ]]; then
    local env_export_dir
    env_export_dir="$(grep -E '^BACKUP_EXPORT_DIR=' "$ROOT/.env" | tail -n1 | cut -d= -f2- || true)"
    if [[ "$env_export_dir" == \"*\" ]]; then
      env_export_dir="${env_export_dir#\"}"
      env_export_dir="${env_export_dir%\"}"
    elif [[ "$env_export_dir" == \'*\' ]]; then
      env_export_dir="${env_export_dir#\'}"
      env_export_dir="${env_export_dir%\'}"
    else
      env_export_dir="${env_export_dir%%[[:space:]]#*}"
      env_export_dir="${env_export_dir%"${env_export_dir##*[![:space:]]}"}"
      env_export_dir="${env_export_dir#"${env_export_dir%%[![:space:]]*}"}"
    fi
    if [[ -n "$env_export_dir" ]]; then
      BACKUP_EXPORT_DIR="$env_export_dir"
      export BACKUP_EXPORT_DIR
    fi
  fi
  if [[ -z "${BACKUP_EXPORT_DIR:-}" ]]; then
    BACKUP_EXPORT_DIR="$ROOT/export"
    export BACKUP_EXPORT_DIR
    mkdir -p "$BACKUP_EXPORT_DIR"
  fi
  if [[ -z "$note" && -n "${MYSQLDUMP_BIN:-}" ]]; then
    note="using MYSQLDUMP_BIN=$MYSQLDUMP_BIN"
  fi
  if [[ -z "$note" ]] && command -v mysqldump >/dev/null 2>&1; then
    note="using mysqldump on PATH"
  fi
  if [[ -n "$note" ]]; then
    echo "==> backups: $note; dumps land in $BACKUP_EXPORT_DIR"
  else
    echo "!!  backups: no mysqldump on PATH and no docker; set MYSQLDUMP_BIN or the dump will fail." >&2
  fi
}

usage() {
  cat <<'EOF'
Start the eixnpos development servers, each in its own terminal.

  backend : uv run python manage.py runserver   -> http://127.0.0.1:8000
  frontend: npm run dev (in ./web)              -> http://127.0.0.1:5173

Usage:
  scripts/dev.sh                 start both
  scripts/dev.sh --backend-only  start only Django
  scripts/dev.sh --frontend-only start only Vite
EOF
}

# --- supervise one server (runs inside its own terminal) -------------------

# run_supervised <label> <command...>
# Runs the command in its own process group and makes sure the entire group is
# torn down when this shell gets a signal or exits.
run_supervised() {
  local label="$1"; shift

  # Own process group + session, so the whole tree (reloader, node, esbuild)
  # can be signalled as one unit and is not killed behind our back by the
  # terminal's SIGHUP before we get to clean up.
  if command -v setsid >/dev/null 2>&1; then
    setsid "$@" &
  else
    set -m
    "$@" &
    set +m
  fi
  local pid=$!

  cleanup() {
    trap - HUP INT TERM EXIT
    [[ -n "$pid" ]] || return 0
    kill -TERM -- "-$pid" 2>/dev/null || kill -TERM "$pid" 2>/dev/null || true
    local i=0
    while [ "$i" -lt 25 ] && kill -0 -- "-$pid" 2>/dev/null; do
      sleep 0.2
      i=$((i + 1))
    done
    kill -KILL -- "-$pid" 2>/dev/null || true
    wait "$pid" 2>/dev/null || true
  }
  trap 'cleanup; exit 143' HUP INT TERM
  trap cleanup EXIT

  local status=0
  wait "$pid" || status=$?
  trap - HUP INT TERM EXIT

  if (( status != 0 )); then
    echo
    echo "$label exited with status $status"
    read -rp "Press Enter to close..." _ || true
  fi
}

# serve <backend|frontend> - entry point used inside each terminal.
serve() {
  local which="${1:-}" dir cmd
  case "$which" in
    backend)  dir="$ROOT";      cmd=(uv run python manage.py runserver) ;;
    frontend) dir="$ROOT/web";  cmd=(npm run dev) ;;
    *) echo "dev.sh: unknown server '$which'" >&2; return 2 ;;
  esac
  cd "$dir" || return 1
  run_supervised "$which" "${cmd[@]}"
}

# --- terminal launchers ----------------------------------------------------

detect_launcher() {
  local c
  for c in omarchy-launch-terminal xdg-terminal-exec foot kitty ghostty \
           alacritty gnome-terminal konsole xterm; do
    command -v "$c" >/dev/null 2>&1 && { printf '%s' "$c"; return 0; }
  done
  return 1
}

# Detach a GUI launcher so it survives this script exiting and does not block
# the next launch (xdg-terminal-exec/foot run in the foreground otherwise).
detach() {
  if command -v setsid >/dev/null 2>&1; then
    setsid "$@" &
  else
    "$@" &
  fi
}

# new_terminal <launcher> <backend|frontend>
new_terminal() {
  local launcher="$1" label="$2"
  local inner="exec bash $(printf '%q' "$SELF") --_serve $(printf '%q' "$label")"
  case "$launcher" in
    omarchy-launch-terminal) detach omarchy-launch-terminal bash -lc "$inner" ;;
    xdg-terminal-exec)       detach xdg-terminal-exec --title="$label" bash -lc "$inner" ;;
    foot)                    detach foot -e bash -lc "$inner" ;;
    kitty)                   detach kitty bash -lc "$inner" ;;
    ghostty)                 detach ghostty -e bash -lc "$inner" ;;
    alacritty)               detach alacritty -e bash -lc "$inner" ;;
    gnome-terminal)          detach gnome-terminal -- bash -lc "$inner" ;;
    konsole)                 detach konsole -e bash -lc "$inner" ;;
    xterm)                   detach xterm -e bash -lc "$inner" ;;
  esac
}

# --- entry point -----------------------------------------------------------

main() {
  case "${1:-}" in
    --_serve) serve "${2:-}"; return $? ;;
    -h|--help) usage; return 0 ;;
  esac

  local run_backend=1 run_frontend=1
  case "${1:-}" in
    "") ;;
    --backend-only)  run_frontend=0 ;;
    --frontend-only) run_backend=0 ;;
    *) echo "dev.sh: unknown option: $1" >&2; usage >&2; return 2 ;;
  esac

  # --- preflight -----------------------------------------------------------
  if (( run_backend )); then
    command -v uv >/dev/null 2>&1 || { echo "dev.sh: 'uv' not found on PATH" >&2; return 1; }
    if [[ ! -f "$ROOT/.env" ]]; then
      echo "!!  No .env found; copy .env.example to .env and set the DB values." >&2
    fi
    configure_backups
  fi

  if (( run_frontend )); then
    command -v npm >/dev/null 2>&1 || { echo "dev.sh: 'npm' not found on PATH" >&2; return 1; }
    if [[ ! -d "$ROOT/web/node_modules" ]]; then
      echo "==> web: node_modules missing, installing dependencies"
      ( cd "$ROOT/web" && { [[ -f package-lock.json ]] && npm ci || npm install; } )
    fi
  fi

  if launcher=$(detect_launcher); then
    (( run_backend ))  && new_terminal "$launcher" backend
    (( run_frontend )) && new_terminal "$launcher" frontend
    echo "==> started servers in separate terminals (launcher: $launcher)"
    return 0
  fi

  # --- fallback: no terminal emulator, run both in the background ----------
  echo "!!  No terminal emulator found; starting servers in the background." >&2
  echo "!!  Logs: $ROOT/.dev-backend.log  $ROOT/.dev-frontend.log" >&2

  local backend_pid="" frontend_pid=""
  cleanup() {
    local p
    for p in ${backend_pid:-} ${frontend_pid:-}; do
      kill -TERM "$p" 2>/dev/null || true   # each --_serve shell tears down its own group
    done
  }
  trap cleanup EXIT INT TERM

  if (( run_backend )); then
    bash "$SELF" --_serve backend  >"$ROOT/.dev-backend.log"  2>&1 &
    backend_pid=$!
  fi
  if (( run_frontend )); then
    bash "$SELF" --_serve frontend >"$ROOT/.dev-frontend.log" 2>&1 &
    frontend_pid=$!
  fi

  echo "==> running in the background; press Ctrl+C to stop."
  wait
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  main "$@"
fi
