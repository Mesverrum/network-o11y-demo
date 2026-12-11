#!/usr/bin/env python3
"""Grant workshop viewers read access to notification policies.

The policies page calls the legacy Alertmanager config endpoint, which Grafana
13 gates with alert.notifications.config-history:read (Admin only). A team
holds that one read action. Write stays off.

Usage:
  python local/scripts/provision-evvlab-notif-policy-read.py
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ENV = Path(__file__).resolve().parents[1] / ".env"
TEAM_NAME = "Workshop attendees"
ROLE_UID = "workshopNotifPoliciesRead"
ROLE_NAME = "custom:workshop:notif-policies:reader"
ACTION = "alert.notifications.config-history:read"
# Keycloak workshop logins. They are Org Admin now; this team still covers a
# Viewer if one is added without the SSO map. 88 is Marc, 91 is Megan.
USER_IDS = (88, 91, 92, 93, 94, 95, 96, 97, 98, 99)


def load_env() -> dict[str, str]:
    env: dict[str, str] = {}
    for line in ENV.read_text(encoding="utf-8").splitlines():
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
            payload = {"raw": raw[:400]}
        return exc.code, payload


def ensure_team(base: str, token: str) -> int:
    code, payload = request(base, token, "GET", "/api/teams/search?query=" + TEAM_NAME.replace(" ", "%20"))
    if code == 200 and isinstance(payload, dict):
        for team in payload.get("teams") or []:
            if team.get("name") == TEAM_NAME:
                print("team", team.get("id"), TEAM_NAME)
                return int(team["id"])
    code, payload = request(base, token, "POST", "/api/teams", {"name": TEAM_NAME})
    if code not in (200, 201) or not isinstance(payload, dict):
        raise SystemExit(f"create team {code} {payload}")
    print("team", payload.get("teamId"), "created")
    return int(payload["teamId"])


def ensure_members(base: str, token: str, team_id: int) -> None:
    for user_id in USER_IDS:
        code, payload = request(base, token, "POST", f"/api/teams/{team_id}/members", {"userId": user_id})
        if code in (200, 201):
            print("member", user_id, "added")
        elif code == 409 or (isinstance(payload, dict) and "already" in json.dumps(payload).lower()):
            print("member", user_id, "already")
        else:
            raise SystemExit(f"member {user_id} {code} {payload}")


def ensure_role(base: str, token: str) -> str:
    body = {
        "uid": ROLE_UID,
        "name": ROLE_NAME,
        "displayName": "Workshop notification policies reader",
        "description": "Read notification policies. Does not grant edit.",
        "group": "custom",
        "hidden": False,
        "version": 1,
        "permissions": [{"action": ACTION}],
    }
    code, payload = request(base, token, "GET", f"/api/access-control/roles/{ROLE_UID}")
    if code == 200 and isinstance(payload, dict):
        body["version"] = int(payload.get("version") or 1) + 1
        code, payload = request(base, token, "PUT", f"/api/access-control/roles/{ROLE_UID}", body)
        if code not in (200, 202):
            raise SystemExit(f"update role {code} {payload}")
        print("role", ROLE_UID, "updated")
        return str(payload.get("uid") or ROLE_UID)
    code, payload = request(base, token, "POST", "/api/access-control/roles", body)
    if code not in (200, 201) or not isinstance(payload, dict):
        raise SystemExit(f"create role {code} {payload}")
    print("role", payload.get("uid"), "created")
    return str(payload.get("uid") or ROLE_UID)


def assign_role(base: str, token: str, team_id: int, role_uid: str) -> None:
    code, payload = request(
        base, token, "POST", f"/api/access-control/teams/{team_id}/roles", {"roleUid": role_uid}
    )
    if code in (200, 201):
        print("assigned", role_uid, "to team", team_id)
        return
    text = json.dumps(payload).lower() if payload is not None else ""
    if code == 409 or "already" in text:
        print("assigned", role_uid, "already")
        return
    code, payload = request(
        base, token, "PUT", f"/api/access-control/teams/{team_id}/roles/{role_uid}", {}
    )
    if code not in (200, 201, 202):
        raise SystemExit(f"assign role {code} {payload}")
    print("assigned", role_uid, "via put")


def main() -> None:
    env = load_env()
    base = env["TMO_WORKSHOP_URL"]
    token = env["TMO_WORKSHOP_GCX_TOKEN"]
    team_id = ensure_team(base, token)
    ensure_members(base, token, team_id)
    role_uid = ensure_role(base, token)
    assign_role(base, token, team_id, role_uid)


if __name__ == "__main__":
    main()
