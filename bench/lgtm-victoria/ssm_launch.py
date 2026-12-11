#!/usr/bin/env python3
"""Apply the isolated stack-bench EC2 and run the comparison over SSM.

This never opens a browser. If profile mvr cannot call STS, it exits 2.
It refuses any instance that is not tagged role=lgtm-victoria-bench.
"""

from __future__ import annotations

import argparse
import base64
import json
import subprocess
import sys
import tarfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parents[1]
PROFILE = "mvr"
REGION = "us-east-1"
LAB_INSTANCE = "i-0639d827b3ecf3b82"


def aws(args: list[str], check: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["aws", "--profile", PROFILE, "--region", REGION, *args],
        text=True,
        capture_output=True,
        check=check,
    )


def to_wsl(path: Path) -> str:
    text = str(path.resolve())
    if len(text) > 2 and text[1] == ":":
        return "/mnt/" + text[0].lower() + text[2:].replace("\\", "/")
    return text.replace("\\", "/")


def sts() -> dict | None:
    proc = aws(["sts", "get-caller-identity", "--output", "json"])
    if proc.returncode != 0:
        sys.stderr.write(proc.stderr or proc.stdout or "sts failed\n")
        return None
    return json.loads(proc.stdout)


def last_json(text: str) -> dict:
    decoder = json.JSONDecoder()
    idx = text.rfind("{")
    while idx >= 0:
        try:
            obj, _end = decoder.raw_decode(text[idx:])
        except json.JSONDecodeError:
            obj = None
        if isinstance(obj, dict) and ("instance_id" in obj or "bucket" in obj):
            return obj
        idx = text.rfind("{", 0, idx)
    return {}


def terraform(action: str) -> dict:
    script = ROOT / "tf.sh"
    wsl_script = to_wsl(script)
    subprocess.run(["wsl", "-e", "sed", "-i", r"s/\r$//", wsl_script], check=False)
    print(f"terraform {action}", flush=True)
    proc = subprocess.run(["wsl", "-e", "bash", wsl_script, action], text=True, capture_output=True)
    sys.stdout.write(proc.stdout or "")
    sys.stderr.write(proc.stderr or "")
    if proc.returncode != 0:
        raise SystemExit(proc.returncode)
    return last_json(proc.stdout or "")


def output_value(doc: dict, key: str) -> str:
    item = doc.get(key) or {}
    if isinstance(item, dict):
        return str(item.get("value") or "")
    return str(item or "")


def find_instance() -> str:
    proc = aws(
        [
            "ec2",
            "describe-instances",
            "--filters",
            "Name=tag:Name,Values=stack-bench",
            "Name=tag:role,Values=lgtm-victoria-bench",
            "Name=instance-state-name,Values=pending,running",
            "--output",
            "json",
        ],
        check=True,
    )
    chosen = []
    for reservation in json.loads(proc.stdout).get("Reservations") or []:
        for inst in reservation.get("Instances") or []:
            chosen.append(inst)
    if not chosen:
        raise SystemExit("no stack-bench instance is running")
    chosen.sort(key=lambda item: item.get("LaunchTime") or "", reverse=True)
    iid = chosen[0]["InstanceId"]
    if iid == LAB_INSTANCE:
        raise SystemExit(f"refusing network lab instance {iid}")
    return iid


def wait_ssm(iid: str) -> None:
    print(f"waiting for status checks on {iid}", flush=True)
    subprocess.run(
        ["aws", "--profile", PROFILE, "--region", REGION, "ec2", "wait", "instance-status-ok", "--instance-ids", iid],
        check=False,
    )
    for _ in range(40):
        proc = aws(
            [
                "ssm",
                "describe-instance-information",
                "--filters",
                f"Key=InstanceIds,Values={iid}",
                "--output",
                "json",
            ]
        )
        if proc.returncode == 0:
            info = json.loads(proc.stdout or "{}").get("InstanceInformationList") or []
            if info and info[0].get("PingStatus") == "Online":
                print("ssm online", flush=True)
                return
        time.sleep(15)
    raise SystemExit(f"SSM did not come online for {iid}")


def pack() -> Path:
    dest = ROOT / ".bench.tar.gz"
    skip = {"results", "__pycache__", ".ssm-params.json"}
    with tarfile.open(dest, "w:gz") as tar:
        for path in ROOT.rglob("*"):
            if not path.is_file():
                continue
            if any(part in skip for part in path.parts) or path.name == ".bench.tar.gz":
                continue
            if path.suffix == ".pyc":
                continue
            tar.add(path, arcname=str(path.relative_to(ROOT)).replace("\\", "/"))
    return dest


