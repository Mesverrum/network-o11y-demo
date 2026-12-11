#!/usr/bin/env python3
"""Dashboard for the EVV Lab Network alert rules and their inhibition impact.

Firing counts come from the same Prometheus and Loki expressions as the rules.
Inhibition impact is the same label join the inhibition rules use:
  link_parent holds link_child on device_name + parent_port
  bgp_state_change holds far_node on peer

Usage:
  python local/scripts/provision-evvlab-alert-dashboard.py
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
NS = "stacks-1847638"
UID = "evv-alert-inhibition"
FOLDER = "evvlab-network"
# v2 stores the datasource UID in `name`. A type/uid object is dropped on save.
PROM = {"name": "afzqa2cuhdwqod"}
LOKI = {"name": "efzqc7y3kjbb4d"}
VIZ = "13.3.0"
PEER_RE = r"Peer (?P<peer>[0-9]+\\.[0-9]+\\.[0-9]+\\.[0-9]+)"

PARENT = (
    'label_replace((kentik_snmp_if_OperStatus{job="ktranslate-polling"} == 2), '
    '"parent_port", "$1", "if_interface_name", "(.+)")'
)
CHILD = (
    'label_replace((kentik_snmp_if_OperStatus{job="ktranslate-polling"} == 7), '
    '"parent_port", "$1", "if_interface_name", "(.+)[./][0-9]+$")'
)
HELD_CHILD = f"({CHILD}) and on (device_name, parent_port) ({PARENT})"
STILL_CHILD = f"({CHILD}) unless on (device_name, parent_port) ({PARENT})"
HOLDING_PARENT = f"({PARENT}) and on (device_name, parent_port) ({CHILD})"
NODE = 'kentik_snmp_PollingHealth{job="ktranslate-polling"} != 1'
PEER_SNMP = (
    'label_replace((kentik_snmp_bgpPeerState{job="ktranslate-polling"} != 6), '
    '"peer", "$1", "bgpPeerRemoteAddr", "(.+)")'
)

BGP = (
    "sum by (device_name, peer) (count_over_time({job=\"syslog\"} "
    "|~ \"bgpBackwardTransNotification\" "
    f'| regexp "{PEER_RE}" [15m]))'
)
FAR = (
    "sum by (device_name, peer) (count_over_time({job=\"syslog\"} "
    "|~ \"(?i)(CEASE|CONN_REJECT|receiveNotification)\" "
    f'| regexp "{PEER_RE}" [15m]))'
)
HELD_FAR = f"({FAR}) and on (peer) ({BGP})"
STILL_FAR = f"({FAR}) unless on (peer) ({BGP})"

GUIDE = """### How to read this

These six rules are the **EVV Lab / network** rule group, in the **EVV Lab Network** folder. A firing alert instance means the condition is true. It is not yet a notification. Inhibition leaves the instance firing and suppresses the notification when a parent alert for the same labels is already firing.

| Parent alert | Holds | Labels that must match |
| --- | --- | --- |
| Link down (`link_parent`) | Lower-layer interface down (`link_child`) | `device_name` and `parent_port` |
| BGP peer state change (`bgp_state_change`) | Far-end peer alerts (`far_node`) | `peer` |

SNMP device unreachable stays visible. Its role is `node` (the polled router). The BGP inhibit matches `far_node` on `peer`.

