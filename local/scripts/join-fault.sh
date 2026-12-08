#!/usr/bin/env bash
# join-fault.sh — inject EVPN-path latency/loss for the Clos join demo talk track.
#
# Applies tc netem on client eth1 (data-plane). join-app spans should lengthen
# while softflowd still shows the same 5-tuple — that's the Investigation row.
#
# Usage:
#   ./scripts/join-fault.sh start [delay] [loss]   # defaults: 200ms 1% on client1
#   ./scripts/join-fault.sh stop
#   ./scripts/join-fault.sh status
#
# Examples:
#   ./scripts/join-fault.sh start 300ms 2%
#   JOIN_FAULT_DELAY=500ms ./scripts/join-fault.sh start
#   JOIN_FAULT_CLIENTS=client1,client2 ./scripts/join-fault.sh start   # both ends

set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
EMIT="${ROOT}/scripts/lab-telemetry-emit.py"

die()  { echo "ERROR: $*" >&2; exit 1; }
info() { echo "==> $*"; }

IFACE=eth1
# stop/status always cover both clients so leftover dual-sided netem is cleared.
ALL_CLIENTS=(client1 client2)
# start defaults to client1 only — dual-sided doubles RTT and compounds loss.
CLIENTS_CSV="${JOIN_FAULT_CLIENTS:-client1}"
IFS=',' read -r -a START_CLIENTS <<< "${CLIENTS_CSV// /,}"

cmd="${1:-status}"
DELAY="${2:-${JOIN_FAULT_DELAY:-200ms}}"
LOSS="${3:-${JOIN_FAULT_LOSS:-1%}}"

ensure_present() {
  local c
  for c in "$@"; do
    [[ -n "$c" ]] || continue
    docker inspect "$c" >/dev/null 2>&1 || die "container ${c} not found — make up first"
  done
}

ensure_tc() {
  local c="$1"
  docker exec "$c" sh -c '
    if ! command -v tc >/dev/null 2>&1; then
      apk add --no-cache iproute2 >/dev/null
    fi
  '
}

audit_join() {
  local action="$1" clients="$2" detail="$3"
  local actor="${LAB_ACTOR:-${USER:-cli}}"
  local sev="INFO" active="0" cmd_txt="tc qdisc del dev ${IFACE} root"
  if [[ "$action" == "start" ]]; then
    sev="WARN"
    active="1"
    cmd_txt="tc qdisc replace/add dev ${IFACE} root netem delay ${DELAY} loss ${LOSS}"
  fi
  if [[ -f "${ROOT}/scripts/lab-log.sh" ]]; then
    LAB_LOG_DISABLE="${LAB_LOG_DISABLE:-0}" bash -c '
      source "$1" >/dev/null 2>&1 || exit 0
      lab_log_action join-fault "$2"
    ' _ "${ROOT}/scripts/lab-log.sh" "action=${action} clients=${clients} iface=${IFACE} delay=${DELAY} loss=${LOSS} actor=${actor}" || true
  fi
  if [[ -f "${EMIT}" ]]; then
    python3 "${EMIT}" log \
      --service "lab-fault-automation" \
      --severity "${sev}" \
      --event "join_fault" \
      --story "join-fault" \
      --device "${clients}" \
      --interface "${IFACE}" \
      --actor "${actor}" \
      --action "${action}" \
      --result "ok" \
      --command "${cmd_txt}" \
      --detail "${detail}" \
      --body "join-fault ${action} on ${clients} ${IFACE} (${detail}) [actor=${actor}]" || true
    python3 "${EMIT}" fault-state \
      --story "join-fault" \
      --phase "${action}" \
      --summary "tc netem on ${clients} ${IFACE}" \
      --device "${clients}" \
      --interface "${IFACE}" \
      --actor "${actor}" \
      --active "${active}" || true
  fi
}

start() {
  ensure_present "${START_CLIENTS[@]}"
  info "Injecting netem on ${IFACE}: delay=${DELAY} loss=${LOSS} (clients: ${START_CLIENTS[*]})"
  local c qout detail=""
  for c in "${START_CLIENTS[@]}"; do
    [[ -n "$c" ]] || continue
    ensure_tc "$c"
    qout="$(docker exec "$c" sh -c "
      tc qdisc del dev ${IFACE} root 2>/dev/null || true
      tc qdisc add dev ${IFACE} root netem delay ${DELAY} loss ${LOSS}
      tc qdisc show dev ${IFACE} | head -1
    ")"
    echo "${c}: ${qout}"
    detail="${detail:+${detail}; }${c}: ${qout}"
  done
  audit_join start "${CLIENTS_CSV}" "${detail}"
  info "Done. Watch Tempo p95 for clos-join-demo on the join demo dashboard."
  info "Clear with: make -C local join-fault-stop"
}

stop() {
  ensure_present "${ALL_CLIENTS[@]}"
  info "Clearing netem on ${IFACE} (client1+client2)..."
  local c qout detail=""
  for c in "${ALL_CLIENTS[@]}"; do
    qout="$(docker exec "$c" sh -c "
      tc qdisc del dev ${IFACE} root 2>/dev/null || true
      tc qdisc show dev ${IFACE} | head -1 || echo '(no qdisc / cleared)'
    " || true)"
    echo "${c}: ${qout}"
    detail="${detail:+${detail}; }${c}: ${qout}"
  done
  audit_join stop "${ALL_CLIENTS[*]}" "${detail}"
  info "Cleared."
}

status() {
  ensure_present "${ALL_CLIENTS[@]}"
  local c
  for c in "${ALL_CLIENTS[@]}"; do
    echo -n "${c} ${IFACE}: "
    docker exec "$c" sh -c "tc qdisc show dev ${IFACE} 2>/dev/null | head -1" \
      || echo "(unavailable)"
  done
}

case "$cmd" in
  start)  start ;;
  stop)   stop ;;
  status) status ;;
  *) die "usage: $0 start|stop|status [delay] [loss]" ;;
esac
