#!/usr/bin/env python3
"""Stream key Linux systemd journals to Alloy OTLP/HTTP (:4318/v1/logs).

Pure Python stdlib (no CGo / promtail_journal_enabled dependency in Alloy).
Persists cursor in /var/lib/lab-journal-otlp/cursor so restarts never drop
or duplicate entries. On first run without a cursor, replays the last 2 hours
(capped at 300 entries).

Shipped units & sources:
  - Lab automation & services: fault-rotation, lab-fault-webhook,
    network-o11y-watch, network-o11y-fabric, network-o11y-telemetry,
    topology-exporter-glue, lab-journal-otlp
  - Runtime & access: docker, k3s, containerd, sshd, sudo, systemd
  - Kernel: warnings/errors (priority <= 4) or OOM / veth / netdev / link msgs

Usage:
  python3 local/scripts/lab-journal-otlp.py run
  python3 local/scripts/lab-journal-otlp.py once [--dry-run]
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import re
import select
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

LOCAL = Path(__file__).resolve().parents[1]
DEFAULT_STATE_DIR = Path(os.environ.get("LAB_JOURNAL_STATE_DIR", "/var/lib/lab-journal-otlp"))
UNITS = (
    "fault-rotation.service",
    "lab-fault-webhook.service",
    "lab-journal-otlp.service",
    "network-o11y-watch.service",
    "network-o11y-fabric.service",
    "network-o11y-telemetry.service",
    "topology-exporter-glue.service",
    "docker.service",
    "k3s.service",
    "containerd.service",
    "sshd.service",
)
IDENTIFIERS = ("sudo", "sshd", "systemd")
KERNEL_RE = re.compile(r"(oom|killed process|out of memory|veth|br-|netdev|conntrack|segfault|link is|carrier)", re.I)
PRIORITY_SEV = {
    "0": (21, "FATAL"),
    "1": (21, "FATAL"),
    "2": (19, "ERROR"),
    "3": (17, "ERROR"),
    "4": (13, "WARN"),
    "5": (10, "INFO"),
    "6": (9, "INFO"),
    "7": (5, "DEBUG"),
}

STOP = False


def load_dotenv() -> None:
    env_file = LOCAL / ".env"
    if not env_file.is_file():
        return
    for raw in env_file.read_text(encoding="utf-8").splitlines():
        s = raw.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, _, v = s.partition("=")
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def on_signal(signum: int, _frame: Any) -> None:
    global STOP
    STOP = True
    print(f"signal {signum}, stopping journal streamer", flush=True)


def _attr(key: str, value: Any) -> dict[str, Any]:
    if isinstance(value, bool):
        return {"key": key, "value": {"boolValue": value}}
    if isinstance(value, int):
        return {"key": key, "value": {"intValue": str(value)}}
    return {"key": key, "value": {"stringValue": str(value)}}


def resource_block() -> dict[str, Any]:
    host = env("KTRANS_HOST") or env("LAB_TESTER_ID") or socket.gethostname()
    return {
        "attributes": [
            _attr("service.name", "host-journal"),
            _attr("service.namespace", "network-o11y-demo"),
            _attr("deployment.host", host),
            _attr("host.name", socket.gethostname()),
            _attr("deployment.environment", "lab"),
            _attr("collector", "systemd-journal"),
        ]
    }


def decode_message(raw_msg: Any) -> str:
    if isinstance(raw_msg, str):
        return raw_msg
    if isinstance(raw_msg, list):
        try:
            return bytes(int(b) & 0xFF for b in raw_msg).decode("utf-8", errors="replace")
        except (TypeError, ValueError):
            return str(raw_msg)
    return str(raw_msg or "")


def should_keep(entry: dict[str, Any]) -> bool:
    unit = str(entry.get("_SYSTEMD_UNIT") or "")
    ident = str(entry.get("SYSLOG_IDENTIFIER") or "")
    transport = str(entry.get("_TRANSPORT") or "")
    if unit in UNITS or ident in IDENTIFIERS:
        return True
    if transport == "kernel":
        prio = str(entry.get("PRIORITY") or "6")
        if prio in {"0", "1", "2", "3", "4"}:
            return True
        msg = decode_message(entry.get("MESSAGE"))
        return bool(KERNEL_RE.search(msg))
    return False


def entry_to_record(entry: dict[str, Any]) -> dict[str, Any] | None:
    if not should_keep(entry):
        return None
    msg = decode_message(entry.get("MESSAGE")).strip()
    if not msg:
        return None
    rt_us_raw = entry.get("__REALTIME_TIMESTAMP")
    try:
        ts_ns = int(rt_us_raw) * 1000
    except (TypeError, ValueError):
        ts_ns = int(time.time() * 1e9)
    prio = str(entry.get("PRIORITY") or "6")
    sev_num, sev_text = PRIORITY_SEV.get(prio, (9, "INFO"))
    unit = str(entry.get("_SYSTEMD_UNIT") or "")
    ident = str(entry.get("SYSLOG_IDENTIFIER") or entry.get("_COMM") or entry.get("_TRANSPORT") or "systemd")
    tag = unit or ident
    attrs = {
        "systemd_unit": unit,
        "syslog_identifier": ident,
        "priority": prio,
        "transport": entry.get("_TRANSPORT"),
        "pid": entry.get("_PID"),
        "uid": entry.get("_UID"),
        "comm": entry.get("_COMM"),
        "exe": entry.get("_EXE"),
        "cmdline": str(entry.get("_CMDLINE") or "")[:400],
        "unit_invocation_id": entry.get("_SYSTEMD_INVOCATION_ID"),
    }
    return {
        "timeUnixNano": str(ts_ns),
        "observedTimeUnixNano": str(int(time.time() * 1e9)),
        "severityNumber": sev_num,
        "severityText": sev_text,
        "body": {"stringValue": f"[{tag}] {msg}"},
        "attributes": [_attr(k, v) for k, v in attrs.items() if v not in (None, "")],
    }


def post_logs(records: list[dict[str, Any]], dry_run: bool = False) -> bool:
    if not records:
        return True
    if dry_run:
        for r in records[:5]:
            print(r["body"]["stringValue"], flush=True)
        print(f"(dry-run: {len(records)} records)", flush=True)
        return True
    base = env("ALLOY_OTLP_HTTP", "http://127.0.0.1:4318").rstrip("/")
    payload = {
        "resourceLogs": [
            {
                "resource": resource_block(),
                "scopeLogs": [{"scope": {"name": "network-o11y-demo/lab-journal-otlp"}, "logRecords": records}],
            }
        ]
    }
    req = urllib.request.Request(
        f"{base}/v1/logs",
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            resp.read()
        return True
    except (urllib.error.URLError, OSError) as exc:
        print(f"WARN: OTLP journal post failed: {exc}", file=sys.stderr, flush=True)
        return False


def build_journalctl_cmd(cursor_file: Path, follow: bool) -> list[str]:
    cmd = ["journalctl", "--no-pager", "--output=json"]
    if follow:
        cmd.append("--follow")
    cursor = cursor_file.read_text(encoding="utf-8").strip() if cursor_file.is_file() else ""
    if cursor:
        cmd.extend(["--after-cursor", cursor])
    else:
        cmd.extend(["--since", env("LAB_JOURNAL_INITIAL_SINCE", "-2 hours"), "--lines", env("LAB_JOURNAL_INITIAL_LINES", "300")])
    # OR-groups in journalctl syntax using '+'
    matches: list[list[str]] = []
    for u in UNITS:
        matches.append([f"_SYSTEMD_UNIT={u}"])
    for ident in IDENTIFIERS:
        matches.append([f"SYSLOG_IDENTIFIER={ident}"])
    matches.append(["_TRANSPORT=kernel"])
    for idx, term in enumerate(matches):
        if idx > 0:
            cmd.append("+")
        cmd.extend(term)
    return cmd


def save_cursor(cursor_file: Path, cursor: str) -> None:
    if not cursor:
        return
    cursor_file.parent.mkdir(parents=True, exist_ok=True)
    tmp = cursor_file.with_suffix(".tmp")
    tmp.write_text(cursor + "\n", encoding="utf-8")
    tmp.replace(cursor_file)


def run_once(state_dir: Path, dry_run: bool) -> int:
    cursor_file = state_dir / "cursor"
    cmd = build_journalctl_cmd(cursor_file, follow=False)
    proc = subprocess.run(cmd, text=True, encoding="utf-8", errors="replace", capture_output=True, check=False)
    if proc.returncode != 0:
        print(f"WARN: journalctl exited {proc.returncode}: {proc.stderr[:500]}", file=sys.stderr)
        return proc.returncode
    records: list[dict[str, Any]] = []
    last_cursor = ""
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        if entry.get("__CURSOR"):
            last_cursor = str(entry["__CURSOR"])
        rec = entry_to_record(entry)
        if rec:
            records.append(rec)
    ok = True
    for i in range(0, len(records), 50):
        if not post_logs(records[i : i + 50], dry_run=dry_run):
            ok = False
            break
    if ok and last_cursor and not dry_run:
        save_cursor(cursor_file, last_cursor)
    return 0 if ok else 1


def run_follow(state_dir: Path, dry_run: bool) -> int:
    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    cursor_file = state_dir / "cursor"
    pending_batches: collections.deque[tuple[list[dict[str, Any]], str]] = collections.deque(maxlen=500)
    backoff = 1.0
    next_retry = 0.0

    while not STOP:
        cmd = build_journalctl_cmd(cursor_file, follow=True)
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        assert proc.stdout is not None
        buf: list[dict[str, Any]] = []
        buf_cursor = ""
        last_flush = time.time()

        def flush_current() -> None:
            nonlocal buf, buf_cursor
            if buf or buf_cursor:
                pending_batches.append((buf, buf_cursor))
                buf = []
                buf_cursor = ""

        def drain_pending() -> None:
            nonlocal backoff, next_retry
            now = time.time()
            if not pending_batches or now < next_retry:
                return
            while pending_batches and not STOP:
                recs, cur = pending_batches[0]
                if post_logs(recs, dry_run=dry_run):
                    pending_batches.popleft()
                    if cur and not dry_run:
                        save_cursor(cursor_file, cur)
                    backoff = 1.0
                else:
                    next_retry = time.time() + backoff
                    backoff = min(30.0, backoff * 2.0)
                    break

        try:
            while not STOP:
                rlist, _, _ = select.select([proc.stdout], [], [], 1.0)
                if rlist:
                    line = proc.stdout.readline()
                    if not line:
                        break
                    line = line.strip()
                    if line:
                        try:
                            entry = json.loads(line)
                            if entry.get("__CURSOR"):
                                buf_cursor = str(entry["__CURSOR"])
                            rec = entry_to_record(entry)
                            if rec:
                                buf.append(rec)
                        except json.JSONDecodeError:
                            pass
                now = time.time()
                if len(buf) >= 50 or (buf and now - last_flush >= 1.5) or (buf_cursor and now - last_flush >= 10.0):
                    flush_current()
                    last_flush = now
                drain_pending()
        finally:
            flush_current()
            drain_pending()
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
        if not STOP:
            time.sleep(2.0)
    return 0


def main() -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", nargs="?", default="run", choices=("run", "once"))
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--state-dir", default=str(DEFAULT_STATE_DIR))
    args = parser.parse_args()
    state_dir = Path(args.state_dir)
    if args.action == "once":
        return run_once(state_dir, dry_run=args.dry_run)
    return run_follow(state_dir, dry_run=args.dry_run)


if __name__ == "__main__":
    raise SystemExit(main())
