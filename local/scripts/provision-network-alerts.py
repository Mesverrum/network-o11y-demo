#!/usr/bin/env python3
"""Provision standard network-centric Grafana alert rules for the ktranslate path.

Series come through Alloy (config.alloy.sample), so they carry the stock names:
``ifOperStatus``, ``ifInErrors``, ``snmp_CPU``, ``snmp_MemoryUtilization``, and
labels ``snmp_target`` / ``snmp_group`` / ``ifName``. Ping and flow series are
not renamed (``device_name``) and CHF uses ``service_name``.

Per-device rules use Reduce (last, dropNN) + Threshold, not Classic Condition.
Classic Condition collapses every matching series into one instance and drops
query labels (``snmp_target``, ``ifName``, ``peer_as``, ...).

The Alloy network fork was retired on 2026-12-11. Its parallel rule group
(``Network Lab / alloy``) and ``--alloy`` flag are gone.

Usage (stack is chosen by gcx context, writes go through ``gcx api``):
  python3 local/scripts/provision-network-alerts.py --context networko11ydev --folder fxgv9q --dry-run
  python3 local/scripts/provision-network-alerts.py --context networko11ydev --folder fxgv9q
  python3 local/scripts/provision-network-alerts.py --context networko11ydev --folder fxgv9q --delete
Without --context the legacy GRAFANA_URL / GRAFANA_TOKEN in local/.env are used.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
RULES_JSON = ROOT / "fixtures" / "network-alert-rules.json"
FOLDER_UID = "network-lab"
RULE_GROUP = "Network Lab / ktranslate"
PROM_DS = "grafanacloud-prom"
LOKI_DS = "grafanacloud-logs"
ORG_ID = 1
DASH_UID = "ktranslate-device-summary"
DETAIL_UID = "ktranslate-device-details"


def load_env() -> dict[str, str]:
    env: dict[str, str] = {}
    path = ROOT / ".env"
    if not path.is_file():
        return env
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def slug_uid(title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    return f"net-{slug[:36]}"


def prom_query(ref_id: str, expr: str, *, instant: bool = True) -> dict[str, Any]:
    return {
        "refId": ref_id,
        "queryType": "",
        "relativeTimeRange": {"from": 600, "to": 0},
        "datasourceUid": PROM_DS,
        "model": {
            "datasource": {"type": "prometheus", "uid": PROM_DS},
            "expr": expr,
            "instant": instant,
            "intervalMs": 1000,
            "legendFormat": "__auto",
            "maxDataPoints": 43200,
            "refId": ref_id,
        },
    }


def loki_query(ref_id: str, expr: str) -> dict[str, Any]:
    return {
        "refId": ref_id,
        "queryType": "",
        "relativeTimeRange": {"from": 600, "to": 0},
        "datasourceUid": LOKI_DS,
        "model": {
            "datasource": {"type": "loki", "uid": LOKI_DS},
            "editorMode": "code",
            "expr": expr,
            "instant": True,
            "intervalMs": 1000,
            "legendFormat": "",
            "maxDataPoints": 43200,
            "queryType": "instant",
            "refId": ref_id,
        },
    }


def reduce_expression(ref_id: str, input_ref: str) -> dict[str, Any]:
    """Last-per-series reduce. Classic Condition collapses all series and drops labels."""
    return {
        "refId": ref_id,
        "queryType": "",
        "relativeTimeRange": {"from": 0, "to": 0},
        "datasourceUid": "__expr__",
        "model": {
            "datasource": {"type": "__expr__", "uid": "__expr__"},
            "expression": input_ref,
            "intervalMs": 1000,
            "maxDataPoints": 43200,
            "reducer": "last",
            "refId": ref_id,
            "settings": {"mode": "dropNN"},
            "type": "reduce",
        },
    }


def threshold_expression(ref_id: str, input_ref: str, op: str, value: float) -> dict[str, Any]:
    return {
        "refId": ref_id,
        "queryType": "",
        "relativeTimeRange": {"from": 0, "to": 0},
        "datasourceUid": "__expr__",
        "model": {
            "conditions": [
                {
                    "evaluator": {"params": [value], "type": op},
                    "operator": {"type": "and"},
                    "query": {"params": [ref_id]},
                    "reducer": {"params": [], "type": "last"},
                    "type": "query",
                }
            ],
            "datasource": {"type": "__expr__", "uid": "__expr__"},
            "expression": input_ref,
            "intervalMs": 1000,
            "maxDataPoints": 43200,
            "refId": ref_id,
            "type": "threshold",
        },
    }


def build_rule(
    defn: dict[str, Any],
    *,
    grafana_url: str,
    source: str = "ktranslate",
    dash_uid: str = DASH_UID,
    detail_uid: str = DETAIL_UID,
) -> dict[str, Any]:
    expr = defn["expr"]
    threshold = defn.get("threshold", 0)
    op = defn.get("op", "gt")
    grafana = grafana_url.rstrip("/")
    if defn.get("per_device"):
        dev_lbl = defn.get("device_label", "snmp_target")
        runbook = (
            f"{grafana}/d/{detail_uid}"
            f"?var-instance={{{{ $labels.{dev_lbl} }}}}"
        )
    else:
        runbook = f"{grafana}/d/{dash_uid}"
    query = (
        loki_query("A", expr)
        if defn.get("datasource") == "loki"
        else prom_query("A", expr, instant=defn.get("instant", True))
    )
    return {
        "uid": defn["uid"],
        "title": defn["title"],
        "condition": "C",
        "data": [
            query,
            reduce_expression("B", "A"),
            threshold_expression("C", "B", op, threshold),
        ],
        "noDataState": defn.get("noDataState", "OK"),
        "execErrState": defn.get("execErrState", "Error"),
        "for": defn.get("for", "5m"),
        "annotations": {
            "summary": defn["summary"],
            "description": defn.get("description", defn["summary"]),
            "runbook_url": defn.get("runbook_url", runbook),
        },
        "labels": {
            "category": "network",
            "source": source,
            "severity": defn["severity"],
            **defn.get("labels", {}),
        },
        "isPaused": defn.get("isPaused", False),
    }


def rule_definitions(grafana_url: str = "") -> list[dict[str, Any]]:
    mem_pct = "snmp_MemoryUtilization"
    iface_err_rate = (
        "sum by(snmp_target, ifName) ("
        'rate(ifInErrors{collector="ktranslate"}[5m]) + rate(ifOutErrors{collector="ktranslate"}[5m]))'
    )
    specs = [
        {
            "title": "BGP session not established",
            "expr": 'snmp_tBgpPeerNgConnState{collector="ktranslate",tBgpPeerNgConnState!="established"}',
            "for": "5m",
            "severity": "warning",
            "summary": "BGP peer {{ $labels.snmp_target }} group {{ $labels.peer_group }} AS {{ $labels.peer_as }} is {{ $labels.tBgpPeerNgConnState }}",
            "description": "BGP ConnState is not established for 5 minutes.",
            "labels": {"domain": "routing"},
            "per_device": True,
        },
        {
            "title": "SNMP polling unhealthy",
            "expr": 'snmp_PollingHealth{collector="ktranslate",PollingHealth!="GOOD"}',
            "for": "10m",
            "severity": "critical",
            "summary": "SNMP polling unhealthy on {{ $labels.snmp_target }} ({{ $labels.PollingHealth }})",
            "description": "ktranslate PollingHealth is not GOOD for 10 minutes.",
            "labels": {"domain": "collection"},
            "per_device": True,
        },
        {
            "title": "Interface admin-up oper-down",
            "expr": 'ifOperStatus{collector="ktranslate",if_AdminStatus="up",if_OperStatus="down"}',
            "for": "5m",
            "severity": "warning",
            "summary": "Interface {{ $labels.ifName }} on {{ $labels.snmp_target }} is oper-down",
            "description": "Admin-up interface has been oper-down for 5 minutes.",
            "labels": {"domain": "interfaces"},
            "per_device": True,
        },
        {
            "title": "High interface error rate",
            "expr": f"{iface_err_rate} > 5",
            "for": "10m",
            "severity": "warning",
            "summary": "High errors on {{ $labels.snmp_target }} {{ $labels.ifName }}",
            "description": "Combined in+out errors exceed 5/s (cumulative counter rate via Alloy deltatocumulative).",
            "labels": {"domain": "interfaces"},
            "per_device": True,
        },
        {
            "title": "High device CPU",
            "expr": 'max by(snmp_target) (snmp_CPU{collector="ktranslate"}) > 85',
            "for": "15m",
            "severity": "warning",
            "summary": "CPU above 85% on {{ $labels.snmp_target }}",
            "description": "Device CPU has been above 85% for 15 minutes.",
            "labels": {"domain": "resources"},
            "per_device": True,
        },
        {
            "title": "High device memory",
            "expr": f'max by(snmp_target) ({mem_pct}{{collector="ktranslate"}}) > 90',
            "for": "15m",
            "severity": "warning",
            "summary": "Memory above 90% on {{ $labels.snmp_target }}",
            "description": "Memory utilization from ktranslate snmp_MemoryUtilization (MemoryUsed + MemoryFree).",
            "labels": {"domain": "resources"},
            "per_device": True,
        },
        {
            "title": "Chassis fan not in service",
            "expr": (
                'snmp_tmnxPhysChassisFanOperStatus'
                '{collector="ktranslate",tmnxPhysChassisFanOperStatus!="deviceStateInService"}'
            ),
            "for": "2m",
            "severity": "critical",
            "summary": "Fan issue on {{ $labels.snmp_target }} slot {{ $labels.Index }} ({{ $labels.tmnxPhysChassisFanOperStatus }})",
            "description": "Chassis fan oper status is not in service.",
            "labels": {"domain": "hardware"},
            "per_device": True,
        },
        {
            "title": "Power supply failed or degraded",
            "expr": (
                "snmp_tmnxPhysChassisPMOutputStatus"
                '{collector="ktranslate",tmnxPhysChassisPMOutputStatus=~"failed|outOfService|degraded"}'
            ),
            "for": "2m",
            "severity": "critical",
            "summary": "PSU issue on {{ $labels.snmp_target }} slot {{ $labels.Index }} ({{ $labels.tmnxPhysChassisPMOutputStatus }})",
            "description": "Power supply output status is failed, out of service, or degraded.",
            "labels": {"domain": "hardware"},
            "per_device": True,
        },
        {
            "title": "Hardware FRU not in service",
            "expr": (
                "snmp_tmnxHwOperState"
                '{collector="ktranslate",tmnxHwOperState=~"failed|outOfService|diagnosing|resetPending"}'
            ),
            "for": "5m",
            "severity": "critical",
            "summary": "FRU {{ $labels.hw_name }} on {{ $labels.snmp_target }} is {{ $labels.tmnxHwOperState }}",
            "description": "Chassis hardware component is not in service.",
            "labels": {"domain": "hardware"},
            "per_device": True,
        },
        {
            "title": "High chassis temperature",
            "expr": 'max by(snmp_target) (snmp_Temperature{collector="ktranslate"}) > 75',
            "for": "10m",
            "severity": "warning",
            "summary": "High temperature on {{ $labels.snmp_target }}",
            "description": "Max chassis/sensor temperature exceeds 75°C for 10 minutes.",
            "labels": {"domain": "hardware"},
            "per_device": True,
        },
        {
            "title": "SNMP collector heartbeat missing",
            "expr": (
                "(count(count by(service_name) ("
                'kentik_ktranslate_chf_kkc_jchfq{service_name=~"ktranslate-snmp.*"}'
                ")) or on() vector(0)) < 1"
            ),
            "for": "5m",
            "severity": "critical",
            "summary": "No ktranslate SNMP collector CHF heartbeat detected",
            "description": "Fleet has zero active ktranslate-snmp CHF heartbeats for 5 minutes.",
            "labels": {"domain": "collection"},
            "noDataState": "OK",
        },
        {
            "title": "Elevated SNMP trap rate",
            "expr": (
                'sum(rate(kentik_ktranslate_chf_kkc_snmp_traps{service_name=~"ktranslate-snmp.*"}[5m])) > 0.5'
            ),
            "for": "5m",
            "severity": "info",
            "summary": "Elevated SNMP trap rate across ktranslate SNMP collectors",
            "description": "Fleet trap rate exceeds 0.5/s for 5 minutes.",
            "labels": {"domain": "events"},
            "instant": False,
        },
    ]
    rules: list[dict[str, Any]] = []
    for spec in specs:
        uid = spec.get("uid") or slug_uid(spec["title"])
        rules.append(build_rule({**spec, "uid": uid}, grafana_url=grafana_url))
    return rules


def http_json(
    env: dict[str, str],
    method: str,
    path: str,
    body: Any | None = None,
) -> tuple[int, Any]:
    ctx = env.get("GCX_CONTEXT")
    if ctx:
        return gcx_json(ctx, method, path, body)
    base = env["GRAFANA_URL"].rstrip("/")
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(
        base + path,
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {env['GRAFANA_TOKEN']}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            raw = resp.read().decode()
            return resp.status, json.loads(raw) if raw else None
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode(errors="replace")
        try:
            payload = json.loads(raw)
        except Exception:
            payload = {"raw": raw[:4000]}
        return exc.code, payload


def gcx_json(ctx: str, method: str, path: str, body: Any | None) -> tuple[int, Any]:
    """Call the stack through ``gcx api`` so the saved gcx auth is used."""
    cmd = ["gcx", "--context", ctx, "api", path, "-X", method, "-o", "json"]
    tmp = None
    if body is not None:
        fd, name = tempfile.mkstemp(suffix=".json")
        tmp = Path(name)
        with open(fd, "w", encoding="utf-8") as fh:
            json.dump(body, fh)
        cmd += ["-d", f"@{name}"]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
    finally:
        if tmp:
            tmp.unlink(missing_ok=True)
    lines = [ln for ln in proc.stdout.splitlines() if not ln.startswith('{"class":"hint"')]
    raw = "\n".join(lines).strip()
    try:
        payload = json.loads(raw) if raw else None
    except json.JSONDecodeError:
        payload = {"raw": raw[:4000], "stderr": proc.stderr[:2000]}
    if proc.returncode == 0:
        return 200, payload
    text = json.dumps(payload) if payload is not None else proc.stderr
    code = 404 if "404" in text[:400] else 500
    return code, payload or {"stderr": proc.stderr[:2000]}


def export_rules(path: Path, *, grafana_url: str = "") -> None:
    payload = {
        "folderUID": FOLDER_UID,
        "ruleGroup": RULE_GROUP,
        "interval": "1m",
        "rules": rule_definitions(grafana_url),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def group_path() -> str:
    return f"/api/v1/provisioning/folder/{FOLDER_UID}/rule-groups/{urllib.parse.quote(RULE_GROUP, safe='')}"


def provision(env: dict[str, str], *, dry_run: bool = False) -> None:
    grafana_url = env.get("GRAFANA_URL", "")
    rules = rule_definitions(grafana_url)
    body = {"title": RULE_GROUP, "interval": 60, "rules": rules}
    if dry_run:
        print(f"dry-run: would PUT {group_path()} with {len(rules)} rules")
        for rule in rules:
            print(f"  - {rule['uid']}: {rule['title']} [{rule['labels']['severity']}]")
        return

    if env.get("GCX_CONTEXT"):
        # gcx api rewrites the %2F in the group name, so the group endpoint 404s.
        # Write each rule by uid instead; the group is created from ruleGroup + folderUID.
        for rule in rules:
            full = {**rule, "folderUID": FOLDER_UID, "ruleGroup": RULE_GROUP, "orgID": ORG_ID}
            status, _ = http_json(env, "GET", f"/api/v1/provisioning/alert-rules/{rule['uid']}")
            if status == 200:
                status, out = http_json(env, "PUT", f"/api/v1/provisioning/alert-rules/{rule['uid']}", full)
            else:
                status, out = http_json(env, "POST", "/api/v1/provisioning/alert-rules", full)
            if not (200 <= int(status) < 300):
                raise RuntimeError(f"write rule {rule['uid']} -> {status}: {out}")
    else:
        status, out = http_json(env, "PUT", group_path(), body)
        if not (200 <= int(status) < 300):
            raise RuntimeError(f"PUT rule group -> {status}: {out}")
    print(f"Provisioned {len(rules)} rules in folder {FOLDER_UID} / {RULE_GROUP}")
    for rule in rules:
        print(f"  - {rule['uid']}: {rule['title']}")


def delete_rules(env: dict[str, str]) -> None:
    if env.get("GCX_CONTEXT"):
        for rule in rule_definitions():
            status, out = http_json(env, "DELETE", f"/api/v1/provisioning/alert-rules/{rule['uid']}")
            if status not in (200, 202, 204, 404):
                raise RuntimeError(f"DELETE rule {rule['uid']} -> {status}: {out}")
        print(f"Deleted rules of group {RULE_GROUP}")
        return
    status, out = http_json(env, "DELETE", group_path())
    if status not in (200, 202, 204, 404):
        raise RuntimeError(f"DELETE rule group -> {status}: {out}")
    print(f"Deleted rule group {RULE_GROUP} (status {status})")


def main() -> int:
    global FOLDER_UID
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--delete", action="store_true", help="Remove the rule group")
    ap.add_argument("--export-only", action="store_true", help="Write fixtures JSON only")
    ap.add_argument("--context", help="gcx context (stack) to write to, for example networko11ydev")
    ap.add_argument("--folder", default=FOLDER_UID, help=f"Folder UID (default {FOLDER_UID})")
    args = ap.parse_args()
    FOLDER_UID = args.folder

    if args.export_only:
        export_rules(RULES_JSON)
        print(f"Wrote {RULES_JSON}")
        return 0

    env = load_env()
    if args.context:
        env["GCX_CONTEXT"] = args.context
    elif not env.get("GRAFANA_URL") or not env.get("GRAFANA_TOKEN"):
        raise SystemExit("Pass --context <gcx context> or set GRAFANA_URL and GRAFANA_TOKEN in local/.env")

    if args.delete:
        if args.dry_run:
            print(f"dry-run: would DELETE {group_path()}")
            return 0
        delete_rules(env)
        return 0

    provision(env, dry_run=args.dry_run)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
