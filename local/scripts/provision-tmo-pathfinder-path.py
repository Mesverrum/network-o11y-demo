#!/usr/bin/env python3
"""Publish the afternoon Pathfinder path on the Metronet workshop stack.

Does not touch Anas's morning guides (metronet-m* / metronet-network-makeover-lj).

Usage:
  python local/scripts/provision-tmo-pathfinder-path.py
  python local/scripts/provision-tmo-pathfinder-path.py --status draft
"""
from __future__ import annotations

import argparse
import json
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "docs" / "pathfinder" / "metronet-afternoon-ops-lj"
ENV_PATH = ROOT / "local" / ".env"
API_GROUP = "pathfinderbackend.ext.grafana.app/v1alpha1"
MANAGED_BY = "pathfinderbackend.ext.grafana.app/managed-by"
MANAGED_VALUE = "provision-tmo-pathfinder-path.py"
SOURCE_KEY = "pathfinderbackend.ext.grafana.app/source-package"

TYPED_MANIFEST = {
    "type",
    "repository",
    "description",
    "milestones",
    "author",
    "category",
    "depends",
    "additionalFields",
}


def load_env() -> dict[str, str]:
    env: dict[str, str] = {}
    for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        env[key.strip()] = value.strip().strip('"').strip("'")
    return env


def req(url: str, token: str, method: str = "GET", body=None):
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as resp:
            raw = resp.read()
            return resp.status, json.loads(raw) if raw else None
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            parsed = raw.decode("utf-8", "replace")[:800]
        raise RuntimeError(f"{exc.code} {method} {url}: {parsed}") from exc


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def build_manifest(manifest: dict) -> dict:
    extra = {k: v for k, v in manifest.items() if k not in TYPED_MANIFEST and k not in {"id", "schemaVersion", "language"}}
    author = manifest.get("author") or {}
    typed_author = {k: v for k, v in author.items() if k in {"name", "team"} and v}
    out: dict = {"type": manifest["type"]}
    if manifest.get("repository"):
        out["repository"] = manifest["repository"]
    if manifest.get("description"):
        out["description"] = manifest["description"]
    if manifest.get("category"):
        out["category"] = manifest["category"]
    if typed_author:
        out["author"] = typed_author
    if manifest.get("type") in {"path", "journey"} and manifest.get("milestones"):
        out["milestones"] = list(manifest["milestones"])
    if extra:
        out["additionalFields"] = extra
    return out


def build_spec(dir_path: Path, status: str) -> dict:
    content = load_json(dir_path / "content.json")
    manifest = load_json(dir_path / "manifest.json")
    if content["id"] != manifest["id"]:
        raise SystemExit(f"id mismatch in {dir_path}")
    return {
        "id": content["id"],
        "title": content["title"],
        "schemaVersion": content.get("schemaVersion") or "1.0.0",
        "status": status,
        "blocks": content["blocks"],
        "manifest": build_manifest(manifest),
    }


def upsert(base: str, ns: str, token: str, spec: dict, source_package: str) -> str:
    name = spec["id"]
    url = f"{base}/apis/{API_GROUP}/namespaces/{ns}/interactiveguides/{name}"
    collection = f"{base}/apis/{API_GROUP}/namespaces/{ns}/interactiveguides"
    annotations = {MANAGED_BY: MANAGED_VALUE, SOURCE_KEY: source_package}
    try:
        code, existing = req(url, token)
    except RuntimeError as exc:
        if not str(exc).startswith("404 "):
            raise
        code, existing = 404, None
    if code == 200 and isinstance(existing, dict):
        live_ann = (existing.get("metadata") or {}).get("annotations") or {}
        owner = live_ann.get(MANAGED_BY)
        if owner not in {None, "", MANAGED_VALUE}:
            raise SystemExit(f"refusing to overwrite {name}: managed by {owner}")
        envelope = {
            "apiVersion": API_GROUP,
            "kind": "InteractiveGuide",
            "metadata": {
                "name": name,
                "namespace": ns,
                "resourceVersion": existing["metadata"]["resourceVersion"],
                "annotations": {**live_ann, **annotations},
            },
            "spec": spec,
        }
        req(url, token, method="PUT", body=envelope)
        return "updated"
    envelope = {
        "apiVersion": API_GROUP,
        "kind": "InteractiveGuide",
        "metadata": {"name": name, "namespace": ns, "annotations": annotations},
        "spec": spec,
    }
    req(collection, token, method="POST", body=envelope)
    return "created"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--status", choices=("draft", "published"), default="published")
    args = parser.parse_args()
    env = load_env()
    base = env["TMO_WORKSHOP_URL"].rstrip("/")
    token = env["TMO_WORKSHOP_GCX_TOKEN"]
    _, settings = req(f"{base}/api/frontend/settings", token)
    ns = (settings or {}).get("namespace")
    if not ns:
        raise SystemExit("could not read stack namespace")
    root = load_json(PACKAGE / "manifest.json")
    pkg_id = root["id"]
    milestone_ids = list(root["milestones"])
    by_id = {}
    for child in PACKAGE.iterdir():
        if child.is_dir() and (child / "manifest.json").exists():
            by_id[load_json(child / "manifest.json")["id"]] = child
    missing = [mid for mid in milestone_ids if mid not in by_id]
    if missing:
        raise SystemExit(f"missing milestones {missing}")
    print(f"stack {base} namespace {ns} status {args.status}")
    for mid in milestone_ids:
        action = upsert(base, ns, token, build_spec(by_id[mid], args.status), pkg_id)
        print(f"  milestone {mid} {action}")
    action = upsert(base, ns, token, build_spec(PACKAGE, args.status), pkg_id)
    print(f"  path {pkg_id} {action}")
    _, live = req(f"{base}/apis/{API_GROUP}/namespaces/{ns}/interactiveguides/{pkg_id}", token)
    got = ((live or {}).get("spec") or {}).get("manifest", {}).get("milestones")
    if got != milestone_ids:
        raise SystemExit(f"milestones did not stick: {got}")
    print(f"open {base}/?doc=api:{pkg_id}")


if __name__ == "__main__":
    main()
