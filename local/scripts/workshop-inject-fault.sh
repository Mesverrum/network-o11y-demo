#!/usr/bin/env bash
# workshop-inject-fault.sh — sustained Clos incident for the webinar hunt.
#
# Admin-disables HQ leaf1 ethernet-1/1 (client-facing). Students see it on
# Device Summary / Details + traps/syslog. Public-VIP synthetics stay green.
#
# Usage:
#   ./scripts/workshop-inject-fault.sh start
#   ./scripts/workshop-inject-fault.sh stop
#   ./scripts/workshop-inject-fault.sh status
#
# Override: WORKSHOP_FAULT_NODE=leaf-br1 WORKSHOP_FAULT_IFACE=ethernet-1/1

set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
EMIT="${ROOT}/scripts/lab-telemetry-emit.py"

die()  { echo "ERROR: $*" >&2; exit 1; }
info() { echo "==> $*"; }

NODE="${WORKSHOP_FAULT_NODE:-leaf1}"
IFACE="${WORKSHOP_FAULT_IFACE:-ethernet-1/1}"
cmd="${1:-status}"

audit_workshop() {
  local action="$1" state="$2" result="$3"
  local actor="${LAB_ACTOR:-${USER:-cli}}"
  local sev="INFO" nb_kind="info" active="0"
  if [[ "$action" == "start" ]]; then
    sev="WARN"
    nb_kind="warning"
    active="1"
  fi
  if [[ -f "${ROOT}/scripts/lab-log.sh" ]]; then
    LAB_LOG_DISABLE="${LAB_LOG_DISABLE:-0}" bash -c '
      source "$1" >/dev/null 2>&1 || exit 0
      lab_log_action workshop-fault "$2"
    ' _ "${ROOT}/scripts/lab-log.sh" "action=${action} node=${NODE} iface=${IFACE} state=${state} actor=${actor} result=${result}" || true
  fi
  if [[ -f "${EMIT}" ]]; then
    python3 "${EMIT}" log \
      --service "lab-fault-automation" \
      --severity "${sev}" \
      --event "workshop_fault" \
      --story "workshop" \
      --device "${NODE}" \
      --interface "${IFACE}" \
      --actor "${actor}" \
      --action "${action}" \
      --result "${result}" \
      --command "set / interface ${IFACE} admin-state ${state}; commit stay" \
      --body "workshop-fault ${action}: ${NODE} ${IFACE} admin-state ${state} [actor=${actor}]" \
      --netbox-journal "${nb_kind}" || true
    python3 "${EMIT}" fault-state \
      --story "workshop" \
      --phase "${action}" \
      --summary "${NODE} ${IFACE} admin-${state}" \
      --device "${NODE}" \
      --interface "${IFACE}" \
      --actor "${actor}" \
      --active "${active}" || true
  fi
}

ensure_node() {
  docker inspect "$NODE" >/dev/null 2>&1 || die "container ${NODE} not found"
}

sr_set() {
  local state="$1"
  printf 'set / interface %s admin-state %s\ncommit stay\n' "$IFACE" "$state" \
    | docker exec -i "$NODE" bash -c 'sr_cli -ed'
}

stop_events_loop() {
  if [[ -x "${ROOT}/scripts/events-loop.sh" ]]; then
    info "Stopping events-loop so background flaps do not compete with the hunt"
    bash "${ROOT}/scripts/events-loop.sh" stop || true
  fi
}

start() {
  ensure_node
  stop_events_loop
  info "Disabling ${NODE} ${IFACE} (sustained — students hunt this)"
  if sr_set disable; then
    audit_workshop start disable ok
  else
    rc=$?
    audit_workshop start disable failed
    exit "$rc"
  fi
  info "Wait ~90s for the 60s SNMP poll. Confirm on YOUR Device Details before pasting Lab 5."
  info "Public VIP synthetics should stay green. Clear with: make -C local workshop-fault-stop"
  status
}

stop() {
  ensure_node
  info "Re-enabling ${NODE} ${IFACE}"
  if sr_set enable; then
    audit_workshop stop enable ok
  else
    rc=$?
    audit_workshop stop enable failed
    exit "$rc"
  fi
  status
}

status() {
  ensure_node
  echo -n "${NODE} ${IFACE} admin-state: "
  docker exec "$NODE" bash -c "sr_cli -c 'info from running interface ${IFACE} admin-state'" \
    | tr -s '[:space:]' ' ' | sed 's/^[[:space:]]*//;s/[[:space:]]*$//' \
    || echo "(unavailable)"
  if [[ -x "${ROOT}/scripts/events-loop.sh" ]]; then
    echo -n "events-loop: "
    bash "${ROOT}/scripts/events-loop.sh" status 2>/dev/null | head -3 || echo "(unknown)"
  fi
}

case "$cmd" in
  start)  start ;;
  stop)   stop ;;
  status) status ;;
  *) die "usage: $0 start|stop|status" ;;
esac
