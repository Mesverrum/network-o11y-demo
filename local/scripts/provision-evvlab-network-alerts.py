#!/usr/bin/env python3
"""Practical EVV-lab network alerts plus two inhibition rules.

Parent link-down suppresses lower-layer-down on the same port.
A BGP backward-transition syslog suppresses far-end peer alerts
(the CEASE log and an SNMP session that is not established) for the same peer IP.

Notifications for demo=evvlab-network go to the Commerce GMA contact point, the
ecommerce IRM integration that ships on the stack. Its routes pick Commerce
Critical / Off-hours / Warning from severity and London business hours. The
template users are example.com mailboxes with no Slack, phone, or Telegram, so
nothing leaves the stack. The ecommerce team_name routes are left alone.

Usage:
  python3 local/scripts/provision-evvlab-network-alerts.py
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
FOLDER_UID = "evvlab-network"
FOLDER_TITLE = "EVV Lab Network"
RULE_GROUP = "EVV Lab / network"
PROM = "afzqa2cuhdwqod"
LOKI = "efzqc7y3kjbb4d"
DEMO = "evvlab-network"
RECEIVER = "Commerce GMA"
PEER_RE = r"Peer (?P<peer>[0-9]+\\.[0-9]+\\.[0-9]+\\.[0-9]+)"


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


def loki_query(expr: str) -> dict[str, Any]:
    return {
        "refId": "A",
        "queryType": "instant",
        "relativeTimeRange": {"from": 900, "to": 0},
        "datasourceUid": LOKI,
        "model": {
            "datasource": {"type": "loki", "uid": LOKI},
            "editorMode": "code",
            "expr": expr,
            "instant": True,
            "intervalMs": 1000,
            "legendFormat": "",
            "maxDataPoints": 43200,
            "queryType": "instant",
            "refId": "A",
        },
    }


def reduce_last() -> dict[str, Any]:
    return {
        "refId": "B",
        "queryType": "",
        "relativeTimeRange": {"from": 0, "to": 0},
        "datasourceUid": "__expr__",
        "model": {
            "datasource": {"type": "__expr__", "uid": "__expr__"},
            "expression": "A",
            "intervalMs": 1000,
            "maxDataPoints": 43200,
            "reducer": "last",
            "refId": "B",
            "settings": {"mode": "dropNN"},
            "type": "reduce",
        },
    }


def threshold_gt0() -> dict[str, Any]:
    return {
        "refId": "C",
        "queryType": "",
        "relativeTimeRange": {"from": 0, "to": 0},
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
            "intervalMs": 1000,
            "maxDataPoints": 43200,
            "refId": "C",
            "type": "threshold",
        },
    }


def rule(uid: str, title: str, query: dict[str, Any], summary: str, labels: dict[str, str], for_: str) -> dict[str, Any]:
    return {
        "uid": uid,
        "title": title,
        "condition": "C",
        "data": [query, reduce_last(), threshold_gt0()],
        "noDataState": "OK",
        # KeepLast: a private-datasource blip must not flip the rule to Error.
        # Error fires DatasourceError, and its resolve lands in the same IRM
        # group and autoresolves the real Link down pile.
        "execErrState": "KeepLast",
        "for": for_,
        "annotations": {"summary": summary},
        "labels": {"demo": DEMO, "category": "network", **labels},
        "isPaused": False,
    }


def rules() -> list[dict[str, Any]]:
    link_parent = (
        'label_replace((kentik_snmp_if_OperStatus{job="ktranslate-polling"} == 2), '
        '"parent_port", "$1", "if_interface_name", "(.+)")'
    )
    link_child = (
        'label_replace((kentik_snmp_if_OperStatus{job="ktranslate-polling"} == 7), '
        '"parent_port", "$1", "if_interface_name", "(.+)[./][0-9]+$")'
    )
    bgp_log = (
        "sum by (device_name, peer) (count_over_time({job=\"syslog\"} "
        "|~ \"bgpBackwardTransNotification\" "
        f'| regexp "{PEER_RE}" [15m]))'
    )
    far_log = (
        "sum by (device_name, peer) (count_over_time({job=\"syslog\"} "
        "|~ \"(?i)(CEASE|CONN_REJECT|receiveNotification)\" "
        f'| regexp "{PEER_RE}" [15m]))'
    )
    far_snmp = (
        'label_replace((kentik_snmp_bgpPeerState{job="ktranslate-polling"} != 6), '
        '"peer", "$1", "bgpPeerRemoteAddr", "(.+)")'
    )
    node = 'kentik_snmp_PollingHealth{job="ktranslate-polling"} != 1'
    return [
        rule(
            "evv-link-down",
            "Link down",
            prom_query(link_parent),
            "Port {{ $labels.if_interface_name }} on {{ $labels.device_name }} is down, so traffic cannot pass that cable ({{ $labels.if_Alias }}).",
            {"role": "link_parent", "severity": "critical", "domain": "interfaces"},
            "1m",
        ),
        rule(
            "evv-lower-layer-down",
            "Lower-layer interface down",
            prom_query(link_child),
            "Interface {{ $labels.if_interface_name }} on {{ $labels.device_name }} is down because the physical port under it, {{ $labels.parent_port }}, is already down. This is usually a VLAN or subinterface, not a second cable failure.",
            {"role": "link_child", "severity": "warning", "domain": "interfaces"},
            "1m",
        ),
        rule(
            "evv-bgp-state-change",
            "BGP peer state change",
            loki_query(bgp_log),
            "Router {{ $labels.device_name }} logged that the neighbor session to {{ $labels.peer }} is in a bad state. That neighbor is who this router exchanges routes with.",
            {"role": "bgp_state_change", "severity": "warning", "domain": "routing"},
            "1m",
        ),
        rule(
            "evv-far-end-peer-down",
            "Far-end peer rejected session",
            loki_query(far_log),
            "Neighbor {{ $labels.peer }} rejected the session. {{ $labels.device_name }} logged it. This is the same incident as BGP peer state change for that neighbor, so this notification is suppressed while that alert is firing.",
            {"role": "far_node", "severity": "warning", "domain": "routing"},
            "1m",
        ),
        rule(
            "evv-snmp-peer-down",
            "Far-end BGP peer not established",
            prom_query(far_snmp),
            "The SNMP poll on {{ $labels.device_name }} says the neighbor session to {{ $labels.peer }} is not up. Same neighbor problem as the syslog alert, so this notification is suppressed while BGP peer state change is firing for that neighbor.",
            {"role": "far_node", "severity": "warning", "domain": "routing"},
            "1m",
        ),
        rule(
            "evv-device-unreachable",
            "SNMP device unreachable",
            prom_query(node),
            "The collector could not get SNMP stats from {{ $labels.device_name }} ({{ $labels.src_addr }}). The router is not answering. This is not a customer modem, and it is not the same problem as a neighbor session.",
            {"role": "node", "severity": "critical", "domain": "collection"},
            "5m",
        ),
    ]


def ensure_folder(env: dict[str, str]) -> None:
    code, existing = api(env, "GET", f"/api/folders/{FOLDER_UID}")
    if code == 200:
        print(f"folder exists {FOLDER_UID}")
        return
    code, out = api(env, "POST", "/api/folders", {"uid": FOLDER_UID, "title": FOLDER_TITLE})
    if code not in (200, 201):
        raise RuntimeError(f"create folder -> {code}: {out}")
    print(f"created folder {FOLDER_UID}")


def provision_rules(env: dict[str, str]) -> None:
    body = {"title": RULE_GROUP, "interval": 60, "rules": rules()}
    path = (
        f"/api/v1/provisioning/folder/{FOLDER_UID}/rule-groups/"
        + urllib.parse.quote(RULE_GROUP, safe="")
    )
    code, out = api(env, "PUT", path, body)
    if not (200 <= code < 300):
        raise RuntimeError(f"PUT rules -> {code}: {out}")
    print(f"provisioned {len(body['rules'])} rules in {FOLDER_UID}")


def inhibit(env: dict[str, str], name: str, source_role: str, target_role: str, equal: list[str]) -> None:
    base = f"/apis/notifications.alerting.grafana.app/v1beta1/namespaces/{NS}/inhibitionrules"
    spec = {
        "source_matchers": [{"label": "role", "type": "=", "value": source_role}],
        "target_matchers": [{"label": "role", "type": "=", "value": target_role}],
        "equal": equal,
    }
    body = {
        "apiVersion": "notifications.alerting.grafana.app/v1beta1",
        "kind": "InhibitionRule",
        "metadata": {"name": name, "namespace": NS},
        "spec": spec,
    }
    code, existing = api(env, "GET", f"{base}/{name}")
    if code == 200 and isinstance(existing, dict):
        body["metadata"] = existing.get("metadata") or body["metadata"]
        code2, out = api(env, "PUT", f"{base}/{name}", body)
        action = "updated"
    else:
        code2, out = api(env, "POST", base, body)
        action = "created"
    if code2 not in (200, 201):
        raise RuntimeError(f"inhibit {name} -> {code2}: {out}")
    print(f"{action} inhibition {name} equal={equal}")


def route_to_irm(env: dict[str, str]) -> None:
    code, points = api(env, "GET", "/api/v1/provisioning/contact-points")
    if code != 200 or not any(p.get("name") == RECEIVER for p in points or []):
        raise RuntimeError(f"contact point {RECEIVER!r} not on this stack")
    code, policy = api(env, "GET", "/api/v1/provisioning/policies")
    if code != 200 or not isinstance(policy, dict):
        raise RuntimeError(f"GET policies -> {code}: {policy}")
    routes = list(policy.get("routes") or [])
    routes = [
        route
        for route in routes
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
    code, out = api(env, "PUT", "/api/v1/provisioning/policies", policy)
    if not (200 <= code < 300):
        raise RuntimeError(f"PUT policies -> {code}: {out}")
    print(f"routed demo={DEMO} to {RECEIVER}, grouped by alertname and device_name")


def main() -> None:
    env = load_env()
    ensure_folder(env)
    provision_rules(env)
    inhibit(
        env,
        "evv-link-inhibits-lower-layer",
        "link_parent",
        "link_child",
        ["device_name", "parent_port"],
    )
    inhibit(
        env,
        "evv-bgp-log-inhibits-far-node",
        "bgp_state_change",
        "far_node",
        ["peer"],
    )
    route_to_irm(env)


if __name__ == "__main__":
    main()
