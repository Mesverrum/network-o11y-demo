#!/usr/bin/env bash
# Render alloy/snmp-scrape.generated.alloy and seed SNMP library / SD files.
#
# LAB_ALLOY_SNMP=0 (default): comment-only overlay so Alloy still loads the file.
# LAB_ALLOY_SNMP=1: in-process discovery.snmp (same library as snmp-sd) plus
# staggered prometheus.exporter.snmp scrapes. Self-scrape ships discovery_snmp_*
# to Grafana Cloud (job=alloy). Sidecar snmp-discovery still writes snmp-targets.yml
# for trap/syslog join and HTTP SD.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="${ROOT}/alloy/snmp-scrape.generated.alloy"
SNMP_YML="${ROOT}/alloy/snmp-network.yml"
FP_YML="${ROOT}/alloy/fingerprinters.yml"
TARGETS_YML="${ROOT}/alloy/snmp-targets.yml"
TARGETS_COLD_YML="${ROOT}/alloy/snmp-targets-cold.yml"
TARGETS_TOPO_YML="${ROOT}/alloy/snmp-targets-topology.yml"
# Compose bind-mounts the library + targets at /etc/alloy. k3s hostPath-mounts
# local/alloy at /snmp-sd for *targets only* — keep config_file on the image
# path so generate cannot hide /etc/alloy/snmp-network.yml with a stale copy.
SNMP_TARGETS_DIR="${ALLOY_SNMP_TARGETS_DIR:-/etc/alloy}"
SNMP_CONFIG_FILE="${ALLOY_SNMP_CONFIG_FILE:-/etc/alloy/snmp-network.yml}"
# Upstream snmp_exporter v0.29.0 config for the stock reference scrape only.
# Colocated k3s mounts local/alloy at /snmp-sd. Laptop compose does not, so set
# ALLOY_STOCK_SNMP_CONFIG_FILE to a path the container can read.
STOCK_SNMP_CONFIG_FILE="${ALLOY_STOCK_SNMP_CONFIG_FILE:-/snmp-sd/snmp-stock.yml}"

if [[ -f "${ROOT}/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  # Do not clobber vars already exported by the caller (e.g. LAB_ALLOY_FLEET_SNMP=0 fallback).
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

mkdir -p "${ROOT}/alloy"

copy_from_lib() {
  local dest="$1" name="$2"
  local src=""
  # Prefer the live convert (ALLOY_SRC or sibling fork). Fixtures are a snapshot
  # from a *previous* convert — never clobber an extracted / image-matched library.
  if [[ -n "${ALLOY_SRC:-}" && -f "${ALLOY_SRC}/snmp/${name}" ]]; then
    src="${ALLOY_SRC}/snmp/${name}"
  else
    local sibling
    sibling="$(cd "${ROOT}/../.." && pwd)/alloy/snmp/${name}"
    [[ -f "${sibling}" ]] && src="${sibling}"
  fi
  if [[ -z "${src}" && ! -f "${dest}" && -f "${ROOT}/fixtures/alloy-snmp/${name}" ]]; then
    src="${ROOT}/fixtures/alloy-snmp/${name}"
  fi
  if [[ -z "${src}" ]]; then
    return 0
  fi
  if [[ ! -f "${dest}" ]] || [[ "${src}" -nt "${dest}" ]] || [[ $(stat -c%s "${src}" 2>/dev/null || echo 0) -gt $(stat -c%s "${dest}" 2>/dev/null || echo 0) ]]; then
    cp -f "${src}" "${dest}"
    echo "==> refreshed ${name} from ${src}"
  fi
}

copy_from_lib "${SNMP_YML}" "snmp-network.yml"
copy_from_lib "${FP_YML}" "fingerprinters.yml"
if [[ ! -f "${SNMP_YML}" ]]; then
  cat > "${SNMP_YML}" <<'EOF'
auths:
  public_v2:
    community: public
    version: 2
modules: {}
EOF
fi
if [[ ! -f "${FP_YML}" ]]; then
  cat > "${FP_YML}" <<'EOF'
fingerprinters:
  network:
    probe_oids: ["1.3.6.1.2.1.1.2.0", "1.3.6.1.2.1.1.5.0"]
    default_modules: ["if_mib"]
    matchers: []
EOF
fi
if [[ ! -f "${TARGETS_YML}" ]]; then
  echo '[]' > "${TARGETS_YML}"
  echo "==> seeded empty ${TARGETS_YML} (run make alloy-snmp-discover)"
fi
if [[ ! -f "${TARGETS_COLD_YML}" ]]; then
  echo '[]' > "${TARGETS_COLD_YML}"
fi
if [[ ! -f "${TARGETS_TOPO_YML}" ]]; then
  echo '[]' > "${TARGETS_TOPO_YML}"
fi
DISC_YML="${ROOT}/alloy/snmp-discovery.yml"
if [[ ! -f "${DISC_YML}" ]]; then
  cat > "${DISC_YML}" <<'EOF'
groups:
  - name: pending
    cidrs: ["127.0.0.1/32"]
    auths: ["public_v2"]
    fingerprinter: network
EOF
fi
if [[ ! -f "${ROOT}/alloy/snmp-overrides.yml" ]]; then
  echo 'overrides: []' > "${ROOT}/alloy/snmp-overrides.yml"
fi

enabled=0
case "${LAB_ALLOY_SNMP:-0}" in
  1|true|yes|on|TRUE|YES|ON) enabled=1 ;;
esac
# When Fleet owns the SNMP River, keep local file as a stub (avoid duplicate components).
fleet_snmp=0
case "${LAB_ALLOY_FLEET_SNMP:-0}" in
  1|true|yes|on|TRUE|YES|ON) fleet_snmp=1 ;;
