#!/usr/bin/env python3
"""Build + import the "NetBox + Ansible — change management (NCM)" dashboard.

One board that puts the three "big tent" pieces on one time axis:
  * NetBox (IPAM/DCIM source of truth) — live via Infinity datasource uid=netbox-api
  * Ansible runs from runner.py — Loki service_name="ansible-runner" + ansible_* gauges
  * Device health from the lab collector — ktranslate kentik_snmp_* (and the same story on Alloy)
plus trigger links to the token-gated webhook so an SE can push a change live.

Usage:
  python3 local/scripts/build-netbox-ansible-dashboard.py                 # write JSON only
  python3 local/scripts/build-netbox-ansible-dashboard.py --import        # GRAFANA_URL (marcnetterfield1)
  python3 local/scripts/build-netbox-ansible-dashboard.py --import --stack2   # GRAFANA_URL_2 (networko11ydev)
  python3 local/scripts/build-netbox-ansible-dashboard.py --import --all  # both

--import also upserts the two Infinity datasources (netbox-api, lab-fault-webhook) on the target
stack from local/.env (NETBOX_TOKEN, LAB_FAULT_TOKEN, LAB_FAULT_HTTP_URL/LAB_FAULT_WEBHOOK_URL) and
the alert group "Network Lab / ncm" (config drift, unremediated change).

Classic JSON (new board, GridLayout) → POST /api/dashboards/db is the right path here.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / ".dash-payloads" / "netbox-ansible"
DASH_UID = "lab-netbox-ansible-ncm"
DASH_TITLE = "NetBox + Ansible — change management (NCM, third-party tools)"
DASH_DESCRIPTION = (
    "NetBox and Ansible are open-source tools from other projects, not Grafana products. "
    "This board shows how Grafana Cloud reads from them and sits next to them, "
    "so a SolarWinds NCM / IPAM question has a big-tent answer. Grafana does not implement, host, or sell either tool."
)
FOLDER_UID = "network-lab"
FOLDER_TITLE = "Network Lab"
RULE_GROUP = "Network Lab / ncm"
NB_HOST = "network-o11y-netbox-ui-383fcaf9622d867c.elb.us-east-1.amazonaws.com"
NB_URL = f"http://{NB_HOST}:8000"
NB_DS = {"type": "yesoreyeram-infinity-datasource", "uid": "netbox-api"}
HOOK_DS = {"type": "yesoreyeram-infinity-datasource", "uid": "lab-fault-webhook"}
PROM = {"type": "prometheus", "uid": "${datasource}"}
LOKI = {"type": "loki", "uid": "${loki}"}
FAULT_PORT = 8788
CATALOG = ROOT / "ansible" / "vars" / "bad-changes.json"


# ----------------------------------------------------------------------------- env + API
def load_env() -> dict[str, str]:
    env: dict[str, str] = {}
    path = ROOT / ".env"
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if not s or s.startswith("#") or "=" not in s:
                continue
            k, _, v = s.partition("=")
            env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def api(base: str, token: str, method: str, path: str, body: Any | None = None) -> tuple[int, Any]:
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(
        base.rstrip("/") + path,
        data=data,
        method=method,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            raw = resp.read().decode()
            return resp.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        raw = e.read().decode(errors="replace")
        try:
            return e.code, json.loads(raw)
        except json.JSONDecodeError:
            return e.code, {"raw": raw[:1500]}


def ensure_folder(base: str, token: str) -> None:
    code, _ = api(base, token, "GET", f"/api/folders/{FOLDER_UID}")
    if code == 200:
        return
    code, out = api(base, token, "POST", "/api/folders", {"uid": FOLDER_UID, "title": FOLDER_TITLE})
    if code not in (200, 201, 409, 412):
        raise RuntimeError(f"folder create {code}: {out}")


def upsert_datasource(base: str, token: str, payload: dict[str, Any]) -> None:
    uid = payload["uid"]
    code, existing = api(base, token, "GET", f"/api/datasources/uid/{uid}")
    if code == 200 and isinstance(existing, dict):
        payload["id"] = existing["id"]
        code2, out = api(base, token, "PUT", f"/api/datasources/{existing['id']}", payload)
        action = "updated"
    else:
        code2, out = api(base, token, "POST", "/api/datasources", payload)
        action = "created"
    if code2 not in (200, 201):
        raise RuntimeError(f"datasource {uid} {action} failed {code2}: {out}")
    print(f"  {action} datasource {uid}")


def upsert_datasources(base: str, token: str, env: dict[str, str], http_url: str, https_url: str) -> None:
    nb_tok = env.get("NETBOX_TOKEN", "")
    if nb_tok:
        upsert_datasource(
            base,
            token,
            {
                "uid": "netbox-api",
                "name": "NetBox API (Infinity)",
                "type": "yesoreyeram-infinity-datasource",
                "access": "proxy",
                "url": NB_URL,
                "basicAuth": False,
                "jsonData": {
                    "auth_method": "bearerToken",
                    "allowedHosts": [NB_HOST, f"{NB_HOST}:8000", NB_URL],
                    "oauthPassThru": False,
                    "allowDangerousHTTPMethods": False,
                },
                "secureJsonData": {"bearerToken": nb_tok},
            },
        )
    else:
        print("  NETBOX_TOKEN missing — netbox-api datasource not touched")
    hook_tok = env.get("LAB_FAULT_TOKEN", "")
    if hook_tok:
        host = urllib.parse.urlparse(http_url).hostname or NB_HOST
        https_host = urllib.parse.urlparse(https_url).hostname or ""
        upsert_datasource(
            base,
            token,
            {
                "uid": "lab-fault-webhook",
                "name": "Lab circuit fault webhook",
                "type": "yesoreyeram-infinity-datasource",
                "access": "proxy",
                "url": http_url.rstrip("/"),
                "basicAuth": False,
                "jsonData": {
                    "auth_method": "bearerToken",
                    "allowedHosts": [host, f"{host}:{FAULT_PORT}", http_url.rstrip("/"), https_host, https_url.rstrip("/")],
                    "oauthPassThru": False,
                    "allowDangerousHTTPMethods": True,
                },
                "secureJsonData": {"bearerToken": hook_tok},
            },
        )
    else:
        print("  LAB_FAULT_TOKEN missing — lab-fault-webhook datasource not touched (trigger links disabled)")


# ----------------------------------------------------------------------------- panel helpers
def grid(x: int, y: int, w: int, h: int) -> dict[str, int]:
    return {"x": x, "y": y, "w": w, "h": h}


def row(pid: int, title: str, y: int) -> dict[str, Any]:
    return {"id": pid, "type": "row", "title": title, "gridPos": grid(0, y, 24, 1), "collapsed": False, "panels": []}


def text(pid: int, title: str, content: str, pos: dict[str, int], mode: str = "markdown", description: str = "") -> dict[str, Any]:
    p: dict[str, Any] = {"id": pid, "type": "text", "title": title, "gridPos": pos, "options": {"mode": mode, "content": content}}
    if description:
        p["description"] = description
    return p


def nb_count_target(api_path: str) -> dict[str, Any]:
    return {
        "refId": "A",
        "datasource": NB_DS,
        "type": "json",
        "source": "url",
        "url": f"{NB_URL}{api_path}",
        "url_options": {"method": "GET", "data": ""},
        "parser": "backend",
        "format": "table",
        "root_selector": "",
        "json_options": {"root_is_not_array": True, "columnar": False},
        "columns": [{"selector": "count", "text": "count", "type": "number"}],
        "filters": [],
    }


def nb_stat(pid: int, title: str, api_path: str, pos: dict[str, int], description: str = "") -> dict[str, Any]:
    p: dict[str, Any] = {
        "id": pid,
        "type": "stat",
        "title": title,
        "gridPos": pos,
        "datasource": NB_DS,
        "targets": [nb_count_target(api_path)],
        "options": {"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False}, "colorMode": "none", "graphMode": "none"},
        "fieldConfig": {"defaults": {"color": {"mode": "fixed", "fixedColor": "text"}}, "overrides": []},
    }
    if description:
        p["description"] = description
    return p


def nb_table(pid: int, title: str, api_path: str, root: str, columns: list[tuple[str, str, str]], pos: dict[str, int], description: str = "", overrides: list | None = None) -> dict[str, Any]:
    return {
        "id": pid,
        "type": "table",
        "title": title,
        "description": description,
        "gridPos": pos,
        "datasource": NB_DS,
        "targets": [
            {
                "refId": "A",
                "datasource": NB_DS,
                "type": "json",
                "source": "url",
                "url": f"{NB_URL}{api_path}",
                "url_options": {"method": "GET", "data": ""},
                "parser": "backend",
                "format": "table",
                "root_selector": root,
                "columns": [{"selector": s, "text": t, "type": ty} for s, t, ty in columns],
                "filters": [],
            }
        ],
        "options": {"showHeader": True, "cellHeight": "sm", "footer": {"show": False}},
        "fieldConfig": {"defaults": {"custom": {"filterable": True}}, "overrides": overrides or []},
    }


def prom_stat(pid: int, title: str, expr: str, pos: dict[str, int], *, unit: str = "", description: str = "", thresholds: list[dict] | None = None, mappings: list[dict] | None = None, color_mode: str = "value") -> dict[str, Any]:
    defaults: dict[str, Any] = {"color": {"mode": "thresholds"}}
    if unit:
        defaults["unit"] = unit
    if thresholds:
        defaults["thresholds"] = {"mode": "absolute", "steps": thresholds}
    else:
        defaults["thresholds"] = {"mode": "absolute", "steps": [{"color": "text", "value": None}]}
    if mappings:
        defaults["mappings"] = mappings
    return {
        "id": pid,
        "type": "stat",
        "title": title,
        "description": description,
        "gridPos": pos,
        "datasource": PROM,
        "targets": [{"refId": "A", "datasource": PROM, "expr": expr, "instant": True, "range": False, "editorMode": "code"}],
        "options": {"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False}, "colorMode": color_mode, "graphMode": "none", "textMode": "value"},
        "fieldConfig": {"defaults": defaults, "overrides": []},
    }


def prom_ts(pid: int, title: str, targets: list[tuple[str, str]], pos: dict[str, int], *, description: str = "", unit: str = "", mappings: list[dict] | None = None, max_v: float | None = None, min_v: float | None = None, step: bool = True) -> dict[str, Any]:
    defaults: dict[str, Any] = {
        "custom": {"drawStyle": "line", "lineInterpolation": "stepAfter" if step else "linear", "lineWidth": 2, "fillOpacity": 12, "showPoints": "never", "spanNulls": True},
        "color": {"mode": "palette-classic"},
    }
    if unit:
        defaults["unit"] = unit
    if mappings:
        defaults["mappings"] = mappings
    if max_v is not None:
        defaults["max"] = max_v
    if min_v is not None:
        defaults["min"] = min_v
    return {
        "id": pid,
        "type": "timeseries",
        "title": title,
        "description": description,
        "gridPos": pos,
        "datasource": PROM,
        "targets": [
            {"refId": chr(65 + i), "datasource": PROM, "expr": expr, "legendFormat": legend, "instant": False, "range": True, "editorMode": "code"}
            for i, (expr, legend) in enumerate(targets)
        ],
        "options": {"legend": {"displayMode": "list", "placement": "bottom", "showLegend": True}, "tooltip": {"mode": "multi", "sort": "none"}},
        "fieldConfig": {"defaults": defaults, "overrides": []},
    }


def loki_logs(pid: int, title: str, expr: str, pos: dict[str, int], description: str = "") -> dict[str, Any]:
    return {
        "id": pid,
        "type": "logs",
        "title": title,
        "description": description,
        "gridPos": pos,
        "datasource": LOKI,
        "targets": [{"refId": "A", "datasource": LOKI, "expr": expr, "queryType": "range", "editorMode": "code"}],
        "options": {"showTime": True, "showLabels": False, "showCommonLabels": False, "wrapLogMessage": True, "prettifyLogMessage": False, "enableLogDetails": True, "dedupStrategy": "none", "sortOrder": "Descending"},
    }


def loki_ts(pid: int, title: str, expr: str, legend: str, pos: dict[str, int], description: str = "") -> dict[str, Any]:
    return {
        "id": pid,
        "type": "timeseries",
        "title": title,
        "description": description,
        "gridPos": pos,
        "datasource": LOKI,
        "targets": [{"refId": "A", "datasource": LOKI, "expr": expr, "legendFormat": legend, "queryType": "range", "editorMode": "code"}],
        "options": {"legend": {"displayMode": "list", "placement": "bottom", "showLegend": True}, "tooltip": {"mode": "multi", "sort": "none"}},
        "fieldConfig": {"defaults": {"custom": {"drawStyle": "bars", "fillOpacity": 60, "lineWidth": 1}, "color": {"mode": "palette-classic"}}, "overrides": []},
    }


def hook_table(pid: int, title: str, pos: dict[str, int]) -> dict[str, Any]:
    return {
        "id": pid,
        "type": "table",
        "title": title,
        "description": "GET /v1/ansible/status on the lab webhook (Infinity via Grafana Cloud proxy). Local state on the lab host — same data the loop uses.",
        "gridPos": pos,
        "datasource": HOOK_DS,
        "targets": [
            {
                "refId": "A",
                "datasource": HOOK_DS,
                "type": "json",
                "source": "url",
                "url": "/v1/ansible/status",
                "url_options": {"method": "GET", "data": ""},
                "format": "table",
                "parser": "backend",
                "root_selector": "last_runs",
                "columns": [
                    {"selector": "ts", "text": "time", "type": "string"},
                    {"selector": "change_id", "text": "change_id", "type": "string"},
                    {"selector": "kind", "text": "kind", "type": "string"},
                    {"selector": "variant", "text": "variant", "type": "string"},
                    {"selector": "result", "text": "result", "type": "string"},
                    {"selector": "hosts_changed", "text": "changed", "type": "number"},
                    {"selector": "hosts_failed", "text": "failed", "type": "number"},
                    {"selector": "headline", "text": "headline", "type": "string"},
                ],
            }
        ],
        "options": {"showHeader": True, "cellHeight": "sm"},
        "fieldConfig": {
            "defaults": {"custom": {"filterable": True}},
            "overrides": [
                {
                    "matcher": {"id": "byName", "options": "result"},
                    "properties": [
                        {"id": "mappings", "options": [{"type": "value", "options": {"ok": {"color": "green", "index": 0}, "changed": {"color": "blue", "index": 1}, "failed": {"color": "red", "index": 2}, "error": {"color": "red", "index": 3}}}]},
                        {"id": "custom.cellOptions", "options": {"type": "color-text"}},
                    ],
                },
                {
                    "matcher": {"id": "byName", "options": "kind"},
                    "properties": [
                        {"id": "mappings", "options": [{"type": "value", "options": {"bad": {"color": "orange", "index": 0}, "remediate": {"color": "green", "index": 1}, "manual": {"color": "purple", "index": 2}, "restore": {"color": "blue", "index": 3}, "benign": {"color": "text", "index": 4}, "check": {"color": "text", "index": 5}}}]},
                        {"id": "custom.cellOptions", "options": {"type": "color-text"}},
                    ],
                },
            ],
        },
    }


# ----------------------------------------------------------------------------- content
STORY_MD = """> **Not Grafana products.** [NetBox](https://netboxlabs.com/docs/netbox/) (NetBox Labs, open source) and [Ansible](https://www.ansible.com/) (Red Hat, open source) are tools customers already run or can adopt on their own. Grafana does not implement, host, or sell them. Everything on this board is Grafana *reading from* and *sitting next to* those tools — the integration is the product, the tools are theirs.

**What they are replacing:** SolarWinds NCM (config backup / change / compliance) and IPAM. **What we say:** Grafana is not an NCM or an IPAM, and will not be. This board shows the *big tent* answer that lines up with how their app and server teams already do IaC:

| Job | Tool (who owns it) | Where you see it in Grafana |
|---|---|---|
| Inventory, sites, racks, IPAM, cables | **NetBox** — third-party, source of truth | Live tables below via the **Infinity** datasource (plain REST); every device name on the ktranslate boards resolves here |
| Config intent + change | **git + Ansible** — third-party (`local/ansible/` is lab example code) — NetBox dynamic inventory, `nokia.srlinux` over JSON-RPC | Every run lands in **Loki** (`service_name="ansible-runner"`) with the device-rendered diff, and as a **NetBox journal entry** on the device |
| Did the change break something? | the devices themselves (SNMP, traps, syslog) | **Device Summary / Details** — same time axis; the orange **annotations** on this board are the Ansible runs |

**Two different ways config leaves intent.** Do not tell them as one story.

| | **Bad Ansible change** | **CLI edit (drift)** |
|---|---|---|
| Who did it | An Ansible playbook committed the wrong change | Someone typed on the box. No playbook ran |
| What you see | A port goes down, or a BGP session drops, **and** drift flags the device | Drift flags the device. The port **stays up** — only the description moved |
| Gauge | **Bad change outstanding** | **CLI edit outstanding** |
| Fix | Golden config, kind remediate | Golden config, kind restore (same playbook, different reason) |

**How the demo runs by itself** (lab automation, not a Grafana feature): every 15 min Ansible re-applies NetBox + git intent. A clean run changes nothing — there is no banner stamp. Every 5 min a drift check compares the devices with that intent. About once an hour a **change ticket goes badly** (wrong port shut on `leaf-br2`, or a wrong eBGP peer-as on `leaf-br1`) and is remediated about 7 minutes later. On a different cadence, a **CLI edit** rewrites the `leaf2` uplink description and is restored about 8 minutes later. The two never run at the same time. Use the links on the right to do either live instead of waiting.

**Talk track:** "SolarWinds NCM would show you the config diff. Here the diff, the trap, the port going down, the drift flag and the NetBox journal entry are one search away from the app team, in the tool they already use. NetBox and Ansible are yours — open-source tools you run — and Grafana is the one place that shows what they did to the network. None of this is a product we have to implement for you."
"""


def trigger_html(https_base: str, token: str, catalog: dict[str, Any]) -> str:
    def url(action: str, **params: str) -> str:
        # page=1 → a one-line confirmation in a new tab. No redirect: redirect=1 sent people
        # to the WAN circuit board (LAB_FAULT_DASH_URL), which is a different demo.
        q = {"token": token, "page": "1", **{k: v for k, v in params.items() if v}}
        return f"{https_base}/v1/ansible/{action}?{urllib.parse.urlencode(q)}"

    def link(label: str, href: str) -> str:
        return f'<a href="{href}" target="_blank" rel="noopener">{label}</a>'

    rows = [
        "<p><b>Click starts an Ansible playbook on the lab host.</b> Ansible is a third-party tool; Grafana is only showing the result. A short confirmation opens in a new tab. This board stays here — the Ansible row below is the record of the run.</p>",
        f'<p>▶ {link("Golden config (benign)", url("benign"))} — re-apply NetBox + git intent. No-op when the device already matches.</p>',
        f'<p>▶ {link("Drift check", url("drift"))} — check mode only. This is how either story gets caught.</p>',
    ]
    for vid, spec in (catalog.get("changes") or {}).items():
        rows.append(
            f'<p>⚠ {link("Bad change: " + str(spec.get("title")), url("bad", variant=vid, duration="900"))}'
            f"<br/><small>{spec.get('story', '')} Auto-remediates in 15 min.</small></p>"
        )
    rows.append(f'<p>✎ {link("CLI edit: rewrite the leaf2 uplink description", url("manual", duration="480"))}'
                "<br/><small>Not an Ansible run. sr_cli on the box. The port stays up. Drift-check flags leaf2. Auto-restores in 8 min.</small></p>")
    rows.append(f'<p>✔ {link("Remediate the Ansible change", url("remediate"))} — golden config, kind=remediate</p>')
    rows.append(f'<p>✔ {link("Restore the CLI edit", url("restore"))} — golden config, kind=restore. Same playbook, other story.</p>')
    return "\n".join(rows)


def build_dashboard(env: dict[str, str], https_base: str, token: str, catalog: dict[str, Any]) -> dict[str, Any]:
    gurl = (env.get("GRAFANA_URL") or "").rstrip("/")
    device_link = {"title": "Device Details", "url": "/d/ktranslate-device-details?var-instance=${__data.fields.device_name}&${__url_time_range}"}
    bad_targets = sorted({spec.get("target") for spec in (catalog.get("changes") or {}).values() if spec.get("target")})
    bad_re = "|".join(bad_targets) or "leaf-br1|leaf-br2"

    if token and https_base:
        html = trigger_html(https_base, token, catalog)
    else:
        html = "<p>Webhook not configured on this stack (LAB_FAULT_TOKEN / LAB_FAULT_WEBHOOK_URL). Run on the lab host: <code>make -C local ansible-bad</code> / <code>ansible-remediate</code>.</p>"

    y = 0
    panels: list[dict[str, Any]] = [
        row(100, "Why this exists — third-party NetBox + git + Ansible next to the network telemetry (none of them are Grafana products)", y),
        text(1, "Big tent: NetBox and Ansible are not Grafana products — this is how Grafana works next to them", STORY_MD, grid(0, y + 1, 16, 11), description=DASH_DESCRIPTION),
        text(2, "Run a change now (lab Ansible, not a Grafana feature)", html, grid(16, y + 1, 8, 11), mode="html", description="Token-gated GET to the lab webhook (HTTPS), which runs an Ansible playbook on the lab host. Ansible is a third-party tool; Grafana only shows the result. Opens a confirmation tab and does not leave this board. Bad changes auto-remediate after 15 min; the background loop does the same every ~hour with a 7 min window."),
    ]
    y += 12
    panels += [
        row(101, "NetBox (third-party, open source) — source of truth, read live over its REST API via Infinity", y),
        nb_stat(10, "Devices", "/api/dcim/devices/?limit=1", grid(0, y + 1, 4, 4), "dcim/devices"),
        nb_stat(11, "Interfaces", "/api/dcim/interfaces/?limit=1", grid(4, y + 1, 4, 4), "dcim/interfaces"),
        nb_stat(12, "Cables", "/api/dcim/cables/?limit=1", grid(8, y + 1, 4, 4), "dcim/cables"),
        nb_stat(13, "Prefixes", "/api/ipam/prefixes/?limit=1", grid(12, y + 1, 4, 4), "ipam/prefixes"),
        nb_stat(14, "IP addresses", "/api/ipam/ip-addresses/?limit=1", grid(16, y + 1, 4, 4), "ipam/ip-addresses"),
        nb_stat(15, "Journal entries", "/api/extras/journal-entries/?limit=1", grid(20, y + 1, 4, 4), "extras/journal-entries — Ansible writes one per changed device"),
        nb_table(
            16,
            "Devices (NetBox) — click a name for Device Details",
            "/api/dcim/devices/?limit=100&ordering=site",
            "results",
            [
                ("name", "device_name", "string"),
                ("site.name", "site", "string"),
                ("role.name", "role", "string"),
                ("platform.name", "platform", "string"),
                ("primary_ip4.address", "primary_ip4 (ansible_host)", "string"),
                ("status.value", "status", "string"),
            ],
            grid(0, y + 5, 11, 10),
            "Same list the Ansible NetBox inventory plugin builds — primary_ip4 is what Ansible connects to.",
            overrides=[{"matcher": {"id": "byName", "options": "device_name"}, "properties": [{"id": "links", "value": [device_link]}]}],
        ),
        nb_table(
            17,
            "Device journal (NetBox) — change record written by Ansible",
            "/api/extras/journal-entries/?limit=40&ordering=-created",
            "results",
            [
                ("created", "created", "timestamp"),
                ("kind.value", "kind", "string"),
                ("assigned_object.name", "device_name", "string"),
                ("comments", "comments", "string"),
            ],
            grid(11, y + 5, 13, 10),
            "warning = change ticket applied · danger = drift / failure · success = golden/remediate. This is the audit trail an NCM would keep — in the source of truth, not in a monitoring tool.",
            overrides=[
                {"matcher": {"id": "byName", "options": "kind"}, "properties": [
                    {"id": "mappings", "options": [{"type": "value", "options": {"warning": {"color": "orange", "index": 0}, "danger": {"color": "red", "index": 1}, "success": {"color": "green", "index": 2}, "info": {"color": "text", "index": 3}}}]},
                    {"id": "custom.cellOptions", "options": {"type": "color-text"}},
                    {"id": "custom.width", "value": 90},
                ]},
                {"matcher": {"id": "byName", "options": "created"}, "properties": [{"id": "custom.width", "value": 170}]},
                {"matcher": {"id": "byName", "options": "device_name"}, "properties": [{"id": "custom.width", "value": 110}, {"id": "links", "value": [device_link]}]},
            ],
        ),
    ]
    y += 16
    drift_expr = 'sum(max by (device_name) (last_over_time(ansible_drift_detected[20m]))) OR vector(0)'
    active_expr = 'sum(last_over_time(ansible_change_active[10m])) OR vector(0)'
    manual_expr = 'sum(last_over_time(ansible_manual_edit_active[15m])) OR vector(0)'
    yes_no = [{"type": "range", "options": {"from": None, "to": 0.5, "result": {"text": "none", "index": 0}}}, {"type": "range", "options": {"from": 0.5, "to": None, "result": {"text": "YES", "index": 1}}}]
    panels += [
        row(102, "Ansible (third-party, open source) — runs, drift, outstanding change, shipped to Grafana as OTLP (service_name=\"ansible-runner\")", y),
        prom_stat(20, "Last golden-config run", 'max(ansible_playbook_last_run_timestamp_seconds{playbook="playbooks/golden-config.yml"}) * 1000', grid(0, y + 1, 3, 4), unit="dateTimeFromNow", description="ansible_playbook_last_run_timestamp_seconds — pushed by runner.py over OTLP. A clean run changes nothing.", color_mode="none"),
        prom_stat(21, "Last drift check", 'max(ansible_playbook_last_run_timestamp_seconds{playbook="playbooks/drift-check.yml"}) * 1000', grid(3, y + 1, 3, 4), unit="dateTimeFromNow", color_mode="none"),
        prom_stat(22, "Devices drifted from intent", drift_expr, grid(6, y + 1, 3, 4), description="ansible_drift_detected{device_name}. Shared signal. Look at the two gauges to the right to see which story it is.", thresholds=[{"color": "green", "value": None}, {"color": "red", "value": 1}]),
        prom_stat(23, "Bad Ansible change outstanding", active_expr, grid(9, y + 1, 4, 4), description="ansible_change_active — 1 while a bad-change playbook has not been remediated. A port or BGP session is down.", thresholds=[{"color": "green", "value": None}, {"color": "orange", "value": 1}], mappings=yes_no),
        prom_stat(36, "CLI edit outstanding", manual_expr, grid(13, y + 1, 4, 4), description="ansible_manual_edit_active — 1 while a sr_cli description edit has not been restored. Not an Ansible run. The port stays up.", thresholds=[{"color": "green", "value": None}, {"color": "purple", "value": 1}], mappings=yes_no),
        prom_stat(24, "Devices changed, last golden run", 'max(ansible_playbook_last_run_hosts{playbook="playbooks/golden-config.yml",state="changed"}) OR vector(0)', grid(17, y + 1, 3, 4), description="0 means the devices already matched NetBox + git. That is the healthy golden run.", color_mode="none"),
        prom_stat(25, "Devices failed, last run", 'max(ansible_playbook_last_run_hosts{state="failed"}) OR vector(0)', grid(20, y + 1, 4, 4), thresholds=[{"color": "green", "value": None}, {"color": "red", "value": 1}]),
        loki_logs(26, "Run history — one line per ansible-playbook run", '{service_name="ansible-runner"} | event="run_finished"', grid(0, y + 5, 12, 10), "Loki. Expand a line: change_id, kind, playbook, variant, result, targets, ticket_title."),
        loki_logs(27, "What changed — device-rendered diffs, drift hits, failures", '{service_name="ansible-runner"} | event=~"task_changed|drift_detected|host_failed"', grid(12, y + 5, 12, 10), "SR Linux computes the diff (`diff` RPC) — this is the config change record, per device, per task."),
        loki_ts(28, "Runs by kind", 'sum by (kind) (count_over_time({service_name="ansible-runner"} | event="run_finished" [$__auto]))', "{{kind}}", grid(0, y + 15, 12, 7)),
        hook_table(29, "Runner state on the lab host (webhook)", grid(12, y + 15, 12, 7)),
    ]
    y += 23
    panels += [
        row(103, "Change ↔ health on one time axis — this part is Grafana (orange = bad Ansible change, purple = CLI edit)", y),
        prom_ts(
            30,
            "Branch access ports — oper status (1 up · 2 down)",
            [(f'max by (device_name, if_interface_name) (kentik_snmp_if_OperStatus{{device_name=~"{bad_re}", if_interface_name="ethernet-1/1"}})', "{{device_name}} {{if_interface_name}}")],
            grid(0, y + 1, 12, 9),
            description="ktranslate SNMP. The iface_typo ticket admin-disables leaf-br2 ethernet-1/1 — this line goes to 2 one poll later, together with a linkDown trap and syslog on the Events tab.",
            mappings=[{"type": "value", "options": {"1": {"text": "up", "color": "green", "index": 0}, "2": {"text": "down", "color": "red", "index": 1}}}],
            min_v=0,
            max_v=3,
        ),
        prom_ts(
            31,
            "Branch WAN eBGP — session state (6 = established)",
            [(f'min by (device_name) (kentik_snmp_tBgpPeerNgConnState{{device_name=~"{bad_re}"}})', "{{device_name}}")],
            grid(12, y + 1, 12, 9),
            description="ktranslate SNMP (TIMETRA BGP MIB). The bgp_peer_as ticket sets peer-as 202 on leaf-br1 while spine1 is still AS 201 — the session leaves 6. No port went down: this is a config fault, which is why NCM-style change correlation matters.",
            mappings=[{"type": "value", "options": {"6": {"text": "established", "color": "green", "index": 0}}}],
            min_v=0,
            max_v=7,
        ),
        prom_ts(
            32,
            "Drift per device (1 = drifted from NetBox + git intent)",
            [("max by (device_name) (ansible_drift_detected)", "{{device_name}}")],
            grid(0, y + 10, 12, 7),
            min_v=0,
            max_v=1.2,
        ),
        loki_logs(
            33,
            "Device syslog from the branch leaves (ktranslate) — commits, link, BGP",
            f'{{service_name=~"ktranslate.*"}} |= "\\"tags.container_service\\":\\"syslog\\"" | json | device_name=~"{bad_re}"',
            grid(12, y + 10, 12, 7),
            "The device's own view: `commit` lines when Ansible pushes, `linkDown`/BGP state lines when the bad change bites.",
        ),
    ]

    annotations = {
        "list": [
            {"builtIn": 1, "datasource": {"type": "grafana", "uid": "-- Grafana --"}, "enable": True, "hide": True, "iconColor": "rgba(0, 211, 255, 1)", "name": "Annotations & Alerts", "type": "dashboard"},
            {
                "datasource": LOKI,
                "enable": True,
                "iconColor": "orange",
                "name": "Bad Ansible change (ticket / remediate)",
                "expr": '{service_name="ansible-runner"} | event="run_finished" | kind=~"bad|remediate"',
                "target": {"expr": '{service_name="ansible-runner"} | event="run_finished" | kind=~"bad|remediate"', "refId": "Anno", "queryType": "range", "maxLines": 200},
                "tagKeys": "kind,change_id,variant",
                "titleFormat": "",
                "textFormat": "",
            },
            {
                "datasource": LOKI,
                "enable": True,
                "iconColor": "purple",
                "name": "CLI edit (not Ansible) / restore",
                "expr": '{service_name="ansible-runner"} | event="run_finished" | kind=~"manual|restore"',
                "target": {"expr": '{service_name="ansible-runner"} | event="run_finished" | kind=~"manual|restore"', "refId": "AnnoCli", "queryType": "range", "maxLines": 200},
                "tagKeys": "kind,change_id,variant",
                "titleFormat": "",
                "textFormat": "",
            },
            {
                "datasource": LOKI,
                "enable": False,
                "iconColor": "rgba(120, 160, 255, 0.8)",
                "name": "Ansible golden runs (benign)",
                "expr": '{service_name="ansible-runner"} | event="run_finished" | kind="benign"',
                "target": {"expr": '{service_name="ansible-runner"} | event="run_finished" | kind="benign"', "refId": "Anno2", "queryType": "range", "maxLines": 200},
                "tagKeys": "kind,change_id",
                "titleFormat": "",
                "textFormat": "",
            },
        ]
    }
    # Datasources are pinned at import (see pin_datasources). A "type=prometheus" variable
    # also offers grafanacloud-ml-metrics, which rejects these queries with
    # "name queries must be of the format job_name:predicted".
    templating = {"list": []}
    links = [
        {"title": "Network Dashboards", "type": "dashboards", "tags": ["ktranslate"], "asDropdown": True, "includeVars": False, "keepTime": True},
        {"title": "NetBox UI (third-party tool, lab instance)", "type": "link", "url": NB_URL, "targetBlank": True, "icon": "external link"},
        {"title": "WAN circuit fault + inhibit", "type": "link", "url": f"{gurl}/d/lab-circuit-fault", "keepTime": True},
        {"title": "Ansible example playbooks (lab code, not a Grafana product)", "type": "link", "url": "https://github.com/Mesverrum/network-o11y-demo/tree/main/local/ansible", "targetBlank": True, "icon": "doc"},
    ]
    return {
        "uid": DASH_UID,
        "title": DASH_TITLE,
        "description": DASH_DESCRIPTION,
        "tags": ["network-lab", "netbox", "ansible", "ncm", "ktranslate", "third-party"],
        "timezone": "browser",
        "schemaVersion": 42,
        "version": 0,
        "refresh": "1m",
        "time": {"from": "now-3h", "to": "now"},
        "graphTooltip": 1,
        "editable": True,
        "annotations": annotations,
        "templating": templating,
        "links": links,
        "panels": panels,
    }


# ----------------------------------------------------------------------------- alerts
def load_pna():
    spec = importlib.util.spec_from_file_location("provision_network_alerts", ROOT / "scripts" / "provision-network-alerts.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def provision_alerts(base: str, token: str) -> None:
    pna = load_pna()
    defs = [
        {
            "uid": "ncm-config-drift",
            "title": "Config drift from NetBox + git intent",
            "expr": "max by (device_name) (last_over_time(ansible_drift_detected[20m])) > 0",
            "for": "2m",
            "severity": "warning",
            "summary": "{{ $labels.device_name }} no longer matches NetBox + git intent (Ansible drift-check)",
            "description": "drift-check.yml found a diff. If Bad Ansible change outstanding is YES, a playbook committed the wrong config and something is down. If CLI edit outstanding is YES, someone typed on the box and the port is still up. Those are different stories. Either way the fix is golden-config.yml.",
            "labels": {"domain": "config", "demo": "netbox-ansible", "role": "ncm_drift"},
            "per_device": True,
        },
        {
            "uid": "ncm-unremediated-change",
            "title": "Ansible change ticket outstanding",
            "expr": "max by (device_name, variant, change_id) (last_over_time(ansible_change_active[10m])) > 0",
            "for": "10m",
            "severity": "info",
            "summary": "{{ $labels.change_id }} ({{ $labels.variant }}) on {{ $labels.device_name }} has not been remediated",
            "description": "A bad-change ticket is still applied. The demo loop remediates automatically; this fires if someone stopped the loop or extended the window.",
            "labels": {"domain": "config", "demo": "netbox-ansible", "role": "ncm_change"},
            "per_device": True,
        },
    ]
    rules = [pna.build_rule(d, grafana_url=base, source="ansible", dash_uid=DASH_UID, detail_uid="ktranslate-device-details") for d in defs]
    body = {"title": RULE_GROUP, "interval": 60, "rules": rules}
    path = f"/api/v1/provisioning/folder/{FOLDER_UID}/rule-groups/" + urllib.parse.quote(RULE_GROUP, safe="")
    code, out = api(base, token, "PUT", path, body)
    if not (200 <= code < 300):
        raise RuntimeError(f"PUT rule group {code}: {out}")
    print(f"  alert group '{RULE_GROUP}' upserted ({len(rules)} rules)")


# ----------------------------------------------------------------------------- main
def do_import(env: dict[str, str], base: str, token: str, dash: dict[str, Any], *, alerts: bool) -> None:
    print(f"import → {base}")
    ensure_folder(base, token)
    http_url = env.get("LAB_FAULT_HTTP_URL") or f"http://{NB_HOST}:{FAULT_PORT}"
    https_url = env.get("LAB_FAULT_WEBHOOK_URL") or http_url
    upsert_datasources(base, token, env, http_url, https_url)
    code, out = api(base, token, "POST", "/api/dashboards/db", {"dashboard": dash, "folderUid": FOLDER_UID, "overwrite": True})
    if code not in (200, 201):
        raise RuntimeError(f"dashboard import {code}: {out}")
    print(f"  dashboard {out.get('url') if isinstance(out, dict) else DASH_UID}")
    if alerts:
        provision_alerts(base, token)


def pin_datasources(base: str, token: str) -> None:
    """Point every Prom/Loki panel at this stack's real metrics and logs datasources."""
    global PROM, LOKI
    code, dss = api(base, token, "GET", "/api/datasources")
    if code != 200 or not isinstance(dss, list):
        raise RuntimeError(f"list datasources {code}")
    prom = next((d for d in dss if d.get("type") == "prometheus" and d.get("isDefault")), None)
    loki = next((d for d in dss if d.get("type") == "loki" and str(d.get("name", "")).endswith("-logs")), None)
    if not prom or not loki:
        raise RuntimeError("need the default Prometheus datasource and a Loki datasource named *-logs")
    PROM = {"type": "prometheus", "uid": prom["uid"]}
    LOKI = {"type": "loki", "uid": loki["uid"]}
    print(f"  datasources prom={prom['name']} loki={loki['name']}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--import", dest="do_import", action="store_true")
    ap.add_argument("--stack2", action="store_true", help="GRAFANA_URL_2 / GRAFANA_TOKEN_2 instead of GRAFANA_URL")
    ap.add_argument("--all", action="store_true", help="both stacks")
    ap.add_argument("--no-alerts", action="store_true")
    args = ap.parse_args()

    env = load_env()
    catalog = json.loads(CATALOG.read_text(encoding="utf-8")) if CATALOG.is_file() else {"changes": {}}
    https_base = (env.get("LAB_FAULT_WEBHOOK_URL") or env.get("LAB_FAULT_HTTP_URL") or "").rstrip("/")
    token = env.get("LAB_FAULT_TOKEN", "")

    targets: list[tuple[str, str]] = []
    if args.all or not args.stack2:
        targets.append((env.get("GRAFANA_URL", ""), env.get("GRAFANA_TOKEN", "")))
    if args.all or args.stack2:
        targets.append((env.get("GRAFANA_URL_2", ""), env.get("GRAFANA_TOKEN_2", "")))

    OUT.mkdir(parents=True, exist_ok=True)
    for base, gtoken in targets:
        stack_env = dict(env)
        stack_env["GRAFANA_URL"] = base
        if gtoken:
            pin_datasources(base, gtoken)
        dash = build_dashboard(stack_env, https_base, token, catalog)
        host = urllib.parse.urlparse(base).hostname or "local"
        out_path = OUT / f"{DASH_UID}.{host.split('.')[0]}.json"
        out_path.write_text(json.dumps(dash, indent=2), encoding="utf-8")
        print(f"wrote {out_path}")
        if args.do_import:
            if not base or not gtoken:
                print(f"  skip import: missing GRAFANA_URL/TOKEN for {host}")
                continue
            do_import(stack_env, base, gtoken, dash, alerts=not args.no_alerts)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
