#!/usr/bin/env bash
# On the colocated host: enroll the stock Alloy in Fleet Management (remotecfg) so it picks up the
# snmp_exporter demo pipeline (fixtures/alloy-fleet/snmp-exporter-demo.pipeline.alloy).
#
#   bash local/scripts/snmp-exporter-demo-colocated.sh on     # enroll, redeploy Alloy
#   bash local/scripts/snmp-exporter-demo-colocated.sh off    # unenroll, redeploy Alloy
#   bash local/scripts/snmp-exporter-demo-colocated.sh status
#
# The Fleet token is the sidecar's, already on the host in /etc/ktrans-sidecar/fm.env (from SSM). It is
# copied into local/.env (gitignored, root) and the k8s secret. It is never printed.
# Only Alloy restarts. ktranslate is untouched.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
ENV_FILE="${ROOT}/.env"
export KUBECONFIG="${KUBECONFIG:-/etc/rancher/k3s/k3s.yaml}"
export COLLECTOR_RUNTIME=k3s
export LAB_FABRIC_PROFILE=colocated
FM_URL_DEFAULT="https://fleet-management-prod-028.grafana.net"
FM_USER_DEFAULT="1544961"

info() { echo "==> [snmp-exporter-demo] $*"; }

upsert_env() {
  local key="$1" val="$2"
  if grep -qE "^${key}=" "${ENV_FILE}"; then
    sed -i "s|^${key}=.*|${key}=${val}|" "${ENV_FILE}"
  else
    printf '%s=%s\n' "${key}" "${val}" >> "${ENV_FILE}"
  fi
}

drop_env() {
  sed -i "/^${1}=/d" "${ENV_FILE}"
}

status() {
  info "Alloy pod"
  kubectl -n network-lab get pod -l app=alloy -o wide
  local pod
  pod="$(kubectl -n network-lab get pod -l app=alloy -o jsonpath='{.items[0].metadata.name}')"
  info "remotecfg + snmp metrics (names only)"
  kubectl -n network-lab exec "${pod}" -- wget -qO- http://127.0.0.1:12346/metrics 2>/dev/null \
    | grep -E '^(remotecfg_|prometheus_exporter_snmp|alloy_component_controller_running_components)' | head -20 || true
  info "recent Alloy errors"
  kubectl -n network-lab logs "${pod}" --tail=200 2>&1 | grep -iE 'level=error|remotecfg' | cut -c1-300 | tail -8 || true
}

redeploy() {
  cd "${ROOT}"
  bash scripts/deploy-ktranslate-golden.sh
  kubectl -n network-lab rollout restart deployment/alloy
  kubectl -n network-lab rollout status deployment/alloy --timeout=180s
}

case "${1:-}" in
  on)
    [[ -f "${ENV_FILE}" ]] || { echo "ERROR: missing ${ENV_FILE}" >&2; exit 1; }
    [[ -f /etc/ktrans-sidecar/fm.env ]] || { echo "ERROR: /etc/ktrans-sidecar/fm.env missing (sidecar not installed)" >&2; exit 1; }
    token="$(sed -n 's/^FM_TOKEN=//p' /etc/ktrans-sidecar/fm.env)"
    [[ -n "${token}" ]] || { echo "ERROR: FM_TOKEN empty in fm.env" >&2; exit 1; }
    upsert_env LAB_ALLOY_FLEET 1
    upsert_env GC_FM_URL "${GC_FM_URL:-${FM_URL_DEFAULT}}"
    upsert_env GC_FM_USER "${GC_FM_USER:-${FM_USER_DEFAULT}}"
    upsert_env GC_FM_TOKEN "${token}"
    unset token
    info "enroll: LAB_ALLOY_FLEET=1"
    redeploy
    status
    ;;
  off)
    upsert_env LAB_ALLOY_FLEET 0
    drop_env GC_FM_TOKEN
    info "unenroll: LAB_ALLOY_FLEET=0"
    # The secret keeps the old literal until it is recreated; deploy rebuilds it without GC_FM_TOKEN.
    redeploy
    status
    ;;
  status)
    status
    ;;
  *)
    echo "usage: $0 on|off|status" >&2
    exit 2
    ;;
esac
