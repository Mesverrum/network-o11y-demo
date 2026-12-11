#!/usr/bin/env bash
# Apply Fleet-rendered ktranslate state on the colocated k3s host.
#
# Called by reconciler.py when APPLY_BACKEND=k3s. The reconciler has already written
# $GROUPS_DIR/<site>.env and $LISTENERS_JSON. This script moves the k3s side:
#   1. Seed empty state/devices-<site>.yaml so k3s mounts succeed (Alloy is stock, OTLP only)
#   2. deploy-ktranslate-golden.sh  (generate groups, poller/catalog/listener manifests, kubectl apply)
#   3. enable-snmp-srl.sh + run-discovery.sh (COLLECTOR_RUNTIME=k3s, SKIP_RELOAD=1) for each SCAN site
#   4. refresh-flow-dns.sh + deploy-ktranslate-golden.sh (updated mibs_enabled + catalog)
#   5. reload-ktranslate-devices.sh + re-wire traps/syslog/sFlow/softflowd/traffic
#
# Inputs from the reconciler: GROUPS_DIR, LISTENERS_JSON, CHANGED_GROUPS, RESCAN_GROUPS,
# REMOVED_GROUPS, LISTENER_CHANGED, SIDECAR_HASH. Operator env: REPO_ROOT (default /opt/network-o11y-demo),
# APPLY_DRY_RUN=1 prints the plan and runs nothing. ALLOW_DIRTY=1 skips the clean-checkout check.
#
# Removed sites are reported, never deleted: deploy has no prune, so their Deployments stay
# until someone removes them by hand.
set -euo pipefail

REPO_ROOT="${REPO_ROOT:-/opt/network-o11y-demo}"
LOCAL="${REPO_ROOT}/local"
DRY="${APPLY_DRY_RUN:-0}"
export KUBECONFIG="${KUBECONFIG:-/etc/rancher/k3s/k3s.yaml}"
export COLLECTOR_RUNTIME="${COLLECTOR_RUNTIME:-k3s}"
export LAB_FABRIC_PROFILE="${LAB_FABRIC_PROFILE:-colocated}"
export HOME="${HOME:-/root}"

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
  # local/configs/fabric and local/topology.clab.yml are tracked but stage-fabric-profile.sh
  # overwrites them with the colocated profile on every bring-up, so they are expected local
  # state, not drift.
  dirty="$(git -C "$REPO_ROOT" status --porcelain --untracked-files=no -- . ':(exclude)local/configs/fabric' ':(exclude)local/topology.clab.yml' 2>/dev/null | wc -l)"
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

say "changed=${CHANGED_GROUPS:-none} rescan=${RESCAN_GROUPS:-none} removed=${REMOVED_GROUPS:-none} listener_changed=${LISTENER_CHANGED:-0}"

