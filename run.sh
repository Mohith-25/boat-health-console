#!/usr/bin/env bash
# Start the whole Boat Health Console on this machine, without Docker (macOS / Linux).
# On Windows use run.ps1 (or run.cmd) instead.
#
#   ./run.sh            start everything and open the dashboard
#   ./run.sh --stop     stop a previous run whose terminal was closed
#   NO_BROWSER=1 ./run.sh      DB_PORT=5434 ./run.sh
#
# First run: creates .venv, installs Python and npm packages, creates a private PostgreSQL
# database in .local/pgdata. Later runs skip that. Ctrl+C stops everything; data is kept.
# Needs: Python 3.11+, Node.js 20+, PostgreSQL 14+ installed (the server need not be running).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOCAL="$ROOT/.local"; LOGS="$LOCAL/logs"; PGDATA="$LOCAL/pgdata"; PIDS="$LOCAL/pids.txt"
VENV_PY="$ROOT/.venv/bin/python"
DB_PORT="${DB_PORT:-5433}"
BACKEND_PORT=8000; SIM_PORT=9000; WEB_PORT=5173
mkdir -p "$LOGS"

say()  { printf '\033[36m==> %s\033[0m\n' "$*"; }
die()  { printf '\033[31mERROR: %s\033[0m\n' "$*" >&2; exit 1; }
tail_log() { for f in "$1" "$1.err"; do [ -s "$f" ] && { echo "---- last lines of $f"; tail -n 15 "$f"; }; done; return 0; }

find_pg_bin() {
  if command -v pg_ctl >/dev/null 2>&1; then dirname "$(command -v pg_ctl)"; return; fi
  local d
  d=$(ls -d /usr/lib/postgresql/*/bin /usr/pgsql-*/bin /opt/homebrew/opt/postgresql@*/bin \
            /usr/local/opt/postgresql@*/bin /opt/homebrew/opt/postgresql/bin /usr/local/opt/postgresql/bin \
            /Applications/Postgres.app/Contents/Versions/latest/bin 2>/dev/null | sort -V | tail -n 1 || true)
  [ -n "$d" ] && [ -x "$d/pg_ctl" ] && echo "$d"
}

hash_of() { cat "$@" | cksum | cut -d' ' -f1; }

stop_all() {
  if [ -f "$PIDS" ]; then
    while read -r pid; do kill "$pid" 2>/dev/null || true; done < "$PIDS"
    sleep 1
    while read -r pid; do kill -9 "$pid" 2>/dev/null || true; done < "$PIDS"
    rm -f "$PIDS"
  fi
  local pg; pg=$(find_pg_bin || true)
  if [ -n "$pg" ] && [ -f "$PGDATA/postmaster.pid" ]; then
    "$pg/pg_ctl" -D "$PGDATA" stop -m fast >/dev/null 2>&1 || true
  fi
}

port_busy() { (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null; }

wait_http() {  # name url pid timeout
  local name=$1 url=$2 pid=$3 deadline=$((SECONDS + $4))
  while [ $SECONDS -lt $deadline ]; do
    kill -0 "$pid" 2>/dev/null || { tail_log "$LOGS/$name.log"; die "$name exited during start-up. Log: .local/logs/$name.log"; }
    curl -fsS -o /dev/null --max-time 2 "$url" 2>/dev/null && return 0
    sleep 0.4
  done
  tail_log "$LOGS/$name.log"; die "$name did not answer at $url within $4 s."
}

start_svc() {  # name dir command...
  local name=$1 dir=$2; shift 2
  (cd "$dir" && exec "$@" >"$LOGS/$name.log" 2>"$LOGS/$name.log.err") &
  echo $! >> "$PIDS"
  LAST_PID=$!
}

if [ "${1:-}" = "--stop" ]; then say "Stopping a previous run"; stop_all; say "Stopped."; exit 0; fi

cleanup() { echo; say "Stopping all services and the database"; stop_all; say "Stopped. Data is kept in .local/pgdata."; }
[ -f "$PIDS" ] && { echo "    cleaning up processes from a previous run"; stop_all; }
trap cleanup EXIT
trap 'exit 130' INT TERM

# --- tools --------------------------------------------------------------------------------
PY=""
for c in python3 python; do
  if command -v "$c" >/dev/null 2>&1 && [ "$("$c" -c 'import sys; print(sys.version_info >= (3, 11))' 2>/dev/null)" = "True" ]; then PY=$c; break; fi
done
[ -n "$PY" ] || [ -x "$VENV_PY" ] || die "Python 3.11 or newer was not found."
command -v node >/dev/null 2>&1 && command -v npm >/dev/null 2>&1 || die "Node.js 20+ was not found."
command -v curl >/dev/null 2>&1 || die "curl was not found."
PG_BIN=$(find_pg_bin || true)
[ -n "$PG_BIN" ] || die "PostgreSQL was not found (install it; e.g. 'brew install postgresql@16' or 'apt install postgresql')."
for p in $BACKEND_PORT $SIM_PORT $WEB_PORT; do
  port_busy "$p" && die "Port $p is already in use. Close the program using it, or run ./run.sh --stop if it is a previous run."
done

# --- Python packages ------------------------------------------------------------------------
REQS=("$ROOT/backend/requirements.txt" "$ROOT/simulator/requirements.txt")
if [ ! -x "$VENV_PY" ]; then say "Creating the Python environment (.venv), first run only"; "$PY" -m venv "$ROOT/.venv"; fi
REQ_HASH=$(hash_of "${REQS[@]}")
if [ "$(cat "$LOCAL/python-packages.stamp" 2>/dev/null || true)" != "$REQ_HASH" ]; then
  say "Installing Python packages, first run or after requirements change"
  "$VENV_PY" -m pip install --disable-pip-version-check -q -r "${REQS[0]}" -r "${REQS[1]}"
  echo "$REQ_HASH" > "$LOCAL/python-packages.stamp"
fi

# --- npm packages ---------------------------------------------------------------------------
FRONT="$ROOT/frontend"; VITE_JS="$FRONT/node_modules/vite/bin/vite.js"
LOCK_HASH=$(hash_of "$FRONT/package-lock.json")
OLD_LOCK=$(cat "$LOCAL/npm-packages.stamp" 2>/dev/null || true)
if [ ! -f "$VITE_JS" ] || { [ -n "$OLD_LOCK" ] && [ "$OLD_LOCK" != "$LOCK_HASH" ]; }; then
  say "Installing dashboard packages (npm ci), first run or after package changes"
  (cd "$FRONT" && npm ci --no-audit --no-fund)
fi
echo "$LOCK_HASH" > "$LOCAL/npm-packages.stamp"

# --- PostgreSQL -----------------------------------------------------------------------------
if [ ! -f "$PGDATA/PG_VERSION" ]; then
  say "Creating a private PostgreSQL database in .local/pgdata, first run only"
  "$PG_BIN/initdb" -D "$PGDATA" -U boat -A trust -E UTF8 --locale=C >"$LOGS/initdb.log" 2>&1 || { tail_log "$LOGS/initdb.log"; die "initdb failed."; }
fi
say "Starting PostgreSQL on port $DB_PORT"
# Socket in /tmp: the default socket directory is often writable only by the postgres user.
"$PG_BIN/pg_ctl" -D "$PGDATA" -l "$LOGS/postgres.log" -w -t 30 \
  -o "-p $DB_PORT -k /tmp -c listen_addresses=localhost" start >"$LOGS/pg_start.log" 2>&1 \
  || { tail_log "$LOGS/postgres.log"; die "PostgreSQL did not start. If port $DB_PORT is taken: DB_PORT=5434 ./run.sh"; }
if [ "$("$PG_BIN/psql" -h localhost -p "$DB_PORT" -U boat -d postgres -tAc "select 1 from pg_database where datname='boat'" 2>/dev/null)" != "1" ]; then
  "$PG_BIN/createdb" -h localhost -p "$DB_PORT" -U boat boat
fi

# --- settings: .env overrides, otherwise local defaults ------------------------------------
INGEST_TOKEN="dev-ingest-token"; SIM_SEED="42"; JWT_SECRET=""
if [ -f "$ROOT/.env" ]; then
  while IFS='=' read -r k v; do
    case "$k" in JWT_SECRET|INGEST_TOKEN|SIM_SEED) v="${v%\"}"; v="${v#\"}"; printf -v "$k" '%s' "$v";; esac
  done < <(grep -E '^[A-Za-z_][A-Za-z0-9_]*=' "$ROOT/.env" | tr -d '\r')
