#!/usr/bin/env python3
"""Run every SQL-expression panel on a stack and test it with each input query emptied.

Why: a PromQL-only audit cannot see sse.sql errors (missing columns, undefined variables).
See .cursor/rules/dashboard-audit-sql-expressions.mdc.

For each dashboard, pull the live v2 manifest, find panels whose queries include a
`__expr__` SQL expression, then POST the chain to /api/ds/query (through `gcx api`):
  - baseline: every input as written, variables substituted with sample values
  - one variant per input query, with that input replaced by an empty result

An expression "passes" a variant when its result has no error. Zero rows is reported, not failed.

Usage:
  python local/scripts/audit-dashboard-sql.py [--context networko11ydev] [--folder fxgv9q]
         [--uid UID ...] [--json out.json] [--workers 6]
Requires `gcx` on PATH with the context logged in. Python stdlib only.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

BUILTINS = {"__rate_interval": "5m", "__range": "1h", "__interval": "1m", "__auto": "1m", "__interval_ms": "60000",
            "__range_s": "3600", "__range_ms": "3600000"}
# sample values for variables; anything not listed becomes ".*"
SAMPLES = {"instance": "leaf1", "datasource": "grafanacloud-prom", "interface_name": ".*"}
EMPTY_PROM = "vector(0) > 1"
EMPTY_LOKI = '{service_name="__audit_no_such_service__"}'


def gcx(*args, data_file=None):
    cmd = ["gcx", "--context", CTX, *args]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    out = "\n".join(l for l in r.stdout.splitlines() if not l.startswith('{"class":"hint"'))
    return r.returncode, out, r.stderr


def get_json(*args):
    rc, out, err = gcx(*args)
    if rc != 0:
        raise RuntimeError(f"gcx {' '.join(args)} failed: {(err + out)[-300:]}")
    return json.loads(out)


def substitute(text, extra=None):
    values = dict(BUILTINS)
    values.update(extra or {})

    def sub_braced(m):
        name = m.group(1)
        return values.get(name, SAMPLES.get(name, "__none__" if m.group(2) else ".*"))

    text = re.sub(r"\$\{(\w+)(?::(\w+))?\}", sub_braced, text)
    return re.sub(r"\$(\w+)", lambda m: values.get(m.group(1), SAMPLES.get(m.group(1), ".*")), text)


def collect_variables(spec):
    """Dashboard-level variables plus variables defined on tabs/rows (TabsLayoutTab.spec.variables)."""
    found = {}

    def walk(o, scope):
        if isinstance(o, dict):
            if o.get("kind", "").endswith("Variable") and "name" in o.get("spec", {}):
                found.setdefault(o["spec"]["name"], scope)
            for k, v in o.items():
                walk(v, scope)
        elif isinstance(o, list):
            for v in o:
                walk(v, scope)

    walk(spec.get("variables", []), "dashboard")

    def tabs(layout, title=None):
        if not isinstance(layout, dict):
            return
        spec_ = layout.get("spec", {})
        for t in spec_.get("tabs", []):
            ts = t["spec"]
            walk(ts.get("variables", []), "tab:" + str(ts.get("title")))
            tabs(ts.get("layout"), ts.get("title"))
        for row in spec_.get("rows", []):
            rs = row["spec"]
            walk(rs.get("variables", []), "row:" + str(rs.get("title")))
            tabs(rs.get("layout"))

    tabs(spec.get("layout"))
    return found


def referenced_variables(elements):
    """Variables referenced in query text only (markdown content and descriptions mention $value etc.)."""
    texts = []
    for el in elements.values():
        for q in el["spec"].get("data", {}).get("spec", {}).get("queries", []):
            qs = q["spec"]["query"]["spec"]
            texts += [str(qs.get(k, "")) for k in ("expr", "expression", "query", "rawSql", "url")]
    s = "\n".join(texts)
    names = set(re.findall(r"\$\{(\w+)(?::\w+)?\}", s)) | set(re.findall(r"\$(\w+)", s))
    return {n for n in names if not n.startswith("__") and not n.isdigit()}


def datasource_uids():
    out = {}
    for ds in get_json("api", "/api/datasources", "-o", "json"):
        out.setdefault(ds["type"], []).append(ds)
    pick = {}
    for t, items in out.items():
        preferred = [d for d in items if d["uid"] in ("grafanacloud-prom", "grafanacloud-logs")]
        pick[t] = (preferred or [d for d in items if d.get("isDefault")] or items)[0]["uid"]
    return pick


FALLBACK_RE = re.compile(r"\bor\s+(?:on\(\)\s+)?(label_replace\(.*vector\(0\).*)$", re.S)


def fallback_only(expr):
    """What this input returns when its real data is empty: the trailing
    `or [on()] label_replace(... vector(0) ...)` placeholder alone. None when the input has no such fallback,
    in which case the caller uses a plain empty result (no columns), the failing case."""
    m = FALLBACK_RE.search(expr.strip())
    return m.group(1) if m else None


def build_body(queries, ds_pick, empty_ref=None):
    body = {"from": "now-1h", "to": "now", "queries": []}
    for q in queries:
        ref = q["spec"]["refId"]
        group = q["spec"]["query"]["group"]
        qs = dict(q["spec"]["query"]["spec"])
        if group == "__expr__":
            if "expression" in qs:
                qs["expression"] = substitute(qs["expression"])
            body["queries"].append({"refId": ref, "datasource": {"type": "__expr__", "uid": "__expr__"}, **qs})
            continue
        qs["expr"] = substitute(qs.get("expr", ""))
        if group == "prometheus":
            qs.update({"format": "table", "instant": True, "range": False})
            if ref == empty_ref:
                qs["expr"] = fallback_only(qs["expr"]) or EMPTY_PROM
        elif group == "loki":
            qs.update({"queryType": "instant"})
            if ref == empty_ref:
                qs["expr"] = EMPTY_LOKI
        body["queries"].append({"refId": ref, "datasource": {"type": group, "uid": ds_pick.get(group, "")}, "hide": True, **qs})
    return body


def extract_results(out, err):
    """/api/ds/query returns HTTP 400 when an expression fails. gcx wraps that body in an error blob
    ({"error":{"details":"HTTP 400: {...}"}}); unwrap it so the per-refId error text is available."""
    for text in (out, "\n".join(l for l in err.splitlines() if not l.startswith('{"class":"hint"'))):
        text = text.strip()
        if not text.startswith("{"):
            continue
        try:
            j = json.loads(text)
        except ValueError:
            continue
        if "results" in j:
            return j["results"]
        details = (j.get("error") or {}).get("details", "")
        m = re.search(r"HTTP \d+: (\{.*\})\s*$", details, re.S)
        if m:
            try:
                return json.loads(m.group(1)).get("results")
            except ValueError:
                pass
    return None


def run_body(body):
    fd, path = tempfile.mkstemp(suffix=".json", prefix="auditsql_")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(body, f, ensure_ascii=False)
    try:
        rc, out, err = gcx("api", "/api/ds/query", "-X", "POST", "-H", "Content-Type: application/json", "-d", "@" + path, "-o", "json")
    finally:
        os.unlink(path)
    res = extract_results(out, err)
    if res is None:
        return {"error": ("HTTP/parse failure: " + (out + err)[-300:]).replace("\n", " "), "rows": None, "fields": []}
    sql_refs = [q["refId"] for q in body["queries"] if q["datasource"]["type"] == "__expr__"]
    errors, rows, fields = [], None, []
    for ref in sql_refs:
        r = res.get(ref, {})
        if r.get("error"):
            errors.append(f"[{ref}] {r['error']}")
        frames = r.get("frames") or []
        if frames:
            fields = [f["name"] for f in frames[0]["schema"]["fields"]]
            vals = frames[0]["data"]["values"]
            rows = len(vals[0]) if vals else 0
    return {"error": " | ".join(errors) or None, "rows": rows, "fields": fields}


def short(err):
    if not err:
        return ""
    m = re.search(r'(column "[^"]+"[^.\n]*|table "[^"]+" does not have column "[^"]+")', err)
    return (m.group(1) if m else err)[:150]


def main():
    global CTX
    ap = argparse.ArgumentParser()
    ap.add_argument("--context", default="networko11ydev")
    ap.add_argument("--folder", default="fxgv9q")
    ap.add_argument("--uid", nargs="*")
    ap.add_argument("--json")
    ap.add_argument("--workers", type=int, default=6)
    a = ap.parse_args()
    CTX = a.context

    ds_pick = datasource_uids()
    if a.uid:
        uids = a.uid
    else:
        found = get_json("api", f"/api/search?type=dash-db&limit=5000&folderUIDs={a.folder}", "-o", "json")
        uids = sorted(d["uid"] for d in found)
    print(f"context={CTX} dashboards={len(uids)} datasources={ds_pick}")

    jobs, report = [], []
    for uid in uids:
        d = get_json("--agent", "dashboards", "get", uid, "-o", "json")
        spec = d["spec"]
        defined = collect_variables(spec)
        undefined = sorted(v for v in referenced_variables(spec.get("elements", {})) if v not in defined)
        entry = {"uid": uid, "title": spec.get("title"), "generation": d["metadata"].get("generation"),
                 "undefined_variables": undefined, "panels": []}
        report.append(entry)
        for key, el in spec.get("elements", {}).items():
            queries = el["spec"].get("data", {}).get("spec", {}).get("queries", [])
            if not any(q["spec"]["query"]["group"] == "__expr__" for q in queries):
                continue
            inputs = [q["spec"]["refId"] for q in queries if q["spec"]["query"]["group"] != "__expr__"]
            p = {"panel": key, "title": el["spec"].get("title"), "inputs": inputs, "variants": {}}
            entry["panels"].append(p)
            for variant in [None] + inputs:
                jobs.append((p, variant, build_body(queries, ds_pick, empty_ref=variant)))

    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        results = list(ex.map(lambda j: run_body(j[2]), jobs))
    for (p, variant, _), res in zip(jobs, results):
        p["variants"]["as-is" if variant is None else f"empty {variant}"] = res

    failing = 0
    for entry in report:
        print(f"\n== {entry['title']} ({entry['uid']}, gen {entry['generation']})  undefined variables: {entry['undefined_variables'] or 'none'}")
        for p in entry["panels"]:
            bad = {k: v for k, v in p["variants"].items() if v["error"]}
            base = p["variants"]["as-is"]
            status = "OK " if not bad else "FAIL"
            if bad:
                failing += 1
            print(f"  {status} {p['panel']:<10} {str(p['title'])[:46]:<46} as-is rows={base['rows']}"
                  + (f"  ERR {short(base['error'])}" if base["error"] else ""))
            for k, v in bad.items():
                if k != "as-is":
                    print(f"        {k}: {short(v['error'])}")
    print(f"\npanels failing in at least one variant: {failing}; undefined-variable dashboards: "
          f"{sum(1 for e in report if e['undefined_variables'])}")
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=1)
        print("wrote", a.json)
    return 1 if failing else 0


CTX = "networko11ydev"
if __name__ == "__main__":
    sys.exit(main())
