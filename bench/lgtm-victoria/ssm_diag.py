#!/usr/bin/env python3
"""Collect focused Mimir and Tempo startup diagnostics from the isolated bench host."""

from __future__ import annotations

import base64
import json
import time

import ssm_launch


SCRIPT = r"""#!/bin/bash
set -u
cd /opt/stack-bench
export DATA_A=/var/lib/stack-bench/a
export DATA_B=/var/lib/stack-bench/b
export DATA_C=/var/lib/stack-bench/c
export CONFIG_DIR=/var/lib/stack-bench/config
dc() {
  docker compose --env-file images.env -f "$1" "${@:2}"
}
dc compose/lgtm-baseline.yml down --remove-orphans >/dev/null 2>&1 || true
dc compose/lgtm-durable.yml down --remove-orphans >/dev/null 2>&1 || true
dc compose/lgtm-baseline.yml up -d tempo
sleep 8
dc compose/lgtm-baseline.yml ps -a tempo
dc compose/lgtm-baseline.yml logs --no-color --tail 120 tempo
dc compose/lgtm-baseline.yml down --remove-orphans >/dev/null 2>&1 || true
dc compose/lgtm-durable.yml up -d mimir-a mimir-b mimir-c tempo
sleep 12
dc compose/lgtm-durable.yml ps -a mimir-a mimir-b mimir-c tempo
dc compose/lgtm-durable.yml logs --no-color --tail 120 mimir-a mimir-b mimir-c tempo
dc compose/lgtm-durable.yml down --remove-orphans >/dev/null 2>&1 || true
"""


def main() -> int:
    if not ssm_launch.sts():
        return 2
    iid = ssm_launch.find_instance()
    encoded = base64.b64encode(SCRIPT.encode()).decode()
    params = {"commands": [f"echo {encoded} | base64 -d | bash"]}
    proc = ssm_launch.aws(
        [
            "ssm",
            "send-command",
            "--instance-ids",
            iid,
            "--document-name",
            "AWS-RunShellScript",
            "--parameters",
            json.dumps(params),
            "--output",
            "json",
        ],
        check=True,
    )
    command_id = json.loads(proc.stdout)["Command"]["CommandId"]
    for _ in range(60):
        time.sleep(3)
        result = ssm_launch.aws(
            [
                "ssm",
                "get-command-invocation",
                "--command-id",
                command_id,
                "--instance-id",
                iid,
                "--output",
                "json",
            ]
        )
        if result.returncode != 0:
            continue
        body = json.loads(result.stdout)
        if body.get("Status") in {"Success", "Failed", "TimedOut", "Cancelled"}:
            print(body.get("StandardOutputContent") or "")
            print(body.get("StandardErrorContent") or "")
            return 0 if body.get("Status") == "Success" else 1
    return 3


if __name__ == "__main__":
    raise SystemExit(main())
