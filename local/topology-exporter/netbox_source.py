#!/usr/bin/env python3
"""Read NetBox relationships into topology-exporter edge records.

The exporter binary discovers LLDP, BGP, and the other protocol modules. Its
output contract leaves NetBox in a side process. This is that process.

It reads cables, circuit terminations, and the native cable trace. A patch
panel becomes part of the graph only when NetBox's trace already continues
across it. A trace that stops on a front port is published as that incomplete
path. Nothing past the last NetBox hop is added.

Direct device-to-device cables can be proposed back to NetBox's cable API.
Pass-through ports are never candidates for that write.

  python3 local/topology-exporter/netbox_source.py
  python3 local/topology-exporter/netbox_source.py --json
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from lab_env import load_dotenv, netbox_auth_header, netbox_url_for_host  # noqa: E402

PATCH_TYPES = {"dcim.frontport", "dcim.rearport"}
INTERFACE = "dcim.interface"
CIRCUIT_TERM = "circuits.circuittermination"


def _name(obj: dict | None) -> str:
    if not isinstance(obj, dict):
        return ""
    return str(obj.get("name") or obj.get("display") or "")


def node_from_termination(term: dict, circuits: dict[int, dict[str, str]]) -> dict[str, str] | None:
    """One cable or trace end, using only fields NetBox returned."""
    kind = term.get("object_type") or ""
    obj = term.get("object") or {}
    if not isinstance(obj, dict):
        obj = {}
    if kind == INTERFACE:
        device = _name(obj.get("device"))
        port = _name(obj)
        if not device or not port:
            return None
        return {"kind": "device", "device": device, "port": port}
    if kind in PATCH_TYPES:
        device = _name(obj.get("device"))
        port = _name(obj)
        if not device or not port:
            return None
        return {"kind": "patch", "device": device, "port": port}
    if kind == CIRCUIT_TERM:
        info = circuits.get(term.get("object_id") or -1) or {}
        circ = obj.get("circuit") if isinstance(obj.get("circuit"), dict) else {}
        cid = info.get("cid") or circ.get("cid") or circ.get("display") or ""
        side = info.get("side") or obj.get("term_side") or ""
        if not cid or not side:
            return None
        return {"kind": "circuit", "device": f"circuit:{cid}", "port": side, "circuit_id": cid}
    return None


def _evidence(src: dict[str, str], dst: dict[str, str]) -> str:
    if src["kind"] == "circuit" or dst["kind"] == "circuit":
        return "netbox_circuit"
    if src["kind"] == "patch" or dst["kind"] == "patch":
        return "netbox_cable"
    return "netbox_cable"


def _edge(src: dict[str, str], dst: dict[str, str], *, evidence: str, cable_id: str = "", path: str = "") -> dict[str, Any]:
    ends = sorted(((src["device"], src["port"], src["kind"]), (dst["device"], dst["port"], dst["kind"])))
    circuit_id = src.get("circuit_id") or dst.get("circuit_id") or ""
    complete = src["kind"] != "patch" and dst["kind"] != "patch"
    return {
        "src_device": ends[0][0],
        "src_port": ends[0][1],
        "dst_device": ends[1][0],
        "dst_port": ends[1][1],
        "discovery_proto": "netbox",
        "link_kind": "logical" if evidence == "netbox_passthrough" else "ethernet",
        "direction": "bidirectional",
        "evidence": evidence,
        "cable_id": cable_id,
        "circuit_id": circuit_id,
        "trace_complete": complete,
        "path": path,
    }


def _pair_ends(cable: dict, circuits: dict[int, dict[str, str]]) -> list[tuple[dict[str, str], dict[str, str]]]:
    """Zip A and B terminations. Unequal counts are left unpaired."""
    a_terms = cable.get("a_terminations") or []
    b_terms = cable.get("b_terminations") or []
    if len(a_terms) != len(b_terms) or not a_terms:
        return []
    pairs = []
    for a_term, b_term in zip(a_terms, b_terms):
        src = node_from_termination(a_term, circuits)
        dst = node_from_termination(b_term, circuits)
        if src and dst:
            pairs.append((src, dst))
    return pairs


def passthrough_edges(traces: list[list[list[dict]]]) -> list[dict[str, Any]]:
    """Front-to-rear links only where a native trace already continued."""
    edges = []
    for trace in traces:
        for hop, nxt in zip(trace, trace[1:]):
            if len(hop) < 3 or len(nxt) < 1:
                continue
            src = node_from_termination(hop[2], {})
            dst = node_from_termination(nxt[0], {})
            if not src or not dst:
                continue
            if src["kind"] != "patch" or dst["kind"] != "patch":
                continue
            edges.append(_edge(src, dst, evidence="netbox_passthrough"))
    return edges


def edges_from_netbox(
    cables: list[dict],
    circuits: dict[int, dict[str, str]] | None = None,
    traces: list[list[list[dict]]] | None = None,
) -> list[dict[str, Any]]:
    """Cable edges plus pass-through edges the trace API already joined."""
    circuits = circuits or {}
    seen: dict[tuple, dict[str, Any]] = {}
    for cable in cables:
        cable_id = str(cable.get("id") or "")
        for src, dst in _pair_ends(cable, circuits):
            edge = _edge(src, dst, evidence=_evidence(src, dst), cable_id=cable_id)
            key = (edge["src_device"], edge["src_port"], edge["dst_device"], edge["dst_port"], edge["evidence"])
            seen[key] = edge
    for edge in passthrough_edges(traces or []):
        key = (edge["src_device"], edge["src_port"], edge["dst_device"], edge["dst_port"], edge["evidence"])
        seen.setdefault(key, edge)
    return [seen[key] for key in sorted(seen)]


def direct_cable_candidates(observations: list[dict[str, str]], existing: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Interface pairs a cable API write could add.

    Both ends must already be device interfaces. Patch ports and circuit
    terminations are not candidates. An existing cable between the same
    ports suppresses the proposal.
    """
    have = {
        (edge["src_device"], edge["src_port"], edge["dst_device"], edge["dst_port"])
        for edge in existing
        if edge.get("evidence") == "netbox_cable"
    }
    out = []
    seen = set()
    for obs in observations:
        src_dev, src_port = obs.get("src_device", ""), obs.get("src_port", "")
        dst_dev, dst_port = obs.get("dst_device", ""), obs.get("dst_port", "")
        if not all((src_dev, src_port, dst_dev, dst_port)):
            continue
        if obs.get("src_kind", "device") != "device" or obs.get("dst_kind", "device") != "device":
            continue
        ends = tuple(sorted(((src_dev, src_port), (dst_dev, dst_port))))
        if ends in seen or (*ends[0], *ends[1]) in have:
            continue
        seen.add(ends)
        out.append({
            "src_device": ends[0][0],
            "src_port": ends[0][1],
            "dst_device": ends[1][0],
            "dst_port": ends[1][1],
        })
    return out


