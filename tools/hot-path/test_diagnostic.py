#!/usr/bin/env python3
"""Controls for the version 2 diagnostic. They need neither Valgrind nor a server."""
import contextlib
import hashlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import diagnostic
import hot_path


def disassembly(*functions):
    """Text in the form of `objdump -d --insn-width=15`. A function is (address, name, [(length, instruction), ...])."""
    lines = []
    for address, name, instructions in functions:
        lines += ["", f"{address:016x} <{name}>:"]
        for length, instruction in instructions:
            lines.append(f"  {address:x}:\t{'90 ' * length:<45}\t{instruction}")
            address += length
    return "\n".join(lines) + "\n"


CODE = {name: {"frame": frame, "size": 1000, "call_sites": 1}
        for name, frame in (("work", 100), ("a", 10), ("b", 20), ("leaf", 40), ("text", 50), ("encode", 60))}


def one(lines=2, growth=4000, frames=("work", "a"), other=0):
    """The details of one repetition: a chain of calls through `frames`. The first function has the lines and growth."""
    functions = {name: {"lines": [], "growth": 0} for name in frames}
    functions[frames[0]] = {"lines": list(range(lines)), "growth": growth}
    return {"functions": functions, "other_growth": other, "calls": list(zip(frames, frames[1:]))}


def record(plaintext=None, encoded=None):
    """A record as it is read from a file."""
    details = {"plaintext": plaintext or [one(frames=("work", "text"))] * 3, "json": encoded or [one(frames=("work", "encode"))] * 3}
    inputs = {key: "1" * 64 for key in ("elf", "disassembly", *diagnostic.PROFILES)}
    return json.loads(diagnostic.canonical(diagnostic.build(details, CODE, inputs)))


