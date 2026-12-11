#!/usr/bin/env bash
# Colocated reference: k3s telemetry from local/ golden path (+ optional Fleet sidecar bootstrap).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

log() { echo "$(date -Is) [colocated-telemetry] $*"; }

export HOME="${HOME:-/root}"
export KUBECONFIG="${KUBECONFIG:-/etc/rancher/k3s/k3s.yaml}"
export COLLECTOR_RUNTIME=k3s
export LAB_FABRIC_PROFILE=colocated
export KTRANSLATE_OTEL_ENDPOINT="${KTRANSLATE_OTEL_ENDPOINT:-http://127.0.0.1:4317/}"

if [[ -f "${ROOT}/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source <(sed 's/\r$//' "${ROOT}/.env" | awk -F= '
    /^[[:space:]]*#/ || NF<2 { next }
    {
      key=$1
      gsub(/^[[:space:]]+|[[:space:]]+$/, "", key)
      if (key != "" && !(key in ENVIRON && ENVIRON[key] != "")) print
    }
  ')
  set +a
fi

log "ensuring host dependencies"
bash scripts/colocated-host-deps.sh

log "ensuring ktranslate and Alloy images in Docker + k3s containerd"
bash scripts/ensure-lab-images.sh

# stage-fabric-profile.sh copies the colocated configs over the tracked configs/fabric/. A git
# sync of the deploy checkout reverts that copy, so restage (idempotent) before the sanity check.
LAB_FABRIC_PROFILE="${LAB_FABRIC_PROFILE:-colocated}" bash scripts/stage-fabric-profile.sh

log "waiting for fabric sanity (systemd should have finished fabric unit)"
bash scripts/colocated-fabric-sanity.sh

log "stopping stray compose collectors (k3s owns telemetry on this host)"
bash scripts/stop-compose-collectors.sh || true

# shellcheck source=snmp-group-utils.sh
source "${ROOT}/scripts/snmp-group-utils.sh"

if [[ "${SIDECAR_MANAGED:-1}" == "1" ]]; then
  log "SIDECAR_MANAGED=1 — deploying base k3s telemetry (Alloy + flow-dns + gnmic + listeners)"
  ALLOW_EMPTY_GROUPS=1 bash scripts/deploy-ktranslate-golden.sh

  log "ensuring SNMP enabled on SRL nodes before Fleet-driven discovery"
  bash scripts/enable-snmp-srl.sh

  log "installing & starting Fleet sidecar (ktrans-sidecar.service)"
  bash "${ROOT}/fleet-control/sidecar/install-host.sh"

  if systemctl is-active --quiet ktrans-sidecar.service; then
    wait_sec="${SIDECAR_BOOTSTRAP_WAIT_SEC:-420}"
    deadline=$(( $(date +%s) + wait_sec ))
    log "waiting up to ${wait_sec}s for ktrans-sidecar initial Fleet sync & apply"
    while (( $(date +%s) < deadline )); do
      if [[ -f /var/lib/ktrans-sidecar/state/status.json ]]; then
        read -r st sites_cnt hold < <(python3 -c '
import json
d = json.load(open("/var/lib/ktrans-sidecar/state/status.json"))
print(d.get("status", "waiting"), len(d.get("sites") or {}), d.get("hold") or "-")
' 2>/dev/null || echo "waiting 0 -")
        if [[ "${st}" == "ok" && "${sites_cnt}" -gt 0 ]]; then
          log "sidecar converged: status=${st} sites=${sites_cnt}"
          break
        elif [[ "${st}" == "ok" && "${sites_cnt}" == "0" ]]; then
          log "sidecar online with 0 declared Fleet sites — awaiting site pipelines from Fleet Management"
          break
        elif [[ "${st}" == "blocked" || "${st}" == "degraded" ]]; then
          log "sidecar status=${st} hold=${hold} (continuing wait or inspect /var/lib/ktrans-sidecar/state/status.json)"
          [[ "${hold}" == "port_conflict" || "${hold}" == "apply_failed_awaiting_change" ]] && break
        fi
      fi
      sleep 10
    done
  else
    log "ktrans-sidecar.service inactive (missing FM token in SSM) — base k3s infra ready; add token then systemctl start ktrans-sidecar"
  fi
else
  log "ensuring colocated site-scoped SNMP groups (srl-hq / srl-branch1 / srl-branch2)"
  bash scripts/colocated-snmp-groups.sh

  log "deploying ktranslate-golden to k3s (regenerate manifests for this host)"
  bash scripts/deploy-ktranslate-golden.sh

  log "ensuring SNMP enabled on SRL nodes before discovery"
  bash scripts/enable-snmp-srl.sh

  log "SNMP discovery (per-site TARGETS -> state/devices-*.yaml)"
  bash scripts/update-snmp-targets.sh
  MIN_DEVICES="${COLOCATED_MIN_SRL_DEVICES:-5}"
  device_count="$(snmp_total_discovered_devices "${ROOT}")"
  [[ "${device_count}" =~ ^[0-9]+$ ]] || device_count=0
  DISCOVERY_ATTEMPTS="${COLOCATED_DISCOVERY_ATTEMPTS:-3}"
  disc_ok=0
  if [[ "${device_count}" -ge "${MIN_DEVICES}" ]]; then
    log "device catalogs already have ${device_count} devices — syncing collectors"
    export COLLECTOR_RUNTIME=k3s
    bash scripts/reload-ktranslate-devices.sh || true
    disc_ok=1
  else
    for attempt in $(seq 1 "${DISCOVERY_ATTEMPTS}"); do
      log "discovery attempt ${attempt}/${DISCOVERY_ATTEMPTS}"
      if COLLECTOR_RUNTIME=k3s bash scripts/run-discovery-all.sh; then
        disc_ok=1
        break
      fi
      log "discovery failed — retry in 30s"
      sleep 30
    done
  fi
  [[ "${disc_ok}" -eq 1 ]] || {
    log "SNMP discovery failed after ${DISCOVERY_ATTEMPTS} attempts"
    exit 1
  }
fi

export KTRANSLATE_CLAB_HOST="$(
  docker network inspect "${CLAB_NETWORK:-clab}" -f '{{(index .IPAM.Config 0).Gateway}}' 2>/dev/null || true
)"
[[ -n "$KTRANSLATE_CLAB_HOST" ]] || KTRANSLATE_CLAB_HOST="172.20.20.1"
log "collector clab host=${KTRANSLATE_CLAB_HOST}"

device_count="$(snmp_total_discovered_devices "${ROOT}")"
[[ "${device_count}" =~ ^[0-9]+$ ]] || device_count=0

if [[ "${SIDECAR_MANAGED:-1}" != "1" || "${device_count}" -gt 0 ]]; then
  if ! bash scripts/post-telemetry-config.sh; then
    log "post-telemetry-config failed"
    exit 1
  fi
else
  log "no discovered SNMP groups yet (SIDECAR_MANAGED=1); skipping switch exporter wiring until Fleet pushes sites"
fi

if [[ "${LAB_LOG_EVENTS:-1}" == "1" ]] && [[ "${LAB_LOG_DISABLE:-0}" != "1" ]]; then
  bash scripts/lab-log-events.sh start || log "lab-log-events start skipped"
fi

if command -v systemctl >/dev/null 2>&1 && [[ -f scripts/lab-journal-otlp.service ]]; then
  install -m 0644 scripts/lab-journal-otlp.service /etc/systemd/system/lab-journal-otlp.service
  systemctl daemon-reload
  systemctl enable --now lab-journal-otlp.service || log "lab-journal-otlp start failed"
fi

bash scripts/colocated-telemetry-sanity.sh

if [[ "${SIDECAR_MANAGED:-1}" != "1" || "${device_count}" -gt 0 ]]; then
  make traffic || true
fi
make status || true
log "telemetry ready"
