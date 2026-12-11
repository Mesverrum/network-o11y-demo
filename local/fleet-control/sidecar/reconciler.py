#!/usr/bin/env python3
"""ktrans-sidecar v0.2.0: Fleet Management lifecycle reconciler for KtransToGrafana.

Capabilities:
- Per-site desired state: merges all /* sidecar_state ... */ blocks delivered by Fleet
  (supports one Fleet pipeline per site, e.g. ktrans_site_<name>).
- Engine & version policy: parses /* sidecar_engine ... */ blocks (default + canary ring
  override), enforces an image repository allowlist before writing KTRANSLATE_IMAGE /
  ALLOY_IMAGE, honors maintenance_mode, and tracks reload_nonce / rescan_nonce.
- Local-only credentials: SNMP v2c/v3 secrets stay on disk in LOCAL_SECRETS_DIR/<site>.env
  (or AWS Secrets Manager ARN pointer via aws_secret_name). Never sent to Fleet.
- Telemetry back to Fleet: reports sidecar_status, sites_status, active/desired image,
  and digests via RegisterCollector localAttributes so Grafana Pages sees live state.
"""

import base64
import datetime as dt
import hashlib
import ipaddress
import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.request

import yaml

SIDECAR_VERSION = "0.2.0"
FLEET_BASE = os.environ["FLEET_BASE"].rstrip("/")
INSTANCE_ID = os.environ["FLEET_INSTANCE_ID"]
TOKEN = os.environ["FM_TOKEN"]
COLLECTOR_ID = os.environ.get("COLLECTOR_ID", "ktrans-sidecar")
COLLECTOR_NAME = os.environ.get("COLLECTOR_NAME", COLLECTOR_ID)
BASE_ATTRS = json.loads(os.environ.get("COLLECTOR_ATTRIBUTES", "{}"))
POLL_SECONDS = int(os.environ.get("POLL_SECONDS", "30"))
STATE_DIR = os.environ.get("STATE_DIR", "/state")
SECRETS_DIR = os.environ.get("LOCAL_SECRETS_DIR", "/local-secrets")
APPLY_COMMAND = os.environ.get("APPLY_COMMAND", "")
UPGRADE_COMMAND = os.environ.get("UPGRADE_COMMAND", "")
RELOAD_COMMAND = os.environ.get("RELOAD_COMMAND", "")

ALLOWED_IMAGE_PREFIXES = tuple(
    p.strip()
    for p in os.environ.get(
        "ALLOWED_IMAGE_PREFIXES",
        "kentik/ktranslate:,ghcr.io/mesverrum/ktranslate:,srl-local/ktranslate:,grafana/alloy:",
    ).split(",")
    if p.strip()
)

COLLECTOR_SVC = "collector.v1.CollectorService"
MARK = "# managed-by: ktrans-sidecar"
FLEET_OWNED = {"GROUP", "DISCOVERY_SOURCE", "TARGETS", "POLL_INTERVAL_SEC", "DISCOVERY_THREADS"}
DEFAULTS = {
    "SNMP_VERSION": "v2c",
    "DISCOVERY_THREADS": "8",
    "POLL_INTERVAL_SEC": "60",
    "TRAP_COMMUNITY": "public",
}
STATE_RE = re.compile(r"/\*\s*sidecar_state\s*\n(.*?)\*/", re.S)
ENGINE_RE = re.compile(r"/\*\s*sidecar_engine\s*\n(.*?)\*/", re.S)
NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
IMAGE_TAG_RE = re.compile(r"^[A-Za-z0-9._/-]+:[A-Za-z0-9._-]+$")


def log(event, **fields):
    stamp = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    print(json.dumps({"ts": stamp, "event": event, **fields}, default=str), flush=True)


def scrub(text):
    return text.replace(TOKEN, "<redacted>") if TOKEN else text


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


