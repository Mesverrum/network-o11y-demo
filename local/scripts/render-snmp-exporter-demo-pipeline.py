#!/usr/bin/env python3
"""Render the stock-Alloy snmp_exporter demo as one Fleet pipeline.

Purpose: measure how much SNMP coverage the official Alloy component
(prometheus.exporter.snmp, embedded snmp_exporter config) gives the SRL fabric
compared with ktranslate, and what it takes to close the vendor gap.

Two components, same five devices, no fork:

  stock   embedded snmp.yml only. Modules if_mib, system, ip_mib.
  custom  config_merge_strategy = "merge": the embedded config plus the three
          Nokia SR Linux modules converted from kentik/snmp-profiles
          (fixtures/alloy-snmp/modules/nokia/). Polls the stock modules AND the
          Nokia modules, so custom = stock + vendor delta. Its if_mib is the stock
          module with column-level walks and a dynamic filter on ifAdminStatus
          (admin-up only), replacing the embedded if_mib for this component.

Series are labelled collector="snmp_exporter" and snmp_variant="stock|custom" so
they sit next to collector="ktranslate" on networko11ydev. Counters are converted
to gauges the same way the ktranslate path does it, so rate() works and OTLP does
not append _total.

remotecfg runs in an isolated scope: no local components, so the pipeline ships its
own OTLP sink on the GC_OTLP_*_2 env (networko11ydev).

  python local/scripts/render-snmp-exporter-demo-pipeline.py            # write the file
  python local/scripts/render-snmp-exporter-demo-pipeline.py --check    # exit 1 if stale
"""
from __future__ import annotations

import argparse
import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODS = ROOT / "fixtures" / "alloy-snmp" / "modules" / "nokia"
OUT = ROOT / "fixtures" / "alloy-fleet" / "snmp-exporter-demo.pipeline.alloy"
NOKIA_MODULES = ["nokia_srlinux", "nokia_srlinux_sensors", "nokia_srlinux_ext"]
STOCK_MODULES = ["if_mib", "system", "ip_mib"]
STOCK_YML = ROOT / "fixtures" / "alloy-snmp" / "snmp-stock.yml"
IF_ADMIN_STATUS = "1.3.6.1.2.1.2.2.1.7"
# custom variant only: poll admin-up interfaces (what ktranslate effectively does).
# The stock variant stays the unmodified embedded config.
ADMIN_UP_IF_MIB = True

# Pinned clab management IPs (local/topology-colocated.clab.yml). Official Alloy has no
# discovery, so the target list is the one thing that is typed by hand here.
DEVICES = [
    ("spine1", "172.20.20.5", "srl-hq"),
    ("leaf1", "172.20.20.9", "srl-hq"),
    ("leaf2", "172.20.20.10", "srl-hq"),
    ("leaf-br1", "172.20.20.6", "srl-branch1"),
    ("leaf-br2", "172.20.20.3", "srl-branch2"),
]


def river_str(s: str) -> str:
    # JSON string escapes are a subset of what River accepts.
    return json.dumps(s, ensure_ascii=True)


def admin_up_if_mib(stock: dict) -> dict:
    """Stock if_mib with a dynamic filter so only admin-up interfaces are polled.

    snmp_exporter v0.29.0 collector.go: for each module filter it walks filter.oid,
    keeps the indices whose value matches one of filter.values (regexes), deletes a
    walk entry only when it is EXACTLY equal to a filter target, then GETs
    target.index for every kept index. So the stock subtree walks
    (1.3.6.1.2.1.2 and 1.3.6.1.2.1.31.1.1) cannot be filtered; the module needs
    column-level walks, and the filter targets must equal those walk entries.
    Metric definitions are copied unchanged from the stock module.
    """
    mod = copy.deepcopy(stock)
    columns: list[str] = []
    scalar_gets: list[str] = []
    for metric in mod["metrics"]:
        idx = metric.get("indexes")
        if not idx:
            scalar_gets.append(metric["oid"] + ".0")
            continue
        if [(i["labelname"], i["type"]) for i in idx] != [("ifIndex", "gauge")]:
            raise SystemExit(f"if_mib metric {metric['name']} not indexed by ifIndex only; filter shape unverified")
        columns.append(metric["oid"])
        for lk in metric.get("lookups", []):
            columns.append(lk["oid"])
    columns = sorted(dict.fromkeys(columns), key=lambda o: [int(x) for x in o.split(".")])
    new = {"walk": columns, "get": scalar_gets}
    new["filters"] = [{"oid": IF_ADMIN_STATUS, "targets": list(columns), "values": ["^1$"]}]
    new["metrics"] = mod["metrics"]
    return new