class Code(unittest.TestCase):
    def test_the_size_includes_the_last_instruction_and_not_a_gap(self):
        code = diagnostic.parse_code(disassembly(
            (0x1000, "one", [(1, "ret")]),
            (0x1010, "jump", [(1, "push   %rbp"), (7, "sub    $0x7f8,%rsp"), (5, "call   1000 <one>"), (5, "jmp    1000 <one>")]),
            (0x1100, "padded", [(1, "ret"), (15, "data16 cs nopw 0x0(%rax,%rax,1)")])))
        self.assertEqual({function: found["size"] for function, found in code.items()}, {"one": 1, "jump": 18, "padded": 16})
        self.assertEqual(code["jump"], {"frame": 8 + 8 + 0x7f8, "size": 18, "call_sites": 0})
        self.assertEqual(code["one"]["call_sites"], 1)

    def test_a_disassembly_without_instruction_bytes_is_refused(self):
        for text in ("", "0000000000001000 <work>:\n    1000:\tpush   %rbp\n"):
            with self.assertRaises(ValueError):
                diagnostic.parse_code(text)

    def test_incomplete_or_ambiguous_evidence_is_refused(self):
        prefix = disassembly((0x1000, "work", [(1, "ret")]))
        for row in ("    1001:\tpush   %rbp", "    1001:\t9\tret", "    1001:\t" + "90 " * 16 + "\tnop",
                    "    1002:\t90\tret", "    1000:\t90\tret", "   ...", "0000000000001100 <work>:"):
            with self.subTest(row=row), self.assertRaises(ValueError):
                diagnostic.parse_code(prefix + row + "\n")

    def test_separate_definitions_resolve_only_by_exact_instruction_starts(self):
        blocks = [(0x109b0, "work", [(1, "ret")]),
                  (0x136c0, "work", [(4, "sub    $0x8,%rsp"), (1, "ret")]),
                  (0x56cc0, "work", [(3, "sub    %rax,%rsp")]),
                  (0x60000, "a", [(5, "call   109b0 <work>"), (5, "call   136c0 <work>"),
                                  (5, "call   136c0 <work>")])]
        for listing in (disassembly(*blocks), disassembly(*reversed(blocks))):
            self.assertEqual(diagnostic.parse_code(listing, {"work": {0x109b0}})["work"],
                             dict(size=1, frame=8, call_sites=1))
            self.assertEqual(diagnostic.parse_code(listing, {"work": {0x136c0, 0x136c4}})["work"],
                             dict(size=5, frame=16, call_sites=2))
            self.assertEqual(diagnostic.parse_code(listing, {"work": {0x56cc0}})["work"],
                             dict(size=3, frame=None, call_sites=0))
            # Two definitions ran, so only the larger frame is known. The third one has none, but it matters only if it ran.
            self.assertEqual(diagnostic.parse_code(listing, {"work": {0x109b0, 0x136c0}})["work"], {**diagnostic.UNKNOWN, "frame": 16})
            for pcs in (set(), {0x136c1}, {0x109b0, 0x56cc0}, {0x136c4, 0x20000}):
                with self.subTest(pcs=pcs):
                    code = diagnostic.parse_code(listing, {"work": pcs})
                    self.assertEqual(code["work"], diagnostic.UNKNOWN)
                    details = {name: [one()] * 3 for name in hot_path.WORKLOADS}
                    data = diagnostic.build(details, code, record()["inputs"])
                    self.assertTrue(diagnostic.consistent(data))
                    self.assertIn("Stack estimate, plaintext: n/a", diagnostic.report(data))
        self.assertEqual(diagnostic.parse_code(listing)["work"], diagnostic.UNKNOWN)
        ambiguous = listing.replace("call   109b0 <work>", "call   20000 <work>")
        self.assertEqual(diagnostic.parse_code(ambiguous, {"work": {0x136c0}})["work"], {**diagnostic.UNKNOWN, "frame": 16})

    def test_duplicate_overlapping_and_incomplete_definitions_are_refused(self):
        first = (0x1000, "work", [(4, "sub    $0x8,%rsp")])
        for second in ((0x1000, "work", [(1, "ret")]), (0x1000, "alias", [(1, "ret")]),
                       (0x1003, "work", [(1, "ret")]), (0x1003, "other", [(1, "ret")]),
                       (0x1100, "work", [])):
            for pair in ((first, second), (second, first)):
                with self.subTest(pair=pair), self.assertRaises(ValueError):
                    diagnostic.parse_code(disassembly(*pair))
        gap = disassembly(first, (0x1100, "work", [(1, "ret"), (1, "ret")])).replace("1101:", "1102:")
        with self.assertRaisesRegex(ValueError, "incomplete instruction bytes"):
            diagnostic.parse_code(gap, {"work": {0x1000}})

    def test_unavailable_frame_or_symbol_does_not_count_as_zero(self):
        text = disassembly((0x1000, "work", [(3, "sub    %rax,%rsp")]), (0x1100, "none", []))
        code = diagnostic.parse_code(text)
        self.assertIsNone(code["work"]["frame"])
        self.assertEqual(code["work"]["size"], 3)
        self.assertEqual(code["work"]["call_sites"], 0)
        self.assertEqual(code["none"], diagnostic.UNKNOWN)
        details = {name: [one()] * 3 for name in hot_path.WORKLOADS}
        data = diagnostic.build(details, code, record()["inputs"])
        self.assertTrue(diagnostic.consistent(data))
        self.assertIsNone(data["workloads"]["json"]["chosen"]["stack_bytes"])
        self.assertIn("Stack estimate, json: n/a", diagnostic.report(data))
        self.assertIn("| `a` | 0 | n/a | n/a | n/a |", diagnostic.report(data))


