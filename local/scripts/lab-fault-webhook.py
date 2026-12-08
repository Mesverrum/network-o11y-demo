#!/usr/bin/env python3
"""Token-gated HTTP API that toggles catalogued Clos circuits (admin-state) and triggers the
NetBox + Ansible change demo.

Routes (token via Authorization: Bearer, X-Lab-Fault-Token, or ?token=):
  GET  /healthz
  GET  /v1/circuits                              list + admin-state
  GET  /v1/circuits/<ID>?admin_state=enable|disable[&redirect=1]
  POST /v1/circuits/<ID>  {"admin_state": "..."}
  GET  /v1/ansible/status                        outstanding bad change, drift, last runs
  GET  /v1/ansible/variants                      bad-change catalog
  GET|POST /v1/ansible/<bad|manual|remediate|restore|benign|drift>[?variant=…&duration=…&page=1|redirect=1]
  page=1 returns a short HTML confirmation (the NCM board stays open). redirect=1 is the
  circuit-board hop and is not used by the NCM board.
                                                 runs scripts/ansible-demo.sh detached (202)

Env:
  LAB_FAULT_TOKEN          required (except /healthz)
  LAB_FAULT_BIND           default 0.0.0.0
  LAB_FAULT_PORT           default 8788
  LAB_CIRCUITS_FILE        default next to repo fixtures
  LAB_FAULT_SCRIPT         default ../scripts/lab-circuit-fault.sh
  LAB_ANSIBLE_SCRIPT       default ../scripts/ansible-demo.sh
  LAB_ANSIBLE_STATE        default ../state/ansible-demo.json
  LAB_ANSIBLE_CATALOG      default ../ansible/vars/bad-changes.json
  LAB_FAULT_DASH_URL       optional redirect after GET mutate (circuits)
  LAB_ANSIBLE_DASH_URL     optional redirect after GET ansible action (falls back to LAB_FAULT_DASH_URL)
  LAB_FAULT_CORS_ORIGIN    default https://*.grafana.net (prefix match)
"""
from __future__ import annotations

import hmac
import html
import importlib.util
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CIRCUIT_RE = re.compile(r"^[A-Z0-9][A-Z0-9_-]{0,47}$")
STATE_RE = re.compile(r"^(enable|disable)$")
ANSIBLE_ACTIONS = ("bad", "manual", "remediate", "restore", "benign", "drift")
VARIANT_RE = re.compile(r"^[a-z0-9_]{1,32}$")


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


TOKEN = _env("LAB_FAULT_TOKEN")
BIND = _env("LAB_FAULT_BIND", "0.0.0.0")
PORT = int(_env("LAB_FAULT_PORT", "8788") or "8788")
CATALOG = Path(_env("LAB_CIRCUITS_FILE") or str(ROOT / "fixtures" / "lab-circuits.json"))
SCRIPT = Path(_env("LAB_FAULT_SCRIPT") or str(ROOT / "scripts" / "lab-circuit-fault.sh"))
ANSIBLE_SCRIPT = Path(_env("LAB_ANSIBLE_SCRIPT") or str(ROOT / "scripts" / "ansible-demo.sh"))
ANSIBLE_STATE = Path(_env("LAB_ANSIBLE_STATE") or str(ROOT / "state" / "ansible-demo.json"))
ANSIBLE_CATALOG = Path(_env("LAB_ANSIBLE_CATALOG") or str(ROOT / "ansible" / "vars" / "bad-changes.json"))
ANSIBLE_LOG = ROOT / "state" / "ansible-webhook.log"
DASH_URL = _env("LAB_FAULT_DASH_URL")
ANSIBLE_DASH_URL = _env("LAB_ANSIBLE_DASH_URL") or DASH_URL
CORS_ORIGIN = _env("LAB_FAULT_CORS_ORIGIN", "https://")
_ansible_last_started: dict[str, float] = {}
_emitter_mod = None
_emitter_tried = False


