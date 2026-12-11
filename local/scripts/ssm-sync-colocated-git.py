#!/usr/bin/env python3
"""Move the colocated EC2 checkout to a pushed git ref (default origin/main).

The host never receives individual files. Push a branch, then:

  python3 local/scripts/ssm-sync-colocated-git.py              # origin/main
  python3 local/scripts/ssm-sync-colocated-git.py --ref my-br  # test a branch
  python3 local/scripts/ssm-sync-colocated-git.py --deploy     # also regenerate + apply k3s
  python3 local/scripts/ssm-sync-colocated-git.py --diff       # regenerate, show kubectl diff only
  python3 local/scripts/ssm-sync-colocated-git.py --run 'LAB_KTRANSLATE=0 make -C local alloy-cutover-colocated'

--run executes one shell line in /opt/network-o11y-demo after the sync (KUBECONFIG set,
COLLECTOR_RUNTIME=k3s, LAB_FABRIC_PROFILE=colocated). --deploy runs
deploy-ktranslate-golden.sh (generate groups + manifests, kubectl apply).
Ignored runtime state (local/.env, groups/*.env, config/, state/, clab-*/) is untouched.
"""
from __future__ import annotations

import argparse

import colocated_ssm as ssm


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ref", default=None, help="branch or sha on origin (default COLOCATED_GIT_REF or main)")
    ap.add_argument("--deploy", action="store_true", help="regenerate and kubectl apply ktranslate-golden after sync")
    ap.add_argument("--diff", action="store_true", help="regenerate and print kubectl diff -k (no apply)")
    ap.add_argument("--run", default=None, help="shell line to run in the repo root after sync")
    ap.add_argument("--timeout", type=int, default=0, help="SSM timeout seconds")
    args = ap.parse_args()

    cmds = ssm.git_sync_commands(args.ref)
    k8s = [
        "export KUBECONFIG=/etc/rancher/k3s/k3s.yaml",
        f"cd {ssm.REMOTE_ROOT}/local",
    ]
    if args.diff:
        cmds += k8s + [
            "python3 scripts/generate-k8s-telemetry.py >/dev/null",
            "kubectl diff -k ../k8s/ktranslate-golden > /tmp/ktrans-golden.diff 2>&1 || true",
            "echo \"kubectl diff: $(grep -c '^--- /tmp/LIVE-' /tmp/ktrans-golden.diff) resources differ\"",
            "grep '^--- /tmp/LIVE-' /tmp/ktrans-golden.diff | sed 's|^--- /tmp/LIVE-[0-9]*/||; s| .*||' | head -40 || true",
        ]
    if args.deploy:
        cmds += k8s + ["bash scripts/deploy-ktranslate-golden.sh 2>&1 | tail -25"]
    if args.run:
        cmds += [
            "export KUBECONFIG=/etc/rancher/k3s/k3s.yaml COLLECTOR_RUNTIME=k3s LAB_FABRIC_PROFILE=colocated",
            f"cd {ssm.REMOTE_ROOT}",
            args.run,
        ]
    long_run = args.deploy or args.diff or args.run
    ssm.send(cmds, args.timeout or (1800 if long_run else 600), "git-sync", tail=8000)


if __name__ == "__main__":
    main()
