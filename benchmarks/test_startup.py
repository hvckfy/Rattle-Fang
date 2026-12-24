import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch

import startup


PLACES = {"shared": dict(server=[0, 1, 2, 3], client=[0, 1, 2, 3]),
          "split": dict(server=[0, 1], client=[2, 3])}


class PairTests(unittest.TestCase):
    def test_harness_revision_and_client_placement(self):
        metadata = dict(fang_commit="harness", go_max_procs=4)
        startup.identify(metadata, {k: dict(v) for k, v in PLACES.items()}, {})
        self.assertNotIn("fang_commit", metadata)
        self.assertNotIn("go_max_procs", metadata)
        self.assertEqual(metadata["harness_commit"], "harness")
        self.assertEqual(metadata["revisions"]["control"], startup.REVISIONS["base"])
        self.assertEqual(metadata["placements"]["shared"]["client_gomaxprocs"], 4)
        self.assertEqual(metadata["placements"]["split"]["client_gomaxprocs"], 2)

    def test_balanced_matrix(self):
        orders = Counter()
        rates = {(place, clients): 12000 + clients for place in PLACES for clients in (16, 64, 1024)}
        for loads in (None, rates):
            for clients, rep, options, order in startup.pairs(PLACES, loads):
                place = options["placement"]
                mode = options["condition"]
                self.assertEqual(options["cpus"], PLACES[place])
                self.assertEqual((options["requests"], options["batch"]), (65536, 16))
                self.assertEqual(options["requested_backlog"], 4096)
                self.assertEqual(options["trace"], mode in ("sync-trace", "stagger-trace"))
                self.assertEqual(options["stagger_ms"], 50 if mode.startswith("stagger") else 0)
                self.assertEqual(options.get("sampling", False), mode == "listener")
                self.assertEqual(options.get("fang_only", False), mode != "listener")
                self.assertEqual(options.get("rate"), rates[place, clients] if loads else None)
                self.assertEqual(mode == "fixed", loads is not None)
                self.assertEqual(set(order), {"base", "control" if mode == "same-image" else "candidate"})
                self.assertIn(rep, range(1, 7))
                orders[place, clients, mode, order[0]] += 1
        self.assertEqual(sum(orders.values()), 204)
        self.assertEqual(len(orders), 68)
        self.assertEqual(set(orders.values()), {3})
        self.assertTrue(all(clients == 1024 for _, clients, mode, _ in orders if mode in ("listener", "same-image")))

    def test_rate_uses_both_arms_and_requires_all_calibration_pairs(self):
        samples = [dict(framework=arm, clients=clients, status="passed", repetition=rep, diagnostic=options,
                        measurement=dict(requests_per_second=(20000 if arm == "base" else 10000) + rep * 100))
                   for clients, rep, options, order in startup.pairs(PLACES) for arm in order
                   if options["condition"] == "sync"]
        self.assertEqual(set(startup.fixed_rates(samples, PLACES).values()), {6727})
        samples[0]["status"] = "failed"
        with self.assertRaises(ValueError):
            startup.fixed_rates(samples, PLACES)
        with self.assertRaises(ValueError):
            startup.fixed_rates(samples[1:], PLACES)
        with self.assertRaises(ValueError):
            startup.fixed_rates([samples[1], *samples[1:]], PLACES)

    def test_reversed_order_missing_metrics_and_unmatched_pairs(self):
        base = dict(framework="base", clients=16, repetition=2, logs="base", status="passed",
                    diagnostic=dict(condition="sync", variant="shared-sync"),
                    metrics=dict(p99_ms=2, rss=None, switches=0))
        other = dict(base, framework="candidate", logs="candidate", metrics=dict(p99_ms=3, rss=12, switches=1))
        self.assertEqual(startup.compare(other, base)["change_percent"], dict(p99_ms=50, rss=None, switches=None))
        self.assertIsNone(startup.compare(base, dict(other, status="failed"))["change_percent"])
        for change in (dict(framework="base"), dict(clients=64), dict(repetition=3), dict(diagnostic={})):
            with self.assertRaises(ValueError):
                startup.compare(base, dict(other, **change))

    def test_failed_or_malformed_sample_is_retained_and_fails_the_run(self):
        options = dict(condition="sync", variant="shared-sync", trace=False, stagger_ms=0)

        def fixture(arm, workload, clients, mode, rep, binaries, output, env, diagnostic, calibration):
            self.assertEqual((workload, mode), ("json", "keep-alive"))
            return dict(framework=arm, diagnostic=diagnostic, clients=clients, repetition=rep, logs=arm,
                        status="failed" if arm == "base" else "passed", reason=None)

        report = dict(status="incomplete", samples=[], pairs=[], send_q_calibration={})
        cases = [(16, 1, options, ("base", "candidate"))]
        with tempfile.TemporaryDirectory() as out, patch.object(startup, "pairs", return_value=cases):
            self.assertEqual(startup.measure(report, PLACES, {}, Path(out), sample=fixture), 1)
            self.assertIn("0/6", (Path(out) / "summary.md").read_text())
        self.assertEqual(report["status"], "failed")
        self.assertEqual(len(report["samples"]), 2)
        self.assertIn("analysis failed", report["samples"][1]["reason"])
        self.assertIsNone(report["pairs"][0]["change_percent"])
        self.assertIn("calibration_error", report)

    def test_all_passed_samples_remain_paired(self):
        def fixture(arm, workload, clients, mode, rep, binaries, output, env, diagnostic, calibration):
            self.assertEqual((workload, mode), ("json", "keep-alive"))
            return dict(framework=arm, diagnostic=diagnostic, clients=clients, repetition=rep, logs=arm,
                        status="passed", reason=None, measurement=dict(requests_per_second=20000),
                        metrics={k: 1 for k in ("requests_per_second", "p50_ms", "p95_ms", "p99_ms", "initial_p99_ms",
                                                "reconnect_p99_ms", "interior_p99_ms", "server_cpu_us_per_request",
                                                "server_peak_rss_mib")})

        report = dict(status="incomplete", samples=[], pairs=[], send_q_calibration={})
        with tempfile.TemporaryDirectory() as out, patch.object(startup, "analyze"), patch("sys.stdout"):
            self.assertEqual(startup.measure(report, PLACES, {}, Path(out), sample=fixture), 0)
            self.assertIn("6/6", (Path(out) / "summary.md").read_text())
        self.assertEqual(report["status"], "passed")
        self.assertEqual(len(report["samples"]), 408)
        self.assertEqual(len(report["pairs"]), 204)
        self.assertTrue(all(pair["change_percent"]["p99_ms"] == 0 for pair in report["pairs"]))
