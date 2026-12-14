# Topology fork (archived)

**Status:** parked on 2026-12-13. Not used by the colocated lab. Kept so the design can
be picked up again when the custom Alloy and topology-exporter build is back on the
roadmap. Nothing in this file is active config.

## What it was

gNMI `lldp_neighbors` (`/system/lldp/interface[name=*]/neighbor`) was not sent to
Grafana Cloud as neighbor metrics. Alloy split every `lldp_interface_neighbor` metric
off the main metrics path and forwarded it to the topology exporter instead. The
exporter reconciled LLDP with the other topology sources and served
`network_topology_device_info` and `network_topology_edge_info` back to Alloy on
`:9100`, which Alloy scraped into Grafana.

Data path while the fork was live:

```
gnmic lldp_neighbors
  -> Alloy otelcol.receiver.otlp "default"
     -> filter keep_gnmic_topology (lldp_interface_neighbor only)
        -> transform gnmic_topology (device_name = lower(source))
           -> otelcol.exporter.otlphttp "topology" -> 127.0.0.1:9100 (topology-exporter /v1/metrics)
              -> graph.Reconcile -> /metrics on :9100
                 -> prometheus.scrape "topology_exporter_graph" -> Grafana Cloud
```

Everything else (interfaces, BGP, CPU) went through `drop_gnmic_topology` into
`transform.preprocessing`, the normal ops path.

Why it mattered: the reconciled graph was the only place SR Linux LLDP and BGP
session peers were merged into one device-to-device edge set. The SR Linux SNMP agent
has no IEEE LLDP-MIB rem table, so SNMP could not provide that edge set.

## Removed from the active config on 2026-12-13

Original `local/alloy/config.alloy` block (verbatim):

```alloy
// gnmic neighbor tables stay out of Grafana. Alloy only forks them to
// topology-exporter (graph.Reconcile). Ops metrics (interfaces/BGP/CPU)
// still go through preprocessing.

otelcol.processor.filter "drop_gnmic_topology" {
  error_mode = "ignore"

  metrics {
    metric = [
      `IsMatch(name, ".*lldp_interface_neighbor.*")`,
    ]
  }

  output {
    metrics = [otelcol.processor.transform.preprocessing.input]
  }
}

otelcol.processor.filter "keep_gnmic_topology" {
  error_mode = "ignore"

  metrics {
    metric = [
      `not IsMatch(name, ".*lldp_interface_neighbor.*")`,
    ]
  }

  output {
    metrics = [otelcol.processor.transform.gnmic_topology.input]
  }
}

otelcol.processor.transform "gnmic_topology" {
  error_mode = "ignore"

  metric_statements {
    context    = "datapoint"
    statements = [
      `set(attributes["device_name"], ConvertCase(attributes["source"], "lower")) where attributes["source"] != nil`,
    ]
  }

  output {
    metrics = [otelcol.exporter.otlphttp.topology.input]
  }
}
```

Receiver fan-out before the change (verbatim):

```alloy
  output {
    metrics = [
      otelcol.processor.filter.drop_gnmic_topology.input,
      otelcol.processor.filter.keep_gnmic_topology.input,
    ]
    logs    = [otelcol.processor.filter.drop_orb_debug.input]
    traces  = [otelcol.processor.resourcedetection.default.input]
  }
```

Comment in `local/scripts/render-alloy-snmp-scrape.sh` (verbatim):

```
# gnmic LLDP still uses this OTLP sink. SNMP topology walks go to
# prometheus.network_topology; only the reconciled graph is scraped back.
```

Check in `local/scripts/alloy-topology-glue-colocated.sh`: **kept**, not removed. The glue
script still rewrites the live Alloy config. With the fork gone, this check is the guard
that makes it stop before it applies anything (the check runs on the merged config and
finds no `keep_gnmic_topology`). The script is not run while the fork is parked.

## Still in place (not removed)

- `otelcol.exporter.otlphttp "topology"` and the `topology_exporter_graph` scrape in the
  SNMP topology tier. That tier is opt-in (`LAB_ALLOY_SNMP_TOPOLOGY=1`) and is off by
  default. Its design is unchanged.
- `local/lldp-bridge/README.md` (the sr_cli bridge that predated gNMI LLDP).
- `local/scripts/alloy-topology-glue-colocated.sh` and the topology-exporter build.

## Restoring the fork

1. `git log -- local/alloy/config.alloy` finds the commit before 2026-12-13.
2. Put the three blocks above back, and point the receiver fan-out at
   `drop_gnmic_topology` and `keep_gnmic_topology` again.
3. Restore the topology-exporter deployment (`LAB_TOPOLOGY_EXPORTER=1`, `make topology-up`)
   and set `LAB_TOPOLOGY_EXPORTER_SCRAPE=1` so `render-alloy-snmp-scrape.sh` emits the
   `topology_exporter_graph` /metrics scrape again (off by default since 2026-12-13).
4. No gnmic processor is needed for LLDP. An `lldp-neighbor-presence` event-jq marker was
   tried on 2026-12-13 and dropped: gNMI string leaves already reach Grafana as
   `gnmi_lldp_neighbors_*` series (8 links verified), so the marker added nothing.
