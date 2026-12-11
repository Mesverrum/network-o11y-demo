import type { CSSProperties } from 'react';
import {
  collectorMatchesPipeline,
  computePortRegistry,
  formatAgo,
  normalizeImage,
  type CollectorRecord,
  type EnginePolicy,
  type ListenerSpec,
  type SiteSpec,
} from '../fleetModel';

export type NavTab = 'overview' | 'sites' | 'engines' | 'devices' | 'flows' | 'health';

type Props = {
  collectors: CollectorRecord[];
  sites: SiteSpec[];
  listeners: ListenerSpec[];
  engines: EnginePolicy[];
  deviceSeriesCount: number;
  onNavigate: (tab: NavTab, extra?: { site?: string; collector?: string }) => void;
};

const cardStyle: CSSProperties = {
  background: 'var(--style-surface)',
  border: '1px solid var(--style-line)',
  borderRadius: 6,
  padding: '14px 16px',
};

function StatusDot({ tone, label }: { tone: 'good' | 'warn' | 'bad' | 'muted'; label: string }) {
  const color =
    tone === 'good'
      ? 'var(--style-good)'
      : tone === 'warn'
        ? 'var(--style-warn)'
        : tone === 'bad'
          ? 'var(--style-bad)'
          : 'var(--style-muted)';
  return (
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 12, fontWeight: 500 }}>
      <span
        style={{
          width: 8,
          height: 8,
          borderRadius: '50%',
          background: color,
          display: 'inline-block',
          flexShrink: 0,
        }}
      />
      <span>{label}</span>
    </span>
  );
}

