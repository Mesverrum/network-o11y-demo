"""Install the Grafana Topology export on the lab NetBox and render it.

Reads NETBOX_TOKEN from local/.env. Prints counts and names, never the token.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ENV_PATH = ROOT / "local" / ".env"
TEMPLATE = Path(__file__).resolve().parent / "export_templates" / "grafana_topology.j2"
NB_URL = "http://network-o11y-netbox-ui-383fcaf9622d867c.elb.us-east-1.amazonaws.com:8000"
NAME = "Grafana Topology"


def load_token() -> str:
    token = ""
    for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
        if line.startswith("NETBOX_TOKEN="):
            token = line.split("=", 1)[1].strip().strip('"').strip("'")
    if not token:
        raise SystemExit("NETBOX_TOKEN missing from local/.env")
    return token


def request(token: str, method: str, path: str, body: dict | None = None, accept: str = "application/json"):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(
        NB_URL + path,
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": accept,
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            raw = resp.read().decode()
            content_type = resp.headers.get("Content-Type", "")
            return resp.status, content_type, raw
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode(errors="replace")
        raise SystemExit(f"{method} {path} HTTP {exc.code}: {raw[:1500]}") from exc


def main() -> None:
    token = load_token()
    template = TEMPLATE.read_text(encoding="utf-8")
    _, _, raw = request(token, "GET", "/api/extras/export-templates/?name=" + urllib.parse.quote(NAME))
    existing = json.loads(raw)
    payload = {
        "name": NAME,
        "description": "Nodes, edges, and Graphviz DOT for the Grafana onramp dashboard.",
        "object_types": ["dcim.cable"],
        "template_code": template,
        "mime_type": "application/json",
        "file_extension": "json",
        "as_attachment": False,
    }
    results = existing.get("results") or []
    if results:
        template_id = results[0]["id"]
        request(token, "PATCH", f"/api/extras/export-templates/{template_id}/", payload)
        print(f"updated export template id={template_id}")
    else:
        _, _, created = request(token, "POST", "/api/extras/export-templates/", payload)
        print(f"created export template id={json.loads(created).get('id')}")

    query = urllib.parse.urlencode({"export": NAME, "limit": "0"})
    _, content_type, rendered = request(
        token,
        "GET",
        f"/api/dcim/cables/?{query}",
        accept="application/json, text/plain",
    )
    data = json.loads(rendered)
    nodes = data.get("nodes") or []
    edges = data.get("edges") or []
    print(f"content_type={content_type.split(';')[0]}")
    print(f"nodes={len(nodes)} edges={len(edges)} dot_chars={len(data.get('dot_diagram') or '')}")
    print("node_titles=" + ", ".join(node.get("title", "") for node in nodes))
    print("edge_labels=" + ", ".join(edge.get("secondaryStat", "") for edge in edges))


if __name__ == "__main__":
    main()
