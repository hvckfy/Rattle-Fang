#!/usr/bin/env python3
"""Controls for the measurement of the ordinary request path. They need neither Valgrind nor a server."""
import contextlib
import copy
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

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


def disassembly(*functions):
    """Text in the form of `objdump -d --insn-width=15`. A function is (address, name, [(length, instruction), ...])."""
    lines = []
    for address, name, instructions in functions:
        lines += ["", f"{address:016x} <{name}>:"]
        for length, instruction in instructions:
            lines.append(f"  {address:x}:\t{'90 ' * length:<45}\t{instruction}")
            address += length
    return "\n".join(lines) + "\n"


CODE = disassembly(
    (0x1000, "work", [(1, "push   %rbp"), (7, "sub    $0x7f8,%rsp"), (5, "call   2000 <serve#aa11>"), (1, "push   %rax"),
                      (5, "call   3000 <sweep>")]),
    (0x2000, "serve#aa11", [(8, "lea    -0x90(%rsp),%rsp"), (5, "call   2000 <serve#aa11>"), (1, "ret")]))


def workload(lines=560, instructions=8099, stack=11200, functions=None):
    functions = functions or {"work": 24, "serve#aa11": 40}
    return {"code_lines": lines, "instructions": instructions, "stack_bytes": stack,
            "path": [[function] for function in functions], "functions": functions}


def result(**values):
    """A result with the same workload everywhere, or with those in `values` that are named after a workload."""
    named = {name: values.pop(name) for name in hot_path.WORKLOADS if name in values}
    workloads = {name: copy.deepcopy(named.get(name) or workload(**values)) for name in hot_path.WORKLOADS}
    functions = {function for one in workloads.values() for function in one["functions"]}
    return {"version": hot_path.VERSION, "workloads": workloads,
            "functions": {function: {"frame": 100, "size": 1000, "call_sites": 1} for function in functions}}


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
        self.assertEqual(sizes, {"work": 0x13, "serve#aa11": 0xe})
        self.assertEqual(sites, {"serve#aa11": 2, "sweep": 1})
        # Without the instruction bytes the sizes and frames would silently be too small.
        for text in ("", "0000000000001000 <work>:\n    1000:\tpush   %rbp\n"):
            with self.assertRaises(ValueError):
                hot_path.parse_code(text)

    def test_the_code_size_includes_the_last_instruction_and_not_a_gap(self):
        text = disassembly((0x1000, "one", [(1, "ret")]), (0x1010, "jump", [(3, "test   %rax,%rax"), (5, "jmp    1000 <one>")]),
                           (0x1100, "padded", [(1, "ret"), (15, "data16 cs nopw 0x0(%rax,%rax,1)")]))
        self.assertEqual(hot_path.parse_code(text)[1], {"one": 1, "jump": 8, "padded": 16})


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
        self.assertEqual(found["path"], [["work"], ["serve#aa11"]])
        self.assertEqual(found["stack_bytes"], 8 + 8 + 0x7f8 + 8 + 0x90)

    def test_a_profile_without_requests_is_refused(self):
        same = hot_path.parse_counts(profile(100))
        with self.assertRaises(ValueError):
            hot_path.ordinary(same, same, 200, {})


