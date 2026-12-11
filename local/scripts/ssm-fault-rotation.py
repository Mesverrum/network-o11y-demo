#!/usr/bin/env python3
"""Install fault-rotation.service on the colocated lab and (re)start it.

Syncs the host checkout to a pushed ref (which also installs the repo unit),
stops the Ansible auto loop (the rotator owns bad-change and CLI-edit timing),
restarts the unit, and prints status. If the Ansible runner image is missing,
runs ansible-demo.sh prep first so the iface_typo / bgp_peer_as / cli-edit
slots can fire.

Needs a valid `aws --profile mvr` session.
"""
from __future__ import annotations

import argparse

import colocated_ssm as ssm

REMOTE = ssm.REMOTE_ROOT


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--ref", default=None, help="git ref to deploy (default main)")
    args = ap.parse_args()
    ssm.sync(args.ref)
    install_out = ssm.send(
        [
            "set -euo pipefail",
            f"cd {REMOTE}/local",
            "export LAB_FABRIC_PROFILE=colocated COLLECTOR_RUNTIME=k3s",
            "bash scripts/ansible-demo.sh loop-stop || true",
            "if docker image inspect srl-local/ansible-runner >/dev/null 2>&1; then echo 'ansible-runner image present'; else echo 'ANSIBLE_IMAGE_MISSING'; fi",
        ],
        180,
        "install",
    )
    if "ANSIBLE_IMAGE_MISSING" in install_out:
        ssm.send(
            [
                "set -euo pipefail",
                f"cd {REMOTE}/local",
                "export LAB_FABRIC_PROFILE=colocated COLLECTOR_RUNTIME=k3s",
                "bash scripts/ansible-demo.sh prep",
            ],
            1500,
            "prep",
        )
    ssm.send(
        [
            "set -euo pipefail",
            "systemctl enable fault-rotation.service",
            "systemctl restart fault-rotation.service",
            "sleep 20",
            "systemctl is-active fault-rotation.service",
            "systemctl --no-pager --full status fault-rotation.service || true",
            f"cd {REMOTE}/local",
            "python3 scripts/fault-rotation.py status || true",
            "echo '--- journal ---'",
            "journalctl -u fault-rotation.service -n 40 --no-pager || true",
        ],
        180,
        "start",
        tail=8000,
    )


if __name__ == "__main__":
    main()
