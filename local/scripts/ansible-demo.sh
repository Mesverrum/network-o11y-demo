#!/usr/bin/env bash
# ansible-demo.sh — NetBox + git + Ansible "NCM" demo on the lab Clos.
#
#   ./scripts/ansible-demo.sh prep            # JSON-RPC on SRL nodes, build runner image, NetBox mgmt IPs, inventory
#   ./scripts/ansible-demo.sh benign          # golden-config.yml (NetBox + git intent; no-op when compliant)
#   ./scripts/ansible-demo.sh drift           # drift-check.yml (check mode → ansible_drift_detected)
#   ./scripts/ansible-demo.sh bad [variant] [duration_s]   # Ansible change that goes badly (iface_typo | bgp_peer_as)
#   ./scripts/ansible-demo.sh manual [duration_s]          # CLI edit (sr_cli, not Ansible) — drift, port stays up
#   ./scripts/ansible-demo.sh remediate       # golden-config.yml kind=remediate (clears the bad Ansible change)
#   ./scripts/ansible-demo.sh restore         # golden-config.yml kind=restore (puts the NetBox description back)
#   ./scripts/ansible-demo.sh loop-start|loop-stop|loop-status
#   ./scripts/ansible-demo.sh status|inventory|image
#
# Loop cadence (env): ANSIBLE_BENIGN_INTERVAL=900 ANSIBLE_DRIFT_INTERVAL=300 ANSIBLE_BAD_INTERVAL=3600
#                     ANSIBLE_BAD_FIRST_DELAY=1500 ANSIBLE_BAD_DURATION=420 ANSIBLE_AUTO_BAD=1
#                     ANSIBLE_MANUAL_INTERVAL=2700 ANSIBLE_MANUAL_FIRST_DELAY=600
#                     ANSIBLE_MANUAL_DURATION=480 ANSIBLE_AUTO_MANUAL=1
#
# Everything the playbooks do lands in Grafana via Alloy OTLP (service_name="ansible-runner") and in
# the NetBox journal of the device. See local/ansible/README.md.

set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=fabric-nodes.sh
source "${ROOT}/scripts/fabric-nodes.sh"

ANSIBLE_DIR="${ROOT}/ansible"
RUNNER="${ANSIBLE_DIR}/runner.py"
IMAGE="${ANSIBLE_RUNNER_IMAGE:-srl-local/ansible-runner}"
STATE_DIR="${ROOT}/state"
PID_FILE="${STATE_DIR}/ansible-demo-loop.pid"
LOG_FILE="${STATE_DIR}/ansible-demo-loop.log"

die()  { echo "ERROR: $*" >&2; exit 1; }
info() { echo "==> $*"; }

cmd="${1:-status}"
shift || true

enable_jsonrpc() {
  # nokia.srlinux talks JSON-RPC (HTTPS :443) on network-instance mgmt. clab-profile is the
  # ContainerLab TLS profile every node already has for gNMI.
  for n in "${SRL_NODES[@]}"; do
    docker inspect "$n" >/dev/null 2>&1 || { echo "  skip $n (not running)"; continue; }
    state="$(docker exec "$n" sr_cli -c 'info from state system json-rpc-server network-instance mgmt https oper-state' 2>/dev/null || true)"
    if grep -q 'oper-state up' <<<"${state}"; then
      echo "=== $n: json-rpc https already up ==="
      continue
    fi
    echo "=== $n: enabling json-rpc-server on mgmt ==="
    printf '%s\n' \
      'enter candidate' \
      '/system json-rpc-server admin-state enable' \
      '/system json-rpc-server network-instance mgmt http admin-state enable' \
      '/system json-rpc-server network-instance mgmt https admin-state enable' \
      '/system json-rpc-server network-instance mgmt https tls-profile clab-profile' \
      'commit now' | docker exec -i "$n" sr_cli
    docker exec "$n" sr_cli -c 'info from state system json-rpc-server network-instance mgmt https oper-state' \
      | tr -s '[:space:]' ' ' | sed 's/^/  /'
  done
}

build_image() {
  if [[ "${ANSIBLE_IMAGE_REBUILD:-0}" != "1" ]] && docker image inspect "$IMAGE" >/dev/null 2>&1; then
    info "runner image ${IMAGE} present (ANSIBLE_IMAGE_REBUILD=1 to rebuild)"
    return 0
  fi
  info "Building ${IMAGE} (ansible-core + nokia.srlinux + netbox.netbox)…"
  docker build -t "$IMAGE" "${ANSIBLE_DIR}"
}

sync_netbox_ips() {
  if [[ -z "${NETBOX_TOKEN:-}" ]]; then
    echo "  NETBOX_TOKEN not set — skipping NetBox mgmt IP sync (inventory needs primary_ip4)"
    return 0
  fi
  info "Syncing live clab mgmt IPs → NetBox primary_ip4"
  python3 "${ROOT}/scripts/update-netbox-mgmt-ips.py" || echo "  WARN: mgmt IP sync failed"
}

