#!/usr/bin/env python3
"""Alert workshop on networko11ydev, retargeted off the Evansville stack.

The pathfinder clicks (folder EVV Lab Network, rule UIDs, demo=evvlab-network)
stay. The queries use the colocated Clos:

- physical down is kentik_snmp_if_OperStatus == 2 (label if_OperStatus="down")
- a child is a .0 subinterface that is also down, not oper-status 7
- BGP parent is tBgpPeerNgConnState != 6 (established). Peer IP is the last
  four octets of Index.
- the far-end child is tBgpPeerNgOperStatus!="inService" on that same peer
- syslog is a tight CEASE/idle filter and is often quiet
- PollingHealth == 1 is GOOD, so unreachable stays quiet while the lab answers

Receiver is the contact point "Lab network" (webhook to this stack's /api/health).
It does not page anyone. There is no Commerce GMA integration on this stack.
"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import tempfile
from pathlib import Path

CTX = "networko11ydev"
NS = "stacks-1544961"
FOLDER_UID = "evvlab-network"
FOLDER_TITLE = "EVV Lab Network"
RULE_GROUP = "EVV Lab / network"
DEMO = "evvlab-network"
RECEIVER = "Lab network"
PROM = {"name": "grafanacloud-prom"}
LOKI = {"name": "grafanacloud-logs"}
JOB = 'job=~"ktranslate-snmp-srl-.*"'
PEER_RE = r".*\\.([0-9]+\\.[0-9]+\\.[0-9]+\\.[0-9]+)$"
SUBIF = r".+\\.[0-9]+"

PARENT = (
    "label_replace("
    f'((kentik_snmp_if_OperStatus{{{JOB}}} == 2) unless '
    f'(kentik_snmp_if_OperStatus{{{JOB},if_interface_name=~"{SUBIF}"}})), '
    '"parent_port", "$1", "if_interface_name", "(.+)")'
)
CHILD = (
    "label_replace("
    f'(kentik_snmp_if_OperStatus{{{JOB},if_interface_name=~"{SUBIF}"}} == 2), '
    '"parent_port", "$1", "if_interface_name", "(.+)\\\\.[0-9]+")'
)
BGP = (
    "label_replace("
    f'(kentik_snmp_tBgpPeerNgConnState{{{JOB}}} != 6), '
    f'"peer", "$1", "Index", "{PEER_RE}")'
)
FAR = (
    "label_replace("
    f'(kentik_snmp_tBgpPeerNgConnState{{{JOB},tBgpPeerNgOperStatus!="inService"}}), '
    f'"peer", "$1", "Index", "{PEER_RE}")'
)
NODE = f'kentik_snmp_PollingHealth{{{JOB}}} != 1'
HELD_CHILD = f"({CHILD}) and on (device_name, parent_port) ({PARENT})"
STILL_CHILD = f"({CHILD}) unless on (device_name, parent_port) ({PARENT})"
HOLDING_PARENT = f"({PARENT}) and on (device_name, parent_port) ({CHILD})"
HELD_FAR = f"({FAR}) and on (peer) ({BGP})"
STILL_FAR = f"({FAR}) unless on (peer) ({BGP})"
SYSLOG = (
    'sum by (device_name, peer) (count_over_time({service_name="alloy-syslog"} '
    '|~ "CEASE|cease|Idle|idle" '
    '| regexp "\\\\+00:00 (?P<device_name>\\\\S+)" '
    '| regexp "(?P<peer>[0-9]+\\\\.[0-9]+\\\\.[0-9]+\\\\.[0-9]+)" [15m]))'
)

GUIDE = """### How to read this

These six rules are the **EVV Lab / network** group. The folder name is from the Metronet workshop. The telemetry is the colocated Clos on this stack (spine1, leaf1, leaf2, leaf-br1, leaf-br2).

A firing alert instance means the condition is true. It is not yet a notification. Inhibition leaves the instance firing and suppresses the notification when a parent for the same labels is already firing.

| Parent alert | Holds | Labels that must match |
| --- | --- | --- |
| Link down (`link_parent`) | Lower-layer interface down (`link_child`) | `device_name` and `parent_port` |
| BGP peer state change (`bgp_state_change`) | Far-end peer alerts (`far_node`) | `peer` |

