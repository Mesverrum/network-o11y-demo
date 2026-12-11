#!/usr/bin/env python3
"""Remove the deleted workshop stack sink from the campus Alloy host.

befd61marcnetterfield879 is gone. This strips grafana_cloud_3 and the
GRAFANA_CLOUD_OTLP_*_3 env keys. It does not print secret values.
"""
from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

PROFILE, REGION, IID = "mvr", "us-east-2", "i-08eaccaf566dda685"
REPO = Path(__file__).resolve().parents[1]

REMOTE = r"""
set +e
python3 - << 'PY'
import re
from pathlib import Path
alloy = Path("/opt/network-o11y-campus/telemetry/config.alloy")
if not alloy.exists():
    print("campus_alloy_missing")
else:
    text = alloy.read_text(encoding="utf-8")
    before = text.count("grafana_cloud_3")
    text = text.replace(", otelcol.exporter.otlphttp.grafana_cloud_3.input", "")
    text = text.replace("otelcol.exporter.otlphttp.grafana_cloud_3.input, ", "")
    text = text.replace("otelcol.exporter.otlphttp.grafana_cloud_3.input", "")
    text = re.sub(
        r'\notelcol\.exporter\.otlphttp "grafana_cloud_3" \{.*?\n\}\n',
        "\n",
        text,
        flags=re.S,
    )
    text = re.sub(
        r'\notelcol\.auth\.basic "grafana_cloud_3" \{.*?\n\}\n',
        "\n",
        text,
        flags=re.S,
    )
    alloy.write_text(text, encoding="utf-8")
    print("campus_alloy", "before", before, "after", text.count("grafana_cloud_3"))
envp = Path("/opt/network-o11y-campus/.env")
drop_prefix = ("GRAFANA_CLOUD_OTLP_ENDPOINT_3", "GRAFANA_CLOUD_OTLP_USER_3", "GRAFANA_CLOUD_OTLP_PASSWORD_3")
if envp.exists():
    kept, dropped = [], []
    for line in envp.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        key = s.split("=", 1)[0].strip() if "=" in s and not s.startswith("#") else ""
        if key in drop_prefix:
            dropped.append(key)
            continue
        kept.append(line)
    envp.write_text("\n".join(kept).rstrip() + "\n", encoding="utf-8")
    print("campus_env_dropped", ",".join(dropped) or "none")
else:
    print("campus_env_missing")
PY
if docker inspect campus-workshop-alloy >/dev/null 2>&1; then
  docker restart campus-workshop-alloy
  sleep 4
  docker inspect campus-workshop-alloy --format 'campus_alloy_state={{.State.Status}}'
  docker logs campus-workshop-alloy --since 20s 2>&1 | grep -c grafana_cloud_3 || true
else
  echo campus_container_absent
fi
"""


def aws(args: list[str]) -> str:
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env["AWS_PAGER"] = ""
    proc = subprocess.run(
        ["aws", "--profile", PROFILE, "--region", REGION, *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )
    if proc.returncode:
        raise RuntimeError((proc.stderr or proc.stdout)[-800:])
    return proc.stdout


def main() -> int:
    desc = json.loads(
        aws(
            [
                "ec2",
                "describe-instances",
                "--instance-ids",
                IID,
                "--output",
                "json",
            ]
        )
    )
    state = desc["Reservations"][0]["Instances"][0]["State"]["Name"]
    print("campus_instance", IID, state)
    if state != "running":
        print("campus_skip")
        return 0
    params = REPO / "state" / "ssm-campus-alloy-fanout.json"
    params.parent.mkdir(parents=True, exist_ok=True)
    params.write_text(json.dumps({"commands": [REMOTE]}), encoding="utf-8")
    cmd_id = aws(
        [
            "ssm",
            "send-command",
            "--instance-ids",
            IID,
            "--document-name",
            "AWS-RunShellScript",
            "--timeout-seconds",
            "120",
            "--parameters",
            "file://" + params.as_posix(),
            "--query",
            "Command.CommandId",
            "--output",
            "text",
        ]
    ).strip()
    params.unlink(missing_ok=True)
    print("command", cmd_id)
    for _ in range(30):
        time.sleep(4)
        inv = json.loads(
            aws(
                [
                    "ssm",
                    "get-command-invocation",
                    "--command-id",
                    cmd_id,
                    "--instance-id",
                    IID,
                    "--output",
                    "json",
                ]
            )
        )
        status = inv.get("Status")
        print("status", status)
        if status in {"Success", "Failed", "Cancelled", "TimedOut"}:
            print((inv.get("StandardOutputContent") or "").encode("ascii", "replace").decode())
            err = inv.get("StandardErrorContent") or ""
            if err.strip():
                print("err", err[-800:].encode("ascii", "replace").decode())
            return 0 if status == "Success" else 1
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
