#!/usr/bin/env python3
"""Controls for the measurement of the ordinary request path. They need neither Valgrind nor a server."""
import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import hot_path


def profile(requests, extra=""):
    """`work` serves every request; `sweep` runs by time and loops over many slots."""
    return f"""# callgrind format
positions: instr line
events: Ir

fn=(1) work
0x1000 0 {requests}
cfn=(2) serve#aa11
calls={requests} 0x2000 0
+4 0 {30 * requests}
cfn=(3) sweep
calls=7 0x3000 0
* 0 900
+4 * {requests}

fn=(2)
0x2000 0 {requests}
+64 0 {2 * requests}
cfn=(2)
calls={requests} 0x2000 0
-60 0 {5 * requests}
0x3f00 0 7

fn=(3)
0x5000 0 {1000 * requests}
{extra}"""


CODE = """
0000000000001000 <work>:
    1000:       push   %rbp
    1001:       sub    $0x7f8,%rsp
    1008:       call   2000 <serve#aa11>
    100d:       push   %rax
    100e:       call   3000 <sweep>

0000000000002000 <serve#aa11>:
    2000:       lea    -0x90(%rsp),%rsp
    2008:       call   2000 <serve#aa11>
    200d:       ret
"""


def result(lines=560, instructions=8099, stack=11200, functions=None):
    functions = functions or {"work": 24, "serve#aa11": 40}
    workload = {"code_lines": lines, "instructions": instructions, "stack_bytes": stack, "path": list(functions),
                "functions": functions}
    return {"workloads": {name: copy.deepcopy(workload) for name in hot_path.WORKLOADS},
            "functions": {name: {"frame": 100, "size": 1000, "call_sites": 1} for name in functions}}


BUDGET = {name: {"code_lines": 570, "instructions": 8200, "stack_bytes": 11350} for name in hot_path.WORKLOADS}


