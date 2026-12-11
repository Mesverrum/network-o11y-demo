# fleet-control: ktranslate managed through Grafana Fleet Management

Stopgap control plane for ktranslate. Nothing here modifies ktranslate; the
image runs unchanged and only its config and image tag move.

```
Grafana Pages app ──writes──▶ Fleet pipelines (comment-only River blocks)
                                     │ GetConfig every 30s
                                     ▼
                         ktrans-sidecar (reconciler.py)
                           renders groups/*.env, engine.env
                           runs APPLY / RELOAD / UPGRADE commands
                           reports status as collector attributes
```

| Path | What |
|---|---|
| `sidecar/reconciler.py` | Registers as a Fleet collector, reads `sidecar_state` and `sidecar_engine` blocks, renders KtransToGrafana group files, enforces the image allowlist and maintenance freeze. |
| `sidecar/Dockerfile`, `sidecar/docker-compose.yaml` | Python 3.12 slim plus the Docker CLI. Compose expects `.env.fm` (`FM_TOKEN=...`), `state/`, and `local-secrets/<site>.env` next to it. |
| `pages/` | Grafana Pages source (`src/`, bindings, design). The `@grafana/pages` SDK under `packages/` and `.gcx-page.json` come from `gcx pages drafts create` and are not committed. |

## Pipeline contract

- Site: pipeline `ktrans_site_<id>`, matcher `role="ktrans-sidecar"`, body is
  only a `/* sidecar_state ... */` comment (cidrs, ignores, poll interval,
  discovery threads, traps/syslog/netflow/sflow, `aws_secret_name`,
  `rescan_nonce`, `revision`).
- Engine: `ktrans_engine_default` and `ktrans_engine_canary` (adds
  `upgrade_ring="canary"`), body is a `/* sidecar_engine ... */` comment
  (`ktranslate_image`, `alloy_image`, `maintenance_mode`, `reload_nonce`).
- Credentials never go to Fleet. SNMP communities and v3 secrets stay in
  `local-secrets/<site>.env` on the collector host.

## Status

Control plane is `networko11ydev` (Fleet prod-028, instance 1544961). The
Pages app reads and writes Fleet through the `fleet-api` Infinity datasource
on that stack (default permissions, allowed host prod-028 only). Draft page
`a0628ba4-005f-461d-9ff7-c1b4e86b5117` (unpublished). The draft's project
folder (with `.gcx-page.json` and `packages/`) lives outside git; copy
`src/`, `pages.bindings.json` and `pages.design.json` from here over it, then
`gcx --context networko11ydev pages drafts push --dir <folder>`. If that
folder is lost before the page is published, start a new draft with
`pages drafts create` and overlay the same files.

## Reconciler v0.3 (`sidecar/reconciler.py`)

| Concern | Behaviour |
|---|---|
| Site IDs | DNS labels (`srl-hq`, `srl-branch1`). Underscores are rejected because the ID becomes a k8s Deployment name. Fleet pipeline names use underscores (`ktrans_site_srl_hq`). |
| Ports | Each site needs `metalisten_port` and `trap_port` in Fleet, or in the local env as a fallback. |
| Listeners | `/* sidecar_listener */` blocks render `local/listeners.json` in the generator's format. The sidecar never writes an empty listener file. A listener with `enabled: false` is kept in Fleet but left out of the file. |
| Port registry | Same rules as `generate-k8s-telemetry.py`: site metalisten and listener meta ports are TCP, trap and listener ports are UDP, and the static reserved ports are refused. Any conflict blocks every write and every apply until Fleet is fixed. |
| Backends | `APPLY_BACKEND=render` (default): write files, never apply. `k3s`: run `apply-k3s.sh`. `compose`: legacy `APPLY_COMMAND`. |
| Baseline | `applied.json` in `STATE_DIR` records what was applied. On a cold start with no baseline, the sidecar compares against the live files instead of re-applying everything. |
| Rescan | A site is rediscovered when its targets change or its `rescan_nonce` is bumped. |
| Removed sites | A site removed from Fleet has its rendered file pruned. Its k8s Deployment is never deleted automatically. |
| Failures | A failed apply is not retried until Fleet state changes. |
| Drift | With `LIVE_GROUPS_DIR` set, `status.json` reports the keys that differ from the live files (`render-only diff`). Values are never logged. |