export function OverviewView({ collectors, sites, listeners, engines, deviceSeriesCount, onNavigate }: Props) {
  const sidecars = collectors.filter((c) => c.isSidecar);
  const healthySidecars = sidecars.filter((c) => c.attributes.sidecar_status === 'ok');
  const activeSites = sites.filter((s) => s.enabled);

  const defaultEngine = engines.find((e) => e.ring === 'default');
  const targetImage = normalizeImage(defaultEngine?.ktranslateImage ?? 'srl-local/ktranslate:oplog-fix');
  const compliantSidecars = sidecars.filter((c) => {
    const active = normalizeImage(c.attributes.ktranslate_active_image ?? '');
    return active === targetImage;
  });

  const { conflicts: portConflicts } = computePortRegistry(sites, listeners);

  const missingCredPairs: Array<{ collector: string; site: string }> = [];
  for (const c of sidecars) {
    for (const [sName, st] of Object.entries(c.sitesMap)) {
      if (st.includes('missing_credentials') || st.includes('invalid')) {
        missingCredPairs.push({ collector: c.id, site: sName });
      }
    }
  }

  return (
    <div style={{ display: 'grid', gap: 18 }}>
      <div
        data-page-sources='["collectors","pipelines","snmp_devices"]'
        style={{
          display: 'grid',
          gridTemplateColumns: 'repeat(auto-fit, minmax(210px, 1fr))',
          gap: 14,
        }}
      >
        <div style={cardStyle}>
          <div style={{ fontSize: 12, color: 'var(--style-muted)' }}>Polling Engines (Sidecars)</div>
          <div style={{ fontSize: 28, fontWeight: 600, margin: '4px 0' }}>
            {healthySidecars.length} / {sidecars.length}
          </div>
          <StatusDot
            tone={healthySidecars.length === sidecars.length && sidecars.length > 0 ? 'good' : 'warn'}
            label={`${collectors.length - sidecars.length} stock Alloy collector(s) also enrolled`}
          />
        </div>

        <div style={cardStyle}>
          <div style={{ fontSize: 12, color: 'var(--style-muted)' }}>Managed NetScan Sites</div>
          <div style={{ fontSize: 28, fontWeight: 600, margin: '4px 0' }}>
            {activeSites.length} <span style={{ fontSize: 15, color: 'var(--style-muted)' }}>/ {sites.length}</span>
          </div>
          <StatusDot
            tone={portConflicts.length > 0 || missingCredPairs.length > 0 ? 'bad' : 'good'}
            label={
              portConflicts.length > 0
                ? `${portConflicts.length} port conflict(s) blocking apply`
                : missingCredPairs.length === 0
                  ? 'All matched sites valid with local credentials'
                  : `${missingCredPairs.length} site assignment(s) need credentials`
            }
          />
        </div>

        <div style={cardStyle}>
          <div style={{ fontSize: 12, color: 'var(--style-muted)' }}>Engine Release Compliance</div>
          <div style={{ fontSize: 28, fontWeight: 600, margin: '4px 0' }}>
            {sidecars.length > 0 ? `${compliantSidecars.length}/${sidecars.length}` : '0/0'}
          </div>
          <div style={{ fontSize: 12, fontFamily: 'var(--style-font-mono)', color: 'var(--style-muted)' }}>
            {targetImage}
          </div>
        </div>

        <div style={cardStyle}>
          <div style={{ fontSize: 12, color: 'var(--style-muted)' }}>Polled SNMP Devices (Live)</div>
          <div style={{ fontSize: 28, fontWeight: 600, margin: '4px 0' }}>{deviceSeriesCount}</div>
          <button
            type="button"
            onClick={() => onNavigate('devices')}
            style={{
              background: 'none',
              border: 'none',
              padding: 0,
              color: 'var(--style-accent)',
              cursor: 'pointer',
              fontSize: 12,
              fontWeight: 500,
            }}
          >
            Open Device Health view →
          </button>
        </div>
      </div>

      {portConflicts.length > 0 && (
        <div
          style={{
            ...cardStyle,
            borderLeft: '4px solid var(--style-bad)',
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            gap: 12,
          }}
        >
          <div>
            <div style={{ fontWeight: 600, fontSize: 13 }}>Port registry conflicts detected (sidecars fail-closed)</div>
            <div style={{ fontSize: 12, fontFamily: 'var(--style-font-mono)', color: 'var(--style-muted)', marginTop: 2 }}>
              {portConflicts.join(' · ')}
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
            }}
          >
            Resolve Ports
          </button>
        </div>
      )}

      {missingCredPairs.length > 0 && (
        <div
          style={{
            ...cardStyle,
            borderLeft: '4px solid var(--style-bad)',
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            gap: 12,
          }}
        >
          <div>
            <div style={{ fontWeight: 600, fontSize: 13 }}>Local SNMP credentials needed on collector host</div>
            <div style={{ fontSize: 12, color: 'var(--style-muted)', marginTop: 2 }}>
              {missingCredPairs.map((p) => `${p.collector} → local-secrets/${p.site}.env`).join(' · ')}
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
            }}
          >
            Inspect Sites
          </button>
        </div>
      )}

      <div style={{ display: 'grid', gridTemplateColumns: '2fr 1fr', gap: 16 }}>
        <div data-page-sources='["collectors","pipelines"]' style={cardStyle}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', marginBottom: 10 }}>
            <div>
              <h2 style={{ margin: 0, fontSize: 15 }}>Site × Polling Engine Convergence Matrix</h2>
              <div style={{ fontSize: 12, color: 'var(--style-muted)', marginTop: 2 }}>
                Live reconciliation status reported via Fleet <code>RegisterCollector</code> attributes
              </div>
            </div>
            <button
              type="button"
              onClick={() => onNavigate('sites')}
              style={{
                padding: '5px 10px',
                borderRadius: 4,
                border: '1px solid var(--style-line)',
                background: 'transparent',
                color: 'var(--style-ink)',
                cursor: 'pointer',
                fontSize: 12,
              }}
            >
              Manage Sites
            </button>
          </div>

          {sites.length === 0 ? (
            <p style={{ fontSize: 13, color: 'var(--style-muted)' }}>No ktrans_site_* pipelines configured yet.</p>
          ) : (
            <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 12.5 }}>
              <thead>
                <tr style={{ textAlign: 'left', borderBottom: '1px solid var(--style-line)', color: 'var(--style-muted)' }}>
                  <th style={{ padding: '7px 6px' }}>Site</th>
                  <th style={{ padding: '7px 6px' }}>Target CIDRs</th>
                  <th style={{ padding: '7px 6px' }}>Ports</th>
                  <th style={{ padding: '7px 6px' }}>Rev</th>
                  {sidecars.map((c) => (
                    <th key={c.id} style={{ padding: '7px 6px', fontFamily: 'var(--style-font-mono)' }}>
                      {c.id}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {sites.map((s) => (
                  <tr key={s.name} style={{ borderBottom: '1px solid var(--style-line)' }}>
                    <td style={{ padding: '8px 6px', fontWeight: 600 }}>
                      <button
                        type="button"
                        onClick={() => onNavigate('sites', { site: s.name })}
                        style={{
                          background: 'none',
                          border: 'none',
                          padding: 0,
                          color: 'var(--style-accent)',
                          cursor: 'pointer',
                          fontWeight: 600,
                          fontFamily: 'var(--style-font-mono)',
                        }}
                      >
                        {s.name}
                      </button>
                      {!s.enabled && (
                        <span style={{ marginLeft: 6, fontSize: 11, color: 'var(--style-muted)' }}>(unmanaged)</span>
                      )}
                    </td>
                    <td style={{ padding: '8px 6px', fontFamily: 'var(--style-font-mono)' }}>{s.cidrs.join(', ')}</td>
                    <td style={{ padding: '8px 6px', fontFamily: 'var(--style-font-mono)', fontSize: 11.5 }}>
                      {s.metalistenPort}/{s.trapPort}
                    </td>
                    <td style={{ padding: '8px 6px', fontFamily: 'var(--style-font-mono)' }}>r{s.revision}</td>
                    {sidecars.map((c) => {
                      if (!s.enabled) {
                        return (
                          <td key={c.id} style={{ padding: '8px 6px', color: 'var(--style-muted)' }}>
                            paused
                          </td>
                        );
                      }
                      const matched = collectorMatchesPipeline(c, s.matchers);
                      if (!matched) {
                        return (
                          <td key={c.id} style={{ padding: '8px 6px', color: 'var(--style-muted)' }}>
                            not matched
                          </td>
                        );
                      }
                      const reported = c.sitesMap[s.name] ?? 'pending next poll';
                      const ok =
                        reported === `rendered@r${s.revision}` ||
                        reported === `applied@r${s.revision}` ||
                        reported === `discovered@r${s.revision}`;
                      const bad = reported.includes('missing') || reported.includes('invalid');
                      return (
                        <td key={c.id} style={{ padding: '8px 6px', fontFamily: 'var(--style-font-mono)' }}>
                          <StatusDot tone={ok ? 'good' : bad ? 'bad' : 'warn'} label={reported} />
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>

        <div style={{ display: 'grid', gap: 14, alignContent: 'start' }}>
          <div style={cardStyle}>
            <h2 style={{ margin: '0 0 8px', fontSize: 15 }}>Admin Lifecycle Tasks</h2>
            <div style={{ display: 'grid', gap: 8 }}>
              <button
                type="button"
                onClick={() => onNavigate('sites', { site: '__new__' })}
                style={{
                  textAlign: 'left',
                  padding: '8px 10px',
                  borderRadius: 5,
                  border: '1px solid var(--style-line)',
                  background: 'var(--style-bg)',
                  color: 'var(--style-ink)',
                  cursor: 'pointer',
                  fontSize: 12.5,
                }}
              >
                <strong>+ Add Site / NetScan Group</strong>
                <div style={{ fontSize: 11.5, color: 'var(--style-muted)' }}>
                  Define CIDRs, ports, exclusions, and assign polling engines
                </div>
              </button>

              <button
                type="button"
                onClick={() => onNavigate('engines')}
                style={{
                  textAlign: 'left',
                  padding: '8px 10px',
                  borderRadius: 5,
                  border: '1px solid var(--style-line)',
                  background: 'var(--style-bg)',
                  color: 'var(--style-ink)',
                  cursor: 'pointer',
                  fontSize: 12.5,
                }}
              >
                <strong>Upgrade ktranslate / Alloy Version</strong>
                <div style={{ fontSize: 11.5, color: 'var(--style-muted)' }}>
                  Pin image tags by ring (canary vs default) or freeze for maintenance
                </div>
              </button>

              <button
                type="button"
                onClick={() => onNavigate('engines', { collector: '__onboard__' })}
                style={{
                  textAlign: 'left',
                  padding: '8px 10px',
                  borderRadius: 5,
                  border: '1px solid var(--style-line)',
                  background: 'var(--style-bg)',
                  color: 'var(--style-ink)',
                  cursor: 'pointer',
                  fontSize: 12.5,
                }}
              >
                <strong>Onboard New Polling Engine</strong>
                <div style={{ fontSize: 11.5, color: 'var(--style-muted)' }}>
                  Generate Docker Compose + local SNMP credential scaffold
                </div>
              </button>
            </div>
          </div>

          <div data-page-sources='["collectors"]' style={cardStyle}>
            <h2 style={{ margin: '0 0 8px', fontSize: 15 }}>Engine Last Status Change</h2>
            <div style={{ display: 'grid', gap: 6, fontSize: 12 }}>
              {collectors.map((c) => (
                <div
                  key={c.id}
                  style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}
                >
                  <span style={{ fontFamily: 'var(--style-font-mono)' }}>{c.id}</span>
                  <span style={{ color: 'var(--style-muted)' }}>{formatAgo(c.updatedAt)}</span>
                </div>
              ))}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
