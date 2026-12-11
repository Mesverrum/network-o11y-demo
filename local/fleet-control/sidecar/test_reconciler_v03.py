"""Tests for reconciler v0.3. Run: python -m unittest -v test_reconciler_v03.py (from this folder)."""

import importlib.util
import json
import os
import pathlib
import sys
import tempfile
import unittest

os.environ.setdefault("FLEET_BASE", "https://example.invalid")
os.environ.setdefault("FLEET_INSTANCE_ID", "0")
os.environ.setdefault("FM_TOKEN", "test-token")

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import reconciler as R  # noqa: E402

GENERATOR = HERE.parents[2] / "local" / "scripts" / "generate-k8s-telemetry.py"

LIVE_SITES = {
    "srl-hq": {"cidrs": ["172.20.20.5", "172.20.20.9", "172.20.20.10"], "revision": 1,
               "metalisten_port": 9997, "trap_port": 1620, "discovery_threads": 4},
    "srl-branch1": {"cidrs": ["172.20.20.6"], "revision": 1,
                    "metalisten_port": 9999, "trap_port": 1621, "discovery_threads": 2},
    "srl-branch2": {"cidrs": ["172.20.20.3"], "revision": 1,
                    "metalisten_port": 9993, "trap_port": 1622, "discovery_threads": 2},
}
LIVE_LISTENERS = [
    {"name": "ktranslate-flow", "kind": "netflow", "port": 9995, "meta_port": 9996,
     "nf_source": "netflow9", "extra_args": ["--dns=127.0.0.1:53"]},
    {"name": "ktranslate-sflow", "kind": "sflow", "port": 6343, "meta_port": 9994,
     "nf_source": "sflow", "extra_args": ["--dns=127.0.0.1:53"]},
    {"name": "ktranslate-syslog", "kind": "syslog", "port": 1514, "meta_port": 9998, "extra_args": []},
]


def _listeners_valid():
    out = []
    for item in LIVE_LISTENERS:
        assert not R.validate_listener(item), item
        out.append(R.listener_json(item))
    return out


class Base(unittest.TestCase):
    def setUp(self):
        self._saved = {k: getattr(R, k) for k in (
            "STATE_DIR", "SECRETS_DIR", "GROUPS_DIR", "LISTENERS_JSON", "LIVE_GROUPS_DIR",
            "LIVE_LISTENERS_JSON", "APPLY_BACKEND", "K3S_APPLY_SCRIPT", "APPLY_COMMAND")}
        self.tmp = tempfile.TemporaryDirectory()
        root = pathlib.Path(self.tmp.name)
        self.state = root / "state"
        self.secrets = root / "secrets"
        self.groups = root / "groups"
        for d in (self.state, self.secrets, self.groups):
            d.mkdir()
        R.STATE_DIR = str(self.state)
        R.SECRETS_DIR = str(self.secrets)
        R.GROUPS_DIR = str(self.groups)
        R.LISTENERS_JSON = str(root / "listeners.json")
        R.LIVE_GROUPS_DIR = ""
        R.LIVE_LISTENERS_JSON = ""
        R.APPLY_BACKEND = "render"
        R.K3S_APPLY_SCRIPT = ""
        R.APPLY_COMMAND = ""
        self.ran = []
        # One active dict per test, like the long-running loop keeps across cycles.
        self.active = {"ktrans": "kentik/ktranslate:v2", "alloy": "grafana/alloy:v1.22.1", "failed": None}
        self._orig_run = R.run_shell
        R.run_shell = lambda cmd, extra=None: (self.ran.append((cmd, dict(extra or {}))) or
                                               {"ok": True, "exit": 0, "tail": ""})
        for site in LIVE_SITES:
            (self.secrets / f"{site}.env").write_text(
                "SNMP_V2_COMMUNITY=test-community\nSNMP_VERSION=v2c\n", encoding="utf-8")

    def tearDown(self):
        R.run_shell = self._orig_run
        for k, v in self._saved.items():
            setattr(R, k, v)
        self.tmp.cleanup()

    def cycle(self, sites=None, listeners=None, engine=None, prev=None, backend=None):
        if backend:
            R.APPLY_BACKEND = backend
        return R.reconcile_cycle(
            LIVE_SITES if sites is None else sites,
            LIVE_LISTENERS if listeners is None else listeners,
            {} if engine is None else engine, self.active, prev)


