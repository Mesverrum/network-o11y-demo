"""Shared SSM helpers for the colocated EC2 lab.

The host checkout at /opt/network-o11y-demo is deploy-only: it is always a clean
copy of a ref on GitHub. Change code on the laptop, push a branch (or main), then
call git_sync_commands() to move the host to it. Never write repo files into /opt
over SSM; the next sync wipes them and apply-k3s.sh refuses a dirty tree.

Environment overrides:
  COLOCATED_INSTANCE_ID  default: running instance tagged Name=network-o11y-demo-colocated-lab
  COLOCATED_AWS_PROFILE  default mvr
  COLOCATED_AWS_REGION   default us-east-1
  COLOCATED_GIT_REF      default main (branch name or commit sha)
"""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import time

INSTANCE_TAG = "network-o11y-demo-colocated-lab"
FALLBACK_INSTANCE_ID = "i-0639d827b3ecf3b82"
AWS_PROFILE = os.environ.get("COLOCATED_AWS_PROFILE", "mvr")
AWS_REGION = os.environ.get("COLOCATED_AWS_REGION", "us-east-1")
REMOTE_ROOT = "/opt/network-o11y-demo"
DEFAULT_REF = os.environ.get("COLOCATED_GIT_REF", "main")

# Units shipped in the repo and installed verbatim into /etc/systemd/system.
REPO_UNITS = [
    "ktrans-sidecar.service",
    "fault-rotation.service",
    "lab-fault-webhook.service",
    "lab-journal-otlp.service",
    "network-o11y-watch.service",
    "network-o11y-watch.timer",
]


def _aws(*args: str) -> str:
    # SSM output can carry non-cp1252 text (Ansible diffs); the Windows AWS CLI
    # dies with UnicodeEncodeError unless its Python runs in UTF-8 mode.
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return subprocess.check_output(
        ["aws", *args, "--profile", AWS_PROFILE, "--region", AWS_REGION],
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )


_instance_id: str | None = None


def instance_id() -> str:
    """COLOCATED_INSTANCE_ID, else the running instance with the lab Name tag (a rebuilt host gets a new id)."""
    global _instance_id
    if _instance_id:
        return _instance_id
    iid = os.environ.get("COLOCATED_INSTANCE_ID", "").strip()
    if not iid:
        try:
            iid = _aws(
                "ec2", "describe-instances",
                "--filters", f"Name=tag:Name,Values={INSTANCE_TAG}", "Name=instance-state-name,Values=running",
                "--query", "Reservations[0].Instances[0].InstanceId",
                "--output", "text",
            ).strip()
        except subprocess.CalledProcessError:
            iid = ""
        if not iid or iid == "None":
            iid = FALLBACK_INSTANCE_ID
    _instance_id = iid
    return iid


def send(commands: list[str], timeout: int = 300, label: str = "ssm", tail: int = 5000) -> str:
    """Run commands with AWS-RunShellScript and return stdout. Exits non-zero on failure."""
    iid = instance_id()
    fd, params_path = tempfile.mkstemp(prefix=f"ssm-{label}-", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump({"commands": commands}, fh)
    try:
        cmd_id = _aws(
            "ssm", "send-command",
            "--instance-ids", iid,
            "--document-name", "AWS-RunShellScript",
            "--timeout-seconds", str(timeout),
            "--parameters", f"file://{params_path}",
            "--query", "Command.CommandId",
            "--output", "text",
        ).strip()
    finally:
        os.unlink(params_path)
    print(f"{label} command {cmd_id}", flush=True)
    for _ in range(timeout // 5 + 12):
        time.sleep(5)
        try:
            inv = json.loads(_aws(
                "ssm", "get-command-invocation",
                "--command-id", cmd_id,
                "--instance-id", iid,
                "--output", "json",
            ))
        except subprocess.CalledProcessError:
            continue
        status = inv.get("Status")
        if status in {"Success", "Failed", "Cancelled", "TimedOut"}:
            stdout = inv.get("StandardOutputContent") or ""
            stderr = inv.get("StandardErrorContent") or ""
            print(f"{label} status={status}", flush=True)
            print(stdout[-tail:] if stdout else "(no stdout)")
            if stderr.strip():
                print("STDERR:", stderr[-tail // 2:])
            if status != "Success":
                raise SystemExit(1)
            return stdout
    raise SystemExit(f"timed out waiting for SSM {label}")


def git_sync_commands(ref: str | None = None) -> list[str]:
    """Shell lines that move the host checkout to origin/<ref> and keep it clean.

    Ignored runtime paths (local/.env, groups/*.env, config/, state/, clab-*/,
    generated alloy/dnsmasq files, .kube/) survive. Repo systemd units are
    reinstalled when they differ; services are not restarted here.
    """
    ref = ref or DEFAULT_REF
    units = " ".join(REPO_UNITS)
    return [
        "set -euo pipefail",
        f"cd {REMOTE_ROOT}",
        "git config core.autocrlf false",
        "git config core.fileMode false",
        # Explicit refspec: the bootstrap clone may be single-branch (main only).
        "git fetch --prune --quiet origin '+refs/heads/*:refs/remotes/origin/*'",
        f"REF='{ref}'",
        'if git rev-parse --verify --quiet "origin/$REF" >/dev/null; then TARGET="origin/$REF"; else TARGET="$REF"; fi',
        'git reset --hard --quiet "$TARGET"',
        "git clean -fdq -e 'local/clab-*/' -e '.kube/' -e 'local/.kube/'",
        "find local/scripts -name '*.sh' -exec chmod +x {} +",
        "find local/fleet-control/sidecar -name '*.sh' -exec chmod +x {} + 2>/dev/null || true",
        "[ -f local/dnsmasq/hosts.generated.conf ] || COLLECTOR_RUNTIME=k3s bash local/scripts/refresh-flow-dns.sh",
        "changed=0",
        f"for u in {units}; do "
        "if ! cmp -s \"local/scripts/$u\" \"/etc/systemd/system/$u\"; then "
        "install -m 0644 \"local/scripts/$u\" \"/etc/systemd/system/$u\"; changed=1; echo \"unit updated: $u\"; fi; done",
        '[ "$changed" = 1 ] && systemctl daemon-reload || true',
        'echo "host checkout: $(git rev-parse --short HEAD) ($TARGET) dirty=$(git status --porcelain | wc -l)"',
    ]


def sync(ref: str | None = None, timeout: int = 600) -> str:
    return send(git_sync_commands(ref), timeout, "git-sync")
