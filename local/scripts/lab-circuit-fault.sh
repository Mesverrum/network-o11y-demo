#!/usr/bin/env bash
# lab-circuit-fault.sh — admin-disable/enable a catalogued Clos circuit.
#
# Usage:
#   ./scripts/lab-circuit-fault.sh disable WAN-HQ-BR1
#   ./scripts/lab-circuit-fault.sh enable WAN-HQ-BR1
#   ./scripts/lab-circuit-fault.sh status WAN-HQ-BR1
#   ./scripts/lab-circuit-fault.sh list
#
# Catalog: local/fixtures/lab-circuits.json (override LAB_CIRCUITS_FILE).

set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
CATALOG="${LAB_CIRCUITS_FILE:-$ROOT/fixtures/lab-circuits.json}"
EMIT="${ROOT}/scripts/lab-telemetry-emit.py"

die()  { echo "ERROR: $*" >&2; exit 1; }
info() { echo "==> $*"; }

audit_mutation() {
  local action="$1" state="$2" result="$3" detail="$4"
  local actor="${LAB_ACTOR:-${USER:-cli}}"
  local sev="INFO" nb_kind="info" active="0"
  if [[ "$action" == "disable" ]]; then
    sev="WARN"
    nb_kind="warning"
    active="1"
  fi
  if [[ -f "${ROOT}/scripts/lab-log.sh" ]]; then
    LAB_LOG_DISABLE="${LAB_LOG_DISABLE:-0}" bash -c '
      source "$1" >/dev/null 2>&1 || exit 0
      lab_log_action circuit-fault "$2"
    ' _ "${ROOT}/scripts/lab-log.sh" "action=${action} circuit=${circuit} node=${NODE} iface=${IFACE} actor=${actor} result=${result}" || true
  fi
  if [[ -f "${EMIT}" ]]; then
    python3 "${EMIT}" log \
      --service "lab-fault-automation" \
      --severity "${sev}" \
      --event "circuit_fault" \
      --story "${circuit,,}" \
      --circuit-id "${circuit}" \
      --device "${NODE}" \
      --interface "${IFACE}" \
      --peer-node "${PEER_NODE}" \
      --peer-interface "${PEER_IFACE}" \
      --actor "${actor}" \
      --action "${action}" \
      --result "${result}" \
      --command "set / interface ${IFACE} admin-state ${state}; commit stay" \
      --detail "${detail}" \
      --body "${action} ${circuit} (${NODE} ${IFACE}) — ${DESC} [actor=${actor}]" \
      --netbox-journal "${nb_kind}" || true
    python3 "${EMIT}" fault-state \
      --story "${circuit,,}" \
      --phase "${action}" \
      --summary "${NODE} ${IFACE} (${circuit}) admin-${state}" \
      --device "${NODE}" \
      --interface "${IFACE}" \
      --circuit-id "${circuit}" \
      --actor "${actor}" \
      --active "${active}" || true
  fi
}

cmd="${1:-status}"
circuit="${2:-}"

[[ -f "$CATALOG" ]] || die "missing catalog $CATALOG"

lookup() {
  local cid="$1"
  python3 - "$CATALOG" "$cid" <<'PY'
import json, sys
path, cid = sys.argv[1], sys.argv[2]
data = json.load(open(path, encoding="utf-8"))
circuits = data.get("circuits") or {}
if cid == "__default__":
    cid = data.get("default_circuit") or next(iter(circuits))
    print(cid)
    raise SystemExit(0)
if cid == "__list__":
    for k, v in circuits.items():
        print(f"{k}\t{v.get('node')}\t{v.get('iface')}\t{v.get('description','')}")
    raise SystemExit(0)
c = circuits.get(cid)
if not c:
    print(f"unknown circuit {cid}", file=sys.stderr)
    raise SystemExit(2)
for key in ("node", "iface", "peer_node", "peer_iface", "description"):
    print(c.get(key) or "")
PY
}

sr_admin() {
  local node="$1" iface="$2" state="$3"
  printf 'set / interface %s admin-state %s\ncommit stay\n' "$iface" "$state" \
    | docker exec -i "$node" bash -c 'sr_cli -ed'
}

read_admin() {
  local node="$1" iface="$2"
  docker exec "$node" bash -c "sr_cli -c 'info from running interface ${iface} admin-state'" \
    | tr -s '[:space:]' ' ' | sed 's/^[[:space:]]*//;s/[[:space:]]*$//'
}

case "$cmd" in
  list)
    lookup __list__
    exit 0
    ;;
  disable|enable|status)
    if [[ -z "$circuit" ]]; then
      circuit="$(lookup __default__)"
    fi
    ;;
  *)
    die "usage: $0 disable|enable|status|list [CIRCUIT]"
    ;;
esac

mapfile -t fields < <(lookup "$circuit")
NODE="${fields[0]:-}"
IFACE="${fields[1]:-}"
PEER_NODE="${fields[2]:-}"
PEER_IFACE="${fields[3]:-}"
DESC="${fields[4]:-}"
[[ -n "$NODE" && -n "$IFACE" ]] || die "catalog missing node/iface for $circuit"

docker inspect "$NODE" >/dev/null 2>&1 || die "container ${NODE} not found"

emit_status() {
  echo "circuit=${circuit}"
  echo "description=${DESC}"
  echo "node=${NODE}"
  echo "iface=${IFACE}"
  echo "peer=${PEER_NODE:-} ${PEER_IFACE:-}"
  echo -n "admin_state="
  read_admin "$NODE" "$IFACE" || echo "(unavailable)"
}

case "$cmd" in
  disable)
    info "Disabling ${circuit} (${NODE} ${IFACE}) — ${DESC}"
    if sr_admin "$NODE" "$IFACE" disable; then
      audit_mutation disable disable ok "desc=${DESC}"
    else
      rc=$?
      audit_mutation disable disable failed "exit=${rc} desc=${DESC}"
      exit "$rc"
    fi
    emit_status
    ;;
  enable)
    info "Enabling ${circuit} (${NODE} ${IFACE})"
    if sr_admin "$NODE" "$IFACE" enable; then
      audit_mutation enable enable ok "desc=${DESC}"
    else
      rc=$?
      audit_mutation enable enable failed "exit=${rc} desc=${DESC}"
      exit "$rc"
    fi
    emit_status
    ;;
  status)
    emit_status
    ;;
esac
