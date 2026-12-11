#!/usr/bin/env python3
"""Render-only drift check for the colocated migration.

Runs one reconciler pass in APPLY_BACKEND=render against scratch directories. It
renders what Fleet asks for, compares it with the live group files, and prints key
names only (never values). Nothing is applied and nothing is written outside --scratch.

Inputs:
  --sites-json       {site: spec} exported from Fleet (fleet_ctl.py export-sites)
  --listeners-json   [listener dicts] exported from Fleet (optional)
  --secrets-dir      directory with the live group files (holds SNMP secrets, read-only here)
  --live-groups-dir  same directory: the live files that the render is compared against
  --live-listeners-json  live listeners.json (optional; absent = reported as live_missing)
  --scratch          output directory for rendered files (must not be the repo)

Exit 0 when every routing key matches. Exit 1 when any routing key drifts.
"""

import argparse
import json
import os
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
os.environ.setdefault("FLEET_BASE", "https://example.invalid")
os.environ.setdefault("FLEET_INSTANCE_ID", "0")
os.environ.setdefault("FM_TOKEN", "render-check-no-token")
sys.path.insert(0, str(HERE))
import reconciler as R  # noqa: E402

# Keys that decide what each collector scrapes and where it listens. Credential keys are
# expected to differ when the export has none, so they are not in this list.
ROUTING_KEYS = {"GROUP", "SITE", "TARGETS", "METALISTEN_PORT", "TRAP_PORT",
                "DISCOVERY_THREADS", "POLL_INTERVAL_SEC", "DISCOVERY_SOURCE"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sites-json", required=True)
    ap.add_argument("--listeners-json", default="")
    ap.add_argument("--secrets-dir", required=True)
    ap.add_argument("--live-groups-dir", required=True)
    ap.add_argument("--live-listeners-json", default="")
    ap.add_argument("--scratch", required=True)
    args = ap.parse_args(argv)

    scratch = pathlib.Path(args.scratch)
    (scratch / "groups").mkdir(parents=True, exist_ok=True)

    R.STATE_DIR = str(scratch)
    R.SECRETS_DIR = args.secrets_dir
    R.GROUPS_DIR = str(scratch / "groups")
    R.LISTENERS_JSON = str(scratch / "listeners.json")
    R.LIVE_GROUPS_DIR = args.live_groups_dir
    R.LIVE_LISTENERS_JSON = args.live_listeners_json
    R.APPLY_BACKEND = "render"

    sites = json.loads(pathlib.Path(args.sites_json).read_text(encoding="utf-8"))
    listeners = []
    if args.listeners_json:
        listeners = json.loads(pathlib.Path(args.listeners_json).read_text(encoding="utf-8"))

    active = {"ktrans": "", "alloy": "", "failed": None}
    status, _ = R.reconcile_cycle(sites, listeners, {}, active, None)

    print(f"overall: {status['status']}  hold: {status.get('hold', '-')}")
    print(f"port conflicts: {len(status['port_conflicts'])}")
    for c in status["port_conflicts"]:
        print(f"  {c}")
    for name, info in sorted(status["sites"].items()):
        print(f"site {name}: {info['status']}")
    for name, info in sorted(status["listeners"].items()):
        print(f"listener {name}: {info['status']}")
    print(f"listeners drift: {status['listeners_drift']}")

    routing_bad = {}
    for name, d in sorted(status["drift"].items()):
        keys = d.get("changed_keys", [])
        extra = sorted(set(keys) & ROUTING_KEYS)
        other = sorted(set(keys) - ROUTING_KEYS)
        print(f"drift {name}: routing={extra or 'none'} other={other}")
        if extra or d.get("live_missing"):
            routing_bad[name] = extra or ["live file missing"]
    print("RESULT: routing keys match live" if not routing_bad else f"RESULT: routing drift {routing_bad}")
    return 1 if routing_bad or status["port_conflicts"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
