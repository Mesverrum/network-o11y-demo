#!/usr/bin/env bash
# Idempotently install/update ktrans-sidecar on the colocated k3s host.
#
# - Installs python3-pyyaml & net-snmp-utils if missing
# - Seeds /var/lib/ktrans-sidecar/local-secrets/<site>.env (credentials only, 0600)
# - Writes /etc/ktrans-sidecar/sidecar.env (0600) with RELOAD_COMMAND & UPGRADE_COMMAND
# - Installs ktrans-sidecar.service into /etc/systemd/system
# - Fetches /etc/ktrans-sidecar/fm.env from SSM if available and enables/starts the unit
#
# Flags:
#   --seed-only        Write sidecar.env, local-secrets, and unit without starting the service
#   --refresh-secrets  Overwrite existing local-secrets/<site>.env from groups/*.env(.sample)
set -euo pipefail

REPO_ROOT="${REPO_ROOT:-/opt/network-o11y-demo}"
LOCAL="${REPO_ROOT}/local"
SIDECAR="${LOCAL}/fleet-control/sidecar"
SEED_ONLY=0
REFRESH_SECRETS=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --seed-only) SEED_ONLY=1; shift ;;
    --refresh-secrets) REFRESH_SECRETS=1; shift ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done

log() { echo "$(date -Is) [install-sidecar] $*"; }

if [[ "$(id -u)" -ne 0 ]]; then
  echo "ERROR: must run as root" >&2
  exit 1
fi

if ! python3 -c 'import yaml' >/dev/null 2>&1; then
  log "installing python3-pyyaml"
  dnf install -y python3-pyyaml >/dev/null
fi
if ! command -v snmpget >/dev/null 2>&1; then
  log "installing net-snmp-utils"
  dnf install -y net-snmp-utils >/dev/null
fi

find "${LOCAL}/scripts" -name '*.sh' -exec chmod +x {} + 2>/dev/null || true
find "${SIDECAR}" -name '*.sh' -exec chmod +x {} + 2>/dev/null || true

install -d -m 0700 /etc/ktrans-sidecar /var/lib/ktrans-sidecar/state /var/lib/ktrans-sidecar/local-secrets

# Seed stripped SNMP credentials into LOCAL_SECRETS_DIR from local/groups/*.env (or *.env.sample).
python3 - "${LOCAL}/groups" /var/lib/ktrans-sidecar/local-secrets "${REFRESH_SECRETS}" <<'PY'
import os
import pathlib
import sys

groups_dir = pathlib.Path(sys.argv[1])
secrets_dir = pathlib.Path(sys.argv[2])
refresh = sys.argv[3] == "1"
strip_keys = {"GROUP", "TARGETS", "DISCOVERY_SOURCE"}

sources = sorted(groups_dir.glob("*.env"))
if not sources:
    sources = sorted(groups_dir.glob("srl-*.env.sample"))

