import { useEffect, useState, type CSSProperties } from 'react';
import {
  collectorMatchesPipeline,
  deletePipelineById,
  parseListInput,
  serializeSiteContents,
  upsertSiteSpec,
  validateSiteInput,
  type CollectorRecord,
  type SiteSpec,
} from '../fleetModel';

type Props = {
  sites: SiteSpec[];
  collectors: CollectorRecord[];
  selectedSite: string;
  onSelectSite: (site: string) => void;
};

type DraftState = {
  isNew: boolean;
  name: string;
  description: string;
  cidrsText: string;
  ignoresText: string;
  pollIntervalSec: number;
  discoveryThreads: number;
  traps: boolean;
  syslog: boolean;
  netflow: boolean;
  sflow: boolean;
  awsSecretName: string;
  targetScope: string;
  enabled: boolean;
  rescanNonce: number;
  revision: number;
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

function draftFromSite(site?: SiteSpec): DraftState {
  if (!site) {
    return {
      isNew: true,
      name: 'branch3',
      description: 'New branch access & WAN subnet',
      cidrsText: '10.30.0.0/24',
      ignoresText: '',
      pollIntervalSec: 60,
      discoveryThreads: 8,
      traps: true,
      syslog: true,
      netflow: false,
      sflow: false,
      awsSecretName: '',
      targetScope: '__all__',
      enabled: true,
      rescanNonce: 1,
      revision: 1,
    };
  }
  const idMatch = site.matchers.find((m) => m.startsWith('collector.ID='));
  const scope = idMatch ? idMatch.replace(/^collector\.ID="([^"]*)"$/, '$1') : '__all__';
  return {
    isNew: false,
    name: site.name,
    description: site.description,
    cidrsText: site.cidrs.join(', '),
    ignoresText: site.ignores.join(', '),
    pollIntervalSec: site.pollIntervalSec,
    discoveryThreads: site.discoveryThreads,
    traps: site.traps,
    syslog: site.syslog,
    netflow: site.netflow,
    sflow: site.sflow,
    awsSecretName: site.awsSecretName,
    targetScope: scope,
    enabled: site.enabled,
    rescanNonce: site.rescanNonce,
    revision: site.revision,
  };
}