class Frames(unittest.TestCase):
    def frame(self, *instructions, ran=None):
        """The frame of a function with 4 bytes for each instruction. `ran` has the indexes that the profiles ran."""
        observed = {} if ran is None else {"work": {0x1000 + 4 * index for index in ran}}
        listing = disassembly((0x1000, "work", [(4, instruction) for instruction in instructions]))
        return diagnostic.parse_code(listing, observed)["work"]["frame"]

    def test_what_an_instruction_reserves_or_releases(self):
        for text, change in (
                ("push   %rbp", 8), ("sub    $0x58,%rsp", 0x58), ("subq   $0x58,%rsp", 0x58), ("lea    -0x58(%rsp),%rsp", 0x58),
                ("add    $0xffffffffffffff80,%rsp", 128), ("and    $0xffffffffffffffc0,%rsp", 56), ("and    $0xfffffffffffffff0,%rsp", 8),
                ("add    $0x58,%rsp", -0x58), ("sub    $0xffffffffffffff80,%rsp", -128), ("lea    0x58(%rsp),%rsp", -0x58),
                ("cmp    %r15,%rsp", 0), ("cmpq   %r15,%rsp", 0), ("mov    %rsp,%rax", 0), ("lea    -0x58(%rsp),%rax", 0),
                ("mov    %rax,(%rsp)", 0), ("sub    %rax,%rcx", 0), ("ret", 0),
                ("sub    %rax,%rsp", None), ("cmp    %r11,%rsp", None), ("mov    0xf8(%rsp),%rsp", None), ("mov    %rbp,%rsp", None),
                ("lea    -0x28(%rbp),%rsp", None), ("and    %rax,%rsp", None), ("and    $0xffffffffffffffc8,%rsp", None),
                ("and    $0x40,%rsp", None), ("xchg   %rax,%rsp", None), ("pop    %rsp", None), ("enter  $0x10,$0x0", None), ("(bad)", None)):
            with self.subTest(text):
                self.assertEqual(diagnostic.adjustment(text), change)

    def test_an_exchange_or_a_partial_write_cannot_hide_a_stack_change(self):
        for text in ("xchg   %rsp,%rax", "xadd   %rsp,(%rdi)", "mov    %eax,%esp", "dec    %sp",
                     "inc    %spl", "pushf", "leave"):
            with self.subTest(text):
                self.assertIsNone(self.frame(text))
                self.assertEqual(self.frame("nop", text, ran=[0]), 8)
        self.assertEqual(self.frame("mov    %esp,%eax", "mov    %eax,(%rsp)"), 8)

    def test_the_check_of_the_stack_limit_does_not_hide_the_frame(self):
        self.assertEqual(self.frame("sub    $0x58,%rsp", "cmp    %r15,%rsp", "jl     2000 <over>", "ret"), 96)
        self.assertEqual(self.frame("cmp    %r15,%rsp", "push   %rbx", "lea    -0x20(%rsp),%rsp", "lea    0x20(%rsp),%rsp", "ret"), 48)

    def test_an_aligned_frame_counts_the_largest_gap(self):
        # The compiler checks the limit for 0x140 bytes here: 0xf8, 8 and 64 for the alignment.
        start = ("mov    %rsp,%rax", "and    $0xffffffffffffffc0,%rsp", "sub    $0x8,%rsp", "mov    %rax,(%rsp)", "sub    $0xf8,%rsp")
        self.assertEqual(self.frame(*start, "mov    0xf8(%rsp),%rsp", "ret"), 8 + 56 + 8 + 0xf8)
        self.assertEqual(self.frame(*start, "call   1000 <work>", "mov    0xf8(%rsp),%rsp", "ret"), 8 + 56 + 8 + 0xf8)
        self.assertIsNone(self.frame("sub    $0xf8,%rsp", "mov    0xf8(%rsp),%rsp", "ret"))

    def test_an_unknown_reservation_counts_only_if_it_ran(self):
        code = ("je     2000 <other>", "sub    %rax,%rsp", "ret")
        self.assertIsNone(self.frame(*code, ran=[0, 1, 2]))
        self.assertEqual(self.frame(*code, ran=[0]), 8)

    def test_a_later_reservation(self):
        for before in (["call   1000 <work>"], ["nop"] * hot_path.PROLOGUE):
            late = len(before)
            for instruction in ("sub    $0x58,%rsp", "sub    %rax,%rsp"):
                with self.subTest(instruction, late=late):
                    self.assertIsNone(self.frame(*before, instruction))
                    self.assertIsNone(self.frame(*before, instruction, ran=[0, late]))
                    self.assertEqual(self.frame(*before, instruction, ran=[0]), 8)
            self.assertEqual(self.frame(*before, "push   $0x76fffff8"), 8)
        # The same frame again after a release, and a larger one.
        self.assertEqual(self.frame("sub    $0x58,%rsp", "call   1000 <work>", "add    $0x58,%rsp", "sub    $0x58,%rsp"), 96)
        self.assertIsNone(self.frame("sub    $0x58,%rsp", "call   1000 <work>", "add    $0x58,%rsp", "sub    $0x60,%rsp"))

    def test_a_second_reservation_without_a_sufficient_release_has_no_estimate(self):
        prefix = ("sub    $0x20,%rsp", "call   2000 <other>")
        self.assertIsNone(self.frame(*prefix, "sub    $0x20,%rsp"))
        self.assertIsNone(self.frame(*prefix, "add    $0x10,%rsp", "sub    $0x20,%rsp"))
        self.assertIsNone(self.frame(*prefix, "add    $0x20,%rsp", "sub    $0x20,%rsp", ran=[0, 1, 3]))
        self.assertEqual(self.frame(*prefix, "add    $0x10,%rsp", "sub    $0x10,%rsp"), 40)
        self.assertEqual(self.frame(*prefix, "ret", "lea    -0x20(%rsp),%rsp"), 40)

    def test_the_report_names_the_functions_without_a_frame(self):
        code = {**CODE, "work": {**CODE["work"], "frame": None}}
        data = diagnostic.build({name: [one()] * 3 for name in hot_path.WORKLOADS}, code, record()["inputs"])
        self.assertIn("Stack estimate, json: n/a (no frame evidence for 1 of 2 functions: `work`)", diagnostic.report(data))