is_running() {
  [[ -f "${PID_FILE}" ]] || return 1
  local pid
  pid="$(cat "${PID_FILE}" 2>/dev/null || true)"
  [[ -n "${pid}" ]] && kill -0 "${pid}" 2>/dev/null
}

loop_stop() {
  if ! is_running; then
    info "ansible-demo loop not running"
    rm -f "${PID_FILE}"
    pkill -f 'runner.py loop' 2>/dev/null || true
    return 0
  fi
  local pid
  pid="$(cat "${PID_FILE}")"
  info "Stopping ansible-demo loop (pid ${pid})"
  kill -- "-${pid}" 2>/dev/null || kill "${pid}" 2>/dev/null || true
  pkill -f 'runner.py loop' 2>/dev/null || true
  rm -f "${PID_FILE}"
  sleep 1
}

loop_status() {
  if is_running; then
    echo "ansible-demo loop: running (pid $(cat "${PID_FILE}"))"
    echo "  log: ${LOG_FILE}"
    tail -n 15 "${LOG_FILE}" 2>/dev/null | sed 's/^/  | /' || true
  else
    echo "ansible-demo loop: stopped"
    rm -f "${PID_FILE}"
  fi
  python3 "${RUNNER}" status | sed 's/^/  /'
}

loop_start() {
  mkdir -p "${STATE_DIR}"
  docker image inspect "$IMAGE" >/dev/null 2>&1 || die "runner image missing — run: $0 prep"
  if is_running; then
    info "loop already running — restarting"
    loop_stop
  fi
  info "Starting ansible-demo loop (benign=${ANSIBLE_BENIGN_INTERVAL:-900}s drift=${ANSIBLE_DRIFT_INTERVAL:-300}s bad=${ANSIBLE_BAD_INTERVAL:-3600}s cli=${ANSIBLE_MANUAL_INTERVAL:-2700}s)"
  setsid nohup env \
    ANSIBLE_BENIGN_INTERVAL="${ANSIBLE_BENIGN_INTERVAL:-900}" \
    ANSIBLE_DRIFT_INTERVAL="${ANSIBLE_DRIFT_INTERVAL:-300}" \
    ANSIBLE_BAD_INTERVAL="${ANSIBLE_BAD_INTERVAL:-3600}" \
    ANSIBLE_BAD_FIRST_DELAY="${ANSIBLE_BAD_FIRST_DELAY:-1500}" \
    ANSIBLE_BAD_DURATION="${ANSIBLE_BAD_DURATION:-420}" \
    ANSIBLE_AUTO_BAD="${ANSIBLE_AUTO_BAD:-1}" \
    ANSIBLE_MANUAL_INTERVAL="${ANSIBLE_MANUAL_INTERVAL:-2700}" \
    ANSIBLE_MANUAL_FIRST_DELAY="${ANSIBLE_MANUAL_FIRST_DELAY:-600}" \
    ANSIBLE_MANUAL_DURATION="${ANSIBLE_MANUAL_DURATION:-480}" \
    ANSIBLE_AUTO_MANUAL="${ANSIBLE_AUTO_MANUAL:-1}" \
    ANSIBLE_RUNNER_IMAGE="${IMAGE}" \
    python3 "${RUNNER}" loop >>"${LOG_FILE}" 2>&1 < /dev/null &
  echo $! >"${PID_FILE}"
  sleep 2
  loop_status
}

case "$cmd" in
  prep)
    enable_jsonrpc
    build_image
    sync_netbox_ips
    info "NetBox dynamic inventory:"
    python3 "${RUNNER}" inventory
    info "Next: $0 benign   (first run aligns descriptions/BGP with NetBox + git), then $0 loop-start"
    ;;
  image)        ANSIBLE_IMAGE_REBUILD=1 build_image ;;
  jsonrpc)      enable_jsonrpc ;;
  inventory)    python3 "${RUNNER}" inventory ;;
  benign)       python3 "${RUNNER}" golden --kind benign "$@" ;;
  drift)        python3 "${RUNNER}" drift "$@" ;;
  bad)
    variant="${1:-}"; duration="${2:-}"
    args=()
    [[ -n "$variant" ]] && args+=(--variant "$variant")
    [[ -n "$duration" ]] && args+=(--duration "$duration")
    python3 "${RUNNER}" bad "${args[@]}"
    ;;
  manual)
    duration="${1:-}"
    args=()
    [[ -n "$duration" ]] && args+=(--duration "$duration")
    python3 "${RUNNER}" manual "${args[@]}"
    ;;
  remediate)    python3 "${RUNNER}" golden --kind remediate "$@" ;;
  restore)      python3 "${RUNNER}" golden --kind restore "$@" ;;
  loop-start)   loop_start ;;
  loop-stop)    loop_stop ;;
  loop-status)  loop_status ;;
  status)       loop_status ;;
  *) die "usage: $0 prep|benign|drift|bad [variant] [duration]|manual [duration]|remediate|restore|loop-start|loop-stop|loop-status|status|inventory|image" ;;
esac