export function SitesView({ sites, collectors, selectedSite, onSelectSite }: Props) {
  const sidecars = collectors.filter((c) => c.isSidecar);
  const editingExisting = sites.find((s) => s.name === selectedSite);
  const editorOpen = selectedSite === '__new__' || Boolean(editingExisting);

  const [draft, setDraft] = useState<DraftState>(() => draftFromSite(editingExisting));
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<{ ok: boolean; text: string } | null>(null);
  const [showRaw, setShowRaw] = useState(false);

  useEffect(() => {
    if (selectedSite === '__new__') {
      setDraft(draftFromSite(undefined));
      setFeedback(null);
    } else if (editingExisting) {
      setDraft(draftFromSite(editingExisting));
      setFeedback(null);
    }
  }, [selectedSite, editingExisting?.revision, editingExisting?.enabled, editingExisting?.rescanNonce]);

  function buildSpec(nextRevision: number, nextRescanNonce: number) {
    const cidrs = parseListInput(draft.cidrsText);
    const ignores = parseListInput(draft.ignoresText);
    const matchers =
      draft.targetScope === '__all__'
        ? ['role="ktrans-sidecar"']
        : ['role="ktrans-sidecar"', `collector.ID="${draft.targetScope}"`];
    return {
      name: draft.name.trim(),
      enabled: draft.enabled,
      matchers,
      description: draft.description.trim(),
      cidrs,
      ignores,
      pollIntervalSec: draft.pollIntervalSec,
      discoveryThreads: draft.discoveryThreads,
      traps: draft.traps,
      syslog: draft.syslog,
      netflow: draft.netflow,
      sflow: draft.sflow,
      awsSecretName: draft.awsSecretName.trim(),
      rescanNonce: nextRescanNonce,
      revision: nextRevision,
    };
  }

  async function saveDraft() {
    const cidrs = parseListInput(draft.cidrsText);
    const ignores = parseListInput(draft.ignoresText);
    const err = validateSiteInput(draft.name.trim(), cidrs, ignores);
    if (err) {
      setFeedback({ ok: false, text: err });
      return;
    }
    if (draft.isNew && sites.some((s) => s.name === draft.name.trim())) {
      setFeedback({ ok: false, text: `Site "${draft.name.trim()}" already exists. Select it from the table to edit.` });
      return;
    }
    setBusy(true);
    const nextRev = draft.isNew ? 1 : draft.revision + 1;
    const spec = buildSpec(nextRev, draft.rescanNonce);
    const out = await upsertSiteSpec(spec);
    setBusy(false);
    setFeedback({ ok: out.ok, text: out.ok ? `Saved ktrans_site_${spec.name} (r${nextRev}).` : out.message });
    if (out.ok) {
      onSelectSite(spec.name);
    }
  }

  async function toggleSiteEnabled(site: SiteSpec) {
    setBusy(true);
    const out = await upsertSiteSpec({
      name: site.name,
      enabled: !site.enabled,
      matchers: site.matchers,
      description: site.description,
      cidrs: site.cidrs,
      ignores: site.ignores,
      pollIntervalSec: site.pollIntervalSec,
      discoveryThreads: site.discoveryThreads,
      traps: site.traps,
      syslog: site.syslog,
      netflow: site.netflow,
      sflow: site.sflow,
      awsSecretName: site.awsSecretName,
      rescanNonce: site.rescanNonce,
      revision: site.revision,
    });
    setBusy(false);
    setFeedback({
      ok: out.ok,
      text: out.ok ? `${site.name} ${!site.enabled ? 'enabled (managed)' : 'unmanaged (paused)'}.` : out.message,
    });
  }

  async function triggerDiscovery(site: SiteSpec) {
    setBusy(true);
    const nextNonce = site.rescanNonce + 1;
    const out = await upsertSiteSpec({
      name: site.name,
      enabled: site.enabled,
      matchers: site.matchers,
      description: site.description,
      cidrs: site.cidrs,
      ignores: site.ignores,
      pollIntervalSec: site.pollIntervalSec,
      discoveryThreads: site.discoveryThreads,
      traps: site.traps,
      syslog: site.syslog,
      netflow: site.netflow,
      sflow: site.sflow,
      awsSecretName: site.awsSecretName,
      rescanNonce: nextNonce,
      revision: site.revision + 1,
    });
    setBusy(false);
    setFeedback({
      ok: out.ok,
      text: out.ok ? `Queued NetScan discovery #${nextNonce} for ${site.name}.` : out.message,
    });
  }

  async function removeSite(site: SiteSpec) {
    setBusy(true);
    const out = await deletePipelineById(site.pipelineId);
    setBusy(false);
    setFeedback({
      ok: out.ok,
      text: out.ok
        ? `Deleted pipeline ${site.pipelineName}. Sidecars will prune groups/${site.name}.env on next poll.`
        : out.message,
    });
    if (out.ok && selectedSite === site.name) {
      onSelectSite('');
    }
  }

  const previewSpec = buildSpec(draft.isNew ? 1 : draft.revision + 1, draft.rescanNonce);

  return (
    <div style={{ display: 'grid', gap: 16 }}>
      <div
        data-page-sources='["pipelines","collectors"]'
        style={cardStyle}
      >
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12 }}>
          <div>
            <h2 style={{ margin: 0, fontSize: 16 }}>Managed Sites & NetScan Subnets ({sites.length})</h2>
            <div style={{ fontSize: 12, color: 'var(--style-muted)', marginTop: 2 }}>
              Each site is stored as its own Fleet pipeline (<code>ktrans_site_&lt;name&gt;</code>) so edits and deletes
              never touch other sites.
            </div>
          </div>
          <button
            type="button"
            disabled={busy}
            onClick={() => onSelectSite('__new__')}
            style={{
              padding: '7px 13px',
              borderRadius: 5,
              border: 'none',
              background: 'var(--style-accent)',
              color: 'var(--style-on-accent)',
              fontWeight: 600,
              fontSize: 12.5,
              cursor: 'pointer',
            }}
          >
            + Add Site / Subnet
          </button>
        </div>

        {feedback && (
          <div
            style={{
              marginBottom: 12,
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

        <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 12.5 }}>
          <thead>
            <tr style={{ textAlign: 'left', borderBottom: '1px solid var(--style-line)', color: 'var(--style-muted)' }}>
              <th style={{ padding: '7px 6px' }}>Site</th>
              <th style={{ padding: '7px 6px' }}>CIDRs & Exclusions</th>
              <th style={{ padding: '7px 6px' }}>Poll / Listeners</th>
              <th style={{ padding: '7px 6px' }}>Credentials</th>
              <th style={{ padding: '7px 6px' }}>Collector Convergence</th>
              <th style={{ padding: '7px 6px', textAlign: 'right' }}>Actions</th>
            </tr>
          </thead>
          <tbody>
            {sites.map((s) => {
              const listeners = [
                s.traps && 'Traps',
                s.syslog && 'Syslog',
                s.netflow && 'NetFlow',
                s.sflow && 'sFlow',
              ]
                .filter(Boolean)
                .join(', ');
              const matchedCols = sidecars.filter((c) => collectorMatchesPipeline(c, s.matchers));
              return (
                <tr
                  key={s.name}
                  style={{
                    borderBottom: '1px solid var(--style-line)',
                    opacity: s.enabled ? 1 : 0.62,
                    background: selectedSite === s.name ? 'color-mix(in srgb, var(--style-accent) 9%, transparent)' : undefined,
                  }}
                >
                  <td style={{ padding: '9px 6px' }}>
                    <div style={{ fontWeight: 600, fontFamily: 'var(--style-font-mono)' }}>{s.name}</div>
                    <div style={{ fontSize: 11.5, color: 'var(--style-muted)' }}>{s.description || 'No description'}</div>
                  </td>
                  <td style={{ padding: '9px 6px', fontFamily: 'var(--style-font-mono)' }}>
                    <div>{s.cidrs.join(', ')}</div>
                    {s.ignores.length > 0 && (
                      <div style={{ fontSize: 11, color: 'var(--style-muted)' }}>ignore: {s.ignores.join(', ')}</div>
                    )}
                  </td>
                  <td style={{ padding: '9px 6px' }}>
                    <div>Every {s.pollIntervalSec}s · {s.discoveryThreads} threads</div>
                    <div style={{ fontSize: 11.5, color: 'var(--style-muted)' }}>{listeners || 'SNMP poll only'}</div>
                  </td>
                  <td style={{ padding: '9px 6px', fontFamily: 'var(--style-font-mono)', fontSize: 11.5 }}>
                    {s.awsSecretName ? `aws:${s.awsSecretName}` : `local-secrets/${s.name}.env`}
                  </td>
                  <td style={{ padding: '9px 6px', fontFamily: 'var(--style-font-mono)', fontSize: 11.5 }}>
                    {!s.enabled ? (
                      <span style={{ color: 'var(--style-muted)' }}>Unmanaged (pipeline disabled)</span>
                    ) : matchedCols.length === 0 ? (
                      <span style={{ color: 'var(--style-warn)' }}>0 sidecars match {s.matchers.join(', ')}</span>
                    ) : (
                      matchedCols.map((c) => (
                        <div key={c.id}>
                          {c.id}: <strong>{c.sitesMap[s.name] ?? 'pending'}</strong>
                        </div>
                      ))
                    )}
                  </td>
                  <td style={{ padding: '9px 6px', textAlign: 'right', whiteSpace: 'nowrap' }}>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => onSelectSite(s.name)}
                      style={{ marginRight: 6, padding: '4px 8px', fontSize: 11.5, cursor: 'pointer', borderRadius: 4, border: '1px solid var(--style-line)', background: 'transparent', color: 'var(--style-ink)' }}
                    >
                      Edit
                    </button>
                    <button
                      type="button"
                      disabled={busy || !s.enabled}
                      onClick={() => void triggerDiscovery(s)}
                      style={{ marginRight: 6, padding: '4px 8px', fontSize: 11.5, cursor: 'pointer', borderRadius: 4, border: '1px solid var(--style-line)', background: 'transparent', color: 'var(--style-ink)' }}
                    >
                      Rescan
                    </button>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void toggleSiteEnabled(s)}
                      style={{ marginRight: 6, padding: '4px 8px', fontSize: 11.5, cursor: 'pointer', borderRadius: 4, border: '1px solid var(--style-line)', background: 'transparent', color: 'var(--style-ink)' }}
                    >
                      {s.enabled ? 'Unmanage' : 'Manage'}
                    </button>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void removeSite(s)}
                      style={{ padding: '4px 8px', fontSize: 11.5, cursor: 'pointer', borderRadius: 4, border: '1px solid var(--style-bad)', background: 'transparent', color: 'var(--style-bad)' }}
                    >
                      Delete
                    </button>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      {editorOpen && (
        <div style={cardStyle}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12 }}>
            <h3 style={{ margin: 0, fontSize: 15 }}>
              {draft.isNew ? 'Create Site / NetScan Pipeline' : `Edit Site: ${draft.name} (current r${draft.revision})`}
            </h3>
            <button
              type="button"
              onClick={() => onSelectSite('')}
              style={{ padding: '4px 9px', borderRadius: 4, border: '1px solid var(--style-line)', background: 'transparent', color: 'var(--style-muted)', cursor: 'pointer', fontSize: 12 }}
            >
              Close
            </button>
          </div>

          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr', gap: 12, fontSize: 12.5 }}>
            <label>
              Site ID (becomes <code>snmp_group</code>)
              <input
                disabled={!draft.isNew}
                value={draft.name}
                onChange={(e) => setDraft({ ...draft, name: e.target.value })}
                style={{ ...inputStyle, marginTop: 4, opacity: draft.isNew ? 1 : 0.65 }}
              />
            </label>

            <label>
              Description
              <input
                value={draft.description}
                onChange={(e) => setDraft({ ...draft, description: e.target.value })}
                style={{ ...inputStyle, marginTop: 4 }}
              />
            </label>

            <label>
              Assigned Polling Engine(s)
              <select
                value={draft.targetScope}
                onChange={(e) => setDraft({ ...draft, targetScope: e.target.value })}
                style={{ ...inputStyle, marginTop: 4 }}
              >
                <option value="__all__">All ktrans-sidecar engines (role="ktrans-sidecar")</option>
                {sidecars.map((c) => (
                  <option key={c.id} value={c.id}>
                    Pin to {c.id}
                  </option>
                ))}
              </select>
            </label>

            <label>
              Target IPv4 CIDRs (comma or space separated)
              <input
                value={draft.cidrsText}
                onChange={(e) => setDraft({ ...draft, cidrsText: e.target.value })}
                style={{ ...inputStyle, marginTop: 4, fontFamily: 'var(--style-font-mono)' }}
              />
            </label>

            <label>
              Excluded IPs (optional)
              <input
                placeholder="10.20.31.254"
                value={draft.ignoresText}
                onChange={(e) => setDraft({ ...draft, ignoresText: e.target.value })}
                style={{ ...inputStyle, marginTop: 4, fontFamily: 'var(--style-font-mono)' }}
              />
            </label>

            <label>
              AWS Secrets Manager SNMPv3 Secret (optional pointer)
              <input
                placeholder="Leave blank to use host local-secrets/<site>.env"
                value={draft.awsSecretName}
                onChange={(e) => setDraft({ ...draft, awsSecretName: e.target.value })}
                style={{ ...inputStyle, marginTop: 4, fontFamily: 'var(--style-font-mono)' }}
              />
            </label>

            <label>
              SNMP Poll Interval (seconds)
              <input
                type="number"
                min={15}
                max={3600}
                value={draft.pollIntervalSec}
                onChange={(e) => setDraft({ ...draft, pollIntervalSec: Number(e.target.value) || 60 })}
                style={{ ...inputStyle, marginTop: 4 }}
              />
            </label>

            <label>
              Discovery Threads
              <input
                type="number"
                min={1}
                max={64}
                value={draft.discoveryThreads}
                onChange={(e) => setDraft({ ...draft, discoveryThreads: Number(e.target.value) || 8 })}
                style={{ ...inputStyle, marginTop: 4 }}
              />
            </label>

            <div style={{ display: 'flex', alignItems: 'end', gap: 14, paddingBottom: 6 }}>
              {(['traps', 'syslog', 'netflow', 'sflow'] as const).map((k) => (
                <label key={k} style={{ display: 'inline-flex', alignItems: 'center', gap: 5, cursor: 'pointer' }}>
                  <input
                    type="checkbox"
                    checked={draft[k]}
                    onChange={(e) => setDraft({ ...draft, [k]: e.target.checked })}
                  />
                  {k}
                </label>
              ))}
            </div>
          </div>

          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginTop: 14 }}>
            <button
              type="button"
              onClick={() => setShowRaw(!showRaw)}
              style={{ background: 'none', border: 'none', padding: 0, color: 'var(--style-accent)', cursor: 'pointer', fontSize: 12 }}
            >
              {showRaw ? 'Hide Fleet pipeline payload' : 'Preview Fleet pipeline payload'}
            </button>

            <div style={{ display: 'flex', gap: 8 }}>
              <button
                type="button"
                disabled={busy}
                onClick={() => void saveDraft()}
                style={{
                  padding: '7px 16px',
                  borderRadius: 5,
                  border: 'none',
                  background: 'var(--style-accent)',
                  color: 'var(--style-on-accent)',
                  fontWeight: 600,
                  fontSize: 12.5,
                  cursor: 'pointer',
                }}
              >
                {busy ? 'Submitting to Fleet…' : draft.isNew ? `Create ktrans_site_${draft.name || 'site'}` : `Save Changes (r${draft.revision + 1})`}
              </button>
            </div>
          </div>

          {showRaw && (
            <pre
              style={{
                marginTop: 10,
                padding: 10,
                borderRadius: 4,
                background: 'var(--style-bg)',
                border: '1px solid var(--style-line)',
                fontSize: 11.5,
                fontFamily: 'var(--style-font-mono)',
                overflowX: 'auto',
              }}
            >
              {serializeSiteContents(previewSpec)}
            </pre>
          )}
        </div>
      )}
    </div>
  );
}
