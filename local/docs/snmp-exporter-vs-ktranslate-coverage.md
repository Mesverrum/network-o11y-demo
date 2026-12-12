# SNMP coverage: ktranslate (Fleet control plane) vs stock Alloy prometheus.exporter.snmp

Measured 2026-12-12 00:13 UTC on networko11ydev with `local/scripts/snmp-coverage-compare.py`. Counts are series with a
`snmp_target` label seen in the last 3m. Scrape bookkeeping (`scrape_*`, `snmp_scrape_*`, `target_info`) is excluded.

| Source | Selector | Metric names | Series | Devices |
|---|---|---:|---:|---:|
| ktranslate | `{collector="ktranslate"}` | 36 | 927 | 5 |
| stock | `{collector="snmp_exporter",snmp_variant="stock"}` | 51 | 12404 | 5 |
| custom | `{collector="snmp_exporter",snmp_variant="custom"}` | 60 | 1965 | 5 |

## Series per device

| Device | ktranslate | stock | custom |
|---|---:|---:|---:|
| leaf-br1 | 171 | 2509 | 421 |
| leaf-br2 | 171 | 2509 | 421 |
| leaf1 | 202 | 2509 | 421 |
| leaf2 | 176 | 2509 | 383 |
| spine1 | 331 | 2583 | 571 |

## Metric names

### ktranslate and snmp_exporter (stock+custom) (23)

- standard IF-MIB / system: `ifAdminStatus`, `ifHCInBroadcastPkts`, `ifHCInMulticastPkts`, `ifHCInOctets`, `ifHCInUcastPkts`, `ifHCOutBroadcastPkts`, `ifHCOutMulticastPkts`, `ifHCOutOctets`, `ifHCOutUcastPkts`, `ifInDiscards`, `ifInErrors`, `ifOperStatus`, `ifOutDiscards`, `ifOutErrors`, `sysUpTime`, `up`
- vendor/computed (snmp_*): `snmp_CPU`, `snmp_MemoryFree`, `snmp_MemoryUsed`, `snmp_Temperature`, `snmp_tmnxHwOperState`, `snmp_tmnxPhysChassisFanOperStatus`, `snmp_tmnxPhysChassisPMOutputStatus`

### ktranslate only (13)

- vendor/computed (snmp_*): `snmp_IfInUtilization`, `snmp_IfOutUtilization`, `snmp_MemoryUtilization`, `snmp_PollingHealth`, `snmp_ifInErrorPercent`, `snmp_ifOutErrorPercent`, `snmp_tBgpPeerNgConnState`, `snmp_tBgpPeerNgOperActivePrefixes`, `snmp_tBgpPeerNgOperEvpnActivePfxs`, `snmp_tBgpPeerNgOperFlaps`, `snmp_tBgpPeerNgOperReceivedPrefixes`, `snmp_tBgpPeerNgOperSentPrefixes`, `snmp_tBgpPeerNgOperStatus`

### snmp_exporter only (37)

- other: `sysContact`, `sysDescr`, `sysLocation`, `sysName`, `sysORDescr`, `sysORID`, `sysORLastChange`, `sysORUpTime`, `sysObjectID`, `sysServices`
- standard IF-MIB / system: `ifConnectorPresent`, `ifCounterDiscontinuityTime`, `ifHighSpeed`, `ifInBroadcastPkts`, `ifInMulticastPkts`, `ifInNUcastPkts`, `ifInOctets`, `ifInUcastPkts`, `ifInUnknownProtos`, `ifIndex`, `ifLastChange`, `ifLinkUpDownTrapEnable`, `ifMtu`, `ifNumber`, `ifOutBroadcastPkts`, `ifOutMulticastPkts`, `ifOutNUcastPkts`, `ifOutOctets`, `ifOutQLen`, `ifOutUcastPkts`, `ifPhysAddress`, `ifPromiscuousMode`, `ifSpecific`, `ifSpeed`, `ifType_info`
- vendor/computed (snmp_*): `snmp_Uptime`, `snmp_device_info`


## Interfaces per device (ifHCInOctets)

| Device | stock, all ifIndex | stock, admin-up (ifAdminStatus==1) | custom (admin-up filter, last 3m) | ktranslate |
|---|---:|---:|---:|---:|
| leaf-br1 | 64 | 8 | 8 | 8 |
| leaf-br2 | 64 | 8 | 8 | 8 |
| leaf1 | 64 | 7 | 8 | 8 |
| leaf2 | 64 | 8 | 8 | 8 |
| spine1 | 66 | 12 | 12 | 12 |

Stock walks every ifIndex. Its admin-up count matches ktranslate on every device. The custom variant replaces
if_mib with column-level walks plus a dynamic filter on ifAdminStatus (`^1$`), so it polls only admin-up interfaces.

