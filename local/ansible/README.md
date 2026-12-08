# NetBox + Ansible — the NCM / IPAM slice of the lab

> **Not Grafana products.** [NetBox](https://netboxlabs.com/docs/netbox/) (NetBox Labs) and
> [Ansible](https://www.ansible.com/) (Red Hat) are open-source third-party tools. Grafana does not
> ship, host, support, or configure them. The playbooks here are **lab example code** showing how
> Grafana reads from and sits next to tools a customer already runs. Anyone presenting this must say
> so before the board is on screen.

Grafana does not ship a first-party NCM or IPAM, and it is not going to. This directory is the
**big-tent answer** for a SolarWinds compete: NetBox is the source of truth (IPAM, racks, roles,
cables, circuits), Ansible pushes intent from NetBox + git to the SR Linux fabric, and Grafana shows
**every change next to the device health it caused** — in the same time range as SNMP, syslog and
flow. The point of the demo is the dashboard, not the playbooks.

The loop runs two stories that must not be told as one, plus the idempotent golden run.

| Kind | How it is applied | What happens | Cadence (loop) |
|------|-------------------|--------------|----------------|
| **benign** | `golden-config.yml` | Interface descriptions / admin-state from NetBox, eBGP `peer-as` from `vars/golden.yml`, site/rack as location. Idempotent via the device-side `diff` RPC. A clean run changes nothing. | every 15 min, skipped while either story is outstanding |
| **drift** | `drift-check.yml` | Same intent in `check_mode` → `ansible_drift_detected{device_name}`. This is the detector for both stories below. | every 5 min |
| **bad** | `bad-change.yml` (Ansible) | A change ticket that goes badly (`vars/bad-changes.json`): `iface_typo` shuts `leaf-br2 ethernet-1/1`; `bgp_peer_as` sets `leaf-br1` peer-as 202 so the WAN session drops. Gauge: `ansible_change_active`. | ~hourly, first after 25 min; remediated after 7 min |
| **manual** | `sr_cli` on the box, **not** a playbook | `vars/manual-edits.json`: rewrite the `leaf2 ethernet-1/49` description. The port stays up. Gauge: `ansible_manual_edit_active`. | ~45 min, first after 10 min; restored after 8 min |
| **remediate** | `golden-config.yml` (`kind=remediate`) | Puts intent back after the **bad Ansible change**. | when that story's window ends |
| **restore** | `golden-config.yml` (`kind=restore`) | Puts the NetBox description back after the **CLI edit**. Same playbook, other story. | when that story's window ends |

The two stories never run at the same time. Bad changes stay on the **branch leaves**. The CLI edit is a description on `leaf2 ethernet-1/49`. Neither touches the workshop hunt (`leaf1 ethernet-1/1`) or the WAN circuit ports (`spine1 ethernet-1/3,4`).

`fault-rotation.service` takes over this cadence when it is running. It stops `ansible-demo.sh loop-start` and calls `bad`, `manual`, `remediate`, and `restore` itself, in turn with the workshop port, the two WAN circuits, the events loop, and join-fault. Do not also leave the Ansible auto loop running.

## Where it shows up

- **Grafana** dashboard **NetBox + Ansible — change management (NCM, third-party tools)** (UID `lab-netbox-ansible-ncm`,
  folder Network Lab): NetBox inventory via Infinity (`netbox-api`), Ansible runs as Loki logs
  (`{service_name="ansible-runner"}`), run/drift/outstanding-change gauges, Loki annotations for every
  bad change / remediation on the branch health panels (`kentik_snmp_if_OperStatus`,
  `kentik_snmp_tBgpPeerNgConnState`, branch syslog), and one-click **trigger links** through the
  fault webhook. Import: `make -C local ansible-dash` (`STACK2=1` for networko11ydev).
- **Alerts** group `Network Lab / ncm`: `ncm-config-drift` (warning) and `ncm-unremediated-change` (info).
- **NetBox journal** on each device: warning on a bad Ansible change or a CLI edit, success on
  remediate / restore / a golden run that actually changed something, danger on drift (the entry says
  which story caused it) or a failed host.
- **Metrics** (OTLP → Alloy `:4318` → Prometheus): `ansible_playbook_last_run_timestamp_seconds`,
  `ansible_playbook_last_run_duration_seconds`, `ansible_playbook_last_run_hosts{state}`,
  `ansible_drift_detected{device_name}`, `ansible_change_active{device_name,variant,change_id}`,
  `ansible_manual_edit_active{device_name,edit,interface,change_id}`.
  Gauges are re-sent every loop tick (heartbeat); query with `last_over_time(...)` / `OR vector(0)`.

## Run it

Everything runs on the colocated EC2 host (`/opt/network-o11y-demo/local`) from a throwaway
`srl-local/ansible-runner` container (`ansible-core` 2.18 + `nokia.srlinux` + `netbox.netbox`,
`--network host`). From the laptop use SSM:

```bash
python3 local/scripts/ssm-ansible-demo.py prep                 # JSON-RPC on SRL, image, NetBox mgmt IPs, inventory
python3 local/scripts/ssm-ansible-demo.py benign
python3 local/scripts/ssm-ansible-demo.py drift
python3 local/scripts/ssm-ansible-demo.py bad iface_typo 600    # variant, auto-remediate after 600 s
python3 local/scripts/ssm-ansible-demo.py remediate
python3 local/scripts/ssm-ansible-demo.py loop-start           # or loop-stop / status
```

On the host: `make -C local ansible-prep | ansible-benign | ansible-drift | ansible-bad VARIANT=bgp_peer_as |
ansible-remediate | ansible-loop | ansible-loop-stop | ansible-status`.

Live from a browser / Grafana (fault webhook, token-gated): `GET /v1/ansible/status`,
`/v1/ansible/variants`, `/v1/ansible/{bad|remediate|benign|drift}?variant=&duration=&redirect=1`.

Env (`local/.env` on the host): `NETBOX_URL` (default `http://127.0.0.1:8000`), `NETBOX_TOKEN`,
`SRL_USER` / `SRL_PASSWORD` (default `admin` / `NokiaSrl1!`), `ALLOY_OTLP_HTTP` (default
`http://127.0.0.1:4318`), loop knobs `ANSIBLE_BENIGN_INTERVAL=900`, `ANSIBLE_DRIFT_INTERVAL=300`,
`ANSIBLE_BAD_INTERVAL=3600`, `ANSIBLE_BAD_FIRST_DELAY=1500`, `ANSIBLE_BAD_DURATION=420`,
`ANSIBLE_AUTO_BAD=1`.

## Layout

```
ansible.cfg              callback/inventory plugins, persistent-connection timeouts
inventory/netbox.yml     netbox.netbox.nb_inventory — groups platform_sr_linux / site_* / role_*; interfaces: true
inventory/group_vars/all.yml  httpapi over JSON-RPC :443, credentials from env, managed_interfaces filter
vars/golden.yml          intent that is not in NetBox yet: contact, banner prefix, eBGP peer-as per device
vars/bad-changes.json    catalogue of plausible bad change tickets (title, story, update, expect, watch)
tasks/intent.yml         shared nokia.srlinux.config tasks (check_mode switchable)
playbooks/*.yml          golden-config, drift-check, bad-change
runner.py                stdlib-only host wrapper: runs the container, parses ansible.posix.json, ships OTLP
                         logs + metrics, writes NetBox journal entries, keeps state/ansible-demo.json, loop scheduler
Dockerfile               srl-local/ansible-runner
```

## Known trade-offs

- Golden config takes HQ fabric port descriptions from NetBox (`Uplink to spine1`), replacing the
  hand-typed `WAN uplink to spine` strings on `leaf1`/`leaf2`. Real WAN ports (`spine1
  ethernet-1/3,4`, branch `ethernet-1/49`) keep `WAN` in their NetBox description, so the
  `if_Alias=~".*WAN.*"` filters still match the circuits that matter.
- Local development: `bash local/scripts/tmp-ansible-local-check.sh` style runs in WSL Docker only
  validate syntax and templating — there is no SR Linux on the laptop; test on the colocated lab.
- Big-tent framing for the customer: Grafana shows the change next to the blast radius. NetBox and
  Ansible are the customer's (or a partner's) to run; we are not the NCM vendor.
