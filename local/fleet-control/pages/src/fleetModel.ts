import { grafana } from '@grafana/pages';

export const FLEET_BASE = 'https://fleet-management-prod-028.grafana.net';
export const FLEET_DS_UID = 'fleet-api';
export const STACK_INSTANCE_ID = '1544961';

export const ALLOWED_IMAGE_PREFIXES = [
  'kentik/ktranslate:',
  'ghcr.io/mesverrum/ktranslate:',
  'srl-local/ktranslate:',
  'grafana/alloy:',
  'srl-local/alloy:',
] as const;

export const KTRANSLATE_PRESETS = [
  { label: 'kentik/ktranslate:v2 (General Release)', value: 'kentik/ktranslate:v2' },
  { label: 'ghcr.io/mesverrum/ktranslate:otel-chf-dev (CHF Fix Canary)', value: 'ghcr.io/mesverrum/ktranslate:otel-chf-dev' },
  { label: 'srl-local/ktranslate:otel-chf-dev (Local Lab Build)', value: 'srl-local/ktranslate:otel-chf-dev' },
] as const;

export type CollectorRecord = {
  id: string;
  name: string;
  enabled: boolean;
  updatedAt: string;
  attributes: Record<string, string>;
  isSidecar: boolean;
  sitesMap: Record<string, string>;
};

export type SiteSpec = {
  name: string;
  pipelineId: string;
  pipelineName: string;
  enabled: boolean;
  updatedAt: string;
  matchers: string[];
  description: string;
  cidrs: string[];
  ignores: string[];
  pollIntervalSec: number;
  discoveryThreads: number;
  traps: boolean;
  syslog: boolean;
  netflow: boolean;
  sflow: boolean;
  awsSecretName: string;
  rescanNonce: number;
  revision: number;
  rawContents: string;
};

export type EnginePolicy = {
  pipelineId: string;
  pipelineName: string;
  enabled: boolean;
  updatedAt: string;
  matchers: string[];
  ring: 'default' | 'canary';
  ktranslateImage: string;
  alloyImage: string;
  maintenanceMode: boolean;
  reloadNonce: number;
  notes: string;
};

export type PipelineSummary = {
  id: string;
  name: string;
  enabled: boolean;
  configType: string;
  updatedAt: string;
  matchers: string[];
  contents: string;
  kind: 'site' | 'engine' | 'system';
};

type FrameLike = { fields: Array<{ name: string; values: unknown[] }> };

export function rowsFromFrames(frames: FrameLike[]): Array<Record<string, unknown>> {
  const frame = frames[0];
  if (!frame || frame.fields.length === 0) return [];
  const count = frame.fields[0].values.length;
  const rows: Array<Record<string, unknown>> = [];
  for (let i = 0; i < count; i++) {
    const row: Record<string, unknown> = {};
    for (const f of frame.fields) {
      row[f.name] = f.values[i];
    }
    rows.push(row);
  }
  return rows;
}

function safeJson<T>(raw: unknown, fallback: T): T {
  if (typeof raw !== 'string' || !raw.trim()) return fallback;
  try {
    return JSON.parse(raw) as T;
  } catch {
    return fallback;
  }
}

export function parseSitesStatusAttr(raw: string | undefined): Record<string, string> {
  const out: Record<string, string> = {};
  if (!raw || raw === 'none') return out;
  for (const item of raw.split(',')) {
    const idx = item.indexOf(':');
    if (idx > 0) {
      out[item.slice(0, idx).trim()] = item.slice(idx + 1).trim();
    }
  }
  return out;
}

export function parseCollectors(frames: FrameLike[]): CollectorRecord[] {
  return rowsFromFrames(frames)
    .map((r) => {
      const attributes = safeJson<Record<string, string>>(r.attributes, {});
      const isSidecar = attributes.role === 'ktrans-sidecar' || Boolean(attributes.sidecar_version);
      return {
        id: String(r.id ?? ''),
        name: String(r.name ?? r.id ?? ''),
        enabled: Boolean(r.enabled),
        updatedAt: String(r.updatedAt ?? ''),
        attributes,
        isSidecar,
        sitesMap: parseSitesStatusAttr(attributes.sites_status),
      };
    })
    .sort((a, b) => Number(b.isSidecar) - Number(a.isSidecar) || a.id.localeCompare(b.id));
}

