#!/usr/bin/env bash
# Finish colocated EC2 bootstrap: .env, site SNMP groups, systemd units, start lab.
# Called from terraform userdata.sh.tpl (after git clone + colocated-host-deps.sh).
# Manual recovery: export GC_OTLP_* (or source local/.env) then run this script.
set -euxo pipefail

REPO_ROOT="${REPO_ROOT:-/opt/network-o11y-demo}"
LAB_ROOT="${LAB_ROOT:-${REPO_ROOT}/local}"

log() { echo "$(date -Is) [colocated-ec2-bootstrap] $*"; }

install_systemd_units() {
  cat >/etc/systemd/system/network-o11y-fabric.service <<'UNIT'
[Unit]
Description=Network O11y ContainerLab fabric (no compose collectors)
After=docker.service network-online.target
Wants=docker.service network-online.target

[Service]
Type=oneshot
RemainAfterExit=yes
WorkingDirectory=/opt/network-o11y-demo/local
Environment=HOME=/root
Environment=LAB_FABRIC_PROFILE=colocated
Environment=PATH=/usr/local/bin:/usr/bin:/bin
ExecStart=/bin/bash /opt/network-o11y-demo/local/scripts/colocated-fabric-bringup.sh
ExecStop=/bin/bash -lc 'cd /opt/network-o11y-demo/local && docker ps -q | xargs -r docker stop'
TimeoutStartSec=3600

[Install]
WantedBy=multi-user.target
UNIT

  cat >/etc/systemd/system/network-o11y-telemetry.service <<'UNIT'
[Unit]
Description=Network O11y ktranslate-golden on k3s
After=network-o11y-fabric.service k3s.service docker.service
Wants=k3s.service
Requires=network-o11y-fabric.service

[Service]
Type=oneshot
RemainAfterExit=yes
WorkingDirectory=/opt/network-o11y-demo/local
Environment=HOME=/root
Environment=LAB_FABRIC_PROFILE=colocated
Environment=COLLECTOR_RUNTIME=k3s
Environment=KUBECONFIG=/etc/rancher/k3s/k3s.yaml
Environment=KTRANSLATE_OTEL_ENDPOINT=http://127.0.0.1:4317/
Environment=PATH=/usr/local/bin:/usr/bin:/bin
ExecStart=/bin/bash /opt/network-o11y-demo/local/scripts/colocated-telemetry-bringup.sh
ExecStop=/bin/bash -lc 'kubectl delete -k /opt/network-o11y-demo/k8s/ktranslate-golden --ignore-not-found=true || true'
TimeoutStartSec=3600

[Install]
WantedBy=multi-user.target
UNIT
}

# Load existing .env when terraform/user did not export OTLP vars.
if [[ -f "${LAB_ROOT}/.env" && -z "${GC_OTLP_URL:-}" ]]; then
  set -a
  # shellcheck disable=SC1091
  source <(sed 's/\r$//' "${LAB_ROOT}/.env")
  set +a
fi

KTRANS_HOST="${KTRANS_HOST:-aws-colocated-lab}"
LAB_TESTER_ID="${LAB_TESTER_ID:-aws-colocated-lab}"

: "${GC_OTLP_URL:?GC_OTLP_URL required}"
: "${GC_OTLP_ACCOUNT:?GC_OTLP_ACCOUNT required}"
: "${GC_OTLP_KEY:?GC_OTLP_KEY required}"

if [[ -n "${GC_OTLP_URL_2:-}${GC_OTLP_ACCOUNT_2:-}${GC_OTLP_KEY_2:-}" ]]; then
  : "${GC_OTLP_URL_2:?GC_OTLP_URL_2 required when any GC_OTLP_*_2 is set}"
  : "${GC_OTLP_ACCOUNT_2:?GC_OTLP_ACCOUNT_2 required when any GC_OTLP_*_2 is set}"
  : "${GC_OTLP_KEY_2:?GC_OTLP_KEY_2 required when any GC_OTLP_*_2 is set}"