class Evidence(unittest.TestCase):
    def test_profile_pcs_select_a_definition_and_replay_rejects_substitution(self):
        listing = disassembly((0x1000, "work", [(1, "ret")]), (0x1100, "a", [(1, "ret")]),
                              (0x1200, "work", [(1, "push   %rbp"), (1, "ret")])).encode()
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(diagnostic.subprocess, "check_output", return_value=listing):
            root = Path(tmp)
            server = root / "server"
            server.write_bytes(b"\x7fELF\x00")
            for key in diagnostic.PROFILES:
                count = int(key.split("-")[1])
                (root / key).write_text("positions: instr line\nevents: Ir\nfn=(1) work\n"
                                        f"0x1000 0 {count}\ncfn=(2) a\ncalls={count} 0\n0x1000 0 {count}\n")
            result = diagnostic.measure(server, root)
            self.assertEqual(result["functions"]["work"], dict(size=1, frame=8, call_sites=0))
            # Even a self-consistent substitution with a fresh digest must not pass same-run replay.
            details = {name: data["repetitions"] for name, data in result["workloads"].items()}
            wrong = diagnostic.parse_code(listing.decode(), {"work": {0x1200}})
            forged = diagnostic.build(details, wrong, result["inputs"])
            path = root / "diagnostic.json"
            path.write_text(diagnostic.canonical(forged))
            self.assertEqual(diagnostic.load(path)["functions"]["work"]["size"], 2)
            command = ["diagnostic.py", "report", str(path), "--server", str(server)]
            with mock.patch.object(sys, "argv", command), self.assertRaisesRegex(ValueError, "same-run inputs"):
                diagnostic.main()
            profile = root / diagnostic.PROFILES[-1]
            profile.write_text(profile.read_text().replace("0x1000", "0x1200"))
            mixed = diagnostic.measure(server, root)
            self.assertEqual(mixed["functions"]["work"], {**diagnostic.UNKNOWN, "frame": 16})
            self.assertTrue(diagnostic.consistent(mixed))

    def test_the_same_input_bytes_are_required_including_the_source_profiles(self):
        listing = disassembly((0x1000, "work", [(1, "ret")]), (0x1100, "a", [(1, "ret")])).encode()
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(diagnostic.subprocess, "check_output",
                                                                   return_value=listing) as dump:
            root = Path(tmp)
            server = root / "server"
            server.write_bytes(b"\x7fELF\x00")
            for key in diagnostic.PROFILES:
                count = int(key.split("-")[1])
                (root / key).write_text("positions: instr line\nevents: Ir\nfn=(1) work\n"
                                        f"0x1000 0 {count}\ncfn=(2) a\ncalls={count} 0\n0x1000 0 {count}\n")
            result = diagnostic.measure(server, root)
            self.assertTrue(diagnostic.consistent(result))
            inputs = result["inputs"]
            self.assertEqual(len(inputs), 14)
            for key, data in [("elf", server.read_bytes()), ("disassembly", listing),
                              *((key, (root / key).read_bytes()) for key in diagnostic.PROFILES)]:
                self.assertEqual(inputs[key], hashlib.sha256(data).hexdigest())
            path = root / "diagnostic.json"
            path.write_text(diagnostic.canonical(result))
            command = ["diagnostic.py", "report", str(path), "--server", str(server)]
            with mock.patch.object(sys, "argv", command), contextlib.redirect_stdout(io.StringIO()) as output:
                diagnostic.main()
                self.assertIn(result["sha256"], output.getvalue())
                for source in (server, root / diagnostic.PROFILES[0]):
                    before = source.read_bytes()
                    source.write_bytes(before + b"\n")
                    with self.assertRaisesRegex(ValueError, "same-run inputs"):
                        diagnostic.main()
                    source.write_bytes(before)
                dump.return_value = listing + b"\n"
                with self.assertRaisesRegex(ValueError, "same-run inputs"):
                    diagnostic.main()


