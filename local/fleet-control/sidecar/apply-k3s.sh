#!/usr/bin/env bash
# Apply Fleet-rendered ktranslate state on the colocated k3s host.
#
# Called by reconciler.py when APPLY_BACKEND=k3s. The reconciler has already written
# $GROUPS_DIR/<site>.env and $LISTENERS_JSON. This script only moves the k3s side:
#   1. deploy-ktranslate-golden.sh  (generate groups, poller/catalog/listener manifests, kubectl apply, no prune)
#   2. run-colocated-discovery.sh   for each site whose targets or rescan nonce changed (SKIP_RELOAD=1)
#   3. deploy-ktranslate-golden.sh  again, so device catalogs built from the new discovery reach the cluster
#   4. reload-ktranslate-devices.sh once, only if something was rescanned
#
# Inputs from the reconciler: GROUPS_DIR, LISTENERS_JSON, CHANGED_GROUPS, RESCAN_GROUPS,
# REMOVED_GROUPS, SIDECAR_HASH. Operator env: REPO_ROOT (default /opt/network-o11y-demo),
# APPLY_DRY_RUN=1 prints the plan and runs nothing. ALLOW_DIRTY=1 skips the clean-checkout check.
#
# Removed sites are reported, never deleted: deploy has no prune, so their Deployments stay
# until someone removes them by hand.
set -euo pipefail

REPO_ROOT="${REPO_ROOT:-/opt/network-o11y-demo}"
LOCAL="${REPO_ROOT}/local"
DRY="${APPLY_DRY_RUN:-0}"
export KUBECONFIG="${KUBECONFIG:-/etc/rancher/k3s/k3s.yaml}"

say() { echo "[apply-k3s ${SIDECAR_HASH:-no-hash}] $*"; }
run() {
  if [[ "$DRY" == "1" ]]; then
    say "DRY: $*"
  else
    say "run: $*"
    "$@"
  fi
}

[[ -d "$LOCAL" ]] || { say "missing ${LOCAL}"; exit 1; }
if [[ "$DRY" != "1" ]]; then
  command -v kubectl >/dev/null || { say "kubectl not found"; exit 1; }
fi

# Deploy only from a clean checkout of a pushed ref. Tracked edits on the host are how the
# old /opt tree drifted from GitHub; sync with local/scripts/ssm-sync-colocated-git.py instead.
if [[ "$DRY" != "1" && "${ALLOW_DIRTY:-0}" != "1" ]]; then
  dirty="$(git -C "$REPO_ROOT" status --porcelain --untracked-files=no 2>/dev/null | wc -l)"
  if [[ "$dirty" != "0" ]]; then
    say "refusing: ${REPO_ROOT} has ${dirty} modified tracked files (ALLOW_DIRTY=1 to override)"; exit 1
  fi
fi

# The lab reads these fixed paths. Refuse to run if the reconciler renders elsewhere.
if [[ -n "${GROUPS_DIR:-}" && "${GROUPS_DIR}" != "${LOCAL}/groups" ]]; then
  say "GROUPS_DIR=${GROUPS_DIR} but the lab reads ${LOCAL}/groups"; exit 1
fi
if [[ -n "${LISTENERS_JSON:-}" && "${LISTENERS_JSON}" != "${LOCAL}/listeners.json" ]]; then
  say "LISTENERS_JSON=${LISTENERS_JSON} but the lab reads ${LOCAL}/listeners.json"; exit 1
fi

# Split a comma list into an array. Empty input gives an empty array.
split_list() { local IFS=','; read -r -a OUT <<< "${1:-}"; }

split_list "${CHANGED_GROUPS:-}";  CHANGED=("${OUT[@]:-}")
split_list "${RESCAN_GROUPS:-}";   RESCAN=("${OUT[@]:-}")
split_list "${REMOVED_GROUPS:-}";  REMOVED=("${OUT[@]:-}")

# Rescan = changed sites (targets moved) plus sites whose rescan nonce was bumped. De-duplicate.
declare -A SEEN=()
SCAN=()
for g in "${CHANGED[@]}" "${RESCAN[@]}"; do
  [[ -n "$g" && -z "${SEEN[$g]:-}" ]] || continue
  SEEN[$g]=1
  SCAN+=("$g")
done

say "changed=${CHANGED_GROUPS:-none} rescan=${RESCAN_GROUPS:-none} removed=${REMOVED_GROUPS:-none}"

# 1. Generate and apply the golden manifests.
run bash "${LOCAL}/scripts/deploy-ktranslate-golden.sh"

# 2. Rediscover the sites that need it.
for g in "${SCAN[@]:-}"; do
  [[ -n "$g" ]] || continue
  run env SKIP_RELOAD=1 bash "${LOCAL}/scripts/run-colocated-discovery.sh" "$g"
done

# 3 and 4. Only when discovery produced new device lists.
if (( ${#SCAN[@]} > 0 )); then
  run bash "${LOCAL}/scripts/deploy-ktranslate-golden.sh"
  run env COLLECTOR_RUNTIME=k3s bash "${LOCAL}/scripts/reload-ktranslate-devices.sh"
fi

for g in "${REMOVED[@]:-}"; do
  [[ -n "$g" ]] || continue
  say "WARNING: ${g} was removed from Fleet. Its Deployment ktranslate-snmp-${g} is NOT deleted; remove it by hand."
done

say "done"