`apply-k3s.sh` runs the lab's own steps in order: `deploy-ktranslate-golden.sh`,
then `run-colocated-discovery.sh` with `SKIP_RELOAD=1` for each rescanned site,
then a second deploy so device catalogs pick up the new discovery, then one
`reload-ktranslate-devices.sh`. `APPLY_DRY_RUN=1` prints the plan and runs
nothing. It refuses to run if `GROUPS_DIR` or `LISTENERS_JSON` point anywhere
other than the repo's `local/` paths.

On the colocated host the sidecar runs as a host process (python3 with
pyyaml), not in the container. The apply path needs `kubectl` and the repo
checkout. Point `GROUPS_DIR` at `/opt/network-o11y-demo/local/groups` and
`LISTENERS_JSON` at `/opt/network-o11y-demo/local/listeners.json`, and set
`LIVE_GROUPS_DIR` to the same folder for the drift report.

Tests (no network, no cluster): `python -m unittest -v sidecar/test_reconciler_v03.py`.
One test loads the generator's own `load_listeners()` and checks that the
rendered listener file passes it.

## fleet_ctl (`fleet_ctl.py`)

Reads the lab's group files (only non-secret keys) and `listeners.json` and
writes `ktrans_site_*`, `ktrans_listener_*` and optionally `ktrans_engine_default`
pipelines. Every pipeline is round-tripped through the reconciler's own parser
and port check before anything is sent. `plan` and `import` without `--apply`
are dry runs. Token: `FLEET_TOKEN`, or `FLEET_TOKEN_FILE` plus `FLEET_TOKEN_KEY`.

Trigger discovery from the management plane (no browser needed):

    python local/fleet-control/fleet_ctl.py rescan srl-hq          # dry run
    python local/fleet-control/fleet_ctl.py rescan srl-hq --apply  # bumps rescan_nonce

The sidecar sees the new nonce within one poll (30s), runs `run-discovery.sh` for
that site, reapplies, and reports `applied@r<rev>`. Verified 2026-12-11 on the
colocated host: nonce 1 -> 2 gave `apply ... rescan: ["srl-hq"]` and devices
`spine1`, `leaf1`, `leaf2` re-discovered. The Pages Sites view does the same bump.

Change the engine images without touching sites (no nonce bump, unlike `import`):

    python local/fleet-control/fleet_ctl.py engine --alloy grafana/alloy:v1.22.1          # dry run
    python local/fleet-control/fleet_ctl.py engine --alloy grafana/alloy:v1.22.1 --apply

The lab runs stock Alloy only. The Alloy network fork is retired (see `AGENTS.md`).

Imported 2026-12-10 from the colocated host (repo HEAD `2103df2`): `ktrans_site_srl_hq`
(3 IPs, 9997/1620), `ktrans_site_srl_branch1` (1 IP, 9999/1621),
`ktrans_site_srl_branch2` (1 IP, 9993/1622), and the three default listeners.
Those pipelines match `role="ktrans-sidecar"`, so nothing deploys until a
collector registers with that role.

Engine policy: `ktrans_engine_default` was set on 2026-12-11 to
`srl-local/ktranslate:oplog-fix` and `srl-local/alloy:network-dev`, the images
the colocated k3s Deployments run. Bare `srl-local/...` names are required:
the reconciler allowlist is a prefix match. `srl-local/alloy:` was added to the
allowlist for this.

## Still to do

### Render-only check on the colocated host (done 2026-12-10)

`sidecar/render_check.py` runs one reconciler pass in render mode against
scratch directories. Fleet state is exported with `fleet_ctl.py export-sites`.
The host never gets the Fleet token, and the check writes only to a folder in
`/root`.

Result: all three sites render, the listeners are valid, the port registry is
clean, and the routing keys (`TARGETS`, ports, `SITE`, discovery threads, poll
interval, `GROUP`, `DISCOVERY_SOURCE`) match the live files. The key set also
matches exactly. Caveat: credential keys are copied from the live files, so
they always match. The meaningful checks are the Fleet-owned keys and the key set.

Host findings that block an apply:
- Resolved 2026-12-10: the host checkout (`2103df2`, 274 modified tracked files)
  was backed up to `/root/fleet-render/opt-backup/` and reset to origin. The
  host is now deploy-only; see "Host checkout" below.
- `local/listeners.json` is absent on the host, so the generator uses its
  built-in defaults. The Fleet listeners match those defaults.
- `ktranslate-snmp-test-hq` is still running as the manual test Deployment, next
  to the real `ktranslate-snmp-srl-{hq,branch1,branch2}`.

### Read-only diff against live (2026-12-10, scratch only)

