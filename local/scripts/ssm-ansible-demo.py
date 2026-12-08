#!/usr/bin/env python3
"""Sync the NetBox + Ansible demo to the colocated EC2 host and run an action there.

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
import base64
import json
import os
import pathlib
import subprocess
import time

IID = "i-0639d827b3ecf3b82"
REPO = pathlib.Path(__file__).resolve().parents[2]
REMOTE = "/opt/network-o11y-demo"
FILES = [
    "local/ansible/Dockerfile",
    "local/ansible/ansible.cfg",
    "local/ansible/runner.py",
    "local/ansible/inventory/netbox.yml",
    "local/ansible/inventory/group_vars/all.yml",
    "local/ansible/vars/golden.yml",
    "local/ansible/vars/bad-changes.json",
    "local/ansible/vars/manual-edits.json",
    "local/ansible/tasks/intent.yml",
    "local/ansible/playbooks/golden-config.yml",
    "local/ansible/playbooks/drift-check.yml",
    "local/ansible/playbooks/bad-change.yml",
    "local/scripts/ansible-demo.sh",
    "local/scripts/update-netbox-mgmt-ips.py",
    "local/scripts/lab_env.py",
    "local/scripts/fabric-nodes.sh",
    "local/scripts/lab-fault-webhook.py",
    "local/scripts/lab-telemetry-emit.py",
    "local/scripts/lab-log.sh",
]
TIMEOUTS = {"prep": 1500, "image": 1200, "benign": 400, "remediate": 400, "restore": 400, "drift": 400, "bad": 400, "manual": 180}


def aws(*args: str, timeout: int | None = None) -> str:
    # SSM output includes Ansible diffs ("→"). The Windows AWS CLI inherits cp1252 and
    # dies with UnicodeEncodeError unless Python is forced onto UTF-8.
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return subprocess.check_output(
        ["aws", "--profile", "mvr", "--region", "us-east-1", *args],
        text=True,
        timeout=timeout,
        encoding="utf-8",
        errors="replace",
        env=env,
    )


def send(commands: list[str], timeout: int, label: str) -> str:
    params_path = REPO / "local" / f".ssm-ansible-demo-{label}.json"
    params_path.write_text(json.dumps({"commands": commands}), encoding="utf-8")
    cmd_id = aws(
        "ssm", "send-command",
        "--instance-ids", IID,
        "--document-name", "AWS-RunShellScript",
        "--timeout-seconds", str(timeout),
        "--parameters", f"file://{params_path.as_posix()}",
        "--query", "Command.CommandId",
        "--output", "text",
    ).strip()
    print(f"{label}: command {cmd_id}", flush=True)
    out_path = REPO / "local" / ".ssm-ansible-demo-out.txt"
    deadline = time.time() + timeout + 60
    while time.time() < deadline:
        inv = json.loads(
            aws("ssm", "get-command-invocation", "--command-id", cmd_id, "--instance-id", IID, "--output", "json")
        )
        status = inv.get("Status")
        stdout = inv.get("StandardOutputContent") or ""
        stderr = inv.get("StandardErrorContent") or ""
        out_path.write_text(stdout + "\n--- stderr ---\n" + stderr, encoding="utf-8")
        if status in {"Success", "Failed", "Cancelled", "TimedOut"}:
            print(stdout[-6000:] if stdout else "(no stdout)")
            if stderr:
                print("STDERR:", stderr[-3000:])
            if status != "Success":
                raise SystemExit(f"{label}: SSM {status}")
            return stdout
        time.sleep(5)
    raise SystemExit(f"{label}: timed out waiting for SSM")


def sync_commands(files: list[str]) -> list[str]:
    cmds = ["set -euo pipefail"]
    for rel in files:
        src = REPO / rel
        if not src.is_file():
            raise SystemExit(f"missing {src}")
        dest = f"{REMOTE}/{rel}"
        b64 = base64.b64encode(src.read_bytes()).decode()
        cmds += [
            f'mkdir -p "$(dirname "{dest}")"',
            f'echo {b64} | base64 -d > "{dest}"',
            f"sed -i 's/\\r$//' \"{dest}\" || true",
        ]
        if rel.endswith((".sh", ".py")):
            cmds.append(f'chmod +x "{dest}"')
    # Restart the fault webhook if it is installed so the new /v1/ansible routes are live.
    cmds += [
        "if systemctl list-unit-files lab-fault-webhook.service >/dev/null 2>&1 && systemctl is-enabled lab-fault-webhook >/dev/null 2>&1; then systemctl restart lab-fault-webhook && echo 'lab-fault-webhook restarted'; fi",
        f"echo synced {len(files)} files",
    ]
    return cmds


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", nargs="?", default="status")
    parser.add_argument("args", nargs="*")
    parser.add_argument("--no-sync", action="store_true", help="skip file sync")
    ns = parser.parse_args()

    if not ns.no_sync:
        # Two batches keep each SSM parameter payload comfortably small.
        half = len(FILES) // 2
        send(sync_commands(FILES[:half]), 180, "sync-1")
        send(sync_commands(FILES[half:]), 180, "sync-2")

    extra = " ".join(ns.args)
    send(
        [
            "set -euo pipefail",
            f"cd {REMOTE}/local",
            "export LAB_FABRIC_PROFILE=colocated COLLECTOR_RUNTIME=k3s",
            f"bash scripts/ansible-demo.sh {ns.action} {extra}".rstrip(),
        ],
        TIMEOUTS.get(ns.action, 300),
        ns.action,
    )


if __name__ == "__main__":
    main()