class Selection(unittest.TestCase):
    """Calls that 2,000 additional requests make. The limit is 1,000."""

    def select(self, calls):
        functions, edges = hot_path.select(calls, 1000)
        self.assertEqual(hot_path.select(dict(reversed(calls.items())), 1000), (functions, edges))
        return functions, edges

    def test_one_caller_decides_at_the_limit(self):
        for count, ordinary in ((999, False), (1000, True), (1200, True)):
            found = {("work", "leaf")} if ordinary else set()
            self.assertEqual(self.select({("work", "leaf"): count}), ({"work", "leaf"} if ordinary else set(), found))

    def test_the_calls_of_all_callers_add_up(self):
        base = {("work", "a"): 2000, ("work", "b"): 2000}
        for calls, ordinary in (((600, 600), True), ((500, 500), True), ((500, 499), False)):
            shared = {("a", "leaf"): calls[0], ("b", "leaf"): calls[1]}
            functions, edges = self.select({**base, **shared})
            self.assertEqual(functions, {"work", "a", "b"} | ({"leaf"} if ordinary else set()))
            self.assertEqual(edges, set(base) | (set(shared) if ordinary else set()))

    def test_a_rare_caller_stays_out(self):
        # `sweep` runs by time. Its calls count for `leaf`, but do not make `sweep` ordinary.
        calls = {("work", "a"): 2000, ("a", "leaf"): 600, ("sweep", "leaf"): 600}
        self.assertEqual(self.select(calls), ({"work", "a", "leaf"}, {("work", "a"), ("a", "leaf")}))
        # A frequent call to `leaf` already gives its place, so the rare call from `b` does not.
        calls = {("work", "a"): 2000, ("work", "b"): 2000, ("a", "leaf"): 1200, ("b", "leaf"): 600}
        self.assertEqual(self.select(calls)[1], {("work", "a"), ("work", "b"), ("a", "leaf")})

    def test_a_recursive_call_is_not_another_caller(self):
        calls = {("work", "a"): 2000, ("work", "b"): 2000, ("a", "leaf"): 600, ("b", "leaf"): 600, ("leaf", "leaf"): 1200}
        self.assertEqual(self.select(calls), ({"work", "a", "b", "leaf"}, set(calls)))

    def test_a_shared_function_counts_in_every_metric(self):
        def profiles(requests):
            shared = requests * 3 // 10
            return ({("work", 0x1000): requests, ("a", 0x2000): requests, ("b", 0x3000): requests,
                     ("leaf", 0x4000): 2 * shared, ("leaf", 0x4040): shared},
                    {("work", "a"): requests, ("work", "b"): requests, ("a", "leaf"): shared, ("b", "leaf"): shared})

        found = hot_path.ordinary(profiles(500), profiles(2500), 2000, {"work": 100, "a": 10, "b": 20, "leaf": 40})
        # The second line of `leaf` runs for 0.3 of the requests, so it counts only as 0.3 instructions.
        self.assertEqual(found["functions"], {"work": 1, "a": 1, "b": 1, "leaf": 1})
        self.assertEqual((found["code_lines"], found["instructions"], found["stack_bytes"]), (4, 4, 160))
        self.assertEqual(found["path"], [["work"], ["b"], ["leaf"]])


class Stack(unittest.TestCase):
    def deepest(self, edges, frames):
        found = hot_path.deepest(set(frames), edges, frames)
        self.assertEqual(hot_path.deepest(set(frames), edges[::-1], frames), found)
        return found

    def test_mutual_recursion_counts_each_function_once_in_any_order(self):
        # From `x` the deepest path is x, b, a. A result cached while `a` is above `b` would give 110.
        found = self.deepest([("a", "b"), ("b", "a"), ("x", "b")], {"a": 20, "b": 10, "x": 100})
        self.assertEqual(found, (130, (("x",), ("a", "b"))))
        for limit, fails in ((120, True), (129, True), (130, False)):
            budget = {name: {**BUDGET[name], "stack_bytes": limit} for name in hot_path.WORKLOADS}
            over = hot_path.exceeded(result(stack=found[0]), budget)
            self.assertEqual(over, [(name, "stack_bytes") for name in hot_path.WORKLOADS] if fails else [])

    def test_a_group_is_never_less_than_a_path_through_it(self):
        # Only `a` connects `b`, `c` and `d`, so a path enters at most two of them: b, a, c, leaf with 111.
        edges = [("a", "b"), ("b", "a"), ("a", "c"), ("c", "a"), ("a", "d"), ("d", "a"), ("c", "leaf")]
        self.assertEqual(self.deepest(edges, {"a": 1, "b": 10, "c": 95, "d": 3, "leaf": 5}),
                         (114, (("a", "b", "c", "d"), ("leaf",))))

    def test_without_recursion_the_path_is_exact(self):
        edges = [("x", "a"), ("x", "b"), ("a", "leaf"), ("b", "leaf"), ("a", "a")]
        self.assertEqual(self.deepest(edges, {"x": 100, "a": 20, "b": 10, "leaf": 5}), (125, (("x",), ("a",), ("leaf",))))
        # A function without a known frame still has its return address.
        self.assertEqual(hot_path.deepest({"x", "y"}, [("x", "y")], {"x": 100}), (108, (("x",), ("y",))))

    def test_many_paths_and_a_long_chain_need_little_work(self):
        # 2 ** 200 paths, and more levels than Python allows for recursion.
        ladder = [(f"{side}{level}", f"{next_side}{level + 1}") for level in range(200) for side in "ab" for next_side in "ab"]
        self.assertEqual(self.deepest(ladder, {f"{side}{level}": 1 for level in range(201) for side in "ab"})[0], 201)
        chain = [(f"{level}", f"{level + 1}") for level in range(1500)]
        self.assertEqual(self.deepest(chain, {f"{level}": 1 for level in range(1501)})[0], 1501)