def _get_emitter():
    global _emitter_mod, _emitter_tried
    if _emitter_tried:
        return _emitter_mod
    _emitter_tried = True
    path = Path(__file__).resolve().parent / "lab-telemetry-emit.py"
    if not path.is_file():
        return None
    try:
        spec = importlib.util.spec_from_file_location("lab_telemetry_emit", path)
        if spec and spec.loader:
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            mod.load_dotenv()
            _emitter_mod = mod
    except Exception:
        _emitter_mod = None
    return _emitter_mod


def _audit_webhook(severity: str, event: str, body: str, **attrs: object) -> None:
    mod = _get_emitter()
    if mod is None:
        return
    clean = {k: v for k, v in attrs.items() if v not in (None, "")}
    clean.setdefault("actor", "lab-fault-webhook")

    def _send() -> None:
        try:
            mod.emit_log(service="lab-fault-webhook", severity=severity, event=event, body=body, attrs=clean)
        except Exception:
            pass

    threading.Thread(target=_send, daemon=True).start()


def load_catalog() -> dict:
    return json.loads(CATALOG.read_text(encoding="utf-8"))


def token_ok(provided: str) -> bool:
    if not TOKEN or not provided:
        return False
    return hmac.compare_digest(provided.encode(), TOKEN.encode())


def extract_token(handler: BaseHTTPRequestHandler) -> str:
    auth = handler.headers.get("Authorization") or ""
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    hdr = handler.headers.get("X-Lab-Fault-Token") or ""
    if hdr:
        return hdr.strip()
    parsed = urllib.parse.urlparse(handler.path)
    qs = urllib.parse.parse_qs(parsed.query)
    vals = qs.get("token") or []
    return vals[0] if vals else ""


def cors_ok(origin: str) -> bool:
    if not origin:
        return False
    if CORS_ORIGIN.endswith(".grafana.net") or CORS_ORIGIN == "https://":
        return origin.startswith("https://") and origin.endswith(".grafana.net")
    return origin == CORS_ORIGIN or origin.startswith(CORS_ORIGIN.rstrip("*"))