esac
# Stock snmp_exporter reference scrape: the Grafana Cloud SNMP integration
# contract, used to diff ktranslate-aligned series against. Needs the hot tier.
stock_ref=0
case "${LAB_ALLOY_SNMP_STOCK_REF:-0}" in
  1|true|yes|on|TRUE|YES|ON) stock_ref=1 ;;
esac
topo=0
case "${LAB_ALLOY_SNMP_TOPOLOGY:-0}" in
  1|true|yes|on|TRUE|YES|ON) topo=1 ;;
esac
# Each scrape tier is optional. LAB_ALLOY_SNMP_TIERS=hot|hot,cold|hot,cold,topology
# (or all). When unset: hot+cold, plus topology if LAB_ALLOY_SNMP_TOPOLOGY=1.
want_hot=1
want_cold=1
want_topo="${topo}"
if [[ -n "${LAB_ALLOY_SNMP_TIERS:-}" ]]; then
  want_hot=0
  want_cold=0
  want_topo=0
  _tiers="$(printf '%s' "${LAB_ALLOY_SNMP_TIERS}" | tr '[:upper:]' '[:lower:]' | tr -d '[:space:]')"
  IFS=',' read -ra _tier_list <<< "${_tiers}"
  for t in "${_tier_list[@]}"; do
    case "${t}" in
      hot) want_hot=1 ;;
      cold) want_cold=1 ;;
      topology|topo) want_topo=1 ;;
      all)
        want_hot=1
        want_cold=1
        want_topo=1
        ;;
    esac
  done
fi
TIERS_LABEL=""
[[ "${want_hot}" -eq 1 ]] && TIERS_LABEL+="hot,"
[[ "${want_cold}" -eq 1 ]] && TIERS_LABEL+="cold,"
[[ "${want_topo}" -eq 1 ]] && TIERS_LABEL+="topology,"
TIERS_LABEL="${TIERS_LABEL%,}"
[[ -n "${TIERS_LABEL}" ]] || TIERS_LABEL="none"

