#!/usr/bin/env python3
"""Sync the colocated EC2 checkout to a pushed ref and run a NetBox + Ansible demo action there.

  python3 local/scripts/ssm-ansible-demo.py prep           # JSON-RPC, runner image, NetBox IPs, inventory
  python3 local/scripts/ssm-ansible-demo.py benign
  python3 local/scripts/ssm-ansible-demo.py drift
  python3 local/scripts/ssm-ansible-demo.py bad [iface_typo|bgp_peer_as] [duration_s]
  python3 local/scripts/ssm-ansible-demo.py manual [duration_s]
  python3 local/scripts/ssm-ansible-demo.py remediate
  python3 local/scripts/ssm-ansible-demo.py restore
  python3 local/scripts/ssm-ansible-demo.py loop-start|loop-stop|loop-status|status
  python3 local/scripts/ssm-ansible-demo.py --no-sync status

Needs a valid `aws --profile mvr` SSO session (prompt first; `aws sso login --profile mvr --use-device-code`).
"""
from __future__ import annotations

import argparse

import colocated_ssm as ssm

REMOTE = ssm.REMOTE_ROOT
TIMEOUTS = {"prep": 1500, "image": 1200, "benign": 400, "remediate": 400, "restore": 400, "drift": 400, "bad": 400, "manual": 180}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", nargs="?", default="status")
    parser.add_argument("args", nargs="*")
    parser.add_argument("--no-sync", action="store_true", help="skip git sync")
    parser.add_argument("--ref", default=None, help="git ref to deploy (default main)")
    ns = parser.parse_args()

    if not ns.no_sync:
        ssm.sync(ns.ref)
        # The fault webhook serves /v1/ansible/*; pick up new code after a sync.
        ssm.send(
            [
                "if systemctl is-enabled lab-fault-webhook >/dev/null 2>&1; then systemctl restart lab-fault-webhook && echo 'lab-fault-webhook restarted'; fi",
            ],
            60,
            "webhook-restart",
        )

    extra = " ".join(ns.args)
    ssm.send(
        [
            "set -euo pipefail",
            f"cd {REMOTE}/local",
            "export LAB_FABRIC_PROFILE=colocated COLLECTOR_RUNTIME=k3s",
            f"bash scripts/ansible-demo.sh {ns.action} {extra}".rstrip(),
        ],
        TIMEOUTS.get(ns.action, 300),
        ns.action,
        tail=6000,
    )


if __name__ == "__main__":
    main()
