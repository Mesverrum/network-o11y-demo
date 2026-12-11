import type { CSSProperties } from 'react';
import { GrafanaPanel, grafana, useQuery } from '@grafana/pages';
import { filterFramesByLabel, labelValuesFromFrames, seriesCountFromFrames } from '../fleetModel';
import type { NavTab } from './OverviewView';

type Props = {
  mode: 'devices' | 'flows' | 'health';
  groupFilter: string;
  onGroupFilter: (group: string) => void;
  onNavigate: (tab: NavTab, extra?: { site?: string }) => void;
};

const cardStyle: CSSProperties = {
  background: 'var(--style-surface)',
  border: '1px solid var(--style-line)',
  borderRadius: 6,
  padding: '14px 16px',
};

type QueryLike = ReturnType<typeof useQuery>;

function hasSeries(res: QueryLike): boolean {
  return res.frames.some((f) => f.fields.length >= 2 && f.fields[0].values.length > 0);
}

function hasLogs(res: QueryLike): boolean {
  return res.frames.some((f) => f.fields.length >= 1 && f.fields[0].values.length > 0);
}

function TelemetrySlot({
  source,
  data,
  pluginId,
  title,
  height,
  unit,
  exprHint,
}: {
  source: string;
  data: QueryLike;
  pluginId: 'timeseries' | 'logs';
  title: string;
  height: number;
  unit?: string;
  exprHint: string;
}) {
  const ready = pluginId === 'logs' ? hasLogs(data) : hasSeries(data);
  return (
    <div data-page-sources={`["${source}"]`} style={cardStyle}>
      {ready ? (
        <GrafanaPanel
          data={data}
          pluginId={pluginId}
          title={title}
          height={height}
          fieldConfig={unit ? { defaults: { unit }, overrides: [] } : undefined}
          options={pluginId === 'logs' ? { showTime: true, wrapLogMessage: true } : undefined}
        />
      ) : (
        <div style={{ minHeight: Math.min(height, 150), display: 'flex', flexDirection: 'column', justifyContent: 'space-between' }}>
          <div style={{ fontWeight: 600, fontSize: 13.5 }}>{title}</div>
          <div style={{ padding: '18px 0', color: 'var(--style-muted)', fontSize: 12.5 }}>
            {data.state === 'loading'
              ? 'Querying datasource…'
              : data.state === 'error'
                ? `Query error: ${data.error}`
                : 'No series in the selected time range yet. Panel mounts automatically as soon as samples arrive.'}
          </div>
          <div
            style={{
              fontSize: 11,
              fontFamily: 'var(--style-font-mono)',
              color: 'var(--style-muted)',
              borderTop: '1px solid var(--style-line)',
              paddingTop: 8,
            }}
          >
            Query: {exprHint}
          </div>
        </div>
      )}
    </div>
  );
}

/** Same query result with only the series whose snmp_group matches. Empty group means all series. */
function withGroup(data: QueryLike, group: string): QueryLike {
  return { ...data, frames: filterFramesByLabel(data.frames, 'snmp_group', group) };
}

