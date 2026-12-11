#!/usr/bin/env python3
"""Publish the access-enrichment fixture as alerts, an inhibit rule, and a board.

The series are not stored. Each row becomes vector() plus label_replace, evaluated
on the workshop stack Prometheus. Parent uplink down holds every OLT, PON, and ONT
that carries the same parent_device and parent_port.

Notifications for demo=evvlab-enrichment go to Commerce GMA (ecommerce IRM template,
example.com mailboxes only), grouped by parent device and port.

Usage:
  python local/scripts/provision-evvlab-access-enrichment.py
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
ENV_PATH = ROOT / ".env"
FIXTURE = ROOT / "fixtures" / "evvlab-access-enrichment.json"
NS = "stacks-1847638"
FOLDER = "evvlab-network"
PROM = "grafanacloud-prom"
UID = "evv-access-enrichment"
DEMO = "evvlab-enrichment"
RULE_GROUP = "EVV Lab / enrichment"
RECEIVER = "Commerce GMA"
VIZ = "13.3.0"

GUIDE = """### A spreadsheet standing in for inventory

SNMP on this board knows two ports on KNTPINLBS06. It does not know the customers behind them. We filled that in with a mock spreadsheet, the kind of CSV you would export from inventory. Each row says which port that OLT, PON, or subscriber hangs off.

**1/1/c13 is down** (To Adtran 6320 G07). Everyone we listed behind it is held: the OLT, both PONs, and subscribers ACCT-77001 through ACCT-77008.

**1/1/c32 is up** (Uplink to test E7). Subscriber ACCT-88004 is down on its own, so that one still notifies.

