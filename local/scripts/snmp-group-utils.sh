#!/usr/bin/env bash
# Helpers for multi-group SNMP (compose + k3s).
set -euo pipefail

# Windows checkouts may leave CRLF in *.env.sample; sourcing breaks on Linux.
normalize_env_file() {
  local f="$1"
  [[ -f "${f}" ]] || return 0
  if grep -q $'\r' "${f}" 2>/dev/null; then
    sed -i 's/\r$//' "${f}"
  fi
}

normalize_group_env_files() {
  local root="$1" f
  shopt -s nullglob
  for f in "${root}/groups"/*.env; do
    normalize_env_file "${f}"
  done
  shopt -u nullglob
}

snmp_group_env_files() {
  local root="${1:-}"
  shopt -s nullglob
  local files=("${root}/groups"/*.env)
  shopt -u nullglob
  if [[ ${#files[@]} -eq 0 ]]; then
    return 1
  fi
  printf '%s\n' "${files[@]}"
}

snmp_group_names() {
  local root="${1:-}" f group
  while IFS= read -r f; do
    group="$(awk -F= '/^GROUP=/{print $2; exit}' "${f}")"
    [[ -n "${group}" ]] && echo "${group}"
  done < <(snmp_group_env_files "${root}")
}

# Compose service name for one credential group (e.g. ktranslate_snmp_srl-hq).
snmp_poller_service_name() {
  echo "ktranslate_snmp_${1}"
}

snmp_poller_compose_services() {
  local root="${1:-}" group
  while IFS= read -r group; do
    snmp_poller_service_name "${group}"
  done < <(snmp_group_names "${root}")
}

# HQ site group when present; else first configured group.
primary_snmp_group() {
  local root="${1:-}" names
  names="$(snmp_group_names "${root}" 2>/dev/null || true)"
  if [[ -z "${names}" ]]; then
    echo "srl-hq"
    return 0
  fi
  if grep -qx 'srl-hq' <<<"${names}"; then
    echo "srl-hq"
    return 0
  fi
  echo "${names}" | head -1
}

snmp_group_env_for() {
  local root="$1" group="${2:-}"
  [[ -n "${group}" ]] || group="$(primary_snmp_group "${root}")"
  echo "${root}/groups/${group}.env"
}

k8s_snmp_deployment_names() {
  local root="${1:-}" group
  while IFS= read -r group; do
    echo "ktranslate-snmp-${group}"
  done < <(snmp_group_names "${root}" 2>/dev/null || true)
}

# Enabled listener deployment names from local/listeners.json (fallback to default trio).
ktranslate_listener_names() {
  local root="${1:-}"
  python3 - "${root}/listeners.json" <<'PY'
import json
import pathlib
import sys

p = pathlib.Path(sys.argv[1])
defaults = ["ktranslate-flow", "ktranslate-sflow", "ktranslate-syslog"]
if not p.is_file():
    print("\n".join(defaults))
    sys.exit(0)
data = json.loads(p.read_text(encoding="utf-8"))
items = data.get("listeners") if isinstance(data, dict) else data
for item in items or []:
    if item.get("enabled", True) and item.get("name"):
        print(item["name"])
PY
}

# Listen UDP port for the first enabled listener of kind (netflow | sflow | syslog).
ktranslate_listener_port() {
  local root="$1" kind="$2" fallback="$3"
  python3 - "${root}/listeners.json" "${kind}" "${fallback}" <<'PY'
import json
import pathlib
import sys

p = pathlib.Path(sys.argv[1])
kind, fallback = sys.argv[2], sys.argv[3]
if not p.is_file():
    print(fallback)
    sys.exit(0)
data = json.loads(p.read_text(encoding="utf-8"))
items = data.get("listeners") if isinstance(data, dict) else data
for item in items or []:
    if item.get("enabled", True) and item.get("kind") == kind and item.get("port"):
        print(int(item["port"]))
        sys.exit(0)
print(fallback)
PY
}

# First running compose SNMP poller container id (any group).
snmp_poller_container_id() {
  docker ps -qf 'name=ktranslate_snmp' | head -1
}

snmp_poller_container_name() {
  local cid
  cid="$(snmp_poller_container_id)"
  [[ -n "${cid}" ]] || return 1
  docker inspect -f '{{.Name}}' "${cid}" | sed 's#^/##'
}

# TRAP_PORT for a fabric node:
#   1. SITE= match in groups/*.env (classic colocated layout)
#   2. Discovered device_name / device_ip match in state/devices-<group>.yaml
#   3. Live clab IP inside TARGETS= CIDRs/IPs of groups/*.env
#   4. Fallback 1620
snmp_trap_port_for_node() {
  local root="$1" node="$2"
  # shellcheck source=fabric-nodes.sh
  source "${root}/scripts/fabric-nodes.sh"
  local site group_env
  site="$(fabric_site_for_node "${node}")"
  while IFS= read -r group_env; do
    local gsite port
    gsite="$(awk -F= '/^SITE=/{print $2; exit}' "${group_env}")"
    if [[ -n "${gsite}" && "${gsite}" == "${site}" ]]; then
      port="$(awk -F= '/^TRAP_PORT=/{print $2; exit}' "${group_env}")"
      [[ -n "${port}" ]] && echo "${port}" && return 0
    fi
  done < <(snmp_group_env_files "${root}" 2>/dev/null || true)

  local clab_net="${CLAB_NETWORK:-clab}"
  local node_ip=""
  if command -v docker >/dev/null 2>&1; then
    node_ip="$(docker inspect -f "{{(index .NetworkSettings.Networks \"${clab_net}\").IPAddress}}" "${node}" 2>/dev/null || true)"
    [[ "${node_ip}" != "<no value>" ]] || node_ip=""
  fi
  python3 - "${root}" "${node}" "${node_ip}" <<'PY'
import ipaddress
import pathlib
import sys
import yaml

root = pathlib.Path(sys.argv[1])
node = sys.argv[2]
node_ip = sys.argv[3].strip()

groups = []
for p in sorted((root / "groups").glob("*.env")):
    kv = {}
    for raw in p.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        kv[k.strip()] = v.strip().strip('"').strip("'")
    g = kv.get("GROUP")
    port = kv.get("TRAP_PORT")
    if g and port:
        groups.append((g, port, kv.get("TARGETS", "")))

# Check discovered devices-<group>.yaml first
for g, port, _ in groups:
    dev_file = root / "state" / f"devices-{g}.yaml"
    if not dev_file.is_file():
        continue
    try:
        data = yaml.safe_load(dev_file.read_text(encoding="utf-8")) or {}
    except Exception:
        continue
    devs = data.get("devices", data) if isinstance(data, dict) else {}
    if not isinstance(devs, dict):
        continue
    for key, cfg in devs.items():
        if not isinstance(cfg, dict):
            continue
        dname = str(cfg.get("device_name") or key)
        dip = str(cfg.get("device_ip") or cfg.get("ip") or "")
        if dname == node or (node_ip and dip == node_ip):
            print(port)
            sys.exit(0)

# Fallback to TARGETS= CIDR match on live IP
if node_ip:
    try:
        addr = ipaddress.ip_address(node_ip)
    except ValueError:
        addr = None
    if addr is not None:
        for _, port, targets in groups:
            for raw in targets.split(","):
                tok = raw.strip()
                if not tok:
                    continue
                try:
                    if addr in ipaddress.ip_network(tok, strict=False):
                        print(port)
                        sys.exit(0)
                except ValueError:
                    continue

print("1620")
PY
}

snmp_total_discovered_devices() {
  local root="$1" total=0 f n
  shopt -s nullglob
  for f in "${root}/state"/devices-*.yaml; do
    n="$(yq 'length' "${f}" 2>/dev/null || echo 0)"
    [[ "${n}" =~ ^[0-9]+$ ]] || n=0
    total=$((total + n))
  done
  shopt -u nullglob
  echo "${total}"
}