def _request(url: str, headers: dict[str, str]) -> dict:
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            raw = resp.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")[:300]
        raise RuntimeError(f"HTTP {exc.code} GET {url}: {body}") from exc


def _get_list(base: str, headers: dict[str, str], path: str, **params: Any) -> list[dict]:
    query = dict(params)
    query.setdefault("limit", 200)
    offset = 0
    out: list[dict] = []
    while True:
        query["offset"] = offset
        url = f"{base.rstrip('/')}/api/{path.lstrip('/')}?{urllib.parse.urlencode(query)}"
        page = _request(url, headers)
        results = page.get("results") or []
        out.extend(results)
        if not page.get("next") or not results:
            return out
        offset += len(results)


def _circuits_by_termination(terms: list[dict]) -> dict[int, dict[str, str]]:
    out = {}
    for term in terms:
        circ = term.get("circuit") if isinstance(term.get("circuit"), dict) else {}
        cid = circ.get("cid") or circ.get("display") or ""
        side = term.get("term_side") or ""
        if term.get("id") is not None and cid and side:
            out[term["id"]] = {"cid": cid, "side": side}
    return out


def _trace_paths(base: str, headers: dict[str, str], cables: list[dict]) -> list[list[list[dict]]]:
    """Trace only ends NetBox typed as a front or rear port."""
    targets: set[tuple[str, int]] = set()
    for cable in cables:
        for term in (cable.get("a_terminations") or []) + (cable.get("b_terminations") or []):
            kind = term.get("object_type") or ""
            if kind in PATCH_TYPES and term.get("object_id") is not None:
                collection = "front-ports" if kind == "dcim.frontport" else "rear-ports"
                targets.add((collection, int(term["object_id"])))
    traces = []
    for collection, object_id in sorted(targets):
        url = f"{base.rstrip('/')}/api/dcim/{collection}/{object_id}/trace/"
        try:
            body = _request(url, headers)
        except RuntimeError:
            continue
        if isinstance(body, list):
            traces.append(body)
    return traces


def fetch_edges(base: str, token: str) -> list[dict[str, Any]]:
    headers = {
        "Authorization": netbox_auth_header(token),
        "Accept": "application/json",
    }
    cables = _get_list(base, headers, "dcim/cables/")
    terms = _get_list(base, headers, "circuits/circuit-terminations/")
    traces = _trace_paths(base, headers, cables)
    return edges_from_netbox(cables, _circuits_by_termination(terms), traces)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read NetBox cables and traces as topology edges")
    parser.add_argument("--json", action="store_true", help="print the edge records as JSON")
    parser.add_argument("--url", default="", help="NetBox base URL. Defaults to NETBOX_HOST_URL / NETBOX_URL")
    args = parser.parse_args(argv)
    load_dotenv()
    import os
    base = args.url.strip() or netbox_url_for_host()
    token = os.environ.get("NETBOX_TOKEN", "").strip()
    if not token:
        print("NETBOX_TOKEN is not set", file=sys.stderr)
        return 2
    edges = fetch_edges(base, token)
    if args.json:
        print(json.dumps(edges, indent=2))
    else:
        print(f"edges={len(edges)}")
        for edge in edges:
            print(
                f"{edge['evidence']}\t{edge['src_device']}:{edge['src_port']}"
                f"\t{edge['dst_device']}:{edge['dst_port']}"
                f"\tcircuit={edge['circuit_id'] or '-'}"
                f"\tcomplete={edge['trace_complete']}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