fi
if [ -z "$JWT_SECRET" ]; then
  # One random secret kept in .local, so logins survive restarts and nothing guessable signs tokens.
  [ -f "$LOCAL/jwt_secret" ] || { od -An -tx1 -N32 /dev/urandom | tr -d ' \n' > "$LOCAL/jwt_secret"; }
  JWT_SECRET=$(cat "$LOCAL/jwt_secret")
fi
export DATABASE_URL="postgresql+psycopg://boat@localhost:$DB_PORT/boat" JWT_SECRET INGEST_TOKEN SIM_SEED \
       SIMULATOR_URL="http://127.0.0.1:$SIM_PORT" INGEST_URL="http://127.0.0.1:$BACKEND_PORT/ingest" \
       API_URL="http://127.0.0.1:$BACKEND_PORT" PYTHONUNBUFFERED=1

# --- services -------------------------------------------------------------------------------
say "Starting the backend"
start_svc backend "$ROOT/backend" "$VENV_PY" -m uvicorn app.main:app --host 127.0.0.1 --port $BACKEND_PORT
BACKEND_PID=$LAST_PID; wait_http backend "http://127.0.0.1:$BACKEND_PORT/health" $BACKEND_PID 60
say "Starting the boat simulator"
start_svc simulator "$ROOT/simulator" "$VENV_PY" -m uvicorn sim.main:app --host 127.0.0.1 --port $SIM_PORT --log-level warning
SIM_PID=$LAST_PID; wait_http simulator "http://127.0.0.1:$SIM_PORT/status" $SIM_PID 30
say "Starting the dashboard"
start_svc dashboard "$FRONT" node "$VITE_JS" --host 127.0.0.1 --port $WEB_PORT --strictPort
WEB_PID=$LAST_PID; wait_http dashboard "http://127.0.0.1:$WEB_PORT/" $WEB_PID 60

URL="http://localhost:$WEB_PORT"
printf '\n  \033[32mBoat Health Console is running\033[0m\n'
echo "  Dashboard : $URL"
echo "  API docs  : http://localhost:$BACKEND_PORT/docs"
echo "  Logins    : viewer / viewer123    operator / operator123"
echo "  Logs      : .local/logs/"
printf '  \033[33mStop      : Ctrl+C\033[0m\n\n'
if [ -z "${NO_BROWSER:-}" ]; then
  if command -v open >/dev/null 2>&1; then open "$URL"; elif command -v xdg-open >/dev/null 2>&1; then xdg-open "$URL" >/dev/null 2>&1 || true; fi
fi

# --- watch until Ctrl+C or a service dies ----------------------------------------------------
while true; do
  for entry in backend:$BACKEND_PID simulator:$SIM_PID dashboard:$WEB_PID; do
    kill -0 "${entry#*:}" 2>/dev/null || { tail_log "$LOGS/${entry%%:*}.log"; die "${entry%%:*} stopped unexpectedly."; }
  done
  sleep 2
done
