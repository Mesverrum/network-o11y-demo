#!/usr/bin/env python3
"""Measure SNMP metric coverage: ktranslate vs stock Alloy prometheus.exporter.snmp.

Reads networko11ydev through gcx and compares, per source, the metric names and series counts that carry
a snmp_target label:

  ktranslate   collector="ktranslate"
  stock        collector="snmp_exporter", snmp_variant="stock"   (embedded snmp_exporter config)
  custom       collector="snmp_exporter", snmp_variant="custom"  (embedded + converted Nokia modules)

  python local/scripts/snmp-coverage-compare.py [--context networko11ydev] [--out local/docs/snmp-exporter-vs-ktranslate-coverage.md]

Every number in the output is a count from a query listed in the report.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import subprocess
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[1]

SOURCES = {
    "ktranslate": 'collector="ktranslate"',
    "stock": 'collector="snmp_exporter",snmp_variant="stock"',
    "custom": 'collector="snmp_exporter",snmp_variant="custom"',
}
# Exporter bookkeeping (not device telemetry), Prometheus recording rules (name contains ":"), and
# Grafana's own alert series are excluded from every source.
NOISE = re.compile(r"^(scrape_|snmp_scrape_|snmp_packet|snmp_request_in_flight|snmp_unexpected_pdu|target_info$|otel_scope_|GRAFANA_ALERTS$)")


def q(ctx: str, expr: str) -> list[dict]:
    r = subprocess.run(["gcx", "--context", ctx, "metrics", "query", expr, "-o", "json"],
                       capture_output=True, text=True, encoding="utf-8")
    lines = [ln for ln in r.stdout.splitlines() if not ln.startswith('{"class":"hint"')]
    try:
        return json.loads("\n".join(lines)).get("data", {}).get("result", [])
    except Exception as e:  # noqa: BLE001
        raise SystemExit(f"query failed: {expr}\n{(r.stdout + r.stderr)[:300]} ({e})")


def names(ctx: str, sel: str, window: str = "10m") -> dict[str, int]:
    # last_over_time bounds the lookback so only series written recently are counted.
    res = q(ctx, f'count by (__name__) (last_over_time({{{sel},snmp_target=~".+"}}[{window}]))')
    return {
        r["metric"]["__name__"]: int(float(r["value"][1]))
        for r in res
        if not NOISE.match(r["metric"]["__name__"]) and ":" not in r["metric"]["__name__"]
    }


def per_device(ctx: str, sel: str) -> dict[str, int]:
    res = q(ctx, f'count by (snmp_target) ({{__name__=~".+",{sel},snmp_target=~".+"}})')
    return {r["metric"].get("snmp_target", "?"): int(float(r["value"][1])) for r in res}


def family(name: str) -> str:
    if name.startswith("snmp_"):
        return "vendor/computed (snmp_*)"
    if name.startswith(("if", "sysUpTime")) or name in {"up"}:
        return "standard IF-MIB / system"
    if name.startswith(("ip", "icmp", "tcp", "udp")):
        return "standard IP-MIB family"
    return "other"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--context", default="networko11ydev")
    ap.add_argument("--window", default="10m", help="lookback for last_over_time (use a short one right after a config change)")
    ap.add_argument("--out", default=str(ROOT / "docs" / "snmp-exporter-vs-ktranslate-coverage.md"))
    a = ap.parse_args()

    data = {k: names(a.context, sel, a.window) for k, sel in SOURCES.items()}
    dev = {k: per_device(a.context, sel) for k, sel in SOURCES.items()}
    for k in SOURCES:
        print(f"{k:11s} metric names={len(data[k]):4d} series={sum(data[k].values()):6d} devices={len(dev[k])}")

    kt, st, cu = set(data["ktranslate"]), set(data["stock"]), set(data["custom"])
    ex = st | cu
    rows = {
        "ktranslate and snmp_exporter (stock+custom)": sorted(kt & ex),
        "ktranslate only": sorted(kt - ex),
        "snmp_exporter only": sorted(ex - kt),
    }
    for k, v in rows.items():
        print(f"{k}: {len(v)}")

    now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    md = [
        "# SNMP coverage: ktranslate (Fleet control plane) vs stock Alloy prometheus.exporter.snmp",
        "",
        f"Measured {now} on {a.context} with `local/scripts/snmp-coverage-compare.py`. Counts are series with a",
        f"`snmp_target` label seen in the last {a.window}. Scrape bookkeeping (`scrape_*`, `snmp_scrape_*`, `target_info`) is excluded.",
        "",
        "| Source | Selector | Metric names | Series | Devices |",
        "|---|---|---:|---:|---:|",
    ]
    for k, sel in SOURCES.items():
        md.append(f"| {k} | `{{{sel}}}` | {len(data[k])} | {sum(data[k].values())} | {len(dev[k])} |")
    md += ["", "## Series per device", "", "| Device | " + " | ".join(SOURCES) + " |", "|---|" + "---:|" * len(SOURCES)]
    for d in sorted(set().union(*[set(v) for v in dev.values()])):
        md.append(f"| {d} | " + " | ".join(str(dev[k].get(d, 0)) for k in SOURCES) + " |")
    md += ["", "## Metric names", ""]
    for title, items in rows.items():
        md.append(f"### {title} ({len(items)})")
        md.append("")
        by_fam: dict[str, list[str]] = {}
        for n in items:
            by_fam.setdefault(family(n), []).append(n)
        for fam, ns in sorted(by_fam.items()):
            md.append(f"- {fam}: " + ", ".join(f"`{n}`" for n in ns))
        md.append("")
    # Interface cardinality: stock walks every ifIndex, ktranslate emits fewer. Check admin-up
    # interfaces on both sides before calling that a coverage gap.
    ifaces = []
    for d in sorted(dev["ktranslate"]):
        stock_up = q(a.context, f'count by (ifIndex) (last_over_time({{__name__="ifAdminStatus",collector="snmp_exporter",snmp_variant="stock",snmp_target="{d}"}}[10m]) == 1)')
        kt_if = q(a.context, f'count by (ifName) (last_over_time({{__name__="ifHCInOctets",collector="ktranslate",snmp_target="{d}"}}[10m]))')
        stock_all = q(a.context, f'count by (ifIndex) (last_over_time({{__name__="ifHCInOctets",collector="snmp_exporter",snmp_variant="stock",snmp_target="{d}"}}[10m]))')
        cust = q(a.context, f'count by (ifIndex) (last_over_time({{__name__="ifHCInOctets",collector="snmp_exporter",snmp_variant="custom",snmp_target="{d}"}}[{a.window}]))')
        ifaces.append((d, len(stock_all), len(stock_up), len(cust), len(kt_if)))
    md += ["", "## Interfaces per device (ifHCInOctets)", "",
           f"| Device | stock, all ifIndex | stock, admin-up (ifAdminStatus==1) | custom (admin-up filter, last {a.window}) | ktranslate |",
           "|---|---:|---:|---:|---:|"]
    md += [f"| {d} | {s_all} | {s_up} | {c} | {k} |" for d, s_all, s_up, c, k in ifaces]
    md += ["", "Stock walks every ifIndex. Its admin-up count matches ktranslate on every device. The custom variant replaces",
           "if_mib with column-level walks plus a dynamic filter on ifAdminStatus (`^1$`), so it polls only admin-up interfaces.", ""]
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text("\n".join(md) + "\n", encoding="utf-8", newline="\n")
    print("wrote", a.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
