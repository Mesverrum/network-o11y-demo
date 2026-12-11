import unittest

import report
import run_bench
import ssm_launch


class ReportTest(unittest.TestCase):
    def test_pair_table_uses_measured_rates(self):
        doc = {
            "when": "2026-10-16T00:00:00Z",
            "same": "same host",
            "differences": "Logs do not share a replication flag.",
            "reading": "Compare equal offered rates only.",
            "images": {"MIMIR_IMAGE": "grafana/mimir:3.2.2"},
            "cases": [
                {
                    "stack": "victoria",
                    "profile": "baseline",
                    "disk_bytes": {"a": 10, "b": 0},
                    "steps": [
                        {
                            "signal": "metrics",
                            "rate": 5000,
                            "sent": 100000,
                            "ok": 100000,
                            "achieved_per_s": 5000,
                            "latency_ms": {"p95": 12.5},
                            "signal_cpu_cores_peak": 0.4,
                            "signal_rss_peak_bytes": 50 * 1024 * 1024,
                            "behind": 0,
                        }
                    ],
                },
                {
                    "stack": "lgtm",
                    "profile": "baseline",
                    "disk_bytes": {"a": 12, "b": 0},
                    "steps": [
                        {
                            "signal": "metrics",
                            "rate": 5000,
                            "sent": 100000,
                            "ok": 80000,
                            "achieved_per_s": 4000,
                            "latency_ms": {"p95": 40},
                            "signal_cpu_cores_peak": 1.2,
                            "signal_rss_peak_bytes": 80 * 1024 * 1024,
                            "behind": 1,
                        }
                    ],
                },
            ],
        }
        text = report.render(doc)
        self.assertIn("Logs do not share a replication flag.", text)
        self.assertIn("| metrics | baseline | 5000 | 5000 | 4000 |", text)
        self.assertIn("grafana/mimir:3.2.2", text)

    def test_container_names_map_to_signals(self):
        self.assertEqual(run_bench.signal_of("sb-victoria-vmstorage-a-1"), "metrics")
        self.assertEqual(run_bench.signal_of("sb-victoria-vl-a-1"), "logs")
        self.assertEqual(run_bench.signal_of("sb-victoria-vlagent-1"), "logs")
        self.assertEqual(run_bench.signal_of("sb-lgtm-loki-write-a-1"), "logs")
        self.assertEqual(run_bench.signal_of("sb-victoria-vtagent-1"), "traces")
        self.assertEqual(run_bench.signal_of("sb-lgtm-tempo-1"), "traces")
        self.assertEqual(run_bench.parse_cpu("250.50%"), 250.5)
        self.assertEqual(run_bench.parse_bytes("1.5GiB / 64GiB"), 1.5 * 1024**3)

    def test_remote_script_keeps_shell_variables(self):
        text = ssm_launch.remote_script("quick")
        self.assertIn("python3 run_bench.py --mode quick", text)
        self.assertIn("$BENCH_BUCKET", text)
        self.assertIn("mountpoint -q /var/lib/stack-bench/a", text)
        self.assertNotIn("MODE", text)


if __name__ == "__main__":
    unittest.main()
