"""Hosted-only finite admission and raw replay controls."""
import copy
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import observe
import research


class ExactResearch(unittest.TestCase):
    def test_exact_one_factor_source_ledger(self):
        v = research.VARIANTS["release-fast-path"]
        base = {f"unchanged/{i}": ("100644", "a" * 40)
                for i in range(1023 - len(v["changes"]))}
        for path, (old, new) in v["changes"].items():
            base[path] = ("100644", old)
        head = dict(base)
        for path, (old, new) in v["changes"].items():
            head[path] = ("100644", new)
        self.assertEqual(research.source_delta(base, head, v["changes"]), sorted(v["changes"]))
        for wrong in (
            {**head, "unrelated/new": ("100644", "b" * 40)},
            {**head, "unchanged/0": ("100644", "b" * 40)},
            {**head, "src/pool.rt": ("100755", v["changes"]["src/pool.rt"][1])},
            {**head, "src/pool.rt": base["src/pool.rt"]},
        ):
            with self.assertRaises(ValueError):
                research.source_delta(base, wrong, v["changes"])
        with self.assertRaises(ValueError):
            research.expected_variant("not-a-fixed-factor")

    def test_actual_v2_root_absent_and_nonroot_quota_chain(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            capacity, chain = observe.effective_quota(root, "/", 4)
            self.assertEqual(capacity, 4)
            self.assertEqual(chain, [{"path": "/", "cpu_max": None, "scope": "v2-root-unlimited"}])
            a = root / "a"
            b = a / "b"
            b.mkdir(parents=True)
            (a / "cpu.max").write_text("max 100000\n", encoding="ascii")
            (b / "cpu.max").write_text("150000 100000\n", encoding="ascii")
            capacity, chain = observe.effective_quota(root, "/a/b", 4)
            self.assertEqual(capacity, 1.5)
            self.assertEqual([row["path"] for row in chain], ["/", "/a", "/a/b"])
            self.assertEqual([row["cpu_max"] for row in chain], [None, "max 100000", "150000 100000"])
            (a / "cpu.max").write_text("50000 100000\n", encoding="ascii")
            self.assertEqual(observe.effective_quota(root, "/a/b", 4)[0], .5)
            (b / "cpu.max").write_text("max 100000\n", encoding="ascii")
            self.assertEqual(observe.effective_quota(root, "/a/b", 4)[0], .5)

    def test_actual_v2_quota_rejects_missing_nonroot_and_invalid_data(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            a = root / "a"
            b = a / "b"
            b.mkdir(parents=True)
            for group in ("relative", "/a//b", "/a/../b", "/a/./b", "/a/"):
                with self.assertRaises(ValueError):
                    observe.effective_quota(root, group, 4)
            with self.assertRaises(ValueError):
                observe.effective_quota(root, "/a", 0)
            with self.assertRaises(ValueError):
                observe.effective_quota(root, "/a/b", 4)
            (b / "cpu.max").write_text("max 100000\n", encoding="ascii")
            with self.assertRaises(ValueError):
                observe.effective_quota(root, "/a/b", 4)
            for invalid in ("0 100000\n", "max 0\n", "x 100000\n", "max 100000 1\n",
                            "max  100000\n", "100000\n", "00001 100000\n"):
                (a / "cpu.max").write_text(invalid, encoding="ascii")
                with self.assertRaises(ValueError):
                    observe.effective_quota(root, "/a/b", 4)
            (a / "cpu.max").write_text("max 100000\n", encoding="ascii")
            (b / "cpu.max").unlink()
            with self.assertRaises(ValueError):
                observe.effective_quota(root, "/a/b", 4)
            (b / "cpu.max").symlink_to(a / "cpu.max")
            with self.assertRaises(ValueError):
                observe.effective_quota(root, "/a/b", 4)
            (root / "cpu.max").write_text("max 100000\n", encoding="ascii")
            with self.assertRaises(ValueError):
                observe.effective_quota(root, "/", 4)
            (root / "cpu.max").unlink()
            (root / "cpu.max").symlink_to(root / "absent")
            with self.assertRaises(ValueError):
                observe.effective_quota(root, "/", 4)

    def test_strict_actual_exchange_log_corruptions(self):
        self.assertEqual(research.exchange_controls(), 8)

    def test_raw_json_reject_duplicate_nonfinite(self):
        self.assertEqual(observe.report_json(b'{"n":1.5}'), {"n": 1.5})
        for payload in (b'{"n":1,"n":1}', b'{"n":NaN}', b'{"n":1e999}'):
            with self.assertRaises(ValueError):
                observe.report_json(payload)

    def test_exact_unpaced_raw_phase_and_tails(self):
        raw = {"elapsed_ns": 10_000_000, "connections": 1, "errors": None,
               "latency_ns": [20, 10, 30, 40]}
        row = {"status": "passed", "client_exit_code": 0, "successes": 4,
               "expected_requests": 4, "errors": 0, "unattempted": 0,
               "connections": 1, "expected_connections": 1, "elapsed_seconds": .01,
               "requests_per_second": 400,
               "latency_ms": {"p50": .000020, "p95": .000040, "p99": .000040},
               "max_latency_ms": .000040, "requests_ge_100ms": 0, "requests_ge_1s": 0}
        self.assertEqual(observe.phase(raw, row, "measurement", 4, 1), .000040)
        for wrong in ({**raw, "latency_ns": [20, 10, 30, True]}, {**raw, "connections": 2},
                      {**raw, "errors": ["synthetic"]}, {**raw, "elapsed_ns": 9_000_000},
                      {**raw, "late_ns": [0, 0, 0, 0]}, {**raw, "latency_ns": [20, 10, 30]}):
            with self.assertRaises(ValueError):
                observe.phase(wrong, row, "measurement", 4, 1)
        for wrong in ({**row, "requests_ge_1s": 1}, {**row, "requests_per_second": 401},
                      {**row, "latency_ms": {"p50": .000010, "p95": .000040, "p99": .000040}},
                      {**row, "client_exit_code": 1}):
            with self.assertRaises(ValueError):
                observe.phase(raw, wrong, "measurement", 4, 1)


if __name__ == "__main__":
    unittest.main()
