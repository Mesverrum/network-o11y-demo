#!/usr/bin/env bash
# One pass of the colocated lab watchdog. network-o11y-watch.timer runs it.
# Fixes only failures already seen on this host:
#   stopped fabric containers, wedged SR Linux snmp_server-mgmt, dead k3s pods,
#   a telemetry unit that is down while no collector pods are running,
#   and a NetBox web container that is running but not answering :8000/login/.
# Does not run clab deploy, discovery, or colocated-heal.sh.
set -u

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export LAB_FABRIC_PROFILE=colocated
export KUBECONFIG="${KUBECONFIG:-/etc/rancher/k3s/k3s.yaml}"
# shellcheck source=fabric-nodes.sh
source "${ROOT}/scripts/fabric-nodes.sh"

STATE_DIR=/var/lib/network-o11y-watch
COOLDOWN_SEC="${COLOCATED_WATCH_COOLDOWN_SEC:-900}"
RECVQ_MIN="${COLOCATED_WATCH_RECVQ_MIN:-65536}"
LOCK_FILE=/run/network-o11y-watch.lock
EMIT="${ROOT}/scripts/lab-telemetry-emit.py"

log() { echo "$(date -Is) [colocated-watch] $*"; }

emit_watch() {
  local action="$1" target="$2" reason="$3" result="$4" nb_kind="${5:-}" dev="${6:-}"
  if [[ -f "${ROOT}/scripts/lab-log.sh" ]]; then
    LAB_LOG_DISABLE="${LAB_LOG_DISABLE:-0}" bash -c '
      source "$1" >/dev/null 2>&1 || exit 0
      lab_log_action colocated-watch "$2"
    ' _ "${ROOT}/scripts/lab-log.sh" "action=${action} target=${target} reason=${reason} result=${result}" || true
  fi
  if [[ -f "${EMIT}" ]] && command -v python3 >/dev/null 2>&1; then
    local sev="WARN"
    [[ "$result" == "ok" ]] || sev="ERROR"
    local args=(
      log
      --service "colocated-watch"
      --severity "${sev}"
      --event "watchdog_remediation"
      --actor "colocated-watch"
      --action "${action}"
      --result "${result}"
      --detail "${reason}"
      --body "colocated-watch ${action} target=${target} reason=${reason} result=${result}"
    )
    if [[ -n "$dev" ]]; then
      args+=(--device "$dev")
    fi
    if [[ -n "$nb_kind" && -n "$dev" ]]; then
      args+=(--netbox-journal "$nb_kind")
    fi
    python3 "${EMIT}" "${args[@]}" || true
    python3 "${EMIT}" counter \
      --service "colocated-watch" \
      --name "lab.watchdog.action.total" \
      --target "${target}" \
      --action "${action}" \
      --reason "${reason}" \
      --result "${result}" || true
  fi
}

mkdir -p "$STATE_DIR"
exec 9>"$LOCK_FILE"
if ! flock -n 9; then
  log "another pass is running"
  exit 0
fi

cooldown_ok() {
  local stamp="$STATE_DIR/$1" then now
  [[ -f "$stamp" ]] || return 0
  then="$(cat "$stamp" 2>/dev/null || echo 0)"
  now="$(date +%s)"
  (( now - then >= COOLDOWN_SEC ))
}

mark() { date +%s >"$STATE_DIR/$1"; }

start_unit_if_down() {
  local unit="$1"
  if systemctl is-active --quiet "$unit"; then
    return 0
  fi
  if cooldown_ok "unit-$unit"; then
    log "starting $unit"
    if systemctl start "$unit"; then
      emit_watch "start_unit" "$unit" "unit_inactive" "ok"
    else
      log "start $unit failed"
      emit_watch "start_unit" "$unit" "unit_inactive" "failed"
    fi
    mark "unit-$unit"
  else
    log "$unit is down, still in cooldown"
  fi
}

start_unit_if_down docker.service
start_unit_if_down k3s.service

for node in "${ALL_FABRIC_NODES[@]}"; do
  if ! docker inspect "$node" >/dev/null 2>&1; then
    log "container $node is missing, leaving it for a real deploy"
    continue
  fi
  if [[ "$(docker inspect -f '{{.State.Running}}' "$node" 2>/dev/null || echo false)" == "true" ]]; then
    continue
  fi
  if cooldown_ok "container-$node"; then
    log "starting stopped container $node"
    if docker start "$node"; then
      emit_watch "docker_start" "$node" "container_stopped" "ok" "warning" "$node"
    else
      log "docker start $node failed"
      emit_watch "docker_start" "$node" "container_stopped" "failed" "danger" "$node"
    fi
    mark "container-$node"
  else
    log "container $node is stopped, still in cooldown"
  fi
done

snmp_recvq() {
  local node="$1"
  timeout 15 docker exec "$node" ip netns exec srbase-mgmt ss -uln 2>/dev/null \
    | awk '/:161 / { print $2; exit }' || true
}

restart_snmp() {
  local node="$1" why="$2"
  if ! cooldown_ok "snmp-$node"; then
    log "$node snmp still wedged ($why), still in cooldown"
    return 0
  fi
  log "restarting snmp_server-mgmt on $node ($why)"
  if timeout 30 docker exec "$node" sr_cli -ec 'tools system app-management application snmp_server-mgmt restart'; then
    emit_watch "restart_snmp_server_mgmt" "$node" "$why" "ok" "warning" "$node"
  else
    log "snmp restart failed on $node"
    emit_watch "restart_snmp_server_mgmt" "$node" "$why" "failed" "danger" "$node"
  fi
  mark "snmp-$node"
}

