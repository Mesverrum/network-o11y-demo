#!/usr/bin/env python3
"""ktrans-sidecar v0.3.0: Fleet Management reconciler for KtransToGrafana.

Reads desired state from Fleet pipelines and renders the lab's own files. It never
talks to ktranslate directly.

Desired state (all comment-only River blocks, one or more per pipeline):
- /* sidecar_state ... */    sites: SNMP groups (cidrs, ports, poll/discovery knobs)
- /* sidecar_listener ... */ non-SNMP ktranslate listeners (netflow, sflow, syslog)
- /* sidecar_engine ... */   image versions, maintenance freeze, reload nonce

Rendered output (lab contract, consumed by local/scripts/*):
- GROUPS_DIR/<site>.env       -> local/groups/<site>.env (generate-groups.sh input)
- LISTENERS_JSON              -> local/listeners.json (generate-k8s-telemetry.py input)

Safety rules:
- Fail closed on ports: if the port registry (site metalisten/trap + listener
  metalisten/listen, plus reserved lab ports) has any conflict, nothing is written
  and nothing is applied until Fleet fixes it.
- A site that is invalid keeps its last rendered file. Files are only pruned for
  sites that are gone from Fleet.
- Apply runs only when every site rendered, no port conflict, and not in
  maintenance. The first cycle after a restart compares against the live files
  instead of re-applying everything.
- Credentials never come from Fleet. SNMP secrets are read from
  LOCAL_SECRETS_DIR/<site>.env and merged into the rendered group file.
"""

import base64
import datetime as dt
import hashlib
import ipaddress
import json
import os
import re
import shlex
import subprocess
import time
import urllib.error
import urllib.request

import yaml

SIDECAR_VERSION = "0.3.0"
FLEET_BASE = os.environ["FLEET_BASE"].rstrip("/")
INSTANCE_ID = os.environ["FLEET_INSTANCE_ID"]
TOKEN = os.environ["FM_TOKEN"]
COLLECTOR_ID = os.environ.get("COLLECTOR_ID", "ktrans-sidecar")
COLLECTOR_NAME = os.environ.get("COLLECTOR_NAME", COLLECTOR_ID)
BASE_ATTRS = json.loads(os.environ.get("COLLECTOR_ATTRIBUTES", "{}"))
POLL_SECONDS = int(os.environ.get("POLL_SECONDS", "30"))
STATE_DIR = os.environ.get("STATE_DIR", "/state")
SECRETS_DIR = os.environ.get("LOCAL_SECRETS_DIR", "/local-secrets")
# Where the lab reads its files. On the colocated host point these at the repo
# (local/groups, local/listeners.json). Default keeps everything under STATE_DIR.
GROUPS_DIR = os.environ.get("GROUPS_DIR") or os.path.join(STATE_DIR, "groups")
LISTENERS_JSON = os.environ.get("LISTENERS_JSON") or os.path.join(STATE_DIR, "listeners.json")
# Read-only comparison targets for the render-only diff (empty = skip drift check).
LIVE_GROUPS_DIR = os.environ.get("LIVE_GROUPS_DIR", "")
LIVE_LISTENERS_JSON = os.environ.get("LIVE_LISTENERS_JSON", "")
# render = write files, never apply. k3s = run K3S_APPLY_SCRIPT. compose = legacy APPLY_COMMAND.
APPLY_BACKEND = os.environ.get("APPLY_BACKEND", "render")
K3S_APPLY_SCRIPT = os.environ.get("K3S_APPLY_SCRIPT", "")
APPLY_COMMAND = os.environ.get("APPLY_COMMAND", "")
UPGRADE_COMMAND = os.environ.get("UPGRADE_COMMAND", "")
RELOAD_COMMAND = os.environ.get("RELOAD_COMMAND", "")
ACTIVE_KTRANSLATE_IMAGE = os.environ.get("ACTIVE_KTRANSLATE_IMAGE", "kentik/ktranslate:v2")
ACTIVE_ALLOY_IMAGE = os.environ.get("ACTIVE_ALLOY_IMAGE", "grafana/alloy:v1.22.1")

ALLOWED_IMAGE_PREFIXES = tuple(
    p.strip()
    for p in os.environ.get(
        "ALLOWED_IMAGE_PREFIXES",
        "kentik/ktranslate:,quay.io/kentik/ktranslate:,ghcr.io/mesverrum/ktranslate:,srl-local/ktranslate:,grafana/alloy:,srl-local/alloy:",
    ).split(",")
    if p.strip()
)

