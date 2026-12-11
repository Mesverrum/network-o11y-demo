import { useEffect, useState, type CSSProperties } from 'react';
import { grafana } from '@grafana/pages';
import {
  ALLOWED_IMAGE_PREFIXES,
  KTRANSLATE_PRESETS,
  buildCollectorCompose,
  deleteCollectorById,
  formatAgo,
  upsertEnginePolicy,
  validateImageTag,
  type CollectorRecord,
  type EnginePolicy,
} from '../fleetModel';

type Props = {
  collectors: CollectorRecord[];
  engines: EnginePolicy[];
  selectedCollector: string;
  onSelectCollector: (id: string) => void;
};

const cardStyle: CSSProperties = {
  background: 'var(--style-surface)',
  border: '1px solid var(--style-line)',
  borderRadius: 6,
  padding: '14px 16px',
};

const inputStyle: CSSProperties = {
  width: '100%',
  padding: '6px 8px',
  borderRadius: 4,
  border: '1px solid var(--style-line)',
  background: 'var(--style-bg)',
  color: 'var(--style-ink)',
  fontSize: 12.5,
  boxSizing: 'border-box',
};

export function EnginesView({ collectors, engines, selectedCollector, onSelectCollector }: Props) {
  const [ring, setRing] = useState<'default' | 'canary'>('default');
  const currentPolicy = engines.find((e) => e.ring === ring);

  const [ktransImage, setKtransImage] = useState(currentPolicy?.ktranslateImage ?? 'srl-local/ktranslate:oplog-fix');
  const [alloyImage, setAlloyImage] = useState(currentPolicy?.alloyImage ?? 'grafana/alloy:v1.22.1');
  const [maintenanceMode, setMaintenanceMode] = useState(currentPolicy?.maintenanceMode ?? false);
  const [notes, setNotes] = useState(currentPolicy?.notes ?? 'General release channel for ktranslate polling engines');
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<{ ok: boolean; text: string } | null>(null);

  // Onboarding wizard state
  const [newEngineId, setNewEngineId] = useState('ktrans-sidecar-branch2');
  const [newEngineRing, setNewEngineRing] = useState<'stable' | 'canary'>('canary');
  const [newEngineSite, setNewEngineSite] = useState('dc2');

  useEffect(() => {
    const p = engines.find((e) => e.ring === ring);
    if (p) {
      setKtransImage(p.ktranslateImage);
      setAlloyImage(p.alloyImage);
      setMaintenanceMode(p.maintenanceMode);
      setNotes(p.notes);
    } else if (ring === 'canary') {
      setKtransImage('ghcr.io/mesverrum/ktranslate:otel-chf-dev');
      setAlloyImage('grafana/alloy:v1.22.1');
      setMaintenanceMode(false);
      setNotes('Early release canary ring (matches upgrade_ring="canary")');
    }
  }, [ring, currentPolicy?.ktranslateImage, currentPolicy?.alloyImage, currentPolicy?.maintenanceMode, currentPolicy?.reloadNonce]);

  const ktransWarning = validateImageTag(ktransImage.trim());
  const alloyWarning = validateImageTag(alloyImage.trim());

  async function saveEnginePolicy(bumpReload: boolean) {
    const nextNonce = (currentPolicy?.reloadNonce ?? 1) + (bumpReload ? 1 : 0);
    const matchers =
      ring === 'canary' ? ['role="ktrans-sidecar"', 'upgrade_ring="canary"'] : ['role="ktrans-sidecar"'];
    setBusy(true);
    const out = await upsertEnginePolicy({
      ring,
      enabled: true,
      matchers,
      ktranslateImage: ktransImage.trim(),
      alloyImage: alloyImage.trim(),
      maintenanceMode,
      reloadNonce: nextNonce,
      notes: notes.trim(),
    });
    setBusy(false);
    setFeedback({
      ok: out.ok,
      text: out.ok
        ? bumpReload
          ? `Triggered poller reload #${nextNonce} on ${ring} ring.`
          : `Updated ktrans_engine_${ring} release policy.`
        : out.message,
    });
  }

  async function decommission(id: string) {
    setBusy(true);
    const out = await deleteCollectorById(id);
    setBusy(false);
    setFeedback({
      ok: out.ok,
      text: out.ok ? `Removed collector "${id}" from Fleet inventory.` : out.message,
    });
  }

  const composeYaml = buildCollectorCompose(newEngineId.trim() || 'ktrans-sidecar-new', newEngineRing, newEngineSite.trim() || 'dc1');

  async function downloadCompose() {
    await grafana.downloadFile({
      format: 'yaml',
      filename: `${newEngineId.trim() || 'ktrans-sidecar'}-compose.yaml`,
      text: composeYaml,
    });
  }

  return (
    <div style={{ display: 'grid', gap: 16 }}>
      {feedback && (
        <div
          style={{
            padding: '8px 10px',
            borderRadius: 4,
            border: `1px solid ${feedback.ok ? 'var(--style-good)' : 'var(--style-bad)'}`,
            fontSize: 12,
            fontFamily: 'var(--style-font-mono)',
          }}
        >
          {feedback.text}
        </div>
      )}

      <div style={{ display: 'grid', gridTemplateColumns: '1.25fr 1fr', gap: 16 }}>
        <div data-page-sources='["pipelines"]' style={cardStyle}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 10 }}>
            <div>
              <h2 style={{ margin: 0, fontSize: 15 }}>Engine Version & Ring Upgrade Policy</h2>
              <div style={{ fontSize: 12, color: 'var(--style-muted)', marginTop: 2 }}>
                LogicMonitor-style release rings via Fleet pipelines (<code>ktrans_engine_default</code> &{' '}
                <code>ktrans_engine_canary</code>)
              </div>
            </div>
            <div style={{ display: 'inline-flex', gap: 4 }}>
              {(['default', 'canary'] as const).map((r) => (
                <button
                  key={r}
                  type="button"
                  onClick={() => setRing(r)}
                  style={{
                    padding: '4px 10px',
                    borderRadius: 4,
                    border: '1px solid var(--style-line)',
                    background: ring === r ? 'var(--style-accent)' : 'transparent',
                    color: ring === r ? 'var(--style-on-accent)' : 'var(--style-ink)',
                    fontSize: 12,
                    fontWeight: ring === r ? 600 : 400,
                    cursor: 'pointer',
                  }}
                >
                  {r === 'default' ? 'Default (General)' : 'Canary Ring'}
                </button>
              ))}
            </div>
          </div>

          <div style={{ display: 'grid', gap: 10, fontSize: 12.5 }}>
            <label>
              Preset ktranslate Release Channel
              <select
                value={KTRANSLATE_PRESETS.some((p) => p.value === ktransImage) ? ktransImage : '__custom__'}
                onChange={(e) => {
                  if (e.target.value !== '__custom__') setKtransImage(e.target.value);
                }}
                style={{ ...inputStyle, marginTop: 4 }}
              >
                {KTRANSLATE_PRESETS.map((p) => (
                  <option key={p.value} value={p.value}>
                    {p.label}
                  </option>
                ))}
                <option value="__custom__">Custom image tag…</option>
              </select>
            </label>

            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10 }}>
              <label>
                Desired <code>ktranslate</code> Image
                <input
                  value={ktransImage}
                  onChange={(e) => setKtransImage(e.target.value)}
                  style={{ ...inputStyle, marginTop: 4, fontFamily: 'var(--style-font-mono)' }}
                />
              </label>

              <label>
                Desired <code>alloy</code> Image
                <input
                  value={alloyImage}
                  onChange={(e) => setAlloyImage(e.target.value)}
                  style={{ ...inputStyle, marginTop: 4, fontFamily: 'var(--style-font-mono)' }}
                />
              </label>
            </div>

            {(ktransWarning || alloyWarning) && (
              <div style={{ fontSize: 11.5, color: 'var(--style-warn)', fontFamily: 'var(--style-font-mono)' }}>
                Note: {ktransWarning || alloyWarning} (You can test allowlist enforcement on the sidecar by pushing a
                disallowed tag, or choose an allowed prefix: {ALLOWED_IMAGE_PREFIXES.join(', ')})
              </div>
            )}

            <label>
              Release Notes / Change Ticket
              <input
                value={notes}
                onChange={(e) => setNotes(e.target.value)}
                style={{ ...inputStyle, marginTop: 4 }}
              />
            </label>

            <label style={{ display: 'inline-flex', alignItems: 'center', gap: 8, cursor: 'pointer' }}>
              <input
                type="checkbox"
                checked={maintenanceMode}
                onChange={(e) => setMaintenanceMode(e.target.checked)}
              />
              <span>
                <strong>Maintenance Window Freeze</strong> (pause applies, discovery & image upgrades on matched engines)
              </span>
            </label>

            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginTop: 4 }}>
              <button
                type="button"
                disabled={busy}
                onClick={() => void saveEnginePolicy(true)}
                style={{
                  padding: '6px 12px',
                  borderRadius: 4,
                  border: '1px solid var(--style-line)',
                  background: 'transparent',
                  color: 'var(--style-ink)',
                  fontSize: 12,
                  cursor: 'pointer',
                }}
              >
                Reload Pollers / SIGUSR2 (nonce {(currentPolicy?.reloadNonce ?? 1) + 1})
              </button>

              <button
                type="button"
                disabled={busy}
                onClick={() => void saveEnginePolicy(false)}
                style={{
                  padding: '7px 14px',
                  borderRadius: 5,
                  border: 'none',
                  background: 'var(--style-accent)',
                  color: 'var(--style-on-accent)',
                  fontWeight: 600,
                  fontSize: 12.5,
                  cursor: 'pointer',
                }}
              >
                {busy ? 'Updating…' : `Publish ${ring} Engine Policy`}
              </button>
            </div>
          </div>
        </div>

        <div style={cardStyle}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
            <h2 style={{ margin: 0, fontSize: 15 }}>Onboard Polling Engine</h2>
            {selectedCollector === '__onboard__' && (
              <span style={{ fontSize: 11, color: 'var(--style-accent)' }}>Wizard active</span>
            )}
          </div>
          <div style={{ display: 'grid', gridTemplateColumns: '1.2fr 0.8fr 0.8fr', gap: 8, fontSize: 12 }}>
            <label>
              Collector ID
              <input
                value={newEngineId}
                onChange={(e) => setNewEngineId(e.target.value)}
                style={{ ...inputStyle, marginTop: 3, fontFamily: 'var(--style-font-mono)' }}
              />
            </label>
            <label>
              Upgrade Ring
              <select
                value={newEngineRing}
                onChange={(e) => setNewEngineRing(e.target.value === 'canary' ? 'canary' : 'stable')}
                style={{ ...inputStyle, marginTop: 3 }}
              >
                <option value="stable">stable</option>
                <option value="canary">canary</option>
              </select>
            </label>
            <label>
              Initial Site
              <input
                value={newEngineSite}
                onChange={(e) => setNewEngineSite(e.target.value)}
                style={{ ...inputStyle, marginTop: 3, fontFamily: 'var(--style-font-mono)' }}
              />
            </label>
          </div>
          <pre
            style={{
              margin: '10px 0',
              padding: 8,
              borderRadius: 4,
              background: 'var(--style-bg)',
              border: '1px solid var(--style-line)',
              fontSize: 11,
              fontFamily: 'var(--style-font-mono)',
              maxHeight: 170,
              overflow: 'auto',
            }}
          >
            {composeYaml}
          </pre>
          <button
            type="button"
            onClick={() => void downloadCompose()}
            style={{
              padding: '6px 12px',
              borderRadius: 4,
              border: '1px solid var(--style-line)',
              background: 'transparent',
              color: 'var(--style-ink)',
              fontSize: 12,
              cursor: 'pointer',
            }}
          >
            Download docker-compose.yaml
          </button>
        </div>
      </div>

      <div data-page-sources='["collectors"]' style={cardStyle}>
        <h2 style={{ margin: '0 0 10px', fontSize: 15 }}>Enrolled Collectors & Polling Engines ({collectors.length})</h2>
        <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 12.5 }}>
          <thead>
            <tr style={{ textAlign: 'left', borderBottom: '1px solid var(--style-line)', color: 'var(--style-muted)' }}>
              <th style={{ padding: '7px 6px' }}>Engine ID</th>
              <th style={{ padding: '7px 6px' }}>Type / Ring</th>
              <th style={{ padding: '7px 6px' }}>Status</th>
              <th style={{ padding: '7px 6px' }}>Active / Desired Image</th>
              <th style={{ padding: '7px 6px' }}>Site Sync</th>
              <th style={{ padding: '7px 6px' }}>Last Status Change</th>
              <th style={{ padding: '7px 6px', textAlign: 'right' }}>Actions</th>
            </tr>
          </thead>
          <tbody>
            {collectors.map((c) => {
              const a = c.attributes;
              const status = c.isSidecar ? (a.sidecar_status ?? 'unknown') : 'stock-alloy';
              const policyStatus = a.engine_policy_status ?? '';
              return (
                <tr key={c.id} style={{ borderBottom: '1px solid var(--style-line)' }}>
                  <td style={{ padding: '8px 6px', fontFamily: 'var(--style-font-mono)', fontWeight: 600 }}>
                    <button
                      type="button"
                      onClick={() => onSelectCollector(c.id)}
                      style={{ background: 'none', border: 'none', padding: 0, color: 'var(--style-ink)', cursor: 'pointer', fontFamily: 'inherit', fontWeight: 600 }}
                    >
                      {c.id}
                    </button>
                  </td>
                  <td style={{ padding: '8px 6px' }}>
                    {c.isSidecar ? (
                      <span>
                        sidecar v{a.sidecar_version ?? '0.1'} ·{' '}
                        <code style={{ fontSize: 11.5 }}>{a.upgrade_ring ?? 'stable'}</code>
                      </span>
                    ) : (
                      <span style={{ color: 'var(--style-muted)' }}>
                        Alloy {a['collector.version'] ?? ''} ({a['collector.os'] ?? 'host'})
                      </span>
                    )}
                  </td>
                  <td style={{ padding: '8px 6px', fontFamily: 'var(--style-font-mono)' }}>
                    <span
                      style={{
                        color:
                          status === 'ok'
                            ? 'var(--style-good)'
                            : status === 'degraded'
                              ? 'var(--style-bad)'
                              : 'var(--style-muted)',
                        fontWeight: 600,
                      }}
                    >
                      {status}
                    </span>
                    {policyStatus && policyStatus !== 'ok' && (
                      <div style={{ fontSize: 11, color: 'var(--style-bad)' }}>{policyStatus}</div>
                    )}
                  </td>
                  <td style={{ padding: '8px 6px', fontFamily: 'var(--style-font-mono)', fontSize: 11.5 }}>
                    {c.isSidecar ? (
                      <>
                        <div>{a.ktranslate_active_image || '—'}</div>
                        {a.ktranslate_desired_image && a.ktranslate_desired_image !== a.ktranslate_active_image && (
                          <div style={{ color: 'var(--style-warn)' }}>want: {a.ktranslate_desired_image}</div>
                        )}
                      </>
                    ) : (
                      <span style={{ color: 'var(--style-muted)' }}>remotecfg managed</span>
                    )}
                  </td>
                  <td style={{ padding: '8px 6px', fontFamily: 'var(--style-font-mono)', fontSize: 11.5 }}>
                    {a.sites_status || '—'}
                  </td>
                  <td style={{ padding: '8px 6px', color: 'var(--style-muted)' }}>{formatAgo(c.updatedAt)}</td>
                  <td style={{ padding: '8px 6px', textAlign: 'right' }}>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void decommission(c.id)}
                      style={{
                        padding: '4px 8px',
                        fontSize: 11.5,
                        borderRadius: 4,
                        border: '1px solid var(--style-line)',
                        background: 'transparent',
                        color: 'var(--style-muted)',
                        cursor: 'pointer',
                      }}
                    >
                      Decommission
                    </button>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}
