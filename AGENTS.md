# AGENTS.md — guidance for LLM coding agents

**New operator on any Grafana Cloud stack?** Start with [**Agent playbook**](#agent-playbook--run-the-local-lab-on-the-operators-stack) below.

**Alloy network fork is retired for the lab (2026-12-11).** Treat it as a dead end: the Alloy team will add network capabilities upstream in months, and they will not be built from this code. The colocated lab runs **stock Alloy** (`grafana/alloy:v1.22.1`, OTLP receive/export plus host telemetry, no `snmp-sd` mounts, no `device-join.yml`) and **ktranslate owns SNMP, traps, syslog and flow** (`:1620`/`:1514`/`:9995`/`:6343`), discovered and configured from Fleet Management by `ktrans-sidecar`. Device exporters (`snmp-trap-config.sh`, `syslog-config.sh`, `sflow-config.sh`, `softflowd.sh`) only add Alloy sinks when a `LAB_ALLOY_*` flag is on; leave those flags unset. Anything the fork discovery used to provide is hard-coded in the lab catalogs or done by ktranslate. Check the Alloy side with `bash local/scripts/validate-stock-alloy.sh`. The fork, `snmp-sd` and the `alloy-*` Makefile targets stay in the tree only as history; the paragraphs below that describe Alloy-native SNMP, flow, cutover and the A0–A4 dashboards are superseded.

**Clean-deploy status (verified 2026-12-11, `main` at `a76c216`+).** `terraform apply -replace='aws_instance.lab_host[0]'` (run from WSL Docker, see below) builds a host from `main` with no manual step: `userdata.sh.tpl` installs `amazon-ssm-agent`, clones the repo, `colocated-ec2-bootstrap.sh` brings up ContainerLab and k3s, installs `ktrans-sidecar` (FM token from SSM `/network-o11y-demo/ktrans-sidecar/fm-token`, matcher `role="ktrans-sidecar"`), and the sidecar pulls the three `ktrans_site_*` pipelines, runs discovery and writes `devices-srl-*.yaml`. The first apply returned `ok:true`, all three systemd units were `active`, and `fleet_ctl.py rescan srl-hq --apply` (nonce bump) produced a sidecar `apply` with `rescan:["srl-hq"]` within one poll. Verified on networko11ydev from the new host: `snmp_CPU{collector="ktranslate"}` for `spine1`/`leaf1`/`leaf2` (`snmp_group=srl-hq`), `leaf-br1` (`srl-branch1`), `leaf-br2` (`srl-branch2`); `KSnmpTrap` and `ktranslate-syslog` lines for all five; `network_io_by_flow_bytes` from `client1`/`client2` (softflowd; sFlow from `spine1` is counter samples only; branch clients get no traffic generator). Management IPs are **pinned** in `local/topology-colocated.clab.yml` (`spine1` .5, `leaf1` .9, `leaf2` .10, `leaf-br1` .6, `leaf-br2` .3, clients .11-.14) because the Fleet site pipelines hold those addresses as discovery CIDRs; random clab IPs put devices under the wrong `snmp_group`. Newer containerlab keeps the SR Linux clab address on `<node>-netns`, so scripts must use `local/scripts/clab-node-ip.sh <node>`, never `docker inspect <node>`. The sidecar's clean-checkout guard ignores `local/configs/fabric` and `local/topology.clab.yml` (`stage-fabric-profile.sh` rewrites them). Terraform: state is local; the AMI is the standard AL2023 (not minimal); existing NLB `network-o11y-netbox-ui` is imported with `ignore_changes` on names; the manual TG `network-o11y-hub-ui` (port 3000) is **not** Terraform managed, so re-register the new instance id after a replace. Known noise: Alloy logs `otelcol.exporter.otlphttp.topology` errors to `127.0.0.1:9100` because the optional topology-exporter is not deployed.

**Previous lab state (superseded):** **AWS colocated** — ktranslate **and** the Alloy network fork in parallel. Alloy SNMP scrape tiers are **hot + cold + topology** (`LAB_ALLOY_SNMP_TOPOLOGY=1`, 2m lab interval). Alloy scans the `clab` management subnet; live `sysName` supplies identity and the `sysObjectID` fingerprinter supplies all module tiers. Do not restore generated management-IP/name overrides. Do **not** start the laptop Clos. Learners on **networko11ydev** get ktranslate (`GC_OTLP_*_2`). The workshop stack `befd61marcnetterfield879` was deleted; do not fan out to it. Restore: `python3 local/scripts/ssm-alloy-ktranslate-parallel.py` (or on-host `make -C local alloy-ktranslate-parallel-colocated`); this refreshes Alloy discovery, ktranslate device catalogs, and gNMI targets after clab IP changes. The host timer `network-o11y-watch.timer` runs `local/scripts/colocated-watch.sh` every 2 minutes and only restarts a stopped fabric container, a wedged `snmp_server-mgmt`, a dead `network-lab` pod, the telemetry unit when no collector pods are running, or the NetBox web container when `:8000/login/` does not answer. Full Alloy cutover remains `make -C local alloy-cutover-colocated` (`LAB_KTRANSLATE=0`).

**SE customer demo (networko11ydev, ktranslate only):** [`docs/ktranslate-se-demo-talk-track.md`](docs/ktranslate-se-demo-talk-track.md) — click path + SolarWinds “what they just asked” Q&A. Do not send SEs to the Alloy Network Fork folder.

**Workshop webinar (shared Grafana Cloud stack):** student SNMP story is the **colocated 3-site Clos** — `srl-hq` (`spine1`, `leaf1`, `leaf2`), `srl-branch1` (`leaf-br1`), `srl-branch2` (`leaf-br2`). The colocated OTLP sink is networko11ydev only (marcnetterfield1 was removed 2026-12-14; host `local/.env` primary `GC_OTLP_*` now holds the networko11ydev values, the old file is kept as `.env.pre-marcnetterfield1`). The old shared workshop stack was deleted. Restore: `python3 local/scripts/ssm-alloy-ktranslate-parallel.py`. Student order: login → explore (healthy) → shared synthetics (`workshop-tcp` / `workshop-tr` already created) → you inject `leaf1` `ethernet-1/1` (`python3 local/scripts/ssm-workshop-inject-fault.py start`) → they hunt → Infinity. Do not hand out Prom/Loki tokens or have them import JSON. Optional campus vendors (`fw-01`, `core-*`, `dist-*`, `access-*`, `snmp_group=campus`) stay off the hunt dashboards. Building 4 / Check Point / EdgeConnect names stay Infinity mocks. See [`local/workshop/README.md`](local/workshop/README.md).

**Open work (start here next session):** Topology-exporter **restart hole is fixed and deployed** (LD-13 hold: empty Alloy ingest must not overwrite `snapshot.json`; colocated glue on `/var/lib/topology-exporter`). Do not re-litigate that. Colocated gNMI LLDP refresh after clab IP drift is now part of the parallel restore. Scripted faults rotate one at a time under `fault-rotation.service` (`python3 local/scripts/ssm-fault-rotation.py`). events-loop, including the 5s `leaf1 ethernet-1/49` bounce, runs only during its own slot. Stop that unit before a live workshop hunt. WAN circuit-fault webhook + inhibit dashboard is in the repo (`python3 local/scripts/provision-lab-circuit-fault.py`, UID `lab-circuit-fault`) — deploy needs AWS SSO. Next product slice: (1) Alloy flow `devicejoin` so catalog names (`client1`) beat EC2 PTRs, (2) one-page design-partner slice (what v1 is / is not). Still open: NLB TCP `:8080` + NLB traceroute from the colocated VPC (`.cursor/rules/open-aws-synthetic-probe.mdc`); Host Monitoring **Host** ↔ conversation **Endpoint** join when that preview is on this stack (`local/fixtures/conversation-kg/README.md` § Open). Lab stays **AWS colocated**, ktranslate + Alloy parallel — do not start the laptop Clos.

**Fleet-driven colocated bootstrap (branch `feat/fleet-bootstrap-and-discovery`, verified in place 2026-12-11):** the EC2 host runs `ktrans-sidecar.service` (`local/fleet-control/sidecar/`, installed by `install-host.sh`, token from SSM `/network-o11y-demo/ktrans-sidecar/fm-token`). Sites, listeners and the engine policy come from Fleet pipelines matching `role="ktrans-sidecar"`. Discovery is triggered from Fleet by bumping `rescan_nonce`: `python local/fleet-control/fleet_ctl.py rescan <site> --apply`. Verified end to end: all five devices (`spine1`, `leaf1`, `leaf2`, `leaf-br1`, `leaf-br2`) carry `snmp_CPU`, traps (`KSnmpTrap`), syslog (`ktranslate-syslog`) and NetFlow (`network_io_by_flow_bytes`) on networko11ydev. Not yet verified: a fresh EC2 rebuild from `userdata.sh.tpl` (Terraform change still unapplied; `user_data_replace_on_change=true` means apply replaces the host), and the marcnetterfield1 sink (retired 2026-12-14, not a verification item any more). Shell scripts in the sidecar must be committed with mode 100755 (`git update-index --chmod=+x`); Windows `core.fileMode=false` will otherwise record them as 644 and the unit fails with `status=203/EXEC`.

**Colocated host is deploy-only:** `/opt/network-o11y-demo` on the EC2 host is always a clean checkout of a pushed ref. Never write repo files into it over SSM (the old base64 helpers are gone; `local/scripts/colocated_ssm.py` is the only SSM path). Push a branch, then `python3 local/scripts/ssm-sync-colocated-git.py --ref <branch> --diff` (add `--deploy`, or `--run '<cmd>'`); merge to `main` when it works and sync again. Host-generated files (dnsmasq `hosts.generated.conf` / `upstream.conf`, `alloy/*.generated.alloy`, `clab-*/`, MIB copies) are gitignored so `git clean` keeps them. A fresh host bootstraps from `userdata.sh.tpl` (git clone + reset to `origin/$REPO_BRANCH`), so the repo alone must be enough to deploy.

Keep this file accurate as the lab evolves. When you change architecture, collectors, metric names, or bring-up steps, **update this file and `.cursor/rules/` in the same change**.

## What this repo is

Companion demo for the blog series **Network Observability Without the Lock-in**. The **destination collector** is Grafana Alloy with the network addons (SNMP, traps, syslog, flow) — not the KtransToGrafana / ktranslate pairing. Today the lab still **defaults to ktranslate** so existing dashboards keep working; Alloy runs opt-in in parallel (`LAB_ALLOY_SNMP=1`, …). See [`docs/ktranslate-unified-model.md`](docs/ktranslate-unified-model.md) for the current ktranslate path and [`docs/alloy-network-fork.md`](docs/alloy-network-fork.md) for Alloy.

| Where it runs | How you start it |
|---------------|------------------|
| **Laptop** (macOS / Windows / Linux) | [`local/`](local/) + [`oneclick/`](oneclick/) — ContainerLab + Compose |
| **AWS colocated** | [`terraform/colocated-network-lab/`](terraform/colocated-network-lab/) — ContainerLab fabric + **k3s** (`make -C local colocated-lab-up`). Fresh EC2: `userdata.sh.tpl` → `colocated-host-deps.sh` → `colocated-ec2-bootstrap.sh` → systemd `network-o11y-fabric` / `network-o11y-telemetry`. Recovery: `colocated-bootstrap-recover.sh`. |
| **AWS / EKS (legacy blog)** | [`terraform/`](terraform/) + [`k8s/telemetry/`](k8s/telemetry/) — Clabbernetes reference only |

**Source of truth for collector config:** `local/` → `make generate` (Compose) or `make generate-k8s` → `k8s/ktranslate-golden/` (Kubernetes). Do not hand-edit generated manifests. **Device lists** come from SNMP discovery (`make discover GROUP=<name>` scanning `TARGETS` CIDRs in `groups/*.env`) — never hand-populate `state/devices-*.yaml`. Colocated AWS runs the same discovery after k3s Alloy is up (`COLLECTOR_RUNTIME=k3s`).

Do **not** lift-and-shift the EKS/Clabbernetes **networking** stack onto a laptop. Local work belongs under `local/`. Alloy is the OTLP sink on all paths; **SNMP, flow, sFlow, and syslog are always ktranslate**, not Alloy-native collectors.

## Agent playbook — run the local lab on the operator's stack

**Audience:** LLM coding agents helping a new teammate bring up `local/` on **their own** Grafana Cloud stack (macOS, WSL2, or native Linux). Follow this section before improvising.

### Read order

1. This section (playbook)
2. [`docs/ktranslate-unified-model.md`](docs/ktranslate-unified-model.md) — one collector model (ktranslate + Alloy + gnmic)
3. [`local/README.md`](local/README.md) — operator commands and platform notes
4. [`docs/network-observability-primer.md`](docs/network-observability-primer.md) — optional; networking context

### Hard rules for agents

| Do | Do not |
|----|--------|
| Work under `local/` only | Port EKS/Clabbernetes networking into `local/` |
| Ask the user for **their** Grafana Cloud OTLP creds if `.env` is missing or placeholder | Assume `networko11ydev`, `marcnetterfield1`, or any stack baked into the repo |
| Run `make check` before `make up` | Commit `local/.env`, `local/groups/*.env`, `local/config/`, or `local/state/` |
| **Run lab diagnostics and fixes yourself** (WSL/bash, Grafana MCP PromQL) — `make softflowd`, `make traffic`, `make stabilize`, etc. | Tell the user to run operator commands you can execute in the shell |
| Use `make stabilize` when SRL nodes stop | Run `clab deploy --reconfigure` unless the user explicitly asks |
| Use `python3 local/scripts/retarget-otlp-gc.py --write` (env vars) on any OS | Rely on `retarget-otlp-networko11ydev.py` / `marcnetterfield1` on Mac (Windows CredMgr only) |

### Detect platform

```bash
uname -s          # Darwin = macOS, Linux = WSL or native
docker info       # must succeed before bring-up
```

| Platform | How agents run commands | Extra setup |
|----------|-------------------------|-------------|
| **macOS** | **Inside an OrbStack Linux VM** — ContainerLab has no macOS binary, so run the whole lab in a VM (`orb -m ubuntu ...`). See [`docs/macos-orbstack-setup.md`](docs/macos-orbstack-setup.md). | `brew install --cask orbstack`; in the VM install `docker.io docker-compose-v2 make gettext-base`, ContainerLab via get.containerlab.dev, mikefarah `yq`; give the VM **10–12 GB** RAM; clone to the VM's native disk (not `/Users`); run discovery as **`sudo make discover GROUP=srl-hq`** (VM user is uid 501, ktranslate expects uid 1000) |
| **WSL2 (Windows)** | Bash in WSL on a **native ext4 clone** (`~/projects/network-o11y-demo/local`) — **not** `/mnt/c/...` | `sudo apt install yq gettext-base`; `sudo chown -R 1000:1000 config state` after `make generate`. From Cursor on Windows, run commands via `wsl -e bash -lc 'cd ~/projects/network-o11y-demo/local && …'` or use `.\oneclick\deploy.ps1` |
| **Native Linux** | Bash in `local/` | `chown` only if preflight warns about uid ≠ 1000 on `config/` / `state/` |

**Apple Silicon:** images are `linux/amd64`; first `make up` may take **~15 min** under emulation. This is expected.

### Credentials — ask the user if any are missing

The operator must supply values from **their** Grafana Cloud stack:

- **Grafana Cloud → Connections → OpenTelemetry** → OTLP endpoint URL, instance ID, access policy token
- Map to `local/.env`:
  - `GC_OTLP_URL` — e.g. `https://otlp-gateway-prod-<region>.grafana.net/otlp`
  - `GC_OTLP_ACCOUNT` — stack instance / OTLP account id (numeric)
  - `GC_OTLP_KEY` — `glc_…` token (metrics:write, logs:write, traces:write)

Optional:

- `LAB_TESTER_ID` — label for topology/entity metrics (default `network-lab`; set to operator name on shared stacks)
- `KTRANS_HOST` — optional override for `deployment_host` / `service_name` host suffix. Leave blank: `make generate` writes `compose-host.generated.env` from hostname (`host-id.sh`). All compose paths load `.env` + that file — do not hardcode per-machine hostnames in `.env`.

**Merge helper (any OS):**

```bash
export GRAFANA_URL=https://<stack>.grafana.net
export GC_OTLP_URL=... GC_OTLP_ACCOUNT=... GC_OTLP_KEY=...
python3 local/scripts/retarget-otlp-gc.py --write
```

Restart Alloy after OTLP changes: `docker compose -f local/compose-base.yaml … up -d --force-recreate alloy` or `make -C local up`.

### First-time bring-up (exact sequence)

```bash
cd local
cp .env.example .env
cp groups/srl-hq.env.sample groups/srl-hq.env
# Edit .env: GC_OTLP_URL, GC_OTLP_ACCOUNT, GC_OTLP_KEY (and optional LAB_TESTER_ID)

make generate
# Linux/WSL only, if preflight warns:
# sudo chown -R 1000:1000 config state

make check          # must pass (docker, containerlab, yq, envsubst, non-placeholder .env)
make up             # staggered ~10 min — fabric + collectors + flows/syslog/traps/traffic/events
make status
```

From repo root: `make local-up` ≡ `make -C local up`.

**What `make up` does:** deploy ContainerLab fabric (spine1 → leaf1 → leaf2 → client1 → client2 with settle pauses) → start collectors one-by-one (`alloy`, `flow_dns`, `ktranslate_snmp_srl-hq`, `ktranslate_flow`, `ktranslate_sflow`, `ktranslate_syslog`, `gnmic`) → refresh SNMP targets → `make discover GROUP=srl-hq` → **`scripts/post-telemetry-config.sh`** (softflowd, sFlow, syslog, traps, flow DNS, traffic, events-loop) → **mgmt API catalog** OTLP export. Optional: `topology_exporter` via `LAB_TOPOLOGY_EXPORTER=1` + `make topology-up`. Opt out: `LAB_AUTO_TRAFFIC=0` / `LAB_AUTO_EVENTS=0` in `.env`.

**Parallel / faster (less safe on 16 GB):** `make up-parallel` or `LAB_STAGGER=0 make up`.

### Success criteria (verify in the operator's Grafana Cloud)

Use Grafana Explore → Prometheus (or Grafana Cloud MCP if authenticated to **their** stack). **Do not use `kentik_snmp_DeviceMetrics`** — that rollup exists on AWS `integrations/snmp` dashboards, **not** on the ktranslate OTLP path. See [Metric names & PromQL](#metric-names--promql-ktranslate-otlp-path).

```promql
count by (snmp_target) (snmp_CPU)
```

Expect **three** devices: `spine1`, `leaf1`, `leaf2`.

```promql
count(network_io_by_flow_bytes)
```

```promql
sum(network_io_by_flow_bytes) * 8 / 60
```

(Use `network_io_by_flow_bytes` rollup gauges — **`rate(network_io_by_flow[…])` under-reports** on ktranslate delta exports.)

```promql
count by (src_device, dst_device) (network_topology_edge_info{tester_id="<LAB_TESTER_ID or network-lab>"})
```

(Device nodes via optional `network_topology_device_info` need `LAB_TOPOLOGY_EXPORTER=1` + `make topology-up`.)

**One-shot local + Grafana check:**

```bash
make -C local snmp-check    # TARGETS vs live IPs, snmpget, poller logs, Grafana SNMP series
```

**Local sanity checks:**

```bash
make -C local status
docker ps --format 'table {{.Names}}\t{{.Status}}' | grep -E 'spine|leaf|client|ktranslate|alloy|gnmic'
```

Expect **11** running containers (5 fabric + 6 collectors) when healthy. With optional `topology_exporter`: **12**.

### Troubleshooting (agent decision tree)

| Symptom | Likely cause | Fix |
|---------|--------------|-----|
| `make check` fails on placeholders | `.env` not customized | User must paste OTLP creds |
| `Permission denied` on `./scripts/*.sh` | Git does not mark shell scripts executable on fresh clone | Fixed in repo: Makefile/scripts invoke `bash scripts/...`. Pull latest `main`. |
| `make check` fails containerlab | Not installed | macOS: `brew install containerlab`; Linux: [containerlab.dev/install](https://containerlab.dev/install/) |
| `compute-limits.sh` / memory error | Unusual host RAM detection | Set `MEM_LIMITS=off` in `.env`, re-run `make up` |
| SRL container **exit 143** | SIGTERM (sleep, `make down`, `clab --reconfigure`, Docker Desktop stop) — **not OOM** | `make -C local stabilize`; never `clab deploy --reconfigure` |
| BGP/EVPN/SNMP missing after deploy | Fabric config not applied or postdeploy race | `make -C local fabric-apply` or `make stabilize`; confirm repo is on **WSL ext4**, not `/mnt/c` |
| `leaf1` stuck / yang reload | Fabric boot race | Wait; or `docker restart leaf1` then `make stabilize` |
| No flows in Grafana | **softflowd target IP stale** after `ktranslate_flow` recreate (clab IP drift), softflowd not running, or wrong PromQL (`rate()` on rollup) | Agent: compare `docker exec client1 pgrep -a softflowd` `-n` IP vs `docker inspect ktranslate_flow` clab IP; `make -C local softflowd` + `make traffic`; wait ~90s; verify `count(network_io_by_flow_bytes)` |
| SNMP looks empty in Grafana but poller healthy | Wrong PromQL (`kentik_snmp_DeviceMetrics` does not exist) or MCP on different stack than lab | `make snmp-check`; use `count by (snmp_target) (snmp_CPU)` — see [Metric names](#metric-names--promql-ktranslate-otlp-path) |
| ktranslate SNMP `connection refused` on :161 | Stale device IP **or** SNMP agent down on mgmt NI | `make snmp-check` (compare TARGETS vs live clab IPs); if IPs drifted: `make snmp-recover`; if snmpget times out: `bash scripts/enable-snmp-srl.sh` |
| `FULL_FABRIC=1` / broken `apply-fabric-node` | Can wedge `net_inst_mgr` or wipe mgmt NI | **Do not** set unless user asks; prefer `make fabric-apply` (SNMP-only path) or `make down && make up` |
| Discovery permission error | `config/` / `state/` ownership | `sudo chown -R 1000:1000 config state` (Linux/WSL) |
| GHCR pull denied (topology_exporter) | Image auth | `LAB_TOPOLOGY_EXPORTER=1` + `make -C local topology-exporter-image` + `make topology-up` |

**Recovery command of first resort:** `make -C local stabilize` (starts stopped SRL nodes, applies fabric, discover, sidecar configs — no full clab redeploy).

**After clab IP drift or `clab deploy --reconfigure`:** stabilize alone may leave **stale SNMP targets**. Run `make snmp-recover` then `make finish-flows`.

### Investigation playbook — SNMP & flows (do not start from scratch)

**Run diagnostics before guessing OTLP or dashboard bugs:**

| Symptom | First command | What it tells you |
|---------|---------------|-------------------|
| "SNMP broken" | `make -C local snmp-check` | TARGETS vs live `clab` IPs, `snmpget`, `state/devices-srl.yaml`, poller logs, Grafana `snmp_*` count |
| "No flows" | Agent runs `make -C local softflowd` + `make traffic` (or `finish-flows` if EVPN/fabric suspect) | Compare softflowd `-n` IP vs `ktranslate_flow` clab IP; then Grafana `count(network_io_by_flow_bytes)` |
| "Containers keep dying" | `make -C local lab-log-status` | `state/lab-actions.log` (our scripts) + `docker-events.log` (which container stopped) |

**Decision tree (SNMP):**

1. **`snmp-check` → snmpget works, Grafana has `snmp_*`** → SNMP is fine. User likely queries `kentik_snmp_DeviceMetrics` or an AWS `integrations/snmp` dashboard. Retarget panels or use lab dashboards under `local/.dash-payloads/`.
2. **`snmpget` fails, TARGETS ≠ live clab IPs** → IP drift after clab redeploy. `make snmp-recover` (`finish-bringup.sh`: refresh TARGETS → discover → reload poller).
3. **`snmpget` fails, IPs match, `connection refused` in poller logs** → SNMP agent on device. `bash scripts/enable-snmp-srl.sh`; confirm `oper-state up` on `system snmp network-instance mgmt`.
4. **snmpget works, Grafana empty, flows present** → stack mismatch (lab `.env` `GC_OTLP_*` vs Grafana MCP token) or Alloy down. Verify `GC_OTLP_*`; `docker logs alloy --tail 50`.

**Decision tree (flows):**

1. **`count(network_io_by_flow_bytes)` > 0** → flows OK; dashboard may use wrong metric or `rate()`.
2. **No series** → check softflowd collector IP first (common after `ktranslate_flow` / `make ktranslate-dev-recreate`):
   - `docker inspect ktranslate_flow` → clab IP; `docker exec client1 pgrep -a softflowd` → `-n <ip>:9995`
   - Mismatch → `make -C local softflowd` + `make traffic`; wait ~90s for 60s rollup.
3. **softflowd IP OK but still empty** → `docker exec client1 ip link show eth1` (missing after partial restart); `make -C local finish-flows`.
4. **EVPN ICMP ping fails** (`client2` cannot ping `172.17.0.1`) **but UDP iperf may still work** — do not treat ping alone as "no flows". If no traffic at all: `make fabric-apply` or `make finish-flows`.

**Container exit 143:** SIGTERM, not OOM (`OOMKilled=false`). Common causes: `clab deploy --reconfigure`, `make down`, Docker Desktop Resource Saver, staggered collector restarts. `journalctl -u docker` may show `hasBeenManuallyStopped=true`. Do not treat as memory pressure.

### Metric names & PromQL (ktranslate OTLP path — aligned in Alloy)

`local/alloy/config.alloy` (and upstream `KtransToGrafana/config.alloy.sample`) align ktranslate SNMP metrics **in place** to the Grafana Cloud `snmp_exporter` contract (`collector="ktranslate"`):

- **Standard MIBs (unprefixed):** `up` (`PollingStatus`), `sysUpTime` (`Uptime`), `ifOperStatus`, `ifAdminStatus`, `ifHCInOctets`, `ifHCOutOctets`, `ifHC*Pkts`, `ifInErrors`, `ifOutErrors`, `ifInDiscards`, `ifOutDiscards`.
- **Vendor / computed SNMP (`snmp_*`):** `snmp_CPU`, `snmp_MemoryUtilization`, `snmp_PollingHealth`, `snmp_tBgpPeerNgConnState`, `snmp_tmnxHwOperState`, etc.
- **Standard labels:** `job="integrations/snmp/<device>"`, `job_snmp="integrations/snmp"`, `instance="<device>"`, `snmp_target="<device>"`, `snmp_group="<group>"`, `ifName`, `ifAlias`, `ifDescr`, `ifIndex`.
- **Counters:** converted from per-poll deltas via `convert_gauge_to_sum("delta", true)` → `deltatocumulative` → `convert_sum_to_gauge()`, so `rate(...)` works without `_total`.

| Check | PromQL |
|-------|--------|
| SNMP devices up | `count by (snmp_target) (up{job_snmp="integrations/snmp",collector="ktranslate"})` → spine1, leaf1, leaf2, leaf-br1, leaf-br2 |
| CPU / vendor metrics | `count by (snmp_target, snmp_group) (snmp_CPU{collector="ktranslate"})` |
| Interface bps | `rate(ifHCInOctets{snmp_target="$device",collector="ktranslate"}[$__rate_interval]) * 8` |
| Flow conversations | `count(network_io_by_flow_bytes)` |
| Flow throughput (bps) | `sum(network_io_by_flow_bytes) * 8 / 60` (flow rollups are still 60s delta gauges — do **not** `rate()`) |

**One device key (2026-12-14):** every device-scoped series carries `snmp_target`. SNMP metrics set it from the ktranslate device name. Alloy copies `device_name` to `snmp_target` at ingest on flow (`network_io_by_flow_bytes`), ping (`kentik_ping_*`) and CHF (`kentik_ktranslate_chf_kkc_*`) datapoints, and on ktranslate trap/syslog Loki bodies (`"snmp_target"` in the JSON), then drops `device_name`. Query `snmp_target` on new work. `device_name` survives only where the pipeline needs it before the rename (the `groupbyattrs` split on SNMP) and in the historical Alloy-fork notes.

**Alloy OTTL / OTLP relabeling gotchas (do not re-hit these):**

1. **Dotted OTLP names vs underscored Prometheus names:** ktranslate emits `kentik.snmp.*` (dots) over OTLP gRPC; Prometheus converts `.` → `_` after export. OTTL rules matching `kentik_snmp_.*` match **zero** metrics. Match `^kentik[.]snmp[.].*` (or `^kentik[._]snmp[._].*`). Same for dotted attribute keys (`tags.snmp_group`, `mib.name`, `mib.table`).
2. **`job` and `instance` are resource attributes, not datapoint attributes:** OTLP maps `service.name` → `job` and `service.instance.id` → `instance`. Because one ktranslate poller sends many devices under one resource, split per device with `otelcol.processor.groupbyattrs` (`keys = ["device_name"]`) *before* setting `resource.attributes["service.name"]`, and never delete `device_name` before `groupbyattrs`.
3. **Keep non-SNMP off `groupbyattrs`:** split `preprocessing` output with mutually exclusive filters (`non_ktrans_snmp` vs `ktrans_snmp_only`) so flow, CHF, gNMI, and topology bypass `groupbyattrs` + `deltatocumulative`.
4. **No `_total` on counters:** monotonic OTLP sums get `_total` appended on ingest (`ifHCInOctets_total`). Run `convert_sum_to_gauge()` *after* `deltatocumulative` to keep stock names (`ifHCInOctets`). Compare `collector="ktranslate"` vs `collector="snmp_exporter"` with `rate()`, never raw values (`deltatocumulative` resets to 0 on Alloy restart).
5. **`--stability.level=experimental` required:** `otelcol.processor.deltatocumulative` fails startup and `alloy validate` without it.
6. **No blanket `keep_keys` across mixed SNMP tables:** strips BGP (`peer_as`, `peer_group`, `Index`) and hardware (`hw_name`, `hw_class`, `Index`) labels and causes series collisions. Use targeted `delete_key` instead. Full guide: `KtransToGrafana/docs/alloy-relabeling-gotchas.md`.

**Grafana Cloud MCP:** `query_prometheus` needs `endTime` (e.g. `"now"`). MCP may authenticate to a **different** stack than the lab — confirm against `GRAFANA_URL` / `GC_OTLP_*` in `local/.env`, or use `snmp-check` / `finish-flows.sh` (they query via `.env`).

### SNMP diagnosis (SRL up but empty Grafana)

**Symptom:** devices look healthy in `docker ps`, but Explore has no `snmp_*` and ktranslate logs show `recvfrom: connection refused` on UDP 161.

**Check locally first** (do not assume OTLP/stack misconfig until SNMP works):

```bash
# From WSL — community public matches groups/srl-hq.env
snmpget -v2c -c public -t 2 172.20.20.2:161 1.3.6.1.2.1.1.5.0   # spine1

docker exec spine1 sr_cli -ec 'info from state system snmp network-instance mgmt' | grep oper-state
# expect: oper-state up

docker logs srl-local-telemetry-ktranslate_snmp_srl-1 --tail 20
```

| `oper-state` / symptom | Cause | Fix |
|------------------------|-------|-----|
| `down`, empty `error-msg` | `ag1` missing `community-entry ce1 community public` | `bash scripts/enable-snmp-srl.sh` (deletes clab `SNMPv2-RO-Community`, sets `ag1`/public) |
| grpc/snmp: `Network instance 'mgmt' does not exist` | `network-instance mgmt` wiped (often after `FULL_FABRIC=1`) | `bash scripts/restore-mgmt-ni.sh` then `enable-snmp-srl.sh`; if still wedged: `make down && make up` |
| `yang reload` / commit failures | Fabric boot race or partial apply | Wait; `docker restart <node>`; then `make stabilize` |

**Fabric contract:** `configs/fabric/*.cfg` must include **`network-instance mgmt`** (type `ip-vrf`, `mgmt0.0`, linux protocol) and **`system snmp access-group ag1 community-entry ce1 community public`**. `make fabric-apply` (default) pipes only SNMP via `enable-snmp-srl.sh`; full flat config requires `FULL_FABRIC=1` and is risky on a running lab.

**Verify in the operator's stack** (after SNMP polls for ~1–2 min):

```promql
count by (snmp_target) (snmp_CPU)
count({__name__=~"kentik_snmp.*"})
```

(`kentik_snmp_DeviceMetrics` does **not** exist on the ktranslate path — empty result there is not a failure.)

### Agents on Windows (Cursor host)

**Quoting rule (always):** see [`.cursor/rules/windows-shell-quoting.mdc`](.cursor/rules/windows-shell-quoting.mdc). Prefer write-script-then-`wsl -e bash /abs/path.sh` over nested `bash -lc` one-liners. Empty failure output usually means PowerShell ate `$` / quotes — not that the lab command failed.

| Do | Do not |
|----|--------|
| Run lab commands via `wsl -e bash /abs/path/to/script.sh` or short `bash -lc '…'` with **single** quotes | Inline bash `for` loops / `$var` / heredocs in the **outer** PowerShell string — `$n`, `$ip`, `$?` get eaten |
| Use repo scripts: `bash scripts/enable-snmp-srl.sh` | Long one-liners with nested quoting through `wsl -e bash -lc "…"` |
| AWS from **Windows** `aws`; Docker/terraform from **WSL** docker | Call `aws.exe` from WSL (`Exec format error`); assume Windows Docker Desktop is up; **auto-open SSO/OAuth** (personal browser has no work AWS/Grafana — prompt in chat, then `--use-device-code`) |
| Sync edits to the WSL clone when changing files on `C:\…` | Assume `~/network-o11y-demo` picked up Windows-side edits automatically |
| Strip CRLF before running new shell scripts: `sed -i 's/\r$//' scripts/foo.sh` | Run freshly written `.sh` from Windows without LF check (`set: pipefail\r: invalid option`) |
| Confirm `GC_OTLP_URL` / account in `local/.env` match the stack the user asked about | Assume Grafana Cloud MCP is on the same stack as the lab (MCP may be a different org) |

**WSL clone sync** (after editing on Windows):

```bash
cp -r /mnt/c/Users/<you>/projects/network-o11y-demo/local/configs/fabric ~/network-o11y-demo/local/configs/
cp /mnt/c/Users/<you>/projects/network-o11y-demo/local/scripts/*.sh ~/network-o11y-demo/local/scripts/
```

### Optional next steps (only if user asks)

| Goal | Command |
|------|---------|
| SNMP diagnostic (IPs, snmpget, Grafana) | `make -C local snmp-check` |
| SNMP recovery after clab IP drift | `make -C local snmp-recover` |
| Flow recovery (EVPN, softflowd, traffic, verify) | `make -C local finish-flows` |
| Container stop audit trail | `make -C local lab-log-status` |
| App↔network join demo traces | `make -C local join-app` |
| Latency fault talk-track | `make -C local join-fault` / `join-fault-stop` |
| Synthetic traps + link flaps | `make -C local events-loop` (also the first slot of `fault-rotation`) |
| Rotate every scripted fault | `python3 local/scripts/ssm-fault-rotation.py` or on-host `make -C local fault-rotate` / `fault-rotate-stop`. One story at a time: events 12m, workshop `leaf1 ethernet-1/1` 8m, `WAN-HQ-BR1` 8m, `WAN-HQ-BR2` 8m, Ansible `iface_typo` 7m, Ansible `bgp_peer_as` 7m, CLI edit on `leaf2 ethernet-1/49` 8m, `join-fault` 8m, then 2m clear. Stops the Ansible auto loop. |
| Host + audit telemetry (colocated) | Alloy `LAB_ALLOY_HOST=1` (auto-on for k3s colocated; `scripts/render-alloy-host.sh` writes `alloy/host.generated.alloy`): host `node_*`, systemd unit state (`node_systemd_unit_state{name="fault-rotation.service"}`), Loki `{service_name=~"fault-rotation|lab-actions|docker-events|lab-fault-webhook|events-loop|ansible-demo-loop|host-bootstrap|host-secure|host-messages"}` plus k3s `network-lab` pod logs. `lab-journal-otlp.service` streams systemd and kernel OOM/veth lines to Alloy `:4318` as `{service_name="host-journal"}`. Every scripted or webhook mutation (`fault-rotation`, `lab-circuit-fault.sh`, `workshop-inject-fault.sh`, `join-fault.sh`, `emit-events.sh`, `events-loop.sh`, `lab-fault-webhook.py` incl. 401s, `colocated-watch.sh` remediations) calls `scripts/lab-telemetry-emit.py` (`log`, `fault-state`, `counter`): Loki `{service_name="lab-fault-automation"}`, gauges `lab_scripted_fault_active{actor,device_name,circuit_id}` and `lab_fault_rotation_story_info{story,phase}`, plus a NetBox journal entry when a device is named. Device side: gnmic `state_events` on-change subscription (`gnmi_state_events_*` interface oper/admin state and BGP session-state) and sFlow on every `ethernet-1/*` of `spine1`. BGP state stays on gnmic (no Alloy SNMP BGP forward). Alloy state is the persistent hostPath `/var/lib/alloy-lab` so log positions survive pod restarts; a fresh host replays Docker and state-file logs once. Local check: `python3 local/scripts/test-host-and-audit-telemetry.py`. |
| Import join dashboard | `python3 local/scripts/build-network-join-demo.py` then import script with user's `GRAFANA_URL` + token |
| NetBox-driven discovery | `cp groups/srl-hq.env.netbox.sample groups/srl-hq.env`, set `NETBOX_*` in `.env`, `make netbox-sync && make up` |
| NetBox OSS + Diode + Orb (**AWS colocated**) | `make -C local netbox-colocated` then SoT overlay `python3 local/scripts/netbox-populate.py --profile colocated` and `python3 local/scripts/orb-deploy-colocated.py --dry-diode` so Diode does not recreate `network-lab` ghosts / unused IF-MIB ports — UI: http://network-o11y-netbox-ui-383fcaf9622d867c.elb.us-east-1.amazonaws.com:8000/ (login `admin` / `NETBOX_ADMIN_PASSWORD` in `local/.env`; rotate with `python3 local/scripts/rotate-netbox-admin-password.py`) — [`local/netbox/README.md`](local/netbox/README.md) |
| Orb only (dry-run / re-push) | `make -C local orb-colocated` — [`local/orb/README.md`](local/orb/README.md) |
| NetBox + Ansible change management (NCM / IPAM, big tent) | `python3 local/scripts/ssm-ansible-demo.py prep` once (JSON-RPC on SRL, `srl-local/ansible-runner` image, NetBox mgmt IPs), then `benign` / `drift` / `bad [iface_typo\|bgp_peer_as] [secs]` / `remediate` / `loop-start`. Board: `make -C local ansible-dash` (`STACK2=1` → networko11ydev). Bad changes stay on `leaf-br1` / `leaf-br2` so the workshop hunt and circuit-inhibit demo are untouched. [`local/ansible/README.md`](local/ansible/README.md) |
| Alloy-native SNMP (opt-in, parallel to ktranslate) | Laptop light: `make -C local alloy-snmp-min`. Full Clos: `LAB_ALLOY_SNMP=1` + `make alloy-snmp-up`. Staggered scrapes: **hot** = alerting/troubleshooting (60s: octets/oper), **cold** = names/MAC + **packet counters** (ucast/mcast/bcast) + **errors** + **discards** + IP inventory (`ip_addr`), **topology** = optional LLDP experiments. Device identity is live SNMP `sysName`; `sysObjectID` selects one `snmp_device_info` fingerprint module (`device_base` for unknown sysObjectID) plus tier modules. Do not generate management-IP/name overrides. Fingerprinters and `snmp-network.yml` are one catalog (same convert / same image); unknown `module=` names walk empty or can panic. Each scrape tier is optional (`LAB_ALLOY_SNMP_TIERS=hot` is the minimum useful walk; default `hot,cold`; add `topology` for LLDP/BGP-class). Portable CLI + library: [Mesverrum/snmp-sd](https://github.com/Mesverrum/snmp-sd) (`v0.1.0`). Every vendor pack is split the same way: `{name}` hot (identity/CPU/mem), `{name}_sensors`/`{name}_ext` cold, and one complete `{name}_topo` object. Generic LLDP is folded into every topology object; Cisco/Meraki also fold CDP; BGP/OSPF/ISIS and vendor-private neighbors are folded into that same module. Nokia is `if_mib,nokia_srlinux` / `if_mib_meta,ip_addr,nokia_srlinux_sensors,nokia_srlinux_ext` / `nokia_srlinux_topo`; unknown devices use `device_base_topo`. The colocated collector scans the Docker management subnet; the binary must share L2/L3 with the CIDR (`docker --network clab`) and `--snmp-config` must define the group auth names. BGP neighbor drop/flap is traps/syslog, not a poll interval — [`docs/alloy-network-fork.md`](docs/alloy-network-fork.md). **Traps as logs:** `LAB_ALLOY_SNMPTRAP=1` + `make alloy-snmptrap-up` (`otelcol.receiver.snmptrap`). **Syslog as logs:** `LAB_ALLOY_SYSLOG=1` + `make alloy-syslog-up` (`otelcol.receiver.syslog`, `protocol = "none"`). Both join `device_name` from `snmp-targets.yml`. **Fleet:** `make -C local alloy-fleet-up` enrolls remotecfg (`GC_FM_URL` auto-detected); pipeline `network_o11y_alloy` upsert needs `fleet-management:write` on `GC_FM_TOKEN` (OTLP key is read-only on this stack). River sets CIDRs and auth names; `snmp_config` / `config_file` / `mib_paths` default to the image library. |
| Alloy cutover (colocated k3s) | `LAB_KTRANSLATE=0` + `make -C local alloy-cutover-colocated` — scales ktranslate to 0, enrolls Alloy `remotecfg`, upserts Fleet pipeline `network_o11y_alloy` (SNMP + traps/syslog + netflow; `auths = env("SNMP_AUTHS")`), stubs those from the k3s ConfigMap, and retargets device exporters to Alloy (`:1620` / `:1514` / `:6344` / `:2055`). Local ConfigMap keeps OTLP receive + export. Laptop `make up` still defaults to ktranslate. |
| ktranslate + Alloy fork (colocated) | `LAB_KTRANSLATE=1` + `python3 local/scripts/ssm-alloy-ktranslate-parallel.py` — scales ktranslate back to 1, turns remotecfg off so Fleet cannot bind `:1620`/`:1514`. Devices **dual-write**: ktranslate `:1620`/`:1621`/`:1622`/`:1514`/`:9995`/`:6343` and Alloy `:11620`/`:1515`/`:2055`/`:6344` plus Alloy SNMP scrape. Dual-ship `GC_OTLP_*_2` still fans ktranslate out to networko11ydev. |
| Non-SNMP ktranslate listeners + port registry (colocated k3s) | `generate-k8s-telemetry.py` renders one Deployment per listener (netflow / sflow / syslog). Defaults match the old hard-coded trio (`ktranslate-flow` :9995 meta 9996, `ktranslate-sflow` :6343 meta 9994, `ktranslate-syslog` :1514 meta 9998). Override with gitignored `local/listeners.json` (start from `local/listeners.json.sample`; the Fleet sidecar will write it). The generator fails on any TCP metalisten / UDP listener collision across groups (`METALISTEN_PORT` / `TRAP_PORT`) and listeners, and on reserved host ports (TCP 4317, 4318, 12345, 9100; UDP 11620, 1515, 2055, 6344). Disabled listeners drop out of `kustomization.yaml`; delete their running Deployment by hand. |
| Alloy-native flow (opt-in, parallel to ktranslate) | `LAB_ALLOY_NETFLOW=1` + `make -C local alloy-netflow-up` — contrib `otelcol.receiver.netflow` on `:2055` / sFlow `:6344` (does **not** steal ktranslate `:9995`/`:6343`). Optional `targets` join `flow.sampler_address` → `device_name` from `device-join.yml` (SNMP catalog + fabric clients). Reverse-DNS (`udp_host_cache_size`, same LRU as `loki.source.syslog`) stamps `src_host` / `dst_host`; catalog name on PTR miss. **Metrics (default):** `otelcol.connector.signaltometrics` → `network.io.by_flow` (`integration=alloy-netflow`); PromQL is **`rate()`**, not ktranslate `* 8 / 60`. **Logs:** `LAB_ALLOY_NETFLOW_LOGS=1` punts decoded records onto the existing OTLP logs export (experimental; Loki is not the scale path). Needs `ALLOY_NETWORK_FROM_SOURCE=1` image. |
| Portable ktranslate on Kubernetes (not this Clos lab) | In [KtransToGrafana](https://github.com/Mesverrum/KtransToGrafana): `make k8s-up`. Same groups → generate → discover. Read `k8s/LIMITATIONS.md` first (stable collector IP, PVC device state, replicas=1, no active-active HA). This repo’s `k8s/ktranslate-golden` stays the colocated Clos translator. |
| Alloy SNMP dashboard | `make -C local alloy-snmp-dash` (UID `alloy-snmp-device-details`, curated `snmp_*` names) |
| Alloy SNMP composites | Grafana-managed recording rules (colon names): `make -C local alloy-snmp-recording-rules`. 1m group = memory/octets/util; 5m cold group = errors/s + error %. Packet rates are not recorded. Catalog: [`docs/alloy-network-fork.md`](docs/alloy-network-fork.md) § Computed metrics |
| Conversation / KG | Grafana-managed 4-tuple conversation rules + Endpoint/NetworkDevice/**Interface** entities on **marcnetterfield1**: `make -C local conversation-kg`. Sources are ktranslate flow rollups (`sum_over_time(network_io_by_flow_bytes{integration="ktranslate-netflow"}[5m])`, max across exporters) plus `snmp_CPU` / `ifAdminStatus` / `ifOperStatus` by `snmp_target` and `ifName`. The recording rules still emit `device_name` / `if_interface_name` because those are the KG entity property names (`_kg_labels()` does the mapping). Write with `python3 local/scripts/provision-conversation-kg.py --context networko11ydev --skip-kg`. Drops ephemeral src ports and collector noise. Flow `device_name` is the exporter (client), not the SRL hop — attach is a lab catalog (`client1→leaf1`, …). Interfaces are role-bearing (leaf `ethernet-1/1`, WAN ifAlias, fabric catalog ports) plus currently faulted physical ethernet — not every SNMP iface. Interface CONNECTS_TO Interface from the fabric/WAN catalog **and** live `network_topology_edge_info` when both ports are named (`Eth-*` → `ethernet-*`). KG Interface lookup aliases `src_interface`/`dst_interface`; `peer_interface` is a PROPERTY_MATCH fallback. Endpoint conversations stay ROUTES. Lab clients are **Endpoint** (not Host) so Grafana Host Monitoring preview can own Host later. |
| NetworkDevice Insights | Grafana-managed measurements + KG-labeled alerts: `make -C local network-device-insights`. Alloy `snmp_CPU` / `device:snmp_MemoryUtilization:percent` / `up{job="alloy-snmp"}` / `snmp_ifOperStatus==2`. Leaves the ktranslate ops group in place until cutover. |
| Network alerts | `make -C local network-alerts` (`python3 local/scripts/provision-network-alerts.py --context networko11ydev --folder fxgv9q`). 12 rules in group `Network Lab / ktranslate` on the stock names (`snmp_target`, `ifName`, `snmp_CPU`). The Alloy parallel group was removed 2026-12-11. Writes go through `gcx api` per rule uid, because gcx rewrites the `%2F` in the group name and the group endpoint 404s. |
| Fleet-managed ktranslate (stopgap control plane, not yet applied on colocated) | Grafana Fleet Management on **networko11ydev** (prod-028, instance 1544961) holds `ktrans_site_*` / `ktrans_listener_*` / `ktrans_engine_*` pipelines. `local/fleet-control/sidecar/reconciler.py` v0.3 renders `local/groups/*.env` and `local/listeners.json` and runs `apply-k3s.sh` only with `APPLY_BACKEND=k3s`. Default `render` never applies. Import lab state: `python local/fleet-control/fleet_ctl.py import --groups-dir <dir> --apply` (dry run without `--apply`). Port conflicts block all writes. Details: [`local/fleet-control/README.md`](local/fleet-control/README.md). The lab is still driven by the files and scripts above until the per-group migration is done. |
| WAN circuit fault + inhibit dashboard | Colocated `spine1` WAN ports (`WAN-HQ-BR1` = `ethernet-1/3`, `WAN-HQ-BR2` = `ethernet-1/4`). Token-gated webhook + Grafana board with disable/enable actions: `python3 local/scripts/provision-lab-circuit-fault.py` (UID `lab-circuit-fault`). Alloy-only: parent `snmp_ifOperStatus==2`, child `snmp_tBgpPeerNgConnState != 6` (`role=circuit_parent` inhibits `role=circuit_child`, same `circuit_id`). Catalog: [`local/fixtures/lab-circuits.json`](local/fixtures/lab-circuits.json). On-host: `make -C local circuit-fault` / `circuit-fault-stop`. Workshop hunt stays `leaf1 ethernet-1/1`. |

### Grafana Cloud MCP

If MCP is available, authenticate to the **operator's** stack (same as `GRAFANA_URL` / `GC_OTLP_*`). Use it to run verification PromQL and generate Explore deeplinks — do not assume a specific stack name in docs or queries.

### Grafana dashboard updates — preserve `TabsLayout` (v2 manifest path)

**Full playbook:** [`docs/grafana-dashboard-playbook.md`](docs/grafana-dashboard-playbook.md) — UID migration, legends, heights, marcnetterfield reorg, HTTP v2 when gcx is unavailable.

**Operator PromQL patterns:** [`local/docs/dashboard-query-lessons.md`](local/docs/dashboard-query-lessons.md) — diff tool: `local/scripts/_compare-dashboard-live.py`.

**Hard rule:** **Pull the live dashboard manifest before any edit.** Never push from stale `local/.dash-payloads/` or re-apply hand-rolled queries the operator already fixed in Grafana Assistant. After live edits, update patch scripts only when `_compare-dashboard-live.py` shows the script matches live.

**Audience:** agents patching or importing ktranslate / Network O11y dashboards on Grafana Cloud.

Grafana **v2** dashboards (generation ≥ 2, `spec.layout.kind: TabsLayout`) store tabs in the **App Platform manifest**, not in classic `dashboard.panels` JSON. Updating them through the **legacy** API **flattens tabs into one long scroll** — we hit this on Commvault Device Details (restored from version history).

| Path | Safe for tabbed v2 dashboards? | When to use |
|------|-------------------------------|-------------|
| `gcx dashboards get` → edit manifest → `gcx dashboards update` | **Yes** | Preferred when `gcx --context <stack>` is configured |
| v2 HTTP `GET`/`PUT` on `dashboard.grafana.app/v2` | **Yes** | `GRAFANA_URL` + `GRAFANA_TOKEN` in `local/.env` (WSL without gcx context) |
| `local/scripts/reorganize-marcnetterfield-dashboards.py` | **Yes** | Pull / renumber / friendly UID migration on marcnetterfield1 |
| `local/scripts/patch-iface-bps-fleet.py` | **Yes** | Fleet interface BPS rewrites |
| `gcx assistant dashboard` / `gcx assistant prompt` | **Yes** (OAuth) | New panels/rows — prefer over hand-built JSON; then pull manifest |
| `local/scripts/patch-flow-dashboard-sections.py` | **Yes** | Flow Summary scripted rows (country, transport) |
| `POST /api/dashboards/db` with `{ "dashboard": { ...panels... } }` | **No** on v2 tabbed boards | One-shot **first import** of classic JSON only; never re-save tabbed dashboards this way |
| `local/scripts/patch-iface-bps-60s.py` (legacy HTTP) | **No** on tabbed boards | Avoid; kept for `rewrite_expr()` helper only |
| `local/scripts/audit-commvault-bps.py` | **No** | Deprecated — strips `TabsLayout` |

**Canonical workflow (gcx + v2 manifest):**

```bash
# 1) Read full manifest (note layout.kind)
gcx --context <stack> --agent dashboards get <uid> -o json > /tmp/dash.json

# 2) Patch spec.elements[*].spec (queries, descriptions, etc.) — not top-level panels[]
#    Example: interface bps is rate(ifHCInOctets{...}[$__rate_interval]) * 8 (cumulative counters after the Alloy alignment).
#             The old (kentik_snmp_ifHC*Octets{...}) * 8 / 60 delta-gauge form no longer matches any series.

# 3) Write back via v2 update
gcx --context <stack> --agent dashboards update <uid> -f /tmp/dash.json

# 4) Verify layout survived
gcx --context <stack> --agent dashboards get <uid> -o json \
  | jq '.spec.layout.kind'    # expect "TabsLayout" when started as TabsLayout
```

**KtransToGrafana dashboards (00–04):** JSON source of truth is **[KtransToGrafana](https://github.com/Mesverrum/KtransToGrafana) `dashboards/`** (`KTRANS_UPSTREAM` in `local/.env`, default `../KtransToGrafana`). Push to Grafana Cloud: `make -C local dash-push`. Drift check vs live stack: `make -C local dash-live-sync` (writes `local/.dash-payloads/marcnetterfield-live/`, gitignored).

```bash
# Drift check (optional — after UI/Assistant edits on the stack)
make -C local dash-live-sync

# Push upstream JSON to stack (v2 API — preserves TabsLayout)
make -C local dash-push
```

Committed agent references: ktranslate skills `docs/grafana-network-dashboard-design-patterns.md` + `docs/grafana-network-dashboard-expand-hardware.md`; Alloy fork skills `docs/grafana-alloy-network-dashboard-design-patterns.md` + `docs/grafana-alloy-network-dashboard-expand-hardware.md`; catalog `docs/grafana-network-dashboard-skills-README.md`. Do not attach both families to the same folder. Lab PromQL: `local/docs/dashboard-query-lessons.md`, `local/docs/ktranslate-dashboard-live-snapshot.md`.

UID migration: v2 cannot rename `metadata.name` on PUT (400). Create new UID via POST **without** `deprecatedInternalID` or `resourceVersion`; delete legacy UID after UI check. See playbook § UID migration.

**Legends / heights:** do not blank existing `legendFormat` (`{{ifName}}`, `__auto`, etc.). Only fill empty legends when a panel has 2+ queries with missing formats. Trim oversized text panels (~10 grid units); bump charts below ~8 — avoid half-page whitespace and dashboard-level scroll on normal monitors.

**Fleet helper (interface BPS on kentik SNMP):**

```bash
# Dry-run scan (discovers ktranslate/network-lab dashboards on the stack)
python3 local/scripts/patch-iface-bps-fleet.py <gcx-context> --dry-run

# Patch explicit UIDs (live)
python3 local/scripts/patch-iface-bps-fleet.py networko11ydev ktranslate-device-summary ktranslate-device-details
python3 local/scripts/patch-iface-bps-fleet.py marcnetterfield1 ktranslate-device-summary net-o11y-traffic-sankey
```

Reports: `local/.dash-payloads/bps-v2-patch-report-<context>.json`. Shared query rewrite: `rewrite_expr()` in `local/scripts/patch-iface-bps-60s.py`.

**Post-patch checklist:**

1. `spec.layout.kind` unchanged (`TabsLayout` vs `RowsLayout` / `GridLayout`).
2. `metadata.generation` incremented (update actually landed).
3. UI spot-check: e.g. **04. Network Device Details** still shows all tabs (Interfaces, BGP, …), not one flattened page.
4. Legends readable on multi-series panels; no accidental blank `legendFormat` overwrites.
5. Panel heights: no half-page empty markdown; charts not cramped below ~8 grid units.
6. For BPS panels: no remaining `kentik_snmp_*` names or `* 8 / 60` delta math in the manifest (interface bps is `rate(ifHC*Octets[$__rate_interval]) * 8`).
7. **SQL expression panels:** run every `__expr__` chain through `/api/ds/query` (not just the PromQL), check variable scope including per-tab variables, and confirm each expression returns an empty table, not an error, when any one input is empty. Full checklist: [`.cursor/rules/dashboard-audit-sql-expressions.mdc`](.cursor/rules/dashboard-audit-sql-expressions.mdc).

**If tabs were already flattened:** restore a pre-patch dashboard **version** in Grafana UI (Dashboard settings → Versions), then re-apply patches with the v2 path above.

**MCP note:** prefer read-only MCP (`get_dashboard_summary`, PromQL) for verification. For writes on tabbed v2 dashboards, use **gcx v2** until you have confirmed your MCP `patch_dashboard` / `update_dashboard` path preserves `TabsLayout` (legacy-shaped payloads are unsafe).

**Grafana Assistant:** `gcx login` then `gcx assistant dashboard "…"` or GUI Assistant for dashboard design. Requires OAuth — not the SA token in `.env`. After Assistant edits, copy changes into **KtransToGrafana** `dashboards/` (or run `make -C local dash-live-sync` to detect drift), then `make -C local dash-push`.

**Flow Summary (`ktranslate-flow-summary`):** RowsLayout; live JSON in `.dash-payloads/marcnetterfield-live/`. Use `max_over_time` on `network_io_by_flow_bytes` (not `rate()`). Keep IP + `src_host`/`dst_host` in group-by; country panels must match geomap filters (`network_peer_country!~"Private IP|undefined"`). North-south geomap traffic: client mgmt `172.20.20.*` + `make internet-probes`. Full playbook: [`docs/grafana-dashboard-playbook.md`](docs/grafana-dashboard-playbook.md) § Grafana Assistant · § Flow Summary dashboard.

## Local lab (current phase)

- **Topology:** 1 spine (`spine1`) + 2 leaves (`leaf1`, `leaf2`) + 2 clients (`client1`, `client2`); all SR Linux `ixrd2l`
- **Talk track:** eBGP underlay + EVPN MAC-VRF; clients `172.17.0.1` / `172.17.0.2`
- **Collectors:** `ktranslate_snmp_srl-hq` (golden-path poller), `ktranslate_flow`, `ktranslate_syslog`, **`gnmic`** (incl. LLDP neighbors). Optional: **`topology_exporter`** (`LAB_TOPOLOGY_EXPORTER=1`, `make topology-up`)
- **NetBox Cloud (optional):** `scripts/netbox-populate.py` + `update-netbox-mgmt-ips.py` when `DISCOVERY_SOURCE=netbox` in `groups/srl-hq.env` (`groups/srl-hq.env.netbox.sample`). Colocated SoT overlay (sites, cables, WAN circuits, clients): `python3 local/scripts/netbox-populate.py --profile colocated`. Default bring-up uses **CIDR** discovery (`groups/srl-hq.env.sample`). See [`local/netbox/README.md`](local/netbox/README.md).
- **NetBox OSS + Diode + Orb (prefer AWS):** `make -C local netbox-colocated` on colocated EC2 — UI via `make netbox-ui-tunnel` → http://127.0.0.1:8000/ or the public NLB `:8000`. **SoT is populate** (`python3 local/scripts/netbox-populate.py --profile colocated`: 9 devices, role-bearing ifaces, cables, WAN circuits). Orb discovery stays dry-run after tidy (`python3 local/scripts/orb-deploy-colocated.py --dry-diode`) — live Diode reclutters same-name copies at site `network-lab` plus unused IF-MIB ports. Grafana Cloud reads NetBox via Infinity `netbox-api` (dashboards 20/22/24/25). Inventory audit history stays in NetBox changelog/journal. Orb OTLP → Alloy. Does **not** replace ktranslate SNMP. Docs: [`local/netbox/README.md`](local/netbox/README.md), [`local/orb/README.md`](local/orb/README.md).
- **NetBox OSS (laptop, optional):** `make -C local netbox-oss-up` — avoid on RAM-constrained hosts.
- **ktranslate model:** [KtransToGrafana](https://github.com/Mesverrum/KtransToGrafana) golden path — `groups/*.env` → `make generate` → discovery/polling split (`discover_srl` profile + read-only poller). No root `snmp.yaml` + `snmp_discovery_on_start`
- **SNMP profiles:** bundled in the ktranslate image from [kentik/snmp-profiles](https://github.com/kentik/snmp-profiles). Discovery matches `sysObjectID` → `mib_profile` automatically (e.g. Nokia SR Linux → `nokia-srlinux.yml`). Optional fork: `PROFILE_GIT_URL` in `local/.env` (`make generate` → poller/discovery `profile_git_url`). Private: `KT_GIT_ACCESS_*`. Missing platform? [Profile tutorial](https://github.com/kentik/ktranslate/wiki/Tutorial:-Writing-a-custom-yaml-file-for-SNMP) → PR upstream — do not bind-mount local profile overrides in normal bring-up.
- **Alloy role:** OTLP receive + Docker log scrape (lab containers except ktranslate) → preprocess → OTLP HTTP to Grafana Cloud. ktranslate already tees its own logs (and device syslog/traps) over OTLP via `--tee_logs=true`.
- **Topology graph:** Alloy SNMP topology walks are scraped into **`prometheus.network_topology "fabric"`** (fork component), which reconciles LLDP/CDP/BGP samples and forwards only `network_topology_device_info` / `network_topology_edge_info` (`inference=alloy`, `evidence=nokia_bgp_peer` on SR Linux, whose SNMP agent returns no IEEE LLDP rem table). BGP peers resolve to device names from each device's own `local_address` (`tBgpPeerNgLocalAddress` lookup in snmp-sd `nokia_srlinux_topo`); there is no alias catalog — `alloy_prometheus_network_topology_unresolved_sessions` counts peers nobody claims. gnmic LLDP is parked from the topology fork (2026-12-13): neighbor leaves go straight to Grafana as `gnmi_lldp_neighbors_*` series (labels `source`, `interface_name`, neighbor name in `value`), and the adjacency dashboard's panel 1007 reads them. The fork (topology-exporter `/v1/metrics` → `graph.Reconcile`, Alloy scrape of `:9100`) is archived in `local/docs/history/topology-fork.md`. Do not run `alloy-topology-glue-colocated.sh` while it is parked. Exporter restart keeps last-known edges from `snapshot.json` (`graph_stale=1`) until ingest has samples — empty buffer must not overwrite the snapshot. **Redeploy rule:** every device, module, and neighbor comes from discovery/collection, never a typed catalog — `.cursor/rules/redeploy-real-discovery.mdc`.
- **Topology exporter image:** only when enabled — `make -C local topology-exporter-image` then `make topology-up`
- **NetBox + Ansible (NCM / IPAM big-tent slice, colocated):** [`local/ansible/`](local/ansible/README.md) — `netbox.netbox.nb_inventory` → `nokia.srlinux.config` over JSON-RPC; `runner.py` ships every run to Alloy OTLP (`{service_name="ansible-runner"}`, `ansible_playbook_last_run_*`, `ansible_drift_detected`, `ansible_change_active`) and NetBox journal. Loop = golden 15m / drift 5m / catalogued bad change on a branch leaf ~hourly with auto-remediate. Board `lab-netbox-ansible-ncm`, alerts `Network Lab / ncm`, webhook `/v1/ansible/*`. SSM: `python3 local/scripts/ssm-ansible-demo.py prep|benign|drift|bad|remediate|loop-start`.
- **Deferred:** full 2-spine/3-leaf Clos, local LGTM stack

### Bring-up (macOS or WSL/Linux)

```bash
cd local
cp .env.example .env          # set GC_OTLP_URL, GC_OTLP_ACCOUNT, GC_OTLP_KEY
cp groups/srl-hq.env.sample groups/srl-hq.env
make generate
# Linux/WSL only: sudo chown -R 1000:1000 config state
make up
make traffic
```

**macOS:** `brew install containerlab yq gettext`; Docker Desktop **10–12 GB** RAM.
Set OTLP creds in `.env` or `python3 scripts/retarget-otlp-gc.py --write`. Apple Silicon
uses amd64 emulation — slower but supported. See `local/README.md` → macOS quick reference.

**WSL (Windows):** clone inside WSL on ext4 (`git clone … ~/projects/network-o11y-demo`). Do **not** run the lab from `/mnt/c/...` — ContainerLab cannot reliably commit SR Linux config on drvfs. Agents on Windows invoke WSL explicitly, e.g. `wsl -e bash -lc 'cd ~/projects/network-o11y-demo/local && make up'`, or use `.\oneclick\deploy.ps1`.

`make up` **staggers** fabric sr_cli readiness and collectors with `LAB_STAGGER_SECS`
(default 25) pauses. Use `make up-parallel` or `LAB_STAGGER=0` to disable.
`make stabilize` honors `LAB_STAGGER` for collector bring-up.

Optional NetBox Cloud discovery: `cp groups/srl-hq.env.netbox.sample groups/srl-hq.env`, set `NETBOX_*` in `.env`, then `make generate && make netbox-sync && make up`.

From repo root: `make local-up` / `make local-down` / `make local-help`.

Agents on Windows must use a WSL ext4 checkout — e.g. `wsl -e bash -lc 'cd ~/projects/network-o11y-demo/local && make up'`.

### Operational gotchas

1. **ContainerLab mgmt network is `clab`** (v0.72+ shared bridge), not `srl-local`. Set `CLAB_NETWORK=clab` in `.env`.
2. **Shell scripts must be LF** (CRLF breaks `set -o pipefail`). `.gitattributes` forces LF under `local/`.
3. **Alloy comments are `//`**, not `#`.
4. **`state/devices-*.yaml` is mutable** (discovery writes device lists); never commit `config/` / `state/` / `groups/*.env`. UID 1000 must own `config/` and `state/`.
5. **Syslog / SNMP traps:** pipe into `sr_cli` via `docker exec -i` (non-interactive); see `local/scripts/syslog-config.sh` and `snmp-trap-config.sh`. Both must use **mgmt** (`system logging network-instance mgmt`, trap-group `network-instance mgmt`) or packets never leave the box. **Default trap sink** is the SNMP poller (`ktranslate_snmp_srl-hq`, UDP `:1620`). With `LAB_ALLOY_SNMPTRAP=1` (or snmp-min), the trap-group is retargeted to Alloy `otelcol.receiver.snmptrap` on `:1620` — Loki `{service_name="alloy-snmptrap"}` after OTLP export. **Default syslog sink** is `ktranslate_syslog` `:1514`. With `LAB_ALLOY_SYSLOG=1` (or snmp-min), remote-server points at Alloy `otelcol.receiver.syslog` `:1514` (`protocol = "none"`) — Loki `{service_name="alloy-syslog"}`. Both stamp `device_name` from the SNMP catalog. One-shot: `make -C local emit-events`. Periodic: `make -C local events-loop` (synthetic traps ~3m, real flaps ~5m; `events-stop` / `events-status`).
6. **Windows / WSL:** clone and run the lab **only** on WSL native ext4 (`~/…`), never `/mnt/c/…`. drvfs breaks ContainerLab postdeploy for SR Linux startup config. **Do not** run `clab deploy --reconfigure` unless the user explicitly asks — it SIGTERM-stops all lab containers (exit 143), which looks like a crash but is not OOM.
7. **SNMP on mgmt:** fabric cfg + `enable-snmp-srl.sh` must set `network-instance mgmt` and `access-group ag1` + `community-entry ce1 community public`. Without both, SNMP/gNMI stay `oper-state down` and ktranslate gets `connection refused` on :161 — devices can look "up" while Grafana has no `snmp_*`. See playbook **SNMP diagnosis**.
8. **Recovery without redeploy:** `make -C local stabilize` — `docker start` stopped SRL nodes, apply fabric, NetBox sync, discover, softflowd/syslog/traps. Not a memory issue: SRL exits with code 143 (SIGTERM), `OOMKilled=false`.

### Metrics to expect in Grafana Cloud

| Stream | PromQL / check |
|--------|----------------|
| SNMP | `count by (snmp_target) (snmp_CPU)` → spine1, leaf1, leaf2; `count({job_snmp="integrations/snmp"})` for volume. **Not** `kentik_snmp_DeviceMetrics`, and `kentik_snmp_*` only exists before Alloy renames it. ktranslate stamps `tags_snmp_group`, which Alloy renames to **`snmp_group`**. Alloy discovers one management subnet using live `sysName`; scrape relabeling stamps **`snmp_group`** as `hq` / `branch1` / `branch2` from the lab naming convention. The site label does not control identity or target selection. Filter dashboards with `snmp_group=~"$snmp_group"`. Deeper inventory (role, CMDB site) → NetBox, not a second Prometheus label. Discovery health is `discovery_snmp_*{job="alloy"}` (not `integrations/alloy`). |
| NetFlow | `count(network_io_by_flow_bytes)`; throughput `sum(network_io_by_flow_bytes) * 8 / 60` — **not** `rate(network_io_by_flow[…])` |
| Syslog | OTLP logs via ktranslate `--tee_logs` (`service_name` ≈ `ktranslate`, `tags.container_service=syslog`) |
| Docker stdout | Alloy `loki.source.docker` → OTLP (`collector=docker`, `service_name` = container: `topology_exporter`, `spine1`, …). ktranslate containers skipped (already teed) |
| gNMI | `{job="gnmic"}` — OTEL metric names often use `:` separators, e.g. `gnmi_bgp_neighbors_…:bgp_neighbor_session_state` |
| Topology devices | `network_topology_device_info{tester_id="network-lab"}` — `site` label `hq` (laptop) or `hq`/`branch1`/`branch2` (colocated) |
| Topology edges | `network_topology_edge_info{tester_id="network-lab"}` (gnmic LLDP → Alloy remap) |
| Mgmt API catalog | `srl_mgmt_api_capability_info{tester_id="network-lab"}` — live APIs (`enabled_in_lab="true"`) plus **mock** entries for documented APIs not turned on in the lab (NETCONF, JSON-RPC, gNOI, gRIBI). Catalog: `local/fixtures/srl-mgmt-api-catalog.json`; samples: `local/fixtures/srl-mock/`. Re-export: `make -C local mgmt-api-mock`. |
| Flex gap-fill (optional) | `srl_flex_poc_ssh_up` / `srl_flex_poc_bgp_peers_up` from `make -C local telegraf-poc` (SSH + jq parse → OTLP; nri-flex analog — `local/telegraf-flex-poc/`) |

**SR Linux management plane (lab vs platform):** devices expose northbound APIs on **`network-instance mgmt`** (ContainerLab `clab` bridge). **Enabled here:** gNMI `:57400` (gnmic), SNMP, syslog, traps, sFlow. **Not enabled but catalogued with mock fixtures:** NETCONF `:830`, JSON-RPC HTTPS `/jsonrpc`, gNOI/gRIBI (gRPC, same port as gNMI). See `local/fixtures/README.md`.

Dashboards under [`grafana/dashboards/`](grafana/dashboards/) were authored for the **AWS** lab (`integrations/snmp`, gNMI). Many panels will be empty against the local ktranslate path until queries are retargeted. Folder in GC (if imported): **Network Lab** (`network-lab`).

Topology dashboards (adapted for this lab):

| UID | Title |
|-----|-------|
| `lab-topology-graph` | Network Topology (topology-exporter) |
| `lab-topology-health` | Topology Exporter Health |
| `lab-ktranslate-flow` | Network Flow Summary (ktranslate) — `network_io_by_flow_bytes` from softflowd + spine sFlow |
| `lab-network-join-demo` | Network join demo (SIG model) — flows + LLDP subway + SNMP errors/CPU |

JSON payloads: `local/.dash-payloads/topology/`, `local/.dash-payloads/network-join-demo.json`, `local/.dash-payloads/ktranslate-import/lab-ktranslate-flow.json`. Skip `topology-schedule` (long-running mutator harness only).

**Ktranslate dashboards (marcnetterfield1 / Network Lab folder):** friendly UIDs, numbered 00–04. **Source of truth:** KtransToGrafana `dashboards/`. **Playbook:** [`docs/grafana-dashboard-playbook.md`](docs/grafana-dashboard-playbook.md). Push: `make -C local dash-push`. Drift check: `make -C local dash-live-sync`.

| # | UID | Title |
|---|-----|-------|
| 00 | `ktranslate-architecture` | Ktranslate Architecture |
| 01 | `ktranslate-health` | Ktranslate Health (CHF / jchf) |
| 02 | `ktranslate-flow-summary` | Network Flow Summary |
| 03 | `ktranslate-device-summary` | Network Device Summary |
| 04 | `ktranslate-device-details` | Network Device Details (TabsLayout) |

**ktranslate dashboards on networko11ydev:** all of 00–10 live in Marc's folder [`fxgv9q`](https://networko11ydev.grafana.net/dashboards/f/fxgv9q) (title "ktranslate", same folder as the Fleet Control page). `network-lab` on networko11ydev is Colin's; do not push there. `make -C local dash-push` targets `GRAFANA_URL` in `local/.env` (marcnetterfield1), where the JSON's `network-lab` folder is correct. `gcx dashboards list` truncates on this stack; use `/api/search?type=dash-db&limit=5000` to see everything.

**Alloy network fork dashboards: deleted from networko11ydev 2026-12-11** (A0–A4, folder `fb9d2s`, and its nine `Network Lab / alloy-snmp composites` recording rules). The fork is retired, and with "All" selected the boards were showing ktranslate `snmp_*` series under Alloy titles. Do not recreate them. Historical notes follow. A0–A4, queries on `snmp_*` / `alloy_network_io_by_flow_bytes` / Loki `{service_name="alloy-snmptrap"|"alloy-syslog"}`. A3/A4 Connections use topology-exporter `network_topology_edge_info{tester_id="network-lab"}` for BGP + LLDP because raw topology-tier walks stay out of Mimir. Patch sources: `python3 local/scripts/patch-alloy-topology-connections.py` and `python3 local/scripts/patch-alloy-dashboard-skill-findings.py` (stale ktranslate cleanup, flow counter semantics, instant stats, graph-stale panel); recreate fork copies: `python3 local/scripts/clone-alloy-folder-networko11ydev.py`. Recording rules: `python3 local/scripts/provision-alloy-snmp-recording-rules.py --stack2 --folder fb9d2s`.

| # | UID | Title |
|---|-----|-------|
| A0 | `alloy-architecture` | Alloy Architecture |
| A1 | `alloy-health` | Alloy Health (`rebuild-alloy-health.py` — scrape/flow/events, not CHF) |
| A2 | `alloy-flow-summary` | Alloy Flow Summary |
| A3 | `alloy-device-summary` | Alloy Device Summary |
| A4 | `alloy-device-details` | Alloy Device Details |

**Architecture guide (KtransToGrafana):** UID `ktranslate-architecture` (**00.**). Re-sync text panels from upstream docs: `python3 local/scripts/build-ktrans-arch-dashboard.py --context <gcx-context>` (gcx v2 manifest path — preserves `GridLayout`).

**Collector health (ktranslate CHF / jchf):** UID `ktranslate-health` (**01.**). Maps [New Relic container health](https://docs.newrelic.com/docs/network-performance-monitoring/advanced/ktranslate-container-health/) metrics to OTLP names (`kentik_ktranslate_chf_kkc_*`). Facet by **`service_name`** (`ktranslate-snmp-*`, `ktranslate-flow-*`, `ktranslate-sflow-*`, `ktranslate-syslog-*`). Patch script: `python3 local/scripts/patch-ktranslate-health-dashboard.py` (v2 TabsLayout-safe). Flow **rollups** carry datapoint label `integration=ktranslate-netflow` (Alloy does not rewrite resource `service.name`). Each ktranslate container sets its own `OTEL_SERVICE_NAME`. **Upstream fix (pending):** [Mesverrum/ktranslate `fix/otel-chf-flow-only`](https://github.com/Mesverrum/ktranslate/tree/fix/otel-chf-flow-only). **Local test image until merge:** `make -C local ktranslate-dev-image` → `KTRANSLATE_IMAGE=srl-local/ktranslate:otel-chf-dev` in `.env` → `make -C local ktranslate-dev-recreate`. Verify: `bash local/scripts/verify-chf-grafana.sh`.

**Flow dashboard:** UID `lab-ktranslate-flow` (local lab) or `ktranslate-flow-summary` (marcnetterfield1). Adapted from the ktranslate **02. Network Flow Summary** pattern. Rebuild/import lab copy: `python3 local/scripts/build-ktranslate-flow-dashboard.py` then `python3 local/scripts/import-ktranslate-flow-dashboard.py` (prefers `gcx --context networko11ydev`). Pull live Assistant edits: `python3 local/scripts/download-flow-dashboard.py`. Patch helpers: `patch-ktranslate-flow-dashboard.py`, `patch-flow-dashboard-sections.py`, `verify-flow-countries.py`. Playbook: [`docs/grafana-dashboard-playbook.md`](../docs/grafana-dashboard-playbook.md) § Flow Summary dashboard.

**Join demo:** UID `lab-network-join-demo`, folder `network-lab`. Section **0** pairs Tempo `clos-join-demo` spans with softflowd flows on shared `$peer_addr`/`$peer_port` (default `172.17.0.2:8080`). Rebuild/import: `python3 local/scripts/build-network-join-demo.py` then `python3 local/scripts/import-network-join-demo-gcx.py` (or `import-network-join-demo.sh` with `GRAFANA_URL` + `GRAFANA_TOKEN`). After `ktranslate_flow` recreate, agent runs `make -C local softflowd` (also automatic after `make ktranslate-dev-recreate`).

**Clos join app (phase 2 traces):** minimal OTel Go HTTP client/server on EVPN clients — `make -C local join-app` (`local/join-app/`, `scripts/join-app.sh`). client1 `172.17.0.1` → client2 `172.17.0.2:8080` over the Clos; traces → Alloy `:4317` as `service.name=clos-join-demo` with `network.peer.*` / `server.address` for 5-tuple join vs softflowd (`network_peer_port="8080"`). Also exports `clos_join_entity_info` / `clos_join_edge_info` for the dashboard subway overlay (`runs_on` / `attached`). Stop: `make -C local join-app-stop`. Talk-track fault: `make -C local join-fault` / `join-fault-stop` (`scripts/join-fault.sh` — tc netem on client `eth1`); Investigation row on `lab-network-join-demo`. **Identity tabs:** parallel `entity_demo_*` datasets (`demo_model=hostname|hostname_poison|mac_alias|address|iface|edge_attrs|vrf`) prove/disprove OTel entity open questions — Q3: attrs-on-edge vs MAC-VRF as `network.vrf`.

**OTLP / Grafana Cloud:** copy `local/.env.example` → `local/.env` and set `GC_OTLP_URL`, `GC_OTLP_ACCOUNT`, `GC_OTLP_KEY` from your stack's OpenTelemetry connection. Extra sink: `GC_OTLP_*_2` (networko11ydev). Do not set `GC_OTLP_*_3` for `befd61marcnetterfield879`; that stack was deleted. `make generate` renders `alloy/otlp-export.generated.alloy` to fan-out metrics/logs/traces. Optional `LAB_TESTER_ID` (default `network-lab`) labels topology and entity metrics. Merge helper: `python3 local/scripts/retarget-otlp-gc.py --write`. Restart Alloy after changing OTLP env: `docker compose … up -d --force-recreate alloy` (or `make up`).

## AWS / EKS path (unchanged)

See root [`README.md`](README.md) and `make post-03` … `post-06`. Uses Clabbernetes, Alloy SNMP exporter historically, gnmic, NetBox, Ansible. Do not mix those collector assumptions into `local/` work.

## Secrets — never commit

- `local/.env`, `local/groups/*.env`, `local/state/`, `local/config/`
- `k8s/telemetry/grafana-cloud-secret.yaml`, `grafana-cloud-api.token`, `grafana-cloud.instance`
- Terraform `*.tfvars`, AWS keys

## Grafana Cloud MCP

If the Grafana Cloud MCP server is available and authenticated, prefer it for Explore queries and deeplinks. Point MCP at **your** Grafana Cloud stack (the same one as `GRAFANA_URL` / `GC_OTLP_*` in `local/.env`).

**Dashboard writes on tabbed v2 boards:** use the [**v2 manifest / gcx path**](#grafana-dashboard-updates--preserve-tabslayout-v2-manifest-path) (`dashboards get` → edit `spec.elements` → `dashboards update`). Do **not** use `POST /api/dashboards/db` or legacy patch scripts on `TabsLayout` dashboards.

## Blog / docs map

Series outline: [`blog/blog-series-overview.md`](blog/blog-series-overview.md). Local lab does not yet map 1:1 to every post (posts 3–6 assume K8s/NetBox/Ansible).

## Agent maintenance rule

When a session changes bring-up, topology, collectors, network names, or metric contracts, update:

1. This file (`AGENTS.md`)
2. Relevant `.cursor/rules/*.mdc`
3. [`local/README.md`](local/README.md) if operator-facing steps changed

Keep the working tree in sync with git. Pattern: latest image, then the change, then test, then commit and push if it works. Do not leave a dirty catalog, fixture tree, or component change on the laptop; the same rule applies to sibling `alloy` (`network-snmp`) and `snmp-sd`. After an Alloy image convert, restore `../alloy/snmp/` to HEAD — the library source of truth is snmp-sd. Scratch `_*.sh` / `tmp-*` stay gitignored.