COLLECTOR_SVC = "collector.v1.CollectorService"
MARK = "# managed-by: ktrans-sidecar"
# Keys the sidecar always derives from Fleet. Everything else falls back to the local env.
FLEET_OWNED = {"GROUP", "DISCOVERY_SOURCE", "TARGETS", "POLL_INTERVAL_SEC", "DISCOVERY_THREADS"}
DEFAULTS = {
    "SNMP_VERSION": "v2c",
    "DISCOVERY_THREADS": "8",
    "POLL_INTERVAL_SEC": "60",
    "TRAP_COMMUNITY": "public",
}
STATE_RE = re.compile(r"/\*\s*sidecar_state\s*\n(.*?)\*/", re.S)
ENGINE_RE = re.compile(r"/\*\s*sidecar_engine\s*\n(.*?)\*/", re.S)
LISTENER_RE = re.compile(r"/\*\s*sidecar_listener\s*\n(.*?)\*/", re.S)
# Site names become k8s deployment names (ktranslate-snmp-<site>), so use DNS-label rules.
NAME_RE = re.compile(r"^[a-z]([a-z0-9-]{0,30}[a-z0-9])?$")
LISTENER_NAME_RE = re.compile(r"^ktranslate-[a-z0-9]([a-z0-9-]{0,40}[a-z0-9])?$")
IMAGE_TAG_RE = re.compile(r"^[A-Za-z0-9._/-]+:[A-Za-z0-9._-]+$")
LISTENER_KINDS = {"netflow", "sflow", "syslog"}
FLOW_KINDS = {"netflow", "sflow"}
SERVICE_BY_KIND = {"netflow": "flow", "sflow": "flow-sflow", "syslog": "syslog"}
# Mirrors local/scripts/generate-k8s-telemetry.py RESERVED_TCP / RESERVED_UDP.
RESERVED_TCP = {4317, 4318, 12345, 9100}
RESERVED_UDP = {11620, 1515, 2055, 6344}


def log(event, **fields):
    stamp = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    print(json.dumps({"ts": stamp, "event": event, **fields}, default=str), flush=True)


def scrub(text):
    return text.replace(TOKEN, "<redacted>") if TOKEN else text


def normalize_image(image):
    img = str(image or "").strip()
    if img.startswith("docker.io/"):
        return img[len("docker.io/"):]
    return img