class Selection(unittest.TestCase):
    """Growth for 2,000 additional requests, so 1,000 is the limit."""

    def select(self, calls):
        found = diagnostic.select(calls)
        self.assertEqual(diagnostic.select(dict(reversed(calls.items()))), found)
        return found

    def test_the_limit_applies_to_one_caller_and_to_the_sum(self):
        for count, ordinary in ((999, False), (1000, True), (1200, True)):
            expected = ({"work", "leaf"}, {("work", "leaf")}) if ordinary else (set(), set())
            self.assertEqual(self.select({("work", "leaf"): count}), expected)
        base = {("work", "a"): 2000, ("work", "b"): 2000}
        for counts, ordinary in (((600, 600), True), ((500, 500), True), ((500, 499), False)):
            shared = {("a", "leaf"): counts[0], ("b", "leaf"): counts[1]}
            functions, calls = self.select({**base, **shared})
            self.assertEqual(functions, {"work", "a", "b"} | ({"leaf"} if ordinary else set()))
            self.assertEqual(calls, set(base) | (set(shared) if ordinary else set()))

    def test_a_negative_growth_counts_in_the_sum_but_supports_nothing(self):
        base = {("work", "a"): 2000, ("work", "b"): 2000, ("a", "leaf"): 700, ("b", "leaf"): 600}
        self.assertNotIn("leaf", self.select({**base, ("sweep", "leaf"): -301})[0])
        functions, calls = self.select({**base, ("work", "leaf"): -300})
        self.assertIn("leaf", functions)
        self.assertEqual(calls, set(base))

    def test_a_rare_caller_or_call_supports_nothing(self):
        calls = {("work", "a"): 2000, ("a", "leaf"): 600, ("sweep", "leaf"): 600}
        self.assertEqual(self.select(calls), ({"work", "a", "leaf"}, {("work", "a"), ("a", "leaf")}))
        calls = {("work", "a"): 2000, ("work", "b"): 2000, ("a", "leaf"): 1200, ("b", "leaf"): 600}
        self.assertEqual(self.select(calls)[1], {("work", "a"), ("work", "b"), ("a", "leaf")})

    def test_a_recursive_call_is_not_another_caller(self):
        calls = {("work", "a"): 2000, ("work", "b"): 2000, ("a", "leaf"): 600, ("b", "leaf"): 600, ("leaf", "leaf"): 1200}
        self.assertEqual(self.select(calls), ({"work", "a", "b", "leaf"}, set(calls)))


class Details(unittest.TestCase):
    def test_every_observed_instruction_counts_with_its_sign(self):
        # `start` runs only in the low profile, and one address of `work` runs less often in the high one.
        low = {("work", 0x1000): 500, ("work", 0x1040): 90, ("start", 0x5000): 3000}, {("work", "leaf"): 500}
        high = ({("work", 0x1000): 2500, ("work", 0x1040): 50, ("leaf", 0x2000): 2000, ("sweep", 0x3000): 1000},
                {("work", "leaf"): 2500})
        found = diagnostic.detail(low, high)
        self.assertEqual(found["functions"], {"work": {"lines": {0x40}, "growth": 1960}, "leaf": {"lines": {0x80}, "growth": 2000}})
        self.assertEqual(found["other_growth"], -2000)
        total = sum(kept["growth"] for kept in found["functions"].values()) + found["other_growth"]
        self.assertEqual(total, sum(high[0].values()) - sum(low[0].values()))
        metrics = diagnostic.summarize(found, CODE)
        self.assertEqual([metrics[metric] for metric in diagnostic.METRICS], [2, 2, -1, 140])

    def test_profiles_without_an_ordinary_function_are_refused(self):
        same = {("work", 0x1000): 500}, {("work", "leaf"): 500}
        with self.assertRaises(ValueError):
            diagnostic.detail(same, same)


