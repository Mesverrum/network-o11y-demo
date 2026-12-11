#!/usr/bin/env bash
# clab-node-ip.sh <node> [network] — management IP of a ContainerLab node on the clab bridge.
#
# Newer containerlab runs SR Linux with network-mode container:<node>-netns, so the clab
# address belongs to the helper container "<node>-netns" and `docker inspect <node>` has no
# network entry. Older releases (and the linux client nodes) carry the address on the node
# itself. Try the node first, then <node>-netns. Prints the IP, exits 1 when neither has one.
set -u
node="${1:?usage: clab-node-ip.sh <node> [network]}"
net="${2:-${CLAB_NETWORK:-clab}}"
for c in "${node}" "${node}-netns"; do
  ip="$(docker inspect -f "{{with index .NetworkSettings.Networks \"${net}\"}}{{.IPAddress}}{{end}}" "${c}" 2>/dev/null || true)"
  if [[ -n "${ip}" && "${ip}" != "<no value>" ]]; then
    echo "${ip}"
    exit 0
  fi
done
exit 1