def extract_desired(content):
    """Return (site_blocks_count, {site: spec}, engine_policy_dict)."""
    blocks = STATE_RE.findall(content)
    sites = {}
    for block in blocks:
        doc = yaml.safe_load(block) or {}
        if not isinstance(doc, dict):
            raise ValueError("sidecar_state must be a YAML mapping")
        for name, spec in (doc.get("sites") or {}).items():
            name = str(name)
            if name in sites:
                raise ValueError(f"site {name!r} declared in more than one sidecar_state block")
            sites[name] = spec or {}

    engine_blocks = ENGINE_RE.findall(content)
    chosen_engine = {}
    for block in engine_blocks:
        doc = yaml.safe_load(block) or {}
        eng = doc.get("engine") if isinstance(doc, dict) else None
        if not isinstance(eng, dict):
            continue
        # Canary ring policy overrides default when both match a canary collector
        if eng.get("ring") == "canary" or not chosen_engine:
            chosen_engine = eng

    return len(blocks), sites, chosen_engine


def validate_site(name, spec):
    errors = []
    if not NAME_RE.match(name):
        errors.append("site name must be lowercase letters, digits, underscore, max 32 chars")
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
    return errors


def validate_image(image):
    if not image:
        return None
    if not IMAGE_TAG_RE.match(image):
        return f"invalid image syntax {image!r}"
    if not any(image.startswith(prefix) for prefix in ALLOWED_IMAGE_PREFIXES):
        return f"image {image!r} not in ALLOWED_IMAGE_PREFIXES"
    return None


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


def render_group(name, spec, local):
    values = dict(DEFAULTS)
    values.update({k: v for k, v in local.items() if k not in FLEET_OWNED})
    values["GROUP"] = name
    values["DISCOVERY_SOURCE"] = "cidr"
    values["TARGETS"] = ",".join(str(c) for c in spec["cidrs"])
    if spec.get("poll_interval_sec"):
        values["POLL_INTERVAL_SEC"] = str(int(spec["poll_interval_sec"]))
    if spec.get("discovery_threads"):
        values["DISCOVERY_THREADS"] = str(int(spec["discovery_threads"]))
    if spec.get("aws_secret_name"):
        values["SNMP_V3_SECRET"] = str(spec["aws_secret_name"])
    if spec.get("ignores"):
        values["IGNORE_IPS"] = ",".join(str(ip) for ip in spec["ignores"])
    lines = [MARK, "# Fleet owns targets & schedule. SNMP secrets come from local-secrets or AWS Secrets Manager ARN."]
    for key in sorted(values, key=lambda k: (k not in ("GROUP", "DISCOVERY_SOURCE", "TARGETS"), k)):
        lines.append(f'{key}="{values[key]}"')
    return "\n".join(lines) + "\n"


def has_credentials(local, spec):
    return bool(local.get("SNMP_V2_COMMUNITY") or local.get("SNMP_V3_USER") or spec.get("aws_secret_name"))