for src in sources:
    site = src.name
    if site.endswith(".env.sample"):
        site = site[: -len(".env.sample")]
    elif site.endswith(".env"):
        site = site[: -len(".env")]
    dest = secrets_dir / f"{site}.env"
    if dest.exists() and not refresh:
        os.chmod(dest, 0o600)
        continue
    kept = []
    for raw in src.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        if k.strip() in strip_keys:
            continue
        kept.append(f"{k.strip()}={v.strip()}")
    tmp = dest.with_suffix(".env.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(kept) + "\n")
    os.chmod(tmp, 0o600)
    os.replace(tmp, dest)
    print(f"seeded {dest} from {src.name}")
PY

read_env_val() {
  local key="$1" file="$2"
  [[ -f "$file" ]] || return 0
  awk -F= -v k="$key" '$1 == k { sub(/^[^=]*=/, ""); gsub(/["\r]/, ""); print; exit }' "$file"
}

ENV_FILE="${LOCAL}/.env"
ACTIVE_K="${ACTIVE_KTRANSLATE_IMAGE:-$(read_env_val KTRANSLATE_IMAGE "$ENV_FILE")}"
ACTIVE_K="${ACTIVE_K:-srl-local/ktranslate:oplog-fix}"
ACTIVE_K="${ACTIVE_K#docker.io/}"

ACTIVE_A="${ACTIVE_ALLOY_IMAGE:-$(read_env_val ALLOY_IMAGE "$ENV_FILE")}"
ACTIVE_A="${ACTIVE_A:-grafana/alloy:v1.22.1}"
ACTIVE_A="${ACTIVE_A#docker.io/}"

FLEET_BASE="${FLEET_BASE:-https://fleet-management-prod-028.grafana.net}"
FLEET_INSTANCE_ID="${FLEET_INSTANCE_ID:-1544961}"
FM_TOKEN_PARAM="${FM_TOKEN_PARAM:-/network-o11y-demo/ktrans-sidecar/fm-token}"
COLLECTOR_ID="${SIDECAR_COLLECTOR_ID:-${COLLECTOR_ID:-ktrans-sidecar-colo}}"
COLLECTOR_NAME="${SIDECAR_COLLECTOR_NAME:-${COLLECTOR_NAME:-colocated-k3s}}"
# Default JSON lives in its own variable: "${X:-{...}}" closes the expansion at the first brace
# and appends the last one to any value that is already set.
_default_attrs='{"site":"colocated","role":"ktrans-sidecar"}'
COLLECTOR_ATTRIBUTES="${SIDECAR_ATTRIBUTES:-${COLLECTOR_ATTRIBUTES:-${_default_attrs}}}"
POLL_SECONDS="${POLL_SECONDS:-30}"

tmp_env="$(mktemp /etc/ktrans-sidecar/.sidecar.XXXXXX)"
trap 'rm -f "$tmp_env"' EXIT
cat >"$tmp_env" <<EOF
FLEET_BASE=${FLEET_BASE}
FLEET_INSTANCE_ID=${FLEET_INSTANCE_ID}
FM_TOKEN_PARAM=${FM_TOKEN_PARAM}
COLLECTOR_ID=${COLLECTOR_ID}
COLLECTOR_NAME=${COLLECTOR_NAME}
COLLECTOR_ATTRIBUTES='${COLLECTOR_ATTRIBUTES}'
POLL_SECONDS=${POLL_SECONDS}
APPLY_BACKEND=k3s
K3S_APPLY_SCRIPT=${SIDECAR}/apply-k3s.sh
RELOAD_COMMAND=${SIDECAR}/reload-k3s.sh
UPGRADE_COMMAND=${SIDECAR}/upgrade-k3s.sh
STATE_DIR=/var/lib/ktrans-sidecar/state
LOCAL_SECRETS_DIR=/var/lib/ktrans-sidecar/local-secrets
GROUPS_DIR=${LOCAL}/groups
LISTENERS_JSON=${LOCAL}/listeners.json
LIVE_GROUPS_DIR=${LOCAL}/groups
LIVE_LISTENERS_JSON=${LOCAL}/listeners.json
ACTIVE_KTRANSLATE_IMAGE=${ACTIVE_K}
ACTIVE_ALLOY_IMAGE=${ACTIVE_A}
EOF
chmod 0600 "$tmp_env"
mv -f "$tmp_env" /etc/ktrans-sidecar/sidecar.env
log "wrote /etc/ktrans-sidecar/sidecar.env (ktranslate=${ACTIVE_K} alloy=${ACTIVE_A})"

install -m 0644 "${LOCAL}/scripts/ktrans-sidecar.service" /etc/systemd/system/ktrans-sidecar.service
systemctl daemon-reload
systemctl enable ktrans-sidecar.service

if [[ "${SEED_ONLY}" == "1" ]]; then
  log "seed-only complete"
  exit 0
fi

if bash "${SIDECAR}/fetch-fm-token.sh" 2>/dev/null; then
  systemctl restart ktrans-sidecar.service
  log "ktrans-sidecar.service active=$(systemctl is-active ktrans-sidecar.service)"
else
  if [[ -f /etc/ktrans-sidecar/fm.env ]]; then
    systemctl restart ktrans-sidecar.service
    log "SSM fetch skipped; kept existing /etc/ktrans-sidecar/fm.env (active=$(systemctl is-active ktrans-sidecar.service))"
  elif [[ "${REQUIRE_FM_TOKEN:-0}" == "1" ]]; then
    log "ERROR: SSM parameter ${FM_TOKEN_PARAM} missing"
    exit 1
  else
    log "WARN: SSM parameter ${FM_TOKEN_PARAM} not found yet — put FM token there then: systemctl start ktrans-sidecar.service"
  fi
fi
