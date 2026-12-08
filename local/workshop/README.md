# Workshop live SNMP

Live SNMP for the [Grafana Network Observability webinar](https://github.com/Mesverrum/grafana-network-observability-workshop). Students query this fleet on **one shared Grafana Cloud stack** (that stack’s Prometheus/Loki — not a remote `workshop-ktranslate` source on per-person Brokkr sandboxes).

**Student story is the 3-site Clos** (HQ + two branches). Do **not** start the laptop Clos. Do **not** redeploy campus-core (`clab deploy --reconfigure`).

Student order on that repo: login → explore (healthy) → shared synthetics → you inject a Clos fault → they hunt → Infinity. Facilitator imports dashboards and creates `workshop-tcp` / `workshop-tr` **before** join. Finish `make discover GROUP=…` **before** the session so polling is already live.

## What students should see

| `tags_snmp_group` | Devices |
|---|---|
| `srl-hq` | `spine1`, `leaf1`, `leaf2` |
| `srl-branch1` | `leaf-br1` |
| `srl-branch2` | `leaf-br2` |

That is the colocated lab (`network-o11y-demo-colocated-lab`). Discovery is the golden path: `groups/srl-*.env` → `make discover GROUP=…` → `state/devices-srl-*.yaml`. Device Summary **SNMP group** lists those three values (All by default).

Restore collectors if needed, then discover **before** attendees join:

```text
python local/scripts/ssm-alloy-ktranslate-parallel.py
```

Confirm `kentik_snmp_PollingHealth` on your Explore (`spine1`, `leaf1`, `leaf2`, `leaf-br1`, `leaf-br2`). Group env files: `local/groups/srl-hq.env` (and the two branch files); device lists on the colocated host at `/opt/network-o11y-demo/local/state/devices-srl-*.yaml`.

## Lab 5 incident (after they have explored)

Sustained admin-disable of HQ `leaf1` `ethernet-1/1`. Do **not** name the box in chat. Public-VIP synthetics stay green.

```text
python local/scripts/ssm-workshop-inject-fault.py start
# wait ~90s, confirm on your Device Details, then paste Lab 5
python local/scripts/ssm-workshop-inject-fault.py stop
```

On the colocated host: `make -C local workshop-fault` / `workshop-fault-stop`. Stop `events-loop` before the healthy explore so background flaps are not the incident. If `fault-rotation.service` is active, stop it first (`systemctl stop fault-rotation` or `make -C local fault-rotate-stop`). It will replace the hunt on its own clock.

**Design-partner / inhibit demo (not Lab 5):** WAN parent is `spine1 ethernet-1/3` (`WAN-HQ-BR1`) or `ethernet-1/4` (`WAN-HQ-BR2`). Toggle from Grafana UID `lab-circuit-fault` after `python local/scripts/provision-lab-circuit-fault.py`. Do not use that board during the student hunt.

Building 4 / Check Point / EdgeConnect names (`bld4-*`, `wan-edge-01`) stay on the Infinity mock API (Lab 6), not this poller.

**SE customer demo** (not this student hunt): ktranslate boards on networko11ydev + SolarWinds Q&A — [`docs/ktranslate-se-demo-talk-track.md`](../../docs/ktranslate-se-demo-talk-track.md). Do not send SEs through the Alloy Network Fork folder.

## Optional: campus vendors

A second fabric (`network-o11y-campus-lab`) still polls Forti / Arista / Nokia / Cisco as `tags_snmp_group=campus`. Workshop dashboards **hide** that group so HQ/branch stays the hunt. Leave it running if you want vendor extras in Explore; do not default the Device Summary hunt there (CPU/interfaces on that static list are often empty).

Restore campus only if you need those names:

```text
python local/scripts/campus-workshop-ktrans-up.py
```

Static list: [`campus-snmp.yaml`](campus-snmp.yaml). Discovery-on-start is off — that host cannot `chtimes` a bind-mounted snmp.yaml.
