#!/usr/bin/env python3
"""Emit structured OTLP logs, fault-state metrics, and NetBox journals for lab automation.

Non-fatal by design: short timeouts (3s OTLP, 5s NetBox) ensure a telemetry hiccup
never breaks fault injection, remediation, or watchdog recovery.

Usage:
  python3 local/scripts/lab-telemetry-emit.py log \
    --service lab-fault-automation --severity WARN --event circuit_fault \
    --story wan-hq-br2 --circuit-id WAN-HQ-BR2 --device spine1 --interface ethernet-1/4 \
    --actor fault-rotation --action disable --result ok \
    --command "set / interface ethernet-1/4 admin-state disable; commit stay" \
    --body "Disabled WAN-HQ-BR2 (spine1 ethernet-1/4)" --netbox-journal warning

  python3 local/scripts/lab-telemetry-emit.py fault-state \
    --story wan-hq-br2 --phase hold --summary "spine1 ethernet-1/4 admin-down" \
    --device spine1 --interface ethernet-1/4 --circuit-id WAN-HQ-BR2 \
    --actor fault-rotation --active 1
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

LOCAL = Path(__file__).resolve().parents[1]
SEVERITY = {"DEBUG": 5, "INFO": 9, "WARN": 13, "ERROR": 17, "FATAL": 21}


def load_dotenv() -> None:
    env_file = LOCAL / ".env"
    if not env_file.is_file():
        return
    for raw in env_file.read_text(encoding="utf-8").splitlines():
        s = raw.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, _, v = s.partition("=")
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def deployment_host() -> str:
    return env("KTRANS_HOST") or env("LAB_TESTER_ID") or socket.gethostname()


def tester_id() -> str:
    return env("LAB_TESTER_ID") or env("KTRANS_HOST") or "network-lab"


def infer_actor() -> str:
    explicit = env("LAB_ACTOR")
    if explicit:
        return explicit
    return env("USER") or "cli"


def new_change_id(prefix: str = "LAB") -> str:
    return f"{prefix}-{datetime.now(timezone.utc).strftime('%y%m%d-%H%M%S')}"


def _attr(key: str, value: Any) -> dict[str, Any]:
    if isinstance(value, bool):
        return {"key": key, "value": {"boolValue": value}}
    if isinstance(value, int):
        return {"key": key, "value": {"intValue": str(value)}}
    if isinstance(value, float):
        return {"key": key, "value": {"doubleValue": value}}
    return {"key": key, "value": {"stringValue": str(value)}}


def _resource(service_name: str) -> dict[str, Any]:
    return {
        "attributes": [
            _attr("service.name", service_name),
            _attr("service.namespace", "network-o11y-demo"),
            _attr("deployment.host", deployment_host()),
            _attr("host.name", socket.gethostname()),
            _attr("deployment.environment", "lab"),
            _attr("collector", service_name),
        ]
    }


def otlp_post(path: str, payload: dict[str, Any]) -> bool:
    base = env("ALLOY_OTLP_HTTP", "http://127.0.0.1:4318").rstrip("/")
    req = urllib.request.Request(
        f"{base}{path}",
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=3) as resp:
            resp.read()
        return True
    except (urllib.error.URLError, OSError) as exc:
        print(f"WARN: OTLP {path} failed: {exc}", file=sys.stderr)
        return False


def emit_log(
    *,
    service: str,
    severity: str,
    event: str,
    body: str,
    attrs: dict[str, Any],
) -> bool:
    ts_ns = int(time.time() * 1e9)
    sev = severity.upper()
    clean_attrs = {"event": event, "tester_id": tester_id(), **attrs}
    payload = {
        "resourceLogs": [
            {
                "resource": _resource(service),
                "scopeLogs": [
                    {
                        "scope": {"name": f"network-o11y-demo/{service}"},
                        "logRecords": [
                            {
                                "timeUnixNano": str(ts_ns),
                                "observedTimeUnixNano": str(ts_ns),
                                "severityNumber": SEVERITY.get(sev, 9),
                                "severityText": sev,
                                "body": {"stringValue": body},
                                "attributes": [
                                    _attr(k, v)
                                    for k, v in clean_attrs.items()
                                    if v not in (None, "")
                                ],
                            }
                        ],
                    }
                ],
            }
        ]
    }
    return otlp_post("/v1/logs", payload)


def emit_fault_state(
    *,
    story: str,
    phase: str,
    summary: str,
    device_name: str,
    interface: str,
    circuit_id: str,
    actor: str,
    active: float,
) -> bool:
    ts_ns = int(time.time() * 1e9)
    base_attrs = {
        "story": story,
        "device_name": device_name,
        "interface": interface,
        "circuit_id": circuit_id,
        "actor": actor,
        "tester_id": tester_id(),
    }
    info_attrs = {
        "story": story or "none",
        "phase": phase or "idle",
        "summary": summary or "",
        "tester_id": tester_id(),
    }
    metrics = [
        {
            "name": "lab.scripted.fault.active",
            "gauge": {
                "dataPoints": [
                    {
                        "timeUnixNano": str(ts_ns),
                        "asDouble": float(active),
                        "attributes": [_attr(k, v) for k, v in base_attrs.items() if v not in (None, "")],
                    }
                ]
            },
        },
        {
            "name": "lab.fault.rotation.story.info",
            "gauge": {
                "dataPoints": [
                    {
                        "timeUnixNano": str(ts_ns),
                        "asDouble": 1.0 if story else 0.0,
                        "attributes": [_attr(k, v) for k, v in info_attrs.items() if v != ""],
                    }
                ]
            },
        },
    ]
    payload = {
        "resourceMetrics": [
            {
                "resource": _resource("lab-fault-automation"),
                "scopeMetrics": [{"scope": {"name": "network-o11y-demo/lab-fault-automation"}, "metrics": metrics}],
            }
        ]
    }
    return otlp_post("/v1/metrics", payload)


def emit_counter(name: str, attrs: dict[str, Any], value: float = 1.0, service: str = "colocated-watch") -> bool:
    ts_ns = int(time.time() * 1e9)
    clean = {"tester_id": tester_id(), **attrs}
    payload = {
        "resourceMetrics": [
            {
                "resource": _resource(service),
                "scopeMetrics": [
                    {
                        "scope": {"name": f"network-o11y-demo/{service}"},
                        "metrics": [
                            {
                                "name": name,
                                "gauge": {
                                    "dataPoints": [
                                        {
                                            "timeUnixNano": str(ts_ns),
                                            "asDouble": float(value),
                                            "attributes": [_attr(k, v) for k, v in clean.items() if v not in (None, "")],
                                        }
                                    ]
                                },
                            }
                        ],
                    }
                ],
            }
        ]
    }
    return otlp_post("/v1/metrics", payload)


def netbox_base() -> str:
    for key in ("NETBOX_HOST_URL", "NETBOX_URL", "NETBOX_API_URL"):
        v = env(key)
        if v and "://netbox" not in v:
            return v.rstrip("/")
    return "http://127.0.0.1:8000"


def netbox_auth() -> str:
    tok = env("NETBOX_TOKEN")
    return f"Bearer {tok}" if tok.startswith("nbt_") else f"Token {tok}"


def netbox_journal(device: str, kind: str, comments: str) -> bool:
    tok = env("NETBOX_TOKEN")
    if not tok or not device:
        return False
    base = netbox_base()
    headers = {"Authorization": netbox_auth(), "Content-Type": "application/json", "Accept": "application/json"}
    try:
        req = urllib.request.Request(
            f"{base}/api/dcim/devices/?{urllib.parse.urlencode({'name': device, 'limit': 1})}",
            headers=headers,
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            page = json.loads(resp.read().decode("utf-8"))
        results = page.get("results") or []
        if not results:
            return False
        dev_id = int(results[0]["id"])
        post = urllib.request.Request(
            f"{base}/api/extras/journal-entries/",
            data=json.dumps(
                {
                    "assigned_object_type": "dcim.device",
                    "assigned_object_id": dev_id,
                    "kind": kind,
                    "comments": comments[:4000],
                }
            ).encode("utf-8"),
            method="POST",
            headers=headers,
        )
        with urllib.request.urlopen(post, timeout=5) as resp:
            resp.read()
        return True
    except (urllib.error.URLError, urllib.error.HTTPError, OSError, json.JSONDecodeError) as exc:
        print(f"WARN: NetBox journal {device} failed: {exc}", file=sys.stderr)
        return False


def main() -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_log = sub.add_parser("log")
    p_log.add_argument("--service", default="lab-fault-automation")
    p_log.add_argument("--severity", default="INFO")
    p_log.add_argument("--event", required=True)
    p_log.add_argument("--body", required=True)
    p_log.add_argument("--change-id", default="")
    p_log.add_argument("--actor", default="")
    p_log.add_argument("--story", default="")
    p_log.add_argument("--circuit-id", default="")
    p_log.add_argument("--device", default="")
    p_log.add_argument("--interface", default="")
    p_log.add_argument("--peer-node", default="")
    p_log.add_argument("--peer-interface", default="")
    p_log.add_argument("--action", default="")
    p_log.add_argument("--result", default="")
    p_log.add_argument("--command", default="")
    p_log.add_argument("--detail", default="")
    p_log.add_argument("--netbox-journal", default="", choices=("", "info", "success", "warning", "danger"))

    p_state = sub.add_parser("fault-state")
    p_state.add_argument("--story", default="")
    p_state.add_argument("--phase", default="")
    p_state.add_argument("--summary", default="")
    p_state.add_argument("--device", default="")
    p_state.add_argument("--interface", default="")
    p_state.add_argument("--circuit-id", default="")
    p_state.add_argument("--actor", default="")
    p_state.add_argument("--active", type=float, default=0.0)

    p_cnt = sub.add_parser("counter")
    p_cnt.add_argument("--service", default="colocated-watch")
    p_cnt.add_argument("--name", required=True)
    p_cnt.add_argument("--value", type=float, default=1.0)
    p_cnt.add_argument("--target", default="")
    p_cnt.add_argument("--action", default="")
    p_cnt.add_argument("--reason", default="")
    p_cnt.add_argument("--result", default="ok")

    args = parser.parse_args()
    if args.cmd == "log":
        actor = args.actor or infer_actor()
        cid = args.change_id or new_change_id()
        attrs = {
            "change_id": cid,
            "actor": actor,
            "story": args.story,
            "circuit_id": args.circuit_id,
            "device_name": args.device,
            "interface": args.interface,
            "peer_node": args.peer_node,
            "peer_interface": args.peer_interface,
            "action": args.action,
            "result": args.result,
            "command": args.command[:800],
            "detail": args.detail[:800],
        }
        emit_log(service=args.service, severity=args.severity, event=args.event, body=args.body, attrs=attrs)
        if args.netbox_journal and args.device:
            jb = f"**{cid}** (`{actor}`) {args.body}"
            if args.command:
                jb += f"\n\nCommand: `{args.command}`"
            netbox_journal(args.device, args.netbox_journal, jb)
        return 0
    if args.cmd == "fault-state":
        emit_fault_state(
            story=args.story,
            phase=args.phase,
            summary=args.summary,
            device_name=args.device,
            interface=args.interface,
            circuit_id=args.circuit_id,
            actor=args.actor or infer_actor(),
            active=args.active,
        )
        return 0
    if args.cmd == "counter":
        emit_counter(
            args.name,
            {"target": args.target, "action": args.action, "reason": args.reason, "result": args.result},
            value=args.value,
            service=args.service,
        )
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
