#!/usr/bin/env bash
# events-loop.sh — background periodic link-flap emit-events (real SRL traps/syslog)
#
# Usage:
#   ./scripts/events-loop.sh start
#   ./scripts/events-loop.sh stop
#   ./scripts/events-loop.sh status
#
# Intervals (seconds), overridable via env:
#   EMIT_INTERVAL_SEC=300    # real link flaps (default 5m)
#   LAB_AUTO_SYNTHETIC_TRAPS=1  # opt-in: host snmptrap suite via trap-gen.sh (off by default)

set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=collector-runtime-ready.sh
source "${ROOT}/scripts/collector-runtime-ready.sh"
STATE_DIR="${ROOT}/state"
PID_FILE="${STATE_DIR}/events-loop.pid"
LOG_FILE="${STATE_DIR}/events-loop.log"
EMIT="${ROOT}/scripts/lab-telemetry-emit.py"
TRAPS_INTERVAL_SEC="${TRAPS_INTERVAL_SEC:-180}"
EMIT_INTERVAL_SEC="${EMIT_INTERVAL_SEC:-300}"
LAB_AUTO_SYNTHETIC_TRAPS="${LAB_AUTO_SYNTHETIC_TRAPS:-0}"

die()  { echo "ERROR: $*" >&2; exit 1; }
info() { echo "==> $*"; }

is_running() {
  [[ -f "${PID_FILE}" ]] || return 1
  local pid
  pid="$(cat "${PID_FILE}" 2>/dev/null || true)"
  [[ -n "${pid}" ]] && kill -0 "${pid}" 2>/dev/null
}

stop() {
  if ! is_running; then
    info "events-loop not running"
    rm -f "${PID_FILE}"
    pkill -f 'events-loop-worker' 2>/dev/null || true
    return 0
  fi
  local pid
  pid="$(cat "${PID_FILE}")"
  info "Stopping events-loop (pid ${pid})..."
  # Kill process group started by setsid
  kill -- "-${pid}" 2>/dev/null || kill "${pid}" 2>/dev/null || true
  pkill -f 'events-loop-worker' 2>/dev/null || true
  rm -f "${PID_FILE}"
  sleep 1
  if kill -0 "${pid}" 2>/dev/null; then
    kill -9 -- "-${pid}" 2>/dev/null || kill -9 "${pid}" 2>/dev/null || true
  fi
  if [[ -f "${EMIT}" ]]; then
    python3 "${EMIT}" log \
      --service "lab-fault-automation" \
      --severity "INFO" \
      --event "events_loop_lifecycle" \
      --story "events" \
      --action "stop" \
      --result "ok" \
      --body "Stopped events-loop (was pid ${pid})" || true
  fi
  info "Stopped"
}

status() {
  if is_running; then
    echo "events-loop: running (pid $(cat "${PID_FILE}"))"
    if [[ "${LAB_AUTO_SYNTHETIC_TRAPS}" == "1" ]]; then
      echo "  synthetic traps every ${TRAPS_INTERVAL_SEC}s, emit-events every ${EMIT_INTERVAL_SEC}s"
    else
      echo "  emit-events every ${EMIT_INTERVAL_SEC}s (device traps only; no synthetic snmptrap)"
    fi
    echo "  log: ${LOG_FILE}"
    tail -n 12 "${LOG_FILE}" 2>/dev/null | sed 's/^/  | /' || true
  else
    echo "events-loop: stopped"
    rm -f "${PID_FILE}"
  fi
}

