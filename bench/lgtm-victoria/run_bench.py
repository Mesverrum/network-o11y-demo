#!/usr/bin/env python3
"""Run Victoria and LGTM on one host, one stack at a time.

This process does not start the network lab. It only talks to Docker, the
local data disks, and the bench bucket named in /etc/stack-bench/env.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import report

ROOT = Path(__file__).resolve().parent
DATA_A = Path(os.environ.get("DATA_A", "/var/lib/stack-bench/a"))
DATA_B = Path(os.environ.get("DATA_B", "/var/lib/stack-bench/b"))
DATA_C = Path(os.environ.get("DATA_C", "/var/lib/stack-bench/c"))
CONFIG = Path(os.environ.get("CONFIG_DIR", "/var/lib/stack-bench/config"))

STEPS = {
    "smoke": {
        "series": 500,
        "metrics": [(2000, 10)],
        "logs": [(200, 10)],
        "traces": [(40, 10)],
    },
    "quick": {
        "series": 5000,
        "metrics": [(5000, 20), (20000, 20), (50000, 20)],
        "logs": [(1000, 20), (5000, 20), (15000, 20)],
        "traces": [(100, 20), (400, 20), (1000, 20)],
    },
}

CASES = [
    {
        "stack": "victoria",
        "profile": "baseline",
        "file": "compose/victoria-baseline.yml",
        "project": "sb-victoria",
        "health": {
            "metrics": ["http://127.0.0.1:8480/health", "http://127.0.0.1:8481/health"],
            "logs": ["http://127.0.0.1:9428/health"],
            "traces": ["http://127.0.0.1:10428/health"],
        },
        "ingest": {
            "metrics": "http://vminsert:8480/insert/0/prometheus/api/v1/write",
            "logs": "http://vl:9428/insert/opentelemetry/v1/logs",
            "traces": "http://vt:10428/insert/opentelemetry/v1/traces",
        },
        "prom": "http://127.0.0.1:8481/select/0/prometheus/api/v1/query",
        "logsql": [("a", "http://127.0.0.1:9428/select/logsql/query")],
        "victoria_trace": [("a", "http://127.0.0.1:10428")],
    },
    {
        "stack": "victoria",
        "profile": "typical",
        "file": "compose/victoria-durable.yml",
        "project": "sb-victoria",
        "health": {
            "metrics": ["http://127.0.0.1:8480/health", "http://127.0.0.1:8481/health"],
            "logs": ["http://127.0.0.1:9428/health", "http://127.0.0.1:19428/health", "http://127.0.0.1:29428/health", "http://127.0.0.1:9429/health"],
            "traces": ["http://127.0.0.1:10428/health", "http://127.0.0.1:20428/health", "http://127.0.0.1:30428/health", "http://127.0.0.1:10429/health"],
        },
        "ingest": {
            "metrics": "http://vminsert:8480/insert/0/prometheus/api/v1/write",
            "logs": "http://vlagent:9429/insert/opentelemetry/v1/logs",
            "traces": "http://vtagent:10429/insert/opentelemetry/v1/traces",
        },
        "prom": "http://127.0.0.1:8481/select/0/prometheus/api/v1/query",
        "logsql": [
            ("a", "http://127.0.0.1:9428/select/logsql/query"),
            ("b", "http://127.0.0.1:19428/select/logsql/query"),
            ("c", "http://127.0.0.1:29428/select/logsql/query"),
        ],
        "victoria_trace": [
            ("a", "http://127.0.0.1:10428"),
            ("b", "http://127.0.0.1:20428"),
            ("c", "http://127.0.0.1:30428"),
        ],
    },
    {
        "stack": "lgtm",
        "profile": "baseline",
        "file": "compose/lgtm-baseline.yml",
        "project": "sb-lgtm",
        "health": {
            "metrics": ["http://127.0.0.1:9009/ready"],
            "logs": ["http://127.0.0.1:3100/ready"],
            "traces": ["http://127.0.0.1:3200/ready"],
        },
        "ingest": {
            "metrics": "http://mimir:9009/api/v1/push",
            "logs": "http://loki:3100/otlp/v1/logs",
            "traces": "http://tempo:4318/v1/traces",
        },
        "prom": "http://127.0.0.1:9009/prometheus/api/v1/query",
        "loki": "http://127.0.0.1:3100",
        "tempo": "http://127.0.0.1:3200",
    },
    {
        "stack": "lgtm",
        "profile": "typical",
        "file": "compose/lgtm-durable.yml",
        "project": "sb-lgtm",
        "health": {
            "metrics": ["http://127.0.0.1:9009/ready"],
            "logs": ["http://127.0.0.1:3100/ready", "http://127.0.0.1:13100/ready"],
            "traces": ["http://127.0.0.1:3200/ready"],
        },
        "ingest": {
            "metrics": "http://mimir-a:9009/api/v1/push",
            "logs": "http://loki-write-a:3100/otlp/v1/logs",
            "traces": "http://tempo:4318/v1/traces",
        },
        "prom": "http://127.0.0.1:9009/prometheus/api/v1/query",
        "loki": "http://127.0.0.1:3100",
        "tempo": "http://127.0.0.1:3200",
    },
]


def load_env_file(path: Path) -> dict:
    found = {}
    if not path.exists():
        return found
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        found[key.strip()] = value.strip()
    return found


def host_env() -> dict:
    found = {}
    path = Path("/etc/stack-bench/env")
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if "=" in line:
                key, value = line.split("=", 1)
                found[key.strip()] = value.strip()
    return found


def mem_bytes() -> int | None:
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("MemTotal:"):
                return int(line.split()[1]) * 1024
    except OSError:
        return None
    return None


def compose(file_name: str, *args: str, check: bool = False) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["DATA_A"] = str(DATA_A)
    env["DATA_B"] = str(DATA_B)
    env["DATA_C"] = str(DATA_C)
    env["CONFIG_DIR"] = str(CONFIG)
    cmd = [
        "docker",
        "compose",
        "--env-file",
        str(ROOT / "images.env"),
        "-f",
        str(ROOT / file_name),
        *args,
    ]
    return subprocess.run(cmd, env=env, text=True, capture_output=True, check=check)


def down_all() -> None:
    for case in CASES:
        compose(case["file"], "down", "--remove-orphans")


def wipe(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    for child in path.iterdir():
        if child.is_dir():
            shutil.rmtree(child, ignore_errors=True)
        else:
            child.unlink(missing_ok=True)


def du(path: Path) -> int:
    total = 0
    if not path.exists():
        return 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return total


def s3(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["aws", *args], text=True, capture_output=True)


def empty_bucket(bucket: str, region: str) -> None:
    if not bucket:
        return
    s3("s3", "rm", f"s3://{bucket}", "--recursive", "--region", region)


def s3_usage(bucket: str, region: str) -> tuple[int | None, int | None, str]:
    if not bucket:
        return None, None, "no bucket"
    token = None
    total = 0
    count = 0
    for _ in range(20):
        cmd = ["s3api", "list-objects-v2", "--bucket", bucket, "--region", region, "--max-keys", "1000", "--output", "json"]
        if token:
            cmd += ["--continuation-token", token]
        proc = s3(*cmd)
        if proc.returncode != 0:
            return None, None, (proc.stderr or proc.stdout)[-500:]
        payload = json.loads(proc.stdout or "{}")
        for item in payload.get("Contents") or []:
            total += int(item.get("Size") or 0)
            count += 1
        if not payload.get("IsTruncated"):
            return total, count, ""
        token = payload.get("NextContinuationToken")
        if not token:
            return total, count, "truncated without a token"
    return total, count, "stopped after 20 pages"


def render_configs(bucket: str, region: str) -> None:
    CONFIG.mkdir(parents=True, exist_ok=True)
    for name in ("mimir-baseline.yaml", "loki-baseline.yaml", "tempo-baseline.yaml"):
        text = (ROOT / "config" / name).read_text(encoding="utf-8")
        (CONFIG / name).write_text(text, encoding="utf-8")
    mimir = (ROOT / "config" / "mimir-durable.yaml.tmpl").read_text(encoding="utf-8")
    mimir = mimir.replace("__BUCKET__", bucket).replace("__REGION__", region)
    (CONFIG / "mimir-a.yaml").write_text(mimir.replace("__ADDR__", "mimir-a"), encoding="utf-8")
    (CONFIG / "mimir-b.yaml").write_text(mimir.replace("__ADDR__", "mimir-b"), encoding="utf-8")
    (CONFIG / "mimir-c.yaml").write_text(mimir.replace("__ADDR__", "mimir-c"), encoding="utf-8")
    for src, dest in (
        ("loki-durable.yaml.tmpl", "loki-durable.yaml"),
        ("tempo-durable.yaml.tmpl", "tempo-durable.yaml"),
    ):
        text = (ROOT / "config" / src).read_text(encoding="utf-8")
        text = text.replace("__BUCKET__", bucket).replace("__REGION__", region)
        (CONFIG / dest).write_text(text, encoding="utf-8")


def http_ok(url: str) -> str:
    try:
        with urllib.request.urlopen(url, timeout=3) as resp:
            if resp.status >= 400:
                return f"{url} HTTP {resp.status}"
            return ""
    except Exception as exc:  # noqa: BLE001 - health checks report every failure mode
        return f"{url} {exc.__class__.__name__}"


def wait_urls(urls: list[str], timeout: int = 150) -> str:
    deadline = time.time() + timeout
    last = "not started"
    while time.time() < deadline:
        bad = [item for item in (http_ok(url) for url in urls) if item]
        if not bad:
            return ""
        last = "; ".join(bad)
        time.sleep(2)
    return last


def signal_of(name: str) -> str:
    parts = set(name.split("-"))
    if parts & {"vminsert", "vmselect", "vmstorage", "mimir"}:
        return "metrics"
    if parts & {"vl", "vlagent", "loki"}:
        return "logs"
    if parts & {"vt", "vtagent", "tempo"}:
        return "traces"
    return "other"


def parse_cpu(text: str) -> float:
    try:
        return float(text.replace("%", "").strip() or "0")
    except ValueError:
        return 0.0


def parse_bytes(text: str) -> float:
    raw = text.strip().split("/")[0].strip().replace(" ", "")
    units = (
        ("GiB", 1024**3),
        ("MiB", 1024**2),
        ("KiB", 1024),
        ("GB", 1000**3),
        ("MB", 1000**2),
        ("kB", 1000),
        ("B", 1),
    )
    for suffix, scale in units:
        if raw.endswith(suffix):
            try:
                return float(raw[: -len(suffix)]) * scale
            except ValueError:
                return 0.0
    return 0.0


class Stats:
    def __init__(self, project: str):
        self.project = project
        self.rows: list[dict] = []
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=5)

    def _loop(self) -> None:
        while not self._stop.is_set():
            proc = subprocess.run(
                ["docker", "stats", "--no-stream", "--format", "{{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}"],
                text=True,
                capture_output=True,
            )
            now = time.time()
            for line in (proc.stdout or "").splitlines():
                parts = line.split("\t")
                if len(parts) != 3 or not parts[0].startswith(self.project):
                    continue
                self.rows.append(
                    {
                        "t": now,
                        "name": parts[0],
                        "signal": signal_of(parts[0]),
                        "cpu": parse_cpu(parts[1]),
                        "rss": parse_bytes(parts[2]),
                    }
                )
            self._stop.wait(2)

    def summary(self, signal: str) -> dict:
        chosen = [row for row in self.rows if row["signal"] == signal]
        if not chosen:
            return {"signal_cpu_cores_peak": None, "signal_rss_peak_bytes": None, "stack_cpu_cores_peak": None}
        by_time: dict[float, list[dict]] = {}
        for row in self.rows:
            by_time.setdefault(row["t"], []).append(row)
        signal_cpu = []
        signal_rss = []
        stack_cpu = []
        for group in by_time.values():
            sig = [row for row in group if row["signal"] == signal]
            signal_cpu.append(sum(row["cpu"] for row in sig) / 100.0)
            signal_rss.append(sum(row["rss"] for row in sig))
            stack_cpu.append(sum(row["cpu"] for row in group) / 100.0)
        return {
            "signal_cpu_cores_peak": round(max(signal_cpu or [0]), 3),
            "signal_rss_peak_bytes": int(max(signal_rss or [0])),
            "stack_cpu_cores_peak": round(max(stack_cpu or [0]), 3),
        }


def run_generator(project: str, kind: str, url: str, rate: int, seconds: int, series: int, wave: str) -> dict:
    cmd = [
        "docker",
        "run",
        "--rm",
        "--network",
        f"{project}_default",
        "stackbench-generator",
        "-kind",
        kind,
        "-url",
        url,
        "-rate",
        str(rate),
        "-seconds",
        str(seconds),
        "-series",
        str(series),
        "-wave",
        wave,
    ]
    proc = subprocess.run(cmd, text=True, capture_output=True)
    text = proc.stdout or ""
    start = text.find("{")
    if start < 0:
        return {
            "sent": 0,
            "ok": 0,
            "failed": 0,
            "achieved_per_s": 0,
            "latency_ms": {},
            "behind": 0,
            "first_error": (proc.stderr or "generator produced no JSON")[-800:],
            "trace_ids": [],
        }
    try:
        payload = json.loads(text[start:])
    except json.JSONDecodeError as exc:
        payload = {"sent": 0, "ok": 0, "first_error": f"bad generator JSON: {exc}"}
    if proc.returncode != 0 and not payload.get("first_error"):
        payload["first_error"] = (proc.stderr or "")[-800:]
    return payload


def get_json(url: str) -> tuple[int, dict | str]:
    try:
        with urllib.request.urlopen(url, timeout=20) as resp:
            body = resp.read(20000).decode("utf-8", errors="replace")
            try:
                return resp.status, json.loads(body)
            except json.JSONDecodeError:
                return resp.status, body[:500]
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(500).decode("utf-8", errors="replace")
    except Exception as exc:  # noqa: BLE001
        return 0, str(exc)


def post_form(url: str, query: str, **fields: str) -> tuple[int, str]:
    data = urllib.parse.urlencode({"query": query, **fields}).encode()
    req = urllib.request.Request(url, data=data)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, resp.read(2000).decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(500).decode("utf-8", errors="replace")
    except Exception as exc:  # noqa: BLE001
        return 0, str(exc)


def vector_value(payload: dict | str):
    if not isinstance(payload, dict):
        return None
    data = payload.get("data") or {}
    if data.get("resultType") == "scalar":
        try:
            return float(data["result"][1])
        except (KeyError, IndexError, TypeError, ValueError):
            return None
    result = data.get("result") or []
    if not result:
        return None
    try:
        return float(result[0]["value"][1])
    except (KeyError, IndexError, TypeError, ValueError):
        return None


def victoria_count(body: str) -> float | None:
    for line in body.splitlines():
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        for key in ("n", "count(*)"):
            try:
                return float(row[key])
            except (KeyError, TypeError, ValueError):
                pass
    return None


def query_step(case: dict, signal: str, wave: str, trace_ids: list[str], expected: int) -> dict:
    found: dict = {}
    if signal == "metrics" and case.get("prom"):
        expr = f'sum(count_over_time(bench_up{{wave="{wave}"}}[30m]))'
        cardinality = f'count(bench_up{{wave="{wave}"}})'
        for _ in range(15):
            status, payload = get_json(case["prom"] + "?" + urllib.parse.urlencode({"query": expr}))
            found["samples_status"] = status
            found["samples"] = vector_value(payload)
            status, payload = get_json(case["prom"] + "?" + urllib.parse.urlencode({"query": cardinality}))
            found["series_status"] = status
            found["series"] = vector_value(payload)
            if found["samples"] is not None and found["series"] is not None:
                break
            time.sleep(2)
        if not isinstance(payload, dict):
            found["raw"] = str(payload)[:300]
    elif signal == "logs":
        if case.get("loki"):
            expr = f'sum(count_over_time({{service_name="bench"}} |= "wave={wave}"[30m]))'
            for _ in range(15):
                status, payload = get_json(case["loki"] + "/loki/api/v1/query?" + urllib.parse.urlencode({"query": expr}))
                found["loki_status"] = status
                found["loki_count"] = vector_value(payload)
                if found["loki_count"] is not None and found["loki_count"] >= expected:
                    break
                time.sleep(2)
            if found["loki_count"] is None:
                found["loki_raw"] = str(payload)[:300]
        for name, url in case.get("logsql") or []:
            for _ in range(15):
                status, body = post_form(
                    url,
                    f'"wave={wave}" | stats count() as n',
                    disable_latency_offset="true",
                )
                if victoria_count(body) is not None and victoria_count(body) >= expected:
                    break
                time.sleep(2)
            found[f"victoria_{name}_status"] = status
            found[f"victoria_{name}"] = body[:300]
            found[f"victoria_{name}_count"] = victoria_count(body)
    elif signal == "traces":
        for name, url in (case.get("victoria_trace") or []) if trace_ids else []:
            status, payload = (0, "")
            for _ in range(15):
                status, payload = get_json(url + "/select/tempo/api/traces/" + trace_ids[0])
                size = len(json.dumps(payload)) if not isinstance(payload, str) else len(payload)
                if status == 200 and size > 100:
                    break
                time.sleep(2)
            found[f"victoria_{name}_status"] = status
            found[f"victoria_{name}_bytes"] = len(json.dumps(payload)) if not isinstance(payload, str) else len(payload)
            if status != 200:
                found[f"victoria_{name}_error"] = str(payload)[:300]
        if case.get("tempo") and trace_ids:
            status, payload = (0, "")
            for _ in range(15):
                status, payload = get_json(case["tempo"] + "/api/traces/" + trace_ids[0])
                size = len(json.dumps(payload)) if not isinstance(payload, str) else len(payload)
                if status == 200 and size > 100:
                    break
                time.sleep(2)
            found["tempo_trace_status"] = status
            found["tempo_trace_bytes"] = len(json.dumps(payload)) if not isinstance(payload, str) else len(payload)
    return found


def log_tail(file_name: str) -> str:
    proc = compose(file_name, "logs", "--tail", "40")
    text = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
    return text[-4000:]


def build_generator() -> None:
    subprocess.run(["docker", "build", "-t", "stackbench-generator", str(ROOT / "generator")], check=True)


def run_case(case: dict, mode: str, bucket: str, region: str) -> dict:
    plan = STEPS[mode]
    result = {
        "stack": case["stack"],
        "profile": case["profile"],
        "startup_error": "",
        "disk_bytes": {},
        "s3_bytes": None,
        "s3_objects": None,
        "steps": [],
    }
    print(f"== {case['stack']} {case['profile']}", flush=True)
    down_all()
    wipe(DATA_A)
    wipe(DATA_B)
    wipe(DATA_C)
    if case["stack"] == "lgtm":
        empty_bucket(bucket, region)
    up = compose(case["file"], "up", "-d", "--remove-orphans")
    if up.returncode != 0:
        blob = ((up.stderr or "") + "\n" + (up.stdout or "")).strip()
        result["startup_error"] = blob[:1200]
        result["log_tail"] = log_tail(case["file"])
        down_all()
        return result
    for signal, rates in (("metrics", plan["metrics"]), ("logs", plan["logs"]), ("traces", plan["traces"])):
        health = wait_urls(case["health"][signal], timeout=180 if signal == "metrics" else 120)
        if health:
            result["steps"].append(
                {
                    "signal": signal,
                    "rate": rates[0][0],
                    "sent": 0,
                    "ok": 0,
                    "achieved_per_s": 0,
                    "latency_ms": {},
                    "behind": 0,
                    "first_error": "health: " + health,
                    "query": {},
                }
            )
            continue
        for index, (rate, seconds) in enumerate(rates):
            wave = f"{case['stack'][:1]}{case['profile'][:1]}{signal[:1]}{index}"
            stats = Stats(case["project"])
            stats.start()
            generated = run_generator(
                case["project"],
                signal,
                case["ingest"][signal],
                rate,
                seconds,
                plan["series"],
                wave,
            )
            query = query_step(case, signal, wave, generated.get("trace_ids") or [], generated.get("ok", 0))
            stats.stop()
            step = {
                "signal": signal,
                "rate": rate,
                "seconds": seconds,
                "wave": wave,
                "sent": generated.get("sent", 0),
                "ok": generated.get("ok", 0),
                "failed": generated.get("failed", 0),
                "achieved_per_s": generated.get("achieved_per_s", 0),
                "latency_ms": generated.get("latency_ms") or {},
                "behind": generated.get("behind", 0),
                "status": generated.get("status") or {},
                "first_error": generated.get("first_error") or "",
                "query": query,
            }
            step.update(stats.summary(signal))
            result["steps"].append(step)
            print(
                f"  {signal} {rate}/s accepted {step['ok']}/{step['sent']} p95 {(step['latency_ms'] or {}).get('p95')}",
                flush=True,
            )
            if step["ok"] == 0:
                break
    result["disk_bytes"] = {"a": du(DATA_A), "b": du(DATA_B), "c": du(DATA_C)}
    if case["stack"] == "lgtm" and case["profile"] == "typical":
        total, count, err = s3_usage(bucket, region)
        result["s3_bytes"] = total
        result["s3_objects"] = count
        if err:
            result["s3_error"] = err
    failed = result["startup_error"] or any(step.get("ok") == 0 for step in result["steps"])
    if failed:
        result["log_tail"] = log_tail(case["file"])
    down_all()
    return result


def preflight_errors(cases: list[dict]) -> list[str]:
    errors = []
    for case in cases:
        label = f"{case['stack']}/{case['profile']}"
        if case.get("startup_error"):
            errors.append(f"{label}: compose startup failed")
            continue
        steps = {step["signal"]: step for step in case.get("steps", [])}
        for signal in ("metrics", "logs", "traces"):
            step = steps.get(signal)
            if not step:
                errors.append(f"{label}/{signal}: no smoke step")
                continue
            if step.get("ok", 0) <= 0 or step.get("failed", 0) > 0:
                errors.append(f"{label}/{signal}: ingest failed")
                continue
            query = step.get("query") or {}
            if signal == "metrics":
                if query.get("samples_status") != 200 or not query.get("samples"):
                    errors.append(f"{label}/metrics: ingested samples were not queryable")
                if query.get("series_status") != 200 or not query.get("series"):
                    errors.append(f"{label}/metrics: metric series were not queryable")
            elif signal == "logs" and case["stack"] == "lgtm":
                if query.get("loki_status") != 200 or (query.get("loki_count") or 0) < step["ok"]:
                    errors.append(f"{label}/logs: ingested logs were not queryable")
            elif signal == "logs":
                counts = [value for key, value in query.items() if key.endswith("_count")]
                expected = 3 if case["profile"] == "typical" else 1
                if len(counts) != expected or any((value or 0) < step["ok"] for value in counts):
                    errors.append(f"{label}/logs: not all {expected} VictoriaLogs copies were queryable")
            elif signal == "traces" and case["stack"] == "lgtm":
                if query.get("tempo_trace_status") != 200 or (query.get("tempo_trace_bytes") or 0) <= 100:
                    errors.append(f"{label}/traces: trace ID was not queryable")
            else:
                statuses = [value for key, value in query.items() if key.endswith("_status")]
                sizes = [value for key, value in query.items() if key.endswith("_bytes")]
                expected = 3 if case["profile"] == "typical" else 1
                if (
                    len(statuses) != expected
                    or any(value != 200 for value in statuses)
                    or len(sizes) != expected
                    or any(value <= 100 for value in sizes)
                ):
                    errors.append(f"{label}/traces: not all {expected} VictoriaTraces copies were queryable")
    return errors


def reading() -> str:
    return (
        "A pair is comparable only when both stacks accepted that offered rate. "
        "Accepted/s is successful ingest responses times the batch size, divided by wall time. "
        "p95 is the generator's HTTP latency, so it includes the client. "
        "Cores are the peak sum of Docker CPU for the containers of that signal; 1.00 is one host core. "
        "If client behind is high, the generator could not offer the full rate and the number is not a backend ceiling. "
        "Baseline is replication factor 1, one local copy. Typical is replication factor 3, which is Mimir's documented default. "
        "On a typical Victoria run, disks A, B, and C should all grow. A near-zero disk means that copy was not written. Baseline only uses disk A. "
        "Mimir acks a write at quorum (2 of 3). vminsert waits until all 3 vmstorage nodes accept. That latency gap is product behavior. "
        "S3 bytes are the whole typical LGTM bucket after metrics, logs, and traces, not one signal. Near zero means blocks had not flushed yet; recent samples can still be in the ingester WAL. "
        "This host is one availability zone. Three local disks die with the instance. S3 survives after the block flush. Tempo in this bench is still one process plus S3, not replication factor 3."
    )


def same_text(mode: str) -> str:
    plan = STEPS[mode]
    return (
        f"One EC2 runs one stack at a time. Mode `{mode}` uses the same offered rates, "
        f"the same {plan['series']} metric series, the same generator, and 7 day retention. "
        "The three data disks are the same gp3 size, IOPS, and throughput. "
        "Logs use the same OTLP protobuf body, traces use the same OTLP JSON body, and metrics use the same Prometheus remote-write protobuf. "
        "Nothing from the network lab is running on this instance."
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=sorted(STEPS), default="quick")
    parser.add_argument("--out", default="/var/lib/stack-bench/results/latest")
    args = parser.parse_args()
    env = host_env()
    bucket = env.get("BENCH_BUCKET", "")
    region = env.get("AWS_REGION", "us-east-1")
    images = load_env_file(ROOT / "images.env")
    render_configs(bucket, region)
    print(f"building generator on {socket.gethostname()}", flush=True)
    build_generator()
    out = Path(args.out)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    doc = {
        "when": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "hostname": socket.gethostname(),
        "cpu_count": os.cpu_count(),
        "mem_bytes": mem_bytes(),
        "mode": args.mode,
        "bucket": bucket,
        "region": region,
        "images": images,
        "same": same_text(args.mode),
        "differences": (ROOT / "DIFFERENCES.md").read_text(encoding="utf-8"),
        "reading": reading(),
        "cases": [],
    }
    exit_code = 0
    try:
        if args.mode == "quick":
            print("== smoke gate: every backend must ingest and query", flush=True)
            preflight = [run_case(case, "smoke", bucket, region) for case in CASES]
            errors = preflight_errors(preflight)
            doc["preflight"] = {"passed": not errors, "errors": errors, "cases": preflight}
            if errors:
                doc["mode"] = "preflight-failed"
                doc["cases"] = preflight
                print("smoke gate failed; performance ramp will not run", flush=True)
                for error in errors:
                    print(f"  {error}", flush=True)
                exit_code = 2
            else:
                print("smoke gate passed; starting performance ramp", flush=True)
                for case in CASES:
                    doc["cases"].append(run_case(case, "quick", bucket, region))
        else:
            doc["cases"] = [run_case(case, "smoke", bucket, region) for case in CASES]
            errors = preflight_errors(doc["cases"])
            doc["preflight"] = {"passed": not errors, "errors": errors}
            if errors:
                exit_code = 2
    finally:
        down_all()
        (out / "report.json").write_text(json.dumps(doc, indent=2), encoding="utf-8")
        (out / "report.md").write_text(report.render(doc), encoding="utf-8")
        if bucket:
            s3("s3", "sync", str(out), f"s3://{bucket}/results/latest/", "--region", region)
    print(f"wrote {out / 'report.md'}", flush=True)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
