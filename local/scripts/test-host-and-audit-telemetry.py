#!/usr/bin/env python3
"""Unit tests for host telemetry rendering, journal OTLP streaming, and audit emitters."""
from __future__ import annotations

import importlib.util
import json
import os
import py_compile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

LOCAL = Path(__file__).resolve().parents[1]


def load_mod(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestHostAndAuditTelemetry(unittest.TestCase):
    def test_scripts_have_lf_line_endings_and_compile(self) -> None:
        files = [
            LOCAL / "scripts" / "render-alloy-host.sh",
            LOCAL / "scripts" / "lab-journal-otlp.py",
            LOCAL / "scripts" / "lab-journal-otlp.service",
            LOCAL / "scripts" / "lab-telemetry-emit.py",
            LOCAL / "scripts" / "fault-rotation.py",
            LOCAL / "scripts" / "lab-circuit-fault.sh",
            LOCAL / "scripts" / "lab-fault-webhook.py",
            LOCAL / "scripts" / "workshop-inject-fault.sh",
            LOCAL / "scripts" / "join-fault.sh",
            LOCAL / "scripts" / "emit-events.sh",
            LOCAL / "scripts" / "events-loop.sh",
            LOCAL / "scripts" / "colocated-watch.sh",
            LOCAL / "scripts" / "colocated-telemetry-bringup.sh",
            LOCAL / "scripts" / "colocated-heal.sh",
            LOCAL / "scripts" / "colocated-ec2-bootstrap.sh",
            LOCAL / "scripts" / "alloy-ktranslate-parallel-colocated.sh",
            LOCAL / "scripts" / "alloy-cutover-colocated.sh",
            LOCAL / "scripts" / "sflow-config.sh",
            LOCAL / "scripts" / "write-compose-host-env.sh",
            LOCAL / "scripts" / "generate-k8s-telemetry.py",
        ]
        # .sh and .service files run on the Linux host as-is, so they stay LF
        # (.gitattributes forces LF for local/**/*.sh). Some older .py files are stored
        # CRLF in git; the colocated sync strips CR on copy, and py_compile accepts either.
        for path in files:
            raw = path.read_bytes()
            if path.suffix in (".sh", ".service"):
                self.assertNotIn(b"\r\n", raw, f"CRLF found in {path}")
            if path.suffix == ".py":
                py_compile.compile(str(path), doraise=True)

    def test_journal_filter_and_record(self) -> None:
        mod = load_mod("lab_journal_otlp", LOCAL / "scripts" / "lab-journal-otlp.py")
        self.assertTrue(mod.should_keep({"_SYSTEMD_UNIT": "fault-rotation.service", "MESSAGE": "ok"}))
        self.assertTrue(mod.should_keep({"SYSLOG_IDENTIFIER": "sudo", "MESSAGE": "root : TTY=pts/0"}))
        self.assertTrue(mod.should_keep({"_TRANSPORT": "kernel", "PRIORITY": "3", "MESSAGE": "something failed"}))
        self.assertTrue(mod.should_keep({"_TRANSPORT": "kernel", "PRIORITY": "6", "MESSAGE": "Out of memory: Killed process 123"}))
        self.assertFalse(mod.should_keep({"_TRANSPORT": "kernel", "PRIORITY": "6", "MESSAGE": "normal disk read"}))
        self.assertFalse(mod.should_keep({"_SYSTEMD_UNIT": "unrelated.service", "PRIORITY": "6", "MESSAGE": "noise"}))

        rec = mod.entry_to_record(
            {
                "__REALTIME_TIMESTAMP": "1733600000000000",
                "_SYSTEMD_UNIT": "lab-fault-webhook.service",
                "PRIORITY": "4",
                "MESSAGE": "401 GET /v1/circuits/WAN-HQ-BR2",
                "_PID": "4242",
                "_UID": "0",
            }
        )
        assert rec is not None
        self.assertEqual(rec["severityText"], "WARN")
        self.assertIn("[lab-fault-webhook.service]", rec["body"]["stringValue"])

        with tempfile.TemporaryDirectory() as td:
            cur = Path(td) / "cursor"
            cmd_no_cur = mod.build_journalctl_cmd(cur, follow=False)
            self.assertIn("--since", cmd_no_cur)
            mod.save_cursor(cur, "s=abc;i=123")
            cmd_with_cur = mod.build_journalctl_cmd(cur, follow=True)
            self.assertIn("--after-cursor", cmd_with_cur)
            self.assertIn("s=abc;i=123", cmd_with_cur)
            self.assertIn("--follow", cmd_with_cur)

    def test_telemetry_emitter_payload_and_nonfatal_outage(self) -> None:
        mod = load_mod("lab_telemetry_emit", LOCAL / "scripts" / "lab-telemetry-emit.py")
        captured: list[tuple[str, dict]] = []

        def fake_post(path: str, payload: dict) -> bool:
            captured.append((path, payload))
            return True

        with mock.patch.object(mod, "otlp_post", side_effect=fake_post):
            ok_log = mod.emit_log(
                service="lab-fault-automation",
                severity="WARN",
                event="circuit_fault",
                body="Disabled WAN-HQ-BR2",
                attrs={"circuit_id": "WAN-HQ-BR2", "device_name": "spine1", "interface": "ethernet-1/4", "actor": "fault-rotation"},
            )
            ok_state = mod.emit_fault_state(
                story="wan-hq-br2",
                phase="hold",
                summary="spine1 ethernet-1/4 admin-down",
                device_name="spine1",
                interface="ethernet-1/4",
                circuit_id="WAN-HQ-BR2",
                actor="fault-rotation",
                active=1.0,
            )
            ok_cnt = mod.emit_counter("lab.watchdog.action.total", {"target": "spine1", "action": "restart_snmp_server_mgmt"})

        self.assertTrue(ok_log and ok_state and ok_cnt)
        self.assertEqual([p for p, _ in captured], ["/v1/logs", "/v1/metrics", "/v1/metrics"])
        log_payload = captured[0][1]
        res_attrs = {a["key"]: next(iter(a["value"].values())) for a in log_payload["resourceLogs"][0]["resource"]["attributes"]}
        self.assertEqual(res_attrs["service.name"], "lab-fault-automation")
        state_metrics = [m["name"] for m in captured[1][1]["resourceMetrics"][0]["scopeMetrics"][0]["metrics"]]
        self.assertEqual(state_metrics, ["lab.scripted.fault.active", "lab.fault.rotation.story.info"])

        with mock.patch.dict(os.environ, {"ALLOY_OTLP_HTTP": "http://127.0.0.1:59999"}):
            self.assertFalse(mod.otlp_post("/v1/logs", {"resourceLogs": []}))

    def test_alloy_tmpl_and_merge_order(self) -> None:
        tmpl = (LOCAL / "templates" / "k8s" / "alloy.yaml.tmpl").read_text(encoding="utf-8")
        self.assertIn("path: /var/lib/alloy-lab", tmpl)
        self.assertIn("mountPath: /host/proc", tmpl)
        self.assertIn("mountPath: /host-state", tmpl)
        self.assertIn("mountPath: /host-var-log", tmpl)
        self.assertIn("containerPort: 4318", tmpl)

        gen_py = (LOCAL / "scripts" / "generate-k8s-telemetry.py").read_text(encoding="utf-8")
        trap_idx = gen_py.index("trap_path = LOCAL")
        host_idx = gen_py.index("host_path = LOCAL")
        self.assertGreater(host_idx, trap_idx, "host.generated.alloy must be appended after trap_path so topology glue splice preserves it")

        config_alloy = (LOCAL / "alloy" / "config.alloy").read_text(encoding="utf-8")
        self.assertIn("netbox.*", config_alloy)
        self.assertIn("orb-agent", config_alloy)
        self.assertIn("diode.*", config_alloy)
        self.assertIn("ansible-runner.*", config_alloy)
        self.assertNotIn("(alloy|gnmic|", config_alloy)


if __name__ == "__main__":
    unittest.main()