def fleet(method, body):
    auth = base64.b64encode(f"{INSTANCE_ID}:{TOKEN}".encode()).decode()
    req = urllib.request.Request(
        f"{FLEET_BASE}/{COLLECTOR_SVC}/{method}",
        data=json.dumps(body).encode(),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Connect-Protocol-Version": "1",
            "Authorization": "Basic " + auth,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as e:
        detail = scrub(e.read().decode("utf-8", "replace"))[:300]
        raise RuntimeError(f"{method} HTTP {e.code}: {detail}") from None


def register(attrs):
    fleet("RegisterCollector", {"id": COLLECTOR_ID, "name": COLLECTOR_NAME, "localAttributes": attrs})


def get_config(last_hash, attrs):
    body = {"id": COLLECTOR_ID, "localAttributes": attrs}
    if last_hash:
        body["hash"] = last_hash
    return fleet("GetConfig", body)


def parse_blocks(pattern, content, label):
    out = []
    for block in pattern.findall(content):
        doc = yaml.safe_load(block) or {}
        if not isinstance(doc, dict):
            raise ValueError(f"{label} block must be a YAML mapping")
        out.append(doc)
    return out


def extract_desired(content):
    """Return (block_count, {site: spec}, engine_policy_dict)."""
    docs = parse_blocks(STATE_RE, content, "sidecar_state")
    sites = {}
    for doc in docs:
        for name, spec in (doc.get("sites") or {}).items():
            name = str(name)
            if name in sites:
                raise ValueError(f"site {name!r} declared in more than one sidecar_state block")
            sites[name] = spec or {}

    chosen_engine = {}
    for doc in parse_blocks(ENGINE_RE, content, "sidecar_engine"):
        eng = doc.get("engine")
        if not isinstance(eng, dict):
            continue
        # Canary ring policy overrides default when both match a canary collector
        if eng.get("ring") == "canary" or not chosen_engine:
            chosen_engine = eng

    return len(docs), sites, chosen_engine


def extract_listeners(content):
    """Return the list of listener dicts, one per sidecar_listener block."""
    items = []
    names = set()
    for doc in parse_blocks(LISTENER_RE, content, "sidecar_listener"):
        item = doc.get("listener")
        if not isinstance(item, dict):
            raise ValueError("sidecar_listener block must contain a 'listener' mapping")
        name = str(item.get("name", ""))
        if name in names:
            raise ValueError(f"listener {name!r} declared in more than one pipeline")
        names.add(name)
        items.append(item)
    return items


def port_ok(value):
    if isinstance(value, bool):
        return False
    try:
        return 1 <= int(value) <= 65535
    except (TypeError, ValueError):
        return False


def validate_site(name, spec):
    errors = []
    if not NAME_RE.match(name):
        errors.append("site name must be lowercase letters, digits and hyphens (DNS label, max 32)")
    cidrs = spec.get("cidrs") or []
    if not isinstance(cidrs, list) or not cidrs:
        errors.append("cidrs must be a non-empty list")
    else:
        for c in cidrs:
            try:
                ipaddress.ip_network(str(c), strict=False)
            except ValueError:
                errors.append(f"bad cidr {c!r}")
    for ip in spec.get("ignores") or []:
        try:
            ipaddress.ip_address(str(ip))
        except ValueError:
            errors.append(f"bad ignore ip {ip!r}")
    if not isinstance(spec.get("revision"), int):
        errors.append("revision must be an integer")
    for key in ("metalisten_port", "trap_port"):
        if spec.get(key) is not None and not port_ok(spec.get(key)):
            errors.append(f"{key} must be a port number 1-65535")
    return errors


def validate_listener(item):
    errors = []
    name = str(item.get("name", ""))
    if not LISTENER_NAME_RE.match(name):
        errors.append(f"listener name {name!r} must match ktranslate-<name>")
    kind = str(item.get("kind", ""))
    if kind not in LISTENER_KINDS:
        errors.append(f"kind {kind!r} not in {sorted(LISTENER_KINDS)}")
    for key in ("port", "meta_port"):
        if not port_ok(item.get(key)):
            errors.append(f"{key} must be a port number 1-65535")
    if kind in FLOW_KINDS and not item.get("nf_source"):
        errors.append(f"nf_source required for {kind}")
    extra = item.get("extra_args", [])
    if not isinstance(extra, list) or not all(isinstance(a, str) for a in extra):
        errors.append("extra_args must be a list of strings")
    if not isinstance(item.get("enabled", True), bool):
        errors.append("enabled must be true or false")
    return errors


def listener_json(item):
    kind = str(item["kind"])
    out = {
        "name": str(item["name"]),
        "service": str(item.get("service") or SERVICE_BY_KIND[kind]),
        "kind": kind,
        "port": int(item["port"]),
        "meta_port": int(item["meta_port"]),
        "extra_args": list(item.get("extra_args") or []),
        "enabled": True,
    }
    if kind in FLOW_KINDS:
        out["nf_source"] = str(item["nf_source"])
    return out


def port_conflicts(site_ports, listeners):
    """site_ports: {site: (metalisten, trap)}; listeners: enabled, validated listener dicts."""
    owners = {}
    conflicts = []

    def claim(proto, port, owner):
        reserved = RESERVED_TCP if proto == "tcp" else RESERVED_UDP
        if port in reserved:
            conflicts.append(f"{owner} {proto}/{port} is reserved for a static lab service")
            return
        prev = owners.get((proto, port))
        if prev:
            conflicts.append(f"{proto}/{port} claimed by both {prev} and {owner}")
        else:
            owners[(proto, port)] = owner

    for site, (metal, trap) in sorted(site_ports.items()):
        claim("tcp", metal, f"site {site} metalisten")
        claim("udp", trap, f"site {site} trap")
    for item in listeners:
        claim("tcp", item["meta_port"], f"listener {item['name']} metalisten")
        claim("udp", item["port"], f"listener {item['name']} listen")
    return conflicts


def load_env(path):
    out = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            out[key.strip()] = value.strip().strip('"').strip("'")
    return out


def resolve_site(name, spec, local):
    """Merge Fleet spec over local defaults and secrets. Returns (values, errors)."""
    values = dict(DEFAULTS)
    values.update({k: v for k, v in local.items() if k not in FLEET_OWNED})
    values["GROUP"] = name
    values["DISCOVERY_SOURCE"] = "cidr"
    values["TARGETS"] = ",".join(str(c) for c in spec["cidrs"])
    if spec.get("poll_interval_sec"):
        values["POLL_INTERVAL_SEC"] = str(int(spec["poll_interval_sec"]))
    if spec.get("discovery_threads"):
        values["DISCOVERY_THREADS"] = str(int(spec["discovery_threads"]))
    if spec.get("metalisten_port") is not None:
        values["METALISTEN_PORT"] = str(int(spec["metalisten_port"]))
    if spec.get("trap_port") is not None:
        values["TRAP_PORT"] = str(int(spec["trap_port"]))
    if spec.get("site"):
        values["SITE"] = str(spec["site"])
    if spec.get("aws_secret_name"):
        values["SNMP_V3_SECRET"] = str(spec["aws_secret_name"])
    if spec.get("ignores"):
        values["IGNORE_IPS"] = ",".join(str(ip) for ip in spec["ignores"])
    errors = []
    for key, spec_key in (("METALISTEN_PORT", "metalisten_port"), ("TRAP_PORT", "trap_port")):
        if not port_ok(values.get(key)):
            errors.append(f"{key} missing (set {spec_key} in Fleet or in the local env)")
    return values, errors


# Group files are read by the lab's generator with plain `split("=")` readers and by
# shell `source`, and the hand-written originals are bare KEY=value. Render the same
# way. Quoting would make the generator see '"9999"' and fail int(). Values that a
# bare line cannot carry safely are refused instead of quoted (see unsafe_values).
SAFE_BARE_VALUE_RE = re.compile(r"^[A-Za-z0-9_.,:/@%+=\[\]!^~-]*$")


def unsafe_values(values):
    """Keys whose values cannot be written as bare KEY=value. Returns key names only."""
    return sorted(k for k, v in values.items() if not SAFE_BARE_VALUE_RE.fullmatch(str(v)))


def render_group(values):
    lines = [MARK, "# Fleet owns targets & schedule. SNMP secrets come from local-secrets or AWS Secrets Manager ARN."]
    lead = ("GROUP", "DISCOVERY_SOURCE", "TARGETS")
    for key in sorted(values, key=lambda k: (k not in lead, k)):
        lines.append(f"{key}={values[key]}")
    return "\n".join(lines) + "\n"


def has_credentials(local, spec):
    return bool(local.get("SNMP_V2_COMMUNITY") or local.get("SNMP_V3_USER") or spec.get("aws_secret_name"))


def validate_image(image):
    img = normalize_image(image)
    if not img:
        return None
    if not IMAGE_TAG_RE.match(img):
        return f"invalid image syntax {image!r}"
    if not any(img.startswith(prefix) for prefix in ALLOWED_IMAGE_PREFIXES):
        return f"image {image!r} not in ALLOWED_IMAGE_PREFIXES"
    return None


def write_atomic(path, text, mode=0o644):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    fd = os.open(tmp, flags, mode)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
    except Exception:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    if os.name != "nt":
        os.chmod(tmp, mode)
    os.replace(tmp, path)


def write_if_changed(path, text, mode=0o644):
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                if f.read() == text:
                    if os.name != "nt" and (os.stat(path).st_mode & 0o777) != mode:
                        os.chmod(path, mode)
                    return False
        except OSError:
            pass
    write_atomic(path, text, mode=mode)
    return True


def prune(groups_dir, declared):
    """Remove files this sidecar wrote for sites that are no longer declared in Fleet."""
    if not os.path.isdir(groups_dir):
        return []
    removed = []
    for fn in os.listdir(groups_dir):
        if not fn.endswith(".env"):
            continue
        site = fn[:-4]
        if site in declared:
            continue
        path = os.path.join(groups_dir, fn)
        with open(path, encoding="utf-8") as f:
            if MARK not in f.read(200):
                continue
        os.remove(path)
        removed.append(site)
    return removed


def reconcile_sites(sites):
    """Return (results, rendered_text) for declared sites. Nothing is written here."""
    results, rendered = {}, {}
    for name, spec in sorted(sites.items()):
        errors = validate_site(name, spec)
        if errors:
            results[name] = {"status": "invalid", "errors": errors}
            continue
        secrets_path = os.path.join(SECRETS_DIR, f"{name}.env")
        local = load_env(secrets_path) if os.path.exists(secrets_path) else {}
        if not has_credentials(local, spec):
            results[name] = {"status": "missing_credentials", "expected": secrets_path}
            continue
        values, errors = resolve_site(name, spec, local)
        if errors:
            results[name] = {"status": "invalid", "errors": errors}
            continue
        bad = unsafe_values(values)
        if bad:
            results[name] = {
                "status": "invalid",
                "errors": [f"{k} has characters a bare group line cannot carry (value not shown)" for k in bad],
            }
            continue
        rendered[name] = render_group(values)
        results[name] = {
            "status": "rendered",
            "revision": spec["revision"],
            "rescan_nonce": int(spec.get("rescan_nonce", 1)),
            "cidrs": spec["cidrs"],
            "metalisten_port": int(values["METALISTEN_PORT"]),
            "trap_port": int(values["TRAP_PORT"]),
        }
    return results, rendered


def reconcile_listeners(items):
    """Return (results, enabled_listener_json_list)."""
    results, enabled = {}, []
    for item in items:
        name = str(item.get("name", ""))
        errors = validate_listener(item)
        if errors:
            results[name] = {"status": "invalid", "errors": errors}
            continue
        if not item.get("enabled", True):
            results[name] = {"status": "disabled"}
            continue
        enabled.append(listener_json(item))
        results[name] = {"status": "valid", "port": int(item["port"]), "meta_port": int(item["meta_port"])}
    return results, enabled


def listeners_document(enabled):
    return json.dumps({"listeners": enabled}, indent=2) + "\n"


def parse_group_text(text):
    out = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def _devices_empty_for_live_group(site):
    """When LIVE_GROUPS_DIR points to a real lab local/groups, check if state/devices-<site>.yaml has devices."""
    if not LIVE_GROUPS_DIR or os.path.basename(os.path.normpath(LIVE_GROUPS_DIR)) != "groups":
        return False
    state_dir = os.path.join(os.path.dirname(os.path.normpath(LIVE_GROUPS_DIR)), "state")
    if not os.path.isdir(state_dir):
        return True
    dev_path = os.path.join(state_dir, f"devices-{site}.yaml")
    if not os.path.exists(dev_path):
        return True
    try:
        with open(dev_path, encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        if isinstance(data, dict) and not data:
            return True
    except Exception:
        return True
    return False


def group_drift(site, text):
    """Keys that differ between the rendered group and the live file (values never logged)."""
    live_path = os.path.join(LIVE_GROUPS_DIR, f"{site}.env")
    if not LIVE_GROUPS_DIR:
        return None
    if not os.path.exists(live_path):
        return {"live_missing": True}
    with open(live_path, encoding="utf-8") as f:
        raw = f.read()
    live = parse_group_text(raw)
    want = parse_group_text(text)
    keys = sorted(k for k in set(live) | set(want) if live.get(k) != want.get(k))
    out = {}
    if keys:
        out["changed_keys"] = keys
    if MARK not in raw:
        out["unmanaged"] = True
    if _devices_empty_for_live_group(site):
        out["devices_empty"] = True
    return out


def listeners_drift(enabled):
    if not LIVE_LISTENERS_JSON:
        return None
    if not os.path.exists(LIVE_LISTENERS_JSON):
        return {"live_missing": True}
    with open(LIVE_LISTENERS_JSON, encoding="utf-8") as f:
        data = json.load(f)
    live = data.get("listeners") if isinstance(data, dict) else data
    live_norm = sorted((json.dumps(x, sort_keys=True) for x in live or []))
    want_norm = sorted((json.dumps(x, sort_keys=True) for x in enabled))
    return {} if live_norm == want_norm else {"changed": True}


def load_applied():
    path = os.path.join(STATE_DIR, "applied.json")
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save_applied(state):
    write_atomic(
        os.path.join(STATE_DIR, "applied.json"),
        json.dumps(state, indent=2, sort_keys=True) + "\n",
        mode=0o600,
    )


def digest_text(text):
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def digest_of(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()[:16]


def reconcile_engine(engine, active_ktrans_image, active_alloy_image):
    active_k = normalize_image(active_ktrans_image)
    active_a = normalize_image(active_alloy_image)
    if not engine:
        return {
            "policy_status": "default",
            "desired_ktranslate_image": active_k,
            "active_ktranslate_image": active_k,
            "desired_alloy_image": active_a,
            "active_alloy_image": active_a,
            "maintenance_mode": False,
            "reload_nonce": 0,
        }
    want_k = normalize_image(engine.get("ktranslate_image") or active_k)
    want_a = normalize_image(engine.get("alloy_image") or active_a)
    maint = bool(engine.get("maintenance_mode", False))
    reload_nonce = int(engine.get("reload_nonce") or 0)

    err_k = validate_image(want_k)
    err_a = validate_image(want_a)
    if err_k or err_a:
        return {
            "policy_status": "blocked_by_allowlist",
            "error": err_k or err_a,
            "desired_ktranslate_image": want_k,
            "active_ktranslate_image": active_k,
            "desired_alloy_image": want_a,
            "active_alloy_image": active_a,
            "maintenance_mode": maint,
            "reload_nonce": reload_nonce,
        }

    env_text = (
        f"{MARK}\n"
        f'KTRANSLATE_IMAGE="{want_k}"\n'
        f'ALLOY_IMAGE="{want_a}"\n'
        f'MAINTENANCE_MODE="{"1" if maint else "0"}"\n'
    )
    write_if_changed(os.path.join(STATE_DIR, "engine.env"), env_text, mode=0o600)

    if maint:
        return {
            "policy_status": "paused_maintenance",
            "desired_ktranslate_image": want_k,
            "active_ktranslate_image": active_k,
            "desired_alloy_image": want_a,
            "active_alloy_image": active_a,
            "maintenance_mode": True,
            "reload_nonce": reload_nonce,
        }

    new_active_k = active_k
    new_active_a = active_a
    if want_k != active_k or want_a != active_a:
        if UPGRADE_COMMAND:
            proc = run_shell(UPGRADE_COMMAND, {"KTRANSLATE_IMAGE": want_k, "ALLOY_IMAGE": want_a})
            log("upgrade", want_ktranslate=want_k, want_alloy=want_a, **proc)
            if proc["ok"]:
                new_active_k, new_active_a = want_k, want_a
            else:
                return {
                    "policy_status": "upgrade_failed",
                    "desired_ktranslate_image": want_k,
                    "active_ktranslate_image": active_k,
                    "desired_alloy_image": want_a,
                    "active_alloy_image": active_a,
                    "maintenance_mode": False,
                    "reload_nonce": reload_nonce,
                }
        else:
            # Staged in engine.env; the k3s apply path reads KTRANSLATE_IMAGE from local/.env.
            new_active_k, new_active_a = f"staged:{want_k}", f"staged:{want_a}"

    return {
        "policy_status": "ok",
        "desired_ktranslate_image": want_k,
        "active_ktranslate_image": new_active_k,
        "desired_alloy_image": want_a,
        "active_alloy_image": new_active_a,
        "maintenance_mode": False,
        "reload_nonce": reload_nonce,
    }


def run_shell(cmd, extra_env=None):
    env = {**os.environ, **(extra_env or {})}
    proc = subprocess.run(["sh", "-c", cmd], capture_output=True, text=True, timeout=1800, env=env)
    tail = (proc.stdout + proc.stderr)[-800:]
    return {"ok": proc.returncode == 0, "exit": proc.returncode, "tail": tail}


def apply_command():
    if APPLY_BACKEND == "k3s":
        # Run through bash: the checkout may not carry the executable bit.
        return "bash " + shlex.quote(K3S_APPLY_SCRIPT)
    if APPLY_BACKEND == "compose":
        return APPLY_COMMAND
    return ""


def compact_sites_status(results, applied_live=False):
    if not results:
        return "none"
    verb = "applied" if applied_live else "rendered"
    parts = []
    for name, info in sorted(results.items()):
        st = info["status"]
        if st == "rendered":
            parts.append(f"{name}:{verb}@r{info['revision']}")
        else:
            parts.append(f"{name}:{st}")
    return ",".join(parts)[:240]


def write_status(status):
    write_atomic(os.path.join(STATE_DIR, "status.json"), json.dumps(status, indent=2, default=str) + "\n")


def reconcile_cycle(sites, listener_items, engine, active, prev):
    """One pass: render, check ports, decide whether to apply. Returns (status, applied_state_or_None)."""
    eng_state = reconcile_engine(engine, active["ktrans"], active["alloy"])
    active["ktrans"] = eng_state["active_ktranslate_image"]
    active["alloy"] = eng_state["active_alloy_image"]

    results, rendered = reconcile_sites(sites)
    lis_results, enabled = reconcile_listeners(listener_items)
    listeners_invalid = any(v["status"] == "invalid" for v in lis_results.values())

    site_ports = {n: (results[n]["metalisten_port"], results[n]["trap_port"]) for n in rendered}
    conflicts = port_conflicts(site_ports, enabled)
    blocked = bool(conflicts)
    if blocked:
        log("port_conflict", conflicts=conflicts)

    # Compare against the live target files BEFORE overwriting GROUPS_DIR / LISTENERS_JSON
    # (on the colocated host, LIVE_GROUPS_DIR == GROUPS_DIR and LIVE_LISTENERS_JSON == LISTENERS_JSON).
    drift = {}
    for name, text in rendered.items():
        d = group_drift(name, text)
        if d is not None:
            drift[name] = d
    lis_drift = listeners_drift(enabled) if listener_items else None

    removed_on_disk = []
    listeners_written = False
    if not blocked:
        removed_on_disk = prune(GROUPS_DIR, declared=set(sites))
        for name, text in rendered.items():
            write_if_changed(os.path.join(GROUPS_DIR, f"{name}.env"), text, mode=0o600)
        if removed_on_disk:
            log("pruned_sites", pruned=removed_on_disk)
        if listener_items and not listeners_invalid:
            listeners_written = write_if_changed(LISTENERS_JSON, listeners_document(enabled), mode=0o644)

    site_digests = {n: digest_text(t) for n, t in rendered.items()}
    rescan = {n: results[n]["rescan_nonce"] for n in rendered}
    listeners_digest = digest_of(enabled) if listener_items else None

    all_sites_ok = all(v["status"] == "rendered" for v in results.values())
    if prev is None:
        # No baseline: judge by the live files. No live dir means assume in sync (no storm on restart).
        changed = [n for n in rendered if drift.get(n) not in (None, {})]
        rescan_changed = []
        listeners_changed = bool(lis_drift)
        removed = list(removed_on_disk)
    else:
        changed = [n for n in rendered if site_digests[n] != prev.get("sites", {}).get(n)]
        rescan_changed = [n for n in rendered if rescan[n] != prev.get("rescan", {}).get(n)]
        listeners_changed = listeners_digest != prev.get("listeners")
        removed = [n for n in prev.get("sites", {}) if n not in sites]
    needs_apply = bool(changed or rescan_changed or listeners_changed or removed)
    desired = digest_of({"sites": site_digests, "rescan": rescan, "listeners": listeners_digest})

    status = {
        "status": "degraded",
        "sidecar_version": SIDECAR_VERSION,
        "backend": APPLY_BACKEND,
        "desired_digest": desired,
        "engine": eng_state,
        "sites": results,
        "listeners": lis_results,
        "port_conflicts": conflicts,
        "drift": drift,
        "listeners_drift": lis_drift,
        "listeners_written": listeners_written,
        "removed_sites": removed,
    }
    cmd = apply_command()
    apply_ok = None  # None = no apply attempted this cycle
    if blocked:
        status["hold"] = "port_conflict"
    elif eng_state["maintenance_mode"]:
        status["hold"] = "maintenance"
    elif not all_sites_ok or listeners_invalid:
        status["hold"] = "invalid_or_missing_state"
    elif APPLY_BACKEND == "render":
        status["hold"] = "render_only"
    elif not needs_apply:
        apply_ok = True  # already in sync with the baseline
    elif not cmd:
        status["hold"] = "no_apply_command"
    elif desired == active.get("failed"):
        status["hold"] = "apply_failed_awaiting_change"
    else:
        proc = run_shell(cmd, {
            "SIDECAR_HASH": desired,
            "GROUPS_DIR": GROUPS_DIR,
            "LISTENERS_JSON": LISTENERS_JSON,
            "CHANGED_GROUPS": ",".join(changed),
            "RESCAN_GROUPS": ",".join(rescan_changed),
            "REMOVED_GROUPS": ",".join(removed),
            "LISTENER_CHANGED": "1" if listeners_changed else "0",
        })
        log("apply", digest=desired, changed=changed, rescan=rescan_changed, removed=removed,
            listeners_changed=listeners_changed, **proc)
        apply_ok = proc["ok"]
        active["failed"] = None if apply_ok else desired
        if not apply_ok:
            status["hold"] = "apply_failed"

    if blocked:
        overall = "blocked"
    elif eng_state["maintenance_mode"]:
        overall = "paused"
    elif (apply_ok is False or not all_sites_ok or listeners_invalid
          or eng_state["policy_status"] not in ("ok", "default")):
        overall = "degraded"
    elif APPLY_BACKEND == "render":
        overall = "rendered"
    elif apply_ok is None and needs_apply:
        overall = "degraded"  # wants an apply it cannot make (see hold)
    else:
        overall = "ok"
    status["status"] = overall

    # Baseline only moves when Fleet state is actually live (or confirmed in sync).
    # Render-only never records a baseline: nothing was applied.
    new_applied = None
    if APPLY_BACKEND != "render" and apply_ok is True and not blocked and all_sites_ok and not listeners_invalid:
        new_applied = {
            "sites": site_digests,
            "rescan": rescan,
            "listeners": listeners_digest,
            "last_reload_nonce": int((prev or {}).get("last_reload_nonce", 0)),
        }
    return status, new_applied


def main():
    if APPLY_BACKEND not in ("render", "k3s", "compose"):
        raise SystemExit(f"APPLY_BACKEND must be render, k3s or compose (got {APPLY_BACKEND!r})")
    if APPLY_BACKEND == "k3s" and not (K3S_APPLY_SCRIPT and os.path.isfile(K3S_APPLY_SCRIPT)):
        raise SystemExit("APPLY_BACKEND=k3s needs K3S_APPLY_SCRIPT pointing at apply-k3s.sh")
    if APPLY_BACKEND == "render" and APPLY_COMMAND:
        log("warning", note="APPLY_COMMAND set but APPLY_BACKEND=render; nothing will be applied")
    if BASE_ATTRS.get("role") != "ktrans-sidecar":
        raise SystemExit(
            'COLLECTOR_ATTRIBUTES must include "role":"ktrans-sidecar"; without it Fleet keeps an '
            "unmatched collector record that no pipeline targets"
        )

    current_attrs = dict(BASE_ATTRS)
    current_attrs["sidecar_version"] = SIDECAR_VERSION
    current_attrs.setdefault("upgrade_ring", "stable")
    log("start", collector=COLLECTOR_ID, version=SIDECAR_VERSION, backend=APPLY_BACKEND, poll_seconds=POLL_SECONDS)
    register(current_attrs)

    fleet_hash = None
    sites, listener_items, engine = {}, [], {}
    has_seen_config = False
    active = {
        "ktrans": normalize_image(ACTIVE_KTRANSLATE_IMAGE),
        "alloy": normalize_image(ACTIVE_ALLOY_IMAGE),
        "failed": None,
    }
    prev = load_applied()
    last_reload_nonce = int((prev or {}).get("last_reload_nonce", 0))
    last_report = None

    while True:
        try:
            resp = get_config(fleet_hash, current_attrs)
            if not resp.get("notModified"):
                fleet_hash = resp.get("hash", fleet_hash)
                content = resp.get("content", "")
                _, parsed_sites, parsed_engine = extract_desired(content)
                parsed_listeners = extract_listeners(content)
                if parsed_sites != sites or parsed_engine != engine or parsed_listeners != listener_items:
                    log(
                        "desired_state_changed",
                        sites=sorted(parsed_sites),
                        listeners=sorted(str(x.get("name")) for x in parsed_listeners),
                        engine_ring=parsed_engine.get("ring", "none"),
                    )
                sites, listener_items, engine = parsed_sites, parsed_listeners, parsed_engine
                has_seen_config = True

            if not has_seen_config:
                status = {"status": "waiting", "reason": "no config fetched yet"}
            else:
                status, new_applied = reconcile_cycle(sites, listener_items, engine, active, prev)
                if new_applied is not None:
                    new_applied["last_reload_nonce"] = last_reload_nonce
                    if new_applied != prev:
                        prev = new_applied
                        save_applied(prev)

                want_reload = status["engine"].get("reload_nonce", 0)
                if want_reload and want_reload != last_reload_nonce and not status["engine"]["maintenance_mode"]:
                    reload_ok = True
                    if RELOAD_COMMAND:
                        proc = run_shell(RELOAD_COMMAND)
                        log("reload", nonce=want_reload, **proc)
                        reload_ok = proc["ok"]
                    else:
                        log("reload_ack", nonce=want_reload, note="RELOAD_COMMAND unset; acknowledged")
                    if reload_ok:
                        last_reload_nonce = want_reload
                        if prev is not None:
                            prev["last_reload_nonce"] = last_reload_nonce
                            save_applied(prev)
                status["last_reload_nonce"] = last_reload_nonce

            status["checked_at"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
            write_status(status)

            eng = status.get("engine", {})
            attrs = dict(BASE_ATTRS)
            attrs.setdefault("upgrade_ring", "stable")
            attrs["sidecar_version"] = SIDECAR_VERSION
            attrs["sidecar_backend"] = APPLY_BACKEND
            attrs["sidecar_status"] = status["status"]
            attrs["sidecar_desired_digest"] = str(status.get("desired_digest") or "")
            attrs["sites_status"] = compact_sites_status(
                status.get("sites") or {},
                applied_live=(APPLY_BACKEND != "render" and status["status"] == "ok"),
            )
            attrs["listeners_status"] = ",".join(
                f"{k}:{v['status']}" for k, v in sorted((status.get("listeners") or {}).items())
            )[:240] or "none"
            attrs["port_conflicts"] = str(len(status.get("port_conflicts") or []))
            attrs["ktranslate_desired_image"] = str(eng.get("desired_ktranslate_image") or "")
            attrs["ktranslate_active_image"] = str(eng.get("active_ktranslate_image") or "")
            attrs["engine_policy_status"] = str(eng.get("policy_status") or "")
            attrs["last_reload_nonce"] = str(status.get("last_reload_nonce") or 0)
            attrs["sidecar_hold"] = str(status.get("hold") or "")

            if attrs != last_report:
                register(attrs)
                current_attrs = attrs
                last_report = dict(attrs)
                log("reported", status=attrs["sidecar_status"], sites=attrs["sites_status"],
                    listeners=attrs["listeners_status"], hold=attrs["sidecar_hold"])
        except Exception as exc:
            log("error", error=scrub(str(exc))[:400])
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()
