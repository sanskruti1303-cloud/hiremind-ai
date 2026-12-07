#!/usr/bin/env bash
# Manage the project-local MySQL server used for development (default port 3307).
#
#   scripts/mysql_local.sh start     start in the background (creates the data dir once)
#   scripts/mysql_local.sh stop      stop the server cleanly
#   scripts/mysql_local.sh status    report whether it accepts connections
#
# The data directory, socket, log and pid file all live under instance/ and are
# deliberately outside the schema migrations, so pulling code never touches data.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${MYSQL_PORT:-3307}"
DATADIR="$ROOT/instance/mysql-data"
SOCKET="$ROOT/instance/mysql.sock"
PIDFILE="$ROOT/instance/mysql.pid"
LOGFILE="$ROOT/instance/mysql-error.log"

if [[ -x "$(brew --prefix mysql 2>/dev/null)/bin/mysqld" ]]; then
  MYSQL_BIN="$(brew --prefix mysql)/bin"
elif command -v mysqld >/dev/null 2>&1; then
  MYSQL_BIN="$(dirname "$(command -v mysqld)")"
else
  echo "MySQL server binaries were not found. Install them with: brew install mysql" >&2
  exit 1
fi

port_is_open() {
  python3 - "$PORT" <<'PY'
import socket, sys
port = int(sys.argv[1])
with socket.socket() as probe:
    probe.settimeout(1.0)
    sys.exit(0 if probe.connect_ex(("127.0.0.1", port)) == 0 else 1)
PY
}

start() {
  if port_is_open; then
    echo "MySQL is already accepting connections on 127.0.0.1:$PORT"
    return
  fi
  mkdir -p "$ROOT/instance"
  if [[ ! -d "$DATADIR/mysql" ]]; then
    echo "Initializing a new MySQL data directory at $DATADIR"
    "$MYSQL_BIN/mysqld" --no-defaults --initialize-insecure \
      --basedir="$MYSQL_BIN/.." --datadir="$DATADIR" --log-error="$LOGFILE"
  fi
  "$MYSQL_BIN/mysqld" --no-defaults \
    --basedir="$MYSQL_BIN/.." \
    --datadir="$DATADIR" \
    --socket="$SOCKET" \
    --pid-file="$PIDFILE" \
    --log-error="$LOGFILE" \
    --port="$PORT" --bind-address=127.0.0.1 --mysqlx=0 --daemonize
  for _ in $(seq 1 30); do
    if port_is_open; then
      echo "MySQL is ready on 127.0.0.1:$PORT (data: $DATADIR)"
      return
    fi
    sleep 1
  done
  echo "MySQL did not start; see $LOGFILE" >&2
  exit 1
}

stop() {
  if [[ -f "$PIDFILE" ]]; then
    local pid
    pid="$(cat "$PIDFILE")"
    if kill -0 "$pid" 2>/dev/null; then
      kill "$pid"
      for _ in $(seq 1 20); do
        kill -0 "$pid" 2>/dev/null || break
        sleep 1
      done
      echo "Stopped MySQL (pid $pid)"
      return
    fi
  fi
  echo "MySQL does not appear to be running from $PIDFILE"
}

status() {
  if port_is_open; then
    echo "MySQL is accepting connections on 127.0.0.1:$PORT"
  else
    echo "MySQL is not reachable on 127.0.0.1:$PORT"
    exit 1
  fi
}

case "${1:-start}" in
  start) start ;;
  stop) stop ;;
  status) status ;;
  *) echo "Usage: $0 {start|stop|status}" >&2; exit 2 ;;
esac
