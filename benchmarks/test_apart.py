"""The fixture uses complete synthetic results. No clocks or servers are required."""

import copy
import gzip
import json
from pathlib import Path
import sys
import tempfile
import unittest
from collections import Counter
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import apart


PLACES = {"server": [2], "idle": [3], "client": [0, 1]}
CAPACITIES = {clients: 60000.0 for clients in apart.CLIENTS}


def result(runner, p99=lambda arm: 100.0):
    """A run in which every check passes, with the given P99 of the server time for each compared arm."""
    samples = []
    for arm, clients, repetition, options in apart.cases(PLACES, CAPACITIES):
        noise = 1 + 0.01 * ((repetition + runner) % 3 - 1)
        if options["kind"] == "control":
            p50, tail = {"slow-none": (20.0, 40.0), "slow-all": (30.5, 55.0), "slow-tail": (20.0, 225.0)}[arm]
        else:
            p50, tail = 25.0, p99(arm) * noise
        samples.append(dict(
            arm=arm, clients=clients, repetition=repetition, kind=options["kind"], share=options["offered_share"],
            rate=options["rate"], logs="", status="passed", reason=None, rate_met=True, client_limits=[], client_cpu_share=0.4,
            values=dict(server_p50_us=p50, server_p99_us=tail, scheduled_p99_us=tail + 5, latency_p50_us=60.0, latency_p99_us=300.0,
                        server_cpu_us_per_request=14.0)))
    return dict(schema_version=1, matrix="apart", samples=samples, metadata=dict(
        cpu_model=f"model {runner % 2}", fang_commit="a" * 40, axum_version="0.8.9", run_id=str(runner), run_attempt="1",
        binaries={"axum": {"sha256": "b" * 64}}))


def failed(reports):
    return [check["name"] for check in apart.checks(reports) if not check["passed"]]


class PlacementTest(unittest.TestCase):
    def topology(self, cores):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for cpu, core in enumerate(cores):
            path = root / f"cpu{cpu}" / "topology"
            path.mkdir(parents=True)
            (path / "physical_package_id").write_text("0\n")
            (path / "core_id").write_text(f"{core}\n")
        return root

    def test_the_sibling_of_the_server_stays_idle(self):
        self.assertEqual(apart.placement([0, 1, 2, 3], self.topology([0, 0, 1, 1])), PLACES)
        self.assertEqual(apart.placement([0, 1, 2, 3], self.topology([0, 1, 0, 1])), {"server": [1], "idle": [3], "client": [0, 2]})
        self.assertEqual(apart.placement([0, 1], self.topology([0, 1])), {"server": [1], "idle": [], "client": [0]})

    def test_one_core_is_not_enough(self):
        with self.assertRaisesRegex(ValueError, "different physical cores"):
            apart.placement([0, 1], self.topology([0, 0]))