export function TelemetryViews({ mode, groupFilter, onGroupFilter, onNavigate }: Props) {
  const snmpDevices = useQuery('snmp_devices');
  const snmpCpu = useQuery('snmp_cpu');
  const snmpMem = useQuery('snmp_mem');
  const ifaceBps = useQuery('iface_bps');
  const flowBps = useQuery('flow_bps');
  const chfHealth = useQuery('chf_health');
  const netEvents = useQuery('net_events');

  // snmp_group comes from the ktranslate group name, not from a geographic site.
  const groups = labelValuesFromFrames([...snmpCpu.frames, ...snmpMem.frames], 'snmp_group');
  const activeGroup = groups.includes(groupFilter) ? groupFilter : '';

  const deviceCount = seriesCountFromFrames(snmpDevices.frames);

  if (mode === 'devices') {
    return (
      <div style={{ display: 'grid', gap: 16 }}>
        <div style={{ ...cardStyle, display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12 }}>
          <div>
            <h2 style={{ margin: 0, fontSize: 16 }}>Network Device Summary & Details (Rebuilt 03 / 04)</h2>
            <div style={{ fontSize: 12, color: 'var(--style-muted)', marginTop: 2 }}>
              Queries <code>grafanacloud-prom</code> for aligned SNMP series (<code>up</code>, <code>snmp_CPU</code>,{' '}
              <code>snmp_MemoryUtilization</code>, <code>ifHCInOctets</code>) and raw <code>kentik_snmp_*</code>
            </div>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <label style={{ fontSize: 12, color: 'var(--style-muted)' }}>
              Group filter (CPU and memory):{' '}
              <select
                value={activeGroup}
                onChange={(e) => onGroupFilter(e.target.value)}
                style={{
                  padding: '5px 8px',
                  borderRadius: 4,
                  border: '1px solid var(--style-line)',
                  background: 'var(--style-bg)',
                  color: 'var(--style-ink)',
                }}
              >
                <option value="">All groups</option>
                {groups.map((g) => (
                  <option key={g} value={g}>
                    {g}
                  </option>
                ))}
              </select>
            </label>
          </div>
        </div>

        {deviceCount === 0 && snmpDevices.state === 'done' && (
          <div
            data-page-sources='["snmp_devices"]'
            style={{
              ...cardStyle,
              borderLeft: '4px solid var(--style-accent)',
              display: 'flex',
              justifyContent: 'space-between',
              alignItems: 'center',
              gap: 12,
            }}
          >
            <div style={{ fontSize: 12.5 }}>
              <strong>No SNMP device metrics have arrived on this stack yet.</strong>
              <div style={{ color: 'var(--style-muted)', marginTop: 3 }}>
                The sidecar has rendered <code>groups/*.env</code> from Fleet in render-only mode. Once a ktranslate
                poller ships OTLP metrics to <code>networko11ydev</code>, native Grafana timeseries panels mount in
                place below.
              </div>
            </div>
            <button
              type="button"
              onClick={() => onNavigate('sites')}
              style={{
                padding: '6px 12px',
                borderRadius: 4,
                border: '1px solid var(--style-line)',
                background: 'transparent',
                color: 'var(--style-ink)',
                cursor: 'pointer',
                fontSize: 12,
                whiteSpace: 'nowrap',
              }}
            >
              Configure NetScan
            </button>
          </div>
        )}

        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 16 }}>
          <TelemetrySlot
            source="snmp_cpu"
            data={withGroup(snmpCpu, activeGroup)}
            pluginId="timeseries"
            title="Device CPU Utilization (%)"
            height={240}
            unit="percent"
            exprHint="avg by (snmp_target, snmp_group) (snmp_CPU)"
          />
          <TelemetrySlot
            source="snmp_mem"
            data={withGroup(snmpMem, activeGroup)}
            pluginId="timeseries"
            title="Device Memory Utilization (%)"
            height={240}
            unit="percent"
            exprHint="avg by (snmp_target, snmp_group) (snmp_MemoryUtilization)"
          />
        </div>

        <TelemetrySlot
          source="iface_bps"
          data={ifaceBps}
          pluginId="timeseries"
          title="Top Interface Throughput (bps)"
          height={260}
          unit="bps"
          exprHint="topk(10, rate(ifHCInOctets[$__rate_interval]) * 8)"
        />
      </div>
    );
  }

  if (mode === 'flows') {
    return (
      <div style={{ display: 'grid', gap: 16 }}>
        <div style={cardStyle}>
          <h2 style={{ margin: 0, fontSize: 16 }}>Network Flow Summary & Trap / Syslog Stream (Rebuilt 02)</h2>
          <div style={{ fontSize: 12, color: 'var(--style-muted)', marginTop: 2 }}>
            NetFlow / sFlow conversations from <code>network_io_by_flow_bytes</code> alongside OTLP trap and syslog
            records in Loki
          </div>
        </div>

        <TelemetrySlot
          source="flow_bps"
          data={flowBps}
          pluginId="timeseries"
          title="Top Flow Conversations (bps)"
          height={260}
          unit="bps"
          exprHint="topk(10, max_over_time(network_io_by_flow_bytes[$__interval]) * 8 / 60)"
        />

        <TelemetrySlot
          source="net_events"
          data={netEvents}
          pluginId="logs"
          title="SNMP Traps & Device Syslog"
          height={300}
          exprHint='{service_name=~"ktranslate.*|alloy-snmptrap|alloy-syslog"}'
        />
      </div>
    );
  }

  return (
    <div style={{ display: 'grid', gap: 16 }}>
      <div style={{ ...cardStyle, display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <div>
          <h2 style={{ margin: 0, fontSize: 16 }}>Collector & Fleet Telemetry Health (Rebuilt 01)</h2>
          <div style={{ fontSize: 12, color: 'var(--style-muted)', marginTop: 2 }}>
            ktranslate CHF container metrics (<code>kentik_ktranslate_chf_kkc_*</code>) and Alloy{' '}
            <code>remotecfg_last_load_successful</code>
          </div>
        </div>
        <button
          type="button"
          onClick={() => void grafana.navigate('/explore')}
          style={{
            padding: '6px 12px',
            borderRadius: 4,
            border: '1px solid var(--style-line)',
            background: 'transparent',
            color: 'var(--style-ink)',
            cursor: 'pointer',
            fontSize: 12,
          }}
        >
          Open in Explore ↗
        </button>
      </div>

      <TelemetrySlot
        source="chf_health"
        data={chfHealth}
        pluginId="timeseries"
        title="Collector Poll Throughput & Remote Config Load Status"
        height={280}
        exprHint="sum by (collector_id) (remotecfg_last_load_successful)"
      />
    </div>
  );
}
