# SNMP coverage: ktranslate (Fleet control plane) vs stock Alloy prometheus.exporter.snmp

Measured 2026-12-12 00:00 UTC on networko11ydev with `local/scripts/snmp-coverage-compare.py`. Counts are series with a
`snmp_target` label seen in the last 10 minutes. Scrape bookkeeping (`scrape_*`, `snmp_scrape_*`, `target_info`) is excluded.

| Source | Selector | Metric names | Series | Devices |
|---|---|---:|---:|---:|
| ktranslate | `{collector="ktranslate"}` | 36 | 969 | 5 |
| stock | `{collector="snmp_exporter",snmp_variant="stock"}` | 51 | 12404 | 5 |
| custom | `{collector="snmp_exporter",snmp_variant="custom"}` | 60 | 12529 | 5 |

## Series per device

| Device | ktranslate | stock | custom |
|---|---:|---:|---:|
| leaf-br1 | 174 | 2568 | 2549 |
| leaf-br2 | 174 | 2568 | 2549 |
| leaf1 | 205 | 2568 | 2549 |
| leaf2 | 178 | 66 | 2549 |
| spine1 | 300 | 2642 | 2623 |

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

| Device | stock, all ifIndex | stock, admin-up | ktranslate |
|---|---:|---:|---:|
| leaf-br1 | 64 | 8 | 8 |
| leaf-br2 | 64 | 8 | 8 |
| leaf1 | 64 | 8 | 8 |
| leaf2 | 64 | 8 | 8 |
| spine1 | 66 | 12 | 12 |

Stock walks every ifIndex. The admin-up count matches ktranslate on every device, so the raw series gap is interface cardinality, not missing telemetry.

