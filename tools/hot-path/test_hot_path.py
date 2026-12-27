#!/usr/bin/env python3
"""Controls for the measurement of the ordinary request path. They need neither Valgrind nor a server."""
import copy
import json
import sys
import unittest
from pathlib import Path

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