class Readiness(unittest.TestCase):
    def pipe(self, data):
        read, write = os.pipe()
        stream = self.enterContext(os.fdopen(read, "rb"))
        with os.fdopen(write, "wb") as writer:
            writer.write(data)
        process = Mock(stdout=stream)
        process.poll.return_value = None
        return process

    def test_pipe_records_and_byte_limit(self):
        exact = b"READY " + b"0" * (hot_path.MAX_READY_BYTES - len(b"READY 1\n")) + b"1\n"
        for data, port in ((exact, 1), (b"READY 65535\r\n", 65535), (b"READY\t80  \n", 80)):
            self.assertEqual(hot_path.ready_port(self.pipe(data)), port)
        with self.assertRaisesRegex(RuntimeError, "exceeds byte limit"):
            hot_path.ready_port(self.pipe(exact[:-1] + b"0\n"))

    def test_invalid_or_incomplete_first_line(self):
        for data in (b"", b"READY 80", b"READY 0\n", b"READY 65536\n", b"READY +1\n",
                     b"READY 1 2\n", b"READY \xff\n", b"unrelated\nREADY 1\n"):
            with self.subTest(data=data), self.assertRaisesRegex(RuntimeError, "closed stdout|invalid"):
                hot_path.ready_port(self.pipe(data))

    def test_fragments_share_one_deadline(self):
        process = Mock()
        process.poll.return_value = None
        process.stdout.read1.side_effect = [b"READY 8", b"0\r", b"\n"]
        with patch("hot_path.select.select", return_value=([process.stdout], [], [])) as wait, \
                patch("hot_path.time.monotonic", side_effect=[0, 1, 2, 3, 4]):
            self.assertEqual(hot_path.ready_port(process), 80)
        self.assertEqual([call.args[-1] for call in wait.call_args_list],
                         [hot_path.STARTUP_TIMEOUT - elapsed for elapsed in (1, 2, 3)])
        self.assertEqual([call.args[0] for call in process.stdout.read1.call_args_list],
                         [hot_path.MAX_READY_BYTES - used for used in (0, 7, 9)])

    def test_exit_and_deadline_at_completion(self):
        process = self.pipe(b"READY 1\n")
        process.poll.side_effect = [None, 1]
        with self.assertRaisesRegex(RuntimeError, "exited before readiness"):
            hot_path.ready_port(process)
        with patch("hot_path.time.monotonic", side_effect=[0, 1, hot_path.STARTUP_TIMEOUT]):
            with self.assertRaisesRegex(RuntimeError, "timed out"):
                hot_path.ready_port(self.pipe(b"READY 1\n"))

    def test_stalled_pipe_is_reaped_without_requesting_a_connection(self):
        launch = subprocess.Popen
        children = []

        def partial_writer(command, **kwargs):
            child = launch([sys.executable, "-I", "-c", "import time; print('READY 80', end='', flush=True); time.sleep(5)"],
                           **kwargs)
            children.append(child)
            return child

        with tempfile.TemporaryDirectory() as root, patch("hot_path.subprocess.Popen", side_effect=partial_writer), \
                patch("hot_path.socket.create_connection") as connect, patch("hot_path.STARTUP_TIMEOUT", 0.1):
            with self.assertRaisesRegex(RuntimeError, "timed out"):
                hot_path.emulate("server", "loader", "json", 1, Path(root) / "sample.callgrind")
            connect.assert_not_called()
            self.assertIsNotNone(children[0].returncode)
            self.assertTrue(children[0].stdin.closed and children[0].stdout.closed)

    def test_complete_pipe_keeps_the_request_batches_and_shutdown(self):
        launch = subprocess.Popen

        def writer(command, **kwargs):
            return launch([sys.executable, "-I", "-c", "import sys; print('READY 42', flush=True); sys.stdin.read()"],
                          **kwargs)

        with tempfile.TemporaryDirectory() as root, patch("hot_path.subprocess.Popen", side_effect=writer), \
                patch("hot_path.socket.create_connection") as connect, patch("hot_path.request") as request:
            count = hot_path.PER_CONNECTION + 1
            hot_path.emulate("server", "loader", "json", count, Path(root) / "sample.callgrind")
            self.assertEqual(connect.call_count, 2)
            connect.assert_called_with(("127.0.0.1", 42), timeout=60)
            self.assertEqual(request.call_count, count)

    def test_diagnostics_are_bounded_and_best_effort(self):
        with tempfile.TemporaryDirectory() as root:
            log = Path(root) / "sample.log"
            self.assertEqual(hot_path.log_tail(log), "[log unavailable]")
            log.write_bytes(b"old" + b"x" * (hot_path.LOG_TAIL_BYTES - 1) + b"\xff")
            self.assertEqual(hot_path.log_tail(log), "[log truncated]\n" + "x" * (hot_path.LOG_TAIL_BYTES - 1) + "\ufffd")


class Parsing(unittest.TestCase):
    def test_counts_belong_to_the_function_and_address_that_ran(self):
        addresses, edges = hot_path.parse_counts(profile(10))
        self.assertEqual(addresses["work", 0x1000], 10)
        self.assertEqual(addresses["work", 0x1008], 10)
        self.assertNotIn(("work", 0x1004), addresses)
        self.assertEqual(addresses["serve#aa11", 0x2040], 20)
        self.assertEqual(edges, {("work", "serve#aa11"): 10, ("work", "sweep"): 7, ("serve#aa11", "serve#aa11"): 10})

    def test_a_level_of_recursion_is_the_same_function(self):
        addresses, _ = hot_path.parse_counts(profile(10, "\nfn=(9) serve#aa11'2\n0x2000 0 5\n"))
        self.assertEqual(addresses["serve#aa11", 0x2000], 15)

    def test_other_or_empty_profiles_are_refused(self):
        for text in ("", "positions: line\nevents: Ir\nfn=(1) work\n1 1\n", "positions: instr line\nevents: Ir\n"):
            with self.assertRaises(ValueError):
                hot_path.parse_counts(text)
        with self.assertRaises(ValueError):
            hot_path.parse_counts("positions: instr line\nevents: Ir\nfn=work\n0x1 0 1\n")
        with self.assertRaises(KeyError):
            hot_path.parse_counts("positions: instr line\nevents: Ir\nfn=(4)\n0x1 0 1\n")

    def test_code_has_the_reserved_frame_and_the_call_sites(self):
        frames, sizes, sites = hot_path.parse_code(CODE)
        self.assertEqual(frames, {"work": 8 + 8 + 0x7f8, "serve#aa11": 8 + 0x90})
        self.assertEqual(sizes, {"work": 0xe, "serve#aa11": 0xd})
        self.assertEqual(sites, {"serve#aa11": 2, "sweep": 1})
        with self.assertRaises(ValueError):
            hot_path.parse_code("")


