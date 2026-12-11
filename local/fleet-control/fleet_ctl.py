#!/usr/bin/env python3
"""fleet_ctl: read and write ktranslate desired state in Grafana Fleet Management.

Maps the lab's own files to Fleet pipelines that the sidecar reconciler reads:

  groups/<site>.env            -> pipeline ktrans_site_<site>      (sidecar_state block)
  listeners.json (per entry)   -> pipeline ktrans_listener_<name>  (sidecar_listener block)
  --engine-* flags             -> pipeline ktrans_engine_default   (sidecar_engine block, optional)

Default is a dry run that prints the plan. Writing needs --apply.

Credentials never go to Fleet. Only the non-secret keys below are read from group files.
The token comes from FLEET_TOKEN, or from FLEET_TOKEN_FILE plus FLEET_TOKEN_KEY (a key=value
file). It is never printed.

Examples (PowerShell, from local/fleet-control):
  python fleet_ctl.py plan --groups-dir C:\\snapshot\\groups
  python fleet_ctl.py import --groups-dir C:\\snapshot\\groups --apply
  python fleet_ctl.py list
"""

import argparse
import base64
import json
import os
import pathlib
import re
import sys
import urllib.error
import urllib.request

import yaml

HERE = pathlib.Path(__file__).resolve().parent
LOCAL = HERE.parent
SIDECAR = HERE / "sidecar"

# networko11ydev Fleet Management (control plane, see README).
FLEET_BASE = os.environ.get("FLEET_BASE", "https://fleet-management-prod-028.grafana.net").rstrip("/")
FLEET_INSTANCE_ID = os.environ.get("FLEET_INSTANCE_ID", "1544961")
SERVICE = "pipeline.v1.PipelineService"
ROLE_MATCHER = 'role="ktrans-sidecar"'

GROUP_KEYS = {"GROUP", "SITE", "TARGETS", "METALISTEN_PORT", "TRAP_PORT", "DISCOVERY_THREADS", "POLL_INTERVAL_SEC"}
SITE_RE = re.compile(r"^[a-z]([a-z0-9-]{0,30}[a-z0-9])?$")

# The sidecar imports the same validators. Set the env it requires before import.
os.environ.setdefault("FLEET_BASE", FLEET_BASE)
os.environ.setdefault("FLEET_INSTANCE_ID", FLEET_INSTANCE_ID)
os.environ.setdefault("FM_TOKEN", "offline-validation")
sys.path.insert(0, str(SIDECAR))
import reconciler as R  # noqa: E402