def parse_status(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in text.splitlines():
        if "=" in line:
            k, _, v = line.partition("=")
            out[k.strip()] = v.strip()
    admin = out.get("admin_state", "")
    if "enable" in admin and "disable" not in admin:
        out["admin_state"] = "enable"
    elif "disable" in admin:
        out["admin_state"] = "disable"
    return out


def run_fault(action: str, circuit: str) -> tuple[int, str]:
    if action not in ("enable", "disable", "status"):
        return 400, "bad action"
    if not CIRCUIT_RE.match(circuit):
        return 400, "bad circuit id"
    if not SCRIPT.is_file():
        return 500, f"missing script {SCRIPT}"
    env = dict(os.environ)
    if action in ("enable", "disable"):
        env["LAB_ACTOR"] = "lab-fault-webhook"
    try:
        proc = subprocess.run(
            ["bash", str(SCRIPT), action, circuit],
            capture_output=True,
            text=True,
            timeout=45,
            env=env,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return 504, "device command timed out"
    text = (proc.stdout or "") + (("\n" + proc.stderr) if proc.stderr else "")
    return (200 if proc.returncode == 0 else 500), text


def ansible_state() -> dict:
    out: dict = {"ok": True, "active_bad": None, "active_manual": None, "drift": {}, "last_runs": []}
    if ANSIBLE_STATE.is_file():
        try:
            data = json.loads(ANSIBLE_STATE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            data = {}
        out["active_bad"] = data.get("active_bad")
        out["active_manual"] = data.get("active_manual")
        out["drift"] = data.get("drift") or {}
        out["last_runs"] = (data.get("last_runs") or [])[:25]
    active = out["active_bad"]
    if isinstance(active, dict) and active.get("remediate_at"):
        out["remediate_in_seconds"] = max(0, int(float(active["remediate_at"]) - time.time()))
    out["drift_devices"] = sorted(k for k, v in (out["drift"] or {}).items() if v)
    out["script_present"] = ANSIBLE_SCRIPT.is_file()
    return out


def ansible_variants() -> dict:
    if not ANSIBLE_CATALOG.is_file():
        return {"ok": False, "error": f"missing catalog {ANSIBLE_CATALOG}"}
    data = json.loads(ANSIBLE_CATALOG.read_text(encoding="utf-8"))
    rows = []
    for vid, spec in (data.get("changes") or {}).items():
        rows.append(
            {
                "variant": vid,
                "target": spec.get("target"),
                "title": spec.get("title"),
                "story": spec.get("story"),
                "expect": spec.get("expect"),
            }
        )
    return {"ok": True, "rotation": data.get("rotation") or [], "variants": rows}


def ansible_start(action: str, variant: str, duration: str) -> tuple[int, dict]:
    if action not in ANSIBLE_ACTIONS:
        return 400, {"ok": False, "error": f"action must be one of {', '.join(ANSIBLE_ACTIONS)}"}
    if variant and not VARIANT_RE.match(variant):
        return 400, {"ok": False, "error": "bad variant"}
    if duration and not duration.isdigit():
        return 400, {"ok": False, "error": "duration must be seconds"}
    if not ANSIBLE_SCRIPT.is_file():
        return 500, {"ok": False, "error": f"missing script {ANSIBLE_SCRIPT}"}
    # Debounce double-clicks: one start per action per 20s.
    now = time.time()
    if now - _ansible_last_started.get(action, 0) < 20:
        return 429, {"ok": False, "error": f"{action} already started a moment ago"}
    _ansible_last_started[action] = now
    args = ["bash", str(ANSIBLE_SCRIPT), action]
    if action == "bad" and (variant or duration):
        # positional: variant then duration; an empty variant lets runner.py rotate the catalog
        args.append(variant)
        if duration:
            args.append(duration)
    elif action == "manual" and duration:
        args.append(duration)
    ANSIBLE_LOG.parent.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env.setdefault("LAB_FABRIC_PROFILE", "colocated")
    env["LAB_ACTOR"] = "lab-fault-webhook"
    with ANSIBLE_LOG.open("ab") as log:
        log.write(f"\n[{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}] webhook {' '.join(args[2:])}\n".encode())
        subprocess.Popen(  # noqa: S603 — fixed script path, validated args
            args,
            stdout=log,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            cwd=str(ROOT),
            env=env,
            start_new_session=True,
        )
    _audit_webhook(
        "WARN" if action in {"bad", "manual"} else "INFO",
        "webhook_ansible_trigger",
        f"webhook started ansible action={action} variant={variant or '-'} duration={duration or '-'}",
        action=action,
        variant=variant,
        duration=duration,
        result="accepted",
    )
    return 202, {
        "ok": True,
        "action": action,
        "variant": variant or None,
        "duration": int(duration) if duration else None,
        "started": True,
        "note": "ansible-playbook runs ~20–60s; watch service_name=\"ansible-runner\" in Loki or /v1/ansible/status",
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "lab-fault-webhook/1.1"

    def log_message(self, fmt: str, *args) -> None:  # noqa: A003
        msg = fmt % args
        msg = re.sub(r"([?&]token=)[^&\s]+", r"\1[redacted]", msg, flags=re.I)
        sys.stderr.write("%s - %s\n" % (self.address_string(), msg))

    def _cors(self) -> None:
        origin = self.headers.get("Origin") or ""
        if cors_ok(origin):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type, X-Lab-Fault-Token")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")

    def _json(self, code: int, payload: object) -> None:
        raw = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self._cors()
        self.end_headers()
        self.wfile.write(raw)

    def _redirect(self, url: str) -> None:
        self.send_response(302)
        self.send_header("Location", url)
        self._cors()
        self.end_headers()

    def _html(self, code: int, title: str, body: str) -> None:
        page = (
            "<!doctype html><html><head><meta charset=\"utf-8\">"
            f"<title>{html.escape(title)}</title></head>"
            "<body style=\"font-family:system-ui,sans-serif;max-width:36rem;margin:3rem auto;line-height:1.4\">"
            f"<h1>{html.escape(title)}</h1><p>{html.escape(body)}</p>"
            "<p>Close this tab. The NetBox + Ansible board stays open and already shows the run.</p>"
            "</body></html>"
        ).encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(page)))
        self._cors()
        self.end_headers()
        self.wfile.write(page)

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        qs = urllib.parse.parse_qs(parsed.query)
        if path in ("/healthz", "/health"):
            self._json(200, {"ok": True})
            return
        if not token_ok(extract_token(self)):
            _audit_webhook(
                "WARN",
                "webhook_unauthorized",
                f"401 GET {path} from {self.client_address[0]}",
                client_ip=self.client_address[0],
                method="GET",
                path=path,
                action="reject",
                result="unauthorized",
            )
            self._json(401, {"ok": False, "error": "unauthorized"})
            return
        if path == "/v1/circuits":
            self._json(200, self._list_circuits())
            return
        if path == "/v1/ansible/status":
            self._json(200, ansible_state())
            return
        if path == "/v1/ansible/variants":
            self._json(200, ansible_variants())
            return
        am = re.fullmatch(r"/v1/ansible/([a-z]+)", path)
        if am:
            redirect = (qs.get("redirect") or [""])[0] in ("1", "true", "yes")
            page = (qs.get("page") or [""])[0] in ("1", "true", "yes")
            self._ansible(
                am.group(1),
                (qs.get("variant") or [""])[0].strip(),
                (qs.get("duration") or [""])[0].strip(),
                redirect=redirect,
                page=page,
            )
            return
        m = re.fullmatch(r"/v1/circuits/([A-Z0-9][A-Z0-9_-]{0,47})", path)
        if not m:
            self._json(404, {"ok": False, "error": "not found"})
            return
        circuit = m.group(1)
        action = (qs.get("admin_state") or [""])[0].strip()
        redirect = (qs.get("redirect") or [""])[0] in ("1", "true", "yes")
        if action:
            if not STATE_RE.match(action):
                self._json(400, {"ok": False, "error": "admin_state must be enable|disable"})
                return
            self._mutate(circuit, action, redirect=redirect)
            return
        self._status(circuit)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        if not token_ok(extract_token(self)):
            _audit_webhook(
                "WARN",
                "webhook_unauthorized",
                f"401 POST {path} from {self.client_address[0]}",
                client_ip=self.client_address[0],
                method="POST",
                path=path,
                action="reject",
                result="unauthorized",
            )
            self._json(401, {"ok": False, "error": "unauthorized"})
            return
        length = int(self.headers.get("Content-Length") or "0")
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw.decode() or "{}")
        except json.JSONDecodeError:
            self._json(400, {"ok": False, "error": "invalid json"})
            return
        am = re.fullmatch(r"/v1/ansible/([a-z]+)", path)
        if am:
            self._ansible(
                am.group(1),
                str(body.get("variant") or "").strip(),
                str(body.get("duration") or "").strip(),
                redirect=False,
                page=False,
            )
            return
        m = re.fullmatch(r"/v1/circuits/([A-Z0-9][A-Z0-9_-]{0,47})", path)
        if not m:
            self._json(404, {"ok": False, "error": "not found"})
            return
        action = str(body.get("admin_state") or "").strip()
        if not STATE_RE.match(action):
            self._json(400, {"ok": False, "error": "admin_state must be enable|disable"})
            return
        self._mutate(m.group(1), action, redirect=False)

    def _list_circuits(self) -> dict:
        data = load_catalog()
        rows = []
        for cid, spec in (data.get("circuits") or {}).items():
            code, text = run_fault("status", cid)
            parsed = parse_status(text)
            rows.append(
                {
                    "circuit_id": cid,
                    "description": spec.get("description"),
                    "node": spec.get("node"),
                    "iface": spec.get("iface"),
                    "peer_node": spec.get("peer_node"),
                    "peer_iface": spec.get("peer_iface"),
                    "admin_state": parsed.get("admin_state") if code == 200 else "unknown",
                    "ok": code == 200,
                }
            )
        return {"ok": True, "circuits": rows}

    def _status(self, circuit: str) -> None:
        code, text = run_fault("status", circuit)
        parsed = parse_status(text)
        self._json(
            200 if code == 200 else code,
            {"ok": code == 200, "circuit_id": circuit, **parsed, "raw": text.strip()},
        )

    def _ansible(self, action: str, variant: str, duration: str, *, redirect: bool, page: bool) -> None:
        code, payload = ansible_start(action, variant, duration)
        if redirect and ANSIBLE_DASH_URL and code == 202:
            sep = "&" if "?" in ANSIBLE_DASH_URL else "?"
            self._redirect(f"{ANSIBLE_DASH_URL}{sep}var-flash=ansible-{action}{('-' + variant) if variant else ''}")
            return
        if page:
            titles = {
                "benign": "Golden config started",
                "drift": "Drift check started",
                "bad": "Bad Ansible change started",
                "manual": "CLI edit started",
                "remediate": "Remediation started",
                "restore": "Restore started",
            }
            bodies = {
                "manual": "This is a CLI edit on the box, typed with sr_cli. Ansible did not make this change. Drift-check will flag the device; the port stays up. Golden config puts the NetBox description back in a few minutes.",
                "bad": "Ansible (a third-party tool on the lab host, not a Grafana feature) is applying a change ticket that goes wrong. A port or BGP session goes down. That is a different story from a CLI edit. Grafana shows the result on the NCM board.",
                "restore": "Ansible is re-applying NetBox intent to undo the CLI edit. This is not the remediation of a bad change ticket.",
            }
            if payload.get("ok"):
                extra = f" ({variant})" if variant else ""
                self._html(
                    code,
                    titles.get(action, "Started") + extra,
                    bodies.get(action, "Ansible (a third-party tool running on the lab host, not a Grafana feature) is running it now. A playbook takes about 20–60 seconds. Grafana shows the result on the NCM board."),
                )
            else:
                self._html(code, "Could not start", str(payload.get("error") or "request failed"))
            return
        self._json(code, payload)

    def _mutate(self, circuit: str, action: str, *, redirect: bool) -> None:
        code, text = run_fault(action, circuit)
        parsed = parse_status(text)
        _audit_webhook(
            "WARN" if action == "disable" else "INFO",
            "webhook_circuit_request",
            f"{self.command} /v1/circuits/{circuit} admin_state={action} code={code} from {self.client_address[0]}",
            client_ip=self.client_address[0],
            method=self.command,
            circuit_id=circuit,
            action=action,
            result="ok" if code == 200 else f"http_{code}",
        )
        if redirect and DASH_URL and code == 200:
            sep = "&" if "?" in DASH_URL else "?"
            self._redirect(f"{DASH_URL}{sep}var-flash={action}-{circuit}")
            return
        self._json(
            200 if code == 200 else code,
            {
                "ok": code == 200,
                "circuit_id": circuit,
                "admin_state": parsed.get("admin_state") or action,
                "raw": text.strip(),
            },
        )


def main() -> int:
    if not TOKEN:
        print("LAB_FAULT_TOKEN is required", file=sys.stderr)
        return 2
    if not CATALOG.is_file():
        print(f"missing catalog {CATALOG}", file=sys.stderr)
        return 2
    httpd = ThreadingHTTPServer((BIND, PORT), Handler)
    print(f"lab-fault-webhook listening on {BIND}:{PORT}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
