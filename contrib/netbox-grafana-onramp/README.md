# NetBox, meet Grafana

NetBox tells you what should be connected. Grafana shows whether it is reporting.

The board uses the [NetBox data source](https://grafana.com/grafana/plugins/netboxlabs-netbox-datasource/) (`netboxlabs-netbox-datasource`), the plugin NetBox Labs publishes in the Grafana catalog. Topology, neighbor rows, device counts, and change annotations all come from that plugin. SNMP is the next click, not the price of admission.

Needs Grafana 12.3 or newer and NetBox 4.2 or newer.

## Five minutes

1. In Grafana, install **NetBox** from the plugin catalog (`netboxlabs-netbox-datasource`).
2. Add a data source:
   - URL: your NetBox URL, with no `/api` suffix
   - API token: a read-only token
   - Browser URL: set this only when Grafana reaches NetBox on an address the browser cannot
3. Import [`dashboards/netbox-grafana-onramp.json`](dashboards/netbox-grafana-onramp.json).
4. Choose that NetBox data source and a Prometheus data source.
5. Narrow with **Site** and **Role** (multi-select). They filter the graph, the neighbor table, the device count, and the device list.

You should see one node per connected device, edges for NetBox logical cable paths, and a Neighbors table with both directions of each link. Node color is the device status in NetBox. Click a node to open the record. A circuit or a patch panel does not sit in the middle of the picture. The path resolves to the device on the far side.

Device changes from the NetBox changelog show up as annotations.

## Fifteen minutes

Poll the same devices with SNMP. The bottom tables use:

```promql
count by (device_name) (last_over_time(snmp_CPU[15m]) or last_over_time(kentik_snmp_CPU[15m]))
```

A name in the NetBox devices table and missing from the reporting table is modeled, but it is not reporting. The join key is the device name. The plugin can also derive that key for you (`name` to `device_name`) when you outer-join a metric table. Do that on a table panel. A join on the node graph collapses the edges, so the graph stays unjoined and the colors stay NetBox status.

## Thirty minutes

The Neighbors query (`topology-edges`) is the one to alert from. Each row is a device and one peer, with both roles, so a rule can say "this device's upstream is also down" without guessing a hierarchy. The plugin's alerting notes cover that pattern: [topology suppression](https://github.com/netboxlabs/netboxlabs-grafana-datasource/blob/main/docs/alerting/topology-suppression.md).

Beside that:

- interface throughput and errors on the device dashboard
- syslog and SNMP traps for the node you clicked
- an observed neighbor graph next to this intended graph

## Graphviz

The plugin does not emit DOT. If you still want the Graphviz panel, render [`export_templates/grafana_topology.j2`](export_templates/grafana_topology.j2) as a NetBox cable export named `Grafana Topology` and read `dot_diagram` with Infinity. The node graph on this board does not use that export.

Lab copy of the plugin data source: `python contrib/netbox-grafana-onramp/provision_lab_datasource.py`.
