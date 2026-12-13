#!/usr/bin/env bash
# ProcLite one-click management script: start | stop | restart | status
# Environment overrides: HOST (default 0.0.0.0), PORT (default 19090),
# PYTHON (explicit interpreter path).
set -u

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
if [ -d "$SCRIPT_DIR/proclite" ]; then
    APP_DIR="$SCRIPT_DIR"
elif [ -d "$SCRIPT_DIR/../proclite" ]; then
    APP_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
else
    APP_DIR="$SCRIPT_DIR"
fi
cd "$APP_DIR" || exit 1
HOST="${HOST:-0.0.0.0}"
PORT="${PORT:-19090}"
DATA_DIR="$APP_DIR/data"
LOG_DIR="$APP_DIR/logs"
PID_FILE="$LOG_DIR/proclite.pid"
LOG_FILE="$LOG_DIR/server.log"

info() { printf '[ProcLite] %s\n' "$*"; }
fail() { printf '[ProcLite] ERROR: %s\n' "$*" >&2; exit 1; }

# Pick an interpreter: $PYTHON > bundled runtime/<arch>/bin/python3 > python3 on PATH.
detect_python() {
    if [ -n "${PYTHON:-}" ]; then
        PY="$PYTHON"
        return
    fi
    local arch
    arch="$(uname -m)"
    if [ -x "$APP_DIR/runtime/$arch/bin/python3" ]; then
        PY="$APP_DIR/runtime/$arch/bin/python3"
    else
        PY="$(command -v python3 || true)"
    fi
}

read_pid() {
    if [ -f "$PID_FILE" ]; then
        tr -cd '0-9' < "$PID_FILE"
    fi
}

is_running() {
    local pid
    pid="$(read_pid)"
    [ -n "$pid" ] || return 1
    kill -0 "$pid" 2>/dev/null || return 1
    # Guard against PID reuse: the process must be our proclite.server.
    if [ -r "/proc/$pid/cmdline" ]; then
        tr '\0' ' ' < "/proc/$pid/cmdline" | grep -qE "proclite\.server|server\.py" || return 1
    fi
    return 0
}

port_in_use() {
    "$PY" - "$HOST" "$PORT" <<'EOF'
import socket, sys
host = sys.argv[1]
probe = "127.0.0.1" if host in ("0.0.0.0", "") else host
s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
s.settimeout(0.5)
try:
    in_use = s.connect_ex((probe, int(sys.argv[2]))) == 0
finally:
    s.close()
sys.exit(0 if in_use else 1)
EOF
}

detect_ip() {
    local ip=""
    if command -v hostname >/dev/null 2>&1; then
        ip="$(hostname -I 2>/dev/null | awk '{print $1}')"
    fi
    if [ -z "$ip" ]; then
        # Read the primary IPv4 address straight from the kernel route table (no packets sent).
        ip="$("$PY" - <<'EOF'
import re
try:
    with open("/proc/net/fib_trie") as fh:
        text = fh.read()
    found = ""
    candidates = re.findall(r"\|-- (\d+\.\d+\.\d+\.\d+)\n\s+/32 host LOCAL", text)
    for c in candidates:
        if not c.startswith("127."):
            found = c
            break
    print(found)
except Exception:
    print("")
EOF
)"
    fi
    [ -n "$ip" ] || ip="127.0.0.1"
    printf '%s' "$ip"
}

preflight() {
    [ -r /proc/stat ] || fail "/proc/stat not found: ProcLite must run on Linux"
    info "architecture: $(uname -m)"
    detect_python
    [ -n "$PY" ] || fail "python3 not found (install Python >= 3.8 or set PYTHON=/path/to/python3)"
    "$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)' \
        || fail "Python >= 3.8 required, found: $("$PY" -V 2>&1)"
    info "python: $PY ($("$PY" -V 2>&1))"
    "$PY" -c 'import sqlite3' 2>/dev/null || fail "Python standard library module sqlite3 is unavailable"
    info "sqlite3: $("$PY" -c 'import sqlite3; print(sqlite3.sqlite_version)')"
    mkdir -p "$DATA_DIR" "$LOG_DIR" || fail "cannot create data/ or logs/"
}

do_start() {
    preflight
    if is_running; then
        fail "already running (pid $(read_pid)); use '$0 status' or '$0 restart'"
    fi
    rm -f "$PID_FILE"
    if port_in_use; then
        fail "port $PORT is already in use; choose another with PORT=xxxx $0 start"
    fi
    nohup "$PY" -m proclite.server --host "$HOST" --port "$PORT" >> "$LOG_FILE" 2>&1 < /dev/null &
    local pid=$!
    echo "$pid" > "$PID_FILE"
    local i
    for i in $(seq 1 50); do
        if ! kill -0 "$pid" 2>/dev/null; then
            rm -f "$PID_FILE"
            tail -n 20 "$LOG_FILE" >&2
            fail "server exited during startup, see $LOG_FILE"
        fi
        if port_in_use; then
            info "started, pid $pid"
            if [ "$HOST" = "0.0.0.0" ]; then
                info "access: http://$(detect_ip):$PORT"
            else
                info "access: http://$HOST:$PORT"
            fi
            info "log: $LOG_FILE"
            return 0
        fi
        sleep 0.2
    done
    kill "$pid" 2>/dev/null
    rm -f "$PID_FILE"
    fail "server did not open port $PORT within 10s, see $LOG_FILE"
}

do_stop() {
    if ! is_running; then
        rm -f "$PID_FILE"
        info "not running"
        return 0
    fi
    local pid i
    pid="$(read_pid)"
    kill -TERM "$pid" 2>/dev/null
    for i in $(seq 1 50); do
        if ! kill -0 "$pid" 2>/dev/null; then
            rm -f "$PID_FILE"
            info "stopped (pid $pid)"
            return 0
        fi
        sleep 0.2
    done
    info "graceful stop timed out, sending SIGKILL"
    kill -KILL "$pid" 2>/dev/null
    rm -f "$PID_FILE"
    info "killed (pid $pid)"
}

do_status() {
    if is_running; then
        info "running, pid $(read_pid), port $PORT"
        return 0
    fi
    info "stopped"
    return 3
}

case "${1:-start}" in
    start) do_start ;;
    stop) do_stop ;;
    restart) do_stop; do_start ;;
    status) do_status ;;
    *) echo "usage: $0 {start|stop|restart|status}"; exit 2 ;;
esac
