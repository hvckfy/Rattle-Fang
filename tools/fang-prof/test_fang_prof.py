import unittest
import subprocess
from unittest.mock import patch, Mock
from pathlib import Path
import tempfile

import fang_prof as prof
import prepare_core
import exercise


class ProfileTests(unittest.TestCase):
    def test_stat_comm_parentheses(self):
        values = ["R"] + ["0"] * 21
        values[11:13] = ["12", "34"]
        values[17] = "7"
        values[19] = "1234"
        self.assertEqual(prof.stat_fields("44 (name ) with spaces) " + " ".join(values)),
                         {"state": "R", "user_ticks": 12, "system_ticks": 34, "threads": 7, "start_ticks": 1234})

    def test_memory_fields_do_not_invent_pss(self):
        result = prof.numeric_fields("Rss: 8 kB\nPss: 3 kB\n", prof.ROLLUP, True)
        self.assertEqual(result["Rss"]["value"], 8192)
        self.assertEqual(result["Pss"]["value"], 3072)
        self.assertEqual(result["Pss_Anon"]["status"], "unavailable")

    def test_mapping_summary_discards_names_addresses(self):
        result = prof.mapping_summary("1000-2000 rw-p 0 00:00 0 [heap]\n"
                                      "3000-5000 r--p 0 08:02 42 /private/file\n"
                                      "6000-7000 rw-s 0 00:00 12 /dev/shm/name\n")
        self.assertEqual(result["anonymous"], {"count": 1, "virtual_bytes": 4096})
        self.assertEqual(result["file_or_device"]["virtual_bytes"], 8192)
        self.assertEqual(result["shared_memory"]["count"], 1)
        self.assertNotIn("/private", str(result))
        self.assertNotIn("3000", str(result))

    def test_churn_and_counter_decrease(self):
        left = ({("1", 10): (5, 6), ("2", 15): (7, 8)}, 0)
        right = ({("1", 10): (6, 9), ("2", 16): (99, 99)}, 0)
        result = prof.switch_delta(left, right)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["value"]["involuntary"], 3)
        self.assertEqual(result["value"]["new_observed_threads"], 1)
        self.assertEqual(prof.switch_delta(left, ({("1", 10): (4, 9)}, 0))["status"], "unavailable")

    def test_cpu_uses_ticks_and_wall_seconds(self):
        left = {"user_ticks": 7, "system_ticks": 8, "monotonic_ns": 10}
        right = {"user_ticks": 107, "system_ticks": 58, "monotonic_ns": 1_000_000_010}
        value = prof.cpu_delta(left, right, 100)["value"]
        self.assertEqual(value["user_seconds"], 1)
        self.assertEqual(value["cpu_percent_of_one_core"], 150)

    def test_perf_counters_and_symbols(self):
        data = prof.parse_stat("12.34;ms;task-clock;1000;100.00\n<not supported>;;instructions;0;0\n")
        self.assertEqual(data["task-clock"]["value"]["count"], 12.34)
        self.assertEqual(data["instructions"]["status"], "unavailable")
        self.assertEqual(prof.parse_symbols("50.00%;[.] work\n10.00%;/private/path\n"),
                         [{"symbol": "[.] work", "sample_percent": 50.0},
                          {"symbol": "[unresolved]", "sample_percent": 10.0}])

    def test_perf_stat_report_requires_measured_counters(self):
        empty = prof.stat_report("<not supported>;;instructions;0;0\n")
        self.assertEqual(empty["status"], "unavailable")
        self.assertIsNone(empty["value"])
        partial = prof.stat_report("12.34;ms;task-clock;1000;100.00\n")
        self.assertEqual(partial["status"], "partial")
        self.assertEqual(partial["value"]["task-clock"]["value"]["count"], 12.34)

    def test_identity_validation_rejects_dead_or_unreadable_process(self):
        values = ["Z"] + ["0"] * 21
        values[19] = "1234"
        with patch("fang_prof.bounded_text", return_value="42 (gone) " + " ".join(values)):
            self.assertFalse(prof.identity_matches(42, 1234))
        values[0] = "S"
        with patch("fang_prof.bounded_text", return_value="42 (alive) " + " ".join(values)):
            self.assertTrue(prof.identity_matches(42, 1234))
            self.assertFalse(prof.identity_matches(42, 4321))
        with patch("fang_prof.bounded_text", side_effect=OSError):
            self.assertFalse(prof.identity_matches(42, 1234))

    def test_perf_refuses_reused_pid_before_attach(self):
        with tempfile.TemporaryDirectory() as temporary, \
                patch("fang_prof.shutil.which", return_value="/usr/bin/perf"), \
                patch("fang_prof.identity_matches", return_value=False), \
                patch("fang_prof.subprocess.Popen") as popen:
            perf = prof.Perf("stat", 42, 0.1, Path(temporary), 100)
            result = perf.finish()
            popen.assert_not_called()
            self.assertEqual(result["reason"], prof.PERF_IDENTITY)
            self.assertIsNone(result["value"])

    def test_perf_discards_data_after_pid_reuse(self):
        process = Mock(wait=Mock(return_value=0))
        with tempfile.TemporaryDirectory() as temporary, \
                patch("fang_prof.shutil.which", return_value="/usr/bin/perf"), \
                patch("fang_prof.identity_matches", side_effect=[True, False]), \
                patch("fang_prof.subprocess.Popen", return_value=process), \
                patch("fang_prof.stat_report") as parse:
            perf = prof.Perf("stat", 42, 0.1, Path(temporary), 100)
            perf.output.write_text("12.34;ms;task-clock;1000;100.00\n")
            result = perf.finish()
            parse.assert_not_called()
            self.assertEqual(result["reason"], prof.PERF_IDENTITY)
            self.assertIsNone(result["value"])

    def test_perf_discards_even_if_intermediate_identity_was_lost(self):
        process = Mock(wait=Mock(return_value=0))
        with tempfile.TemporaryDirectory() as temporary, \
                patch("fang_prof.shutil.which", return_value="/usr/bin/perf"), \
                patch("fang_prof.identity_matches", return_value=True), \
                patch("fang_prof.subprocess.Popen", return_value=process):
            perf = prof.Perf("flat", 42, 0.1, Path(temporary), 100)
            result = perf.finish(identity_lost=True)
            self.assertEqual(result["reason"], prof.PERF_IDENTITY)
            self.assertIsNone(result["value"])

    def test_perf_subprocess_limit_errors_fall_back(self):
        with tempfile.TemporaryDirectory() as temporary, \
                patch("fang_prof.shutil.which", return_value="/usr/bin/perf"), \
                patch("fang_prof.identity_matches", return_value=True), \
                patch("fang_prof.subprocess.Popen", side_effect=subprocess.SubprocessError("preexec")):
            perf = prof.Perf("stat", 42, 0.1, Path(temporary), 100)
            self.assertEqual(perf.finish()["status"], "unavailable")
        process = Mock(wait=Mock(return_value=0))
        with tempfile.TemporaryDirectory() as temporary, \
                patch("fang_prof.shutil.which", return_value="/usr/bin/perf"), \
                patch("fang_prof.identity_matches", return_value=True), \
                patch("fang_prof.subprocess.Popen", return_value=process), \
                patch("fang_prof.subprocess.run", side_effect=subprocess.SubprocessError("preexec")):
            perf = prof.Perf("flat", 42, 0.1, Path(temporary), 100)
            self.assertEqual(perf.finish()["status"], "unavailable")

    def test_anchor_rejects_missing_or_ambiguous_source(self):
        self.assertEqual(prepare_core.replace_once("one anchor two", "anchor", "span"), "one span two")
        for text in ("unrelated", "anchor anchor"):
            with self.assertRaises(ValueError):
                prepare_core.replace_once(text, "anchor", "span")

    def test_head_buffer_span_is_outside_byte_loop(self):
        replacement = prepare_core.SPECIAL["HEAD_BUFFER"]
        self.assertLess(replacement.index("profile_meter::span"),
                        replacement.index("while input.next < input.end"))
        self.assertEqual(replacement.count("profile_meter::span"), 1)

    def test_body_socket_span_wraps_read_once(self):
        replacement = prepare_core.SPECIAL["SOCKET_BODY_READ"]
        self.assertLess(replacement.index("profile_meter::span"), replacement.index("stream.read"))
        self.assertEqual(replacement.count("stream.read"), 1)

    def test_tail_handoffs_end_old_request_context(self):
        for target, replacement in prepare_core.TAIL_HANDOFFS.items():
            self.assertLess(replacement.index("drop(_profile)"), replacement.index("drop(_context)"))
            self.assertLess(replacement.index("drop(_context)"), replacement.index(target))
            if "upgrade" in target:
                self.assertLess(replacement.index("enter(0, None, 0)"), replacement.index(target))

    def test_trace_config_and_supported_readiness_anchors(self):
        for rate, capacity in ((0, 1), (1, 0), (65537, 1), (1, 65537)):
            with self.assertRaises(ValueError):
                prepare_core.trace_config(rate, capacity)
        prepare_core.trace_config(1, 65536)
        old = "fn next(&self, timeout_ms: u32) -> io::Result<Option<u64>> {"
        new = "fn next(&self, timeout_ms: u32) -> io::Result<Option<(u32, u64)>> {"
        for primary in (old, new):
            for anchor in (old, new):
                self.assertEqual(prepare_core.readiness_anchor(anchor, primary), anchor)
        for text in ("missing", old + new, old + old):
            with self.assertRaises(ValueError):
                prepare_core.readiness_anchor(text, old)

    def test_timeline_bounds_correlation_and_distribution(self):
        header = "\n".join(f"TRACE_STAGE {index} {name}" for index, name in enumerate(exercise.CORE_NAMES))
        handler = exercise.CORE_NAMES.index("handler")
        exchange = exercise.CORE_NAMES.index("exchange")
        body = f"TRACE_META 16 4 3 2 1 4 0 0\nTRACE_EVENT {handler} 0 21 1 10 5 0\n" \
               f"TRACE_EVENT {exchange} 0 21 1 5 20 0\nTRACE_EVENT {handler} 0 22 1 11 7 0"
        trace = exercise.parse_timeline(header + "\n" + body)
        self.assertEqual(trace["metadata"]["selected_outcomes"], 10)
        self.assertEqual(trace["stages"]["handler"]["p50_ns"], 5)
        self.assertEqual(trace["stages"]["handler"]["p999_ns"], 7)
        self.assertEqual(trace["stages"]["handler"]["total_ns"], 12)
        self.assertIsNone(trace["stages"]["resume"]["p99_ns"])
        self.assertNotEqual(trace["events"][0]["correlation"], trace["events"][2]["correlation"])
        exercise.validate_fixture_correlation(trace)
        for malformed in (body.replace("16 4 3", "16 2 3"),
                          body.replace("16 4 3", "16 4 4"),
                          body.replace("0 21 1", "0 0 1"),
                          body.replace("10 5", "10 -5"),
                          body + "\n" + body.splitlines()[-1]):
            with self.assertRaises(RuntimeError):
                exercise.parse_timeline(header + "\n" + malformed)

    def test_collection_bound(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "proc"
            path.write_bytes(b"012345")
            with self.assertRaises(ValueError):
                prof.bounded_text(path, 5)


if __name__ == "__main__":
    unittest.main()
