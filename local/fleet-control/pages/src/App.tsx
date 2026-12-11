import { useEffect, useState } from 'react';
import { TimeRangePicker, useQuery, useTimeRange, useUrlState } from '@grafana/pages';
import { parseCollectors, parsePipelines, seriesCountFromFrames } from './fleetModel';
import { EnginesView } from './views/EnginesView';
import { OverviewView, type NavTab } from './views/OverviewView';
import { SitesView } from './views/SitesView';
import { TelemetryViews } from './views/TelemetryViews';

const NAV_ITEMS: Array<{ id: NavTab; group: 'Admin & Lifecycle' | 'Network Telemetry'; label: string; sub: string }> = [
  { id: 'overview', group: 'Admin & Lifecycle', label: 'Overview', sub: 'Convergence & status' },
  { id: 'sites', group: 'Admin & Lifecycle', label: 'Sites & NetScan', sub: 'Subnets, CRUD & rescan' },
  { id: 'engines', group: 'Admin & Lifecycle', label: 'Polling Engines', sub: 'Collectors & upgrades' },
  { id: 'devices', group: 'Network Telemetry', label: 'Device Health', sub: 'SNMP CPU, mem & bps' },
  { id: 'flows', group: 'Network Telemetry', label: 'Flow & Events', sub: 'NetFlow, traps & syslog' },
  { id: 'health', group: 'Network Telemetry', label: 'Collector Health', sub: 'CHF & remotecfg stats' },
];

const VALID_TABS = NAV_ITEMS.map((i) => i.id);