class CasesTest(unittest.TestCase):
    def test_every_order_occurs_once_in_each_cell(self):
        rows = list(apart.cases(PLACES, CAPACITIES))
        orders = {}
        for arm, clients, repetition, options in rows:
            orders.setdefault((options["kind"], clients, options["offered_share"], repetition), []).append(arm)
        for clients in apart.CLIENTS:
            for share in apart.SHARES:
                found = {tuple(orders["compared", clients, share, repetition]) for repetition in range(1, apart.REPETITIONS + 1)}
                self.assertEqual(len(found), 6)
        controls = {tuple(orders["control", apart.CONTROL_CLIENTS, apart.CONTROL_SHARE, repetition])
                    for repetition in range(1, apart.REPETITIONS + 1)}
        self.assertEqual(len(controls), 6)
        logs = Counter((options["variant"], clients, repetition, arm) for arm, clients, repetition, options in rows)
        self.assertEqual(max(logs.values()), 1)

    def test_all_servers_of_a_cell_get_the_same_load(self):
        loads = {}
        for _, clients, _, options in apart.cases(PLACES, {**CAPACITIES, 16: 41234.5}):
            loads.setdefault((options["kind"], clients, options["offered_share"]), set()).add((options["rate"], options["requests"]))
            self.assertLessEqual(options["requests"] // clients, apart.MAX_REQUESTS_PER_CLIENT)
        self.assertTrue(all(len(found) == 1 for found in loads.values()))
        self.assertEqual(loads["compared", 16, 65], {(26802, 65536)})

    def test_controls_and_receive_times_reach_the_commands(self):
        rows = list(apart.cases(PLACES, CAPACITIES))
        commands = {arm: apart.run.server_command("slow", options) for arm, _, _, options in rows if options["kind"] == "control"}
        self.assertEqual(commands, {arm: ["slow", option] for arm, option in apart.CONTROLS.items()})
        self.assertTrue(all(options["arrivals"] == (options["kind"] != "unstamped") for *_, options in rows))


class RequestTimesTest(unittest.TestCase):
    def raw(self, **changes):
        # Two clients with two requests each, due at 0 and 2 ms, and at 1 and 3 ms.
        return dict(dict(latency_ns=[2600000, 700000, 100000, 100000], blocked_ns=[0, 600000, 0, 0], late_ns=[50000] * 4,
                         dial_ns=[0] * 4, arrival_ns=[2500000, 40000, 30000, 20000], elapsed_ns=3200000), **changes)

    def test_the_server_time_leaves_out_the_client(self):
        times = apart.request_times(self.raw(), 2, 1000, True)
        self.assertEqual((times["server_p50_us"], times["server_p99_us"]), (30.0, 2500.0))
        self.assertEqual((times["latency_p50_us"], times["latency_p99_us"]), (100.0, 2600.0))
        self.assertEqual(times["client_wait_p99_us"], 50.0)

    def test_a_slow_response_delays_the_next_request_of_its_client(self):
        with patch.object(apart, "quantile", side_effect=lambda ordered, permille: list(ordered)):
            times = apart.request_times(self.raw(), 2, 1000, True)
        # The second request is due at 2 ms, but the first response takes until 2.5 ms.
        self.assertEqual(times["scheduled_p99_us"], [20000, 30000, 540000, 2500000])

    def test_connects_count_from_the_due_time(self):
        with patch.object(apart, "quantile", side_effect=lambda ordered, permille: list(ordered)):
            times = apart.request_times(self.raw(dial_ns=[0, 0, 0, 25000]), 2, 1000, True)
        self.assertIn(45000, times["scheduled_p99_us"])

    def test_invalid_receive_times_are_rejected(self):
        for changes, message in ((dict(arrival_ns=[1] * 3), "receive times"), (dict(arrival_ns=[1, 1, 1, 0]), "receive times"),
                                 (dict(arrival_ns=None), "receive times"), (dict(clock_drift_ns=-3201), "wall clock"),
                                 (dict(clock_drift_ns=3201), "wall clock")):
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, message):
                apart.request_times(self.raw(**changes), 2, 1000, True)
        apart.request_times(self.raw(clock_drift_ns=3200), 2, 1000, True)
        with self.assertRaisesRegex(ValueError, "unexpected"):
            apart.request_times(self.raw(), 2, 1000, False)

    def test_quantiles_use_the_nearest_rank(self):
        values = [1000 * value for value in range(1, 1001)]
        self.assertEqual([apart.quantile(values, permille) for permille in (500, 990, 999)], [500, 990, 999])
        self.assertEqual(apart.quantile([7000], 999), 7)


class CompactTest(unittest.TestCase):
    def test_only_the_first_repetition_keeps_the_request_times(self):
        raw = RequestTimesTest().raw()
        metrics = {name: 1.0 for name in ("server_cpu_us_per_request", "client_cpu_us_per_request",
                                          "server_switches_per_request", "server_peak_rss_mib")}
        output = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for repetition, changes, status in ((1, {}, "passed"), (2, {}, "passed"), (3, dict(arrival_ns=[]), "failed")):
            logs = output / str(repetition)
            logs.mkdir()
            (logs / "measurement.json").write_text(json.dumps(dict(raw, **changes)))
            row = dict(framework="fang", clients=2, repetition=repetition, logs=logs.name, status="passed", reason=None,
                       diagnostic=dict(kind="compared", offered_share=65, rate=1000, arrivals=True),
                       measurement=dict(load=dict(rate_met=True, client_limits=[], client_cpu_share=0.4)))
            with patch.object(apart.run, "latency_metrics", return_value=metrics):
                found = apart.compact(row, output)
            self.assertEqual(found["status"], status)
            # A rejected sample keeps its request times for inspection.
            self.assertEqual((logs / "measurement.json").exists(), status == "failed")
            self.assertEqual((logs / "measurement.json.gz").exists(), repetition == 1)
        self.assertEqual(json.loads(gzip.decompress((output / "1" / "measurement.json.gz").read_bytes())), raw)


