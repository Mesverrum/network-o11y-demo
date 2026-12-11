import { grafana } from '@grafana/pages';

export const FLEET_BASE = 'https://fleet-management-prod-028.grafana.net';
export const FLEET_DS_UID = 'fleet-api';
export const STACK_INSTANCE_ID = '1544961';

export const ALLOWED_IMAGE_PREFIXES = [
  'kentik/ktranslate:',
  'quay.io/kentik/ktranslate:',
  'ghcr.io/mesverrum/ktranslate:',
  'srl-local/ktranslate:',
  'grafana/alloy:',
  'srl-local/alloy:',
] as const;

export const KTRANSLATE_PRESETS = [
  { label: 'srl-local/ktranslate:oplog-fix (Lab Patched Default)', value: 'srl-local/ktranslate:oplog-fix' },
  { label: 'quay.io/kentik/ktranslate:latest (Upstream)', value: 'quay.io/kentik/ktranslate:latest' },
  { label: 'kentik/ktranslate:v2 (General Release)', value: 'kentik/ktranslate:v2' },
  { label: 'ghcr.io/mesverrum/ktranslate:otel-chf-dev (CHF Fix Canary)', value: 'ghcr.io/mesverrum/ktranslate:otel-chf-dev' },
] as const;

export const RESERVED_TCP_PORTS = [4317, 4318, 12345, 9100] as const;
export const RESERVED_UDP_PORTS = [11620, 1515, 2055, 6344] as const;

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
  site: string;
  cidrs: string[];
  ignores: string[];
  metalistenPort: number;
  trapPort: number;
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

export type ListenerKind = 'netflow' | 'sflow' | 'syslog';

export type ListenerSpec = {
  name: string;
  pipelineId: string;
  pipelineName: string;
  pipelineEnabled: boolean;
  updatedAt: string;
  matchers: string[];
  service: string;
  kind: ListenerKind;
  port: number;
  metaPort: number;
  nfSource: string;
  extraArgs: string[];
  enabled: boolean;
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
  kind: 'site' | 'listener' | 'engine' | 'system';
};

type FrameLike = { fields: Array<{ name: string; values: unknown[]; labels?: Record<string, string> }> };

export function normalizeImage(image: string): string {
  const trimmed = image.trim().replace(/^staged:/, '');
  return trimmed.startsWith('docker.io/') ? trimmed.slice('docker.io/'.length) : trimmed;
}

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

/** Prometheus instant queries return one frame per series; a table-format result is one frame of rows. */
export function seriesCountFromFrames(frames: FrameLike[]): number {
  if (frames.length > 1) return frames.length;
  return frames[0]?.fields[0]?.values.length ?? 0;
}

/** Distinct values of one series label across all frames, sorted. Used to build filter options. */
export function labelValuesFromFrames(frames: FrameLike[], label: string): string[] {
  const seen = new Set<string>();
  for (const frame of frames) {
    for (const field of frame.fields) {
      const value = field.labels?.[label];
      if (value) seen.add(value);
    }
  }
  return [...seen].sort((a, b) => a.localeCompare(b));
}

