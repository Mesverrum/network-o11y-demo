#!/usr/bin/env bash
# Reload ktranslate Deployments on colocated k3s (called by reconciler RELOAD_COMMAND).
set -euo pipefail

REPO_ROOT="${REPO_ROOT:-/opt/network-o11y-demo}"
LOCAL="${REPO_ROOT}/local"
export KUBECONFIG="${KUBECONFIG:-/etc/rancher/k3s/k3s.yaml}"
export COLLECTOR_RUNTIME=k3s

exec bash "${LOCAL}/scripts/reload-ktranslate-devices.sh"