The alert list is alert instance state, including instances whose notifications are inhibited. The tables are the notification impact. Notifications for `demo=evvlab-network` go to the Commerce GMA integration in IRM.
"""

IFACE_HIDE = {
    "Time": True,
    "__name__": True,
    "job": True,
    "eventType": True,
    "if_Index": True,
    "if_AdminStatus": True,
    "if_PhysAddress": True,
    "if_Speed": True,
    "if_Type": True,
    "src_addr": True,
    "if_Address": True,
    "if_Netmask": True,
    "Value": True,
}
IFACE_ORDER = [
    "device_name",
    "if_interface_name",
    "parent_port",
    "if_Alias",
    "if_Description",
    "if_OperStatus",
    "role",
    "site",
]


def load_env() -> dict[str, str]:
    env: dict[str, str] = {}
    for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        env[key.strip()] = value.strip().strip('"').strip("'")
    return env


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
        "kind": "PanelQuery",
        "spec": {
            "hidden": False,
            "refId": "A",
            "query": {
                "kind": "DataQuery",
                "group": "prometheus",
                "version": "v0",
                "datasource": PROM,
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


def loki_query(expr: str) -> dict[str, Any]:
    return {
        "kind": "PanelQuery",
        "spec": {
            "hidden": False,
            "refId": "A",
            "query": {
                "kind": "DataQuery",
                "group": "loki",
                "version": "v0",
                "datasource": LOKI,
                "spec": {
                    "expr": expr,
                    "instant": True,
                    "range": False,
                    "queryType": "instant",
                    "editorMode": "code",
                },
            },
        },
    }


def organize(order: list[str], hide: dict[str, bool], rename: dict[str, str] | None = None) -> list[dict[str, Any]]:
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
                    "renameByName": rename or {},
                }
            },
        },
    ]


def panel(
    pid: int,
    title: str,
    viz: str,
    queries: list[dict[str, Any]],
    *,
    desc: str = "",
    options: dict[str, Any] | None = None,
    field: dict[str, Any] | None = None,
    transforms: list[dict[str, Any]] | None = None,
    links: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "kind": "Panel",
        "spec": {
            "id": pid,
            "title": title,
            "description": desc,
            "links": links or [],
            "vizConfig": {
                "kind": "VizConfig",
                "group": viz,
                "version": VIZ,
                "spec": {
                    "options": options or {},
                    "fieldConfig": field or {"defaults": {}, "overrides": []},
                },
            },
            "data": {
                "kind": "QueryGroup",
                "spec": {
                    "queries": queries,
                    "transformations": transforms or [],
                    "queryOptions": {},
                },
            },
        },
    }


def stat(pid: int, title: str, query: dict[str, Any], desc: str, steps: list[dict[str, Any]], link: str) -> dict[str, Any]:
    return panel(
        pid,
        title,
        "stat",
        [query],
        desc=desc,
        options={
            "colorMode": "background",
            "graphMode": "none",
            "justifyMode": "auto",
            "orientation": "auto",
            "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
            "textMode": "auto",
            "wideLayout": True,
        },
        field={
            "defaults": {
                "unit": "short",
                "decimals": 0,
                "thresholds": {"mode": "absolute", "steps": steps},
                "color": {"mode": "thresholds"},
                "noValue": "0",
            },
            "overrides": [],
        },
        links=[{"title": "Open alert rule", "url": link, "targetBlank": False}],
    )


def steps(*pairs: tuple[float, str]) -> list[dict[str, Any]]:
    return [{"value": value, "color": color} for value, color in pairs]


def rule_link(uid: str) -> str:
    return f"/alerting/grafana/{uid}/view"


def grid(name: str, x: int, y: int, w: int, h: int) -> dict[str, Any]:
    return {
        "kind": "GridLayoutItem",
        "spec": {
            "x": x,
            "y": y,
            "width": w,
            "height": h,
            "element": {"kind": "ElementReference", "name": name},
        },
    }


def row(title: str, items: list[dict[str, Any]]) -> dict[str, Any]:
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


def build() -> tuple[dict[str, Any], dict[str, Any]]:
    elements: dict[str, Any] = {
        "guide": panel(
            1,
            "How inhibition is applied",
            "text",
            [],
            options={"mode": "markdown", "content": GUIDE},
        ),
        "hit-link": stat(
            2,
            "Link down",
            prom_query(f"count({PARENT}) OR vector(0)"),
            "role=link_parent. Physical interfaces whose oper-status sample is 2 (down). This alert inhibits lower-layer children on the same device and parent port.",
            steps((0, "green"), (1, "orange")),
            rule_link("evv-link-down"),
        ),
        "hit-child": stat(
            3,
            "Lower-layer down",
            prom_query(f"count({CHILD}) OR vector(0)"),
            "role=link_child. Interfaces whose oper-status sample is 7 (lowerLayerDown). Some of these are held by a parent link; the impact row splits them.",
            steps((0, "green"), (1, "orange")),
            rule_link("evv-lower-layer-down"),
        ),
        "hit-bgp": stat(
            4,
            "BGP state change",
            loki_query(f"count({BGP}) OR vector(0)"),
            "role=bgp_state_change. Peers with a bgpBackwardTransNotification syslog in the last 15 minutes. This alert inhibits far-end peer alerts on the same peer IP.",
            steps((0, "green"), (1, "orange")),
            rule_link("evv-bgp-state-change"),
        ),
        "hit-far": stat(
            5,
            "Far-end reject",
            loki_query(f"count({FAR}) OR vector(0)"),
            "role=far_node. CEASE, CONN_REJECT, or receiveNotification syslog for a peer in the last 15 minutes. Held while the state-change alert for that peer is firing.",
            steps((0, "green"), (1, "orange")),
            rule_link("evv-far-end-peer-down"),
        ),
        "hit-snmp-peer": stat(
            6,
            "SNMP peer not established",
            prom_query(f"count({PEER_SNMP}) OR vector(0)"),
            "role=far_node. Polled bgpPeerState values other than 6 (established). Quiet while every sample is established. The same peer inhibit will hold it when a session leaves established.",
            steps((0, "green"), (1, "orange")),
            rule_link("evv-snmp-peer-down"),
        ),
        "hit-node": stat(
            7,
            "Device unreachable",
            prom_query(f"count({NODE}) OR vector(0)"),
            "role=node. PollingHealth other than healthy. This is the polled router, and the BGP inhibit does not match this role.",
            steps((0, "green"), (1, "red")),
            rule_link("evv-device-unreachable"),
        ),
        "held-child-n": stat(
            8,
            "Lower-layer held",
            prom_query(f"count({HELD_CHILD}) OR vector(0)"),
            "Lower-layer interfaces whose device_name and parent_port match a link-down alert. Their notifications are inhibited.",
            steps((0, "text"), (1, "blue")),
            rule_link("evv-lower-layer-down"),
        ),
        "still-child-n": stat(
            9,
            "Lower-layer still notifying",
            prom_query(f"count({STILL_CHILD}) OR vector(0)"),
            "Lower-layer interfaces with no down physical parent on the same device and parent_port. LAGs and named logical interfaces land here.",
            steps((0, "green"), (1, "orange")),
            rule_link("evv-lower-layer-down"),
        ),
        "held-far-n": stat(
            10,
            "Far-end reject held",
            loki_query(f"count({HELD_FAR}) OR vector(0)"),
            "Far-end reject logs whose peer IP also has a BGP state-change log. Their notifications are inhibited.",
            steps((0, "text"), (1, "blue")),
            rule_link("evv-far-end-peer-down"),
        ),
        "still-far-n": stat(
            11,
            "Far-end reject still notifying",
            loki_query(f"count({STILL_FAR}) OR vector(0)"),
            "Far-end reject logs with no BGP state-change alert for that peer. Expect zero while both peers are flapping in syslog.",
            steps((0, "green"), (1, "red")),
            rule_link("evv-far-end-peer-down"),
        ),
        "holding-parents": panel(
            12,
            "Down links holding a lower-layer interface",
            "table",
            [prom_query(HOLDING_PARENT)],
            desc="Link-down instances that match at least one lower-layer child on device_name and parent_port.",
            options={"cellHeight": "sm", "showHeader": True, "footer": {"show": False}},
            field={"defaults": {"custom": {"align": "auto", "filterable": True}}, "overrides": []},
            transforms=organize(IFACE_ORDER, IFACE_HIDE),
            links=[{"title": "Open alert rule", "url": rule_link("evv-link-down"), "targetBlank": False}],
        ),
        "held-children": panel(
            13,
            "Lower-layer interfaces whose notification is held",
            "table",
            [prom_query(HELD_CHILD)],
            desc="These stay firing on the rule. The link-down inhibit stops the notification.",
            options={"cellHeight": "sm", "showHeader": True, "footer": {"show": False}},
            field={"defaults": {"custom": {"align": "auto", "filterable": True}}, "overrides": []},
            transforms=organize(IFACE_ORDER, IFACE_HIDE),
            links=[{"title": "Open alert rule", "url": rule_link("evv-lower-layer-down"), "targetBlank": False}],
        ),
        "still-children": panel(
            14,
            "Lower-layer interfaces still notifying",
            "table",
            [prom_query(STILL_CHILD)],
            desc="No matching link-down parent, so inhibition does not apply. Typical rows are LAGs and named logical interfaces.",
            options={"cellHeight": "sm", "showHeader": True, "footer": {"show": False}},
            field={"defaults": {"custom": {"align": "auto", "filterable": True}}, "overrides": []},
            transforms=organize(IFACE_ORDER, IFACE_HIDE),
            links=[{"title": "Open alert rule", "url": rule_link("evv-lower-layer-down"), "targetBlank": False}],
        ),
        "held-peers": panel(
            15,
            "Far-end peers whose notification is held",
            "table",
            [loki_query(HELD_FAR)],
            desc="CEASE / connection-reject count for peers that also have a BGP backward-transition log. The state-change alert inhibits these.",
            options={"cellHeight": "sm", "showHeader": True, "footer": {"show": False}},
            field={"defaults": {"custom": {"align": "auto", "filterable": True}, "decimals": 0}, "overrides": []},
            transforms=organize(
                ["device_name", "peer"],
                {"Time": True},
                {"Value": "log lines / 15m"},
            ),
            links=[{"title": "Open alert rule", "url": rule_link("evv-far-end-peer-down"), "targetBlank": False}],
        ),
        "nodes": panel(
            16,
            "Unreachable devices (not inhibited)",
            "table",
            [prom_query(NODE)],
            desc="PollingHealth is not healthy. Role node is outside both inhibition rules, so this notification still goes out.",
            options={"cellHeight": "sm", "showHeader": True, "footer": {"show": False}},
            field={"defaults": {"custom": {"align": "auto", "filterable": True}}, "overrides": []},
            transforms=organize(
                ["device_name", "PollingHealth", "PollingHealthReason", "src_addr", "role", "site"],
                {
                    "Time": True,
                    "__name__": True,
                    "job": True,
                    "eventType": True,
                    "Value": True,
                },
            ),
            links=[{"title": "Open alert rule", "url": rule_link("evv-device-unreachable"), "targetBlank": False}],
        ),
        "alert-list": panel(
            17,
            "Alert instances",
            "alertlist",
            [],
            desc="Firing and pending instances in EVV Lab Network. Inhibition does not remove a row here. Use the tables above to see which notifications are held.",
            options={
                "maxItems": 100,
                "sortOrder": 3,
                "dashboardAlerts": False,
                "groupMode": "default",
                "groupBy": [],
                "alertName": "",
                "showInstances": True,
                "folder": {"uid": FOLDER, "title": "EVV Lab Network"},
                "stateFilter": {
                    "firing": True,
                    "pending": True,
                    "recovering": False,
                    "noData": False,
                    "normal": False,
                    "error": True,
                },
                "alertInstanceLabelFilter": '{demo="evvlab-network"}',
                "datasource": "",
                "viewMode": "list",
                "showInactiveAlerts": False,
            },
        ),
    }
    layout = {
        "kind": "RowsLayout",
        "spec": {
            "rows": [
                row("Rules", [grid("guide", 0, 0, 24, 8)]),
                row(
                    "Firing",
                    [
                        grid("hit-link", 0, 0, 4, 5),
                        grid("hit-child", 4, 0, 4, 5),
                        grid("hit-bgp", 8, 0, 4, 5),
                        grid("hit-far", 12, 0, 4, 5),
                        grid("hit-snmp-peer", 16, 0, 4, 5),
                        grid("hit-node", 20, 0, 4, 5),
                    ],
                ),
                row(
                    "Inhibition impact",
                    [
                        grid("held-child-n", 0, 0, 6, 5),
                        grid("still-child-n", 6, 0, 6, 5),
                        grid("held-far-n", 12, 0, 6, 5),
                        grid("still-far-n", 18, 0, 6, 5),
                    ],
                ),
                row(
                    "Link down holds lower-layer down",
                    [
                        grid("holding-parents", 0, 0, 12, 11),
                        grid("held-children", 12, 0, 12, 11),
                    ],
                ),
                row("Lower-layer alerts with no parent link", [grid("still-children", 0, 0, 24, 10)]),
                row(
                    "BGP state-change log holds the far end",
                    [
                        grid("held-peers", 0, 0, 12, 8),
                        grid("nodes", 12, 0, 12, 8),
                    ],
                ),
                row("Rule state", [grid("alert-list", 0, 0, 24, 14)]),
            ]
        },
    }
    return elements, layout


def envelope(elements: dict[str, Any], layout: dict[str, Any]) -> dict[str, Any]:
    return {
        "apiVersion": "dashboard.grafana.app/v2",
        "kind": "Dashboard",
        "metadata": {
            "name": UID,
            "namespace": NS,
            "annotations": {"grafana.app/folder": FOLDER},
        },
        "spec": {
            "title": "EVV alert rules and inhibition",
            "description": "EVV Lab Network rules, firing instances, and which notifications inhibition is suppressing.",
            "tags": ["evvlab", "alerting"],
            "cursorSync": "Off",
            "liveNow": False,
            "preload": False,
            "editable": True,
            "annotations": [],
            "links": [
                {
                    "title": "EVV Lab Network alert rules",
                    "url": "/alerting/list?search=namespace:%22EVV%20Lab%20Network%22",
                    "type": "link",
                    "icon": "bell",
                    "tooltip": "Open the alert list filtered to this folder",
                    "tags": [],
                    "asDropdown": False,
                    "targetBlank": True,
                    "includeVars": False,
                    "keepTime": False,
                }
            ],
            "variables": [],
            "timeSettings": {
                "timezone": "browser",
                "from": "now-1h",
                "to": "now",
                "autoRefresh": "30s",
                "autoRefreshIntervals": ["5s", "10s", "30s", "1m", "5m", "15m", "30m", "1h", "2h", "1d"],
                "hideTimepicker": False,
                "fiscalYearStartMonth": 0,
            },
            "elements": elements,
            "layout": layout,
        },
    }


def main() -> None:
    env = load_env()
    elements, layout = build()
    body = envelope(elements, layout)
    path = f"/apis/dashboard.grafana.app/v2/namespaces/{NS}/dashboards/{UID}"
    code, existing = api(env, "GET", path)
    if code == 200 and isinstance(existing, dict):
        meta = existing.get("metadata") or {}
        body["metadata"]["resourceVersion"] = meta.get("resourceVersion")
        labels = meta.get("labels") or {}
        if labels.get("grafana.app/deprecatedInternalID"):
            body["metadata"]["labels"] = {
                "grafana.app/deprecatedInternalID": labels["grafana.app/deprecatedInternalID"]
            }
        code, out = api(env, "PUT", path, body)
        action = "updated"
    else:
        code, out = api(env, "POST", f"/apis/dashboard.grafana.app/v2/namespaces/{NS}/dashboards", body)
        action = "created"
    if not (200 <= code < 300):
        raise SystemExit(f"{action} failed {code}: {json.dumps(out)[:1500]}")
    code, saved = api(env, "GET", path)
    spec = (saved or {}).get("spec") or {}
    folder = ((saved or {}).get("metadata") or {}).get("annotations", {}).get("grafana.app/folder")
    print(
        f"{action} {UID} layout={spec.get('layout', {}).get('kind')} "
        f"elements={len(spec.get('elements') or {})} folder={folder} "
        f"generation={((saved or {}).get('metadata') or {}).get('generation')}"
    )
    print(f"url {env['TMO_WORKSHOP_URL'].rstrip('/')}/d/{UID}")


if __name__ == "__main__":
    main()