class Repetitions(unittest.TestCase):
    def combine(self, *values):
        """Repetitions of (code lines, instructions, stack). The names in the details tell them apart."""
        return hot_path.combine([{"code_lines": lines, "instructions": instructions, "stack_bytes": stack,
                                  "path": [[f"path{index}"]], "functions": {f"code{index}": lines}}
                                 for index, (lines, instructions, stack) in enumerate(values)])

    def test_each_metric_has_the_details_of_its_own_repetition(self):
        found = self.combine((500, 9, 100), (510, 7, 300), (520, 8, 200))
        self.assertEqual((found["code_lines"], found["instructions"], found["stack_bytes"]), (510, 8, 200))
        self.assertEqual(found["chosen"], {"code_lines": 1, "instructions": 2, "stack_bytes": 2})
        self.assertEqual((found["functions"], found["path"]), ({"code1": 510}, [["path2"]]))
        self.assertEqual(found["repetitions"][1], {"code_lines": 510, "instructions": 7, "stack_bytes": 300})

    def test_the_first_repetition_wins_a_tie(self):
        found = self.combine((520, 8, 100), (510, 8, 200), (510, 8, 200))
        self.assertEqual(found["chosen"], {"code_lines": 1, "instructions": 0, "stack_bytes": 1})


class Budget(unittest.TestCase):
    def test_a_value_at_the_limit_passes_and_one_above_fails(self):
        self.assertEqual(hot_path.exceeded(result(lines=570, instructions=8200, stack=11350), BUDGET), [])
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

    def test_a_changed_function_shows_its_old_and_new_values(self):
        after = result(functions={"work": 64, "serve#bb22": 40, "route": 3})
        text, _ = hot_path.report(after, BUDGET, result(functions={"work": 24, "serve#aa11": 40, "read": 41}), "abc")
        self.assertIn("| `read` (gone from this path) | 41 → 0 |", text)
        self.assertIn("| `route` (new on this path) | 0 → 3 |", text)
        self.assertIn("| `work` | 24 → 64 |", text)
        # The hash of a generic instance is not a change.
        self.assertNotIn("`serve`", text.split("Deepest stack")[0])
        self.assertIn("within budget", text)
        # The name alone does not show why a function is gone.
        self.assertIn("can be inlined, renamed or no longer called", text)

    def test_the_details_belong_to_each_workload_over_its_budget(self):
        small = {"plaintext": workload(functions={"work": 24, "text": 9}), "json": workload(functions={"work": 24, "encode": 8})}
        large = {"plaintext": workload(lines=571, functions={"work": 24, "text": 19}),
                 "json": workload(stack=11351, functions={"work": 24, "encode": 18})}
        before = result(**small)
        for failed in ((), ("plaintext",), ("json",), ("plaintext", "json")):
            after = result(**{name: (large if name in failed else small)[name] for name in hot_path.WORKLOADS})
            shown = failed or ("plaintext",)
            for previous in (before, None):
                text, over = hot_path.report(after, BUDGET, previous, "abc")
                self.assertEqual({name for name, _ in over}, set(failed))
                for name, function, change in (("plaintext", "text", "9 → 19"), ("json", "encode", "8 → 18")):
                    count = 1 if name in shown else 0
                    self.assertEqual(text.count(f"### What changed since `abc` on `master`, {name}\n"), count if previous else 0)
                    self.assertEqual(text.count(f"### Largest functions, {name}\n"), 0 if previous else count)
                    self.assertEqual(text.count(f"Deepest stack, {name}: `work` 100 → `{function}` 100\n"), count)
                    self.assertEqual(f"| `{function}` | {change} |" in text, bool(previous) and name in failed)
                self.assertEqual("No comparison with an earlier result is available." in text, previous is None)

    def test_functions_of_one_group_are_not_shown_as_a_call_path(self):
        after = result()
        after["workloads"]["plaintext"]["path"] = [["work", "serve#aa11"]]
        self.assertIn("Deepest stack, plaintext: `work` 100 + `serve` 100\n", hot_path.report(after, BUDGET)[0])


