#!/usr/bin/env python3
"""Inject or clear the webinar Clos fault on colocated EC2 (leaf1 ethernet-1/1).

Runs the script already in the host checkout. Pass --sync to move the host to
a pushed ref first (ssm-sync-colocated-git.py does the same on its own).
"""
from __future__ import annotations

import argparse

import colocated_ssm as ssm

REL = "local/scripts/workshop-inject-fault.sh"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("start", "stop", "status"))
    parser.add_argument("--sync", action="store_true", help="git sync the host before running")
    parser.add_argument("--ref", default=None, help="git ref for --sync (default main)")
    args = parser.parse_args()
    if args.sync:
        ssm.sync(args.ref)
    ssm.send(
        ["set -euo pipefail", f'bash "{ssm.REMOTE_ROOT}/{REL}" {args.action}'],
        120,
        args.action,
    )


if __name__ == "__main__":
    main()
