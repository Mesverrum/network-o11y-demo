#!/usr/bin/env python3
"""Folder RBAC on the MetroNet workshop stack.

Master folders (Network Observability, EVV Lab Network): Admin for Marc,
Anas, and the gcx service account. Workshop logins are Org Admin, so these
folder ACLs do not constrain them. The org Editor role is not granted.

Attendee folders: one per login in ATTENDEES. Editors are that user and Anas.
Marc can view. Re-run after people accept invites; this script does not invent
accounts.

Usage:
  python local/scripts/provision-evvlab-folder-rbac.py
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
ENV_PATH = ROOT / "local" / ".env"

MARC = 88  # f7f5486ffb4ed76f9c16fa4ef03b8d35@workshop.internal
ANAS = 90  # anas.milhem@grafana.com
GCX_SA = 89  # sa-1-netterfield-gcx, keeps the provision token able to repair this

VIEW = 1
EDIT = 2
ADMIN = 4

MASTERS = ("network-observability", "evvlab-network")
MASTER_DASHBOARDS = (
    "ktranslate-architecture",
    "ktranslate-health",
    "ktranslate-flow-summary",
    "ktranslate-device-summary",
    "ktranslate-device-details",
    "evv-alert-inhibition",
    "evv-access-enrichment",
)

# Created on first Keycloak sign-in.
# user02 (id 88, baef86user02459) is Marc. user01 (id 91, baef86user01792) is Megan.
# Workshop logins are Org Admin (generic_oauth roleAttributePath is the
# literal Admin). Org Admin ignores these folder ACLs. That is accepted:
# the room needs Save as and the alert pages, and more logins keep arriving.
ATTENDEES: list[dict[str, int | str]] = [
    {"userId": 91, "uid": "attendee-user01", "title": "Network Observability — user01"},
    {"userId": 88, "uid": "attendee-user02", "title": "Network Observability — user02"},
    {"userId": 92, "uid": "attendee-user03", "title": "Network Observability — user03"},
    {"userId": 93, "uid": "attendee-user04", "title": "Network Observability — user04"},
    {"userId": 94, "uid": "attendee-user05", "title": "Network Observability — user05"},
    {"userId": 95, "uid": "attendee-user06", "title": "Network Observability — user06"},
    {"userId": 96, "uid": "attendee-user07", "title": "Network Observability — user07"},
    {"userId": 97, "uid": "attendee-user08", "title": "Network Observability — user08"},
    {"userId": 98, "uid": "attendee-user09", "title": "Network Observability — user09"},
    {"userId": 99, "uid": "attendee-user10", "title": "Network Observability — user10"},
]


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
        base.rstrip("/") + path,
        data=data,
        method=method,
        headers={
            "Authorization": "Bearer " + token,
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw) if raw else None
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = {"raw": raw[:500]}
        return exc.code, payload


def set_permissions(base: str, token: str, uid: str, items: list[dict[str, Any]]) -> None:
    code, payload = request(base, token, "POST", f"/api/folders/{uid}/permissions", {"items": items})
    if code not in (200, 202):
        raise RuntimeError(f"permissions {uid} {code} {payload}")
    code, after = request(base, token, "GET", f"/api/folders/{uid}/permissions")
    if code != 200 or not isinstance(after, list):
        raise RuntimeError(f"readback {uid} {code} {after}")
    print(uid)
    for item in after:
        who = item.get("userLogin") or item.get("role") or item.get("userId")
        print(f"  {who} {item.get('permissionName')}")


def ensure_folder(base: str, token: str, uid: str, title: str) -> None:
    code, existing = request(base, token, "GET", f"/api/folders/{uid}")
    if code == 200:
        if existing.get("title") != title:
            code, payload = request(base, token, "PUT", f"/api/folders/{uid}", {"title": title, "overwrite": True})
            if code not in (200, 202):
                raise RuntimeError(f"rename {uid} {code} {payload}")
        return
    if code != 404:
        raise RuntimeError(f"get folder {uid} {code} {existing}")
    code, payload = request(base, token, "POST", "/api/folders", {"uid": uid, "title": title})
    if code not in (200, 202):
        raise RuntimeError(f"create {uid} {code} {payload}")


def main() -> None:
    env = load_env()
    base = env["TMO_WORKSHOP_URL"]
    token = env["TMO_WORKSHOP_GCX_TOKEN"]
    master_items = [
        {"userId": MARC, "permission": ADMIN},
        {"userId": ANAS, "permission": ADMIN},
        {"userId": GCX_SA, "permission": ADMIN},
        {"role": "Viewer", "permission": VIEW},
    ]
    for uid in MASTERS:
        set_permissions(base, token, uid, master_items)
    for uid in MASTER_DASHBOARDS:
        code, items = request(base, token, "GET", f"/api/dashboards/uid/{uid}/permissions")
        if code != 200 or not isinstance(items, list):
            print("dash", uid, code)
            continue
        own = [item for item in items if not item.get("inherited")]
        editors = [item for item in own if item.get("role") == "Editor" or item.get("permission") == EDIT]
        if not own:
            print("dash", uid, "inherits folder")
            continue
        if not editors:
            print("dash", uid, "own perms", len(own))
            continue
        code, payload = request(
            base, token, "POST", f"/api/dashboards/uid/{uid}/permissions", {"items": master_items}
        )
        print("dash", uid, "cleared editor override", code, payload if code not in (200, 202) else "ok")

    for spec in ATTENDEES:
        user_id = int(spec["userId"])
        title = str(spec["title"])
        uid = str(spec["uid"])
        ensure_folder(base, token, uid, title)
        items = [
            {"userId": user_id, "permission": EDIT},
            {"userId": ANAS, "permission": EDIT},
            {"userId": GCX_SA, "permission": ADMIN},
        ]
        if user_id != MARC:
            items.append({"userId": MARC, "permission": VIEW})
        set_permissions(base, token, uid, items)


if __name__ == "__main__":
    main()
