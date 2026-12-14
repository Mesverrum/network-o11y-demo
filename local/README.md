# Local lab — Docker + ContainerLab + Compose (laptop)

> **AI agents:** follow **[AGENTS.md](../AGENTS.md)** → *Agent playbook — run the local lab on the operator's stack* before running commands.

Speakable Clos on a 16 GB laptop: **1 spine, 2 leaves, 2 clients**. Runs on
**macOS** (Docker Desktop) or **Linux** (WSL2 / native).

Collector stack follows the **[KtransToGrafana](https://github.com/Mesverrum/KtransToGrafana) golden path**:
credential groups under `groups/`, discovery/polling split, Alloy OTLP forwarder
with official netflow remapping, and `deployment.host` tagging. Clos extras
(gNMI incl. LLDP) sit alongside that pattern. **topology_exporter** is optional (`LAB_TOPOLOGY_EXPORTER=1` + `make topology-up`) to save RAM.

The AWS/EKS path under `../k8s/` and `../terraform/` is unchanged.

**New to networking or ktranslate?** See **[docs/network-observability-primer.md](../docs/network-observability-primer.md)** — terminology, telemetry types, pain points, and how this stack maps to Grafana Cloud.

## Talk-track topology

```
        spine1 (AS 201)
         /         \
     leaf1         leaf2
    (AS 101)      (AS 102)
       |             |
    client1       client2
   172.17.0.1    172.17.0.2
```

| Stream | Path |
|--------|------|
| SNMP | SR Linux → `ktranslate_snmp_srl-hq` → Alloy → Grafana Cloud (`snmp_*` and stock `if*` names) |
| NetFlow | softflowd on clients → `ktranslate_flow` → Alloy → GC (`network_io_by_flow`) |
| Syslog | SR Linux → `ktranslate_syslog` → Alloy → GC |
| gNMI | SR Linux → `gnmic` (OTLP) → Alloy → GC (`gnmi_*`, `job="gnmic"`) |
| Topology devices | Optional: `topology_exporter` (OTLP) → `network_topology_device_info` — off by default |
| Topology edges | gnmic / SNMP topology → Alloy fork → exporter Reconcile → Alloy scrape `:9100` → GC (`network_topology_edge_info`) |
| Mgmt API catalog | `fixtures/srl-mgmt-api-catalog.json` + mock payloads → `mgmt-api-mock` (OTLP) → GC (`srl_mgmt_api_capability_info`; NETCONF/JSON-RPC/gNOI/gRIBI shown even when not enabled on devices) |
| Flex-style gap-fill (optional) | `make telegraf-poc` — Telegraf `inputs.exec` + SSH/`jq` parse → OTLP (`srl_flex_poc_ssh_up`, `srl_flex_poc_bgp_peers_up`; see `local/telegraf-flex-poc/`) |

NetBox Cloud is **optional** for inventory-driven discovery (`groups/srl-hq.env.netbox.sample`). Default bring-up uses **CIDR** targets from ContainerLab mgmt IPs (`groups/srl-hq.env.sample`). See [`local/netbox/README.md`](local/netbox/README.md).

**Note:** Stock SR Linux SNMP does not export the IEEE LLDP rem-table (LLDP protocol is still enabled). gnmic LLDP neighbor leaves go straight to Grafana Cloud as `gnmi_lldp_neighbors_*` series (one per link). The topology-exporter fork that reconciled them into `network_topology_edge_info` is parked, see [`docs/history/topology-fork.md`](docs/history/topology-fork.md).

## Prerequisites

> **macOS:** ContainerLab does **not** run natively on macOS (no darwin binary;
> it needs a Linux kernel). On a Mac, run the whole lab inside a Linux VM —
> see **[docs/macos-orbstack-setup.md](../docs/macos-orbstack-setup.md)** for the
> OrbStack path (install VM → toolchain → clone to ext4 → bring-up → gotchas).
> Docker Desktop alone is not sufficient.

| | **macOS (inside OrbStack Linux VM)** | **WSL2 / Linux** |
|---|-----------|------------------|
| Docker | Docker Engine **inside** the VM (`apt install docker.io docker-compose-v2`); give the VM **10–12 GB** RAM | [Docker Desktop](https://docs.docker.com/desktop/setup/install/windows-install/) (WSL2 backend) or Docker Engine in WSL |
| ContainerLab | inside the VM: `bash -c "$(curl -sL https://get.containerlab.dev)"` — **no** macOS-host binary ([macOS guide](https://containerlab.dev/macos/)) | [ContainerLab](https://containerlab.dev/install/) (`containerlab` or `clab`) |
| CLI tools | inside the VM: `apt install make gettext-base` + mikefarah `yq` binary | `sudo apt install yq gettext-base` |
| Grafana Cloud | OTLP credentials from **Connections → OpenTelemetry** (`GC_OTLP_URL`, account, key) | same |

**Apple Silicon (M1/M2/M3):** SR Linux and several images are `linux/amd64`. Docker runs them under emulation — expect slower first boot and longer `make up` (~15 min). A 16 GB Mac with 10+ GB for the VM is recommended.

**Windows (WSL2):** clone the repo **inside** your Linux distro on native ext4 — not under `/mnt/c`. ContainerLab cannot reliably commit SR Linux startup config on the Windows drvfs mount. From PowerShell you can still use Cursor on the Windows side; run lab commands via WSL (`wsl -e bash -lc 'cd ~/projects/network-o11y-demo/local && make up'`) or use **`.\oneclick\deploy.ps1`**, which clones to `~/network-o11y-demo` for you.

```bash
# Inside WSL (Ubuntu, etc.)
cd ~
git clone https://github.com/Mesverrum/network-o11y-demo.git
cd network-o11y-demo/local
```

**macOS** uses an OrbStack Linux VM with the same rule: clone on the VM's native disk, not a shared `/Users` mount — see [macOS quick reference](#macos-quick-reference) and [docs/macos-orbstack-setup.md](../docs/macos-orbstack-setup.md).

## First-time setup (all platforms)

```bash
cd local
cp .env.example .env
# Edit .env: set GC_OTLP_URL, GC_OTLP_ACCOUNT, GC_OTLP_KEY
# Optional: LAB_TESTER_ID=network-lab  (topology/entity label; else KTRANS_HOST or hostname)

cp groups/srl-hq.env.sample groups/srl-hq.env
make generate
```

**Linux / WSL only** (discovery writes as uid 1000):

```bash
sudo chown -R 1000:1000 config state
```

On macOS, `chown` is usually not required unless discovery fails with permission errors on `config/` or `state/`.

## Bring-up

```bash
make check
make up          # staggered: fabric + all collectors + flows/syslog/traps/traffic/events
make status
```

`make up` (default) staggers fabric nodes and telemetry collectors with
`LAB_STAGGER_SECS` pauses, configures **softflowd, sFlow, syslog, SNMP traps,
lab DNS**, starts **client traffic**, **internet probes**, and the **events-loop** (synthetic traps +
periodic link flaps). Disable auto workloads in `.env`: `LAB_AUTO_TRAFFIC=0`
and/or `LAB_AUTO_EVENTS=0`.

`make generate` also writes `compose-host.generated.env` (resolved `KTRANS_HOST` /
`deployment.host`) so every compose path gets hostname suffixes without editing
`.env` per machine.

`make up` prints `deployment.host`, starts the stack, syncs the clab mgmt **CIDR**
into `groups/srl-hq.env` TARGETS, then runs **SNMP discovery** (`make snmp-discover`)
to populate `state/devices-srl-hq.yaml` (no hand-edited device IPs).

Tear down:

```bash
make down
```

## Verify in Grafana Cloud

Explore → Prometheus (ktranslate OTLP path — **not** AWS `integrations/snmp` metric names):

```promql
count by (snmp_target) (snmp_CPU)
```

```promql
count({__name__=~"kentik_snmp.*"})
```

(`kentik_snmp_DeviceMetrics` does **not** exist here — empty result is not an SNMP failure.)

```promql
count(network_io_by_flow_bytes)
```

```promql
sum(network_io_by_flow_bytes) * 8 / 60
```

```promql
topk(20, network_io_by_flow_bytes)
```

**Network join demo dashboard** (SIG UX: conversations + Clos LLDP subway + packet-relevant SNMP): UID `lab-network-join-demo` in folder `network-lab`. Payload: `.dash-payloads/network-join-demo.json`. Import: `python3 scripts/build-network-join-demo.py` then `python3 scripts/import-network-join-demo-gcx.py` (set `GCX_BIN` + `GCX_CONTEXT`, or `GRAFANA_URL` + `GRAFANA_TOKEN` in `.env` and use `scripts/import-network-join-demo.sh`). OTLP: set `GC_OTLP_*` in `.env` (helper: `python3 scripts/retarget-otlp-gc.py --write`). If flows vanish after recreate: `make softflowd`. **Identity tab** (`demo_model` variable): parallel `entity_demo_*` datasets for hostname / poison / mac_alias / address / iface / edge_attrs / vrf.

**Flow dashboard** (ktranslate NetFlow/sFlow): UID `lab-ktranslate-flow` in folder `network-lab`. Panels use `network_io_by_flow_bytes` with exporter/src/dst/protocol variables (same layout as marcnetterfield1 **02. Network Flow Summary**, UID `ktranslate-flow-summary`). Rebuild/import: `python3 scripts/build-ktranslate-flow-dashboard.py` then `python3 scripts/import-ktranslate-flow-dashboard.py` (`gcx --context networko11ydev` preferred).

**Grafana dashboard edits (v2 / TabsLayout):** edit in **[KtransToGrafana](https://github.com/Mesverrum/KtransToGrafana) `dashboards/`**; push with `make -C local dash-push`; drift check `make -C local dash-live-sync`. Skills: [`docs/grafana-network-dashboard-skills-README.md`](../docs/grafana-network-dashboard-skills-README.md). PromQL notes: `local/docs/dashboard-query-lessons.md`. Playbook: [`docs/grafana-dashboard-playbook.md`](../docs/grafana-dashboard-playbook.md).

**Sanity-check flow counting** (series count + byte rates vs known lab traffic):

```bash
make softflowd          # after compose recreate — softflowd target IP drifts
make traffic            # steady 3M+1M UDP + ping between 172.17.0.1 / 172.17.0.2
make validate-flow-counts              # path check + PromQL vs dashboard
make validate-flow-counts ARGS="--burst --wait 90"   # optional controlled iperf burst
```

Checks: `count(network_io_by_flow_bytes)` (active conversations), top-5 tuples on `172.17.0.0/16`, and total bps via `sum(network_io_by_flow_bytes) * 8 / 60` (ktranslate rollup gauge; `rate()` often under-reports). Report: `.dash-payloads/flow-validate-report.json`. Expect ~4 Mbps steady from `traffic.sh`; allow ±50% for UDP overhead and burst idle cycles.

**Clos join app (app↔network):** `make join-app` deploys a tiny OTel Go HTTP client on `client1` and server on `client2` (`172.17.0.1`→`172.17.0.2:8080` over EVPN). Traces land in Tempo as `service.name=clos-join-demo` with `network.peer.*` / `server.address` join keys; softflowd should show `network_peer_port="8080"`. Source: `join-app/`. Stop: `make join-app-stop`. Talk track: dashboard **Investigation** row → `make join-fault` (netem 200 ms/1 % on client `eth1`) → watch app p95 climb → `make join-fault-stop`.

```promql
count by (device_id) (network_topology_device_info{tester_id="network-lab"})
```

```promql
count by (src_device, dst_device) (network_topology_edge_info{tester_id="network-lab"})
```

(`network_topology_device_info` requires optional `topology_exporter` — see `make topology-up`.)

Syslog/logs appear under the OTLP → Loki path for `service.name=ktranslate-syslog` (plus `-<host>` when `KTRANS_HOST` is set).

**Optional topology_exporter** (SNMP device graph + BGP; saves ~hundreds of MB RAM when off):

```bash
# In .env: LAB_TOPOLOGY_EXPORTER=1
make topology-exporter-image   # first time only
make topology-up
```

**Optional Alloy-native SNMP** (does **not** replace ktranslate; native metric names; Prometheus SD for module+auth mapping):

```bash
# Sibling clone of https://github.com/Mesverrum/alloy branch network-snmp
make alloy-network-image
# Lightweight proof (1× SRL, no traffic/ktranslate) — preferred on a RAM-constrained laptop:
make alloy-snmp-min
# Full Clos in parallel with ktranslate:
# In .env: ALLOY_IMAGE=srl-local/alloy:network-dev  and  LAB_ALLOY_SNMP=1
make alloy-snmp-up          # discover + recreate (or: make alloy-snmp-discover)
make alloy-snmp-dash
make alloy-snmp-recording-rules   # 1m: memory/octets/util; 5m: errors/s + error % (colon names)
```

Discovery scans the Docker `clab` management subnet. Live `sysName` supplies
`device_name`, and `sysObjectID` selects hot/cold/topology modules; no generated
device-name/IP inventory or topology name pins are required. Set
`ALLOY_SNMP_CIDRS` only for routed or external networks.

**Optional Alloy-native flow** (does **not** replace ktranslate; needs from-source image):

```bash
# In .env: ALLOY_IMAGE=srl-local/alloy:network-dev  and  LAB_ALLOY_NETFLOW=1
# Metrics (default): signaltometrics → network.io.by_flow  (PromQL: rate(), not *8/60)
# Logs (opt-in):     LAB_ALLOY_NETFLOW_LOGS=1
ALLOY_NETWORK_FROM_SOURCE=1 make alloy-network-image
make alloy-netflow-up
```

See [`docs/alloy-network-fork.md`](../docs/alloy-network-fork.md).

## Useful targets

| Target | Purpose |
|--------|---------|
| `make generate` | Render `config/*`, `compose-groups.generated.yaml`, `compose-catalog.generated.yaml` from `groups/*.env` |
| `make discover GROUP=srl-hq` | One-shot SNMP discovery for one group (requires alloy up) |
| `make discover-all` / `make snmp-discover` | Sync clab mgmt CIDR + discover all groups + reload collectors |
| `make host` | Print resolved `deployment.host` |
| `make logs` | Tail Alloy + ktranslate |
| `make snmp-targets` | Sync `groups/*.env` TARGETS to live clab mgmt CIDR + `make generate` |
| `make snmp-check` | TARGETS CIDR vs live IPs, devices yaml, snmpget, Grafana SNMP series |
| `make snmp-recover` | After clab IP drift: enable SNMP + `snmp-discover` (`finish-bringup.sh`) |
| `make finish-flows` | EVPN + softflowd + traffic + verify flows in Grafana |
| `make lab-log-status` | Tail `state/lab-actions.log` + `docker-events.log` (container stop audit) |

For the AWS colocated parallel lab, use `python3 local/scripts/ssm-alloy-ktranslate-parallel.py`
after a fabric redeploy. It refreshes Alloy SNMP discovery, ktranslate device catalogs,
gNMI targets, and flow/event destinations before restarting the collectors.
| `make netbox-populate` | Seed NetBox Clos SoT (sites, roles, cables, IPAM, WAN circuits). Colocated: `python3 local/scripts/netbox-populate.py --profile colocated` (tidies Orb ghosts / unused ports). Keep Diode dry-run: `python3 local/scripts/orb-deploy-colocated.py --dry-diode` |
| `make netbox-sync-mgmt` | Refresh NetBox spine/leaf mgmt IPs from clab (NetBox mode only) |
| `make netbox-sync` | Populate + mgmt sync — optional; see `local/netbox/README.md` |
| `make fabric-up` | Deploy SRL fabric only (no collectors) |
| `make fabric-apply` | (Re)apply `configs/fabric/*.cfg` after edits or failed postdeploy |
| `make stabilize` | Recover without `clab --reconfigure`: start SRL, fabric, discover |
| `make topology-targets` | Refresh topology-exporter SNMP hosts (when `LAB_TOPOLOGY_EXPORTER=1`) |
| `make topology-up` | Start optional topology_exporter (compose profile `topology`) |
| `make conversation-kg-test` | Unit-test KG Interface CONNECTS_TO rules + model (no Grafana token) |
| `make conversation-kg` | Provision conversation recording rules + Endpoint/NetworkDevice/Interface on the stack |
| `make topology-exporter-image` | Build local exporter image from GitHub release binary |
| `make alloy-network-image` | Build `srl-local/alloy:network-dev` (fork overlay: snmp.yml + snmp-discovery) |
| `make alloy-snmp-discover` | Sweep the fabric management subnet → `snmp-targets.yml` (`sysName` identity + sysObjectID modules) |
| `make alloy-snmp-discovery-test` | Check dynamic discovery identity, topology-module, site-label, and state-aging contracts |
| `make alloy-snmp-up` | Discover + recreate Alloy with native SNMP scrape (`LAB_ALLOY_SNMP=1`; ktranslate stays) |
| `make alloy-snmp-min` | **Laptop light:** 1× SRL + Alloy SNMP only (stops Clos/clients/ktranslate/traffic) |
| `make alloy-snmp-min-down` | Tear down snmp-min |
| `make alloy-snmp-dash` | Build+import `alloy-snmp-device-details` (curated `snmp_*` names) |
| `make alloy-snmp-recording-rules` | Grafana-managed composites: 1m memory/octets/util; 5m errors/s + error % |
| `make softflowd` / `make syslog` | Re-apply client/device helpers |
| `make join-app` / `join-app-stop` | OTel HTTP client↔server on EVPN clients (trace↔flow join) |
| `make join-fault` / `join-fault-stop` | tc netem delay/loss on client eth1 (join demo talk track) |
| `make workshop-fault` / `workshop-fault-stop` | Webinar hunt: disable HQ `leaf1` `ethernet-1/1` (sustained). SSM: `python3 local/scripts/ssm-workshop-inject-fault.py start` |
| `make circuit-fault` / `circuit-fault-stop` | WAN parent: disable `WAN-HQ-BR1` (`spine1 ethernet-1/3`). Grafana toggle board: `python3 local/scripts/provision-lab-circuit-fault.py` (UID `lab-circuit-fault`) |
| `make snmp-traps-config` | Point SRL SNMP traps at ktranslate `:1620`, or Alloy when `LAB_ALLOY_SNMPTRAP=1` |
| `make alloy-snmptrap-up` | Render `otelcol.receiver.snmptrap`, recreate Alloy, retarget SRL trap-group |
| `make alloy-syslog-up` | Render `otelcol.receiver.syslog`, recreate Alloy, retarget SRL remote syslog |
| `make alloy-netflow-up` | Render `otelcol.receiver.netflow` + signaltometrics (ports 2055/6344; ktranslate stays) |
| `make emit-events` | One-shot: configure syslog+traps, flap links for real device events (also runs once when events-loop starts) |
| `make events-loop` / `events-stop` / `events-status` | Background: synthetic traps every 3m + real flaps every 5m (**on by default** after `make up` unless `fault-rotation` is running; `LAB_AUTO_EVENTS=0` to skip) |
| `make fault-rotate` / `fault-rotate-stop` / `fault-rotate-status` | One scripted fault at a time (events, workshop port, both WAN circuits, Ansible bad change, CLI edit, join-fault). Colocated: `python3 local/scripts/ssm-fault-rotation.py` |
| `make traffic` / `traffic-stop` / `traffic-status` | ongoing UDP iperf (steady+burst+reverse) + ICMP (**on by default** after `make up`; `LAB_AUTO_TRAFFIC=0` to skip) |
| `make north-south-flows` | re-apply dual softflowd (eth0 mgmt + eth1 EVPN) + internet probes on a **running** lab |
| `make internet-probes` / `internet-probes-stop` / `internet-probes-status` | HTTPS probes via client mgmt eth0 for **geomap** `network_peer_country` (**on by default**; targets in `fixtures/internet-probe-targets.txt`; `LAB_AUTO_INTERNET_PROBES=0` to skip) |
| `make -C local dash-push` | push KtransToGrafana `dashboards/` to Grafana Cloud (v2 API) |
| `make -C local dash-live-sync` | pull live 00–04 + drift check vs KtransToGrafana + refresh `local/docs/dashboard-query-lessons.md` |
| `python3 scripts/download-flow-dashboard.py` | pull live `ktranslate-flow-summary` v2 manifest into `.dash-payloads/marcnetterfield-live/` |
| `python3 scripts/patch-flow-dashboard-sections.py` | add/fix Country Breakdown + Transport & Ports rows (`--fix-country`) |
| `python3 scripts/patch-ktranslate-flow-dashboard.py` | hostname + IP labels on flow endpoint panels |
| `make verify-flow-countries` | list public `network_peer_country` values in Prometheus |
| `make flow-dashboard-download` | same as `download-flow-dashboard.py` |
| `make mgmt-api-mock` | OTLP export of SR Linux mgmt API catalog (live + mock for NETCONF/JSON-RPC/gNOI/gRIBI) |
| `make telegraf-poc` / `telegraf-poc-stop` | Optional Telegraf exec gap-fill PoC (nri-flex analog → OTLP) |
| `make traps` / `traps-burst` / `traps-loop` | Synthetic SNMPv2c traps → poller `:1620` (`public`; foreground loop default 3m) |

## Golden path notes (vs older monolith)

- **Device catalog for flow/syslog/sFlow:** `make generate` writes `config/catalog.yaml` with `@` references to each group's `state/devices-<group>.yaml`. Flow, sFlow, and syslog receivers mount the catalog via `compose-catalog.generated.yaml` (not the per-group poller YAML).
- **SNMP MIBs / profiles:** bundled in the ktranslate image from [kentik/snmp-profiles](https://github.com/kentik/snmp-profiles). **Temporary:** `local/snmp-profiles/nokia/nokia-srlinux.yml` is bind-mounted until [kentik/snmp-profiles#889](https://github.com/kentik/snmp-profiles/pull/889) merges (SRL `MemoryUtilization`). Optional fork: set `PROFILE_GIT_URL` (and optional `PROFILE_GIT_COMMIT`) in `.env`, then `make generate` and recreate SNMP + rediscover — ktranslate clones that repo at start ([#803](https://github.com/kentik/ktranslate/pull/803)). Private repo: `KT_GIT_ACCESS_USERNAME` / `KT_GIT_ACCESS_TOKEN` / `KT_GIT_PULL_BRANCH`. Run `make generate` after template changes; recreate `ktranslate_snmp_*` to pick up profile edits.
- **No more** root `snmp.yaml` + `--snmp_discovery_on_start`. Discovery is a one-shot
  `discover_srl` profile; the long-running poller mounts `config/poller-srl-hq.yaml`
  read-only and `@`-includes `state/devices-srl-hq.yaml`.
- Flow rollups + Alloy preprocess match the official Grafana Cloud
  **ktranslate-netflow** integration: flow rollups use metric `network_io_by_flow` + datapoint label `integration=ktranslate-netflow` (CHF/logs keep `ktranslate-*` service names).
- Add another credential group by copying `groups/srl-hq.env.sample` →
  `groups/<name>.env`, assigning unique `METALISTEN_PORT` / `TRAP_PORT`, then `make generate && make up && make discover GROUP=<name>`.
  `GROUP=` becomes `tags_snmp_group` on the raw ktranslate series (poller `global.user_tags`), and Alloy renames it to **`snmp_group`**.
  Colocated EC2 uses `srl-hq`, `srl-branch1`, `srl-branch2` samples — see [`docs/colocated-topology.md`](docs/colocated-topology.md).

Upstream docs: [KtransToGrafana README](https://github.com/Mesverrum/KtransToGrafana) ·
[configuration](https://github.com/Mesverrum/KtransToGrafana/blob/main/docs/configuration.md) ·
[architecture](https://github.com/Mesverrum/KtransToGrafana/blob/main/docs/architecture.md) ·
[operations](https://github.com/Mesverrum/KtransToGrafana/blob/main/docs/operations.md).

## Memory tips

- Give Docker **10–12 GB** RAM (Docker Desktop → Settings → Resources on Mac/Windows)
- `make up` writes `compose-limits.generated.yaml` from host/Docker RAM (`scripts/compute-limits.sh` supports Linux, macOS, and Docker Desktop)
- Set `MEM_LIMITS=off` in `.env` if limit generation fails on an unusual host
- If nodes OOM, run `make down`, free RAM, then `make up` again
- First pull of `ghcr.io/nokia/srlinux:24.10.1` is large (~1.3 GiB)

## macOS quick reference

ContainerLab has no macOS binary — run the lab inside an **OrbStack Linux VM**.
Full walkthrough + gotchas: **[docs/macos-orbstack-setup.md](../docs/macos-orbstack-setup.md)**.

```bash
# One-time (on the Mac host)
brew install --cask orbstack        # open once, approve admin prompt, enable Linux + Docker
orb create ubuntu

# Inside the VM (orb -m ubuntu): install toolchain, then clone to native disk
sudo apt-get install -y docker.io docker-compose-v2 make gettext-base curl
sudo systemctl enable --now docker && sudo usermod -aG docker "$USER"
bash -c "$(curl -sL https://get.containerlab.dev)"
sudo curl -sL -o /usr/local/bin/yq https://github.com/mikefarah/yq/releases/latest/download/yq_linux_arm64 && sudo chmod +x /usr/local/bin/yq
git clone https://github.com/Mesverrum/network-o11y-demo.git && cd network-o11y-demo/local

cp .env.example .env && cp groups/srl-hq.env.sample groups/srl-hq.env
sed -i 's/\r$//' .env groups/srl-hq.env    # sample files may carry CRLF
# Set GC_OTLP_* in .env (paste from Grafana Cloud → OpenTelemetry)
make generate && make check && make up
sudo make discover GROUP=srl-hq            # uid 501↔1000 mapping: run discovery as root on OrbStack
make status   # traffic + events-loop start automatically on make up
```

**Credentials:** set `GC_OTLP_URL`, `GC_OTLP_ACCOUNT`, and `GC_OTLP_KEY` directly in
`.env` (Grafana Cloud → **Connections → OpenTelemetry**). Or export them and run
`python3 scripts/retarget-otlp-gc.py --write`. Stack-specific helpers
(`retarget-otlp-networko11ydev.py`, etc.) use Windows Credential Manager only.

**Recovery:** `make stabilize` (no `clab deploy --reconfigure` — that SIGTERM-stops
all nodes). `make fabric-watch` keeps SRL containers up if Docker restarts.

## Fabric recovery

If BGP/EVPN/SNMP look wrong after deploy, or SRL nodes exited (code 143 — SIGTERM, not OOM):

```bash
make fabric-apply        # re-apply after editing configs/fabric/*.cfg
bash scripts/enable-snmp-srl.sh   # if SNMP only: connection refused on :161
make stabilize           # full recovery without clab --reconfigure
```

**SRL up but no `snmp_*` in Grafana?** Run `make snmp-check` first. If `snmpget` works but Explore is empty, you may be querying `kentik_snmp_DeviceMetrics` (wrong — use `snmp_CPU` above) or MCP is on a different stack than `GC_OTLP_*` in `.env`. If `snmpget` times out: `bash scripts/enable-snmp-srl.sh`. If devices yaml is stale or IPs drifted: `make snmp-discover`. See `AGENTS.md` → *Investigation playbook*.

**Avoid** `clab deploy --reconfigure` unless you intend to reset the whole lab — it SIGTERM-stops all nodes.

**Keeping fabric alive:** SRL nodes sometimes receive SIGTERM from Docker/WSL (e.g. Docker Desktop resource saver). Use the background watchdog:

```bash
make fabric-watch          # poll every 60s, auto fabric-stabilize
make fabric-watch-status
make fabric-stabilize      # one-shot recovery without collectors
```

`make fabric-up` starts `fabric-watch` automatically. In Docker Desktop, disable **Resource Saver** and avoid stopping the engine while the lab should run.

## Lab action audit log

Every `make` target and script that sources `lab-path.sh` appends to **`state/lab-actions.log`** (who, pid, docker/clab/compose commands, script begin/end). On `make up` / `make stabilize`, **`state/docker-events.log`** also captures container die/kill/stop/start (auto unless `LAB_LOG_EVENTS=0`).

```bash
make lab-log-status              # tail both logs
make lab-log-events              # start docker events capture manually
journalctl -u docker --since today | grep -i ManuallyStopped   # WSL: daemon-level stop hints
```

Correlate timestamps: `lab-actions.log` shows *our* scripts; `docker-events.log` shows *which container* stopped; `journalctl` distinguishes manual stop vs dockerd restart (`daemonShuttingDown`).

## Network name

Compose joins ContainerLab’s management bridge named `clab` (ContainerLab 0.72+). Override with `CLAB_NETWORK` in `.env` if `docker network ls` shows something else.

## Agent / LLM notes

**Primary doc for coding agents:** repo root [`AGENTS.md`](../AGENTS.md) → section **Agent playbook — run the local lab on the operator's stack**. That playbook covers platform detection, credential setup on any Grafana Cloud stack, exact `make check` → `make up` sequence, success criteria (PromQL), and troubleshooting without `clab deploy --reconfigure`.

Cursor rules: [`.cursor/rules/local-lab.mdc`](../.cursor/rules/local-lab.mdc) (applies when editing `local/**`).

**Agent quick checklist:**

1. `cd local` on a **native ext4** checkout (WSL: `~/projects/...`, not `/mnt/c`) → copy `.env.example` + `groups/srl-hq.env.sample` → user provides `GC_OTLP_*`
2. `make generate` → (`chown` on Linux/WSL if needed) → `make check` → `make up`
3. Verify on **user's** stack: `count by (snmp_target) (snmp_CPU)` and `count(network_io_by_flow_bytes)` — not `kentik_snmp_DeviceMetrics`
4. On failure: `make snmp-check` / `bash scripts/finish-flows.sh` → then `make stabilize` — not `clab deploy --reconfigure`

Update `AGENTS.md`, `.cursor/rules/`, and this README when local lab behavior changes.