for node in "${SRL_NODES[@]}"; do
  [[ "$(docker inspect -f '{{.State.Running}}' "$node" 2>/dev/null || echo false)" == "true" ]] || continue
  recvq="$(snmp_recvq "$node")"
  recvq="${recvq:-0}"
  if [[ "$recvq" =~ ^[0-9]+$ ]] && (( recvq >= RECVQ_MIN )); then
    restart_snmp "$node" "recv-q=$recvq"
    continue
  fi
  ip="$(bash "$(dirname "${BASH_SOURCE[0]}")/clab-node-ip.sh" "$node" 2>/dev/null || true)"
  [[ -n "$ip" ]] || continue
  if ! timeout 8 snmpget -v2c -c public -t 2 -r 0 "$ip:161" 1.3.6.1.2.1.1.5.0 >/dev/null 2>&1; then
    restart_snmp "$node" "snmpget timeout $ip"
  fi
done

if systemctl is-active --quiet k3s.service && command -v k3s >/dev/null 2>&1; then
  while read -r pod ready status _; do
    [[ -n "${pod:-}" ]] || continue
    if [[ "$status" == "Running" && "$ready" == "1/1" ]]; then
      continue
    fi
    case "$status" in
      ContainerCreating|PodInitializing|Pending) continue ;;
    esac
    if cooldown_ok "pod-$pod"; then
      log "deleting unhealthy pod $pod ($ready $status)"
      if k3s kubectl delete pod -n network-lab "$pod" --wait=false; then
        emit_watch "delete_unhealthy_pod" "$pod" "${ready}_${status}" "ok"
      else
        log "delete $pod failed"
        emit_watch "delete_unhealthy_pod" "$pod" "${ready}_${status}" "failed"
      fi
      mark "pod-$pod"
    else
      log "pod $pod is unhealthy ($ready $status), still in cooldown"
    fi
  done < <(k3s kubectl get pods -n network-lab --no-headers 2>/dev/null || true)

  running_pods="$(k3s kubectl get pods -n network-lab --field-selector=status.phase=Running --no-headers 2>/dev/null | wc -l | tr -d ' ' || true)"
  if [[ "${running_pods:-0}" == "0" ]] && ! systemctl is-active --quiet network-o11y-telemetry.service; then
    if cooldown_ok "telemetry-start"; then
      log "no collector pods and telemetry unit is down, starting it"
      systemctl reset-failed network-o11y-telemetry.service 2>/dev/null || true
      if systemctl start --no-block network-o11y-telemetry.service; then
        emit_watch "start_telemetry_unit" "network-o11y-telemetry.service" "zero_running_pods" "ok"
      else
        log "telemetry start failed"
        emit_watch "start_telemetry_unit" "network-o11y-telemetry.service" "zero_running_pods" "failed"
      fi
      mark "telemetry-start"
    fi
  fi
fi

# NetBox web can stay "running" for days while gunicorn stops answering.
# Docker's own healthcheck is a 5s curl and flaps when login is merely slow.
# Restart only when the published port does not answer.
netbox_web="netbox-docker-netbox-1"
if docker inspect "$netbox_web" >/dev/null 2>&1; then
  if ! command -v curl >/dev/null 2>&1; then
    log "curl missing, skipped netbox check"
  else
    nb_running="$(docker inspect -f '{{.State.Running}}' "$netbox_web" 2>/dev/null || echo false)"
    nb_code="000"
    if [[ "$nb_running" == "true" ]]; then
      nb_code="$(curl -s -o /dev/null -m 8 -w '%{http_code}' http://127.0.0.1:8000/login/ || true)"
      nb_code="${nb_code:-000}"
    fi
    if [[ "$nb_running" != "true" || ! "$nb_code" =~ ^[23] ]]; then
      if cooldown_ok "netbox-web"; then
        if [[ "$nb_running" != "true" ]]; then
          log "starting stopped netbox web"
          if docker start "$netbox_web"; then
            emit_watch "start_netbox_web" "$netbox_web" "container_stopped" "ok"
          else
            log "netbox start failed"
            emit_watch "start_netbox_web" "$netbox_web" "container_stopped" "failed"
          fi
        else
          log "netbox web not answering :8000/login/ (http ${nb_code}), restarting"
          if docker restart "$netbox_web"; then
            emit_watch "restart_netbox_web" "$netbox_web" "http_${nb_code}" "ok"
          else
            log "netbox restart failed"
            emit_watch "restart_netbox_web" "$netbox_web" "http_${nb_code}" "failed"
          fi
        fi
        mark "netbox-web"
      else
        log "netbox web still down (http ${nb_code}), still in cooldown"
      fi
    fi
  fi
fi

# join-app generates the Clos trace/flow join demo traffic (client1 -> client2 :8080).
# Keep it running on both clients; softflowd already captures eth1 flows.
join_running() {
  docker exec "$1" pgrep -f /usr/local/bin/join-app >/dev/null 2>&1
}
if [[ "$(docker inspect -f '{{.State.Running}}' client1 2>/dev/null || echo false)" == "true" \
   && "$(docker inspect -f '{{.State.Running}}' client2 2>/dev/null || echo false)" == "true" ]]; then
  if ! join_running client1 || ! join_running client2; then
    if cooldown_ok "join-app"; then
      log "join-app not running on client1/client2, starting"
      if bash "${ROOT}/scripts/join-app-colocated.sh" start >>"$STATE_DIR/join-app.log" 2>&1; then
        emit_watch "start_join_app" "client1,client2" "process_missing" "ok"
      else
        emit_watch "start_join_app" "client1,client2" "process_missing" "failed"
      fi
      mark "join-app"
    else
      log "join-app down, still in cooldown"
    fi
  fi
fi

log "pass complete"