def remote_script(mode: str) -> str:
    script = r"""#!/bin/bash
set -eux
for i in $(seq 1 90); do
  if [ -f /etc/stack-bench/env ] && docker info >/dev/null 2>&1; then
    break
  fi
  sleep 10
done
. /etc/stack-bench/env
mount_one() {
  vol_id="$1"
  mnt="$2"
  mkdir -p "$mnt"
  if mountpoint -q "$mnt"; then
    return 0
  fi
  dev=""
  for cand in /dev/nvme*n1; do
    [ -b "$cand" ] || continue
    id=$(ebsnvme-id "$cand" 2>/dev/null | awk -F': ' '/Volume ID/{print $2; exit}')
    if [ "$id" = "$vol_id" ]; then
      dev="$cand"
      break
    fi
  done
  [ -n "$dev" ]
  blkid "$dev" >/dev/null 2>&1 || mkfs.ext4 -F -L "$vol_id" "$dev"
  grep -q " $mnt " /etc/fstab || echo "UUID=$(blkid -s UUID -o value "$dev") $mnt ext4 noatime,nofail 0 2" >> /etc/fstab
  mountpoint -q "$mnt" || mount "$mnt" || mount "$dev" "$mnt"
  chmod 0777 "$mnt"
}
mount_one "$BENCH_VOL_A" /var/lib/stack-bench/a
mount_one "$BENCH_VOL_B" /var/lib/stack-bench/b
mount_one "$BENCH_VOL_C" /var/lib/stack-bench/c
mountpoint -q /var/lib/stack-bench/a
mountpoint -q /var/lib/stack-bench/b
mountpoint -q /var/lib/stack-bench/c
if ! docker compose version >/dev/null 2>&1; then
  dnf install -y docker-compose-plugin || true
fi
if ! docker compose version >/dev/null 2>&1; then
  mkdir -p /usr/libexec/docker/cli-plugins
  curl -fsSL -o /usr/libexec/docker/cli-plugins/docker-compose \
    https://github.com/docker/compose/releases/download/v2.32.4/docker-compose-linux-x86_64
  chmod 0755 /usr/libexec/docker/cli-plugins/docker-compose
fi
docker compose version
rm -rf /opt/stack-bench
mkdir -p /opt/stack-bench
aws s3 cp "s3://$BENCH_BUCKET/bootstrap/bench.tar.gz" /tmp/bench.tar.gz --region "$AWS_REGION"
tar -xzf /tmp/bench.tar.gz -C /opt/stack-bench
find /opt/stack-bench -type f \( -name '*.yml' -o -name '*.yaml' -o -name '*.py' -o -name '*.env' -o -name '*.md' \) -print0 | xargs -0 sed -i 's/\r$//'
cd /opt/stack-bench
python3 run_bench.py --mode MODE --out /var/lib/stack-bench/results/latest
"""
    if mode not in {"smoke", "quick"}:
        raise SystemExit(f"bad mode {mode}")
    return script.replace("MODE", mode)


def send(iid: str, mode: str) -> str:
    encoded = base64.b64encode(remote_script(mode).encode("utf-8")).decode("ascii")
    params = {
        "commands": [
            f"echo {encoded} | base64 -d > /tmp/run-stack-bench.sh",
            "sed -i 's/\\r$//' /tmp/run-stack-bench.sh",
            "bash /tmp/run-stack-bench.sh",
        ],
        "executionTimeout": ["7200"],
    }
    path = ROOT / ".ssm-params.json"
    path.write_text(json.dumps(params), encoding="utf-8")
    proc = aws(
        [
            "ssm",
            "send-command",
            "--instance-ids",
            iid,
            "--document-name",
            "AWS-RunShellScript",
            "--timeout-seconds",
            "7200",
            "--parameters",
            "file://" + path.resolve().as_posix(),
            "--output",
            "json",
        ],
        check=True,
    )
    return json.loads(proc.stdout)["Command"]["CommandId"]


def poll(iid: str, command_id: str) -> dict:
    deadline = time.time() + 7000
    last = ""
    while time.time() < deadline:
        proc = aws(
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
        if proc.returncode != 0:
            time.sleep(15)
            continue
        payload = json.loads(proc.stdout)
        status = payload.get("Status") or ""
        if status != last:
            print(f"ssm {status}", flush=True)
            last = status
        if status in {"Success", "Failed", "Cancelled", "TimedOut"}:
            return payload
        time.sleep(20)
    raise SystemExit("timed out waiting for the bench")


def pull_results(bucket: str) -> Path:
    dest = ROOT / "results"
    dest.mkdir(parents=True, exist_ok=True)
    proc = aws(["s3", "sync", f"s3://{bucket}/results/latest/", str(dest)])
    sys.stdout.write(proc.stdout or "")
    sys.stderr.write(proc.stderr or "")
    return dest / "report.md"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["smoke", "quick"], default="quick")
    parser.add_argument("--destroy", action="store_true")
    parser.add_argument("--skip-apply", action="store_true")
    args = parser.parse_args()
    ident = sts()
    if not ident:
        print(
            "AWS profile mvr is not logged in. I did not open a browser. "
            "Say go and I will run: aws sso login --profile mvr --use-device-code",
            file=sys.stderr,
        )
        return 2
    print(f"account {ident.get('Account')}", flush=True)
    if args.destroy:
        terraform("destroy")
        print("stack-bench destroy applied (lab_enabled=false)", flush=True)
        return 0
    outputs = {} if args.skip_apply else terraform("apply")
    iid = output_value(outputs, "instance_id") or find_instance()
    bucket = output_value(outputs, "bucket")
    if not bucket:
        proc = aws(["sts", "get-caller-identity", "--query", "Account", "--output", "text"], check=True)
        bucket = "stack-bench-" + proc.stdout.strip()
    if iid == LAB_INSTANCE:
        raise SystemExit(f"refusing network lab instance {iid}")
    print(f"instance {iid} bucket {bucket}", flush=True)
    wait_ssm(iid)
    archive = pack()
    print(f"upload {archive}", flush=True)
    aws(["s3", "cp", str(archive), f"s3://{bucket}/bootstrap/bench.tar.gz"], check=True)
    command_id = send(iid, args.mode)
    print(f"command {command_id}", flush=True)
    result = poll(iid, command_id)
    tail = (result.get("StandardErrorContent") or "")[-2000:]
    if tail:
        print(tail, flush=True)
    report = pull_results(bucket)
    if report.exists():
        print(report.read_text(encoding="utf-8"), flush=True)
    else:
        print("no report.md in the results prefix", flush=True)
    if result.get("Status") != "Success":
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