def load_token():
    tok = os.environ.get("FLEET_TOKEN", "").strip()
    if tok:
        return tok
    path = os.environ.get("FLEET_TOKEN_FILE", "")
    key = os.environ.get("FLEET_TOKEN_KEY", "")
    if not path or not key:
        raise SystemExit("set FLEET_TOKEN, or FLEET_TOKEN_FILE and FLEET_TOKEN_KEY")
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.startswith(key + "="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    raise SystemExit(f"{key} not found in FLEET_TOKEN_FILE (value not shown)")


def call(token, method, body):
    auth = base64.b64encode(f"{FLEET_INSTANCE_ID}:{token}".encode()).decode()
    req = urllib.request.Request(
        f"{FLEET_BASE}/{SERVICE}/{method}",
        data=json.dumps(body).encode(),
        method="POST",
        headers={"Content-Type": "application/json", "Connect-Protocol-Version": "1",
                 "Authorization": "Basic " + auth},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")[:300].replace(token, "<redacted>")


def read_group(path):
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        if k.strip() in GROUP_KEYS:
            out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def site_pipeline(group, revision, rescan_nonce):
    site = group["GROUP"]
    if not SITE_RE.match(site):
        raise SystemExit(f"group {site!r} is not a DNS label; the sidecar would reject it")
    spec = {
        "revision": revision,
        "rescan_nonce": rescan_nonce,
        "cidrs": [t.strip() for t in group["TARGETS"].split(",") if t.strip()],
        "metalisten_port": int(group["METALISTEN_PORT"]),
        "trap_port": int(group["TRAP_PORT"]),
    }
    if group.get("SITE"):
        spec["site"] = group["SITE"]
    if group.get("DISCOVERY_THREADS"):
        spec["discovery_threads"] = int(group["DISCOVERY_THREADS"])
    if group.get("POLL_INTERVAL_SEC"):
        spec["poll_interval_sec"] = int(group["POLL_INTERVAL_SEC"])
    body = yaml.safe_dump({"sites": {site: spec}}, sort_keys=False, default_flow_style=None)
    return {
        "name": "ktrans_site_" + site.replace("-", "_"),
        "contents": f"/* sidecar_state\n{body}*/\n",
        "matchers": [ROLE_MATCHER],
        "enabled": True,
        "config_type": "CONFIG_TYPE_ALLOY",
    }


def listener_pipeline(item):
    name = str(item["name"])
    suffix = name[len("ktranslate-"):].replace("-", "_")
    body = yaml.safe_dump({"listener": item}, sort_keys=False, default_flow_style=None)
    return {
        "name": "ktrans_listener_" + suffix,
        "contents": f"/* sidecar_listener\n{body}*/\n",
        "matchers": [ROLE_MATCHER],
        "enabled": True,  # disabled listeners travel inside the block so the sidecar sees them
        "config_type": "CONFIG_TYPE_ALLOY",
    }


def engine_pipeline(ktranslate_image, alloy_image):
    body = yaml.safe_dump({"engine": {
        "ring": "default",
        "ktranslate_image": ktranslate_image,
        "alloy_image": alloy_image,
        "maintenance_mode": False,
        "reload_nonce": 1,
        "notes": "imported from lab state by fleet_ctl",
    }}, sort_keys=False, default_flow_style=None)
    return {
        "name": "ktrans_engine_default",
        "contents": f"/* sidecar_engine\n{body}*/\n",
        "matchers": [ROLE_MATCHER],
        "enabled": True,
        "config_type": "CONFIG_TYPE_ALLOY",
    }


def build_plan(args):
    groups_dir = pathlib.Path(args.groups_dir)
    if not groups_dir.is_dir():
        raise SystemExit(f"groups dir not found: {groups_dir}")
    pipelines = []
    for path in sorted(groups_dir.glob("srl-*.env")):
        group = read_group(path)
        group.setdefault("GROUP", path.stem)
        pipelines.append(site_pipeline(group, revision=1, rescan_nonce=1))

    lis_path = pathlib.Path(args.listeners) if args.listeners else LOCAL / "listeners.json"
    if not lis_path.is_file():
        lis_path = LOCAL / "listeners.json.sample"  # generator defaults when no override file exists
    data = json.loads(lis_path.read_text(encoding="utf-8"))
    items = data.get("listeners") if isinstance(data, dict) else data
    for item in items:
        pipelines.append(listener_pipeline(item))

    if args.engine_ktranslate or args.engine_alloy:
        if not (args.engine_ktranslate and args.engine_alloy):
            raise SystemExit("engine needs both --engine-ktranslate and --engine-alloy")
        pipelines.append(engine_pipeline(args.engine_ktranslate, args.engine_alloy))
    return pipelines, lis_path


def self_check(pipelines):
    """Parse every planned pipeline with the sidecar's own parser and validators.

    Returns a list of error strings. An empty list means the sidecar will accept this
    state and the port registry is clean.
    """
    errors = []
    site_ports = {}
    enabled = []
    for p in pipelines:
        if p["name"].startswith("ktrans_site_"):
            _, sites, _ = R.extract_desired(p["contents"])
            for name, spec in sites.items():
                errs = R.validate_site(name, spec)
                errors += [f"{p['name']}: {e}" for e in errs]
                if not errs and spec.get("metalisten_port") is not None and spec.get("trap_port") is not None:
                    site_ports[name] = (int(spec["metalisten_port"]), int(spec["trap_port"]))
        elif p["name"].startswith("ktrans_listener_"):
            for item in R.extract_listeners(p["contents"]):
                errs = R.validate_listener(item)
                errors += [f"{p['name']}: {e}" for e in errs]
                if not errs and item.get("enabled", True):
                    enabled.append(R.listener_json(item))
    errors += R.port_conflicts(site_ports, enabled)
    return errors


def cmd_plan(args):
    pipelines, lis_path = build_plan(args)
    errors = self_check(pipelines)
    print(f"listeners source: {lis_path.name}")
    for p in pipelines:
        print(f"--- {p['name']} (matchers {p['matchers']})")
        print(p["contents"].rstrip())
    print(f"\n{len(pipelines)} pipelines planned; self-check errors: {len(errors)}")
    for e in errors:
        print("  ERROR:", e)
    return 1 if errors else 0


def cmd_import(args):
    pipelines, _ = build_plan(args)
    errors = self_check(pipelines)
    if errors:
        for e in errors:
            print("  ERROR:", e)
        raise SystemExit("self-check failed; nothing written")
    if not args.apply:
        print(f"dry run: {len(pipelines)} pipelines would be upserted: {[p['name'] for p in pipelines]}")
        print("re-run with --apply to write")
        return 0
    token = load_token()
    for p in pipelines:
        status, body = call(token, "UpsertPipeline", {"pipeline": p})
        print(f"UpsertPipeline {p['name']}: HTTP {status}" + ("" if status == 200 else f" {body}"))
        if status != 200:
            return 1
    return cmd_list(args)


def cmd_list(args):
    token = load_token()
    status, body = call(token, "ListPipelines", {})
    if status != 200:
        print(f"ListPipelines HTTP {status}: {body}")
        return 1
    names = sorted(p.get("name", "") for p in body.get("pipelines", []))
    ours = [n for n in names if n.startswith("ktrans_")]
    print(f"{len(names)} pipelines on {FLEET_BASE}; ktrans_*: {ours}")
    return 0


def cmd_export(args):
    """Write the sidecar's view of Fleet state: sites.json and listeners.json.

    Reads the pipeline contents back from Fleet and parses them with the sidecar's
    own functions. Nothing here is typed by hand. The output has no credentials.
    """
    token = load_token()
    status, body = call(token, "ListPipelines", {})
    if status != 200:
        print(f"ListPipelines HTTP {status}: {body}")
        return 1
    sites, listeners = {}, []
    for p in body.get("pipelines", []):
        name = str(p.get("name", ""))
        content = p.get("contents", "")
        if name.startswith("ktrans_site_"):
            _, parsed, _ = R.extract_desired(content)
            for site, spec in parsed.items():
                if site in sites:
                    raise SystemExit(f"site {site!r} is declared by more than one pipeline")
                sites[site] = spec
        elif name.startswith("ktrans_listener_"):
            listeners.extend(R.extract_listeners(content))
    out = pathlib.Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "sites.json").write_text(json.dumps(sites, indent=2, sort_keys=True, default=str), encoding="utf-8")
    (out / "listeners.json").write_text(json.dumps(listeners, indent=2, default=str), encoding="utf-8")
    print(f"exported {len(sites)} sites ({sorted(sites)}) and {len(listeners)} listeners to {out}")
    return 0


def cmd_rescan(args):
    """Bump rescan_nonce on one site pipeline. The sidecar re-runs discovery for that site.

    Reads the live pipeline from Fleet and changes only rescan_nonce, so targets, ports and
    revision are untouched. Dry run unless --apply.
    """
    if not SITE_RE.match(args.site):
        raise SystemExit(f"site {args.site!r} is not a DNS label")
    name = "ktrans_site_" + args.site.replace("-", "_")
    token = load_token()
    status, body = call(token, "ListPipelines", {})
    if status != 200:
        print(f"ListPipelines HTTP {status}: {body}")
        return 1
    target = next((p for p in body.get("pipelines", []) if p.get("name") == name), None)
    if target is None:
        raise SystemExit(f"no pipeline named {name} on {FLEET_BASE}")
    contents = target.get("contents", "")
    m = re.search(r"rescan_nonce:\s*(\d+)", contents)
    if not m:
        raise SystemExit(f"{name} has no rescan_nonce; refusing to guess")
    cur = int(m.group(1))
    new_contents = re.sub(r"rescan_nonce:\s*\d+", f"rescan_nonce: {cur + 1}", contents, count=1)
    print(f"{name}: rescan_nonce {cur} -> {cur + 1}")
    if not args.apply:
        print("dry run (pass --apply to write)")
        return 0
    payload = {"pipeline": {
        "name": name,
        "contents": new_contents,
        "matchers": target.get("matchers", []),
        "enabled": target.get("enabled", True),
        "config_type": target.get("configType") or target.get("config_type") or "CONFIG_TYPE_ALLOY",
    }}
    status, body = call(token, "UpsertPipeline", payload)
    print(f"UpsertPipeline {name}: HTTP {status}" + ("" if status == 200 else f" {body}"))
    return 0 if status == 200 else 1


def cmd_engine(args):
    """Change the image(s) in ktrans_engine_default and nothing else (no nonce bump).

    Unlike `import`, this leaves site pipelines and their rescan_nonce alone. Dry run
    unless --apply.
    """
    if not (args.alloy or args.ktranslate):
        raise SystemExit("pass --alloy and/or --ktranslate")
    name = "ktrans_engine_default"
    token = load_token()
    status, body = call(token, "ListPipelines", {})
    if status != 200:
        print(f"ListPipelines HTTP {status}: {body}")
        return 1
    target = next((p for p in body.get("pipelines", []) if p.get("name") == name), None)
    if target is None:
        raise SystemExit(f"no pipeline named {name} on {FLEET_BASE}")
    contents = target.get("contents", "")
    new_contents = contents
    for key, val in (("alloy_image", args.alloy), ("ktranslate_image", args.ktranslate)):
        if not val:
            continue
        # The engine body is a YAML flow mapping: values end at a comma or closing brace.
        pat = rf"{key}:\s*('[^']*'|\"[^\"]*\"|[^,}}\s]+)"
        m_old = re.search(pat, new_contents)
        if not m_old:
            raise SystemExit(f"{name} has no {key}; refusing to guess")
        if not re.fullmatch(r"[A-Za-z0-9._/:@-]+", val):
            raise SystemExit(f"{key} value {val!r} has characters outside an image reference")
        print(f"{name}: {key} {m_old.group(1)} -> {val}")
        new_contents = re.sub(pat, lambda _m, k=key, v=val: f"{k}: '{v}'", new_contents, count=1)
    if new_contents == contents:
        print("no change")
        return 0
    if not args.apply:
        print("dry run (pass --apply to write)")
        return 0
    payload = {"pipeline": {
        "name": name,
        "contents": new_contents,
        "matchers": target.get("matchers", []),
        "enabled": target.get("enabled", True),
        "config_type": target.get("configType") or target.get("config_type") or "CONFIG_TYPE_ALLOY",
    }}
    status, body = call(token, "UpsertPipeline", payload)
    print(f"UpsertPipeline {name}: HTTP {status}" + ("" if status == 200 else f" {body}"))
    return 0 if status == 200 else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("plan", "import"):
        p = sub.add_parser(name)
        p.add_argument("--groups-dir", default=str(LOCAL / "groups"),
                       help="directory with srl-*.env group files (non-secret keys are read)")
        p.add_argument("--listeners", default="", help="listeners.json (default: local/listeners.json or the sample)")
        p.add_argument("--engine-ktranslate", default="", help="ktranslate image for the engine policy (optional)")
        p.add_argument("--engine-alloy", default="", help="alloy image for the engine policy (optional)")
        if name == "import":
            p.add_argument("--apply", action="store_true", help="write to Fleet (default: dry run)")
    sub.add_parser("list")
    ex = sub.add_parser("export-sites", help="write sites.json and listeners.json from Fleet state")
    ex.add_argument("--out-dir", required=True)
    rs = sub.add_parser("rescan", help="bump a site's rescan_nonce so the sidecar reruns discovery")
    rs.add_argument("site", help="site id, e.g. srl-hq")
    rs.add_argument("--apply", action="store_true", help="write to Fleet (default: dry run)")
    en = sub.add_parser("engine", help="change image(s) in ktrans_engine_default only")
    en.add_argument("--alloy", default="", help="alloy image, e.g. grafana/alloy:v1.22.1")
    en.add_argument("--ktranslate", default="", help="ktranslate image")
    en.add_argument("--apply", action="store_true", help="write to Fleet (default: dry run)")
    args = ap.parse_args(argv)
    handlers = {"plan": cmd_plan, "import": cmd_import, "list": cmd_list,
                "export-sites": cmd_export, "rescan": cmd_rescan, "engine": cmd_engine}
    return handlers[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
