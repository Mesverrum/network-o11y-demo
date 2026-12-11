#!/usr/bin/env python3
"""Upsert the ktranslate dashboard skill pair into the TMO workshop Assistant.

Does not upload the Alloy pair. Those PromQL rules do not belong on the
ktranslate boards in this stack.

Usage:
  python local/scripts/provision-ktranslate-dashboard-skills.py
"""
from __future__ import annotations

import hashlib
import json
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
LOCAL = ROOT / "local"
ENV_PATH = LOCAL / ".env"
API = "/api/plugins/grafana-assistant-app/resources/api/v1"
SKILLS = {
    "Network Dashboard — Design Patterns": ROOT / "docs" / "grafana-network-dashboard-design-patterns.md",
    "Network Dashboard — Expanding for New Hardware": ROOT / "docs" / "grafana-network-dashboard-expand-hardware.md",
}


def load_env() -> dict[str, str]:
    env: dict[str, str] = {}
    for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        env[key.strip()] = value.strip().strip('"').strip("'")
    return env


def request(base: str, token: str, method: str, path: str, body: dict | None = None) -> tuple[int, Any]:
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        base.rstrip("/") + API + path,
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw) if raw else None
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = {"raw": raw[:800]}
        return exc.code, payload


def skills_of(payload: Any) -> list[dict[str, Any]]:
    data = payload.get("data") if isinstance(payload, dict) and "data" in payload else payload
    if isinstance(data, dict):
        rows = data.get("skills", [])
    else:
        rows = data
    if not isinstance(rows, list):
        raise RuntimeError(f"unexpected skills response: {payload}")
    return [row for row in rows if isinstance(row, dict)]


def main() -> None:
    env = load_env()
    base = env["TMO_WORKSHOP_URL"]
    token = env["TMO_WORKSHOP_GCX_TOKEN"]
    code, payload = request(base, token, "GET", "/skills?scope=tenant&limit=100")
    if code != 200:
        raise SystemExit(f"list skills failed HTTP {code}: {payload}")
    existing = {str(skill.get("name")): skill for skill in skills_of(payload)}
    print("existing", sorted(existing))

    for name, path in SKILLS.items():
        body = path.read_text(encoding="utf-8")
        size = len(body.encode("utf-8"))
        if size > 65535:
            raise SystemExit(f"{path.name} is {size} bytes; limit is 65535")
        digest = hashlib.sha256(body.encode("utf-8")).hexdigest()[:12]
        payload_body = {
            "name": name,
            "body": body,
            "scope": "tenant",
            "includeInKnowledgebase": True,
        }
        current = existing.get(name)
        if current:
            skill_id = current.get("id")
            if not skill_id:
                raise SystemExit(f"existing {name} has no id")
            code, result = request(base, token, "PUT", "/skills/" + urllib.parse.quote(str(skill_id)), payload_body)
            action = "updated"
        else:
            code, result = request(base, token, "POST", "/skills", payload_body)
            action = "created"
        if code not in (200, 201):
            raise SystemExit(f"{action} {name} failed HTTP {code}: {result}")
        print(f"{action} {name} bytes={size} sha256={digest}")

    code, payload = request(base, token, "GET", "/skills?scope=tenant&limit=100")
    names = {str(skill.get("name")) for skill in skills_of(payload)}
    missing = set(SKILLS) - names
    if missing:
        raise SystemExit(f"verification missing {sorted(missing)}")
    print(f"verified {len(SKILLS)} ktranslate dashboard skills")


if __name__ == "__main__":
    main()
