#!/usr/bin/env python3
"""Sync the colocated EC2 checkout to a pushed ref and run the ktranslate + Alloy parallel restore."""
from __future__ import annotations

import argparse

import colocated_ssm as ssm


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--stock-ref",
        choices=["on", "off"],
        help="Set LAB_ALLOY_SNMP_STOCK_REF on the host (stock snmp_exporter reference scrape).",
    )
    ap.add_argument("--ref", default=None, help="git ref to deploy (default main)")
    args = ap.parse_args()
    ssm.sync(args.ref)
    env = []
    if args.stock_ref:
        env.append(f"export LAB_ALLOY_SNMP_STOCK_REF={1 if args.stock_ref == 'on' else 0}")
    ssm.send(
        [
            "set -euo pipefail",
            "export KUBECONFIG=/etc/rancher/k3s/k3s.yaml",
            *env,
            f"bash {ssm.REMOTE_ROOT}/local/scripts/alloy-ktranslate-parallel-colocated.sh",
        ],
        900,
        "parallel-restore",
    )


if __name__ == "__main__":
    main()