# Intervals (lab defaults; raise cold toward 30m for fleet).
DISC_REFRESH="${LAB_ALLOY_SNMP_INTERVAL:-5m}"
HOT_INTERVAL="${LAB_ALLOY_SNMP_HOT_INTERVAL:-60s}"
COLD_INTERVAL="${LAB_ALLOY_SNMP_COLD_INTERVAL:-5m}"
TOPO_INTERVAL="${LAB_ALLOY_SNMP_TOPOLOGY_INTERVAL:-15m}"
HOT_TIMEOUT="${LAB_ALLOY_SNMP_HOT_TIMEOUT:-55s}"
COLD_TIMEOUT="${LAB_ALLOY_SNMP_COLD_TIMEOUT:-4m}"
TOPO_TIMEOUT="${LAB_ALLOY_SNMP_TOPOLOGY_TIMEOUT:-2m}"
# Colocated discovery scans one management subnet. Site is presentation
# metadata derived after discovery; it never selects an address or identity.
SITE_RELABEL_RULES=""
if [[ "${LAB_FABRIC_PROFILE:-}" == "colocated" ]]; then
  SITE_RELABEL_RULES="$(cat <<'EOF'

  rule {
    target_label = "snmp_group"
    replacement  = "hq"
  }

  rule {
    source_labels = ["device_name"]
    regex         = ".*-br([12])$"
    target_label  = "snmp_group"
    replacement   = "branch$1"
  }
EOF
)"
fi
# Alloy is hostNetwork on colocated k3s — exporter listens on the host.
if [[ -z "${TOPOLOGY_EXPORTER_OTLP:-}" ]]; then
  if [[ "${COLLECTOR_RUNTIME:-}" == "k3s" ]]; then
    TOPOLOGY_EXPORTER_OTLP="http://127.0.0.1:9100"
  else
    TOPOLOGY_EXPORTER_OTLP="http://topology_exporter:9100"
  fi
fi
TOPO_SCRAPE_ADDR="${TOPOLOGY_EXPORTER_OTLP#http://}"
TOPO_SCRAPE_ADDR="${TOPO_SCRAPE_ADDR#https://}"
# The topology-exporter /metrics scrape only works while the exporter fork runs
# (parked 2026-12-13; see local/docs/history/topology-fork.md). Off by default so
# Alloy stops logging "Failed to scrape" for 127.0.0.1:9100. The SNMP topology walk
# (LAB_ALLOY_SNMP_TOPOLOGY) and its receiver are unaffected.
TOPO_EXPORTER_SCRAPE=0
case "${LAB_TOPOLOGY_EXPORTER_SCRAPE:-0}" in
  1|true|yes|on|TRUE|YES|ON) TOPO_EXPORTER_SCRAPE=1 ;;
esac
EXPORTER_SCRAPE_BLOCK=""
if [[ "${TOPO_EXPORTER_SCRAPE}" -eq 1 ]]; then
  EXPORTER_SCRAPE_BLOCK="$(cat <<EOS

// Reconciled graph (and exporter health) back into the Grafana OTLP path.
// Neighbor walks stay on otlphttp.topology only; this scrape is /metrics.
prometheus.scrape "topology_exporter_graph" {
  targets         = [{ __address__ = "${TOPO_SCRAPE_ADDR}", "job" = "network-topology-exporter" }]
  scrape_interval = "30s"
  forward_to      = [otelcol.receiver.prometheus.topology_graph.receiver]
}
EOS
)"
fi
# prometheus.scrape rejects timeout >= interval (lab often shortens cold to 60s).
eval "$(python3 - "${HOT_INTERVAL}" "${HOT_TIMEOUT}" "${COLD_INTERVAL}" "${COLD_TIMEOUT}" "${TOPO_INTERVAL}" "${TOPO_TIMEOUT}" <<'PY'
import sys

def secs(s: str) -> float:
    s = s.strip().lower()
    if s.endswith("ms"):
        return float(s[:-2]) / 1000.0
    for suf, mul in (("s", 1), ("m", 60), ("h", 3600)):
        if s.endswith(suf):
            return float(s[:-1]) * mul
    return float(s)

def clamp(interval: str, timeout: str) -> str:
    iv, to = secs(interval), secs(timeout)
    if to < iv:
        return timeout
    keep = max(1, int(iv * 0.9))
    return f"{keep}s"

