#!/usr/bin/env bash
# join-app on the colocated EC2 host: same demo as scripts/join-app.sh, but traces go to the
# k3s Alloy OTLP receiver on the host (127.0.0.1:4317) via the clab bridge gateway, since there
# is no Compose `alloy` hostname here.
#
#   bash local/scripts/join-app-colocated.sh start|stop|status
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
CLAB_NETWORK="$(grep -E '^CLAB_NETWORK=' "${ROOT}/.env" 2>/dev/null | tail -n1 | cut -d= -f2- | tr -d '\r' || true)"
CLAB_NETWORK="${CLAB_NETWORK:-clab}"

GW="${JOIN_APP_OTLP_GATEWAY:-}"
if [[ -z "${GW}" ]]; then
  GW="$(docker network inspect "${CLAB_NETWORK}" \
    --format '{{range .IPAM.Config}}{{.Gateway}} {{end}}' 2>/dev/null | awk '{print $1}' || true)"
fi
GW="${GW:-172.20.20.1}"
export OTEL_EXPORTER_OTLP_ENDPOINT="${OTEL_EXPORTER_OTLP_ENDPOINT:-http://${GW}:4317}"

case "${1:-status}" in
  start)
    if bash "${ROOT}/scripts/join-app.sh" start; then
      exit 0
    fi
    echo "==> join-app first start failed (fabric may still be converging), retrying in 30s" >&2
    sleep 30
    exec bash "${ROOT}/scripts/join-app.sh" start
    ;;
  stop)   exec bash "${ROOT}/scripts/join-app.sh" stop ;;
  status) exec bash "${ROOT}/scripts/join-app.sh" status ;;
  *) echo "usage: $0 start|stop|status" >&2; exit 1 ;;
esac