class Versions(unittest.TestCase):
    def check(self, current, previous=None):
        """The exit status and output of `check`. A result is a value to store, or None for no file."""
        with tempfile.TemporaryDirectory() as directory:
            paths = {name: Path(directory, f"{name}.json") for name in ("result", "previous", "budget")}
            for name, value in (("result", current), ("previous", previous), ("budget", BUDGET)):
                if value is not None:
                    paths[name].write_text(value if isinstance(value, str) else json.dumps(value))
            command = ["hot_path.py", "check", str(paths["result"]), str(paths["budget"]),
                       "--previous", str(paths["previous"]), "--revision", "abc"]
            output = io.StringIO()
            with mock.patch.object(sys, "argv", command), contextlib.redirect_stdout(output):
                return hot_path.main(), output.getvalue()

    def unusable(self):
        """Results that another version wrote, or that lack a part."""
        yield from ("", "[]", {})
        for version in (None, 1, hot_path.VERSION + 1, str(hot_path.VERSION), float(hot_path.VERSION)):
            yield {**result(), "version": version}
        yield {name: value for name, value in result().items() if name != "version"}
        for part in ("workloads", "functions"):
            yield {name: value for name, value in result().items() if name != part}
        for change in ({"stack_bytes": None}, {"code_lines": 0}, {"instructions": 1.5}, {"path": ["work"]}, {"path": []},
                       {"functions": {}}, {"functions": {"unknown": 1}}):
            broken = result()
            broken["workloads"]["json"].update(change)
            yield broken
        partial = result()
        del partial["workloads"]["json"]
        yield partial

    def test_a_result_that_cannot_be_judged_is_an_error(self):
        for current in self.unusable():
            with self.subTest(current=current), self.assertRaises(ValueError):
                self.check(current, result())
        with self.assertRaises(FileNotFoundError):
            self.check(None, result())

    def test_an_earlier_result_of_another_form_is_not_compared(self):
        for previous in (None, *self.unusable()):
            with self.subTest(previous=previous):
                for current, status in ((result(), 0), (result(lines=571), hot_path.OVER_BUDGET)):
                    found, text = self.check(current, previous)
                    self.assertEqual(found, status)
                    self.assertIn("The earlier result is not comparable: ", text)
                    self.assertIn("No comparison with an earlier result is available.", text)
                    self.assertNotIn("What changed since", text)

    def test_two_results_of_this_version_are_compared(self):
        found, text = self.check(result(), result())
        self.assertEqual(found, 0)
        self.assertIn("What changed since `abc`", text)
        self.assertNotIn("not comparable", text)


if __name__ == "__main__":
    unittest.main()
