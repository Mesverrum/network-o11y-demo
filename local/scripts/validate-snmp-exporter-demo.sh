#!/usr/bin/env bash
# Validate fixtures/alloy-fleet/snmp-exporter-demo.pipeline.alloy with the pinned stock Alloy
# image: `alloy validate`, then a short run to confirm the exporter components accept the
# merged snmp_exporter config (they only report unhealthy on an invalid config).
#
#   bash local/scripts/validate-snmp-exporter-demo.sh [image]
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
IMAGE="${1:-${ALLOY_IMAGE:-grafana/alloy:v1.22.1}}"
FILE="${SRC}/local/fixtures/alloy-fleet/snmp-exporter-demo.pipeline.alloy"
WORK="$(mktemp -d /tmp/validate-snmp-demo.XXXXXX)"
trap 'docker rm -f snmp-demo-validate >/dev/null 2>&1 || true; rm -rf "${WORK}"' EXIT
cp "${FILE}" "${WORK}/config.alloy"
chmod 644 "${WORK}/config.alloy"

ENVS=(-e GC_OTLP_URL_2=http://127.0.0.1:9/otlp -e GC_OTLP_ACCOUNT_2=1 -e GC_OTLP_KEY_2=dummy)

docker run --rm "${ENVS[@]}" -v "${WORK}/config.alloy:/etc/alloy/config.alloy:ro" \
  "${IMAGE}" validate --stability.level=experimental /etc/alloy/config.alloy
echo "VALIDATE ok with ${IMAGE}"

docker rm -f snmp-demo-validate >/dev/null 2>&1 || true
docker run -d --name snmp-demo-validate -p 127.0.0.1:12399:12345 "${ENVS[@]}" -v "${WORK}/config.alloy:/etc/alloy/config.alloy:ro" \
  "${IMAGE}" run --stability.level=experimental --server.http.listen-addr=0.0.0.0:12345 \
  --storage.path=/tmp/alloy /etc/alloy/config.alloy >/dev/null
sleep 20
docker ps -a --filter name=snmp-demo-validate --format '{{.Status}}'
docker logs snmp-demo-validate 2>&1 | grep -iE 'level=error|^Error|invalid|failed|unknown' | cut -c1-600 | head -8 || true
docker exec snmp-demo-validate sh -c 'true' 2>/dev/null || true
IP="$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' snmp-demo-validate)"
curl -s "http://127.0.0.1:12399/api/v0/web/components" -o "${WORK}/components.json" || true
python3 - "${WORK}/components.json" <<'PY'
import json, sys
comps = json.load(open(sys.argv[1]))
bad = 0
for c in comps:
    cid = c.get("localID") or c.get("label") or c.get("name")
    h = (c.get("health") or {}).get("state")
    if "snmp" in cid:
        print(f"{cid:55s} {h}  {(c.get('health') or {}).get('message','')[:160]}")
    if h not in ("healthy", None):
        bad += 1
print("unhealthy components:", bad)
PY
docker logs snmp-demo-validate 2>&1 | grep -iE "error|invalid|panic" | head -10 || true
