#!/usr/bin/env python3
"""Rotate the lab's scripted faults so only one story is active.

Order, then a clear gap, then the next story. events-loop (real flaps plus the
synthetic trap suite) runs only during its own slot. The Ansible auto loop is
stopped on start so it cannot stack a second bad change on this schedule.

  python3 scripts/fault-rotation.py run       # foreground (systemd)
  python3 scripts/fault-rotation.py status
  python3 scripts/fault-rotation.py clear     # put the fabric back, do not schedule

Hold seconds (env): FAULT_HOLD_EVENTS (720), FAULT_HOLD_WORKSHOP (480),
FAULT_HOLD_WAN (480), FAULT_HOLD_IFACE (420), FAULT_HOLD_BGP (420),
FAULT_HOLD_CLI (480), FAULT_HOLD_JOIN (480), FAULT_GAP_SEC (120).

Stop fault-rotation before a live workshop hunt. SIGTERM clears the active story.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATE_DIR = ROOT / "state"
STATE_FILE = STATE_DIR / "fault-rotation.json"
PID_FILE = STATE_DIR / "fault-rotation.pid"
LOG_FILE = STATE_DIR / "fault-rotation.log"
EMIT_SCRIPT = ROOT / "scripts" / "lab-telemetry-emit.py"
ANSIBLE_STATE = STATE_DIR / "ansible-demo.json"
ANSIBLE_IMAGE = os.environ.get("ANSIBLE_RUNNER_IMAGE", "srl-local/ansible-runner")

STOP = False

STORY_META = {
    "events": ("", "", ""),
    "workshop": ("leaf1", "ethernet-1/1", ""),
    "wan-hq-br1": ("spine1", "ethernet-1/3", "WAN-HQ-BR1"),
    "wan-hq-br2": ("spine1", "ethernet-1/4", "WAN-HQ-BR2"),
    "iface-typo": ("leaf-br2", "ethernet-1/1", ""),
    "bgp-peer-as": ("leaf-br1", "", ""),
    "cli-edit": ("leaf2", "ethernet-1/49", ""),
    "join-fault": ("client1", "eth1", ""),
}


def log(msg: str) -> None:
    line = f"[{datetime.now().astimezone().isoformat(timespec='seconds')}] {msg}"
    print(line, flush=True)
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        with LOG_FILE.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError as exc:
        print(f"WARN: log write failed: {exc}", file=sys.stderr, flush=True)


def hold_sec(name: str, default: int) -> int:
    raw = os.environ.get(name, str(default))
    try:
        value = int(raw)
    except ValueError:
        log(f"WARN: {name}={raw!r} is not an int, using {default}")
        return default
    return max(30, value)


def stories() -> list[dict]:
    wan = hold_sec("FAULT_HOLD_WAN", 480)
    return [
        {"id": "events", "hold": hold_sec("FAULT_HOLD_EVENTS", 720), "summary": "5s flaps + synthetic traps"},
        {"id": "workshop", "hold": hold_sec("FAULT_HOLD_WORKSHOP", 480), "summary": "leaf1 ethernet-1/1 admin-down"},
        {"id": "wan-hq-br1", "hold": wan, "summary": "spine1 ethernet-1/3 (WAN-HQ-BR1) admin-down"},
        {"id": "wan-hq-br2", "hold": wan, "summary": "spine1 ethernet-1/4 (WAN-HQ-BR2) admin-down"},
        {"id": "iface-typo", "hold": hold_sec("FAULT_HOLD_IFACE", 420), "summary": "Ansible shuts leaf-br2 ethernet-1/1"},
        {"id": "bgp-peer-as", "hold": hold_sec("FAULT_HOLD_BGP", 420), "summary": "Ansible sets leaf-br1 peer-as 202"},
        {"id": "cli-edit", "hold": hold_sec("FAULT_HOLD_CLI", 480), "summary": "CLI rewrites leaf2 ethernet-1/49 description"},
        {"id": "join-fault", "hold": hold_sec("FAULT_HOLD_JOIN", 480), "summary": "tc netem on client1 eth1"},
    ]


def write_state(**fields: object) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    payload = {"updated": datetime.now(timezone.utc).isoformat(timespec="seconds"), **fields}
    STATE_FILE.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def read_state() -> dict:
    if not STATE_FILE.is_file():
        return {}
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}


def base_env() -> dict[str, str]:
    env = os.environ.copy()
    env["LAB_FABRIC_PROFILE"] = "colocated"
    env["COLLECTOR_RUNTIME"] = env.get("COLLECTOR_RUNTIME") or "k3s"
    env.setdefault("KUBECONFIG", "/etc/rancher/k3s/k3s.yaml")
    env["LAB_ACTOR"] = "fault-rotation"
    return env


def emit_telemetry(subcmd: str, *args: str) -> None:
    if not EMIT_SCRIPT.is_file():
        return
    try:
        subprocess.run(
            [sys.executable, str(EMIT_SCRIPT), subcmd, *args],
            cwd=str(ROOT),
            env=base_env(),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            timeout=10,
            check=False,
        )
    except (subprocess.TimeoutExpired, OSError):
        pass


def emit_story_state(story_id: str, phase: str, summary: str = "") -> None:
    dev, iface, cid = STORY_META.get(story_id, ("", "", ""))
    active = "1" if story_id and phase in {"apply", "hold"} else "0"
    emit_telemetry(
        "fault-state",
        "--story", story_id,
        "--phase", phase,
        "--summary", summary,
        "--device", dev,
        "--interface", iface,
        "--circuit-id", cid,
        "--actor", "fault-rotation",
        "--active", active,
    )


def emit_story_log(story_id: str, phase: str, severity: str, body: str) -> None:
    dev, iface, cid = STORY_META.get(story_id, ("", "", ""))
    emit_telemetry(
        "log",
        "--service", "lab-fault-automation",
        "--severity", severity,
        "--event", "fault_rotation_phase",
        "--story", story_id,
        "--device", dev,
        "--interface", iface,
        "--circuit-id", cid,
        "--actor", "fault-rotation",
        "--action", phase,
        "--result", "ok" if severity != "ERROR" else "failed",
        "--body", body,
    )


def run(args: list[str], timeout: int, extra_env: dict[str, str] | None = None) -> int:
    env = base_env()
    if extra_env:
        env.update(extra_env)
    log("run " + " ".join(args))
    try:
        proc = subprocess.run(
            args,
            cwd=str(ROOT),
            env=env,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        log(f"WARN: timed out after {timeout}s: {' '.join(args)}")
        return 124
    if proc.returncode != 0:
        log(f"WARN: exit {proc.returncode}: {' '.join(args)}")
    return proc.returncode


def sh(script: str, *args: str, timeout: int = 180, extra_env: dict[str, str] | None = None) -> int:
    return run(["bash", str(ROOT / "scripts" / script), *args], timeout, extra_env)


def ansible_outstanding() -> tuple[dict | None, dict | None]:
    if not ANSIBLE_STATE.is_file():
        return None, None
    try:
        data = json.loads(ANSIBLE_STATE.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None, None
    return data.get("active_bad") or None, data.get("active_manual") or None


def ansible_ready() -> bool:
    proc = subprocess.run(
        ["docker", "image", "inspect", ANSIBLE_IMAGE],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    return proc.returncode == 0


def on_signal(signum: int, _frame: object) -> None:
    global STOP
    STOP = True
    log(f"signal {signum}, will clear the active story and exit")


def sleep_until(deadline: float, story_id: str, phase: str, summary: str = "") -> None:
    while time.time() < deadline:
        if STOP:
            return
        remaining = int(deadline - time.time())
        write_state(story=story_id, phase=phase, seconds_left=remaining, stop=False)
        emit_story_state(story_id, phase, summary)
        time.sleep(min(15, max(1, remaining)))


def apply_story(story_id: str, hold: int) -> bool:
    if story_id == "events":
        return sh(
            "events-loop.sh",
            "start",
            timeout=180,
            extra_env={"LAB_AUTO_SYNTHETIC_TRAPS": "1", "EMIT_INTERVAL_SEC": "300", "TRAPS_INTERVAL_SEC": "180"},
        ) == 0
    if story_id == "workshop":
        sh("events-loop.sh", "stop", timeout=60)
        return sh("workshop-inject-fault.sh", "start", timeout=180) == 0
    if story_id == "wan-hq-br1":
        sh("events-loop.sh", "stop", timeout=60)
        return sh("lab-circuit-fault.sh", "disable", "WAN-HQ-BR1", timeout=180) == 0
    if story_id == "wan-hq-br2":
        sh("events-loop.sh", "stop", timeout=60)
        return sh("lab-circuit-fault.sh", "disable", "WAN-HQ-BR2", timeout=180) == 0
    if story_id in {"iface-typo", "bgp-peer-as", "cli-edit"}:
        sh("events-loop.sh", "stop", timeout=60)
        sh("ansible-demo.sh", "loop-stop", timeout=60)
        if not ansible_ready():
            log(f"skip {story_id}: runner image {ANSIBLE_IMAGE} is missing (ansible-demo.sh prep)")
            return False
        if story_id == "cli-edit":
            rc = sh("ansible-demo.sh", "manual", str(hold), timeout=600)
        else:
            variant = "iface_typo" if story_id == "iface-typo" else "bgp_peer_as"
            rc = sh("ansible-demo.sh", "bad", variant, str(hold), timeout=600)
        if rc == 0:
            sh("ansible-demo.sh", "drift", timeout=600)
        return rc == 0
    if story_id == "join-fault":
        sh("events-loop.sh", "stop", timeout=60)
        return sh("join-fault.sh", "start", timeout=180) == 0
    log(f"unknown story {story_id}")
    return False


def clear_story(story_id: str) -> None:
    if story_id == "events":
        sh("events-loop.sh", "stop", timeout=60)
    elif story_id == "workshop":
        sh("workshop-inject-fault.sh", "stop", timeout=180)
    elif story_id == "wan-hq-br1":
        sh("lab-circuit-fault.sh", "enable", "WAN-HQ-BR1", timeout=180)
    elif story_id == "wan-hq-br2":
        sh("lab-circuit-fault.sh", "enable", "WAN-HQ-BR2", timeout=180)
    elif story_id in {"iface-typo", "bgp-peer-as"}:
        bad, _manual = ansible_outstanding()
        if bad:
            sh("ansible-demo.sh", "remediate", timeout=600)
        else:
            log("no outstanding Ansible bad change to remediate")
    elif story_id == "cli-edit":
        _bad, manual = ansible_outstanding()
        if manual:
            sh("ansible-demo.sh", "restore", timeout=600)
        else:
            log("no outstanding CLI edit to restore")
    elif story_id == "join-fault":
        sh("join-fault.sh", "stop", timeout=180)


def clear_all(phase: str = "clear") -> None:
    log("clearing every scripted fault")
    sh("events-loop.sh", "stop", timeout=60)
    sh("workshop-inject-fault.sh", "stop", timeout=180)
    sh("lab-circuit-fault.sh", "enable", "WAN-HQ-BR1", timeout=180)
    sh("lab-circuit-fault.sh", "enable", "WAN-HQ-BR2", timeout=180)
    sh("join-fault.sh", "stop", timeout=180)
    bad, manual = ansible_outstanding()
    if bad:
        sh("ansible-demo.sh", "remediate", timeout=600)
    if manual:
        sh("ansible-demo.sh", "restore", timeout=600)
    write_state(story="", phase=phase, seconds_left=0, stop=phase == "shutdown")
    emit_story_state("", phase, "all scripted faults cleared")
    emit_story_log("", phase, "INFO", f"cleared every scripted fault ({phase})")


def do_run() -> int:
    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    PID_FILE.write_text(str(os.getpid()) + "\n", encoding="utf-8")
    gap = hold_sec("FAULT_GAP_SEC", 120)
    plan = stories()
    prior = read_state()
    index = int(prior.get("next_index") or 0) % len(plan)
    log("fault rotation start, next story " + plan[index]["id"])
    sh("ansible-demo.sh", "loop-stop", timeout=60)
    clear_all("startup")
    try:
        while not STOP:
            story = plan[index]
            story_id = str(story["id"])
            hold = int(story["hold"])
            log(f"apply {story_id} for {hold}s ({story['summary']})")
            write_state(story=story_id, phase="apply", seconds_left=hold, summary=story["summary"], next_index=index)
            emit_story_state(story_id, "apply", str(story["summary"]))
            emit_story_log(story_id, "apply", "WARN", f"fault-rotation applying {story_id} for {hold}s ({story['summary']})")
            ok = apply_story(story_id, hold)
            if ok and not STOP:
                log(f"hold {story_id} {hold}s")
                emit_story_log(story_id, "hold", "WARN", f"fault-rotation holding {story_id} for {hold}s ({story['summary']})")
                sleep_until(time.time() + hold, story_id, "hold", str(story["summary"]))
            elif not ok:
                log(f"apply failed for {story_id}, clearing and moving on")
                emit_story_log(story_id, "apply_failed", "ERROR", f"fault-rotation apply failed for {story_id}")
            log(f"clear {story_id}")
            write_state(story=story_id, phase="clear", seconds_left=0, summary=story["summary"], next_index=(index + 1) % len(plan))
            emit_story_state(story_id, "clear", str(story["summary"]))
            clear_story(story_id)
            emit_story_log(story_id, "clear", "INFO", f"fault-rotation cleared {story_id} ({story['summary']})")
            index = (index + 1) % len(plan)
            write_state(story="", phase="gap", seconds_left=gap, next_index=index)
            emit_story_state("", "gap", f"clear gap before {plan[index]['id']}")
            if STOP:
                break
            log(f"gap {gap}s, next {plan[index]['id']}")
            sleep_until(time.time() + gap, "", "gap", f"next {plan[index]['id']}")
    finally:
        if STOP:
            active = str(read_state().get("story") or "")
            if active:
                clear_story(active)
            clear_all("shutdown")
        try:
            PID_FILE.unlink()
        except OSError:
            pass
    log("fault rotation stopped")
    return 0


def do_status() -> int:
    state = read_state()
    running = PID_FILE.is_file()
    pid = PID_FILE.read_text(encoding="utf-8").strip() if running else ""
    alive = False
    if pid.isdigit():
        try:
            os.kill(int(pid), 0)
            alive = True
        except OSError:
            alive = False
    print(f"fault-rotation: {'running' if alive else 'stopped'} pid={pid or '-'}")
    if state:
        print(
            "  story={story} phase={phase} seconds_left={seconds_left} next_index={next_index}".format(
                story=state.get("story") or "-",
                phase=state.get("phase") or "-",
                seconds_left=state.get("seconds_left", "-"),
                next_index=state.get("next_index", "-"),
            )
        )
        if state.get("summary"):
            print(f"  summary={state['summary']}")
        print(f"  updated={state.get('updated')}")
    else:
        print("  no state file")
    print(f"  log: {LOG_FILE}")
    return 0


def main() -> int:
    action = sys.argv[1] if len(sys.argv) > 1 else "status"
    if action == "run":
        return do_run()
    if action == "status":
        return do_status()
    if action == "clear":
        clear_all()
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
