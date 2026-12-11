#!/usr/bin/env bash
# Render the colocated Alloy config pieces exactly as generate-k8s-telemetry.py merges them
# (config.alloy + otlp-export + host + any opt-in fragments) in a scratch copy, then run
# `alloy validate` with the pinned stock image. Proves the lab needs no Alloy network fork.
#
#   bash local/scripts/validate-stock-alloy.sh [image]
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
IMAGE="${1:-${ALLOY_IMAGE:-grafana/alloy:v1.22.1}}"
WORK="$(mktemp -d /tmp/validate-stock-alloy.XXXXXX)"
trap 'rm -rf "${WORK}"' EXIT

mkdir -p "${WORK}/local"
cp -r "${SRC}/local/alloy" "${SRC}/local/scripts" "${WORK}/local/"
find "${WORK}/local" -name '*.sh' -exec sed -i 's/\r$//' {} +
rm -f "${WORK}/local/alloy/"*.generated.alloy

cd "${WORK}/local"
cat > .env <<'EOF'
GC_OTLP_URL=https://otlp-gateway-prod-us-east-0.grafana.net/otlp
GC_OTLP_ACCOUNT=1
GC_OTLP_KEY=glc_dummy
COLLECTOR_RUNTIME=k3s
EOF

export COLLECTOR_RUNTIME=k3s LAB_FABRIC_PROFILE=colocated
bash scripts/render-alloy-otlp-export.sh
for s in render-alloy-netflow render-alloy-snmp-scrape render-alloy-snmp-trap render-alloy-remotecfg render-alloy-host; do
  bash "scripts/${s}.sh"
done

merged="${WORK}/merged.alloy"
cp alloy/config.alloy "${merged}"
for f in otlp-export remotecfg netflow snmp-scrape snmp-trap host; do
  p="alloy/${f}.generated.alloy"
  if [[ -f "${p}" ]]; then printf '\n\n' >> "${merged}"; cat "${p}" >> "${merged}"; fi
done
echo "merged $(wc -l < "${merged}") lines; fragments:"; ls alloy/*.generated.alloy

docker run --rm \
  -e GC_OTLP_URL=https://otlp-gateway-prod-us-east-0.grafana.net/otlp -e GC_OTLP_ACCOUNT=1 -e GC_OTLP_KEY=glc_dummy \
  -e SNMP_COMMUNITY=public -e KTRANS_HOST=lab \
  -v "${merged}:/etc/alloy/config.alloy:ro" \
  "${IMAGE}" validate --stability.level=experimental /etc/alloy/config.alloy
echo "VALID with ${IMAGE}"