def build_custom_config() -> str:
    try:
        import yaml  # type: ignore
    except ImportError:
        raise SystemExit("pyyaml required (pip install pyyaml)")
    modules: dict = {}
    for name in NOKIA_MODULES:
        doc = yaml.safe_load((MODS / f"{name}.yml").read_text(encoding="utf-8"))
        modules.update(doc["modules"])
    missing = [m for m in NOKIA_MODULES if m not in modules]
    if missing:
        raise SystemExit(f"modules missing from fixtures: {missing}")
    if ADMIN_UP_IF_MIB:
        loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
        stock = yaml.load(STOCK_YML.read_text(encoding="utf-8"), Loader=loader)["modules"]["if_mib"]
        # Same name as the embedded module: config_merge_strategy = "merge" does maps.Copy
        # on modules, so this replaces if_mib for the custom component only.
        modules["if_mib"] = admin_up_if_mib(stock)

    class NoAlias(yaml.SafeDumper):
        def ignore_aliases(self, data):  # no &id001 anchors in the inline config
            return True

    # YAML, not JSON: snmp_exporter needs integer enum_values keys.
    return yaml.dump({"modules": modules}, Dumper=NoAlias, sort_keys=False, width=10000)


def target_list(modules: list[str], variant: str) -> str:
    rows = []
    for name, addr, group in DEVICES:
        rows.append(
            "    {\n"
            f'      "name"         = "{name}",\n'
            f'      "address"      = "{addr}",\n'
            f'      "module"       = "{",".join(modules)}",\n'
            '      "auth"         = "public_v2",\n'
            '      "walk_params"  = "lab",\n'
            f'      "snmp_target"  = "{name}",\n'
            f'      "snmp_group"   = "{group}",\n'
            f'      "snmp_variant" = "{variant}",\n'
            "    },"
        )
    return "[\n" + "\n".join(rows) + "\n  ]"


def render() -> str:
    cfg = build_custom_config()
    return f"""// GENERATED by local/scripts/render-snmp-exporter-demo-pipeline.py. Do not edit by hand.
//
// Stock Grafana Alloy prometheus.exporter.snmp against the five SRL devices, delivered
// by Fleet Management. Compare collector="snmp_exporter" with collector="ktranslate".
//   snmp_variant="stock"   embedded snmp_exporter config (if_mib, system, ip_mib)
//   snmp_variant="custom"  embedded + converted Nokia SR Linux modules (config_merge_strategy = "merge")
// Matcher: lab="network-o11y-demo", role="network-snmp"
// remotecfg runs isolated: this pipeline carries its own OTLP sink (GC_OTLP_*_2 = networko11ydev).

prometheus.exporter.snmp "stock" {{
  targets = {target_list(STOCK_MODULES, "stock")}

  walk_param "lab" {{
    retries = 1
    timeout = "10s"
  }}
}}

prometheus.exporter.snmp "custom" {{
  config                = {river_str(cfg)}
  config_merge_strategy = "merge"
  targets = {target_list(STOCK_MODULES + NOKIA_MODULES, "custom")}

  walk_param "lab" {{
    retries = 1
    timeout = "10s"
  }}
}}

discovery.relabel "snmp_exporter_demo" {{
  targets = array.concat(
    prometheus.exporter.snmp.stock.targets,
    prometheus.exporter.snmp.custom.targets,
  )

  // The embedded exporter sets instance to the component id. Use the device, like the
  // Grafana Cloud snmp integration contract (instance = device).
  rule {{
    source_labels = ["snmp_target"]
    target_label  = "instance"
  }}
}}

prometheus.scrape "snmp_exporter_demo" {{
  targets         = discovery.relabel.snmp_exporter_demo.output
  scrape_interval = "60s"
  scrape_timeout  = "55s"
  forward_to      = [prometheus.relabel.snmp_exporter_demo.receiver]
}}

prometheus.relabel "snmp_exporter_demo" {{
  forward_to = [otelcol.receiver.prometheus.snmp_exporter_demo.receiver]

  rule {{
    target_label = "collector"
    replacement  = "snmp_exporter"
  }}
}}

otelcol.receiver.prometheus "snmp_exporter_demo" {{
  output {{
    metrics = [otelcol.processor.transform.snmp_exporter_demo.input]
  }}
}}

// Prometheus counters arrive as monotonic OTLP sums, and Grafana Cloud appends _total to
// those. Turn them into gauges so the series keep the stock names (ifHCInOctets) and
// rate() works, same as the ktranslate path.
otelcol.processor.transform "snmp_exporter_demo" {{
  error_mode = "ignore"

  metric_statements {{
    context    = "metric"
    statements = ["convert_sum_to_gauge()"]
  }}

  output {{
    metrics = [otelcol.processor.batch.snmp_exporter_demo.input]
  }}
}}

otelcol.processor.batch "snmp_exporter_demo" {{
  output {{
    metrics = [otelcol.exporter.otlphttp.snmp_exporter_demo.input]
  }}
}}

otelcol.auth.basic "snmp_exporter_demo" {{
  username = sys.env("GC_OTLP_ACCOUNT_2")
  password = sys.env("GC_OTLP_KEY_2")
}}

otelcol.exporter.otlphttp "snmp_exporter_demo" {{
  client {{
    endpoint = sys.env("GC_OTLP_URL_2")
    auth     = otelcol.auth.basic.snmp_exporter_demo.handler
  }}
}}
"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    text = render()
    if args.check:
        cur = OUT.read_text(encoding="utf-8") if OUT.is_file() else ""
        if cur != text:
            print(f"stale: {OUT}", file=sys.stderr)
            return 1
        print("up to date")
        return 0
    OUT.write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {OUT} ({len(text)} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
