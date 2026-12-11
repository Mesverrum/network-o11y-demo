"""Install the NetBox Labs Grafana plugin on networko11ydev and point it at the lab NetBox.

Uses GRAFANA_URL_2 / GRAFANA_TOKEN_2 and NETBOX_TOKEN from local/.env.
Prints status only, never a token.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ENV_PATH = ROOT / "local" / ".env"
NB_URL = "http://network-o11y-netbox-ui-383fcaf9622d867c.elb.us-east-1.amazonaws.com:8000"
PLUGIN = "netboxlabs-netbox-datasource"
DS_UID = "netbox"
DS_NAME = "NetBox"


def load_env() -> dict[str, str]:
    env: dict[str, str] = {}
    for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        env[key] = value.strip().strip('"').strip("'")
    missing = [key for key in ("GRAFANA_URL_2", "GRAFANA_TOKEN_2", "NETBOX_TOKEN") if not env.get(key)]
    if missing:
        raise SystemExit("missing " + ", ".join(missing))
    return env


def call(env: dict[str, str], method: str, path: str, body: dict | None = None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(
        env["GRAFANA_URL_2"].rstrip("/") + path,
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {env['GRAFANA_TOKEN_2']}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            raw = resp.read().decode()
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode(errors="replace")
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = {"raw": raw[:400]}
        return exc.code, payload


def latest_version() -> str:
    req = urllib.request.Request(
        f"https://grafana.com/api/plugins/{PLUGIN}/versions",
        headers={"User-Agent": "netbox-onramp", "Accept": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        items = json.loads(resp.read().decode())
    if isinstance(items, dict):
        items = items.get("items") or []
    for item in items:
        if isinstance(item, dict) and item.get("version"):
            return str(item["version"])
    raise SystemExit("could not read a plugin version from grafana.com")


def install(env: dict[str, str], version: str) -> None:
    code, settings = call(env, "GET", f"/api/plugins/{PLUGIN}/settings")
    if code != 200:
        code, out = call(env, "POST", f"/api/plugins/{PLUGIN}/install", {"version": version})
        if code not in (200, 201):
            message = out.get("message") if isinstance(out, dict) else out
            raise SystemExit(f"plugin install HTTP {code}: {message}")
        print(f"installed {PLUGIN} {version}")
        code, settings = call(env, "GET", f"/api/plugins/{PLUGIN}/settings")
    if isinstance(settings, dict) and settings.get("enabled"):
        print("plugin enabled")
        return
    code, out = call(env, "POST", f"/api/plugins/{PLUGIN}/settings", {"enabled": True, "pinned": True, "jsonData": {}})
    if code not in (200, 201):
        message = out.get("message") if isinstance(out, dict) else out
        raise SystemExit(f"plugin enable HTTP {code}: {message}")
    print("plugin enabled")


def upsert(env: dict[str, str]) -> None:
    payload = {
        "uid": DS_UID,
        "name": DS_NAME,
        "type": PLUGIN,
        "access": "proxy",
        "jsonData": {"url": NB_URL, "publicUrl": NB_URL},
        "secureJsonData": {"apiToken": env["NETBOX_TOKEN"]},
    }
    code, existing = call(env, "GET", f"/api/datasources/uid/{DS_UID}")
    if code == 200 and isinstance(existing, dict) and existing.get("id"):
        payload["id"] = existing["id"]
        payload["version"] = existing.get("version")
        code, out = call(env, "PUT", f"/api/datasources/{existing['id']}", payload)
        action = "updated"
    else:
        code, out = call(env, "POST", "/api/datasources", payload)
        action = "created"
    if code not in (200, 201):
        message = out.get("message") if isinstance(out, dict) else out
        raise SystemExit(f"datasource {action} HTTP {code}: {message}")
    print(f"{action} datasource uid={DS_UID}")


def health(env: dict[str, str]) -> None:
    import time

    last = ""
    for _ in range(8):
        code, out = call(env, "GET", f"/api/datasources/uid/{DS_UID}/health")
        if isinstance(out, dict) and code == 200 and out.get("status") == "OK":
            print(f"health status={out.get('status')} message={out.get('message')}")
            return
        last = f"HTTP {code}: {out.get('message') if isinstance(out, dict) else out}"
        time.sleep(8)
    raise SystemExit(f"health failed: {last}")


def main() -> None:
    env = load_env()
    version = latest_version()
    print(f"catalog version={version}")
    install(env, version)
    upsert(env)
    health(env)


if __name__ == "__main__":
    main()