def write_atomic(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    os.replace(tmp, path)


def prune(groups_dir, keep):
    if not os.path.isdir(groups_dir):
        return []
    removed = []
    for fn in os.listdir(groups_dir):
        if not fn.endswith(".env"):
            continue
        site = fn[:-4]
        if site in keep:
            continue
        path = os.path.join(groups_dir, fn)
        with open(path, encoding="utf-8") as f:
            if MARK not in f.read(200):
                continue
        os.remove(path)
        removed.append(site)
    return removed


def reconcile_sites(sites):
    results = {}
    groups_dir = os.path.join(STATE_DIR, "groups")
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
        text = render_group(name, spec, local)
        write_atomic(os.path.join(groups_dir, f"{name}.env"), text)
        results[name] = {
            "status": "rendered",
            "revision": spec["revision"],
            "rescan_nonce": spec.get("rescan_nonce", 1),
            "cidrs": spec["cidrs"],
        }
    rendered_names = {k for k, v in results.items() if v["status"] == "rendered"}
    pruned = prune(groups_dir, keep=rendered_names)
    return results, pruned


def reconcile_engine(engine, active_ktrans_image, active_alloy_image):
    if not engine:
        return {
            "policy_status": "default",
            "desired_ktranslate_image": active_ktrans_image,
            "active_ktranslate_image": active_ktrans_image,
            "desired_alloy_image": active_alloy_image,
            "active_alloy_image": active_alloy_image,
            "maintenance_mode": False,
            "reload_nonce": 0,
        }
    want_k = str(engine.get("ktranslate_image") or active_ktrans_image)
    want_a = str(engine.get("alloy_image") or active_alloy_image)
    maint = bool(engine.get("maintenance_mode", False))
    reload_nonce = int(engine.get("reload_nonce") or 0)

    err_k = validate_image(want_k)
    err_a = validate_image(want_a)
    if err_k or err_a:
        return {
            "policy_status": "blocked_by_allowlist",
            "error": err_k or err_a,
            "desired_ktranslate_image": want_k,
            "active_ktranslate_image": active_ktrans_image,
            "desired_alloy_image": want_a,
            "active_alloy_image": active_alloy_image,
            "maintenance_mode": maint,
            "reload_nonce": reload_nonce,
        }

    env_text = (
        f"{MARK}\n"
        f'KTRANSLATE_IMAGE="{want_k}"\n'
        f'ALLOY_IMAGE="{want_a}"\n'
        f'MAINTENANCE_MODE="{"1" if maint else "0"}"\n'
    )
    write_atomic(os.path.join(STATE_DIR, "engine.env"), env_text)

    if maint:
        return {
            "policy_status": "paused_maintenance",
            "desired_ktranslate_image": want_k,
            "active_ktranslate_image": active_ktrans_image,
            "desired_alloy_image": want_a,
            "active_alloy_image": active_alloy_image,
            "maintenance_mode": True,
            "reload_nonce": reload_nonce,
        }

    new_active_k = active_ktrans_image
    new_active_a = active_alloy_image
    if (want_k != active_ktrans_image or want_a != active_alloy_image):
        if UPGRADE_COMMAND:
            proc = run_shell(UPGRADE_COMMAND, {"KTRANSLATE_IMAGE": want_k, "ALLOY_IMAGE": want_a})
            log("upgrade", want_ktranslate=want_k, want_alloy=want_a, **proc)
            if proc["ok"]:
                new_active_k, new_active_a = want_k, want_a
            else:
                return {
                    "policy_status": "upgrade_failed",
                    "desired_ktranslate_image": want_k,
                    "active_ktranslate_image": active_ktrans_image,
                    "desired_alloy_image": want_a,
                    "active_alloy_image": active_alloy_image,
                    "maintenance_mode": False,
                    "reload_nonce": reload_nonce,
                }
        else:
            # Staged in engine.env (no live compose target wired yet)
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
    proc = subprocess.run(["sh", "-c", cmd], capture_output=True, text=True, timeout=900, env=env)
    tail = (proc.stdout + proc.stderr)[-800:]
    return {"ok": proc.returncode == 0, "exit": proc.returncode, "tail": tail}


def digest_of(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()[:16]


def compact_sites_status(results):
    if not results:
        return "none"
    parts = []
    for name, info in sorted(results.items()):
        st = info["status"]
        if st == "rendered":
            parts.append(f"{name}:rendered@r{info['revision']}")
        else:
            parts.append(f"{name}:{st}")
    return ",".join(parts)[:240]


def write_status(status):
    write_atomic(os.path.join(STATE_DIR, "status.json"), json.dumps(status, indent=2, default=str) + "\n")


def main():
    current_attrs = dict(BASE_ATTRS)
    current_attrs["sidecar_version"] = SIDECAR_VERSION
    current_attrs.setdefault("upgrade_ring", "stable")
    log("start", collector=COLLECTOR_ID, version=SIDECAR_VERSION, poll_seconds=POLL_SECONDS)
    register(current_attrs)

    fleet_hash = None
    sites = {}
    has_seen_config = False
    engine = {}
    rendered_digest = None
    applied_digest = None
    failed_digest = None
    active_ktrans_image = "kentik/ktranslate:v2"
    active_alloy_image = "grafana/alloy:v1.22.1"
    last_reload_nonce = 0
    last_report = None

    while True:
        try:
            resp = get_config(fleet_hash, current_attrs)
            if not resp.get("notModified"):
                fleet_hash = resp.get("hash", fleet_hash)
                _, parsed_sites, parsed_engine = extract_desired(resp.get("content", ""))
                if parsed_sites != sites or parsed_engine != engine:
                    log("desired_state_changed", sites=sorted(parsed_sites), engine_ring=parsed_engine.get("ring", "none"))
                sites = parsed_sites
                engine = parsed_engine
                has_seen_config = True

            if not has_seen_config:
                status = {"status": "waiting", "reason": "no config fetched yet"}
            else:
                eng_state = reconcile_engine(engine, active_ktrans_image, active_alloy_image)
                active_ktrans_image = eng_state["active_ktranslate_image"]
                active_alloy_image = eng_state["active_alloy_image"]

                digest = digest_of(sites)
                results, pruned = reconcile_sites(sites)
                if pruned:
                    log("pruned_sites", pruned=pruned)
                all_sites_ok = all(v["status"] == "rendered" for v in results.values())

                if all_sites_ok and not eng_state["maintenance_mode"]:
                    if APPLY_COMMAND and digest not in (applied_digest, failed_digest):
                        proc = run_shell(APPLY_COMMAND, {"SIDECAR_HASH": digest})
                        log("apply", digest=digest, **proc)
                        if proc["ok"]:
                            applied_digest = digest
                        else:
                            failed_digest = digest
                    elif not APPLY_COMMAND and digest != rendered_digest:
                        log("rendered", digest=digest, sites=sorted(results))
                    rendered_digest = digest

                want_reload = eng_state.get("reload_nonce", 0)
                if want_reload and want_reload != last_reload_nonce and not eng_state["maintenance_mode"]:
                    if RELOAD_COMMAND:
                        proc = run_shell(RELOAD_COMMAND)
                        log("reload", nonce=want_reload, **proc)
                    else:
                        log("reload_ack", nonce=want_reload, note="RELOAD_COMMAND unset; acknowledged")
                    last_reload_nonce = want_reload

                if eng_state["maintenance_mode"]:
                    overall = "paused"
                elif all_sites_ok and eng_state["policy_status"] == "ok" and digest != failed_digest:
                    overall = "ok"
                else:
                    overall = "degraded"

                status = {
                    "status": overall,
                    "sidecar_version": SIDECAR_VERSION,
                    "desired_digest": digest,
                    "rendered_digest": rendered_digest,
                    "applied_digest": applied_digest,
                    "engine": eng_state,
                    "last_reload_nonce": last_reload_nonce,
                    "sites": results,
                }

            status["checked_at"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
            write_status(status)

            eng = status.get("engine", {})
            attrs = dict(BASE_ATTRS)
            attrs.setdefault("upgrade_ring", "stable")
            attrs["sidecar_version"] = SIDECAR_VERSION
            attrs["sidecar_status"] = status["status"]
            attrs["sidecar_desired_digest"] = str(status.get("desired_digest") or "")
            attrs["sidecar_rendered_digest"] = str(status.get("rendered_digest") or "")
            attrs["sidecar_applied_digest"] = str(status.get("applied_digest") or "")
            attrs["sites_status"] = compact_sites_status(status.get("sites") or {})
            attrs["ktranslate_desired_image"] = str(eng.get("desired_ktranslate_image") or "")
            attrs["ktranslate_active_image"] = str(eng.get("active_ktranslate_image") or "")
            attrs["engine_policy_status"] = str(eng.get("policy_status") or "")
            attrs["last_reload_nonce"] = str(status.get("last_reload_nonce") or 0)

            if attrs != last_report:
                register(attrs)
                current_attrs = attrs
                last_report = dict(attrs)
                log("reported", status=attrs["sidecar_status"], sites=attrs["sites_status"], image=attrs["ktranslate_active_image"])
        except Exception as exc:
            log("error", error=scrub(str(exc))[:400])
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()