The wide table below is the spreadsheet. **Held by the down uplink** and **Still a ticket** are the same rows split in two. Later you replace the spreadsheet with a real export. The alert does not change.
"""


def load_env() -> dict[str, str]:
    env: dict[str, str] = {}
    for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        env[key.strip()] = value.strip().strip('"').strip("'")
    return env


def load_rows() -> list[dict[str, Any]]:
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    return payload["rows"]


def series(row: dict[str, Any]) -> str:
    expr = f"vector({int(row['value'])})"
    for key, value in row.items():
        if key == "value" or value in ("", None):
            continue
        expr = f'label_replace({expr}, "{key}", "{value}", "__name__", ".*")'
    return expr


def combine(rows: list[dict[str, Any]]) -> str:
    parts = [series(row) for row in rows]
    return "(" + ") or (".join(parts) + ")"


def api(env: dict[str, str], method: str, path: str, body: Any | None = None) -> tuple[int, Any]:
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(
        env["TMO_WORKSHOP_URL"].rstrip("/") + path,
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {env['TMO_WORKSHOP_GCX_TOKEN']}",
            "Accept": "application/json",
            "Content-Type": "application/json",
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
        except json.JSONDecodeError:
            payload = {"raw": raw[:1500]}
        return exc.code, payload


def prom_query(expr: str) -> dict[str, Any]:
    return {
        "refId": "A",
        "queryType": "",
        "relativeTimeRange": {"from": 600, "to": 0},
        "datasourceUid": PROM,
        "model": {
            "datasource": {"type": "prometheus", "uid": PROM},
            "editorMode": "code",
            "expr": expr,
            "instant": True,
            "intervalMs": 1000,
            "legendFormat": "__auto",
            "maxDataPoints": 43200,
            "refId": "A",
        },
    }


def reduce_last() -> dict[str, Any]:
    return {
        "refId": "B",
        "datasourceUid": "__expr__",
        "model": {
            "datasource": {"type": "__expr__", "uid": "__expr__"},
            "expression": "A",
            "reducer": "last",
            "settings": {"mode": "dropNN"},
            "type": "reduce",
            "refId": "B",
        },
    }


def threshold_gt0() -> dict[str, Any]:
    return {
        "refId": "C",
        "datasourceUid": "__expr__",
        "model": {
            "datasource": {"type": "__expr__", "uid": "__expr__"},
            "expression": "B",
            "type": "threshold",
            "refId": "C",
            "conditions": [
                {
                    "evaluator": {"params": [0], "type": "gt"},
                    "operator": {"type": "and"},
                    "query": {"params": ["C"]},
                    "reducer": {"params": [], "type": "last"},
                    "type": "query",
                }
            ],
        },
    }


def rule(uid: str, title: str, expr: str, summary: str, labels: dict[str, str]) -> dict[str, Any]:
    return {
        "uid": uid,
        "title": title,
        "condition": "C",
        "data": [prom_query(expr), reduce_last(), threshold_gt0()],
        "noDataState": "OK",
        # KeepLast: a query error must not fire DatasourceError and resolve the IRM group.
        "execErrState": "KeepLast",
        "for": "0s",
        "annotations": {"summary": summary},
        "labels": {"demo": DEMO, "category": "network", "domain": "access", **labels},
        "isPaused": False,
    }


def panel_query(expr: str) -> dict[str, Any]:
    return {
        "kind": "PanelQuery",
        "spec": {
            "hidden": False,
            "refId": "A",
            "query": {
                "kind": "DataQuery",
                "group": "prometheus",
                "version": "v0",
                "datasource": {"name": PROM},
                "spec": {
                    "expr": expr,
                    "instant": True,
                    "range": False,
                    "queryType": "instant",
                    "editorMode": "code",
                    "legendFormat": "__auto",
                },
            },
        },
    }


def organize() -> list[dict[str, Any]]:
    order = [
        "tier",
        "device_name",
        "if_interface_name",
        "if_Alias",
        "if_OperStatus",
        "parent_device",
        "parent_port",
        "access_node",
        "pon",
        "ont",
        "subscriber",
        "inventory_source",
        "job",
    ]
    hide = {"Time": True, "__name__": True, "eventType": True, "src_addr": True, "role": True, "site": True, "Value": True}
    return [
        {"kind": "Transformation", "group": "labelsToFields", "spec": {"options": {}}},
        {"kind": "Transformation", "group": "merge", "spec": {"options": {}}},
        {
            "kind": "Transformation",
            "group": "organize",
            "spec": {
                "options": {
                    "excludeByName": hide,
                    "indexByName": {name: i for i, name in enumerate(order)},
                    "renameByName": {},
                }
            },
        },
    ]


def panel(pid: int, title: str, viz: str, expr: str | None, *, desc: str, options: dict, field: dict | None = None, transforms: list | None = None) -> dict:
    return {
        "kind": "Panel",
        "spec": {
            "id": pid,
            "title": title,
            "description": desc,
            "links": [],
            "vizConfig": {
                "kind": "VizConfig",
                "group": viz,
                "version": VIZ,
                "spec": {"options": options, "fieldConfig": field or {"defaults": {}, "overrides": []}},
            },
            "data": {
                "kind": "QueryGroup",
                "spec": {
                    "queries": [] if expr is None else [panel_query(expr)],
                    "transformations": transforms or [],
                    "queryOptions": {},
                },
            },
        },
    }


def stat(pid: int, title: str, expr: str, desc: str, steps: list[tuple[float, str]]) -> dict:
    return panel(
        pid,
        title,
        "stat",
        expr,
        desc=desc,
        options={
            "colorMode": "background",
            "graphMode": "none",
            "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
            "textMode": "auto",
            "wideLayout": True,
        },
        field={
            "defaults": {
                "decimals": 0,
                "unit": "short",
                "noValue": "0",
                "color": {"mode": "thresholds"},
                "thresholds": {"mode": "absolute", "steps": [{"value": v, "color": c} for v, c in steps]},
            },
            "overrides": [],
        },
    )


def grid(name: str, x: int, y: int, w: int, h: int) -> dict:
    return {
        "kind": "GridLayoutItem",
        "spec": {"x": x, "y": y, "width": w, "height": h, "element": {"kind": "ElementReference", "name": name}},
    }


def row(title: str, items: list[dict]) -> dict:
    return {
        "kind": "RowsLayoutRow",
        "spec": {
            "title": title,
            "collapse": False,
            "hideHeader": False,
            "fillScreen": False,
            "layout": {"kind": "GridLayout", "spec": {"items": items}},
        },
    }


def count_query(env: dict[str, str], expr: str) -> str:
    code, out = api(
        env,
        "POST",
        "/api/ds/query",
        {
            "from": "now-5m",
            "to": "now",
            "queries": [
                {
                    "refId": "A",
                    "datasource": {"type": "prometheus", "uid": PROM},
                    "expr": f"count({expr}) OR vector(0)",
                    "instant": True,
                }
            ],
        },
    )
    if code != 200 or not isinstance(out, dict):
        raise RuntimeError(f"query failed {code}: {out}")
    item = (out.get("results") or {}).get("A") or {}
    if item.get("error"):
        raise RuntimeError(item["error"])
    frames = item.get("frames") or []
    values = ((frames[0].get("data") or {}).get("values") if frames else None) or []
    if not values or not values[-1]:
        return "none"
    return str(values[-1][-1])


def provision_rules(env: dict[str, str], parents: str, children: str) -> None:
    body = {
        "title": RULE_GROUP,
        "folderUid": FOLDER,
        "interval": 30,
        "rules": [
            rule(
                "evv-enr-uplink",
                "Enrichment uplink down",
                parents,
                "Uplink {{ $labels.if_interface_name }} on {{ $labels.device_name }} is down ({{ $labels.if_Alias }}). Downstream rows with this parent_device and parent_port are held.",
                {"alert_role": "link_parent", "severity": "critical"},
            ),
            rule(
                "evv-enr-downstream",
                "Enrichment downstream unreachable",
                children,
                "{{ $labels.tier }} {{ $labels.device_name }} {{ $labels.subscriber }} is down under {{ $labels.parent_device }} {{ $labels.parent_port }}. Held while that uplink alert is firing.",
                {"alert_role": "access_downstream", "severity": "warning"},
            ),
        ],
    }
    path = (
        f"/api/v1/provisioning/folder/{FOLDER}/rule-groups/"
        + urllib.parse.quote(RULE_GROUP, safe="")
    )
    code, out = api(env, "PUT", path, body)
    if not (200 <= code < 300):
        raise RuntimeError(f"PUT rules -> {code}: {out}")
    print("provisioned 2 enrichment rules")


def inhibit(env: dict[str, str]) -> None:
    name = "evv-uplink-inhibits-access"
    base = f"/apis/notifications.alerting.grafana.app/v1beta1/namespaces/{NS}/inhibitionrules"
    body = {
        "apiVersion": "notifications.alerting.grafana.app/v1beta1",
        "kind": "InhibitionRule",
        "metadata": {"name": name, "namespace": NS},
        "spec": {
            "source_matchers": [
                {"label": "demo", "type": "=", "value": DEMO},
                {"label": "alert_role", "type": "=", "value": "link_parent"},
            ],
            "target_matchers": [
                {"label": "demo", "type": "=", "value": DEMO},
                {"label": "alert_role", "type": "=", "value": "access_downstream"},
            ],
            "equal": ["parent_device", "parent_port"],
        },
    }
    code, existing = api(env, "GET", f"{base}/{name}")
    if code == 200 and isinstance(existing, dict):
        body["metadata"] = existing.get("metadata") or body["metadata"]
        code, out = api(env, "PUT", f"{base}/{name}", body)
        action = "updated"
    else:
        code, out = api(env, "POST", base, body)
        action = "created"
    if code not in (200, 201):
        raise RuntimeError(f"inhibit -> {code}: {out}")
    print(action, name)


def route(env: dict[str, str]) -> None:
    code, policy = api(env, "GET", "/api/v1/provisioning/policies")
    if code != 200 or not isinstance(policy, dict):
        raise RuntimeError(f"GET policies -> {code}")
    routes = [
        item
        for item in (policy.get("routes") or [])
        if ["demo", "=", DEMO] not in (item.get("object_matchers") or [])
    ]
    routes.insert(
        0,
        {
            "receiver": RECEIVER,
            "object_matchers": [["demo", "=", DEMO]],
            "group_by": ["alertname", "parent_device", "parent_port"],
            "group_wait": "30s",
            "group_interval": "5m",
            "repeat_interval": "4h",
            "continue": False,
        },
    )
    policy["routes"] = routes
    code, out = api(env, "PUT", "/api/v1/provisioning/policies", policy)
    if not (200 <= code < 300):
        raise RuntimeError(f"PUT policies -> {code}: {out}")
    print(f"routed demo={DEMO} to {RECEIVER}, grouped by parent_device and parent_port")


def publish_dashboard(env: dict[str, str], all_rows: str, parents: str, held: str, still: str) -> None:
    elements = {
        "guide": panel(1, "How the join gets you to subscriber inhibition", "text", None, desc="", options={"mode": "markdown", "content": GUIDE}),
        "uplinks": stat(2, "Uplinks down", f"count({parents}) OR vector(0)", "Parent alerts. One is enough to hold a branch.", [(0, "green"), (1, "orange")]),
        "held": stat(3, "Downstream held", f"count({held}) OR vector(0)", "OLT, PON, and ONT rows whose parent uplink is down.", [(0, "text"), (1, "blue")]),
        "still": stat(4, "Downstream still notifying", f"count({still}) OR vector(0)", "A down subscriber whose parent uplink is up.", [(0, "green"), (1, "orange")]),
        "tree": panel(
            5,
            "Access tree, SNMP poll rows plus inventory join",
            "table",
            all_rows,
            desc="The two uplink rows are the real ports. Every other row is the mock spreadsheet of who hangs off them.",
            options={"cellHeight": "sm", "showHeader": True, "footer": {"show": False}},
            field={"defaults": {"custom": {"align": "auto", "filterable": True}}, "overrides": []},
            transforms=organize(),
        ),
        "held-table": panel(
            6,
            "Held by the down uplink",
            "table",
            held,
            desc="Everyone we listed behind the down port.",
            options={"cellHeight": "sm", "showHeader": True, "footer": {"show": False}},
            field={"defaults": {"custom": {"align": "auto", "filterable": True}}, "overrides": []},
            transforms=organize(),
        ),
        "still-table": panel(
            7,
            "Still a ticket",
            "table",
            still,
            desc="A customer who is down on a port that is still up.",
            options={"cellHeight": "sm", "showHeader": True, "footer": {"show": False}},
            field={"defaults": {"custom": {"align": "auto", "filterable": True}}, "overrides": []},
            transforms=organize(),
        ),
        "alert-list": panel(
            8,
            "Enrichment alert instances",
            "alertlist",
            None,
            desc="These rows stay firing. The customers behind the down port do not each get a notification.",
            options={
                "maxItems": 40,
                "sortOrder": 3,
                "dashboardAlerts": False,
                "groupMode": "default",
                "groupBy": [],
                "alertName": "",
                "showInstances": True,
                "folder": {"uid": FOLDER, "title": "EVV Lab Network"},
                "stateFilter": {"firing": True, "pending": True, "recovering": False, "noData": False, "normal": False, "error": True},
                "alertInstanceLabelFilter": '{demo="evvlab-enrichment"}',
                "datasource": "",
                "viewMode": "list",
                "showInactiveAlerts": False,
            },
        ),
    }
    body = {
        "apiVersion": "dashboard.grafana.app/v2",
        "kind": "Dashboard",
        "metadata": {"name": UID, "namespace": NS, "annotations": {"grafana.app/folder": FOLDER}},
        "spec": {
            "title": "EVV access enrichment",
            "description": "Inventory join on top of a Kentik-shaped SNMP poll, so one uplink holds the subscribers behind it.",
            "tags": ["evvlab", "alerting", "enrichment"],
            "cursorSync": "Off",
            "liveNow": False,
            "preload": False,
            "editable": True,
            "annotations": [],
            "links": [
                {"title": "Today's SNMP poll inhibition", "url": "/d/evv-alert-inhibition", "type": "link", "icon": "link", "tooltip": "", "tags": [], "asDropdown": False, "targetBlank": False, "includeVars": False, "keepTime": True}
            ],
            "variables": [],
            "timeSettings": {
                "timezone": "browser",
                "from": "now-1h",
                "to": "now",
                "autoRefresh": "30s",
                "autoRefreshIntervals": ["10s", "30s", "1m", "5m"],
                "hideTimepicker": False,
                "fiscalYearStartMonth": 0,
            },
            "elements": elements,
            "layout": {
                "kind": "RowsLayout",
                "spec": {
                    "rows": [
                        row("The path", [grid("guide", 0, 0, 24, 9)]),
                        row("What the join changes", [grid("uplinks", 0, 0, 8, 5), grid("held", 8, 0, 8, 5), grid("still", 16, 0, 8, 5)]),
                        row("Grouped by parent uplink", [grid("tree", 0, 0, 24, 12)]),
                        row("Inhibition", [grid("held-table", 0, 0, 14, 11), grid("still-table", 14, 0, 10, 11)]),
                        row("Rule state", [grid("alert-list", 0, 0, 24, 12)]),
                    ]
                },
            },
        },
    }
    path = f"/apis/dashboard.grafana.app/v2/namespaces/{NS}/dashboards/{UID}"
    code, existing = api(env, "GET", path)
    if code == 200 and isinstance(existing, dict):
        meta = existing.get("metadata") or {}
        body["metadata"]["resourceVersion"] = meta.get("resourceVersion")
        labels = meta.get("labels") or {}
        if labels.get("grafana.app/deprecatedInternalID"):
            body["metadata"]["labels"] = {"grafana.app/deprecatedInternalID": labels["grafana.app/deprecatedInternalID"]}
        code, out = api(env, "PUT", path, body)
        action = "updated"
    else:
        code, out = api(env, "POST", f"/apis/dashboard.grafana.app/v2/namespaces/{NS}/dashboards", body)
        action = "created"
    if not (200 <= code < 300):
        raise RuntimeError(f"dashboard {action} -> {code}: {json.dumps(out)[:800]}")
    print(action, UID)


def main() -> None:
    env = load_env()
    api(env, "DELETE", "/api/datasources/uid/access-enrichment")
    rows = load_rows()
    parents = combine([row for row in rows if row["tier"] == "uplink" and row["value"] == 2])
    children = combine([row for row in rows if row["tier"] != "uplink" and row["value"] == 2])
    everything = combine(rows)
    held = f"({children}) and on (parent_device, parent_port) ({parents})"
    still = f"({children}) unless on (parent_device, parent_port) ({parents})"
    print("uplinks_down", count_query(env, parents))
    print("downstream_down", count_query(env, children))
    print("held", count_query(env, held))
    print("still", count_query(env, still))
    print("rows", count_query(env, everything))
    provision_rules(env, parents, children)
    inhibit(env)
    route(env)
    publish_dashboard(env, everything, parents, held, still)
    print(f"url {env['TMO_WORKSHOP_URL'].rstrip('/')}/d/{UID}")


if __name__ == "__main__":
    main()
