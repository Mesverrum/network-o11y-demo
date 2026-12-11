#!/usr/bin/env bash
# Post-telemetry sanity for colocated k3s + fabric.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=fabric-nodes.sh
source "${ROOT}/scripts/fabric-nodes.sh"
# shellcheck source=snmp-group-utils.sh
source "${ROOT}/scripts/snmp-group-utils.sh"

export KUBECONFIG="${KUBECONFIG:-/etc/rancher/k3s/k3s.yaml}"

has_groups=0
if snmp_group_env_files "${ROOT}" >/dev/null 2>&1; then
  has_groups=1
fi
if [[ "${SIDECAR_MANAGED:-1}" == "1" && "${has_groups}" -eq 0 && "${COLOCATED_REQUIRE_DISCOVERED_ON_BOOT:-0}" != "1" ]]; then
  MIN_DEVICES="${COLOCATED_MIN_SRL_DEVICES:-0}"
else
  MIN_DEVICES="${COLOCATED_MIN_SRL_DEVICES:-${#SRL_NODES[@]}}"
fi

die()  { echo "ERROR: [telemetry-sanity] $*" >&2; exit 1; }
info() { echo "==> [telemetry-sanity] $*"; }

kubectl -n network-lab rollout status deployment/alloy --timeout=180s \
  || die "deployment/alloy not ready"
kt_on=1
case "${LAB_KTRANSLATE:-1}" in
  0|false|FALSE|no|NO|off|OFF) kt_on=0 ;;
esac
if [[ "${kt_on}" == "1" ]]; then
  while IFS= read -r dep; do
    [[ -n "${dep}" ]] || continue
    kubectl -n network-lab rollout status "deployment/${dep}" --timeout=180s \
      || die "deployment/${dep} not ready"
  done < <(k8s_snmp_deployment_names "${ROOT}" 2>/dev/null || true)
  while IFS= read -r dep; do
    [[ -n "${dep}" ]] || continue
    if kubectl -n network-lab get deployment "${dep}" >/dev/null 2>&1; then
      kubectl -n network-lab rollout status "deployment/${dep}" --timeout=180s \
        || die "deployment/${dep} not ready"
    fi
  done < <(ktranslate_listener_names "${ROOT}")
  if kubectl -n network-lab get deployment gnmic >/dev/null 2>&1; then
    kubectl -n network-lab rollout status deployment/gnmic --timeout=180s \
      || die "deployment/gnmic not ready"
  fi
  bash "${ROOT}/scripts/verify-ktranslate-service-names.sh" \
    || die "ktranslate OTEL_SERVICE_NAME verification failed"
else
  if kubectl -n network-lab get deployment gnmic >/dev/null 2>&1; then
    kubectl -n network-lab rollout status deployment/gnmic --timeout=180s \
      || die "deployment/gnmic not ready"
  fi
  info "LAB_KTRANSLATE=0 — skipped ktranslate rollout checks"
fi

device_count="$(snmp_total_discovered_devices "${ROOT}")"
[[ "${device_count}" =~ ^[0-9]+$ ]] || device_count=0
[[ "${device_count}" -ge "${MIN_DEVICES}" ]] \
  || die "SNMP device catalogs have ${device_count} devices total (need >=${MIN_DEVICES})"

info "k8s collectors ready; ${device_count} SNMP devices across site groups"
info "telemetry sanity passed"
