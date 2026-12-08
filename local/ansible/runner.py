#!/usr/bin/env python3
"""Run a lab Ansible playbook and make the run observable.

What one run does:
  1. ansible-playbook inside the srl-local/ansible-runner container (host network: NetBox on
     127.0.0.1:8000, SR Linux JSON-RPC on the clab bridge, Alloy OTLP/HTTP on 127.0.0.1:4318).
  2. Parse the ansible.posix.json callback output (per-host stats, per-task changed + device diff).
  3. Ship the run to Alloy as OTLP logs (service.name=ansible-runner: run_finished, task_changed,
     host_failed) and OTLP gauges (ansible_playbook_last_run_*, ansible_drift_detected,
     ansible_change_active, ansible_manual_edit_active).
  4. Write a NetBox journal entry on each device that actually changed (bad / remediate always).
  5. Keep local/state/ansible-demo.json (last runs, outstanding bad change, drift per device).

Usage (normally via scripts/ansible-demo.sh):
  python3 local/ansible/runner.py golden [--kind benign|remediate] [--limit HOST]
  python3 local/ansible/runner.py drift
  python3 local/ansible/runner.py bad [--variant iface_typo|bgp_peer_as]
  python3 local/ansible/runner.py heartbeat         # re-push state gauges (loop calls every tick)
  python3 local/ansible/runner.py inventory         # ansible-inventory --graph
  python3 local/ansible/runner.py status

Env (local/.env is loaded): NETBOX_URL, NETBOX_TOKEN, ALLOY_OTLP_HTTP (http://127.0.0.1:4318),
ANSIBLE_RUNNER_IMAGE (srl-local/ansible-runner), KTRANS_HOST / LAB_TESTER_ID, SRL_USER, SRL_PASSWORD.
Stdlib only — this runs on the lab host, not in the container.
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent          # local/ansible
LOCAL = HERE.parent                              # local/
STATE_DIR = LOCAL / "state"
STATE_FILE = STATE_DIR / "ansible-demo.json"
BAD_CATALOG = HERE / "vars" / "bad-changes.json"
MANUAL_CATALOG = HERE / "vars" / "manual-edits.json"
PLAYBOOKS = {
    "golden": "playbooks/golden-config.yml",
    "drift": "playbooks/drift-check.yml",
    "bad": "playbooks/bad-change.yml",
}


# ----------------------------------------------------------------------------- env / helpers
def load_dotenv() -> None:
    env = LOCAL / ".env"
    if not env.is_file():
        return
    for line in env.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, _, v = s.partition("=")
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def info(msg: str) -> None:
    print(f"==> {msg}", flush=True)


def deployment_host() -> str:
    return env("KTRANS_HOST") or env("LAB_TESTER_ID") or socket.gethostname()


def netbox_base() -> str:
    for key in ("NETBOX_HOST_URL", "NETBOX_URL"):
        v = env(key)
        if v and "://netbox" not in v:
            return v.rstrip("/")
    return "http://127.0.0.1:8000"


def netbox_auth() -> str:
    tok = env("NETBOX_TOKEN")
    return f"Bearer {tok}" if tok.startswith("nbt_") else f"Token {tok}"


def load_state() -> dict[str, Any]:
    if STATE_FILE.is_file():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            pass
    return {"last_runs": [], "active_bad": None, "active_manual": None, "drift": {}, "variant_index": 0, "manual_index": 0}


def save_state(state: dict[str, Any]) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8")


def load_catalog() -> dict[str, Any]:
    return json.loads(BAD_CATALOG.read_text(encoding="utf-8"))


def load_manual_catalog() -> dict[str, Any]:
    if not MANUAL_CATALOG.is_file():
        return {"edits": {}}
    return json.loads(MANUAL_CATALOG.read_text(encoding="utf-8"))


# ----------------------------------------------------------------------------- ansible
def docker_cmd(args: list[str], extra_env: dict[str, str]) -> list[str]:
    image = env("ANSIBLE_RUNNER_IMAGE", "srl-local/ansible-runner")
    cmd = [
        "docker", "run", "--rm", "--network", "host",
        "-v", f"{HERE}:/work:ro",
        "-e", f"NETBOX_URL={netbox_base()}",
        "-e", f"NETBOX_API={netbox_base()}",
        "-e", "NETBOX_TOKEN",
        # nb_inventory always sends "Authorization: Token …". NetBox v2 nbt_ tokens are Bearer;
        # NETBOX_HEADERS is applied after that and replaces it.
        "-e", "NETBOX_HEADERS=" + json.dumps({"Authorization": netbox_auth()}),
        "-e", "SRL_USER",
        "-e", "SRL_PASSWORD",
        "-e", "ANSIBLE_FORCE_COLOR=0",
    ]
    for k, v in extra_env.items():
        cmd += ["-e", f"{k}={v}"]
    cmd.append(image)
    cmd += args
    return cmd


def run_playbook(
    action: str,
    *,
    kind: str,
    change_id: str,
    limit: str | None,
    extra_vars: dict[str, str],
) -> tuple[int, dict[str, Any] | None, str]:
    playbook = PLAYBOOKS[action]
    args = ["ansible-playbook", playbook]
    if limit:
        args += ["--limit", limit]
    for k, v in extra_vars.items():
        args += ["-e", f"{k}={v}"]
    extra_env = {
        "ANSIBLE_STDOUT_CALLBACK": "ansible.posix.json",
        "CHANGE_ID": change_id,
        "CHANGE_KIND": kind,
        "RUN_STAMP": iso(now_utc()),
    }
    cmd = docker_cmd(args, extra_env)
    info(f"{change_id} {action} kind={kind} → {' '.join(args)}")
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    raw = proc.stdout or ""
    data: dict[str, Any] | None = None
    start = raw.find("{")
    if start >= 0:
        try:
            data = json.loads(raw[start:])
        except json.JSONDecodeError:
            data = None
    stderr = (proc.stderr or "").strip()
    if data is None:
        stderr = (stderr + "\n" + raw[-4000:]).strip()
    return proc.returncode, data, stderr


def diff_text(result: dict[str, Any]) -> str:
    d = result.get("diff")
    if isinstance(d, dict):
        if isinstance(d.get("prepared"), str):
            return d["prepared"]
        res = d.get("result")
        if isinstance(res, list):
            return "\n".join(str(x) for x in res)
        if isinstance(res, str):
            return res
    elif isinstance(d, list):
        parts = []
        for item in d:
            if isinstance(item, dict) and isinstance(item.get("prepared"), str):
                parts.append(item["prepared"])
        return "\n".join(parts)
    return ""


def summarize(data: dict[str, Any]) -> dict[str, Any]:
    """Flatten the ansible.posix.json callback output."""
    stats: dict[str, dict[str, int]] = data.get("stats") or {}
    changed_tasks: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    for play in data.get("plays") or []:
        for task in play.get("tasks") or []:
            tname = (task.get("task") or {}).get("name") or "?"
            for host, result in (task.get("hosts") or {}).items():
                results = result.get("results") if isinstance(result.get("results"), list) else [result]
                for r in results:
                    if not isinstance(r, dict):
                        continue
                    label = ""
                    if isinstance(r.get("item"), dict):
                        label = r["item"].get("name") or r["item"].get("ip") or r["item"].get("path") or ""
                    elif r.get("item") is not None:
                        label = str(r.get("item"))
                    if r.get("failed") or r.get("unreachable"):
                        msg = str(r.get("msg") or "")
                        if "MODULE FAILURE" in msg and r.get("module_stderr"):
                            # nokia.srlinux raises inside the module; the useful line is the last stderr line
                            tail = [ln for ln in str(r["module_stderr"]).splitlines() if ln.strip()]
                            if tail:
                                msg = tail[-1].strip()
                        failed.append({"device_name": host, "task": tname, "msg": msg[:800]})
                    elif r.get("changed"):
                        changed_tasks.append(
                            {
                                "device_name": host,
                                "task": tname,
                                "label": label,
                                "diff": diff_text(r)[:4000],
                            }
                        )
    hosts_total = len(stats)
    hosts_changed = sum(1 for s in stats.values() if s.get("changed", 0) > 0)
    hosts_failed = sum(1 for s in stats.values() if s.get("failures", 0) > 0 or s.get("unreachable", 0) > 0)
    return {
        "stats": stats,
        "changed_tasks": changed_tasks,
        "failed": failed,
        "hosts_total": hosts_total,
        "hosts_changed": hosts_changed,
        "hosts_failed": hosts_failed,
    }


# ----------------------------------------------------------------------------- OTLP
def _attr(key: str, value: Any) -> dict[str, Any]:
    if isinstance(value, bool):
        return {"key": key, "value": {"boolValue": value}}
    if isinstance(value, int):
        return {"key": key, "value": {"intValue": str(value)}}
    if isinstance(value, float):
        return {"key": key, "value": {"doubleValue": value}}
    return {"key": key, "value": {"stringValue": str(value)}}


def _resource() -> dict[str, Any]:
    return {
        "attributes": [
            _attr("service.name", "ansible-runner"),
            _attr("service.namespace", "network-o11y-demo"),
            _attr("deployment.host", deployment_host()),
            _attr("deployment.environment", "lab"),
            _attr("collector", "ansible-runner"),
        ]
    }


def otlp_post(path: str, payload: dict[str, Any]) -> bool:
    base = env("ALLOY_OTLP_HTTP", "http://127.0.0.1:4318").rstrip("/")
    req = urllib.request.Request(
        f"{base}{path}",
        data=json.dumps(payload).encode(),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            resp.read()
        return True
    except (urllib.error.URLError, OSError) as e:
        print(f"WARN: OTLP {path} failed: {e}", file=sys.stderr)
        return False


SEVERITY = {"INFO": 9, "WARN": 13, "ERROR": 17}


def log_record(ts_ns: int, severity: str, body: str, attrs: dict[str, Any]) -> dict[str, Any]:
    return {
        "timeUnixNano": str(ts_ns),
        "observedTimeUnixNano": str(ts_ns),
        "severityNumber": SEVERITY.get(severity, 9),
        "severityText": severity,
        "body": {"stringValue": body},
        "attributes": [_attr(k, v) for k, v in attrs.items() if v not in (None, "")],
    }


def ship_logs(records: list[dict[str, Any]]) -> None:
    if not records:
        return
    payload = {
        "resourceLogs": [
            {
                "resource": _resource(),
                "scopeLogs": [{"scope": {"name": "network-o11y-demo/ansible-runner"}, "logRecords": records}],
            }
        ]
    }
    if otlp_post("/v1/logs", payload):
        info(f"shipped {len(records)} log records to Alloy")


def gauge(name: str, points: list[tuple[dict[str, Any], float]], ts_ns: int, unit: str = "") -> dict[str, Any]:
    return {
        "name": name,
        "unit": unit,
        "gauge": {
            "dataPoints": [
                {
                    "timeUnixNano": str(ts_ns),
                    "asDouble": float(value),
                    "attributes": [_attr(k, v) for k, v in attrs.items() if v not in (None, "")],
                }
                for attrs, value in points
            ]
        },
    }


def ship_metrics(metrics: list[dict[str, Any]]) -> None:
    metrics = [m for m in metrics if m["gauge"]["dataPoints"]]
    if not metrics:
        return
    payload = {
        "resourceMetrics": [
            {
                "resource": _resource(),
                "scopeMetrics": [{"scope": {"name": "network-o11y-demo/ansible-runner"}, "metrics": metrics}],
            }
        ]
    }
    if otlp_post("/v1/metrics", payload):
        info(f"shipped {len(metrics)} metrics to Alloy")


def state_metrics(state: dict[str, Any], ts_ns: int) -> list[dict[str, Any]]:
    active = state.get("active_bad") or {}
    catalog = load_catalog()
    active_points: list[tuple[dict[str, Any], float]] = []
    for variant, spec in (catalog.get("changes") or {}).items():
        is_active = bool(active) and active.get("variant") == variant
        active_points.append(
            (
                {"device_name": spec.get("target", ""), "variant": variant, "change_id": active.get("change_id", "") if is_active else ""},
                1.0 if is_active else 0.0,
            )
        )
    manual = state.get("active_manual") or {}
    manual_points: list[tuple[dict[str, Any], float]] = []
    for edit_id, spec in (load_manual_catalog().get("edits") or {}).items():
        is_active = bool(manual) and manual.get("edit") == edit_id
        manual_points.append(
            (
                {
                    "device_name": spec.get("target", ""),
                    "edit": edit_id,
                    "interface": spec.get("interface", ""),
                    "change_id": manual.get("change_id", "") if is_active else "",
                },
                1.0 if is_active else 0.0,
            )
        )
    drift_points = [({"device_name": dev}, float(val)) for dev, val in (state.get("drift") or {}).items()]
    return [
        gauge("ansible.change.active", active_points, ts_ns),
        gauge("ansible.manual.edit.active", manual_points, ts_ns),
        gauge("ansible.drift.detected", drift_points, ts_ns),
    ]


# ----------------------------------------------------------------------------- NetBox
def netbox_req(method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    url = f"{netbox_base()}/api/{path.lstrip('/')}"
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={"Authorization": netbox_auth(), "Content-Type": "application/json", "Accept": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        raw = resp.read()
        return json.loads(raw) if raw else {}


_device_ids: dict[str, int] = {}


def netbox_device_id(name: str) -> int | None:
    if name in _device_ids:
        return _device_ids[name]
    try:
        page = netbox_req("GET", f"dcim/devices/?{urllib.parse.urlencode({'name': name, 'limit': 1})}")
    except (urllib.error.URLError, OSError) as e:
        print(f"WARN: NetBox lookup {name} failed: {e}", file=sys.stderr)
        return None
    results = page.get("results") or []
    if not results:
        return None
    _device_ids[name] = int(results[0]["id"])
    return _device_ids[name]


def netbox_journal(device: str, kind: str, comments: str) -> None:
    if not env("NETBOX_TOKEN"):
        return
    dev_id = netbox_device_id(device)
    if dev_id is None:
        print(f"WARN: {device} not in NetBox — no journal entry", file=sys.stderr)
        return
    try:
        netbox_req(
            "POST",
            "extras/journal-entries/",
            {"assigned_object_type": "dcim.device", "assigned_object_id": dev_id, "kind": kind, "comments": comments[:4000]},
        )
        info(f"NetBox journal [{kind}] {device}")
    except urllib.error.HTTPError as e:
        print(f"WARN: NetBox journal {device} HTTP {e.code}: {e.read().decode(errors='replace')[:300]}", file=sys.stderr)
    except (urllib.error.URLError, OSError) as e:
        print(f"WARN: NetBox journal {device} failed: {e}", file=sys.stderr)


# ----------------------------------------------------------------------------- actions
def new_change_id(prefix: str = "CHG") -> str:
    return f"{prefix}-{now_utc().strftime('%y%m%d-%H%M%S')}"


def record_run(
    *,
    action: str,
    kind: str,
    change_id: str,
    variant: str,
    rc: int,
    duration: float,
    summary: dict[str, Any] | None,
    stderr: str,
    state: dict[str, Any],
    story: dict[str, Any] | None = None,
) -> str:
    ts = now_utc()
    ts_ns = int(ts.timestamp() * 1e9)
    playbook = PLAYBOOKS[action]
    if summary is None:
        result = "error"
    elif summary["hosts_failed"] > 0 or rc != 0:
        result = "failed"
    elif summary["hosts_changed"] > 0:
        result = "changed"
    else:
        result = "ok"

    hosts_total = summary["hosts_total"] if summary else 0
    hosts_changed = summary["hosts_changed"] if summary else 0
    hosts_failed = summary["hosts_failed"] if summary else 0
    targets = sorted((summary or {}).get("stats", {}).keys())

    if action == "drift":
        drifted = sorted(h for h, s in (summary or {}).get("stats", {}).items() if s.get("changed", 0) > 0)
        headline = (
            f"{change_id} drift-check: {len(drifted)}/{hosts_total} device(s) drifted from NetBox+git intent"
            + (f" — {', '.join(drifted)}" if drifted else "")
        )
    elif action == "bad":
        title = (story or {}).get("title", variant)
        headline = f"{change_id} change ticket applied by Ansible on {', '.join(targets) or variant}: {title}"
    elif kind == "restore":
        headline = (
            f"{change_id} restore: golden config put NetBox intent back after a CLI edit "
            f"({hosts_changed}/{hosts_total} device(s) changed, {hosts_failed} failed)"
        )
    else:
        headline = (
            f"{change_id} {kind} golden-config: {hosts_changed}/{hosts_total} device(s) changed, {hosts_failed} failed"
        )
    if result in ("failed", "error"):
        headline += f" [FAILED rc={rc}]"

    base_attrs: dict[str, Any] = {
        "event": "run_finished",
        "change_id": change_id,
        "kind": kind,
        "playbook": playbook,
        "variant": variant,
        "result": result,
        "hosts_total": hosts_total,
        "hosts_changed": hosts_changed,
        "hosts_failed": hosts_failed,
        "targets": ",".join(targets),
        "duration_seconds": round(duration, 1),
        "source": "netbox+git",
    }
    if story:
        base_attrs["ticket_title"] = story.get("title", "")
        base_attrs["expect"] = story.get("expect", "")
    sev = "ERROR" if result in ("failed", "error") else ("WARN" if action == "bad" else "INFO")
    records = [log_record(ts_ns, sev, headline, base_attrs)]
    if summary:
        for t in summary["changed_tasks"]:
            body = f"{change_id} {t['device_name']}: {t['task']}" + (f" [{t['label']}]" if t["label"] else "")
            if t["diff"]:
                body += "\n" + t["diff"]
            records.append(
                log_record(
                    ts_ns,
                    "WARN" if action == "bad" else "INFO",
                    body,
                    {
                        "event": "task_changed" if action != "drift" else "drift_detected",
                        "change_id": change_id,
                        "kind": kind,
                        "playbook": playbook,
                        "variant": variant,
                        "device_name": t["device_name"],
                        "task": t["task"],
                        "label": t["label"],
                    },
                )
            )
        for f in summary["failed"]:
            records.append(
                log_record(
                    ts_ns,
                    "ERROR",
                    f"{change_id} {f['device_name']}: {f['task']} FAILED — {f['msg']}",
                    {"event": "host_failed", "change_id": change_id, "kind": kind, "playbook": playbook, "device_name": f["device_name"], "task": f["task"]},
                )
            )
    if stderr and result in ("failed", "error"):
        records.append(
            log_record(ts_ns, "ERROR", f"{change_id} ansible stderr:\n{stderr[-3000:]}", {"event": "runner_stderr", "change_id": change_id, "kind": kind, "playbook": playbook})
        )

    # ---- state -------------------------------------------------------------
    pending_duration = state.pop("_pending_duration", None)
    if action == "drift" and summary:
        state["drift"] = {h: (1 if s.get("changed", 0) > 0 else 0) for h, s in summary["stats"].items()}
    if action == "bad" and result in ("changed", "ok") and story:
        state["active_bad"] = {
            "variant": variant,
            "target": story.get("target"),
            "change_id": change_id,
            "since": iso(ts),
            "remediate_at": ts.timestamp() + float(pending_duration or env("ANSIBLE_BAD_DURATION", "420")),
            "title": story.get("title"),
        }
    # Any successful golden run puts intent back, so both outstanding stories clear.
    # kind only changes the log line: remediate = the bad ticket, restore = the CLI edit.
    if action == "golden" and result != "failed":
        state["active_bad"] = None
        state["active_manual"] = None
    runs = state.setdefault("last_runs", [])
    runs.insert(
        0,
        {
            "ts": iso(ts),
            "change_id": change_id,
            "action": action,
            "kind": kind,
            "variant": variant,
            "result": result,
            "hosts_total": hosts_total,
            "hosts_changed": hosts_changed,
            "hosts_failed": hosts_failed,
            "headline": headline,
        },
    )
    del runs[50:]
    save_state(state)

    # ---- telemetry ---------------------------------------------------------
    ship_logs(records)
    labels = {"playbook": playbook, "kind": kind}
    metrics = [
        gauge("ansible.playbook.last_run.timestamp_seconds", [({**labels, "result": result}, ts.timestamp())], ts_ns, "s"),
        gauge("ansible.playbook.last_run.duration_seconds", [(labels, duration)], ts_ns, "s"),
        gauge(
            "ansible.playbook.last_run.hosts",
            [
                ({**labels, "state": "total"}, hosts_total),
                ({**labels, "state": "changed"}, hosts_changed),
                ({**labels, "state": "failed"}, hosts_failed),
            ],
            ts_ns,
        ),
    ] + state_metrics(state, ts_ns)
    ship_metrics(metrics)

    # ---- NetBox journal ----------------------------------------------------
    if summary:
        changed_by_host: dict[str, list[dict[str, Any]]] = {}
        for t in summary["changed_tasks"]:
            changed_by_host.setdefault(t["device_name"], []).append(t)
        failed_hosts = {f["device_name"] for f in summary["failed"]}
        for host in targets:
            tasks = changed_by_host.get(host, [])
            if host in failed_hosts:
                netbox_journal(host, "danger", f"**{change_id}** Ansible `{playbook}` ({kind}) **FAILED** on {host}.\n\nRun by ansible-runner on {deployment_host()}.")
                continue
            if action == "drift":
                if tasks:
                    lines = "\n".join(f"- {t['task']}" + (f" `{t['label']}`" if t["label"] else "") for t in tasks)
                    bad = state.get("active_bad") or {}
                    manual = state.get("active_manual") or {}
                    if bad.get("target") == host:
                        cause = (
                            "Cause: a **bad Ansible change ticket** is still applied. A playbook committed the wrong config. "
                            "This is not a CLI edit. The port or BGP session is the blast radius."
                        )
                    elif manual.get("target") == host:
                        cause = (
                            "Cause: a **CLI edit**, not an Ansible run. Someone typed on the box. "
                            "The port stays up — only the description moved off the NetBox value."
                        )
                    else:
                        cause = "Cause: the device differs from NetBox + git, and neither outstanding demo change claims it."
                    netbox_journal(
                        host,
                        "danger",
                        f"**{change_id}** Drift detected — device no longer matches NetBox + git intent:\n\n{lines}\n\n{cause}\n\nRemediation: `golden-config.yml`.",
                    )
                continue
            if action == "bad":
                netbox_journal(
                    host,
                    "warning",
                    f"**{change_id}** Change ticket applied by Ansible: **{(story or {}).get('title', variant)}**\n\n"
                    f"{(story or {}).get('story', '')}\n\n"
                    + "\n".join(f"```\n{t['diff']}\n```" for t in tasks if t["diff"])
                    + "\n\nSource: `playbooks/bad-change.yml` variant `" + variant + "`",
                )
                continue
            if kind == "remediate":
                lines = "\n".join(f"- {t['task']}" + (f" `{t['label']}`" if t["label"] else "") for t in tasks) or "- (already compliant)"
                netbox_journal(host, "success", f"**{change_id}** Remediated the bad Ansible change — NetBox + git intent re-applied by `golden-config.yml`:\n\n{lines}")
                continue
            if kind == "restore":
                lines = "\n".join(f"- {t['task']}" + (f" `{t['label']}`" if t["label"] else "") for t in tasks) or "- (already compliant)"
                netbox_journal(host, "success", f"**{change_id}** Restored after a CLI edit — NetBox description put back by `golden-config.yml`:\n\n{lines}")
                continue
            if tasks:
                lines = "\n".join(f"- {t['task']}" + (f" `{t['label']}`" if t["label"] else "") for t in tasks)
                netbox_journal(host, "success", f"**{change_id}** Golden config applied by Ansible ({kind}):\n\n{lines}")
    return headline


def do_run(action: str, *, kind: str, variant: str, limit: str | None, duration: int | None = None) -> int:
    state = load_state()
    catalog = load_catalog()
    extra_vars: dict[str, str] = {}
    story: dict[str, Any] | None = None
    if action == "bad":
        changes = catalog.get("changes") or {}
        if state.get("active_bad"):
            info(f"bad change already outstanding: {state['active_bad']} — remediate first")
            return 3
        if not variant:
            rotation = catalog.get("rotation") or list(changes.keys())
            idx = int(state.get("variant_index", 0)) % max(1, len(rotation))
            variant = rotation[idx]
            state["variant_index"] = idx + 1
        if variant not in changes:
            print(f"unknown variant {variant}; known: {', '.join(changes)}", file=sys.stderr)
            return 2
        story = changes[variant]
        if duration:
            state["_pending_duration"] = int(duration)
        save_state(state)
        extra_vars = {"variant": variant, "bad_target": story["target"]}
        limit = None
        kind = "bad"
    elif action == "drift":
        kind = "check"
    change_id = new_change_id("CHK" if action == "drift" else "CHG")
    t0 = time.time()
    rc, data, stderr = run_playbook(action, kind=kind, change_id=change_id, limit=limit, extra_vars=extra_vars)
    duration = time.time() - t0
    summary = summarize(data) if data else None
    if summary is None:
        print(stderr[-3000:], file=sys.stderr)
    headline = record_run(
        action=action,
        kind=kind,
        change_id=change_id,
        variant=variant or "",
        rc=rc,
        duration=duration,
        summary=summary,
        stderr=stderr,
        state=state,
        story=story,
    )
    print(headline)
    if summary:
        for host, s in sorted(summary["stats"].items()):
            print(f"  {host:10s} ok={s.get('ok',0)} changed={s.get('changed',0)} failed={s.get('failures',0)} unreachable={s.get('unreachable',0)}")
        for f in summary["failed"]:
            print(f"  ! {f['device_name']}: {f['task']} — {f['msg'][:500]}")
        for t in summary["changed_tasks"]:
            print(f"  * {t['device_name']}: {t['task']} {t['label']}".rstrip())
    if story:
        print(f"  expect: {story.get('expect')}")
    return 0 if rc == 0 and (summary is None or summary["hosts_failed"] == 0) else 1


def sr_cli(node: str, lines: list[str]) -> tuple[int, str]:
    """Type a candidate commit the way an operator would. Not an Ansible playbook."""
    script = "\n".join(lines) + "\n"
    proc = subprocess.run(
        ["docker", "exec", "-i", node, "sr_cli", "-ed"],
        input=script,
        text=True,
        capture_output=True,
        check=False,
    )
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def do_manual(duration: int | None = None) -> int:
    """CLI edit. Drift-check is what notices it. Golden config is what puts NetBox back."""
    state = load_state()
    if state.get("active_bad"):
        info(f"bad Ansible change is outstanding ({state['active_bad'].get('change_id')}) — not stacking a CLI edit on it")
        return 3
    if state.get("active_manual"):
        info(f"CLI edit already outstanding: {state['active_manual'].get('change_id')} — restore first")
        return 3
    catalog = load_manual_catalog()
    edits = catalog.get("edits") or {}
    if not edits:
        print("no CLI edits in vars/manual-edits.json", file=sys.stderr)
        return 2
    rotation = catalog.get("rotation") or list(edits.keys())
    idx = int(state.get("manual_index", 0)) % len(rotation)
    edit_id = rotation[idx]
    if edit_id not in edits:
        print(f"unknown CLI edit {edit_id}", file=sys.stderr)
        return 2
    spec = edits[edit_id]
    node = str(spec["target"])
    iface = str(spec["interface"])
    description = str(spec["description"]).replace('"', "")
    state["manual_index"] = idx + 1
    save_state(state)

    change_id = new_change_id("MAN")
    ts = now_utc()
    ts_ns = int(ts.timestamp() * 1e9)
    info(f"{change_id} CLI edit {edit_id} on {node} {iface} (not an Ansible run)")
    rc, out = sr_cli(node, ["enter candidate", f'set / interface {iface} description "{description}"', "commit stay"])
    failed = rc != 0 or "Error:" in out
    headline = (
        f"{change_id} CLI edit on {node} {iface}: description set from the CLI, not by Ansible"
        if not failed
        else f"{change_id} CLI edit on {node} {iface} FAILED rc={rc}"
    )
    print(headline)
    if out.strip():
        print(out.strip()[:1500])
    window = float(duration or env("ANSIBLE_MANUAL_DURATION", "480"))
    if not failed:
        state = load_state()
        state["active_manual"] = {
            "edit": edit_id,
            "target": node,
            "interface": iface,
            "change_id": change_id,
            "since": iso(ts),
            "remediate_at": ts.timestamp() + window,
            "title": spec.get("title"),
        }
    runs = state.setdefault("last_runs", [])
    runs.insert(
        0,
        {
            "ts": iso(ts),
            "change_id": change_id,
            "action": "manual",
            "kind": "manual",
            "variant": edit_id,
            "result": "failed" if failed else "changed",
            "hosts_total": 1,
            "hosts_changed": 0 if failed else 1,
            "hosts_failed": 1 if failed else 0,
            "headline": headline,
        },
    )
    del runs[50:]
    save_state(state)
    ship_logs(
        [
            log_record(
                ts_ns,
                "ERROR" if failed else "WARN",
                headline + (f"\n{out[-1500:]}" if out else ""),
                {
                    "event": "run_finished",
                    "change_id": change_id,
                    "kind": "manual",
                    "playbook": "sr_cli",
                    "variant": edit_id,
                    "result": "failed" if failed else "changed",
                    "device_name": node,
                    "interface": iface,
                    "source": "cli",
                    "ticket_title": spec.get("title", ""),
                    "expect": spec.get("expect", ""),
                },
            )
        ]
    )
    ship_metrics(state_metrics(state, ts_ns))
    if not failed:
        netbox_journal(
            node,
            "warning",
            f"**{change_id}** CLI edit — **not an Ansible run**. Description of `{iface}` set to `{description}` from `sr_cli`.\n\n"
            f"{spec.get('story', '')}\n\n"
            "Drift-check will flag this device. The port stays up. `golden-config.yml` puts the NetBox description back.",
        )
        print(f"  expect: {spec.get('expect')}")
    return 1 if failed else 0


def do_heartbeat() -> int:
    state = load_state()
    ts_ns = int(now_utc().timestamp() * 1e9)
    ship_metrics(state_metrics(state, ts_ns))
    return 0


def do_loop() -> int:
    """Single-process scheduler (ansible-demo.sh loop-start runs this under setsid/nohup).

    - golden-config (benign) every ANSIBLE_BENIGN_INTERVAL (15m) — skipped while either story is
      outstanding, otherwise it would silently fix it before anyone saw it. A clean run changes nothing.
    - drift-check every ANSIBLE_DRIFT_INTERVAL (5m) — flags both stories; the gauges say which one.
    - bad-change every ANSIBLE_BAD_INTERVAL (60m, first after ANSIBLE_BAD_FIRST_DELAY 25m) when
      ANSIBLE_AUTO_BAD=1; remediated by golden-config (kind=remediate) after active_bad.remediate_at
      (ANSIBLE_BAD_DURATION, default 7m). This one takes a port or a BGP session down.
    - CLI edit every ANSIBLE_MANUAL_INTERVAL (45m, first after ANSIBLE_MANUAL_FIRST_DELAY 10m) when
      ANSIBLE_AUTO_MANUAL=1; restored by golden-config (kind=restore) after active_manual.remediate_at
      (ANSIBLE_MANUAL_DURATION, default 8m). Description only — the port stays up. Never stacked
      on a bad change.
    - heartbeat gauges every tick so the three gauges never go stale.
    """
    benign_iv = int(env("ANSIBLE_BENIGN_INTERVAL", "900"))
    drift_iv = int(env("ANSIBLE_DRIFT_INTERVAL", "300"))
    bad_iv = int(env("ANSIBLE_BAD_INTERVAL", "3600"))
    first_bad = int(env("ANSIBLE_BAD_FIRST_DELAY", "1500"))
    manual_iv = int(env("ANSIBLE_MANUAL_INTERVAL", "2700"))
    first_manual = int(env("ANSIBLE_MANUAL_FIRST_DELAY", "600"))
    auto_bad = env("ANSIBLE_AUTO_BAD", "1") == "1"
    auto_manual = env("ANSIBLE_AUTO_MANUAL", "1") == "1"
    tick = int(env("ANSIBLE_LOOP_TICK", "30"))
    t = time.time()
    next_benign, next_drift, next_bad, next_manual = t + 20, t + 120, t + first_bad, t + first_manual
    info(
        f"loop start benign={benign_iv}s drift={drift_iv}s "
        f"bad={'off' if not auto_bad else f'{bad_iv}s (first in {first_bad}s)'} "
        f"cli={'off' if not auto_manual else f'{manual_iv}s (first in {first_manual}s)'}"
    )
    while True:
        now = time.time()
        state = load_state()
        active = state.get("active_bad") or None
        manual = state.get("active_manual") or None
        busy = bool(active or manual)
        try:
            if active and now >= float(active.get("remediate_at") or 0):
                info(f"remediating bad Ansible change {active.get('change_id')} ({active.get('variant')})")
                do_run("golden", kind="remediate", variant="", limit=None)
                next_benign = now + benign_iv
                next_drift = now + 90
            elif manual and now >= float(manual.get("remediate_at") or 0):
                info(f"restoring CLI edit {manual.get('change_id')} ({manual.get('edit')})")
                do_run("golden", kind="restore", variant="", limit=None)
                next_benign = now + benign_iv
                next_drift = now + 90
            elif not busy and auto_bad and now >= next_bad:
                do_run("bad", kind="bad", variant="", limit=None)
                next_bad = now + bad_iv
                next_drift = now + 120
            elif not busy and auto_manual and now >= next_manual:
                do_manual()
                next_manual = now + manual_iv
                next_drift = now + 90
            elif not busy and now >= next_benign:
                do_run("golden", kind="benign", variant="", limit=None)
                next_benign = now + benign_iv
            if now >= next_drift:
                do_run("drift", kind="check", variant="", limit=None)
                next_drift = now + drift_iv
            do_heartbeat()
        except Exception as e:  # keep the loop alive; the next tick retries
            print(f"WARN: loop iteration failed: {e}", file=sys.stderr)
        time.sleep(tick)


def do_inventory() -> int:
    cmd = docker_cmd(["ansible-inventory", "--graph"], {})
    proc = subprocess.run(cmd, text=True, check=False, capture_output=True)
    sys.stdout.write(proc.stdout or "")
    sys.stderr.write(proc.stderr or "")
    if proc.returncode != 0 or "platform_sr_linux" not in (proc.stdout or ""):
        print("ERROR: NetBox inventory did not produce group platform_sr_linux", file=sys.stderr)
        return proc.returncode or 1
    return 0


def do_status() -> int:
    state = load_state()
    active = state.get("active_bad")
    manual = state.get("active_manual")
    print("outstanding bad change:", json.dumps(active) if active else "none")
    print("outstanding CLI edit:", json.dumps(manual) if manual else "none")
    drift = state.get("drift") or {}
    print("drift:", ", ".join(f"{k}={v}" for k, v in sorted(drift.items())) or "(no check yet)")
    for run in (state.get("last_runs") or [])[:8]:
        print(f"  {run['ts']} {run['result']:8s} {run['headline']}")
    return 0


def main() -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=("golden", "drift", "bad", "manual", "heartbeat", "inventory", "status", "loop"))
    parser.add_argument("--kind", default="benign", choices=("benign", "remediate", "restore"), help="golden only")
    parser.add_argument("--variant", default="", help="bad only; default rotates through the catalog")
    parser.add_argument("--limit", default=None, help="ansible --limit (golden/drift)")
    parser.add_argument("--duration", type=int, default=None, help="bad or manual; seconds until golden config puts intent back")
    args = parser.parse_args()
    if args.action == "heartbeat":
        return do_heartbeat()
    if args.action == "inventory":
        return do_inventory()
    if args.action == "status":
        return do_status()
    if args.action == "loop":
        return do_loop()
    if args.action == "manual":
        return do_manual(duration=args.duration)
    return do_run(args.action, kind=args.kind, variant=args.variant, limit=args.limit, duration=args.duration)


if __name__ == "__main__":
    raise SystemExit(main())