class ChecksTest(unittest.TestCase):
    def reports(self, count=8, **options):
        return [result(runner, **options) for runner in range(count)]

    def test_a_clean_comparison_passes(self):
        self.assertEqual(failed(self.reports()), [])
        self.assertEqual(failed(self.reports(p99=lambda arm: 130.0 if arm == "axum" else 100.0)), [])

    def test_a_busy_client_is_rejected(self):
        reports = self.reports()
        rows = [row for report in reports for row in apart.cell_rows([report], 64, 80)]
        for row in rows[:7]:
            row["client_limits"] = ["client-cpu"]
        self.assertEqual(failed(reports), [])
        rows[7]["rate_met"] = False
        self.assertEqual(failed(reports), ["the client is not the limit"])

    def test_different_copies_are_rejected(self):
        self.assertEqual(failed(self.reports(p99=lambda arm: 106.0 if arm == "fang-copy" else 100.0)),
                         ["two copies of one binary do not differ"])

    def test_a_hidden_loss_is_rejected(self):
        for arm, metric, value, name in (("slow-all", "server_p50_us", 25.0, "10 µs on each request"),
                                         ("slow-all", "server_p50_us", 40.0, "10 µs on each request"),
                                         ("slow-tail", "server_p99_us", 90.0, "200 µs on every 50th request")):
            reports = self.reports()
            for report in reports:
                for row in report["samples"]:
                    if row["arm"] == arm:
                        row["values"][metric] = value
            with self.subTest(arm=arm, value=value):
                self.assertEqual(failed(reports), [f"a known loss is visible: {name}"])

    def test_receive_times_that_change_the_load_are_rejected(self):
        reports = self.reports()
        for report in reports:
            for row in report["samples"]:
                if row["kind"] == "stamped":
                    row["values"]["latency_p50_us"] *= 1.06
        self.assertEqual(failed(reports), ["the receive times do not change the load"])

    def test_the_result_needs_several_different_runners(self):
        self.assertEqual(failed(self.reports(7)), ["the result repeats"])
        reports = self.reports()
        for report in reports:
            report["metadata"]["cpu_model"] = "one model"
        self.assertEqual(failed(reports), ["the result repeats"])

    def test_missing_samples_do_not_pass(self):
        reports = self.reports()
        for report in reports:
            report["samples"] = []
        self.assertEqual(len(failed(reports)), 6)

    def test_the_change_has_an_interval_over_the_runners(self):
        reports = [result(runner, p99=lambda arm, runner=runner: 100.0 + (10 + runner if arm == "fang" else 0)) for runner in range(8)]
        found = apart.change(reports, "compared", 16, 65, "fang", "axum", "server_p99_us")
        self.assertEqual((found["runners"], found["higher"]), (8, 8))
        self.assertAlmostEqual(found["percent"], 13.5, delta=0.1)
        self.assertTrue(10 < found["low"] < found["percent"] < found["high"] < 17)
        # A run with one failed sample leaves out only the pair of that sample.
        broken = copy.deepcopy(reports)
        next(row for row in broken[0]["samples"] if row["arm"] == "axum")["status"] = "failed"
        self.assertEqual(len(apart.pairs(broken[0], "compared", 16, 50, "fang", "axum", "server_p99_us")), 5)
        self.assertEqual(apart.change(broken, "compared", 16, 50, "fang", "axum", "server_p99_us")["runners"], 8)


class PoolTest(unittest.TestCase):
    def pool(self, reports):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        paths = []
        for index, report in enumerate(reports):
            paths.append(root / f"{index}.json")
            paths[-1].write_text(json.dumps(report))
        apart.pool(root / "summary.md", paths)
        return (root / "summary.md").read_text()

    def test_the_summary_has_every_cell_and_check(self):
        text = self.pool([result(runner) for runner in range(8)])
        self.assertEqual(sum(line.startswith("| 16 |") for line in text.splitlines()), len(apart.SHARES))
        self.assertNotIn("not passed", text)
        self.assertNotIn("One run is not enough", text)
        self.assertIn("One run is not enough", self.pool([result(0)]))

    def test_results_that_do_not_belong_together_are_rejected(self):
        for change, message in ((lambda report: report["metadata"].update(fang_commit="c" * 40), "same servers"),
                                (lambda report: report["metadata"].update(run_id="0"), "listed twice"),
                                (lambda report: report.update(matrix="rate"), "same servers")):
            other = result(1)
            change(other)
            with self.assertRaisesRegex(ValueError, message):
                self.pool([result(0), other])


if __name__ == "__main__":
    unittest.main()
