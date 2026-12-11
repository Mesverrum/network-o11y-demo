#!/usr/bin/env bash
# Colocated reference: ContainerLab fabric only (no compose collectors).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

export HOME="${HOME:-/root}"
export LAB_FABRIC_PROFILE=colocated

log() { echo "$(date -Is) [colocated-fabric] $*"; }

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

log "deployment.host=$(bash scripts/host-id.sh) fabric=${LAB_FABRIC_PROFILE}"
bash scripts/write-compose-host-env.sh
bash scripts/stage-fabric-profile.sh

if [[ "${SIDECAR_MANAGED:-1}" == "1" ]]; then
  ALLOW_EMPTY_GROUPS=1 make generate bootstrap
  for tool in docker containerlab envsubst yq; do
    command -v "$tool" >/dev/null 2>&1 || { log "ERROR: $tool not found"; exit 1; }
  done
  docker compose version >/dev/null 2>&1 || { log "ERROR: docker compose not found"; exit 1; }
  [[ -f "${ROOT}/.env" ]] || { log "ERROR: missing .env"; exit 1; }
else
  make generate bootstrap
  if ! make check; then
    log "make check failed"
    exit 1
  fi
fi

mkdir -p config state
chown -R 1000:1000 config state 2>/dev/null || true

if docker ps --format '{{.Names}}' | grep -qE '^spine1$'; then
  log "fabric already running — stabilize + sanity"
  make fabric-stabilize
  bash scripts/colocated-fabric-sanity.sh
else
  log "cold start — destroy stale lab then staggered colocated fabric-up"
  bash scripts/clab.sh destroy || true
  bash scripts/colocated-fabric-up.sh
fi

log "fabric ready"
