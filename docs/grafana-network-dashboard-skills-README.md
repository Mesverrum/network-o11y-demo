# Grafana Network Dashboard skills (portable)

Companion guides for Network Device Details style boards on Grafana Cloud, written for ktranslate behind the Alloy alignment in KtransToGrafana's `config.alloy.sample`. Use them as Grafana Cloud Assistant skills, operator runbooks, or agent context.

| Skill | File | Use when |
|-------|------|----------|
| **Design Patterns** | [`grafana-network-dashboard-design-patterns.md`](grafana-network-dashboard-design-patterns.md) | Adding or editing panels, rows, tabs, tables, SQL expression panels, naming, layout |
| **Expanding for New Hardware** | [`grafana-network-dashboard-expand-hardware.md`](grafana-network-dashboard-expand-hardware.md) | Onboarding a new vendor, SNMP profile, or device type |

Attach them to the ktranslate dashboards (00 to 10, `ktranslate-*` UIDs, folder `fxgv9q` on networko11ydev).

**The Alloy network fork family is retired (2026-12-11).** `grafana-alloy-network-dashboard-*.md` and `provision-alloy-dashboard-skills.py` stay in the tree as history only. The A0 to A4 boards and their recording rules were deleted from networko11ydev, and ktranslate now emits the same `snmp_*` names the Alloy boards used, so there is one PromQL contract. Do not attach the Alloy skills to anything.

---

## Prerequisites

- **Collector:** [ktranslate](https://github.com/kentik/ktranslate) exporting OTLP through Alloy. Alloy renames the series (see below).
- **Metric names after alignment:** standard MIB metrics keep stock names (`ifHCInOctets`, `ifHCOutOctets`, `ifHC*Pkts`, `ifInErrors`, `ifInDiscards`, `ifOperStatus`, `ifAdminStatus`, `sysUpTime`, `up`). Vendor and computed metrics are `snmp_*` (`snmp_CPU`, `snmp_MemoryUtilization`, `snmp_PollingHealth`, `snmp_tBgpPeerNgConnState`). Ping stays `kentik_ping_*`. Flows are `network_io_by_flow_bytes`. Collector health is `kentik_ktranslate_chf_*`.
- **Dashboard:** Network Device Details style board, **TabsLayout** v2 (not legacy `POST /api/dashboards/db`, which flattens the tabs).
- **Counters:** SNMP interface and error series are cumulative counters, so `rate()` is correct. Flow rollups and `kentik_ping_*` are gauges.

### Variable mapping

| Role | Label in PromQL | Common variable names |
|------|-----------------|-------------------------|
| Credential or site group | `snmp_group` | `$snmp_group` |
| Single SNMP device | `snmp_target` | `$instance` (Details), `$snmp_target` (fleet boards) |
| Interface | `ifName` | `$interface_name`, `$interface` |
| Flow, ping, CHF device | `device_name` | `$device_name`, or `$instance` on ping panels |

Labels that no longer exist on SNMP series: `device_name`, `tags_snmp_group`, `if_interface_name`, `if_Alias`, `if_Description`, `provider`. They survive only in ktranslate's raw OTLP attributes (and `match_attributes` in `snmp-base.yaml`), on `kentik_ping_*`, and in the JSON of ktranslate logs.

### PromQL

| Use | Avoid |
|-----|-------|
| `rate(ifHCInOctets{snmp_target=~"$instance"}[$__rate_interval]) * 8` | `kentik_snmp_ifHCInOctets * 8 / 60` |
| `rate(ifInErrors{...}[$__rate_interval])` | raw `ifInErrors` divided by anything |
| `snmp_MemoryUtilization` | Hand-rolled Used/Available ratios |
| `max_over_time(network_io_by_flow_bytes[...])` | `rate(network_io_by_flow_bytes[...])` |
| `kentik_ping_AvgRttMs{device_name=~"$instance"}` | `snmp_target` on ping series (not set) |

---

## Importing into Grafana Cloud Assistant

1. Copy the markdown body of each skill file (below the title) into a new **Assistant skill** on your stack.
2. Name them `Network Dashboard — Design Patterns` and `Network Dashboard — Expanding for New Hardware`.
3. Cross-reference them to each other.
4. After UI edits, merge the manifest into [KtransToGrafana `dashboards/`](https://github.com/Mesverrum/KtransToGrafana/tree/main/dashboards) and re-push (`make -C local dash-push`). Do not rely on stale JSON.

## Safe dashboard edits (v2 TabsLayout)

- **GET** full live manifest, edit `spec.elements` / layout, **PUT** with `resourceVersion`.
- **Do not** `POST /api/dashboards/db` on tabbed v2 boards (flattens tabs).

See [`grafana-dashboard-playbook.md`](grafana-dashboard-playbook.md) for UID migration and fleet notes.

## Checking a board

Run every panel's PromQL, then also every SQL expression chain with each input emptied. `python3 local/scripts/audit-dashboard-sql.py --context <stack> --folder <folder uid>` does the SQL part and walks tab-scoped variables. Rules: `.cursor/rules/dashboard-audit-sql-expressions.mdc`.

## network-o11y-demo lab (optional)

- ktranslate JSON: [KtransToGrafana](https://github.com/Mesverrum/KtransToGrafana) `dashboards/`. `make -C local dash-push` / `dash-live-sync`.
- Operator PromQL notes: `local/docs/dashboard-query-lessons.md`

Those paths are **not** required on other stacks.
