"""Render the side-by-side report. Numbers come from run_bench.py; this file does not invent them."""

from __future__ import annotations


def _host_line(doc: dict) -> str:
    parts = []
    if doc.get("hostname"):
        parts.append(str(doc["hostname"]))
    if doc.get("cpu_count"):
        parts.append(f"{doc['cpu_count']} vCPU")
    if doc.get("mem_bytes"):
        parts.append(f"{doc['mem_bytes'] / (1024 ** 3):.0f} GiB")
    if doc.get("mode"):
        parts.append(f"mode {doc['mode']}")
    return "Host: " + ", ".join(parts) if parts else ""


def _preflight_line(doc: dict) -> str:
    gate = doc.get("preflight")
    if not gate:
        return "Smoke gate: not recorded"
    if gate.get("passed"):
        return "Smoke gate: passed. Every backend accepted and returned its test payload before the performance ramp."
    errors = "; ".join(gate.get("errors") or [])
    return "Smoke gate: failed. Performance ramp did not run. " + errors


def _fmt(value, digits=0):
    if value is None:
        return "n/a"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def _step_map(doc):
    found = {}
    for case in doc.get("cases", []):
        for step in case.get("steps", []):
            key = (step["signal"], case["profile"], step["rate"], case["stack"])
            found[key] = step
    return found


def _pair_lines(doc):
    steps = _step_map(doc)
    lines = []
    seen = []
    for case in doc.get("cases", []):
        for step in case.get("steps", []):
            key = (step["signal"], case["profile"], step["rate"])
            if key in seen:
                continue
            seen.append(key)
            vic = steps.get((*key, "victoria"))
            lgtm = steps.get((*key, "lgtm"))
            if not vic or not lgtm:
                continue
            lines.append((key, vic, lgtm))
    return lines


def render(doc: dict) -> str:
    lines = [
        "# LGTM vs Victoria bench",
        "",
        f"Run: {doc.get('when', 'unknown')}",
        _host_line(doc),
        "",
        _preflight_line(doc),
        "",
        "## What was held the same",
        "",
        doc.get("same", ""),
        "",
        "## Where the architectures cannot be the same",
        "",
        doc.get("differences", "").strip(),
        "",
        "## Results",
        "",
        "| Signal | Profile | Offered/s | Victoria accepted/s | LGTM accepted/s | Victoria p95 ms | LGTM p95 ms | Victoria cores | LGTM cores |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    pairs = _pair_lines(doc)
    if not pairs:
        lines.append("| none | | | | | | | | |")
        lines.append("")
        lines.append("No completed pair. Per-case notes below say which process did not come up.")
    for (signal, profile, rate), vic, lgtm in pairs:
        lines.append(
            "| {signal} | {profile} | {rate} | {va} | {la} | {vp} | {lp} | {vc} | {lc} |".format(
                signal=signal,
                profile=profile,
                rate=rate,
                va=_fmt(vic.get("achieved_per_s"), 0),
                la=_fmt(lgtm.get("achieved_per_s"), 0),
                vp=_fmt((vic.get("latency_ms") or {}).get("p95"), 1),
                lp=_fmt((lgtm.get("latency_ms") or {}).get("p95"), 1),
                vc=_fmt(vic.get("signal_cpu_cores_peak"), 2),
                lc=_fmt(lgtm.get("signal_cpu_cores_peak"), 2),
            )
        )
    lines += ["", "## How to read the durability claim", ""]
    lines.append(doc.get("reading", "").strip())
    lines += ["", "## Cases", ""]
    for case in doc.get("cases", []):
        lines.append(f"### {case['stack']} / {case['profile']}")
        lines.append("")
        if case.get("startup_error"):
            lines.append(f"Startup: {case['startup_error']}")
            lines.append("")
        disk = case.get("disk_bytes") or {}
        lines.append(
            f"Disk bytes after the case: replica A {_fmt(disk.get('a'))}, replica B {_fmt(disk.get('b'))}, replica C {_fmt(disk.get('c'))}."
        )
        if case.get("s3_bytes") is not None:
            lines.append(f"S3 bytes after the case: {_fmt(case.get('s3_bytes'))} across {_fmt(case.get('s3_objects'))} objects.")
        lines.append("")
        for step in case.get("steps", []):
            query = step.get("query") or {}
            lines.append(
                "- {signal} offered {rate}/s: accepted {ok}/{sent} ({achieved}/s), p95 {p95} ms, "
                "signal peak {cores} cores / {rss} MiB, client behind {behind}".format(
                    signal=step["signal"],
                    rate=step["rate"],
                    ok=step.get("ok"),
                    sent=step.get("sent"),
                    achieved=_fmt(step.get("achieved_per_s"), 0),
                    p95=_fmt((step.get("latency_ms") or {}).get("p95"), 1),
                    cores=_fmt(step.get("signal_cpu_cores_peak"), 2),
                    rss=_fmt((step.get("signal_rss_peak_bytes") or 0) / (1024 * 1024), 0),
                    behind=step.get("behind"),
                )
            )
            if step.get("first_error"):
                lines.append(f"  error: {step['first_error']}")
            if query:
                lines.append(f"  query: {query}")
        if case.get("log_tail"):
            lines += ["", "```", case["log_tail"].rstrip(), "```", ""]
        else:
            lines.append("")
    lines += ["## Images", ""]
    for key, value in sorted((doc.get("images") or {}).items()):
        lines.append(f"- `{key}` = `{value}`")
    lines.append("")
    return "\n".join(lines)