if [[ "$DRY" != "1" ]]; then
  mkdir -p "${LOCAL}/state" "${LOCAL}/alloy"
  chown 1000:1000 "${LOCAL}/state" 2>/dev/null || true
  shopt -s nullglob
  for env_file in "${LOCAL}/groups"/*.env; do
    _g="$(awk -F= '/^GROUP=/{print $2; exit}' "${env_file}")"
    [[ -n "${_g}" ]] || continue
    _dev="${LOCAL}/state/devices-${_g}.yaml"
    if [[ ! -f "${_dev}" ]]; then
      printf '{}\n' > "${_dev}"
      chown 1000:1000 "${_dev}" 2>/dev/null || true
    fi
  done
  shopt -u nullglob
fi

# 1. Generate and apply the golden manifests.
run env ALLOW_EMPTY_GROUPS=1 bash "${LOCAL}/scripts/deploy-ktranslate-golden.sh"

# 2. Ensure SNMP agents on running SRL nodes are up, then rediscover the sites that need it.
if (( ${#SCAN[@]} > 0 )); then
  if [[ "$DRY" == "1" ]]; then
    say "DRY: bash ${LOCAL}/scripts/enable-snmp-srl.sh"
  else
    bash "${LOCAL}/scripts/enable-snmp-srl.sh" || true
  fi
fi

DISC_CHANGED=0
for g in "${SCAN[@]:-}"; do
  [[ -n "$g" ]] || continue
  if [[ "$DRY" == "1" ]]; then
    say "DRY: env COLLECTOR_RUNTIME=k3s SKIP_RELOAD=1 bash ${LOCAL}/scripts/run-discovery.sh ${g}"
  else
    say "run: env COLLECTOR_RUNTIME=k3s SKIP_RELOAD=1 bash ${LOCAL}/scripts/run-discovery.sh ${g}"
    rc=0
    env COLLECTOR_RUNTIME=k3s SKIP_RELOAD=1 bash "${LOCAL}/scripts/run-discovery.sh" "$g" || rc=$?
    case "$rc" in
      0) DISC_CHANGED=1 ;;
      2) ;;
      *) exit "$rc" ;;
    esac
  fi
done

# 3. Refresh DNS/catalog, re-apply manifests when discovery ran, and reload receivers once.
if (( ${#SCAN[@]} > 0 )); then
  run env COLLECTOR_RUNTIME=k3s bash "${LOCAL}/scripts/refresh-flow-dns.sh"
  run env ALLOW_EMPTY_GROUPS=1 bash "${LOCAL}/scripts/deploy-ktranslate-golden.sh"
  run env COLLECTOR_RUNTIME=k3s bash "${LOCAL}/scripts/reload-ktranslate-devices.sh"
fi

# 4. Keep device telemetry exporters (traps, syslog, sFlow, softflowd, traffic) wired to current listeners & ports.
if (( ${#SCAN[@]} > 0 )) || [[ "${LISTENER_CHANGED:-0}" == "1" ]] || [[ -n "${CHANGED_GROUPS:-}" || -n "${REMOVED_GROUPS:-}" ]]; then
  if [[ "$DRY" == "1" ]]; then
    say "DRY: re-wire traps, syslog, sFlow, softflowd, traffic"
  else
    KTRANSLATE_CLAB_HOST="$(
      docker network inspect "${CLAB_NETWORK:-clab}" -f '{{(index .IPAM.Config 0).Gateway}}' 2>/dev/null || true
    )"
    [[ -n "$KTRANSLATE_CLAB_HOST" && "$KTRANSLATE_CLAB_HOST" != "<no value>" ]] || KTRANSLATE_CLAB_HOST="172.20.20.1"
    export KTRANSLATE_CLAB_HOST

    if [[ -f "${LOCAL}/.env" ]]; then
      set -a
      # shellcheck disable=SC1091
      source <(sed 's/\r$//' "${LOCAL}/.env")
      set +a
    fi

    bash "${LOCAL}/scripts/snmp-trap-config.sh"
    bash "${LOCAL}/scripts/syslog-config.sh"
    bash "${LOCAL}/scripts/sflow-config.sh"
    bash "${LOCAL}/scripts/softflowd.sh"

    if [[ "${LAB_AUTO_TRAFFIC:-1}" == "1" ]]; then
      # Print a clean 1 or 0. `pgrep -c ... || echo 0` printed "0" twice when nothing matched, and
      # pgrep -f matched the sh -c command line that carries its own pattern, so traffic never
      # started on a fresh host. [l] stops the self-match.
      c1_iperf="$(docker exec client1 sh -c 'pgrep iperf3 >/dev/null 2>&1 && echo 1 || echo 0' 2>/dev/null || echo 0)"
      c2_wl="$(docker exec client2 sh -c 'pgrep -f "[l]ab-traffic-workloads" >/dev/null 2>&1 && echo 1 || echo 0' 2>/dev/null || echo 0)"
      if [[ "${c1_iperf:-0}" == "0" || "${c2_wl:-0}" == "0" ]]; then
        bash "${LOCAL}/scripts/traffic.sh" start || true
      fi
    fi
  fi
fi

for g in "${REMOVED[@]:-}"; do
  [[ -n "$g" ]] || continue
  say "WARNING: ${g} was removed from Fleet. Its Deployment ktranslate-snmp-${g} is NOT deleted; remove it by hand."
done

say "done"
