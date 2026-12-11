#!/usr/bin/env python3
"""Upsert (or remove) the snmp_exporter demo pipeline in Fleet Management via gcx.

  python local/scripts/fleet-upsert-snmp-exporter-demo.py [--context networko11ydev] [--dry-run]
  python local/scripts/fleet-upsert-snmp-exporter-demo.py --delete

Matchers lab="network-o11y-demo" and role="network-snmp" are the attributes the lab Alloy sets
in remotecfg (render-alloy-remotecfg.sh). No other collector carries them.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PIPELINE_FILE = ROOT / "fixtures" / "alloy-fleet" / "snmp-exporter-demo.pipeline.alloy"
NAME = "snmp_exporter_demo"
MATCHERS = ['lab="network-o11y-demo"', 'role="network-snmp"']


def gcx(ctx: str, *args: str) -> tuple[int, object]:
    r = subprocess.run(
        ["gcx", "--context", ctx, "--agent", "fleet", *args, "-o", "json"],
        capture_output=True, text=True, encoding="utf-8",
    )
    lines = [ln for ln in r.stdout.splitlines() if not ln.startswith('{"class":"hint"')]
    body = "\n".join(lines).strip()
    try:
        return r.returncode, json.loads(body) if body else None
    except json.JSONDecodeError:
        return r.returncode, body or r.stderr.strip()[:400]


def existing(ctx: str):
    rc, out = gcx(ctx, "pipelines", "list")
    if rc != 0 or not isinstance(out, list):
        raise SystemExit(f"pipelines list failed: {str(out)[:300]}")
    for p in out:
        if (p.get("spec") or {}).get("name") == NAME:
            return p
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--context", default="networko11ydev")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--delete", action="store_true")
    a = ap.parse_args()

    cur = existing(a.context)
    if a.delete:
        if not cur:
            print("nothing to delete")
            return 0
        mname = cur["metadata"]["name"]
        print(f"delete {mname}")
        if a.dry_run:
            return 0
        rc, out = gcx(a.context, "pipelines", "delete", mname)
        print(rc, str(out)[:200])
        return rc

    contents = PIPELINE_FILE.read_text(encoding="utf-8")
    manifest = {
        "apiVersion": "fleet.ext.grafana.app/v1alpha1",
        "kind": "Pipeline",
        "metadata": {"name": cur["metadata"]["name"] if cur else NAME.replace("_", "-")},
        "spec": {
            "name": NAME,
            "configType": "CONFIG_TYPE_ALLOY",
            "contents": contents,
            "matchers": MATCHERS,
            "enabled": True,
        },
    }
    print(f"{'update' if cur else 'create'} {NAME}: {len(contents)} bytes, matchers {MATCHERS}")
    if a.dry_run:
        return 0
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as fh:
        json.dump(manifest, fh)
        path = fh.name
    verb = ["pipelines", "update", manifest["metadata"]["name"]] if cur else ["pipelines", "create"]
    rc, out = gcx(a.context, *verb, "-f", path)
    print(rc, str(out)[:300])
    if rc != 0:
        return rc
    back = existing(a.context)
    # Fleet re-indents River (tabs), so compare with whitespace removed.
    squash = lambda s: "".join(s.split())  # noqa: E731
    ok = bool(back) and squash(back["spec"]["contents"]) == squash(contents) and back["spec"].get("enabled")
    print("read-back matches:", ok, "| matchers:", (back or {}).get("spec", {}).get("matchers"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