fi
if [[ -n "${GC_OTLP_URL_3:-}${GC_OTLP_ACCOUNT_3:-}${GC_OTLP_KEY_3:-}" ]]; then
  : "${GC_OTLP_URL_3:?GC_OTLP_URL_3 required when any GC_OTLP_*_3 is set}"
  : "${GC_OTLP_ACCOUNT_3:?GC_OTLP_ACCOUNT_3 required when any GC_OTLP_*_3 is set}"
  : "${GC_OTLP_KEY_3:?GC_OTLP_KEY_3 required when any GC_OTLP_*_3 is set}"
fi

install -d -m 0755 "${LAB_ROOT}/groups" "${LAB_ROOT}/config" "${LAB_ROOT}/state"

{
  cat <<ENV
GC_OTLP_URL=${GC_OTLP_URL}
GC_OTLP_ACCOUNT=${GC_OTLP_ACCOUNT}
GC_OTLP_KEY=${GC_OTLP_KEY}
ENV
  if [[ -n "${GC_OTLP_URL_2:-}" ]]; then
    cat <<ENV
GC_OTLP_URL_2=${GC_OTLP_URL_2}
GC_OTLP_ACCOUNT_2=${GC_OTLP_ACCOUNT_2}
GC_OTLP_KEY_2=${GC_OTLP_KEY_2}
ENV
  fi
  if [[ -n "${GC_OTLP_URL_3:-}" ]]; then
    cat <<ENV
GC_OTLP_URL_3=${GC_OTLP_URL_3}
GC_OTLP_ACCOUNT_3=${GC_OTLP_ACCOUNT_3}
GC_OTLP_KEY_3=${GC_OTLP_KEY_3}
ENV
  fi
  cat <<ENV
KTRANS_HOST=${KTRANS_HOST}
LAB_TESTER_ID=${LAB_TESTER_ID}
LAB_FABRIC_PROFILE=colocated
CLAB_NETWORK=clab
COLLECTOR_RUNTIME=k3s
KTRANSLATE_OTEL_ENDPOINT=http://127.0.0.1:4317
KTRANSLATE_IMAGE=quay.io/kentik/ktranslate:latest
GNMIC_IMAGE=ghcr.io/openconfig/gnmic:latest
FLOW_DNS_UPSTREAM=169.254.169.253
LAB_AUTO_INTERNET_PROBES=0
LAB_AUTO_SYNTHETIC_TRAPS=0
ENV
} >"${LAB_ROOT}/.env"
chmod 0600 "${LAB_ROOT}/.env"

export LAB_FABRIC_PROFILE=colocated
export HOME="${HOME:-/root}"

log "installing site SNMP groups (srl-hq, srl-branch1, srl-branch2)"
bash "${LAB_ROOT}/scripts/colocated-snmp-groups.sh"

log "installing systemd units"
install_systemd_units
systemctl daemon-reload
systemctl enable network-o11y-fabric.service network-o11y-telemetry.service

log "starting fabric (ContainerLab — may take ~10 min)"
systemctl reset-failed network-o11y-fabric.service network-o11y-telemetry.service 2>/dev/null || true
systemctl start network-o11y-fabric.service

log "starting telemetry (k3s collectors)"
systemctl start network-o11y-telemetry.service

log "enabling colocated watch timer + journal streamer"
install -m 0644 "${LAB_ROOT}/scripts/network-o11y-watch.service" /etc/systemd/system/network-o11y-watch.service
install -m 0644 "${LAB_ROOT}/scripts/network-o11y-watch.timer" /etc/systemd/system/network-o11y-watch.timer
install -m 0644 "${LAB_ROOT}/scripts/lab-journal-otlp.service" /etc/systemd/system/lab-journal-otlp.service
systemctl daemon-reload
systemctl enable --now network-o11y-watch.timer lab-journal-otlp.service

log "fabric=$(systemctl is-active network-o11y-fabric) telemetry=$(systemctl is-active network-o11y-telemetry)"
