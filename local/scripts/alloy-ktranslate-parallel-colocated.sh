#!/usr/bin/env bash
# Restore ktranslate on colocated k3s while keeping the Alloy network fork.
#
# ktranslate owns traps :1620 and syslog :1514 (classic dashboards / learners).
# Alloy dual-writes the same signals on :11620 / :1515 plus SNMP + NetFlow :2055 / sFlow :6344.
# remotecfg is turned off so Fleet cannot re-bind 1620/1514.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
REPO="$(cd "${ROOT}/.." && pwd)"
export KUBECONFIG="${KUBECONFIG:-/etc/rancher/k3s/k3s.yaml}"
export COLLECTOR_RUNTIME=k3s
export LAB_FABRIC_PROFILE=colocated
export HOME="${HOME:-/root}"

_stock_ref_caller="${LAB_ALLOY_SNMP_STOCK_REF:-}"
if [[ -f "${ROOT}/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source <(sed 's/\r$//' "${ROOT}/.env")
  set +a
fi
LAB_ALLOY_SNMP_STOCK_REF="${_stock_ref_caller:-${LAB_ALLOY_SNMP_STOCK_REF:-0}}"

info() { echo "==> [ktranslate-parallel] $*"; }

upsert_env() {
  local key="$1" val="$2" file="${ROOT}/.env"
  [[ -f "${file}" ]] || { echo "ERROR: missing ${file}" >&2; exit 1; }
  if grep -qE "^${key}=" "${file}"; then
    sed -i "s|^${key}=.*|${key}=${val}|" "${file}"
  else
    printf '\n%s=%s\n' "${key}" "${val}" >> "${file}"
  fi
}

# Parallel contract (do not steal ktranslate trap/syslog ports).
upsert_env LAB_KTRANSLATE 1
upsert_env LAB_ALLOY_SNMP 1
upsert_env LAB_ALLOY_NETFLOW 1
upsert_env LAB_ALLOY_SNMPTRAP 1
upsert_env LAB_ALLOY_SYSLOG 1
upsert_env LAB_ALLOY_FLEET 0
upsert_env LAB_ALLOY_FLEET_SNMP 0
upsert_env LAB_ALLOY_FLEET_EVENTS 0
upsert_env LAB_ALLOY_FLEET_NETFLOW 0
upsert_env LAB_ALLOY_FLEET_DISCOVERY 0
upsert_env LAB_ALLOY_SNMP_TOPOLOGY 1
upsert_env LAB_ALLOY_SNMP_TOPOLOGY_INTERVAL 2m
upsert_env LAB_ALLOY_SNMP_STOCK_REF "${LAB_ALLOY_SNMP_STOCK_REF:-0}"

export LAB_KTRANSLATE=1
export LAB_ALLOY_SNMP=1
export LAB_ALLOY_NETFLOW=1
export LAB_ALLOY_SNMPTRAP=1
export LAB_ALLOY_SYSLOG=1
export LAB_ALLOY_FLEET=0
export LAB_ALLOY_FLEET_SNMP=0
export LAB_ALLOY_FLEET_EVENTS=0
export LAB_ALLOY_FLEET_NETFLOW=0
export LAB_ALLOY_FLEET_DISCOVERY=0
export LAB_ALLOY_SNMP_TOPOLOGY=1
export LAB_ALLOY_SNMP_TOPOLOGY_INTERVAL="${LAB_ALLOY_SNMP_TOPOLOGY_INTERVAL:-2m}"
export LAB_ALLOY_SNMP_STOCK_REF="${LAB_ALLOY_SNMP_STOCK_REF:-0}"

mkdir -p "${ROOT}/alloy"
[[ -f "${ROOT}/alloy/snmp-overrides.yml" ]] || echo 'overrides: []' > "${ROOT}/alloy/snmp-overrides.yml"
[[ -f "${ROOT}/alloy/snmp-targets.yml" ]] || echo '[]' > "${ROOT}/alloy/snmp-targets.yml"
[[ -f "${ROOT}/alloy/snmp-targets-cold.yml" ]] || echo '[]' > "${ROOT}/alloy/snmp-targets-cold.yml"
[[ -f "${ROOT}/alloy/snmp-targets-topology.yml" ]] || echo '[]' > "${ROOT}/alloy/snmp-targets-topology.yml"

# Stock snmp_exporter v0.29.0 reference config (LAB_ALLOY_SNMP_STOCK_REF=1 only).
# Fetched from upstream and sha256-verified, not shipped over SSM. Byte-identical to
# the snmp.yml that Alloy embeds (see local/fixtures/alloy-snmp/snmp-stock.yml).
STOCK_SNMP_SHA256="42324a90487757b3aadbb7bbf544d504bcbb6b6ccd09136f36543024fa02d33f"
STOCK_SNMP_URL="https://raw.githubusercontent.com/prometheus/snmp_exporter/v0.29.0/snmp.yml"
if [[ "${LAB_ALLOY_SNMP_STOCK_REF}" == "1" ]]; then
  stock_file="${ROOT}/alloy/snmp-stock.yml"
  if [[ ! -f "${stock_file}" ]] || [[ "$(sha256sum "${stock_file}" | cut -d' ' -f1)" != "${STOCK_SNMP_SHA256}" ]]; then
    info "fetching stock snmp_exporter v0.29.0 snmp.yml"
    curl -fsSL -m 120 -o "${stock_file}.tmp" "${STOCK_SNMP_URL}"
    [[ "$(sha256sum "${stock_file}.tmp" | cut -d' ' -f1)" == "${STOCK_SNMP_SHA256}" ]] \
      || { echo "ERROR: stock snmp.yml sha256 mismatch" >&2; rm -f "${stock_file}.tmp"; exit 1; }
    mv -f "${stock_file}.tmp" "${stock_file}"
  fi
fi

info "discovering the clab management subnet before Alloy starts"
export SKIP_SNMP_IMAGE_EXTRACT="${SKIP_SNMP_IMAGE_EXTRACT:-1}"
bash "${ROOT}/scripts/alloy-snmp-discover.sh"

info "refreshing ktranslate device catalogs after clab IP changes"
bash "${ROOT}/scripts/update-snmp-targets.sh"
COLLECTOR_RUNTIME=k3s bash "${ROOT}/scripts/run-discovery-all.sh"

info "regenerating Alloy ConfigMap (no trap/syslog listeners) + ktranslate replicas=1"
cd "${ROOT}"
python3 scripts/generate-k8s-telemetry.py
if [[ -z "${SNMP_AUTHS:-}" ]]; then
  SNMP_AUTHS=$'auths:\n  public_v2:\n    version: 2\n    community: '"${SNMP_COMMUNITY:-public}"$'\n'
  export SNMP_AUTHS
fi
python3 scripts/k8s-merge-secret-literal.py -n network-lab grafana-cloud-credentials SNMP_AUTHS

info "applying Alloy first so it binds :11620/:1515 (not :1620/:1514)"
kubectl apply -f "${REPO}/k8s/ktranslate-golden/alloy-configmap.yaml"
kubectl apply -f "${REPO}/k8s/ktranslate-golden/alloy.yaml"
kubectl -n network-lab delete pod -l app=alloy --wait=true --timeout=90s || true
kubectl -n network-lab rollout status deploy/alloy --timeout=180s

info "listeners after Alloy recycle (ktranslate may already own 1620/1514; Alloy must not)"
ss -ulnp | grep -E ':1620|:1621|:1622|:11620|:1514|:1515|:2055|:6344|:9995|:6343|:4317' || true
if ss -ulnp | grep ':1620' | grep -q 'alloy'; then
  echo "ERROR: Alloy still bound UDP :1620 — remotecfg or trap receiver still running" >&2
  ss -ulnp | grep ':1620' || true
  exit 1
fi
if ss -ulnp | grep ':1514' | grep -q 'alloy'; then
  echo "ERROR: Alloy still bound UDP :1514 — syslog receiver still running" >&2
  ss -ulnp | grep ':1514' || true
  exit 1
fi

info "applying ktranslate Deployments (replicas=1)"
kubectl apply -f "${REPO}/k8s/ktranslate-golden/ktranslate-snmp.yaml"
kubectl apply -f "${REPO}/k8s/ktranslate-golden/ktranslate-flow.yaml"
kubectl apply -f "${REPO}/k8s/ktranslate-golden/ktranslate-sflow.yaml"
kubectl apply -f "${REPO}/k8s/ktranslate-golden/ktranslate-syslog.yaml"
kubectl apply -f "${REPO}/k8s/ktranslate-golden/gnmic-configmap.yaml"
kubectl apply -f "${REPO}/k8s/ktranslate-golden/gnmic.yaml"
kubectl -n network-lab rollout restart deployment/gnmic

# shellcheck source=snmp-group-utils.sh
source "${ROOT}/scripts/snmp-group-utils.sh"
while IFS= read -r dep; do
  if kubectl -n network-lab get deployment "${dep}" >/dev/null 2>&1; then
    info "rollout ${dep}"
    kubectl -n network-lab rollout status "deployment/${dep}" --timeout=180s
  fi
done < <(k8s_snmp_deployment_names "${ROOT}")
for dep in ktranslate-flow ktranslate-sflow ktranslate-syslog; do
  info "rollout ${dep}"
  kubectl -n network-lab rollout status "deployment/${dep}" --timeout=180s
done
info "rollout gnmic"
kubectl -n network-lab rollout status deployment/gnmic --timeout=180s

export KTRANSLATE_CLAB_HOST
KTRANSLATE_CLAB_HOST="$(
  docker network inspect "${CLAB_NETWORK:-clab}" -f '{{(index .IPAM.Config 0).Gateway}}' 2>/dev/null || echo 172.20.20.1
)"
info "retarget traps/syslog/sFlow/softflowd → ktranslate + Alloy dual-write (${KTRANSLATE_CLAB_HOST})"
export COLLECTOR_RUNTIME=k3s
bash scripts/reload-ktranslate-devices.sh || true
bash scripts/snmp-trap-config.sh
bash scripts/syslog-config.sh
bash scripts/sflow-config.sh
bash scripts/softflowd.sh
if [[ -f scripts/traffic.sh ]]; then
  bash scripts/traffic.sh || true
fi
if [[ -f scripts/emit-events.sh ]]; then
  bash scripts/emit-events.sh || true
fi
if [[ "${LAB_LOG_EVENTS:-1}" == "1" ]] && [[ "${LAB_LOG_DISABLE:-0}" != "1" ]] && [[ -f scripts/lab-log-events.sh ]]; then
  bash scripts/lab-log-events.sh start || true
fi
if command -v systemctl >/dev/null 2>&1 && [[ -f scripts/lab-journal-otlp.service ]]; then
  install -m 0644 scripts/lab-journal-otlp.service /etc/systemd/system/lab-journal-otlp.service
  systemctl daemon-reload
  systemctl enable lab-journal-otlp.service || true
  systemctl restart lab-journal-otlp.service || true
fi

info "listeners"
ss -ulnp | grep -E ':1620|:1621|:1622|:11620|:1514|:1515|:2055|:6344|:9995|:6343|:4317' || true
info "deployments"
kubectl -n network-lab get deploy -o custom-columns=NAME:.metadata.name,READY:.status.readyReplicas,DESIRED:.spec.replicas
info "parallel restore done — ktranslate 1620/1621/1622/1514/9995/6343; Alloy 11620/1515/2055/6344 + SNMP"