class Stack(unittest.TestCase):
    def deepest(self, calls, frames):
        found = diagnostic.deepest(set(frames), calls, frames)
        self.assertEqual(diagnostic.deepest(set(frames), calls[::-1], frames), found)
        return found

    def test_mutual_recursion_counts_each_function_once_in_any_order(self):
        # Version 1 gives 110 or 130, depending on the order.
        self.assertEqual(self.deepest([("a", "b"), ("b", "a"), ("x", "b")], {"a": 20, "b": 10, "x": 100}),
                         (130, [["x"], ["a", "b"]]))

    def test_a_group_is_a_conservative_estimate(self):
        # Only `a` connects `b`, `c` and `d`, so the deepest simple path is b, a, c, leaf with 111.
        calls = [("a", "b"), ("b", "a"), ("a", "c"), ("c", "a"), ("a", "d"), ("d", "a"), ("c", "leaf")]
        self.assertEqual(self.deepest(calls, {"a": 1, "b": 10, "c": 95, "d": 3, "leaf": 5}), (114, [["a", "b", "c", "d"], ["leaf"]]))

    def test_without_mutual_recursion_the_path_is_simple(self):
        calls = [("x", "a"), ("x", "b"), ("a", "leaf"), ("b", "leaf"), ("a", "a")]
        self.assertEqual(self.deepest(calls, {"x": 100, "a": 20, "b": 10, "leaf": 5}), (125, [["x"], ["a"], ["leaf"]]))

    def test_the_graph_has_limits(self):
        # 2 ** 200 paths, and more levels than Python allows for recursion.
        ladder = [(f"{side}{level}", f"{other}{level + 1}") for level in range(200) for side in "ab" for other in "ab"]
        self.assertEqual(self.deepest(ladder, {f"{side}{level}": 1 for level in range(201) for side in "ab"})[0], 201)
        chain = [(f"{level}", f"{level + 1}") for level in range(1500)]
        self.assertEqual(self.deepest(chain, {f"{level}": 1 for level in range(1501)})[0], 1501)
        frames, calls = {"a": 1, "b": 2, "c": 3}, [("a", "b"), ("b", "c")]
        for functions, edges, refused in ((3, 2, False), (2, 2, True), (3, 1, True)):
            with mock.patch.multiple(diagnostic, MAX_FUNCTIONS=functions, MAX_CALLS=edges):
                with self.assertRaises(ValueError) if refused else contextlib.nullcontext():
                    self.assertEqual(self.deepest(calls, frames)[0], 6)


class Record(unittest.TestCase):
    def test_each_metric_has_the_details_of_its_own_repetition(self):
        found = record([one(5, 10000, ("work", "a"), 4000), one(7, 6000, ("work", "text"), 6000),
                        one(9, 8000, ("work", "leaf"), 2000)])
        workload = found["workloads"]["plaintext"]
        self.assertEqual(workload["chosen"], {"code_lines": 1, "instructions": 2, "other_instructions": 0, "stack_bytes": 2})
        self.assertEqual([one["stack_bytes"] for one in workload["repetitions"]], [110, 150, 140])
        self.assertEqual(diagnostic.chosen(found, "plaintext", "stack_bytes")["path"], [["work"], ["leaf"]])
        self.assertEqual(set(diagnostic.by_name(found, "plaintext")), {"work", "text"})

    def test_exact_marginals_choose_the_repetition_before_display_rounding(self):
        # All six displayed figures tie. The exact medians are from different repetitions.
        rows = [one(growth=4003, other=-4002), one(growth=4001, other=-4003), one(growth=4002, other=-4001)]
        found = record(rows)["workloads"]["plaintext"]
        self.assertEqual(found["chosen"]["instructions"], 2)
        self.assertEqual(found["chosen"]["other_instructions"], 0)
        self.assertEqual([(row["instructions"], row["other_instructions"]) for row in found["repetitions"]],
                         [(2, -2)] * 3)

    def test_the_first_repetition_wins_a_tie(self):
        found = record([one(9, 8000), one(7, 8000), one(7, 6000)])
        self.assertEqual(found["workloads"]["plaintext"]["chosen"],
                         {"code_lines": 1, "instructions": 0, "other_instructions": 0, "stack_bytes": 0})