class SiteNames(Base):
    def test_dns_label_names(self):
        for ok in ("srl-hq", "srl-branch1", "a", "hq2"):
            self.assertTrue(R.NAME_RE.match(ok), ok)
        for bad in ("srl_hq", "SRL", "-srl", "srl-", "a" * 33):
            self.assertFalse(R.NAME_RE.match(bad), bad)


class Ports(Base):
    def test_resolve_needs_ports(self):
        spec = {"cidrs": ["172.20.20.5"], "revision": 1}
        _, errors = R.resolve_site("srl-hq", spec, {"SNMP_V2_COMMUNITY": "x"})
        self.assertTrue(any("METALISTEN_PORT" in e for e in errors))
        self.assertTrue(any("TRAP_PORT" in e for e in errors))

    def test_fleet_ports_win_over_local(self):
        spec = {"cidrs": ["172.20.20.5"], "revision": 1, "metalisten_port": 9997, "trap_port": 1620}
        values, errors = R.resolve_site("srl-hq", spec, {"METALISTEN_PORT": "1", "TRAP_PORT": "2"})
        self.assertEqual(errors, [])
        self.assertEqual(values["METALISTEN_PORT"], "9997")
        self.assertEqual(values["TRAP_PORT"], "1620")

    def test_live_layout_is_clean(self):
        self.assertEqual(R.port_conflicts(
            {"srl-hq": (9997, 1620), "srl-branch1": (9999, 1621), "srl-branch2": (9993, 1622)},
            _listeners_valid()), [])

    def test_collisions_and_reserved(self):
        dup = R.port_conflicts({"a": (9001, 1700), "b": (9002, 1700)}, [])
        self.assertTrue(any("udp/1700" in c for c in dup))
        clash = R.port_conflicts({"srl-hq": (9997, 1514)}, _listeners_valid())
        self.assertTrue(any("udp/1514" in c for c in clash))
        reserved = R.port_conflicts({"srl-hq": (9100, 1620)}, [])
        self.assertTrue(any("reserved" in c for c in reserved))


class Listeners(Base):
    def test_validation(self):
        bad_kind = {"name": "ktranslate-x", "kind": "snmp", "port": 1, "meta_port": 2}
        self.assertTrue(R.validate_listener(bad_kind))
        no_nf = {"name": "ktranslate-x", "kind": "netflow", "port": 9995, "meta_port": 9996}
        self.assertTrue(any("nf_source" in e for e in R.validate_listener(no_nf)))
        bad_name = {"name": "flow", "kind": "syslog", "port": 1514, "meta_port": 9998}
        self.assertTrue(any("ktranslate-" in e for e in R.validate_listener(bad_name)))
        high = {"name": "ktranslate-x", "kind": "syslog", "port": 70000, "meta_port": 9998}
        self.assertTrue(any("port" in e for e in R.validate_listener(high)))

    def test_generator_accepts_rendered_listeners(self):
        # Load the real generator loader and point it at a temp LOCAL.
        spec = importlib.util.spec_from_file_location("gen_k8s", GENERATOR)
        gen = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(gen)
        root = pathlib.Path(self.tmp.name)
        gen.LOCAL = root
        (root / "listeners.json").write_text(R.listeners_document(_listeners_valid()), encoding="utf-8")
        loaded = gen.load_listeners()
        self.assertEqual(sorted(x["name"] for x in loaded),
                         ["ktranslate-flow", "ktranslate-sflow", "ktranslate-syslog"])

    def test_disabled_listener_not_written(self):
        items = LIVE_LISTENERS + [dict(LIVE_LISTENERS[2], name="ktranslate-old", enabled=False)]
        _, enabled = R.reconcile_listeners(items)
        self.assertNotIn("ktranslate-old", [x["name"] for x in enabled])