hi, ht, ci, ct, ti, tt = sys.argv[1:]
print(f"HOT_TIMEOUT={clamp(hi, ht)}")
print(f"COLD_TIMEOUT={clamp(ci, ct)}")
print(f"TOPO_TIMEOUT={clamp(ti, tt)}")
PY
)"

{
  echo "// GENERATED by scripts/render-alloy-snmp-scrape.sh — do not edit by hand."
  echo "// Re-run: make generate  (or bash scripts/render-alloy-snmp-scrape.sh)"
  # SNMP topology walks go to prometheus.network_topology; only the reconciled
  # graph is scraped back. (gnmic LLDP no longer uses this sink; see
  # local/docs/history/topology-fork.md.)
  cat <<EOF
otelcol.exporter.otlphttp "topology" {
  client {
    endpoint = "${TOPOLOGY_EXPORTER_OTLP}"
    tls {
      insecure = true
    }
  }
}

${EXPORTER_SCRAPE_BLOCK}
// Receiver for the reconciled graph (prometheus.network_topology forwards here).
otelcol.receiver.prometheus "topology_graph" {
  output {
    metrics = [otelcol.processor.transform.preprocessing.input]
  }
}
EOF
  if [[ "${fleet_snmp}" -eq 1 ]]; then
    echo "// LAB_ALLOY_FLEET_SNMP=1 — SNMP scrape owned by Fleet pipeline (network_o11y_alloy)."
    echo "// Local discovery still writes snmp-targets*.yml; remotecfg delivers the River."
  elif [[ "${enabled}" -eq 0 ]]; then
    echo "// LAB_ALLOY_SNMP=0 — Alloy-native SNMP scrape disabled (ktranslate SNMP unchanged)."
  else
    TIERS_ALLOY="["
    _first=1
    append_tier() {
      local t="$1"
      if [[ "${_first}" -eq 1 ]]; then
        _first=0
      else
        TIERS_ALLOY+=", "
      fi
      TIERS_ALLOY+="\"${t}\""
    }
    [[ "${want_hot}" -eq 1 ]] && append_tier hot
    [[ "${want_cold}" -eq 1 ]] && append_tier cold
    [[ "${want_topo}" -eq 1 ]] && append_tier topology
    TIERS_ALLOY+="]"
    cat <<EOF
// LAB_ALLOY_SNMP=1 — discovery.snmp + staggered scrapes (tiers=${TIERS_LABEL}).
//
// Discovery writes the catalog in-process (snmp-sd). Walks stay on
// prometheus.exporter.snmp. job=alloy-snmp is the walk; job=alloy is
// discovery_snmp_* + alloy_build_info (self-scrape).
//
// hot  (${HOT_INTERVAL}): alerting/troubleshooting that fits 60s
// cold (${COLD_INTERVAL}): names/MAC + IP inventory
// topology (${TOPO_INTERVAL}): LLDP/CDP/BGP-class (opt-in)

otelcol.receiver.prometheus "alloy_snmp" {
  output {
    metrics = [otelcol.processor.transform.preprocessing.input]
  }
}

discovery.snmp "fabric" {
  refresh_interval = "${DISC_REFRESH}"
  state_path       = "/var/lib/alloy/data/snmp-discovery.state.json"
  config_path      = "/etc/alloy/snmp-discovery.yml"
  overrides_path   = "/etc/alloy/snmp-overrides.yml"
  auths            = sys.env("SNMP_AUTHS")
  ping             = true
  misses           = 3
  tiers            = ${TIERS_ALLOY}
}

prometheus.exporter.self "alloy" { }

prometheus.relabel "alloy_self" {
  forward_to = [otelcol.receiver.prometheus.alloy_snmp.receiver]

  rule {
    target_label = "job"
    replacement  = "alloy"
  }

  rule {
    target_label = "collector"
    replacement  = "alloy-fleet-lab"
  }

  rule {
    source_labels = ["__name__"]
    regex         = "discovery_snmp_.*|alloy_build_info|up"
    action        = "keep"
  }
}

prometheus.scrape "alloy_self" {
  targets         = prometheus.exporter.self.alloy.targets
  scrape_interval = "30s"
  forward_to      = [prometheus.relabel.alloy_self.receiver]
}
EOF
    if [[ "${want_hot}" -eq 1 ]]; then
      cat <<EOF

discovery.relabel "snmp_hot" {
  targets = discovery.snmp.fabric.targets

  rule {
    source_labels = ["snmp_tier"]
    regex         = "hot"
    action        = "keep"
  }
${SITE_RELABEL_RULES}
}

prometheus.exporter.snmp "fabric_hot" {
  config_file           = "${SNMP_CONFIG_FILE}"
  config_merge_strategy = "replace"
  targets               = discovery.relabel.snmp_hot.output
}

prometheus.relabel "alloy_snmp_hot" {
  forward_to = [otelcol.receiver.prometheus.alloy_snmp.receiver]

  rule {
    target_label = "job"
    replacement  = "alloy-snmp"
  }

  rule {
    target_label = "collector"
    replacement  = "alloy-fleet-lab"
  }

  rule {
    target_label = "snmp_tier"
    replacement  = "hot"
  }

  // snmp_exporter DisplayString names the label after the metric. Copy to sysName.
  rule {
    source_labels = ["snmp_device_info"]
    regex         = "(.+)"
    target_label  = "sysName"
  }

  rule {
    regex  = "snmp_device_info|snmp_scalar_index|exported_sysObjectID"
    action = "labeldrop"
  }
}

prometheus.scrape "alloy_snmp_hot" {
  targets         = prometheus.exporter.snmp.fabric_hot.targets
  scrape_interval = "${HOT_INTERVAL}"
  scrape_timeout  = "${HOT_TIMEOUT}"
  forward_to      = [prometheus.relabel.alloy_snmp_hot.receiver]
}
EOF
      if [[ "${stock_ref}" -eq 1 ]]; then
        cat <<'EOF'

// LAB_ALLOY_SNMP_STOCK_REF=1 — stock reference, same shape as the Grafana Cloud
// SNMP integration snippet: module system,if_mib, auth public_v2, job
// integrations/snmp/<name>, and the integration's job_snmp / snmp_target /
// instance relabel. config_file is the upstream snmp_exporter v0.29.0 snmp.yml
// (local/fixtures/alloy-snmp/snmp-stock.yml, byte-identical to the one Alloy
// embeds). The fork image's built-in config has no "system" module, so the
// embedded default cannot be used here. Fork discovery labels are dropped so
// the series carry only what the stock path produces.
// collector="snmp_exporter" keeps it apart from aligned ktranslate during A/B.
discovery.relabel "integrations_snmp" {
  targets = discovery.snmp.fabric.targets

  rule {
    source_labels = ["snmp_tier"]
    regex         = "hot"
    action        = "keep"
  }

  rule {
    target_label = "module"
    replacement  = "system,if_mib"
  }

  rule {
    target_label = "auth"
    replacement  = "public_v2"
  }

  rule {
    regex  = "device_name|snmp_tier|sysObjectID|snmp_group|snmp_aliases"
    action = "labeldrop"
  }
}

prometheus.exporter.snmp "integrations_snmp" {
  // Same mount on colocated (hostPath local/alloy -> /snmp-sd) and laptop
  // (compose mounts the library at /etc/alloy).
  config_file           = "${STOCK_SNMP_CONFIG_FILE}"
  config_merge_strategy = "replace"
  targets               = discovery.relabel.integrations_snmp.output
}

prometheus.scrape "integrations_snmp" {
  targets        = prometheus.exporter.snmp.integrations_snmp.targets
  forward_to     = [prometheus.relabel.integrations_snmp.receiver]
  job_name       = "integrations/snmp"
  scrape_timeout = "30s"
}

prometheus.relabel "integrations_snmp" {
  forward_to = [otelcol.receiver.prometheus.alloy_snmp.receiver]

  rule {
    source_labels = ["job"]
    regex         = "(^.*snmp)\\/(.*)"
    target_label  = "job_snmp"
  }

  rule {
    source_labels = ["job"]
    regex         = "(^.*snmp)\\/(.*?)(?:-hot)?$"
    target_label  = "snmp_target"
    replacement   = "$2"
  }

  rule {
    source_labels = ["job"]
    regex         = "(^.*snmp)\\/(.*?)(?:-hot)?$"
    target_label  = "instance"
    replacement   = "$2"
  }

  // Strip the discovery tier suffix from the job itself (must run after the
  // snmp_target / instance rules above, which read the job).
  rule {
    source_labels = ["job"]
    regex         = "(.*)-hot$"
    target_label  = "job"
    replacement   = "$1"
  }

  rule {
    target_label = "collector"
    replacement  = "snmp_exporter"
  }
}
EOF
      fi
    else
      echo "// LAB_ALLOY_SNMP_TIERS — hot scrape disabled."
      if [[ "${stock_ref}" -eq 1 ]]; then
        echo "// LAB_ALLOY_SNMP_STOCK_REF=1 ignored: needs the hot tier."
      fi
    fi
    if [[ "${want_cold}" -eq 1 ]]; then
      cat <<EOF

discovery.relabel "snmp_cold" {
  targets = discovery.snmp.fabric.targets

  rule {
    source_labels = ["snmp_tier"]
    regex         = "cold"
    action        = "keep"
  }
${SITE_RELABEL_RULES}
}

prometheus.exporter.snmp "fabric_cold" {
  config_file           = "${SNMP_CONFIG_FILE}"
  config_merge_strategy = "replace"
  targets               = discovery.relabel.snmp_cold.output
}

prometheus.relabel "alloy_snmp_cold" {
  forward_to = [otelcol.receiver.prometheus.alloy_snmp.receiver]

  rule {
    target_label = "job"
    replacement  = "alloy-snmp"
  }

  rule {
    target_label = "collector"
    replacement  = "alloy-fleet-lab"
  }

  rule {
    target_label = "snmp_tier"
    replacement  = "cold"
  }
}

prometheus.scrape "alloy_snmp_cold" {
  targets         = prometheus.exporter.snmp.fabric_cold.targets
  scrape_interval = "${COLD_INTERVAL}"
  scrape_timeout  = "${COLD_TIMEOUT}"
  forward_to      = [prometheus.relabel.alloy_snmp_cold.receiver]
}
EOF
    else
      echo "// LAB_ALLOY_SNMP_TIERS — cold scrape disabled."
    fi
    if [[ "${want_topo}" -eq 1 ]]; then
      cat <<EOF

discovery.relabel "snmp_topology" {
  targets = discovery.snmp.fabric.targets

  rule {
    source_labels = ["snmp_tier"]
    regex         = "topology"
    action        = "keep"
  }
${SITE_RELABEL_RULES}
}

prometheus.exporter.snmp "fabric_topology" {
  config_file           = "${SNMP_CONFIG_FILE}"
  config_merge_strategy = "replace"
  targets               = discovery.relabel.snmp_topology.output
}

// Topology walks stay out of Grafana. prometheus.network_topology reconciles
// them and forwards only the graph. gnmic LLDP still uses otlphttp.topology.
prometheus.scrape "alloy_snmp_topology" {
  targets         = prometheus.exporter.snmp.fabric_topology.targets
  scrape_interval = "${TOPO_INTERVAL}"
  scrape_timeout  = "${TOPO_TIMEOUT}"
  forward_to      = [prometheus.network_topology.fabric.receiver]
}

prometheus.network_topology "fabric" {
  stale_after = "30m"
  forward_to  = [otelcol.receiver.prometheus.topology_graph.receiver]
}
EOF
    else
      echo "// topology scrape disabled (set LAB_ALLOY_SNMP_TIERS=…,topology or LAB_ALLOY_SNMP_TOPOLOGY=1)."
    fi
  fi
} > "${OUT}"

echo "==> wrote ${OUT} (LAB_ALLOY_SNMP=${LAB_ALLOY_SNMP:-0} FLEET_SNMP=${LAB_ALLOY_FLEET_SNMP:-0} TIERS=${TIERS_LABEL} hot=${HOT_INTERVAL} cold=${COLD_INTERVAL} STOCK_REF=${stock_ref})"