class Loading(unittest.TestCase):
    def run_report(self, current, previous=None):
        """The output of `report`. A record is a value to store, or None for no file."""
        with tempfile.TemporaryDirectory() as directory:
            paths = [Path(directory, name) for name in ("diagnostic.json", "previous.json")]
            for path, value in zip(paths, (current, previous)):
                if value is not None:
                    path.write_text(value if isinstance(value, str) else json.dumps(value))
            command = ["diagnostic.py", "report", str(paths[0]), "--previous", str(paths[1]), "--revision", "abc"]
            output = io.StringIO()
            with mock.patch.object(sys, "argv", command), contextlib.redirect_stdout(output):
                diagnostic.main()
            return output.getvalue()

    def refused(self):
        """(What is wrong, a record that must be refused)."""
        yield from (("empty", ""), ("a list", "[]"), ("no version", {}))
        for version in (None, 1, 3, "2", 2.0):
            yield f"version {version!r}", {**record(), "version": version}

        def changed(name, change):
            found = record([one(5, 10000), one(7, 6000, ("work", "text")), one(9, 8000, ("work", "leaf"))])
            change(found, found["workloads"]["plaintext"], found["workloads"]["plaintext"]["repetitions"][1])
            # A matching checksum cannot excuse a malformed record or a wrong median.
            if name not in ("digest substitution", "no sha256"):
                found.pop("sha256")
                found["sha256"] = hashlib.sha256(diagnostic.canonical(found).encode()).hexdigest()
            return name, found

        for part in ("requests", "workloads", "functions", "inputs", "sha256"):
            yield changed(f"no {part}", lambda found, workload, middle: found.pop(part))
        yield changed("missing profile", lambda found, *_: found["inputs"].pop(diagnostic.PROFILES[0]))
        yield changed("unknown input", lambda found, *_: found["inputs"].update(extra="a" * 64))
        yield changed("digest substitution", lambda found, *_: found["inputs"].update(elf="b" * 64))
        yield changed("malformed digest", lambda found, *_: found["inputs"].update(disassembly="not a digest"))
        for part in ("chosen", "repetitions"):
            yield changed(f"no {part}", lambda found, workload, middle: workload.pop(part))
        for part in record()["workloads"]["json"]["repetitions"][0]:
            yield changed(f"no {part} in a repetition", lambda found, workload, middle: middle.pop(part))
        for metric in diagnostic.METRICS:
            yield changed(f"no chosen {metric}", lambda found, workload, middle: workload["chosen"].pop(metric))
            for wrong in (0, 1, 2, 3, None):
                name, found = changed(f"{metric} from repetition {wrong}", lambda *_: None)
                chosen = found["workloads"]["plaintext"]["chosen"]
                if chosen[metric] != wrong:
                    chosen[metric] = wrong
                    yield name, found
            yield changed(f"another {metric}", lambda found, workload, middle: middle.update({metric: middle[metric] + 1}))
            yield changed(f"{metric} is not an integer",
                          lambda found, workload, middle: middle.update({metric: float(middle[metric])}))
        yield changed("other requests", lambda found, workload, middle: found.update(requests=1000))
        yield changed("no json", lambda found, workload, middle: found["workloads"].pop("json"))
        yield changed("another workload", lambda found, workload, middle: found["workloads"].update(other=workload))
        yield changed("two repetitions", lambda found, workload, middle: workload["repetitions"].pop())
        yield changed("repetitions in another order", lambda found, workload, middle: workload["repetitions"].reverse())
        yield changed("the path of another repetition",
                      lambda found, workload, middle: middle.update(path=workload["repetitions"][0]["path"]))
        yield changed("the functions of another repetition",
                      lambda found, workload, middle: middle.update(functions=workload["repetitions"][0]["functions"]))
        yield changed("no functions", lambda found, workload, middle: middle.update(functions={}, calls=[]))
        yield changed("one more line", lambda found, workload, middle: middle["functions"]["work"]["lines"].append(99))
        yield changed("a line twice", lambda found, workload, middle: middle["functions"]["work"]["lines"].append(6))
        yield changed("a negative line", lambda found, workload, middle: middle["functions"]["work"]["lines"].insert(0, -1))
        yield changed("a fractional growth", lambda found, workload, middle: middle["functions"]["work"].update(growth=6000.0))
        yield changed("another growth", lambda found, workload, middle: middle["functions"]["work"].update(growth=1))
        yield changed("a fractional other growth", lambda found, workload, middle: middle.update(other_growth=0.0))
        yield changed("no call", lambda found, workload, middle: middle["calls"].clear())
        yield changed("a call twice", lambda found, workload, middle: middle["calls"].append(["work", "text"]))
        yield changed("a call of an unknown function", lambda found, workload, middle: middle["calls"].append(["work", "x"]))
        yield changed("an unknown field", lambda found, workload, middle: middle.update(note=1))
        yield changed("no code of a function", lambda found, workload, middle: found["functions"].pop("text"))
        yield changed("code of an unused function", lambda found, workload, middle: found["functions"].update(x=CODE["a"]))
        yield changed("another frame", lambda found, workload, middle: found["functions"]["text"].update(frame=58))
        yield changed("a frame below the return address", lambda found, workload, middle: found["functions"]["a"].update(frame=0))
        yield changed("a negative size", lambda found, workload, middle: found["functions"]["text"].update(size=-1))
        yield changed("no size", lambda found, workload, middle: found["functions"]["text"].pop("size"))

    def test_a_consistent_record_is_accepted(self):
        text = self.run_report(record(), record())
        self.assertIn("What changed since `abc`", text)
        self.assertNotIn("not comparable", text)

    def test_a_record_that_does_not_follow_from_its_details_is_refused(self):
        for name, current in self.refused():
            with self.subTest(name), self.assertRaises(ValueError):
                self.run_report(current, record())
        with self.assertRaises(FileNotFoundError):
            self.run_report(None, record())

    def test_such_an_earlier_record_is_not_compared(self):
        for name, previous in (("no file", None), *self.refused()):
            with self.subTest(name):
                text = self.run_report(record(), previous)
                self.assertIn("The earlier record is not comparable: ", text)
                self.assertIn("No comparison with an earlier version 2 record is available.", text)
                self.assertNotIn("What changed since", text)

    def test_a_record_too_large_for_the_estimate_is_refused(self):
        current = record()
        with mock.patch.object(diagnostic, "MAX_FUNCTIONS", 1), self.assertRaises(ValueError):
            self.run_report(current)