Origin `e00cdd0` was cloned to `/root/fleet-render/origin` on the host, with the
host's gitignored `groups/`, `.env`, `config/`, `dnsmasq/` and `state/` copied in.
The generator ran there, and `kubectl diff -k` compared the result with the cluster.
Nothing was applied, and the `/opt` checkout was not written.

- **Blocker: the image.** `generate-k8s-telemetry.py` hard-codes
  `KTRANSLATE_IMAGE = "quay.io/kentik/ktranslate:latest"` (line 25) and ignores
  `KTRANSLATE_IMAGE` in `.env`. The live ktranslate Deployments run
  `docker.io/srl-local/ktranslate:oplog-fix`, set by hand with `kubectl set` and
  `kubectl patch` (managed-fields managers `kubectl-set` and `kubectl-patch`).
  `apply -k` from the generator would roll every ktranslate pod back to upstream
  latest. Fixed in `524347d`: the generator now reads `KTRANSLATE_IMAGE` from
  `.env` and falls back to upstream latest when it is unset.
  Host `.env` now sets `KTRANSLATE_IMAGE=docker.io/srl-local/ktranslate:oplog-fix`
  (one line changed, backup at `/root/fleet-render/env.before-image.bak` on the host).
- **Applied 2026-12-10** with `kubectl apply -k` from a clean clone of origin
  (`/root/fleet-clean`, origin `362fecc`) plus the host's gitignored inputs. No
  discovery, no receiver reload, no prune. Result: three poller ConfigMaps updated
  (comments and MIB order only). Six ktranslate Deployments showed `configured`:
  the image did not change, but their `generation` went up by one, which means a
  field outside the pod template was normalized. Pod templates are unchanged and
  no pod restarted. A second `kubectl diff` is clean.
- **Deleted** the manual `ktranslate-snmp-test-hq` Deployment the same day (it duplicated
  `srl-hq` polling). Manifest backup: `/root/fleet-render/test-hq-deploy-backup.yaml`
  on the host. `ktranslate-snmp-srl-hq` stayed 1/1 with zero restarts.
- The ktranslate running processes still have the old poller MIB list until their
  next restart. Pre-apply ConfigMap copy: `/root/fleet-render/pre-apply-pollers.yaml`.
- With the live image substituted in the scratch copy, no Deployment differs.
  The flow, sFlow, syslog and SNMP Deployments match live exactly.
- The flow-dns and gnmic ConfigMaps match live once the host `dnsmasq/` is used.
  Without it, the generator falls back to sample IPs. The inputs must come from
  the host.
- Three poller ConfigMaps differ only by a comment block and the order of two
  `TIMETRA-*` MIBs. The change is cosmetic. Pods do not restart on ConfigMap
  changes alone.
- `ktranslate-snmp-test-hq` and `hub-canary` are live but not in the kustomization.
  `apply -k` does not prune them, so they stay. `ktranslate-snmp-test-hq` polls
  the same `srl-hq` devices, so the data is duplicated until it is removed.
- The `k3s` apply path runs `deploy-ktranslate-golden.sh`, which sources the host's
  `.env` and runs the generator in the repo's working tree. Since the reset the
  working tree is origin, so this check now holds for `/opt` itself.

### Host checkout (deploy-only since 2026-12-10)

`/opt/network-o11y-demo` is a clean checkout of a pushed ref. Nothing writes repo
files into it over SSM any more. To deploy a change: push a branch, then
`python3 local/scripts/ssm-sync-colocated-git.py --ref <branch> --diff` (fetch,
`reset --hard`, `git clean` that keeps ignored runtime, `kubectl diff -k`). Use
`--deploy` to apply, or `--run '<cmd>'` for anything else. Merge to `main` once it
works and sync again without `--ref`. `apply-k3s.sh` refuses a tree with modified
tracked files (`ALLOW_DIRTY=1` overrides).

First sync, to branch `colocated-git-sync`: `kubectl diff -k` showed 0 resources
differing, and no tracked file changed after generation. The only pod that
restarted was flow-dns, because `refresh-flow-dns.sh` regenerated the
now-untracked `dnsmasq/hosts.generated.conf` (7 records). `/root/fleet-clean` is
no longer needed.

Still to do:
- Pages UX for listeners, the port registry and advanced options.
- Apply per group on the host, in order branch2, branch1, hq, with a maintenance
  freeze around workshops.
- Done: the manual `ktranslate-snmp-test-hq` Deployment was removed (see above).