class Ordinary(unittest.TestCase):
    def reduce(self, low=100, high=300):
        frames, _, _ = hot_path.parse_code(CODE)
        return hot_path.ordinary(hot_path.parse_counts(profile(low)), hot_path.parse_counts(profile(high)), high - low, frames)

    def test_only_work_of_each_request_counts(self):
        found = self.reduce()
        # The loop of `sweep` runs often, but nothing calls it for each request.
        self.assertEqual(found["functions"], {"work": 1, "serve#aa11": 2})
        self.assertEqual(found["code_lines"], 3)
        self.assertEqual(found["instructions"], 5)

    def test_the_deepest_path_counts_recursion_once(self):
        found = self.reduce()
        self.assertEqual(found["path"], ["work", "serve#aa11"])
        self.assertEqual(found["stack_bytes"], 8 + 8 + 0x7f8 + 8 + 0x90)

    def test_a_profile_without_requests_is_refused(self):
        same = hot_path.parse_counts(profile(100))
        with self.assertRaises(ValueError):
            hot_path.ordinary(same, same, 200, {})


class Budget(unittest.TestCase):
    def test_a_value_at_the_limit_passes_and_one_above_fails(self):
        self.assertEqual(hot_path.exceeded(result(570, 8200, 11350), BUDGET), [])
        for metric, value in (("lines", 571), ("instructions", 8201), ("stack", 11351)):
            text, over = hot_path.report(result(**{metric: value}), BUDGET)
            self.assertEqual(len(over), len(hot_path.WORKLOADS))
            self.assertIn("over budget", text)
            self.assertIn("What to do", text)

    def test_a_partial_or_loose_budget_is_refused(self):
        for change in ({"plaintext": BUDGET["plaintext"]}, {**BUDGET, "other": BUDGET["json"]},
                       {**BUDGET, "json": {"code_lines": 1}}, {**BUDGET, "json": {**BUDGET["json"], "code_lines": 0}},
                       {**BUDGET, "json": {**BUDGET["json"], "code_lines": True}}):
            with self.assertRaises(ValueError):
                hot_path.exceeded(result(), change)

    def test_the_reviewed_budget_has_the_expected_form(self):
        budget = json.loads((HERE / "budget.json").read_text())
        hot_path.exceeded(result(), budget)

    def test_an_inlined_function_shows_as_gone_and_its_caller_as_larger(self):
        after = result(functions={"work": 64, "serve#bb22": 40, "route": 3})
        text, _ = hot_path.report(after, BUDGET, result(functions={"work": 24, "serve#aa11": 40, "read": 41}), "abc")
        self.assertIn("| `read` (gone from this path) | 41 → 0 |", text)
        self.assertIn("| `route` (new on this path) | 0 → 3 |", text)
        self.assertIn("| `work` | 24 → 64 |", text)
        # The hash of a generic instance is not a change.
        self.assertNotIn("`serve`", text.split("Deepest stack")[0])
        self.assertIn("within budget", text)


if __name__ == "__main__":
    unittest.main()