class FailClosed(Base):
    def test_port_conflict_writes_nothing(self):
        sites = dict(LIVE_SITES)
        sites["srl-branch2"] = dict(LIVE_SITES["srl-branch2"], trap_port=1620)
        status, applied = self.cycle(sites=sites)
        self.assertEqual(status["status"], "blocked")
        self.assertEqual(status["hold"], "port_conflict")
        self.assertEqual(os.listdir(self.groups), [])
        self.assertFalse(os.path.exists(R.LISTENERS_JSON))
        self.assertIsNone(applied)

    def test_invalid_listener_holds_listeners_and_apply(self):
        bad = LIVE_LISTENERS + [{"name": "ktranslate-bad", "kind": "snmp", "port": 1, "meta_port": 2}]
        status, applied = self.cycle(listeners=bad, backend="k3s")
        self.assertEqual(status["listeners"]["ktranslate-bad"]["status"], "invalid")
        self.assertFalse(os.path.exists(R.LISTENERS_JSON))
        self.assertEqual(self.ran, [])
        self.assertIsNone(applied)

    def test_prune_removes_only_undeclared_managed_files(self):
        (self.groups / "old-site.env").write_text(R.MARK + "\nGROUP=old-site\n", encoding="utf-8")
        (self.groups / "hand-made.env").write_text("GROUP=hand-made\n", encoding="utf-8")
        self.cycle()
        self.assertFalse((self.groups / "old-site.env").exists())
        self.assertTrue((self.groups / "hand-made.env").exists())
        self.assertTrue((self.groups / "srl-hq.env").exists())


class Apply(Base):
    def test_render_backend_never_applies(self):
        R.APPLY_COMMAND = "echo should-not-run"
        status, applied = self.cycle(backend="render")
        self.assertEqual(self.ran, [])
        self.assertEqual(status["status"], "rendered")
        self.assertIsNone(applied)

    def test_first_cycle_without_live_dir_does_not_storm(self):
        R.K3S_APPLY_SCRIPT = str(HERE / "apply-k3s.sh")
        status, applied = self.cycle(backend="k3s")
        self.assertEqual(self.ran, [])
        self.assertEqual(status["status"], "ok")
        self.assertIsNotNone(applied)

    def test_live_drift_triggers_apply_with_changed_group(self):
        live = self.state / "live-groups"
        live.mkdir()
        (live / "srl-hq.env").write_text("GROUP=srl-hq\nTARGETS=172.20.20.5\n", encoding="utf-8")
        R.LIVE_GROUPS_DIR = str(live)
        R.K3S_APPLY_SCRIPT = str(HERE / "apply-k3s.sh")
        status, applied = self.cycle(backend="k3s")
        self.assertEqual(len(self.ran), 1)
        extra = self.ran[0][1]
        self.assertIn("srl-hq", extra["CHANGED_GROUPS"].split(","))
        self.assertIn("TARGETS", status["drift"]["srl-hq"]["changed_keys"])
        self.assertIsNotNone(applied)

    def test_same_dir_live_and_groups_cold_start_detects_missing_before_write(self):
        # Production sidecar.env sets LIVE_GROUPS_DIR == GROUPS_DIR and LIVE_LISTENERS_JSON == LISTENERS_JSON.
        # On a fresh host neither groups nor listeners exist yet; reconciler must detect drift BEFORE writing them.
        R.LIVE_GROUPS_DIR = R.GROUPS_DIR
        R.LIVE_LISTENERS_JSON = R.LISTENERS_JSON
        R.K3S_APPLY_SCRIPT = str(HERE / "apply-k3s.sh")
        status, applied = self.cycle(backend="k3s")
        self.assertEqual(len(self.ran), 1)
        extra = self.ran[0][1]
        self.assertEqual(sorted(extra["CHANGED_GROUPS"].split(",")), ["srl-branch1", "srl-branch2", "srl-hq"])
        self.assertEqual(extra["LISTENER_CHANGED"], "1")
        self.assertIsNotNone(applied)
        # Second cycle with baseline does NOT re-apply.
        self.ran.clear()
        status2, applied2 = self.cycle(backend="k3s", prev=applied)
        self.assertEqual(self.ran, [])
        self.assertEqual(status2["status"], "ok")

    def test_rescan_nonce_bump_triggers_rescan(self):
        R.K3S_APPLY_SCRIPT = str(HERE / "apply-k3s.sh")
        _, applied = self.cycle(backend="k3s")
        bumped = {k: dict(v) for k, v in LIVE_SITES.items()}
        bumped["srl-hq"]["rescan_nonce"] = 2
        self.ran.clear()
        self.cycle(sites=bumped, backend="k3s", prev=applied)
        self.assertEqual(len(self.ran), 1)
        self.assertEqual(self.ran[0][1]["RESCAN_GROUPS"], "srl-hq")

    def test_failed_apply_holds_until_change(self):
        R.K3S_APPLY_SCRIPT = str(HERE / "apply-k3s.sh")
        _, applied = self.cycle(backend="k3s")
        R.run_shell = lambda cmd, extra=None: (self.ran.append(1) or {"ok": False, "exit": 1, "tail": "boom"})
        bumped = {k: dict(v) for k, v in LIVE_SITES.items()}
        bumped["srl-hq"]["trap_port"] = 1700
        status, new = self.cycle(sites=bumped, backend="k3s", prev=applied)
        self.assertEqual(status["status"], "degraded")
        self.assertIsNone(new)
        self.assertEqual(len(self.ran), 1)
        # Same desired state again: no retry storm.
        status2, _ = self.cycle(sites=bumped, backend="k3s", prev=applied)
        self.assertEqual(len(self.ran), 1)
        self.assertEqual(status2["hold"], "apply_failed_awaiting_change")