function unquoteYaml(v: string): string {
  const t = v.trim();
  if ((t.startsWith('"') && t.endsWith('"')) || (t.startsWith("'") && t.endsWith("'"))) {
    return t.slice(1, -1).replace(/\\"/g, '"');
  }
  return t;
}

function parseYamlArray(v: string): string[] {
  const t = v.trim();
  if (!t.startsWith('[') || !t.endsWith(']')) return [];
  const inner = t.slice(1, -1).trim();
  if (!inner) return [];
  return inner
    .split(',')
    .map((x) => unquoteYaml(x))
    .filter(Boolean);
}

/** Parse our structured sidecar_state comment block without pulling a runtime YAML parser. */
export function parseSitePipeline(p: PipelineSummary): SiteSpec | null {
  const m = p.contents.match(/\/\*\s*sidecar_state\s*\n([\s\S]*?)\*\//);
  if (!m) return null;
  const lines = m[1].split(/\r?\n/);
  let siteName = p.name.startsWith('ktrans_site_') ? p.name.slice('ktrans_site_'.length) : '';
  const kv: Record<string, string> = {};
  for (const raw of lines) {
    if (!raw.trim() || raw.trim().startsWith('#') || raw.trim() === 'sites:') continue;
    const siteMatch = raw.match(/^\s{2}([a-z][a-z0-9_]{0,31}):\s*$/);
    if (siteMatch) {
      siteName = siteMatch[1];
      continue;
    }
    const propMatch = raw.match(/^\s{4}([a-zA-Z0-9_]+):\s*(.*)$/);
    if (propMatch) {
      kv[propMatch[1]] = propMatch[2].trim();
    }
  }
  if (!siteName) return null;
  const bool = (k: string, d: boolean) => (kv[k] === undefined ? d : kv[k] === 'true');
  const num = (k: string, d: number) => {
    const n = Number(kv[k]);
    return Number.isFinite(n) && n > 0 ? Math.round(n) : d;
  };
  return {
    name: siteName,
    pipelineId: p.id,
    pipelineName: p.name,
    enabled: p.enabled,
    updatedAt: p.updatedAt,
    matchers: p.matchers,
    description: unquoteYaml(kv.description ?? ''),
    cidrs: parseYamlArray(kv.cidrs ?? '[]'),
    ignores: parseYamlArray(kv.ignores ?? '[]'),
    pollIntervalSec: num('poll_interval_sec', 60),
    discoveryThreads: num('discovery_threads', 8),
    traps: bool('traps', true),
    syslog: bool('syslog', true),
    netflow: bool('netflow', false),
    sflow: bool('sflow', false),
    awsSecretName: unquoteYaml(kv.aws_secret_name ?? ''),
    rescanNonce: num('rescan_nonce', 1),
    revision: num('revision', 1),
    rawContents: p.contents,
  };
}

export function parseEnginePipeline(p: PipelineSummary): EnginePolicy | null {
  const m = p.contents.match(/\/\*\s*sidecar_engine\s*\n([\s\S]*?)\*\//);
  if (!m) return null;
  const kv: Record<string, string> = {};
  for (const raw of m[1].split(/\r?\n/)) {
    const propMatch = raw.match(/^\s{2}([a-zA-Z0-9_]+):\s*(.*)$/);
    if (propMatch) {
      kv[propMatch[1]] = propMatch[2].trim();
    }
  }
  const ring = unquoteYaml(kv.ring ?? 'default') === 'canary' ? 'canary' : 'default';
  return {
    pipelineId: p.id,
    pipelineName: p.name,
    enabled: p.enabled,
    updatedAt: p.updatedAt,
    matchers: p.matchers,
    ring,
    ktranslateImage: unquoteYaml(kv.ktranslate_image ?? 'kentik/ktranslate:v2'),
    alloyImage: unquoteYaml(kv.alloy_image ?? 'grafana/alloy:v1.22.1'),
    maintenanceMode: kv.maintenance_mode === 'true',
    reloadNonce: Number(kv.reload_nonce ?? 1) || 1,
    notes: unquoteYaml(kv.notes ?? ''),
  };
}

export function parsePipelines(frames: FrameLike[]): {
  all: PipelineSummary[];
  sites: SiteSpec[];
  engines: EnginePolicy[];
} {
  const all: PipelineSummary[] = rowsFromFrames(frames).map((r) => {
    const name = String(r.name ?? '');
    const contents = String(r.contents ?? '');
    const isSite = name.startsWith('ktrans_site_') || contents.includes('sidecar_state');
    const isEngine = name.startsWith('ktrans_engine_') || contents.includes('sidecar_engine');
    return {
      id: String(r.id ?? ''),
      name,
      enabled: Boolean(r.enabled),
      configType: String(r.configType ?? ''),
      updatedAt: String(r.updatedAt ?? ''),
      matchers: safeJson<string[]>(r.matchers, []),
      contents,
      kind: isSite ? 'site' : isEngine ? 'engine' : 'system',
    };
  });

  const sites: SiteSpec[] = [];
  const engines: EnginePolicy[] = [];
  for (const p of all) {
    if (p.kind === 'site') {
      const parsed = parseSitePipeline(p);
      if (parsed) sites.push(parsed);
    } else if (p.kind === 'engine') {
      const parsed = parseEnginePipeline(p);
      if (parsed) engines.push(parsed);
    }
  }
  sites.sort((a, b) => a.name.localeCompare(b.name));
  engines.sort((a, b) => a.ring.localeCompare(b.ring));
  return { all, sites, engines };
}

function yamlStr(s: string): string {
  return `"${s.replace(/\\/g, '\\\\').replace(/"/g, '\\"')}"`;
}

function yamlArr(items: string[]): string {
  return `[${items.map(yamlStr).join(', ')}]`;
}

export function serializeSiteContents(spec: Omit<SiteSpec, 'pipelineId' | 'pipelineName' | 'updatedAt' | 'rawContents'>): string {
  return [
    '/* sidecar_state',
    'sites:',
    `  ${spec.name}:`,
    `    description: ${yamlStr(spec.description)}`,
    `    cidrs: ${yamlArr(spec.cidrs)}`,
    `    ignores: ${yamlArr(spec.ignores)}`,
    `    poll_interval_sec: ${spec.pollIntervalSec}`,
    `    discovery_threads: ${spec.discoveryThreads}`,
    `    traps: ${spec.traps}`,
    `    syslog: ${spec.syslog}`,
    `    netflow: ${spec.netflow}`,
    `    sflow: ${spec.sflow}`,
    `    aws_secret_name: ${yamlStr(spec.awsSecretName)}`,
    `    rescan_nonce: ${spec.rescanNonce}`,
    `    revision: ${spec.revision}`,
    '*/',
    '',
  ].join('\n');
}

export function serializeEngineContents(policy: Omit<EnginePolicy, 'pipelineId' | 'pipelineName' | 'updatedAt'>): string {
  return [
    '/* sidecar_engine',
    'engine:',
    `  ring: ${yamlStr(policy.ring)}`,
    `  ktranslate_image: ${yamlStr(policy.ktranslateImage)}`,
    `  alloy_image: ${yamlStr(policy.alloyImage)}`,
    `  maintenance_mode: ${policy.maintenanceMode}`,
    `  reload_nonce: ${policy.reloadNonce}`,
    `  notes: ${yamlStr(policy.notes)}`,
    '*/',
    '',
  ].join('\n');
}

const SITE_NAME_RE = /^[a-z][a-z0-9_]{0,31}$/;
const CIDR_RE = /^\d{1,3}(\.\d{1,3}){3}\/\d{1,2}$/;
const IPV4_RE = /^\d{1,3}(\.\d{1,3}){3}$/;
const IMAGE_RE = /^[A-Za-z0-9._/-]+:[A-Za-z0-9._-]+$/;

export function parseListInput(raw: string): string[] {
  return raw
    .split(/[\s,]+/)
    .map((s) => s.trim())
    .filter(Boolean);
}

export function validateSiteInput(name: string, cidrs: string[], ignores: string[]): string | null {
  if (!SITE_NAME_RE.test(name)) {
    return 'Site ID must start with a lowercase letter and use only a-z, 0-9, and _ (max 32 chars).';
  }
  if (cidrs.length === 0) {
    return 'Enter at least one IPv4 CIDR (for example 10.20.30.0/24).';
  }
  for (const c of cidrs) {
    if (!CIDR_RE.test(c)) return `${c} is not a valid IPv4 CIDR.`;
  }
  for (const ip of ignores) {
    if (!IPV4_RE.test(ip)) return `${ip} is not a valid IPv4 address for exclusions.`;
  }
  return null;
}

export function validateImageTag(image: string): string | null {
  if (!IMAGE_RE.test(image)) {
    return 'Use <repository>:<tag> format (for example kentik/ktranslate:v2).';
  }
  if (!ALLOWED_IMAGE_PREFIXES.some((prefix) => image.startsWith(prefix))) {
    return `Sidecar allowlist blocks "${image}". Allowed prefixes: ${ALLOWED_IMAGE_PREFIXES.join(', ')}`;
  }
  return null;
}

export type ActionOutcome = { ok: boolean; message: string };

async function runFleetRpc(serviceMethod: string, body: Record<string, unknown>): Promise<ActionOutcome> {
  try {
    const res = await grafana.actions.http({
      datasourceUid: FLEET_DS_UID,
      method: 'POST',
      url: `${FLEET_BASE}/${serviceMethod}`,
      body,
    });
    if (res.status === 'succeeded') {
      grafana.refresh();
      return { ok: true, message: `HTTP ${res.http.status} OK` };
    }
    if (res.status === 'cancelled') {
      return { ok: false, message: 'Action review cancelled.' };
    }
    return { ok: false, message: `${res.code}: ${res.message}` };
  } catch (err) {
    return { ok: false, message: err instanceof Error ? err.message : String(err) };
  }
}

export async function upsertSiteSpec(
  spec: Omit<SiteSpec, 'pipelineId' | 'pipelineName' | 'updatedAt' | 'rawContents'>,
): Promise<ActionOutcome> {
  const contents = serializeSiteContents(spec);
  return runFleetRpc('pipeline.v1.PipelineService/UpsertPipeline', {
    pipeline: {
      name: `ktrans_site_${spec.name}`,
      contents,
      matchers: spec.matchers,
      enabled: spec.enabled,
      config_type: 'CONFIG_TYPE_ALLOY',
    },
  });
}

export async function deletePipelineById(id: string): Promise<ActionOutcome> {
  if (!id) return { ok: false, message: 'Missing pipeline ID.' };
  return runFleetRpc('pipeline.v1.PipelineService/DeletePipeline', { id });
}

export async function upsertEnginePolicy(
  policy: Omit<EnginePolicy, 'pipelineId' | 'pipelineName' | 'updatedAt'>,
): Promise<ActionOutcome> {
  const contents = serializeEngineContents(policy);
  return runFleetRpc('pipeline.v1.PipelineService/UpsertPipeline', {
    pipeline: {
      name: `ktrans_engine_${policy.ring}`,
      contents,
      matchers: policy.matchers,
      enabled: policy.enabled,
      config_type: 'CONFIG_TYPE_ALLOY',
    },
  });
}

export async function deleteCollectorById(id: string): Promise<ActionOutcome> {
  if (!id) return { ok: false, message: 'Missing collector ID.' };
  return runFleetRpc('collector.v1.CollectorService/DeleteCollector', { id });
}

export function collectorMatchesPipeline(collector: CollectorRecord, matchers: string[]): boolean {
  if (matchers.length === 0) return true;
  for (const m of matchers) {
    const eq = m.match(/^([A-Za-z0-9._-]+)\s*(!?=)\s*"([^"]*)"$/);
    if (!eq) continue;
    const [, key, op, val] = eq;
    const actual = key === 'collector.ID' ? collector.id : (collector.attributes[key] ?? '');
    if (op === '=' && actual !== val) return false;
    if (op === '!=' && actual === val) return false;
  }
  return true;
}

export function formatAgo(iso: string): string {
  if (!iso) return 'never';
  const ms = Date.now() - Date.parse(iso);
  if (!Number.isFinite(ms) || ms < 0) return 'just now';
  const sec = Math.round(ms / 1000);
  if (sec < 90) return `${sec}s ago`;
  const min = Math.round(sec / 60);
  if (min < 90) return `${min}m ago`;
  const hr = Math.round(min / 60);
  if (hr < 48) return `${hr}h ago`;
  return `${Math.round(hr / 24)}d ago`;
}

export function buildCollectorCompose(collectorId: string, ring: 'stable' | 'canary', siteHint: string): string {
  const site = siteHint || 'dc1';
  return `# Save as docker-compose.yaml on the polling engine host
# 1) Put FM_TOKEN=<grafana cloud fleet token> in .env.fm (chmod 600 .env.fm)
# 2) Put local SNMP secrets in ./local-secrets/${site}.env (never uploaded to Fleet):
#      SNMP_V2_COMMUNITY="public"
# 3) Run: docker compose up -d

services:
  ktrans-sidecar:
    image: ghcr.io/mesverrum/ktrans-sidecar:0.2.0
    container_name: ${collectorId}
    env_file: .env.fm
    environment:
      FLEET_BASE: "${FLEET_BASE}"
      FLEET_INSTANCE_ID: "${STACK_INSTANCE_ID}"
      COLLECTOR_ID: "${collectorId}"
      COLLECTOR_ATTRIBUTES: '{"role":"ktrans-sidecar","upgrade_ring":"${ring}","site":"${site}"}'
      POLL_SECONDS: "30"
      STATE_DIR: /state
      LOCAL_SECRETS_DIR: /local-secrets
    volumes:
      - ./state:/state
      - ./local-secrets:/local-secrets:ro
    restart: unless-stopped
`;
}
