#!/usr/bin/env python3
"""Install fault-rotation.service on the colocated lab and start it.

Syncs the rotator and the scripts it calls, stops the Ansible auto loop
(the rotator owns bad-change and CLI-edit timing), enables the unit, and
prints status. If the Ansible runner image is missing, runs ansible-demo.sh
prep first so the iface_typo / bgp_peer_as / cli-edit slots can fire.

Needs a valid `aws --profile mvr` session.
"""
from __future__ import annotations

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
    "local/scripts/fault-rotation.py",
    "local/scripts/fault-rotation.sh",
    "local/scripts/fault-rotation.service",
    "local/scripts/workshop-inject-fault.sh",
    "local/scripts/lab-circuit-fault.sh",
    "local/scripts/events-loop.sh",
    "local/scripts/emit-events.sh",
    "local/scripts/join-fault.sh",
    "local/scripts/trap-gen.sh",
    "local/scripts/post-telemetry-config.sh",
    "local/scripts/lab-telemetry-emit.py",
    "local/scripts/lab-log.sh",
    "local/fixtures/lab-circuits.json",
]


def aws(*args: str, timeout: int | None = None) -> str:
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
    params_path = REPO / "local" / f".ssm-fault-rotation-{label}.json"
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
    deadline = time.time() + timeout + 90
    while time.time() < deadline:
        inv = json.loads(
            aws(
                "ssm", "get-command-invocation",
                "--command-id", cmd_id,
                "--instance-id", IID,
                "--output", "json",
            )
        )
        status = inv.get("Status")
        stdout = inv.get("StandardOutputContent") or ""
        stderr = inv.get("StandardErrorContent") or ""
        if status in {"Success", "Failed", "Cancelled", "TimedOut"}:
            print(stdout[-8000:] if stdout else "(no stdout)")
            if stderr:
                print("STDERR:", stderr[-3000:])
            if status != "Success":
                raise SystemExit(f"{label}: SSM {status}")
            return stdout
        time.sleep(5)
    raise SystemExit(f"{label}: timed out waiting for SSM")


def sync_commands_for(files: list[str]) -> list[str]:
    cmds = ["set -euo pipefail"]
    for rel in files:
        src = REPO / rel
        if not src.is_file():
            raise SystemExit(f"missing {src}")
        dest = f"{REMOTE}/{rel}"
        b64 = base64.b64encode(src.read_bytes()).decode()
        cmds += [
            f'mkdir -p "$(dirname "{dest}")"',
            f"echo {b64} | base64 -d > \"{dest}\"",
            f"sed -i 's/\\r$//' \"{dest}\" || true",
        ]
        if rel.endswith((".sh", ".py")):
            cmds.append(f'chmod +x "{dest}"')
    cmds.append(f"echo synced {len(files)} files")
    return cmds


def main() -> None:
    half = (len(FILES) + 1) // 2
    send(sync_commands_for(FILES[:half]), 180, "sync-1")
    send(sync_commands_for(FILES[half:]), 180, "sync-2")
    install_out = send(
        [
            "set -euo pipefail",
            f"install -m 0644 {REMOTE}/local/scripts/fault-rotation.service /etc/systemd/system/fault-rotation.service",
            "systemctl daemon-reload",
            f"cd {REMOTE}/local",
            "export LAB_FABRIC_PROFILE=colocated COLLECTOR_RUNTIME=k3s",
            "bash scripts/ansible-demo.sh loop-stop || true",
            "if docker image inspect srl-local/ansible-runner >/dev/null 2>&1; then echo 'ansible-runner image present'; else echo 'ANSIBLE_IMAGE_MISSING'; fi",
        ],
        180,
        "install",
    )
    if "ANSIBLE_IMAGE_MISSING" in install_out:
        send(
            [
                "set -euo pipefail",
                f"cd {REMOTE}/local",
                "export LAB_FABRIC_PROFILE=colocated COLLECTOR_RUNTIME=k3s",
                "bash scripts/ansible-demo.sh prep",
            ],
            1500,
            "prep",
        )
    send(
        [
            "set -euo pipefail",
            "systemctl enable --now fault-rotation.service",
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
    )


if __name__ == "__main__":
    main()
