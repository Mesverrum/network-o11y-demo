#!/usr/bin/env python3
"""Load the NDX catalog entry for the lab's Nokia 7220 onto NetBox.

NDX (NetBox Data Exchange) is a licensed catalog inside NetBox Enterprise.
This lab runs NetBox OSS, so the same record is taken from the community
device-type library NDX imports: Nokia 7220 IXR-D2L 25/100GE, part 3HE17645AA,
front and rear elevation images, and the interface templates.

What this writes:
  * device type 7220-ixr-d2l: part number, weight, front_image, rear_image,
    interface and console templates
  * custom fields on each device of that type, so one Infinity devices query
    is enough for Grafana Pages (the nested device type on /dcim/devices/
    does not include images or part numbers)

Image columns (both are the public catalog PNG). NetBox's own
/media file needs the API token, and the Grafana datasource proxy returns
HTML for that path, so Pages should use these HTTPS URLs. Allow
https://raw.githubusercontent.com in the page's network access if the
face does not load.

Usage:
  python3 local/scripts/import-ndx-device-type.py
  python3 local/scripts/import-ndx-device-type.py --dry-run
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from lab_env import load_dotenv, netbox_auth_header  # noqa: E402

CATALOG_SLUG = "nokia-7220-ixr-d2l-25-100ge"
LAB_SLUG = "7220-ixr-d2l"
YAML_URL = (
    "https://raw.githubusercontent.com/netbox-community/devicetype-library/master/"
    "device-types/Nokia/7220-IXR-D2L-25-100GE.yaml"
)
IMAGE_URL = (
    "https://raw.githubusercontent.com/netbox-community/devicetype-library/master/"
    "elevation-images/Nokia/" + CATALOG_SLUG + ".{face}.png"
)

DEVICE_FIELDS = [
    ("ndx_model", "NDX model", "text"),
    ("ndx_part_number", "NDX part number", "text"),
    ("ndx_port_count", "NDX port count", "integer"),
    ("ndx_front_image", "NDX front image", "text"),
    ("ndx_front_image_https", "NDX front image (HTTPS)", "text"),
    ("ndx_catalog_slug", "NDX catalog slug", "text"),
]


def env() -> dict[str, str]:
    load_dotenv()
    import os

    out: dict[str, str] = {}
    for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        out[k.strip()] = v.strip().strip('"').strip("'")
    # load_dotenv does not override; the file read above is the source.
    out["NETBOX_TOKEN"] = out.get("NETBOX_TOKEN") or os.environ.get("NETBOX_TOKEN", "")
    return out


def http(method: str, url: str, headers: dict, data: bytes | None = None, timeout: int = 60):
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            return resp.status, raw
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def nb_json(method: str, base: str, auth: str, path: str, payload: dict | None = None) -> dict:
    headers = {"Authorization": auth, "Accept": "application/json"}
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode()
    code, raw = http(method, base.rstrip("/") + path, headers, data)
    if code >= 400:
        raise RuntimeError(f"HTTP {code} {method} {path}: {raw[:500].decode('utf-8', 'replace')}")
    if not raw:
        return {}
    return json.loads(raw.decode())


def download(url: str) -> bytes:
    code, raw = http("GET", url, {"User-Agent": "network-o11y-demo"})
    if code != 200:
        raise RuntimeError(f"download HTTP {code} {urlparse(url).path}")
    return raw


def parse_library(text: str) -> dict:
    """Parse the flat device-type library YAML this catalog entry uses."""
    scalars: dict[str, str] = {}
    sections: dict[str, list[dict[str, str]]] = {}
    section: str | None = None
    current: dict[str, str] | None = None
    for raw in text.splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        if raw[0] not in " \t":
            if ":" not in raw:
                continue
            key, _, val = raw.partition(":")
            val = val.split("#", 1)[0].strip().strip("'").strip('"')
            if val == "":
                section = key
                sections[section] = []
                current = None
            else:
                section = None
                current = None
                scalars[key] = val
            continue
        if section is None:
            continue
        line = raw.strip()
        if line.startswith("- "):
            current = {}
            sections[section].append(current)
            line = line[2:].strip()
        if current is None or ":" not in line:
            continue
        k, _, v = line.partition(":")
        current[k.strip()] = v.split("#", 1)[0].strip()
    return {"scalars": scalars, "sections": sections}


def ensure_custom_fields(base: str, auth: str, dry_run: bool) -> None:
    existing = nb_json("GET", base, auth, "/api/extras/custom-fields/?limit=200")
    have = {row["name"] for row in existing.get("results") or []}
    for name, label, typ in DEVICE_FIELDS:
        if name in have:
            print(f"  custom field {name} exists")
            continue
        payload = {
            "name": name,
            "label": label,
            "type": typ,
            "object_types": ["dcim.device"],
            "description": "Copied from the NDX / device-type library entry so Grafana Pages can read it on the device.",
            "required": False,
            "weight": 200,
            "filter_logic": "loose",
            "ui_visible": "if-set",
            "ui_editable": "yes",
        }
        if dry_run:
            print(f"  would create custom field {name} ({typ})")
            continue
        nb_json("POST", base, auth, "/api/extras/custom-fields/", payload)
        print(f"  created custom field {name}")


def upload_image(base: str, auth: str, dtype_id: int, field: str, png: bytes) -> None:
    boundary = "----ndxBoundary7f3a"
    head = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="{field}"; filename="{field}.png"\r\n'
        "Content-Type: image/png\r\n\r\n"
    ).encode()
    body = head + png + f"\r\n--{boundary}--\r\n".encode()
    code, raw = http(
        "PATCH",
        f"{base.rstrip('/')}/api/dcim/device-types/{dtype_id}/",
        {
            "Authorization": auth,
            "Accept": "application/json",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        },
        body,
    )
    if code >= 400:
        raise RuntimeError(f"image {field} HTTP {code}: {raw[:300].decode('utf-8', 'replace')}")


def ensure_templates(base: str, auth: str, dtype_id: int, kind: str, rows: list[dict], dry_run: bool) -> int:
    path = f"/api/dcim/{kind}/"
    found = nb_json("GET", base, auth, f"{path}?device_type_id={dtype_id}&limit=300")
    have = {row["name"] for row in found.get("results") or []}
    added = 0
    for row in rows:
        name = row.get("name")
        typ = row.get("type")
        if not name or not typ or name in have:
            continue
        payload = {"device_type": dtype_id, "name": name, "type": typ}
        if kind == "interface-templates" and row.get("mgmt_only") == "true":
            payload["mgmt_only"] = True
        if dry_run:
            added += 1
            continue
        nb_json("POST", base, auth, path, payload)
        added += 1
    print(f"  {kind}: catalog={len(rows)} already={len(have)} added={added}")
    return len(rows)


def stamp_devices(base: str, auth: str, dtype_id: int, fields: dict, dry_run: bool) -> int:
    qs = urllib.parse.urlencode({"device_type_id": dtype_id, "limit": 100})
    page = nb_json("GET", base, auth, f"/api/dcim/devices/?{qs}")
    n = 0
    for dev in page.get("results") or []:
        current = dict(dev.get("custom_fields") or {})
        current.update(fields)
        n += 1
        if dry_run:
            print(f"  would stamp {dev['name']}")
            continue
        nb_json("PATCH", base, auth, f"/api/dcim/devices/{dev['id']}/", {"custom_fields": current})
        print(f"  stamped {dev['name']}")
    return n


def verify_infinity(cfg: dict, base_nb: str) -> None:
    gbase = cfg.get("GRAFANA_URL_2", "").rstrip("/")
    token = cfg.get("GRAFANA_TOKEN_2", "")
    if not gbase or not token:
        print("skip infinity verify: GRAFANA_URL_2 missing")
        return
    query = {
        "queries": [
            {
                "refId": "A",
                "datasource": {"type": "yesoreyeram-infinity-datasource", "uid": "netbox-api"},
                "type": "json",
                "source": "url",
                "format": "table",
                "parser": "backend",
                "url": base_nb.rstrip("/") + "/api/dcim/devices/?limit=50",
                "url_options": {"method": "GET", "data": ""},
                "root_selector": "results",
                "columns": [
                    {"selector": "name", "text": "name", "type": "string"},
                    {"selector": "rack.name", "text": "rack", "type": "string"},
                    {"selector": "position", "text": "position", "type": "number"},
                    {"selector": "role.name", "text": "role", "type": "string"},
                    {"selector": "custom_fields.ndx_model", "text": "ndx_model", "type": "string"},
                    {"selector": "custom_fields.ndx_part_number", "text": "ndx_part_number", "type": "string"},
                    {"selector": "custom_fields.ndx_port_count", "text": "ndx_port_count", "type": "number"},
                    {"selector": "custom_fields.ndx_front_image", "text": "ndx_front_image", "type": "string"},
                ],
            }
        ],
        "from": "now-5m",
        "to": "now",
    }
    code, raw = http(
        "POST",
        gbase + "/api/ds/query",
        {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        json.dumps(query).encode(),
    )
    if code != 200:
        print(f"infinity query HTTP {code}: {raw[:400].decode('utf-8', 'replace')}")
        return
    body = json.loads(raw.decode())
    frames = ((body.get("results") or {}).get("A") or {}).get("frames") or []
    if not frames:
        print("infinity query returned no frames", json.dumps(body)[:400])
        return
    frame = frames[0]
    fields = frame.get("schema", {}).get("fields") or []
    names = [f.get("name") for f in fields]
    values = (frame.get("data") or {}).get("values") or []
    print("infinity columns", names)
    by_name = {n: values[i] if i < len(values) else [] for i, n in enumerate(names)}
    rows = len(by_name.get("name") or [])
    enriched = 0
    for i, name in enumerate(by_name.get("name") or []):
        part = (by_name.get("ndx_part_number") or [None])[i]
        img = (by_name.get("ndx_front_image") or [None])[i]
        if part or img:
            enriched += 1
            ok = isinstance(img, str) and img.startswith("https://raw.githubusercontent.com/")
            print(
                f"  {name} rack={(by_name.get('rack') or [''])[i]} "
                f"part={part} ports={(by_name.get('ndx_port_count') or [''])[i]} "
                f"image={'catalog-https' if ok else 'missing'}"
            )
    print(f"infinity rows={rows} enriched={enriched}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    cfg = env()
    token = cfg.get("NETBOX_TOKEN", "")
    if not token:
        print("NETBOX_TOKEN is required", file=sys.stderr)
        return 1
    base = (cfg.get("NETBOX_PUBLIC_URL") or "").rstrip("/")
    if not base:
        print("NETBOX_PUBLIC_URL is required", file=sys.stderr)
        return 1
    auth = netbox_auth_header(token)

    text = download(YAML_URL).decode("utf-8")
    lib = parse_library(text)
    scalars = lib["scalars"]
    interfaces = lib["sections"].get("interfaces") or []
    consoles = lib["sections"].get("console-ports") or []
    print(
        f"catalog model={scalars.get('model')} part={scalars.get('part_number')} "
        f"interfaces={len(interfaces)} consoles={len(consoles)}"
    )
    images = {}
    for face in ("front", "rear"):
        png = download(IMAGE_URL.format(face=face))
        if not png.startswith(b"\x89PNG"):
            raise RuntimeError(f"{face} image is not a PNG ({len(png)} bytes)")
        images[face] = png
        print(f"  {face} image {len(png)} bytes")

    types = nb_json("GET", base, auth, f"/api/dcim/device-types/?slug={LAB_SLUG}")
    rows = types.get("results") or []
    if not rows:
        print(f"device type slug={LAB_SLUG} not found", file=sys.stderr)
        return 1
    dtype = rows[0]
    dtype_id = dtype["id"]
    print(f"device type id={dtype_id} model={dtype.get('model')!r} front_image={bool(dtype.get('front_image'))}")

    comments = (
        f"NDX catalog {CATALOG_SLUG} (device-type library). "
        f"Part {scalars.get('part_number')}. "
        + scalars.get("comments", "")
    )
    patch = {
        "model": scalars.get("model") or dtype["model"],
        "part_number": scalars.get("part_number") or "",
        "u_height": 1,
        "is_full_depth": True,
        "weight": float(scalars.get("weight") or 0) or None,
        "weight_unit": scalars.get("weight_unit") or "lb",
        "comments": comments,
    }
    patch = {k: v for k, v in patch.items() if v is not None}
    if args.dry_run:
        print("  would patch device type", json.dumps({k: patch[k] for k in ("model", "part_number", "weight")}))
    else:
        nb_json("PATCH", base, auth, f"/api/dcim/device-types/{dtype_id}/", patch)
        for face, png in images.items():
            upload_image(base, auth, dtype_id, f"{face}_image", png)
            print(f"  uploaded {face}_image")

    ensure_templates(base, auth, dtype_id, "interface-templates", interfaces, args.dry_run)
    ensure_templates(base, auth, dtype_id, "console-port-templates", consoles, args.dry_run)
    ensure_custom_fields(base, auth, args.dry_run)

    if args.dry_run:
        stamp_devices(
            base,
            auth,
            dtype_id,
            {"ndx_part_number": scalars.get("part_number"), "ndx_port_count": len(interfaces)},
            True,
        )
        print("dry-run done")
        return 0

    refreshed = nb_json("GET", base, auth, f"/api/dcim/device-types/{dtype_id}/")
    https = IMAGE_URL.format(face="front")
    fields = {
        "ndx_model": refreshed.get("model") or scalars.get("model"),
        "ndx_part_number": refreshed.get("part_number") or scalars.get("part_number"),
        "ndx_port_count": refreshed.get("interface_template_count") or len(interfaces),
        "ndx_front_image": https,
        "ndx_front_image_https": https,
        "ndx_catalog_slug": CATALOG_SLUG,
    }
    print(f"front_image set={bool(refreshed.get('front_image'))} templates={fields['ndx_port_count']}")
    n = stamp_devices(base, auth, dtype_id, fields, False)
    print(f"stamped {n} devices")
    verify_infinity(cfg, base)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
