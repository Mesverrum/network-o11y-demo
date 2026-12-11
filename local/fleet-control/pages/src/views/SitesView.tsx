import { useEffect, useState, type CSSProperties } from 'react';
import {
  RESERVED_TCP_PORTS,
  RESERVED_UDP_PORTS,
  collectorMatchesPipeline,
  computePortRegistry,
  deletePipelineById,
  parseListInput,
  serializeSiteContents,
  upsertListenerSpec,
  upsertSiteSpec,
  validateListenerInput,
  validateSiteInput,
  type CollectorRecord,
  type ListenerKind,
  type ListenerSpec,
  type SiteSpec,
} from '../fleetModel';

type Props = {
  sites: SiteSpec[];
  listeners: ListenerSpec[];
  collectors: CollectorRecord[];
  selectedSite: string;
  onSelectSite: (site: string) => void;
};

type DraftState = {
  isNew: boolean;
  name: string;
  description: string;
  site: string;
  cidrsText: string;
  ignoresText: string;
  metalistenPort: number;
  trapPort: number;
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

type ListenerDraft = {
  isNew: boolean;
  name: string;
  service: string;
  kind: ListenerKind;
  port: number;
  metaPort: number;
  nfSource: string;
  extraArgsText: string;
  enabled: boolean;
  targetScope: string;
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

function draftFromSite(site: SiteSpec | undefined, existingSites: SiteSpec[]): DraftState {
  if (!site) {
    const usedMeta = new Set(existingSites.map((s) => s.metalistenPort));
    const usedTrap = new Set(existingSites.map((s) => s.trapPort));
    let nextMeta = 9992;
    while (usedMeta.has(nextMeta) || (RESERVED_TCP_PORTS as readonly number[]).includes(nextMeta)) nextMeta--;
    let nextTrap = 1623;
    while (usedTrap.has(nextTrap) || (RESERVED_UDP_PORTS as readonly number[]).includes(nextTrap)) nextTrap++;

    return {
      isNew: true,
      name: 'srl-branch3',
      description: 'New branch access & WAN subnet',
      site: 'branch3',
      cidrsText: '10.30.0.0/24',
      ignoresText: '',
      metalistenPort: nextMeta,
      trapPort: nextTrap,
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
    site: site.site,
    cidrsText: site.cidrs.join(', '),
    ignoresText: site.ignores.join(', '),
    metalistenPort: site.metalistenPort,
    trapPort: site.trapPort,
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

function draftFromListener(listener?: ListenerSpec): ListenerDraft {
  if (!listener) {
    return {
      isNew: true,
      name: 'ktranslate-flow2',
      service: 'flow2',
      kind: 'netflow',
      port: 9991,
      metaPort: 9990,
      nfSource: 'netflow9',
      extraArgsText: '--dns=127.0.0.1:53',
      enabled: true,
      targetScope: '__all__',
    };
  }
  const idMatch = listener.matchers.find((m) => m.startsWith('collector.ID='));
  const scope = idMatch ? idMatch.replace(/^collector\.ID="([^"]*)"$/, '$1') : '__all__';
  return {
    isNew: false,
    name: listener.name,
    service: listener.service,
    kind: listener.kind,
    port: listener.port,
    metaPort: listener.metaPort,
    nfSource: listener.nfSource,
    extraArgsText: listener.extraArgs.join(', '),
    enabled: listener.enabled,
    targetScope: scope,
  };
}

export function SitesView({ sites, listeners, collectors, selectedSite, onSelectSite }: Props) {
  const sidecars = collectors.filter((c) => c.isSidecar);
  const editingExisting = sites.find((s) => s.name === selectedSite);
  const editorOpen = selectedSite === '__new__' || Boolean(editingExisting);

  const [draft, setDraft] = useState<DraftState>(() => draftFromSite(editingExisting, sites));
  const [selectedListener, setSelectedListener] = useState<string>('');
  const editingListener = listeners.find((l) => l.name === selectedListener);
  const listenerEditorOpen = selectedListener === '__new__' || Boolean(editingListener);
  const [listenerDraft, setListenerDraft] = useState<ListenerDraft>(() => draftFromListener(editingListener));

  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<{ ok: boolean; text: string } | null>(null);
  const [showRaw, setShowRaw] = useState(false);

  useEffect(() => {
    if (selectedSite === '__new__') {
      setDraft(draftFromSite(undefined, sites));
      setFeedback(null);
    } else if (editingExisting) {
      setDraft(draftFromSite(editingExisting, sites));
      setFeedback(null);
    }
  }, [selectedSite, editingExisting?.revision, editingExisting?.enabled, editingExisting?.rescanNonce]);

  useEffect(() => {
    if (selectedListener === '__new__') {
      setListenerDraft(draftFromListener(undefined));
    } else if (editingListener) {
      setListenerDraft(draftFromListener(editingListener));
    }
  }, [selectedListener, editingListener?.port, editingListener?.metaPort, editingListener?.enabled]);

  const { claims, conflicts } = computePortRegistry(sites, listeners);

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
      site: draft.site.trim(),
      cidrs,
      ignores,
      metalistenPort: draft.metalistenPort,
      trapPort: draft.trapPort,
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

  function buildListenerSpec() {
    const matchers =
      listenerDraft.targetScope === '__all__'
        ? ['role="ktrans-sidecar"']
        : ['role="ktrans-sidecar"', `collector.ID="${listenerDraft.targetScope}"`];
    return {
      name: listenerDraft.name.trim(),
      service: listenerDraft.service.trim() || listenerDraft.kind,
      kind: listenerDraft.kind,
      port: listenerDraft.port,
      metaPort: listenerDraft.metaPort,
      nfSource: listenerDraft.nfSource.trim(),
      extraArgs: parseListInput(listenerDraft.extraArgsText),
      enabled: listenerDraft.enabled,
      matchers,
    };
  }

  async function saveDraft() {
    const cidrs = parseListInput(draft.cidrsText);
    const ignores = parseListInput(draft.ignoresText);
    const err = validateSiteInput(draft.name.trim(), cidrs, ignores, draft.metalistenPort, draft.trapPort);
    if (err) {
      setFeedback({ ok: false, text: err });
      return;
    }
    if (draft.isNew && sites.some((s) => s.name === draft.name.trim())) {
      setFeedback({ ok: false, text: `Site "${draft.name.trim()}" already exists. Select it from the table to edit.` });
      return;
    }
    const nextRev = draft.isNew ? 1 : draft.revision + 1;
    const spec = buildSpec(nextRev, draft.rescanNonce);
    const candidateSites = [...sites.filter((s) => s.name !== spec.name), spec];
    const check = computePortRegistry(candidateSites, listeners);
    if (check.conflicts.length > 0) {
      setFeedback({ ok: false, text: `Port conflict: ${check.conflicts.join('; ')}` });
      return;
    }

    setBusy(true);
    const out = await upsertSiteSpec(spec);
    setBusy(false);
    const pipeName = `ktrans_site_${spec.name.replace(/-/g, '_')}`;
    setFeedback({ ok: out.ok, text: out.ok ? `Saved ${pipeName} (r${nextRev}).` : out.message });
    if (out.ok) {
      onSelectSite(spec.name);
    }
  }

  async function saveListenerDraft() {
    const spec = buildListenerSpec();
    const err = validateListenerInput(spec);
    if (err) {
      setFeedback({ ok: false, text: err });
      return;
    }
    if (listenerDraft.isNew && listeners.some((l) => l.name === spec.name)) {
      setFeedback({ ok: false, text: `Listener "${spec.name}" already exists.` });
      return;
    }
    const candidateListeners = [
      ...listeners.filter((l) => l.name !== spec.name),
      { ...spec, pipelineEnabled: true },
    ];
    const check = computePortRegistry(sites, candidateListeners);
    if (check.conflicts.length > 0) {
      setFeedback({ ok: false, text: `Port conflict: ${check.conflicts.join('; ')}` });
      return;
    }
    setBusy(true);
    const out = await upsertListenerSpec(spec);
    setBusy(false);
    setFeedback({ ok: out.ok, text: out.ok ? `Saved listener ${spec.name}.` : out.message });
    if (out.ok) {
      setSelectedListener(spec.name);
    }
  }

  async function toggleListenerEnabled(l: ListenerSpec) {
    setBusy(true);
    const out = await upsertListenerSpec({
      name: l.name,
      service: l.service,
      kind: l.kind,
      port: l.port,
      metaPort: l.metaPort,
      nfSource: l.nfSource,
      extraArgs: l.extraArgs,
      enabled: !l.enabled,
      matchers: l.matchers,
    });
    setBusy(false);
    setFeedback({ ok: out.ok, text: out.ok ? `${l.name} ${!l.enabled ? 'enabled' : 'disabled'}.` : out.message });
  }

  async function toggleSiteEnabled(site: SiteSpec) {
    setBusy(true);
    const out = await upsertSiteSpec({
      name: site.name,
      enabled: !site.enabled,
      matchers: site.matchers,
      description: site.description,
      site: site.site,
      cidrs: site.cidrs,
      ignores: site.ignores,
      metalistenPort: site.metalistenPort,
      trapPort: site.trapPort,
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
      site: site.site,
      cidrs: site.cidrs,
      ignores: site.ignores,
      metalistenPort: site.metalistenPort,
      trapPort: site.trapPort,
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

  async function removePipeline(id: string, label: string, clearSite?: string) {
    setBusy(true);
    const out = await deletePipelineById(id);
    setBusy(false);
    setFeedback({
      ok: out.ok,
      text: out.ok
        ? `Deleted pipeline ${label}. Sidecars will converge on next poll.`
        : out.message,
    });
    if (out.ok && clearSite && selectedSite === clearSite) {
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
              Each site is stored as its own Fleet pipeline (<code>ktrans_site_&lt;name&gt;</code>) with isolated
              targets, SNMP ports, and rescan nonce.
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
              <th style={{ padding: '7px 6px' }}>Ports (Meta / Trap)</th>
              <th style={{ padding: '7px 6px' }}>Poll / Threads</th>
              <th style={{ padding: '7px 6px' }}>Credentials</th>
              <th style={{ padding: '7px 6px' }}>Collector Convergence</th>
              <th style={{ padding: '7px 6px', textAlign: 'right' }}>Actions</th>
            </tr>
          </thead>
          <tbody>
            {sites.map((s) => {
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
                    <div style={{ fontSize: 11.5, color: 'var(--style-muted)' }}>
                      {s.site ? `site=${s.site}` : s.description || 'No description'}
                    </div>
                  </td>
                  <td style={{ padding: '9px 6px', fontFamily: 'var(--style-font-mono)' }}>
                    <div>{s.cidrs.join(', ') || '—'}</div>
                    {s.ignores.length > 0 && (
                      <div style={{ fontSize: 11, color: 'var(--style-muted)' }}>ignore: {s.ignores.join(', ')}</div>
                    )}
                  </td>
                  <td style={{ padding: '9px 6px', fontFamily: 'var(--style-font-mono)', fontSize: 11.5 }}>
                    TCP {s.metalistenPort} / UDP {s.trapPort}
                  </td>
                  <td style={{ padding: '9px 6px' }}>
                    <div>{s.pollIntervalSec}s · {s.discoveryThreads} threads</div>
                    <div style={{ fontSize: 11, color: 'var(--style-muted)' }}>nonce #{s.rescanNonce}</div>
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
                      onClick={() => void removePipeline(s.pipelineId, s.pipelineName, s.name)}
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
              Site ID (DNS label, becomes Deployment suffix)
              <input
                disabled={!draft.isNew}
                value={draft.name}
                onChange={(e) => setDraft({ ...draft, name: e.target.value })}
                style={{ ...inputStyle, marginTop: 4, opacity: draft.isNew ? 1 : 0.65 }}
              />
            </label>

            <label>
              Site Tag (`SITE=` for trap routing, optional)
              <input
                placeholder="hq / branch1 / branch2"
                value={draft.site}
                onChange={(e) => setDraft({ ...draft, site: e.target.value })}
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
              Target IPv4 IPs / CIDRs (comma or space separated)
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
              Description
              <input
                value={draft.description}
                onChange={(e) => setDraft({ ...draft, description: e.target.value })}
                style={{ ...inputStyle, marginTop: 4 }}
              />
            </label>

            <label>
              Metalisten TCP Port (hostNetwork)
              <input
                type="number"
                min={1}
                max={65535}
                value={draft.metalistenPort}
                onChange={(e) => setDraft({ ...draft, metalistenPort: Number(e.target.value) || 9997 })}
                style={{ ...inputStyle, marginTop: 4, fontFamily: 'var(--style-font-mono)' }}
              />
            </label>

            <label>
              SNMP Trap UDP Port (hostNetwork)
              <input
                type="number"
                min={1}
                max={65535}
                value={draft.trapPort}
                onChange={(e) => setDraft({ ...draft, trapPort: Number(e.target.value) || 1620 })}
                style={{ ...inputStyle, marginTop: 4, fontFamily: 'var(--style-font-mono)' }}
              />
            </label>

            <label>
              AWS Secrets Manager SNMPv3 Secret (optional)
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
                {busy
                  ? 'Submitting to Fleet…'
                  : draft.isNew
                    ? `Create ktrans_site_${(draft.name || 'site').replace(/-/g, '_')}`
                    : `Save Changes (r${draft.revision + 1})`}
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

      <div style={{ display: 'grid', gridTemplateColumns: '1.4fr 1fr', gap: 16 }}>
        <div data-page-sources='["pipelines"]' style={cardStyle}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 10 }}>
            <div>
              <h2 style={{ margin: 0, fontSize: 15 }}>Flow & Syslog Listeners ({listeners.length})</h2>
              <div style={{ fontSize: 12, color: 'var(--style-muted)', marginTop: 2 }}>
                Rendered to <code>local/listeners.json</code> via <code>ktrans_listener_*</code> pipelines
              </div>
            </div>
            <button
              type="button"
              disabled={busy}
              onClick={() => setSelectedListener('__new__')}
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
              + Add Listener
            </button>
          </div>

          <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 12.5 }}>
            <thead>
              <tr style={{ textAlign: 'left', borderBottom: '1px solid var(--style-line)', color: 'var(--style-muted)' }}>
                <th style={{ padding: '6px 5px' }}>Deployment</th>
                <th style={{ padding: '6px 5px' }}>Kind</th>
                <th style={{ padding: '6px 5px' }}>UDP / Meta</th>
                <th style={{ padding: '6px 5px' }}>Status</th>
                <th style={{ padding: '6px 5px', textAlign: 'right' }}>Actions</th>
              </tr>
            </thead>
            <tbody>
              {listeners.map((l) => (
                <tr key={l.name} style={{ borderBottom: '1px solid var(--style-line)', opacity: l.enabled ? 1 : 0.6 }}>
                  <td style={{ padding: '7px 5px', fontFamily: 'var(--style-font-mono)', fontWeight: 600 }}>{l.name}</td>
                  <td style={{ padding: '7px 5px' }}>
                    {l.kind}
                    {l.nfSource ? ` (${l.nfSource})` : ''}
                  </td>
                  <td style={{ padding: '7px 5px', fontFamily: 'var(--style-font-mono)', fontSize: 11.5 }}>
                    UDP {l.port} / TCP {l.metaPort}
                  </td>
                  <td style={{ padding: '7px 5px', fontFamily: 'var(--style-font-mono)', fontSize: 11.5 }}>
                    {l.enabled ? 'enabled' : 'disabled'}
                  </td>
                  <td style={{ padding: '7px 5px', textAlign: 'right', whiteSpace: 'nowrap' }}>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => setSelectedListener(l.name)}
                      style={{ marginRight: 5, padding: '3px 7px', fontSize: 11.5, borderRadius: 4, border: '1px solid var(--style-line)', background: 'transparent', color: 'var(--style-ink)', cursor: 'pointer' }}
                    >
                      Edit
                    </button>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void toggleListenerEnabled(l)}
                      style={{ marginRight: 5, padding: '3px 7px', fontSize: 11.5, borderRadius: 4, border: '1px solid var(--style-line)', background: 'transparent', color: 'var(--style-ink)', cursor: 'pointer' }}
                    >
                      {l.enabled ? 'Disable' : 'Enable'}
                    </button>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void removePipeline(l.pipelineId, l.pipelineName)}
                      style={{ padding: '3px 7px', fontSize: 11.5, borderRadius: 4, border: '1px solid var(--style-bad)', background: 'transparent', color: 'var(--style-bad)', cursor: 'pointer' }}
                    >
                      Delete
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>

          {listenerEditorOpen && (
            <div style={{ marginTop: 12, paddingTop: 12, borderTop: '1px solid var(--style-line)' }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
                <strong style={{ fontSize: 13 }}>
                  {listenerDraft.isNew ? 'New Listener Pipeline' : `Edit ${listenerDraft.name}`}
                </strong>
                <button
                  type="button"
                  onClick={() => setSelectedListener('')}
                  style={{ padding: '3px 8px', fontSize: 11.5, borderRadius: 4, border: '1px solid var(--style-line)', background: 'transparent', color: 'var(--style-muted)', cursor: 'pointer' }}
                >
                  Close
                </button>
              </div>
              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr', gap: 10, fontSize: 12 }}>
                <label>
                  Name (`ktranslate-...`)
                  <input
                    disabled={!listenerDraft.isNew}
                    value={listenerDraft.name}
                    onChange={(e) => setListenerDraft({ ...listenerDraft, name: e.target.value })}
                    style={{ ...inputStyle, marginTop: 3, fontFamily: 'var(--style-font-mono)' }}
                  />
                </label>
                <label>
                  Kind
                  <select
                    value={listenerDraft.kind}
                    onChange={(e) => {
                      const k = e.target.value as ListenerKind;
                      setListenerDraft({
                        ...listenerDraft,
                        kind: k,
                        nfSource: k === 'netflow' ? 'netflow9' : k === 'sflow' ? 'sflow' : '',
                      });
                    }}
                    style={{ ...inputStyle, marginTop: 3 }}
                  >
                    <option value="netflow">netflow</option>
                    <option value="sflow">sflow</option>
                    <option value="syslog">syslog</option>
                  </select>
                </label>
                <label>
                  Service Name
                  <input
                    value={listenerDraft.service}
                    onChange={(e) => setListenerDraft({ ...listenerDraft, service: e.target.value })}
                    style={{ ...inputStyle, marginTop: 3, fontFamily: 'var(--style-font-mono)' }}
                  />
                </label>
                <label>
                  Listen UDP Port
                  <input
                    type="number"
                    value={listenerDraft.port}
                    onChange={(e) => setListenerDraft({ ...listenerDraft, port: Number(e.target.value) || 0 })}
                    style={{ ...inputStyle, marginTop: 3, fontFamily: 'var(--style-font-mono)' }}
                  />
                </label>
                <label>
                  Meta TCP Port
                  <input
                    type="number"
                    value={listenerDraft.metaPort}
                    onChange={(e) => setListenerDraft({ ...listenerDraft, metaPort: Number(e.target.value) || 0 })}
                    style={{ ...inputStyle, marginTop: 3, fontFamily: 'var(--style-font-mono)' }}
                  />
                </label>
                <label>
                  `nf_source` (flow only)
                  <input
                    disabled={listenerDraft.kind === 'syslog'}
                    value={listenerDraft.nfSource}
                    onChange={(e) => setListenerDraft({ ...listenerDraft, nfSource: e.target.value })}
                    style={{ ...inputStyle, marginTop: 3, fontFamily: 'var(--style-font-mono)' }}
                  />
                </label>
              </div>
              <div style={{ display: 'grid', gridTemplateColumns: '1fr auto', gap: 10, marginTop: 8, alignItems: 'end', fontSize: 12 }}>
                <label>
                  Extra CLI Args (comma/space separated)
                  <input
                    value={listenerDraft.extraArgsText}
                    onChange={(e) => setListenerDraft({ ...listenerDraft, extraArgsText: e.target.value })}
                    style={{ ...inputStyle, marginTop: 3, fontFamily: 'var(--style-font-mono)' }}
                  />
                </label>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void saveListenerDraft()}
                  style={{ padding: '7px 14px', borderRadius: 4, border: 'none', background: 'var(--style-accent)', color: 'var(--style-on-accent)', fontWeight: 600, fontSize: 12, cursor: 'pointer' }}
                >
                  Save Listener
                </button>
              </div>
            </div>
          )}
        </div>

        <div style={cardStyle}>
          <h2 style={{ margin: '0 0 6px', fontSize: 15 }}>HostNetwork Port Registry</h2>
          <div style={{ fontSize: 12, color: 'var(--style-muted)', marginBottom: 10 }}>
            Reserved static ports: TCP {RESERVED_TCP_PORTS.join(', ')} · UDP {RESERVED_UDP_PORTS.join(', ')}
          </div>
          {conflicts.length > 0 ? (
            <div style={{ marginBottom: 10, padding: '8px 10px', borderRadius: 4, border: '1px solid var(--style-bad)', fontSize: 12, fontFamily: 'var(--style-font-mono)', color: 'var(--style-bad)' }}>
              {conflicts.join(' · ')}
            </div>
          ) : (
            <div style={{ marginBottom: 10, fontSize: 12, color: 'var(--style-good)' }}>
              No hostNetwork port conflicts across sites and listeners.
            </div>
          )}
          <div style={{ display: 'grid', gap: 4, fontSize: 12, fontFamily: 'var(--style-font-mono)', maxHeight: 230, overflowY: 'auto' }}>
            {claims.map((c, idx) => (
              <div key={`${c.proto}-${c.port}-${idx}`} style={{ display: 'flex', justifyContent: 'space-between', borderBottom: '1px solid var(--style-line)', padding: '3px 0' }}>
                <span>{c.proto.toUpperCase()} {c.port}</span>
                <span style={{ color: c.reserved ? 'var(--style-bad)' : 'var(--style-muted)' }}>{c.owner}</span>
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