class ImagesAndPermissions(Base):
    def test_docker_io_prefix_normalized_and_quay_allowed(self):
        self.active["ktrans"] = "docker.io/srl-local/ktranslate:oplog-fix"
        eng = {"ring": "default", "ktranslate_image": "srl-local/ktranslate:oplog-fix", "alloy_image": "grafana/alloy:v1.22.1"}
        status, _ = self.cycle(engine=eng)
        self.assertEqual(status["engine"]["policy_status"], "ok")
        self.assertEqual(self.ran, [])
        self.assertIsNone(R.validate_image("quay.io/kentik/ktranslate:latest"))
        self.assertEqual(R.compact_sites_status(status["sites"], applied_live=True),
                         "srl-branch1:applied@r1,srl-branch2:applied@r1,srl-hq:applied@r1")

    def test_secrets_written_when_changed_only(self):
        self.cycle()
        hq = self.groups / "srl-hq.env"
        self.assertTrue(hq.exists())
        if os.name != "nt":
            self.assertEqual(os.stat(hq).st_mode & 0o777, 0o600)
        self.assertFalse(R.write_if_changed(str(hq), hq.read_text(encoding="utf-8"), mode=0o600))


class RenderBare(Base):
    """Group files the lab reads are bare KEY=value; the generator uses split('=') + int()."""

    def test_render_is_bare_and_generator_parses_ports(self):
        text = R.render_group({"GROUP": "srl-hq", "TARGETS": "172.20.20.0/24", "METALISTEN_PORT": "9999", "TRAP_PORT": "1620"})
        for line in text.splitlines():
            if line.startswith("#") or "=" not in line:
                continue
            self.assertNotIn('"', line)
            self.assertNotIn("'", line)
        ports = {l.split("=", 1)[0]: int(l.split("=", 1)[1]) for l in text.splitlines() if l.startswith(("METALISTEN_PORT=", "TRAP_PORT="))}
        self.assertEqual(ports, {"METALISTEN_PORT": 9999, "TRAP_PORT": 1620})

    def test_unsafe_value_is_refused_without_printing_it(self):
        (self.secrets / "srl-hq.env").write_text(
            "SNMP_V2_COMMUNITY=two words here\nSNMP_VERSION=v2c\n", encoding="utf-8")
        results, rendered = R.reconcile_sites(LIVE_SITES)
        self.assertEqual(results["srl-hq"]["status"], "invalid")
        self.assertNotIn("srl-hq", rendered)
        self.assertNotIn("two words", json.dumps(results))
        self.assertIn("SNMP_V2_COMMUNITY", json.dumps(results["srl-hq"]["errors"]))
        self.assertEqual(results["srl-branch1"]["status"], "rendered")

    def test_plain_community_still_renders(self):
        self.assertEqual(R.unsafe_values({"SNMP_V2_COMMUNITY": "public", "TARGETS": "172.20.20.0/24,172.20.20.0/24"}), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
