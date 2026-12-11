#!/usr/bin/env python3
"""Git-sync the colocated checkout, upload the exporter binary (ignored build artifact), run the glue harness."""
from __future__ import annotations

import pathlib
import subprocess
import uuid

import colocated_ssm as ssm

REPO = pathlib.Path(__file__).resolve().parents[2]
BUCKET = "mvr-net-o11y-xfer-494614287886"
REGION = "us-east-1"
BIN = REPO / "local" / "topology-exporter" / "topology-exporter-linux-amd64"


def ensure_bucket() -> None:
    r = subprocess.run(
        ["aws", "s3api", "head-bucket", "--bucket", BUCKET, "--profile", "mvr"],
        capture_output=True,
        text=True,
    )
    if r.returncode == 0:
        return
    print(f"creating s3://{BUCKET}", flush=True)
    subprocess.check_call(
        ["aws", "s3api", "create-bucket", "--bucket", BUCKET, "--profile", "mvr", "--region", REGION],
    )
    subprocess.check_call(
        [
            "aws",
            "s3api",
            "put-public-access-block",
            "--bucket",
            BUCKET,
            "--profile",
            "mvr",
            "--public-access-block-configuration",
            "BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true",
        ]
    )


def upload_binary() -> str:
    if not BIN.is_file():
        raise SystemExit(f"missing {BIN} — build the linux amd64 binary first")
    key = f"topology-exporter/{uuid.uuid4().hex}/topology-exporter-linux-amd64"
    print(f"uploading {BIN} -> s3://{BUCKET}/{key}", flush=True)
    subprocess.check_call(
        ["aws", "s3", "cp", str(BIN), f"s3://{BUCKET}/{key}", "--profile", "mvr", "--region", REGION],
    )
    url = subprocess.check_output(
        [
            "aws",
            "s3",
            "presign",
            f"s3://{BUCKET}/{key}",
            "--expires-in",
            "3600",
            "--profile",
            "mvr",
            "--region",
            REGION,
        ],
        text=True,
    ).strip()
    return url


def main() -> None:
    ssm.sync()
    ensure_bucket()
    url = upload_binary()
    dest = f"{ssm.REMOTE_ROOT}/local/topology-exporter/topology-exporter-linux-amd64"
    ssm.send(
        [
            "set -euo pipefail",
            f'mkdir -p "$(dirname "{dest}")"',
            f'curl -fsSL -o "{dest}" "{url}"',
            f'chmod +x "{dest}"',
            f'ls -lh "{dest}"',
        ],
        180,
        "binary",
    )
    ssm.send(
        [
            "set -euo pipefail",
            "export KUBECONFIG=/etc/rancher/k3s/k3s.yaml",
            "export COLLECTOR_RUNTIME=k3s",
            f"bash {ssm.REMOTE_ROOT}/local/scripts/alloy-topology-glue-colocated.sh",
        ],
        600,
        "glue-apply",
        tail=8000,
    )


if __name__ == "__main__":
    main()