Link down is a physical port whose oper-status sample is 2. The child is a `.0` subinterface that is also 2, not oper-status 7. BGP peer state change is SNMP conn state other than 6 (established). The far-end rule is that peer's oper status leaving inService. SNMP device unreachable stays visible. Its role is `node`.

Notifications for `demo=evvlab-network` go to the **Lab network** contact point. That webhook does not page anyone. This stack does not have the Commerce GMA on-call ladder.
"""

ROOT = Path(__file__).resolve().parents[1]
DASH_PATH = Path(__file__).resolve().parent / "provision-evvlab-alert-dashboard.py"


def gcx(args: list[str], body: dict | list | None = None) -> tuple[int, object]:
    cmd = ["gcx", "--context", CTX, *args]
    tmp = None
    if body is not None:
        tmp = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
        json.dump(body, tmp)
        tmp.close()
        cmd.extend(["-d", "@" + tmp.name])
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if tmp:
        Path(tmp.name).unlink(missing_ok=True)
    raw = (proc.stdout or "") + "\n" + (proc.stderr or "")
    if "spilled_to" in raw and "{" in raw:
        meta = json.JSONDecoder().raw_decode(raw[raw.find("{"):])[0]
        if isinstance(meta, dict) and meta.get("spilled_to"):
            return 200, json.load(open(meta["spilled_to"], encoding="utf-8"))
    cut = min([i for i in (raw.find("{"), raw.find("[")) if i >= 0], default=-1)
    if cut < 0:
        return proc.returncode or 1, {"message": raw[:500]}
    val = json.JSONDecoder().raw_decode(raw[cut:])[0]
    if isinstance(val, dict) and val.get("type") == "gcx.error":
        summary = val.get("error", {}).get("summary", "")
        code = next((int(p) for p in summary.split() if p.isdigit()), proc.returncode or 1)
        return code, val
    return 200 if proc.returncode == 0 else proc.returncode, val


def prom_ok(expr: str) -> None:
    code, body = gcx(["metrics", "query", expr, "--since", "30m", "-o", "json"])
    if not isinstance(body, dict) or body.get("status") != "success":
        raise SystemExit(f"query failed: {json.dumps(body)[:500]}\nexpr: {expr[:240]}")
    n = len((body.get("data") or {}).get("result") or [])
    print(f"query ok series={n} {expr[:90]}")


def load_dash():
    spec = importlib.util.spec_from_file_location("evv_dash", DASH_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def reduce_last() -> dict:
    return {
        "refId": "B",
        "datasourceUid": "__expr__",
        "model": {
            "datasource": {"type": "__expr__", "uid": "__expr__"},
            "expression": "A",
            "reducer": "last",
            "refId": "B",
            "settings": {"mode": "dropNN"},
            "type": "reduce",
        },
    }


def threshold_gt0() -> dict:
    return {
        "refId": "C",
        "datasourceUid": "__expr__",
        "model": {
            "conditions": [
                {
                    "evaluator": {"params": [0], "type": "gt"},
                    "operator": {"type": "and"},
                    "query": {"params": ["C"]},
                    "reducer": {"params": [], "type": "last"},
                    "type": "query",
                }
            ],
            "datasource": {"type": "__expr__", "uid": "__expr__"},
            "expression": "B",
            "refId": "C",
            "type": "threshold",
        },
    }


def prom_alert(expr: str) -> dict:
    return {
        "refId": "A",
        "relativeTimeRange": {"from": 600, "to": 0},
        "datasourceUid": "grafanacloud-prom",
        "model": {
            "datasource": {"type": "prometheus", "uid": "grafanacloud-prom"},
            "editorMode": "code",
            "expr": expr,
            "instant": True,
            "intervalMs": 1000,
            "maxDataPoints": 43200,
            "refId": "A",
        },
    }


def loki_alert(expr: str) -> dict:
    return {
        "refId": "A",
        "queryType": "instant",
        "relativeTimeRange": {"from": 900, "to": 0},
        "datasourceUid": "grafanacloud-logs",
        "model": {
            "datasource": {"type": "loki", "uid": "grafanacloud-logs"},
            "editorMode": "code",
            "expr": expr,
            "instant": True,
            "queryType": "instant",
            "refId": "A",
        },
    }


def rule(uid: str, title: str, query: dict, summary: str, labels: dict, for_: str) -> dict:
    return {
        "uid": uid,
        "title": title,
        "condition": "C",
        "data": [query, reduce_last(), threshold_gt0()],
        "noDataState": "OK",
        "execErrState": "KeepLast",
        "for": for_,
        "annotations": {"summary": summary},
        "labels": {"demo": DEMO, "category": "network", **labels},
        "isPaused": False,
    }


def rules() -> list[dict]:
    return [
        rule(
            "evv-link-down",
            "Link down",
            prom_alert(PARENT),
            "Port {{ $labels.if_interface_name }} on {{ $labels.device_name }} is down.",
            {"role": "link_parent", "severity": "critical", "domain": "interfaces"},
            "1m",
        ),
        rule(
            "evv-lower-layer-down",
            "Lower-layer interface down",
            prom_alert(CHILD),
            "Subinterface {{ $labels.if_interface_name }} on {{ $labels.device_name }} is down. Parent port {{ $labels.parent_port }}.",
            {"role": "link_child", "severity": "warning", "domain": "interfaces"},
            "1m",
        ),
        rule(
            "evv-bgp-state-change",
            "BGP peer state change",
            prom_alert(BGP),
            "SNMP on {{ $labels.device_name }} says the session to {{ $labels.peer }} is not established.",
            {"role": "bgp_state_change", "severity": "warning", "domain": "routing"},
            "1m",
        ),
        rule(
            "evv-far-end-peer-down",
            "Far-end peer rejected session",
            prom_alert(FAR),
            "Oper status for {{ $labels.peer }} on {{ $labels.device_name }} is not inService. Held while the conn-state alert for that peer is firing.",
            {"role": "far_node", "severity": "warning", "domain": "routing"},
            "1m",
        ),
        rule(
            "evv-snmp-peer-down",
            "Far-end BGP peer not established",
            loki_alert(SYSLOG),
            "Syslog on {{ $labels.device_name }} mentioned a session problem for {{ $labels.peer }}. Often quiet on this lab. The SNMP rules move first.",
            {"role": "far_node", "severity": "warning", "domain": "routing"},
            "1m",
        ),
        rule(
            "evv-device-unreachable",
            "SNMP device unreachable",
            prom_alert(NODE),
            "The collector could not get SNMP from {{ $labels.device_name }}.",
            {"role": "node", "severity": "critical", "domain": "collection"},
            "5m",
        ),
    ]


def ensure_folder() -> None:
    code, existing = gcx(["api", "-X", "GET", f"/api/folders/{FOLDER_UID}"])
    if code == 200 and isinstance(existing, dict) and existing.get("uid") == FOLDER_UID:
        print("folder exists", FOLDER_UID)
        return
    code, out = gcx(["api", "-X", "POST", "/api/folders"], {"uid": FOLDER_UID, "title": FOLDER_TITLE})
    if code not in (200, 201):
        raise SystemExit(f"create folder {code}: {json.dumps(out)[:400]}")
    print("created folder", FOLDER_UID)


def provision_rules() -> None:
    # Per-rule POST. The folder rule-group URL 404s on this stack, and a slash
    # in the group name cannot live in that path. The group title still has the
    # slash so the pathfinder click on "EVV Lab / network" matches.
    for item in rules():
        body = {**item, "folderUID": FOLDER_UID, "ruleGroup": RULE_GROUP, "orgId": 1}
        uid = body["uid"]
        code, existing = gcx(["api", "-X", "GET", f"/api/v1/provisioning/alert-rules/{uid}"])
        if code == 200 and isinstance(existing, dict) and existing.get("uid") == uid:
            code, out = gcx(["api", "-X", "PUT", f"/api/v1/provisioning/alert-rules/{uid}"], body)
            action = "updated"
        else:
            code, out = gcx(["api", "-X", "POST", "/api/v1/provisioning/alert-rules"], body)
            action = "created"
        if not (200 <= code < 300) or (isinstance(out, dict) and out.get("type") == "gcx.error"):
            raise SystemExit(f"{action} {uid} {code}: {json.dumps(out)[:800]}")
        print(action, uid)


def inhibit(name: str, source_role: str, target_role: str, equal: list[str]) -> None:
    base = f"/apis/notifications.alerting.grafana.app/v1beta1/namespaces/{NS}/inhibitionrules"
    spec = {
        "source_matchers": [{"label": "role", "type": "=", "value": source_role}],
        "target_matchers": [{"label": "role", "type": "=", "value": target_role}],
        "equal": equal,
    }
    env = {
        "apiVersion": "notifications.alerting.grafana.app/v1beta1",
        "kind": "InhibitionRule",
        "metadata": {"name": name, "namespace": NS},
        "spec": spec,
    }
    code, existing = gcx(["api", "-X", "GET", f"{base}/{name}"])
    if code == 200 and isinstance(existing, dict) and existing.get("metadata"):
        env["metadata"] = existing["metadata"]
        env["metadata"]["name"] = name
        env["metadata"]["namespace"] = NS
        code2, out = gcx(["api", "-X", "PUT", f"{base}/{name}"], env)
        action = "updated"
    else:
        code2, out = gcx(["api", "-X", "POST", base], env)
        action = "created"
    if code2 not in (200, 201):
        raise SystemExit(f"inhibit {name} {code2}: {json.dumps(out)[:500]}")
    print(action, "inhibition", name)


def ensure_receiver() -> None:
    code, points = gcx(["api", "-X", "GET", "/api/v1/provisioning/contact-points"])
    names = {p.get("name") for p in points} if isinstance(points, list) else set()
    if RECEIVER in names:
        print("contact point exists", RECEIVER)
        return
    body = {
        "name": RECEIVER,
        "type": "webhook",
        "settings": {
            "url": "https://networko11ydev.grafana.net/api/health",
            "httpMethod": "POST",
        },
        "disableResolveMessage": True,
    }
    code, out = gcx(["api", "-X", "POST", "/api/v1/provisioning/contact-points"], body)
    if code not in (200, 201, 202):
        raise SystemExit(f"contact point {code}: {json.dumps(out)[:500]}")
    print("created contact point", RECEIVER)


def route_to_receiver() -> None:
    code, policy = gcx(["api", "-X", "GET", "/api/v1/provisioning/policies"])
    if code != 200 or not isinstance(policy, dict):
        raise SystemExit(f"GET policies {code}: {json.dumps(policy)[:400]}")
    routes = [
        route
        for route in (policy.get("routes") or [])
        if ["demo", "=", DEMO] not in (route.get("object_matchers") or [])
    ]
    routes.insert(
        0,
        {
            "receiver": RECEIVER,
            "object_matchers": [["demo", "=", DEMO]],
            "group_by": ["alertname", "device_name"],
            "group_wait": "30s",
            "group_interval": "5m",
            "repeat_interval": "4h",
            "continue": False,
        },
    )
    policy["routes"] = routes
    code, out = gcx(["api", "-X", "PUT", "/api/v1/provisioning/policies"], policy)
    if not (200 <= code < 300):
        raise SystemExit(f"PUT policies {code}: {json.dumps(out)[:500]}")
    print(f"routed demo={DEMO} to {RECEIVER}")


def put_dashboard(dash, uid: str, title: str, elements: dict, layout: dict, description: str) -> None:
    dash.NS = NS
    dash.UID = uid
    body = dash.envelope(elements, layout)
    body["spec"]["title"] = title
    body["spec"]["description"] = description
    body["metadata"]["name"] = uid
    body["metadata"]["namespace"] = NS
    body["metadata"]["annotations"] = {"grafana.app/folder": FOLDER_UID}
    path = f"/apis/dashboard.grafana.app/v2/namespaces/{NS}/dashboards/{uid}"
    code, existing = gcx(["api", "-X", "GET", path])
    if code == 200 and isinstance(existing, dict) and existing.get("metadata"):
        meta = existing["metadata"]
        body["metadata"]["resourceVersion"] = meta.get("resourceVersion")
        labels = meta.get("labels") or {}
        if labels.get("grafana.app/deprecatedInternalID"):
            body["metadata"]["labels"] = {
                "grafana.app/deprecatedInternalID": labels["grafana.app/deprecatedInternalID"]
            }
        code, out = gcx(["api", "-X", "PUT", path], body)
        action = "updated"
    else:
        code, out = gcx(
            ["api", "-X", "POST", f"/apis/dashboard.grafana.app/v2/namespaces/{NS}/dashboards"],
            body,
        )
        action = "created"
    if not (200 <= code < 300):
        raise SystemExit(f"dashboard {uid} {action} {code}: {json.dumps(out)[:800]}")
    code, saved = gcx(["api", "-X", "GET", path])
    spec = (saved or {}).get("spec") or {} if isinstance(saved, dict) else {}
    kind = (spec.get("layout") or {}).get("kind")
    gen = ((saved or {}).get("metadata") or {}).get("generation") if isinstance(saved, dict) else None
    print(f"{action} {uid} layout={kind} generation={gen}")


def dashboards(dash) -> None:
    dash.NS = NS
    dash.PROM = PROM
    dash.LOKI = LOKI
    dash.FOLDER = FOLDER_UID
    dash.PARENT = PARENT
    dash.CHILD = CHILD
    dash.BGP = BGP
    dash.FAR = FAR
    dash.PEER_SNMP = BGP
    dash.NODE = NODE
    dash.HELD_CHILD = HELD_CHILD
    dash.STILL_CHILD = STILL_CHILD
    dash.HOLDING_PARENT = HOLDING_PARENT
    dash.HELD_FAR = HELD_FAR
    dash.STILL_FAR = STILL_FAR
    dash.GUIDE = GUIDE
    real_loki = dash.loki_query
    real_prom = dash.prom_query

    def routed(expr: str):
        if "service_name" in expr or "alloy-syslog" in expr:
            return real_loki(expr)
        return real_prom(expr)

    dash.loki_query = routed
    elements, layout = dash.build()
    descriptions = {
        "Link down": "Physical ports whose oper-status sample is 2. Inhibits .0 subinterfaces on the same device and parent port.",
        "Lower-layer down": "Subinterfaces matching ethernet-1/x.0 whose sample is 2. Not oper-status 7. This lab does not emit 7.",
        "BGP state change": "SNMP conn state other than 6 (established). Peer is the last four octets of Index. This is the parent for the far-end rule.",
        "Far-end reject": "Same peer, oper status not inService. Held while the conn-state alert for that peer is firing.",
        "SNMP peer not established": "Same conn-state count as the parent, so you can open the rule beside it. The syslog rule is the one that is often quiet.",
        "Device unreachable": "PollingHealth other than 1 (GOOD). Quiet while every box answers.",
        "Lower-layer held": "Subinterfaces whose device and parent port match a link-down alert.",
        "Lower-layer still notifying": "Down subinterfaces with no down physical parent of that name.",
        "Far-end reject held": "Peers whose oper status is not inService and whose conn state is also not established.",
        "Far-end reject still notifying": "Oper status left inService with no matching conn-state parent, or the reverse.",
        "Unreachable devices (not inhibited)": "PollingHealth is not GOOD. Role node is outside both inhibition rules.",
    }
    for el in elements.values():
        title = el["spec"]["title"]
        if title in descriptions:
            el["spec"]["description"] = descriptions[title]
    # The snmp stat should show the quiet syslog rule, not a second copy of conn state.
    elements["hit-snmp-peer"]["spec"]["data"]["spec"]["queries"] = [real_loki(f"sum({SYSLOG})")]
    elements["hit-snmp-peer"]["spec"]["description"] = (
        "Syslog lines that look like CEASE or idle, with a host and a peer IP. Often zero. The SNMP rules are the ones that fire."
    )
    put_dashboard(
        dash,
        "evv-alert-inhibition",
        "EVV alert rules and inhibition",
        elements,
        layout,
        "Clos lab rules on networko11ydev. Folder name kept so the Metronet pathfinder clicks still land.",
    )
    enrich_elements = {
        "uplinks": dash.stat(
            1,
            "Uplinks down",
            dash.prom_query(f"count({PARENT}) OR vector(0)"),
            "Physical ports down right now. Read the number on the screen.",
            dash.steps((0, "green"), (1, "orange")),
            "/alerting/grafana/evv-link-down/view",
        ),
        "tree": dash.panel(
            2,
            "Access tree, SNMP poll rows plus inventory join",
            "table",
            [dash.prom_query(PARENT)],
            desc="The subscriber spreadsheet from the Metronet stack is not on this lab. These rows are the physical ports the poll says are down.",
            options={"cellHeight": "sm", "showHeader": True, "footer": {"show": False}},
            field={"defaults": {"custom": {"align": "auto", "filterable": True}}, "overrides": []},
            transforms=dash.organize(
                ["device_name", "if_interface_name", "parent_port", "if_OperStatus"],
                {"Time": True, "__name__": True, "job": True, "Value": True},
            ),
        ),
        "held-n": dash.stat(
            3,
            "Downstream held",
            dash.prom_query(f"count({HELD_CHILD}) OR vector(0)"),
            "Down .0 subinterfaces whose physical parent is also down.",
            dash.steps((0, "text"), (1, "blue")),
            "/alerting/grafana/evv-lower-layer-down/view",
        ),
        "held": dash.panel(
            4,
            "Held by the down uplink",
            "table",
            [dash.prom_query(HELD_CHILD)],
            desc="The child interface stays down. The link-down rule holds the notification.",
            options={"cellHeight": "sm", "showHeader": True, "footer": {"show": False}},
            field={"defaults": {"custom": {"align": "auto", "filterable": True}}, "overrides": []},
            transforms=dash.organize(
                ["device_name", "if_interface_name", "parent_port", "if_OperStatus"],
                {"Time": True, "__name__": True, "job": True, "Value": True},
            ),
        ),
        "still-n": dash.stat(
            5,
            "Downstream still notifying",
            dash.prom_query(f"count({STILL_CHILD}) OR vector(0)"),
            "A down subinterface whose physical parent is not down.",
            dash.steps((0, "green"), (1, "orange")),
            "/alerting/grafana/evv-lower-layer-down/view",
        ),
        "still": dash.panel(
            6,
            "Still a ticket",
            "table",
            [dash.prom_query(STILL_CHILD)],
            desc="No down parent port, so this notification is not held.",
            options={"cellHeight": "sm", "showHeader": True, "footer": {"show": False}},
            field={"defaults": {"custom": {"align": "auto", "filterable": True}}, "overrides": []},
            transforms=dash.organize(
                ["device_name", "if_interface_name", "parent_port", "if_OperStatus"],
                {"Time": True, "__name__": True, "job": True, "Value": True},
            ),
        ),
    }
    enrich_layout = {
        "kind": "RowsLayout",
        "spec": {
            "rows": [
                dash.row(
                    "Ports",
                    [
                        dash.grid("uplinks", 0, 0, 6, 5),
                        dash.grid("held-n", 6, 0, 6, 5),
                        dash.grid("still-n", 12, 0, 6, 5),
                    ],
                ),
                dash.row("Down physical ports", [dash.grid("tree", 0, 0, 24, 10)]),
                dash.row(
                    "Held and still notifying",
                    [dash.grid("held", 0, 0, 12, 10), dash.grid("still", 12, 0, 12, 10)],
                ),
            ]
        },
    }
    put_dashboard(
        dash,
        "evv-access-enrichment",
        "EVV access enrichment",
        enrich_elements,
        enrich_layout,
        "Port and subinterface inhibit on the Clos. The Metronet subscriber spreadsheet is not loaded here.",
    )


def main() -> None:
    code, org = gcx(
        ["metrics", "query", 'count by (device_name) (kentik_snmp_CPU{device_name="spine1"})', "--since", "30m", "-o", "json"]
    )
    text = json.dumps(org)
    if "spine1" not in text:
        raise SystemExit(f"refusing to write, spine1 SNMP missing: {text[:300]}")
    print("identity ok, spine1 SNMP present")
    for expr in (PARENT, CHILD, BGP, FAR, NODE, HELD_CHILD, HELD_FAR):
        prom_ok(f"count({expr}) OR vector(0)")
    ensure_folder()
    provision_rules()
    inhibit("evv-link-inhibits-lower-layer", "link_parent", "link_child", ["device_name", "parent_port"])
    inhibit("evv-bgp-log-inhibits-far-node", "bgp_state_change", "far_node", ["peer"])
    ensure_receiver()
    route_to_receiver()
    dashboards(load_dash())
    print("done https://networko11ydev.grafana.net/d/evv-alert-inhibition")


if __name__ == "__main__":
    main()
