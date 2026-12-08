#!/usr/bin/env bash
# fault-rotation.sh — one scripted lab fault at a time, then the next.
#
#   ./scripts/fault-rotation.sh start|stop|status|clear
#
# On the colocated host the systemd unit is the process that stays up.
# start/stop go through systemctl when that unit is installed.

set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="${ROOT}/scripts/fault-rotation.py"
STATE_DIR="${ROOT}/state"
PID_FILE="${STATE_DIR}/fault-rotation.pid"
LOG_FILE="${STATE_DIR}/fault-rotation.log"

die()  { echo "ERROR: $*" >&2; exit 1; }
info() { echo "==> $*"; }

unit_installed() {
  command -v systemctl >/dev/null 2>&1 && systemctl cat fault-rotation.service >/dev/null 2>&1
}

cmd="${1:-status}"

case "$cmd" in
  start)
    if unit_installed; then
      info "Starting fault-rotation.service"
      systemctl enable --now fault-rotation.service
      systemctl --no-pager --full status fault-rotation.service || true
    else
      mkdir -p "${STATE_DIR}"
      if [[ -f "${PID_FILE}" ]] && kill -0 "$(cat "${PID_FILE}")" 2>/dev/null; then
        info "already running (pid $(cat "${PID_FILE}"))"
        exit 0
      fi
      info "Starting fault-rotation in the background (no systemd unit)"
      setsid nohup python3 "${PY}" run >>"${LOG_FILE}" 2>&1 < /dev/null &
      echo $! >"${PID_FILE}"
      sleep 2
      python3 "${PY}" status
    fi
    ;;
  stop)
    if unit_installed; then
      info "Stopping fault-rotation.service (it clears the active story)"
      systemctl disable --now fault-rotation.service || true
    fi
    if [[ -f "${PID_FILE}" ]]; then
      pid="$(cat "${PID_FILE}" 2>/dev/null || true)"
      if [[ -n "${pid}" ]] && kill -0 "${pid}" 2>/dev/null; then
        info "Stopping pid ${pid}"
        kill "${pid}" 2>/dev/null || true
      fi
    fi
    ;;
  status)
    if unit_installed; then
      systemctl is-active fault-rotation.service || true
    fi
    python3 "${PY}" status
    if [[ -f "${LOG_FILE}" ]]; then
      echo "  recent log:"
      tail -n 12 "${LOG_FILE}" | sed 's/^/  | /'
    fi
    ;;
  clear)
    python3 "${PY}" clear
    ;;
  *)
    die "usage: $0 start|stop|status|clear"
    ;;
esac