# Long-lived supervisor (invoked under setsid/nohup as `_run`).
run_supervisor() {
  echo "[$(date -Is)] events-loop-worker start synthetic=${LAB_AUTO_SYNTHETIC_TRAPS} emit=${EMIT_INTERVAL_SEC}s"

  # Initial config + one flap cycle (best-effort; do not exit on failure)
  set +e
  ENSURE_CONFIG=1 bash "${ROOT}/scripts/emit-events.sh"
  echo "[$(date -Is)] initial emit-events exit=$?"

  if [[ "${LAB_AUTO_SYNTHETIC_TRAPS}" == "1" ]]; then
    (
      exec -a events-loop-worker-traps bash -c '
        ROOT="$1"; INTERVAL="$2"
        while true; do
          echo "[$(date -Is)] trap suite"
          bash "${ROOT}/scripts/trap-gen.sh" suite || echo "[$(date -Is)] WARN: trap suite failed"
          sleep "${INTERVAL}"
        done
      ' _ "${ROOT}" "${TRAPS_INTERVAL_SEC}"
    ) &
  fi

  (
    exec -a events-loop-worker-emit bash -c '
      ROOT="$1"; INTERVAL="$2"
      sleep $(( INTERVAL / 2 ))
      while true; do
        echo "[$(date -Is)] emit-events"
        ENSURE_CONFIG=0 bash "${ROOT}/scripts/emit-events.sh" || echo "[$(date -Is)] WARN: emit-events failed"
        sleep "${INTERVAL}"
      done
    ' _ "${ROOT}" "${EMIT_INTERVAL_SEC}"
  ) &

  wait
}

start() {
  mkdir -p "${STATE_DIR}"
  if is_running; then
    info "events-loop already running (pid $(cat "${PID_FILE}")) — restarting"
    stop
    sleep 1
  fi

  export_colocated_clab_host

  if ! collector_snmp_ready; then
    die "SNMP collector not running (compose ktranslate_snmp_* or k3s deployment/ktranslate-snmp-*)"
  fi

  info "Starting events-loop (emit every ${EMIT_INTERVAL_SEC}s; synthetic traps=${LAB_AUTO_SYNTHETIC_TRAPS})"
  # New session + nohup so exiting make/wsl does not SIGHUP the loops.
  setsid nohup env \
    TRAPS_INTERVAL_SEC="${TRAPS_INTERVAL_SEC}" \
    EMIT_INTERVAL_SEC="${EMIT_INTERVAL_SEC}" \
    LAB_AUTO_SYNTHETIC_TRAPS="${LAB_AUTO_SYNTHETIC_TRAPS}" \
    COLLECTOR_RUNTIME="${COLLECTOR_RUNTIME:-}" \
    KTRANSLATE_CLAB_HOST="${KTRANSLATE_CLAB_HOST:-}" \
    CLAB_NETWORK="${CLAB_NETWORK:-clab}" \
    LAB_FABRIC_PROFILE="${LAB_FABRIC_PROFILE:-}" \
    bash "${ROOT}/scripts/events-loop.sh" _run \
    >>"${LOG_FILE}" 2>&1 < /dev/null &
  echo $! >"${PID_FILE}"
  if [[ -f "${EMIT}" ]]; then
    python3 "${EMIT}" log \
      --service "lab-fault-automation" \
      --severity "INFO" \
      --event "events_loop_lifecycle" \
      --story "events" \
      --action "start" \
      --result "ok" \
      --detail "emit_interval=${EMIT_INTERVAL_SEC}s synthetic=${LAB_AUTO_SYNTHETIC_TRAPS}" \
      --body "Started events-loop (emit=${EMIT_INTERVAL_SEC}s synthetic=${LAB_AUTO_SYNTHETIC_TRAPS})" || true
  fi
  sleep 2
  status
}

case "${1:-}" in
  start)  start ;;
  stop)   stop ;;
  status) status ;;
  _run)   run_supervisor ;;
  *)
    cat <<EOF
Usage: $0 {start|stop|status}
  LAB_AUTO_SYNTHETIC_TRAPS=${LAB_AUTO_SYNTHETIC_TRAPS}  EMIT_INTERVAL_SEC=${EMIT_INTERVAL_SEC}
  TRAPS_INTERVAL_SEC=${TRAPS_INTERVAL_SEC}  (only when LAB_AUTO_SYNTHETIC_TRAPS=1)
EOF
    exit 1
    ;;
esac
