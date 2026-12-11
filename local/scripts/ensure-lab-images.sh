#!/usr/bin/env bash
# Ensure KTRANSLATE_IMAGE (and optional ALLOY_IMAGE) exist in both Docker and k3s containerd.
#
# Handles:
#   - Exporting an already-imported k3s ctr image into Docker (fast, offline)
#   - Building srl-local/ktranslate:* from Mesverrum/ktranslate (fix/operational-log-levels)
#   - Pulling ECR images (*.dkr.ecr.<region>.amazonaws.com/*) when AWS IAM/CLI is available
#   - Importing Docker images into k3s ctr so imagePullPolicy: IfNotPresent succeeds offline
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"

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

log()  { echo "$(date -Is) [ensure-images] $*"; }
warn() { echo "WARNING: [ensure-images] $*" >&2; }

KTRANSLATE_IMAGE="${KTRANSLATE_IMAGE:-srl-local/ktranslate:oplog-fix}"
KTRANSLATE_IMAGE="${KTRANSLATE_IMAGE#docker.io/}"
ALLOY_IMAGE="${ALLOY_IMAGE:-}"
ALLOY_IMAGE="${ALLOY_IMAGE#docker.io/}"
ECR_ALLOY_IMAGE="${ECR_ALLOY_IMAGE:-}"
KTRANSLATE_BRANCH="${KTRANSLATE_BRANCH:-fix/operational-log-levels}"

in_docker() {
  local img="$1"
  docker image inspect "${img}" >/dev/null 2>&1 || docker image inspect "docker.io/${img}" >/dev/null 2>&1
}

in_k3s() {
  local img="$1"
  command -v k3s >/dev/null 2>&1 || return 1
  k3s ctr images ls -q 2>/dev/null | grep -qxE "(docker\.io/|library/|docker\.io/library/)?${img}"
}

k3s_image_ref() {
  local img="$1"
  k3s ctr images ls -q 2>/dev/null | grep -xE "(docker\.io/|library/|docker\.io/library/)?${img}" | head -n1
}

ecr_login_for_ref() {
  local img="$1"
  [[ "${img}" =~ ^([0-9]+\.dkr\.ecr\.([a-z0-9-]+)\.amazonaws\.com)/ ]] || return 1
  local reg="${BASH_REMATCH[1]}" region="${BASH_REMATCH[2]}"
  command -v aws >/dev/null 2>&1 || return 1
  aws ecr get-login-password --region "${region}" | docker login --username AWS --password-stdin "${reg}" >/dev/null
}

pull_image() {
  local img="$1"
  if [[ "${img}" == *".dkr.ecr."*".amazonaws.com/"* ]]; then
    ecr_login_for_ref "${img}" || { warn "ECR login failed for ${img}"; return 1; }
  fi
  docker pull "${img}"
}

sync_image() {
  local img="$1" kind="$2"
  [[ -n "${img}" ]] || return 0

  if ! in_docker "${img}"; then
    local kref=""
    if command -v k3s >/dev/null 2>&1; then
      kref="$(k3s_image_ref "${img}" || true)"
    fi
    if [[ -n "${kref}" ]]; then
      log "exporting ${kref} from k3s containerd into Docker"
      k3s ctr images export - "${kref}" | docker load >/dev/null
      if ! in_docker "${img}" && in_docker "${kref}"; then
        docker tag "${kref}" "${img}"
      fi
    elif [[ "${kind}" == "ktranslate" && "${img}" == srl-local/ktranslate:* ]]; then
      log "building ${img} from branch ${KTRANSLATE_BRANCH}"
      KTRANSLATE_DEV_TAG="${img}" KTRANSLATE_BRANCH="${KTRANSLATE_BRANCH}" \
        bash "${ROOT}/scripts/build-ktranslate-dev-image.sh"
    elif [[ "${kind}" == "alloy" && -n "${ECR_ALLOY_IMAGE}" ]]; then
      log "pulling ${ECR_ALLOY_IMAGE} -> ${img}"
      pull_image "${ECR_ALLOY_IMAGE}"
      [[ "${ECR_ALLOY_IMAGE}" == "${img}" ]] || docker tag "${ECR_ALLOY_IMAGE}" "${img}"
    elif [[ "${kind}" == "alloy" && "${img}" == srl-local/alloy:* ]]; then
      if [[ "${ALLOY_ALLOW_UPSTREAM_FALLBACK:-0}" == "1" ]]; then
        warn "${img} missing locally and ECR_ALLOY_IMAGE unset — falling back to grafana/alloy:latest"
        pull_image "grafana/alloy:latest"
        docker tag "grafana/alloy:latest" "${img}"
      else
        echo "ERROR: ${img} missing in Docker/k3s and ECR_ALLOY_IMAGE is unset" >&2
        return 1
      fi
    else
      log "pulling ${img}"
      pull_image "${img}"
    fi
  else
    log "Docker already has ${img}"
  fi

  if command -v k3s >/dev/null 2>&1 && ! in_k3s "${img}"; then
    log "importing ${img} into k3s containerd"
    docker save "${img}" | k3s ctr images import - >/dev/null
  elif command -v k3s >/dev/null 2>&1; then
    log "k3s containerd already has ${img}"
  fi
}

sync_image "${KTRANSLATE_IMAGE}" "ktranslate"
if [[ -n "${ALLOY_IMAGE}" ]]; then
  sync_image "${ALLOY_IMAGE}" "alloy"
fi
