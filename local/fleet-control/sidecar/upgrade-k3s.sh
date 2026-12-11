#!/usr/bin/env bash
# Upgrade ktranslate / Alloy images on colocated k3s (called by reconciler UPGRADE_COMMAND).
set -euo pipefail

REPO_ROOT="${REPO_ROOT:-/opt/network-o11y-demo}"
LOCAL="${REPO_ROOT}/local"
ENV_FILE="${LOCAL}/.env"
SIDECAR_ENV="${SIDECAR_ENV:-/etc/ktrans-sidecar/sidecar.env}"
export KUBECONFIG="${KUBECONFIG:-/etc/rancher/k3s/k3s.yaml}"
export COLLECTOR_RUNTIME=k3s
export LAB_FABRIC_PROFILE="${LAB_FABRIC_PROFILE:-colocated}"
export HOME="${HOME:-/root}"

[[ -f "${ENV_FILE}" ]] || { echo "missing ${ENV_FILE}" >&2; exit 1; }

upsert_kv() {
  local key="$1" val="$2" file="$3"
  if grep -qE "^${key}=" "${file}"; then
    sed -i "s|^${key}=.*|${key}=${val}|" "${file}"
  else
    printf '\n%s=%s\n' "${key}" "${val}" >> "${file}"
  fi
}

if [[ -n "${KTRANSLATE_IMAGE:-}" ]]; then
  KTRANSLATE_IMAGE="${KTRANSLATE_IMAGE#docker.io/}"
  upsert_kv KTRANSLATE_IMAGE "${KTRANSLATE_IMAGE}" "${ENV_FILE}"
fi
if [[ -n "${ALLOY_IMAGE:-}" ]]; then
  ALLOY_IMAGE="${ALLOY_IMAGE#docker.io/}"
  upsert_kv ALLOY_IMAGE "${ALLOY_IMAGE}" "${ENV_FILE}"
fi

bash "${LOCAL}/scripts/ensure-lab-images.sh"
ALLOW_EMPTY_GROUPS=1 bash "${LOCAL}/scripts/deploy-ktranslate-golden.sh"

if [[ -w "${SIDECAR_ENV}" ]]; then
  [[ -n "${KTRANSLATE_IMAGE:-}" ]] && upsert_kv ACTIVE_KTRANSLATE_IMAGE "${KTRANSLATE_IMAGE}" "${SIDECAR_ENV}"
  [[ -n "${ALLOY_IMAGE:-}" ]] && upsert_kv ACTIVE_ALLOY_IMAGE "${ALLOY_IMAGE}" "${SIDECAR_ENV}"
fi
