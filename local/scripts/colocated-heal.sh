#!/usr/bin/env bash
# Idempotent heal for a running colocated EC2 (systemd telemetry failed, flow-dns stale, etc.).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

export HOME="${HOME:-/root}"
export KUBECONFIG="${KUBECONFIG:-/etc/rancher/k3s/k3s.yaml}"
export COLLECTOR_RUNTIME=k3s
export LAB_FABRIC_PROFILE=colocated
export KTRANSLATE_OTEL_ENDPOINT="${KTRANSLATE_OTEL_ENDPOINT:-http://127.0.0.1:4317/}"

log() { echo "$(date -Is) [colocated-heal] $*"; }

log "fabric sanity"
bash scripts/colocated-fabric-sanity.sh

log "refresh Alloy SNMP management-subnet discovery"
bash scripts/alloy-snmp-discover.sh || log "alloy-snmp-discover skipped"

log "sync flow-dns + ktranslate device consumers"
bash scripts/reload-ktranslate-devices.sh

log "post-telemetry sidecars (softflowd, sFlow, syslog, traps, traffic)"
bash scripts/post-telemetry-config.sh

if [[ "${LAB_LOG_EVENTS:-1}" == "1" ]] && [[ "${LAB_LOG_DISABLE:-0}" != "1" ]]; then
  bash scripts/lab-log-events.sh start || log "lab-log-events start skipped"
fi

if command -v systemctl >/dev/null 2>&1 && [[ -f scripts/lab-journal-otlp.service ]]; then
  install -m 0644 scripts/lab-journal-otlp.service /etc/systemd/system/lab-journal-otlp.service
  systemctl daemon-reload
  systemctl enable --now lab-journal-otlp.service || log "lab-journal-otlp start failed"
fi

log "telemetry sanity"
bash scripts/colocated-telemetry-sanity.sh

systemctl reset-failed network-o11y-telemetry 2>/dev/null || true
log "heal complete"