export function App() {
  const [tabRaw, setTabRaw] = useUrlState('tab', 'overview', {
    description: 'Active section of the ktranslate lifecycle and telemetry console',
    values: VALID_TABS,
  });
  const [selectedSite, setSelectedSite] = useUrlState('site', '');
  const [selectedCollector, setSelectedCollector] = useUrlState('collector', '');
  const { refresh } = useTimeRange();

  const tab: NavTab = VALID_TABS.find((t) => t === tabRaw) ?? 'overview';

  // Keep visited telemetry sections mounted with `hidden` so GrafanaPanel iframes retain runtime state.
  const [visitedTelemetry, setVisitedTelemetry] = useState<Record<'devices' | 'flows' | 'health', boolean>>({
    devices: tab === 'devices',
    flows: tab === 'flows',
    health: tab === 'health',
  });
  useEffect(() => {
    if (tab === 'devices' || tab === 'flows' || tab === 'health') {
      setVisitedTelemetry((prev) => (prev[tab] ? prev : { ...prev, [tab]: true }));
    }
  }, [tab]);

  const collectorsRes = useQuery('collectors');
  const pipelinesRes = useQuery('pipelines');
  const snmpDevicesRes = useQuery('snmp_devices');

  const collectors = parseCollectors(collectorsRes.frames);
  const { sites, listeners, engines } = parsePipelines(pipelinesRes.frames);
  const deviceCount = seriesCountFromFrames(snmpDevicesRes.frames);

  function navigate(nextTab: NavTab, extra?: { site?: string; collector?: string }) {
    setTabRaw(nextTab);
    if (extra?.site !== undefined) setSelectedSite(extra.site);
    if (extra?.collector !== undefined) setSelectedCollector(extra.collector);
  }

  const fleetError = collectorsRes.state === 'error' ? collectorsRes.error : pipelinesRes.state === 'error' ? pipelinesRes.error : null;

  return (
    <div
      style={{
        minHeight: '100vh',
        display: 'grid',
        gridTemplateColumns: '220px 1fr',
        background: 'var(--style-bg)',
        color: 'var(--style-ink)',
      }}
    >
      <aside
        style={{
          borderRight: '1px solid var(--style-line)',
          background: 'var(--style-surface)',
          padding: '18px 12px',
          display: 'flex',
          flexDirection: 'column',
          gap: 18,
        }}
      >
        <div style={{ padding: '0 6px' }}>
          <div style={{ fontSize: 10.5, textTransform: 'uppercase', letterSpacing: '0.08em', color: 'var(--style-muted)' }}>
            Network O11y Control
          </div>
          <div style={{ fontSize: 15, fontWeight: 700, marginTop: 2 }}>ktranslate Admin</div>
          <div style={{ fontSize: 11, color: 'var(--style-muted)', marginTop: 2 }}>
            Fleet Management + Pages
          </div>
        </div>

        {(['Admin & Lifecycle', 'Network Telemetry'] as const).map((groupName) => (
          <nav key={groupName} aria-label={groupName} style={{ display: 'grid', gap: 3 }}>
            <div
              style={{
                padding: '0 8px 4px',
                fontSize: 10.5,
                fontWeight: 600,
                textTransform: 'uppercase',
                letterSpacing: '0.06em',
                color: 'var(--style-muted)',
              }}
            >
              {groupName}
            </div>
            {NAV_ITEMS.filter((i) => i.group === groupName).map((item) => {
              const active = tab === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => navigate(item.id)}
                  style={{
                    textAlign: 'left',
                    padding: '8px 10px',
                    borderRadius: 5,
                    border: active ? '1px solid var(--style-accent)' : '1px solid transparent',
                    background: active ? 'color-mix(in srgb, var(--style-accent) 13%, transparent)' : 'transparent',
                    color: 'var(--style-ink)',
                    cursor: 'pointer',
                  }}
                >
                  <div style={{ fontSize: 13, fontWeight: active ? 600 : 500 }}>{item.label}</div>
                  <div style={{ fontSize: 11, color: 'var(--style-muted)' }}>{item.sub}</div>
                </button>
              );
            })}
          </nav>
        ))}

        <div
          data-page-sources='["collectors","pipelines"]'
          style={{
            marginTop: 'auto',
            padding: '10px 8px',
            borderTop: '1px solid var(--style-line)',
            fontSize: 11.5,
            color: 'var(--style-muted)',
          }}
        >
          <div>
            Sidecars: <strong style={{ color: 'var(--style-ink)' }}>{collectors.filter((c) => c.isSidecar).length}</strong>
          </div>
          <div>
            Sites: <strong style={{ color: 'var(--style-ink)' }}>{sites.length}</strong> · Rings:{' '}
            <strong style={{ color: 'var(--style-ink)' }}>{engines.length}</strong>
          </div>
        </div>
      </aside>

      <div style={{ display: 'flex', flexDirection: 'column', minWidth: 0 }}>
        <header
          style={{
            borderBottom: '1px solid var(--style-line)',
            background: 'var(--style-surface)',
            padding: '12px 22px',
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            gap: 12,
            flexWrap: 'wrap',
          }}
        >
          <div>
            <h1 style={{ margin: 0, fontSize: 18, fontWeight: 600 }}>
              {NAV_ITEMS.find((i) => i.id === tab)?.label ?? 'Overview'}
            </h1>
            <div style={{ fontSize: 12, color: 'var(--style-muted)' }}>
              Stack <code>networko11ydev</code> · Infinity <code>fleet-api</code> · Zero unsigned plugins
            </div>
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <TimeRangePicker />
            <button
              type="button"
              onClick={refresh}
              style={{
                padding: '6px 12px',
                borderRadius: 4,
                border: '1px solid var(--style-line)',
                background: 'var(--style-bg)',
                color: 'var(--style-ink)',
                fontSize: 12.5,
                cursor: 'pointer',
              }}
            >
              Refresh
            </button>
          </div>
        </header>

        <main style={{ padding: '20px 22px', maxWidth: 1240, width: '100%', boxSizing: 'border-box' }}>
          {fleetError && (
            <div
              style={{
                marginBottom: 16,
                padding: '10px 12px',
                borderRadius: 5,
                border: '1px solid var(--style-bad)',
                color: 'var(--style-bad)',
                fontSize: 12.5,
              }}
            >
              Fleet Management query error: {fleetError}
            </div>
          )}

          {tab === 'overview' && (
            <OverviewView
              collectors={collectors}
              sites={sites}
              listeners={listeners}
              engines={engines}
              deviceSeriesCount={deviceCount}
              onNavigate={navigate}
            />
          )}

          {tab === 'sites' && (
            <SitesView
              sites={sites}
              listeners={listeners}
              collectors={collectors}
              selectedSite={selectedSite}
              onSelectSite={setSelectedSite}
            />
          )}

          {tab === 'engines' && (
            <EnginesView
              collectors={collectors}
              engines={engines}
              selectedCollector={selectedCollector}
              onSelectCollector={setSelectedCollector}
            />
          )}

          {visitedTelemetry.devices && (
            <div hidden={tab !== 'devices'}>
              <TelemetryViews
                mode="devices"
                sites={sites}
                siteFilter={selectedSite === '__new__' ? '' : selectedSite}
                onSiteFilter={setSelectedSite}
                onNavigate={navigate}
              />
            </div>
          )}

          {visitedTelemetry.flows && (
            <div hidden={tab !== 'flows'}>
              <TelemetryViews
                mode="flows"
                sites={sites}
                siteFilter={selectedSite === '__new__' ? '' : selectedSite}
                onSiteFilter={setSelectedSite}
                onNavigate={navigate}
              />
            </div>
          )}

          {visitedTelemetry.health && (
            <div hidden={tab !== 'health'}>
              <TelemetryViews
                mode="health"
                sites={sites}
                siteFilter={selectedSite === '__new__' ? '' : selectedSite}
                onSiteFilter={setSelectedSite}
                onNavigate={navigate}
              />
            </div>
          )}
        </main>
      </div>
    </div>
  );
}