class Report(unittest.TestCase):
    def test_both_workloads_show_their_own_functions_and_stack(self):
        after = record(encoded=[one(5, frames=("work", "encode"))] * 3)
        text = diagnostic.report(after)
        for name, function, total in (("plaintext", "text", 150), ("json", "encode", 160)):
            section = text.split(f"### Largest functions, {name}\n")[1].split("###")[0]
            self.assertIn(f"Stack estimate, {name}: `work` 100 → `{function}` {total - 100}\n", section)
            self.assertIn(f"| `{function}` | 0 | 1,000 | {total - 100} | 1 |", section)
            self.assertIn(f"| {name} | Stack estimate, bytes | {total} |", text)
        text = diagnostic.report(after, record(), "abc")
        self.assertIn("| None |", text.split("on `master`, plaintext\n")[1].split("###")[0])
        self.assertIn("| `work` | 2 → 5 | 1,000 | 100 | 1 |", text.split("on `master`, json\n")[1])
        self.assertIn("| json | 64-byte code lines | 2 | 5 |", text)

    def test_a_missing_name_is_not_reported_as_inlined(self):
        text = diagnostic.report(record([one(frames=("work", "leaf"))] * 3), record(), "abc")
        self.assertIn("| `leaf` (new on this path) | 0 | 0 → 1,000 | 0 → 40 | 0 → 1 |", text)
        self.assertIn("| `text` (gone from this path) | 0 | 1,000 → 0 | 50 → 0 | 1 → 0 |", text)
        self.assertIn("can be inlined, renamed or no longer called", text)

    def test_a_group_is_labelled_as_an_estimate(self):
        looped = one(frames=("work", "a", "b"))
        looped["calls"].append(("b", "a"))
        text = diagnostic.report(record([looped] * 3))
        self.assertIn("`work` 100 → (`a` 10 + `b` 20: conservative estimate, not a simple path)\n", text)
        self.assertEqual(text.count("not a simple path"), 1)

    def test_the_report_and_the_gate_stay_separate(self):
        self.assertIn("has no budget and does not decide the check", diagnostic.report(record()))
        # The gate cannot read a version 2 record as its own result.
        budget = json.loads((HERE / "budget.json").read_text())
        with self.assertRaises(KeyError):
            hot_path.exceeded(record(), budget)


if __name__ == "__main__":
    unittest.main()
