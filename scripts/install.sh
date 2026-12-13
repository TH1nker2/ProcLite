#!/usr/bin/env bash
# ProcLite systemd service installer: install | uninstall | status
# Environment overrides:
#   INSTALL_DIR  (default /opt/proclite)
#   SERVICE_NAME (default proclite)
#   SERVICE_USER (default root)
#   HOST         (default 0.0.0.0)
#   PORT         (default 19090)
#   PYTHON       (explicit python3 path)
set -u

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
if [ -d "$SCRIPT_DIR/proclite" ]; then
    SRC_DIR="$SCRIPT_DIR"
elif [ -d "$SCRIPT_DIR/../proclite" ]; then
    SRC_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
else
    SRC_DIR="$SCRIPT_DIR"
fi
INSTALL_DIR="${INSTALL_DIR:-/opt/proclite}"
SERVICE_NAME="${SERVICE_NAME:-proclite}"
SERVICE_USER="${SERVICE_USER:-root}"
HOST="${HOST:-0.0.0.0}"
PORT="${PORT:-19090}"
UNIT_FILE="/etc/systemd/system/${SERVICE_NAME}.service"

info() { printf '[ProcLite] %s\n' "$*"; }
fail() { printf '[ProcLite] ERROR: %s\n' "$*" >&2; exit 1; }

require_root() {
    [ "$(id -u)" -eq 0 ] || fail "please run as root (e.g. sudo $0 $*)"
}

require_systemd() {
    command -v systemctl >/dev/null 2>&1 || fail "systemctl not found"
    [ -d /run/systemd/system ] || fail "systemd is not running as PID 1 on this host"
}

detect_python() {
    local base="$1"
    if [ -n "${PYTHON:-}" ]; then
        PY="$PYTHON"
        return
    fi
    local arch
    arch="$(uname -m)"
    if [ -x "$base/runtime/$arch/bin/python3" ]; then
        PY="$base/runtime/$arch/bin/python3"
    else
        PY="$(command -v python3 || true)"
    fi
}

check_python() {
    local base="$1"
    detect_python "$base"
    [ -n "$PY" ] || fail "python3 not found (install Python >= 3.8 or bundle runtime/<arch>/bin/python3)"
    "$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)' \
        || fail "Python >= 3.8 required, found: $("$PY" -V 2>&1)"
    "$PY" -c 'import sqlite3' 2>/dev/null || fail "Python sqlite3 module is unavailable"
}

port_open() {
    "$PY" - "$HOST" "$PORT" <<'EOF'
import socket, sys
host = sys.argv[1]
probe = "127.0.0.1" if host in ("0.0.0.0", "") else host
s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
s.settimeout(0.5)
try:
    ok = s.connect_ex((probe, int(sys.argv[2]))) == 0
finally:
    s.close()
sys.exit(0 if ok else 1)
EOF
}

copy_files() {
    local real_src real_dst
    real_src="$(readlink -f "$SRC_DIR")"
    mkdir -p "$INSTALL_DIR" || fail "cannot create $INSTALL_DIR"
    real_dst="$(readlink -f "$INSTALL_DIR")"
    if [ "$real_src" != "$real_dst" ]; then
        info "copying files to $INSTALL_DIR"
        rm -rf "$INSTALL_DIR/proclite" "$INSTALL_DIR/static"
        local start_sh="$SRC_DIR/start.sh"
        local install_sh="$SRC_DIR/install.sh"
        [ -f "$SRC_DIR/scripts/start.sh" ] && start_sh="$SRC_DIR/scripts/start.sh"
        [ -f "$SRC_DIR/scripts/install.sh" ] && install_sh="$SRC_DIR/scripts/install.sh"
        cp -a "$SRC_DIR/proclite" "$SRC_DIR/static" "$start_sh" "$install_sh" "$INSTALL_DIR/" \
            || fail "failed to copy application files"
        if [ -d "$SRC_DIR/runtime" ]; then
            rm -rf "$INSTALL_DIR/runtime"
            cp -a "$SRC_DIR/runtime" "$INSTALL_DIR/" || fail "failed to copy runtime/"
        fi
    fi
    chmod +x "$INSTALL_DIR/start.sh" "$INSTALL_DIR/install.sh"
    mkdir -p "$INSTALL_DIR/data" "$INSTALL_DIR/logs" || fail "cannot create data/ or logs/"
}

do_install() {
    require_root install
    require_systemd
    [ -r /proc/stat ] || fail "/proc/stat not found: Linux is required"
    [ -d "$SRC_DIR/proclite" ] && [ -d "$SRC_DIR/static" ] || fail "run $0 from the ProcLite directory"

    copy_files
    check_python "$INSTALL_DIR"
    info "architecture: $(uname -m)"
    info "python: $PY ($("$PY" -V 2>&1))"

    cat > "$UNIT_FILE" <<EOF
[Unit]
Description=ProcLite Process Monitor and Recorder
After=network.target

[Service]
Type=simple
User=${SERVICE_USER}
WorkingDirectory=${INSTALL_DIR}
Environment=PYTHONUNBUFFERED=1
ExecStart=${PY} -m proclite.server --host ${HOST} --port ${PORT}
Restart=on-failure
RestartSec=3
KillSignal=SIGTERM
TimeoutStopSec=15

[Install]
WantedBy=multi-user.target
EOF

    systemctl daemon-reload || fail "systemctl daemon-reload failed"
    systemctl enable "$SERVICE_NAME" || fail "systemctl enable failed"
    systemctl restart "$SERVICE_NAME" || fail "systemctl restart failed"

    local i
    for i in $(seq 1 30); do
        if port_open; then
            info "service '$SERVICE_NAME' installed and enabled (port $PORT)"
            info "check status: systemctl status $SERVICE_NAME"
            return 0
        fi
        sleep 0.2
    done
    systemctl status "$SERVICE_NAME" --no-pager >&2 || true
    fail "service started but port $PORT did not respond within 6s"
}

do_uninstall() {
    require_root uninstall
    require_systemd
    if systemctl list-unit-files "${SERVICE_NAME}.service" >/dev/null 2>&1; then
        systemctl stop "$SERVICE_NAME" 2>/dev/null || true
        systemctl disable "$SERVICE_NAME" 2>/dev/null || true
    fi
    rm -f "$UNIT_FILE"
    systemctl daemon-reload || true
    info "service '$SERVICE_NAME' removed (files in $INSTALL_DIR were kept)"
}

do_status() {
    require_systemd
    systemctl status "$SERVICE_NAME" --no-pager
}

case "${1:-install}" in
    install) do_install ;;
    uninstall) do_uninstall ;;
    status) do_status ;;
    *) echo "usage: $0 {install|uninstall|status}"; exit 2 ;;
esac