/** Keeps the frames that carry a series with this label value. An empty value keeps every frame. */
export function filterFramesByLabel<F extends FrameLike>(frames: F[], label: string, value: string): F[] {
  if (!value) return frames;
  return frames.filter((frame) => frame.fields.some((field) => field.labels?.[label] === value));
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

/** Parse a flat-key YAML mapping with optional inline [...] or multiline `- item` lists. */
function parseYamlSectionProps(lines: string[], baseIndent: number): { kv: Record<string, string>; lists: Record<string, string[]> } {
  const kv: Record<string, string> = {};
  const lists: Record<string, string[]> = {};
  let currentListKey: string | null = null;
  for (const raw of lines) {
    if (!raw.trim() || raw.trim().startsWith('#')) continue;
    const indentMatch = raw.match(/^(\s*)/);
    const indent = indentMatch ? indentMatch[1].length : 0;
    const trimmed = raw.trim();

    if (currentListKey && indent >= baseIndent && trimmed.startsWith('- ')) {
      lists[currentListKey] ??= [];
      const val = unquoteYaml(trimmed.slice(2));
      if (val) lists[currentListKey].push(val);
      continue;
    }

    if (indent === baseIndent) {
      currentListKey = null;
      const propMatch = trimmed.match(/^([a-zA-Z0-9_]+):\s*(.*)$/);
      if (propMatch) {
        const key = propMatch[1];
        const val = propMatch[2].trim();
        kv[key] = val;
        if (val === '') {
          currentListKey = key;
        } else if (val.startsWith('[') && val.endsWith(']')) {
          lists[key] = parseYamlArray(val);
        }
      }
    } else if (indent < baseIndent) {
      currentListKey = null;
    }
  }
  return { kv, lists };
}

/** Parse our structured sidecar_state comment block (supports both inline and multiline YAML lists). */
export function parseSitePipeline(p: PipelineSummary): SiteSpec | null {
  const m = p.contents.match(/\/\*\s*sidecar_state\s*\n([\s\S]*?)\*\//);
  if (!m) return null;
  const lines = m[1].split(/\r?\n/);
  let siteName = p.name.startsWith('ktrans_site_') ? p.name.slice('ktrans_site_'.length).replace(/_/g, '-') : '';
  let siteStartIdx = -1;
  let propIndent = 4;

  for (let i = 0; i < lines.length; i++) {
    const raw = lines[i];
    if (!raw.trim() || raw.trim().startsWith('#') || raw.trim() === 'sites:') continue;
    const siteMatch = raw.match(/^(\s+)([a-z]([a-z0-9-]{0,30}[a-z0-9])?):\s*$/);
    if (siteMatch) {
      siteName = siteMatch[2];
      siteStartIdx = i + 1;
      propIndent = siteMatch[1].length + 2;
      break;
    }
  }
  if (!siteName) return null;

  const slice = siteStartIdx >= 0 ? lines.slice(siteStartIdx) : lines;
  const { kv, lists } = parseYamlSectionProps(slice, propIndent);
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
    site: unquoteYaml(kv.site ?? ''),
    cidrs: lists.cidrs ?? parseYamlArray(kv.cidrs ?? '[]'),
    ignores: lists.ignores ?? parseYamlArray(kv.ignores ?? '[]'),
    metalistenPort: num('metalisten_port', 9997),
    trapPort: num('trap_port', 1620),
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

export function parseListenerPipeline(p: PipelineSummary): ListenerSpec | null {
  const m = p.contents.match(/\/\*\s*sidecar_listener\s*\n([\s\S]*?)\*\//);
  if (!m) return null;
  const lines = m[1].split(/\r?\n/);
  const startIdx = lines.findIndex((raw) => /^\s*listener:\s*$/.test(raw));
  const slice = startIdx >= 0 ? lines.slice(startIdx + 1) : lines;
  const firstProp = slice.find((raw) => /^\s+[a-zA-Z0-9_]+:/.test(raw));
  const indent = firstProp ? (firstProp.match(/^(\s+)/)?.[1].length ?? 2) : 2;
  const { kv, lists } = parseYamlSectionProps(slice, indent);
  const name = unquoteYaml(kv.name ?? '');
  if (!name) return null;
  const kindRaw = unquoteYaml(kv.kind ?? 'netflow');
  const kind: ListenerKind = kindRaw === 'sflow' || kindRaw === 'syslog' ? kindRaw : 'netflow';
  const num = (k: string, d: number) => {
    const n = Number(kv[k]);
    return Number.isFinite(n) && n > 0 ? Math.round(n) : d;
  };
  return {
    name,
    pipelineId: p.id,
    pipelineName: p.name,
    pipelineEnabled: p.enabled,
    updatedAt: p.updatedAt,
    matchers: p.matchers,
    service: unquoteYaml(kv.service ?? (kind === 'netflow' ? 'flow' : kind === 'sflow' ? 'flow-sflow' : 'syslog')),
    kind,
    port: num('port', kind === 'netflow' ? 9995 : kind === 'sflow' ? 6343 : 1514),
    metaPort: num('meta_port', kind === 'netflow' ? 9996 : kind === 'sflow' ? 9994 : 9998),
    nfSource: unquoteYaml(kv.nf_source ?? (kind === 'netflow' ? 'netflow9' : kind === 'sflow' ? 'sflow' : '')),
    extraArgs: lists.extra_args ?? parseYamlArray(kv.extra_args ?? '[]'),
    enabled: kv.enabled === undefined ? true : kv.enabled === 'true',
    rawContents: p.contents,
  };
}

export function parseEnginePipeline(p: PipelineSummary): EnginePolicy | null {
  const m = p.contents.match(/\/\*\s*sidecar_engine\s*\n([\s\S]*?)\*\//);
  if (!m) return null;
  // fleet_ctl writes `engine: {ring: default, ...}` (flow mapping); this page writes block style.
  const kv: Record<string, string> = {};
  const propRe = /(?:^|[\s{,])([a-zA-Z0-9_]+):[ \t]*('[^']*'|"[^"]*"|[^,{}\n]*)/g;
  for (const match of m[1].matchAll(propRe)) {
    const val = match[2].trim();
    if (match[1] === 'engine' || val === '') continue;
    kv[match[1]] = val;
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
  listeners: ListenerSpec[];
  engines: EnginePolicy[];
} {
  const all: PipelineSummary[] = rowsFromFrames(frames).map((r) => {
    const name = String(r.name ?? '');
    const contents = String(r.contents ?? '');
    const isSite = name.startsWith('ktrans_site_') || contents.includes('sidecar_state');
    const isListener = name.startsWith('ktrans_listener_') || contents.includes('sidecar_listener');
    const isEngine = name.startsWith('ktrans_engine_') || contents.includes('sidecar_engine');
    return {
      id: String(r.id ?? ''),
      name,
      enabled: Boolean(r.enabled),
      configType: String(r.configType ?? ''),
      updatedAt: String(r.updatedAt ?? ''),
      matchers: safeJson<string[]>(r.matchers, []),
      contents,
      kind: isSite ? 'site' : isListener ? 'listener' : isEngine ? 'engine' : 'system',
    };
  });

  const sites: SiteSpec[] = [];
  const listeners: ListenerSpec[] = [];
  const engines: EnginePolicy[] = [];
  for (const p of all) {
    if (p.kind === 'site') {
      const parsed = parseSitePipeline(p);
      if (parsed) sites.push(parsed);
    } else if (p.kind === 'listener') {
      const parsed = parseListenerPipeline(p);
      if (parsed) listeners.push(parsed);
    } else if (p.kind === 'engine') {
      const parsed = parseEnginePipeline(p);
      if (parsed) engines.push(parsed);
    }
  }
  sites.sort((a, b) => a.name.localeCompare(b.name));
  listeners.sort((a, b) => a.name.localeCompare(b.name));
  engines.sort((a, b) => a.ring.localeCompare(b.ring));
  return { all, sites, listeners, engines };
}

function yamlStr(s: string): string {
  return `"${s.replace(/\\/g, '\\\\').replace(/"/g, '\\"')}"`;
}

function yamlArr(items: string[]): string {
  return `[${items.map(yamlStr).join(', ')}]`;
}

export function serializeSiteContents(spec: Omit<SiteSpec, 'pipelineId' | 'pipelineName' | 'updatedAt' | 'rawContents'>): string {
  const lines = [
    '/* sidecar_state',
    'sites:',
    `  ${spec.name}:`,
    `    description: ${yamlStr(spec.description)}`,
  ];
  if (spec.site.trim()) {
    lines.push(`    site: ${yamlStr(spec.site.trim())}`);
  }
  lines.push(
    `    cidrs: ${yamlArr(spec.cidrs)}`,
    `    ignores: ${yamlArr(spec.ignores)}`,
    `    metalisten_port: ${spec.metalistenPort}`,
    `    trap_port: ${spec.trapPort}`,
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
  );
  return lines.join('\n');
}

export function serializeListenerContents(
  spec: Omit<ListenerSpec, 'pipelineId' | 'pipelineName' | 'pipelineEnabled' | 'updatedAt' | 'rawContents'>,
): string {
  const lines = [
    '/* sidecar_listener',
    'listener:',
    `  name: ${yamlStr(spec.name)}`,
    `  service: ${yamlStr(spec.service)}`,
    `  kind: ${yamlStr(spec.kind)}`,
    `  port: ${spec.port}`,
  ];
  if (spec.kind === 'netflow' || spec.kind === 'sflow') {
    lines.push(`  nf_source: ${yamlStr(spec.nfSource)}`);
  }
  lines.push(
    `  meta_port: ${spec.metaPort}`,
    `  extra_args: ${yamlArr(spec.extraArgs)}`,
    `  enabled: ${spec.enabled}`,
    '*/',
    '',
  );
  return lines.join('\n');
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

const SITE_NAME_RE = /^[a-z]([a-z0-9-]{0,30}[a-z0-9])?$/;
const LISTENER_NAME_RE = /^ktranslate-[a-z0-9]([a-z0-9-]{0,40}[a-z0-9])?$/;
const IPV4_RE = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/;
const IMAGE_RE = /^[A-Za-z0-9._/-]+:[A-Za-z0-9._-]+$/;

function isValidIpv4(ip: string): boolean {
  const m = ip.match(IPV4_RE);
  if (!m) return false;
  return m.slice(1).every((oct) => Number(oct) >= 0 && Number(oct) <= 255);
}

function isValidIpv4OrCidr(target: string): boolean {
  const parts = target.split('/');
  if (parts.length === 1) return isValidIpv4(parts[0]);
  if (parts.length !== 2) return false;
  const prefix = Number(parts[1]);
  return isValidIpv4(parts[0]) && /^\d{1,2}$/.test(parts[1]) && prefix >= 0 && prefix <= 32;
}

function isValidPort(p: number): boolean {
  return Number.isInteger(p) && p >= 1 && p <= 65535;
}

export function parseListInput(raw: string): string[] {
  return raw
    .split(/[\s,]+/)
    .map((s) => s.trim())
    .filter(Boolean);
}

export function validateSiteInput(
  name: string,
  cidrs: string[],
  ignores: string[],
  metalistenPort = 9997,
  trapPort = 1620,
): string | null {
  if (!SITE_NAME_RE.test(name)) {
    return 'Site ID must be a lowercase DNS label (a-z, 0-9, and -, max 32 chars, not starting/ending with -).';
  }
  if (cidrs.length === 0) {
    return 'Enter at least one IPv4 address or CIDR (for example 172.20.20.5 or 10.20.30.0/24).';
  }
  for (const c of cidrs) {
    if (!isValidIpv4OrCidr(c)) return `${c} is not a valid IPv4 address or CIDR.`;
  }
  for (const ip of ignores) {
    if (!isValidIpv4(ip)) return `${ip} is not a valid IPv4 address for exclusions.`;
  }
  if (!isValidPort(metalistenPort)) return `metalisten_port ${metalistenPort} must be 1–65535.`;
  if (!isValidPort(trapPort)) return `trap_port ${trapPort} must be 1–65535.`;
  return null;
}

export function validateListenerInput(
  spec: Omit<ListenerSpec, 'pipelineId' | 'pipelineName' | 'pipelineEnabled' | 'updatedAt' | 'rawContents'>,
): string | null {
  if (!LISTENER_NAME_RE.test(spec.name)) {
    return `Listener name "${spec.name}" must start with ktranslate- and use lowercase letters, digits, hyphens.`;
  }
  if (!isValidPort(spec.port)) return `Listen UDP port ${spec.port} must be 1–65535.`;
  if (!isValidPort(spec.metaPort)) return `Meta TCP port ${spec.metaPort} must be 1–65535.`;
  if ((spec.kind === 'netflow' || spec.kind === 'sflow') && !spec.nfSource.trim()) {
    return `nf_source is required for ${spec.kind}.`;
  }
  return null;
}

export type PortClaim = {
  proto: 'tcp' | 'udp';
  port: number;
  owner: string;
  reserved?: boolean;
};

export function computePortRegistry(
  sites: Array<Pick<SiteSpec, 'name' | 'enabled' | 'metalistenPort' | 'trapPort'>>,
  listeners: Array<Pick<ListenerSpec, 'name' | 'enabled' | 'pipelineEnabled' | 'port' | 'metaPort' | 'kind'>>,
): { claims: PortClaim[]; conflicts: string[] } {
  const claims: PortClaim[] = [];
  const owners = new Map<string, string>();
  const conflicts: string[] = [];

  const claim = (proto: 'tcp' | 'udp', port: number, owner: string) => {
    const reservedSet: readonly number[] = proto === 'tcp' ? RESERVED_TCP_PORTS : RESERVED_UDP_PORTS;
    if (reservedSet.includes(port)) {
      conflicts.push(`${owner} ${proto}/${port} is reserved for a static lab service`);
      claims.push({ proto, port, owner, reserved: true });
      return;
    }
    const key = `${proto}/${port}`;
    const prev = owners.get(key);
    if (prev) {
      conflicts.push(`${key} claimed by both ${prev} and ${owner}`);
    } else {
      owners.set(key, owner);
    }
    claims.push({ proto, port, owner });
  };

  for (const s of sites) {
    if (!s.enabled) continue;
    claim('tcp', s.metalistenPort, `site ${s.name} metalisten`);
    claim('udp', s.trapPort, `site ${s.name} trap`);
  }
  for (const l of listeners) {
    if (!l.pipelineEnabled || !l.enabled) continue;
    claim('tcp', l.metaPort, `listener ${l.name} metalisten`);
    claim('udp', l.port, `listener ${l.name} ${l.kind}`);
  }
  claims.sort((a, b) => a.proto.localeCompare(b.proto) || a.port - b.port);
  return { claims, conflicts };
}

export function validateImageTag(image: string): string | null {
  const norm = normalizeImage(image);
  if (!IMAGE_RE.test(norm)) {
    return 'Use <repository>:<tag> format (for example srl-local/ktranslate:oplog-fix).';
  }
  if (!ALLOWED_IMAGE_PREFIXES.some((prefix) => norm.startsWith(prefix))) {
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
      name: `ktrans_site_${spec.name.replace(/-/g, '_')}`,
      contents,
      matchers: spec.matchers,
      enabled: spec.enabled,
      config_type: 'CONFIG_TYPE_ALLOY',
    },
  });
}

export async function upsertListenerSpec(
  spec: Omit<ListenerSpec, 'pipelineId' | 'pipelineName' | 'pipelineEnabled' | 'updatedAt' | 'rawContents'>,
): Promise<ActionOutcome> {
  const suffix = spec.name.replace(/^ktranslate-/, '').replace(/-/g, '_');
  const contents = serializeListenerContents(spec);
  return runFleetRpc('pipeline.v1.PipelineService/UpsertPipeline', {
    pipeline: {
      name: `ktrans_listener_${suffix}`,
      contents,
      matchers: spec.matchers,
      enabled: true, // keep enabled in Fleet so disabled listeners still reach the sidecar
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
    image: ghcr.io/mesverrum/ktrans-sidecar:0.3.0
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
