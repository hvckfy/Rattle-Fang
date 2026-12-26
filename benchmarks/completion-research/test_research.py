#!/usr/bin/env python3
"""Finite fixture controls; run only in hosted research CI."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import measure


class MeasurementControls(unittest.TestCase):
    def test_bad_tails_and_incomplete_pairs(self):
        for value in ([], [0], [1, -1], [True]):
            with self.assertRaises(ValueError):
                measure.tails(value)
        with self.assertRaises(ValueError):
            measure.interval([0] * (measure.REPETITIONS - 1))
        self.assertEqual(measure.interval([0] * measure.REPETITIONS)["percent"], 0)

    def test_incomplete_or_limited_cell_never_gets_intervals(self):
        label = measure.CELLS[0][0]
        rows = [{"phase": measure.CELL_PHASE[label], "cell": label,
                 "row": {"repetition": r, "framework": arm},
                 "validated": {"eligible_for_latency_comparison": True, "metrics": {"rps": 1000}}}
                for r in range(1, measure.REPETITIONS + 1) for arm in measure.ARMS]
        self.assertEqual(measure.analyze(rows)[label]["status"], "measured-review-required")
        self.assertEqual(measure.analyze(rows)[label]["intervals"]["rps"]["head_base"]["percent"], 0)
        self.assertEqual(measure.analyze(rows[:-1])[label]["status"], "incomplete-or-wire-error")
        rows[-1]["validated"]["eligible_for_latency_comparison"] = False
        rejected = measure.analyze(rows)[label]
        self.assertEqual(rejected["status"], "generator-limited-or-rate-missed")
        self.assertEqual(rejected["intervals"], {})

    def test_exact_repeat_plan_preserves_original_order_and_adds_fixed_control(self):
        confirmation = (
            ("mixed-20-low", "mixed", 20, 1000),
            ("mixed-20-high", "mixed", 20, 4000),
            ("mixed-zero", "mixed", 0, 4000),
            ("fast-only", "plaintext", 0, 4000),
        )
        target = (("mixed-zero-low", "mixed", 0, 2000),)
        orders = (("base-1", "head-1", "head-2", "base-2"),
                  ("head-1", "base-2", "base-1", "head-2"),
                  ("base-2", "head-2", "head-1", "base-1"),
                  ("head-2", "base-1", "base-2", "head-1"))
        self.assertEqual(measure.CELLS, confirmation + target)
        blocks = list(measure.plan_blocks())
        self.assertEqual(len(blocks), 16)
        for rep in range(1, 9):
            rotate = (rep - 1) % 4
            order = orders[rotate]
            self.assertEqual(blocks[rep - 1],
                             ("confirmation", rep, confirmation[rotate:] + confirmation[:rotate], order))
            self.assertEqual(blocks[8 + rep - 1], ("targeted-low", rep, target, order))
        keys = [(phase, rep, cell[0], arm) for phase, rep, cells, arms in blocks
                for cell in cells for arm in arms]
        self.assertEqual(len(keys), 160)
        self.assertEqual(len(set(keys)), 160)
        self.assertEqual(sum(phase == "confirmation" for phase, *_ in keys), 128)
        self.assertEqual(sum(phase == "targeted-low" for phase, *_ in keys), 32)

    def test_targeted_cell_cannot_substitute_for_original_or_ignore_limitation(self):
        label = "mixed-zero-low"
        rows = [{"phase": "targeted-low", "cell": label,
                 "row": {"repetition": r, "framework": arm},
                 "validated": {"eligible_for_latency_comparison": True, "metrics": {"rps": 2000}}}
                for r in range(1, 9) for arm in measure.ARMS]
        results = measure.analyze(rows)
        self.assertEqual(results[label]["status"], "measured-review-required")
        self.assertEqual(results["mixed-zero"]["status"], "incomplete-or-wire-error")
        wrong_phase = copy.deepcopy(rows)
        wrong_phase[0]["phase"] = "confirmation"
        self.assertEqual(measure.analyze(wrong_phase)[label]["status"], "incomplete-or-wire-error")
        rows[0]["validated"]["eligible_for_latency_comparison"] = False
        rejected = measure.analyze(rows)[label]
        self.assertEqual(rejected["status"], "generator-limited-or-rate-missed")
        self.assertEqual(rejected["intervals"], {})
        self.assertEqual(measure.analyze(rows[:-1])[label]["status"], "incomplete-or-wire-error")


class NativeControls(unittest.TestCase):
    verdict = "bazel-out/k8-fastbuild/bin/server.verdict"
    program = "bazel-out/k8-fastbuild/bin/server"

    def graph(self):
        body = "bazel-out/k8-fastbuild/bin/server.rtb"
        theorem = "bazel-out/k8-fastbuild/bin/server.theorem"
        return {
            "targets": [{"id": 1, "label": "//:server"}, {"id": 2, "label": "//:other"}],
            "pathFragments": [{"id": 1, "label": "bazel-out"},
                              {"id": 2, "label": "k8-fastbuild", "parentId": 1},
                              {"id": 3, "label": "bin", "parentId": 2},
                              {"id": 4, "label": "server.verdict", "parentId": 3},
                              {"id": 5, "label": "server", "parentId": 3},
                              {"id": 6, "label": "server.rt"},
                              {"id": 7, "label": "server.rtb", "parentId": 3},
                              {"id": 8, "label": "server.theorem", "parentId": 3},
                              {"id": 9, "label": "wrong.rt"}],
            "artifacts": [{"id": 10, "pathFragmentId": 4}, {"id": 11, "pathFragmentId": 5},
                          {"id": 12, "pathFragmentId": 6}, {"id": 13, "pathFragmentId": 7},
                          {"id": 14, "pathFragmentId": 8}, {"id": 15, "pathFragmentId": 9}],
            "depSetOfFiles": [{"id": 1, "directArtifactIds": [10]},
                              {"id": 2, "directArtifactIds": [12]},
                              {"id": 3, "directArtifactIds": [12]},
                              {"id": 4, "directArtifactIds": [13, 14]}],
            "actions": [
                {"targetId": 1, "mnemonic": "RattleVerdict", "outputIds": [10], "inputDepSetIds": [4],
                 "arguments": ["external/rattle+/rattle", "verdict", "-O3", "--no-fallback",
                               "--output", self.verdict, "--bodies", body, theorem]},
                {"targetId": 1, "mnemonic": "RattlePublish", "outputIds": [11], "inputDepSetIds": [1],
                 "arguments": ["/bin/bash", "-c", 'cp "$1" "$2"', "", self.verdict, self.program]},
                {"targetId": 1, "mnemonic": "RattleBodies", "outputIds": [13], "inputDepSetIds": [2],
                 "arguments": ["external/rattle+/rattle", "bodies", "--output", body, "server.rt"]},
                {"targetId": 1, "mnemonic": "RattleTheorem", "outputIds": [14], "inputDepSetIds": [3],
                 "arguments": ["external/rattle+/rattle", "theorem", "--output", theorem, "server.rt"]},
            ],
        }

    def invoke(self, graph, bad_bytes=False):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            verdict, program = root / self.verdict, root / self.program
            verdict.parent.mkdir(parents=True)
            verdict.write_bytes(b"fixture")
            program.write_bytes(b"changed" if bad_bytes else b"fixture")
            program.chmod(0o755)
            for name in ("server.rt", "BUILD.bazel"):
                (root / name).write_text("finite fixture")
            (root / "graph.json").write_text(json.dumps(graph))
            result = subprocess.run([sys.executable, "-I", str(Path(__file__).with_name("check_native.py")),
                                     "--graph", str(root / "graph.json"), "--workspace", str(root),
                                     "--record", str(root / "receipt.json"), "--revision", measure.HEAD,
                                     "--role", "owned"], capture_output=True, text=True, timeout=30)
            flags = root / "receipt.flags.json"
            result.flag_receipt = json.loads(flags.read_text()) if flags.exists() else None
            return result

    def test_exact_native_and_refusals(self):
        good = self.graph()
        accepted = self.invoke(good)
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        for label, change, reason in (
            ("fallback", lambda g: g["actions"][0]["arguments"].remove("--no-fallback"), "does not require the no-fallback proof"),
            ("optimization", lambda g: g["actions"][0]["arguments"].remove("-O3"), "does not use O3"),
            ("axiom", lambda g: g["actions"][0]["arguments"].append("--axiom"), "unapproved proof flag"),
            ("wrong publication inputs", lambda g: g["depSetOfFiles"][0]["directArtifactIds"].append(11),
             "publication reads more or less"),
            ("wrong publication command", lambda g: g["actions"][1]["arguments"].__setitem__(2, "true"),
             "unexpected research publication command"),
            ("wrong publication kind", lambda g: g["actions"][1].__setitem__("mnemonic", "Action"),
             "publication has ambiguous owner or kind"),
            ("drop body fixture input", lambda g: g["depSetOfFiles"][1]["directArtifactIds"].remove(12),
             "fixture root is missing"),
            ("wrong body fixture input", lambda g: g["depSetOfFiles"][1]["directArtifactIds"].__setitem__(0, 15),
             "fixture root is missing"),
            ("extra fixture input", lambda g: g["depSetOfFiles"][1]["directArtifactIds"].append(15),
             "source action reads an unexpected own Rattle source"),
            ("wrong body root argv", lambda g: g["actions"][2]["arguments"].__setitem__(-1, "wrong.rt"),
             "fixture root is missing"),
            ("drop theorem fixture input", lambda g: g["depSetOfFiles"][2]["directArtifactIds"].remove(12),
             "fixture root is missing"),
            ("wrong theorem fixture input", lambda g: g["depSetOfFiles"][2]["directArtifactIds"].__setitem__(0, 15),
             "fixture root is missing"),
            ("wrong theorem root argv", lambda g: g["actions"][3]["arguments"].__setitem__(-1, "wrong.rt"),
             "fixture root is missing"),
            ("unexpected body owner", lambda g: g["actions"][2].__setitem__("targetId", 2),
             "wrong owner or action kind for fixture bodies"),
            ("unexpected theorem role", lambda g: g["actions"][3].__setitem__("mnemonic", "RattleBodies"),
             "wrong owner or action kind for fixture theorem"),
            ("unexpected theorem output", lambda g: g["actions"][3]["arguments"].__setitem__(3, self.verdict),
             "wrong command or declared output for fixture theorem"),
            ("verdict misses body input", lambda g: g["depSetOfFiles"][3]["directArtifactIds"].remove(13),
             "verdict misses the exact fixture body or theorem artifact"),
            ("verdict misses theorem input", lambda g: g["depSetOfFiles"][3]["directArtifactIds"].remove(14),
             "verdict misses the exact fixture body or theorem artifact"),
            ("wrong body argument role", lambda g: g["actions"][0]["arguments"].__setitem__(6, "--contracts"),
             "verdict does not name its fixture body as a body"),
            ("theorem missing final position", lambda g: g["actions"][0]["arguments"].append("extra"),
             "verdict does not name its own fixture theorem in the final position"),
            ("second body producer", lambda g: g["actions"].append(copy.deepcopy(g["actions"][2])),
             "missing or competing producer of fixture bodies"),
            ("generated root fixture", lambda g: g["actions"].append({"targetId": 2, "mnemonic": "Action",
                                                                      "outputIds": [12]}),
             "fixture source is not an original input"),
        ):
            with self.subTest(label=label):
                graph = copy.deepcopy(good)
                change(graph)
                refused = self.invoke(graph)
                self.assertNotEqual(refused.returncode, 0)
                self.assertIn(reason, refused.stderr)
        changed = self.invoke(good, bad_bytes=True)
        self.assertNotEqual(changed.returncode, 0)
        self.assertIn("published executable differs from the verdict", changed.stderr)


    def standard_graph(self):
        graph = self.graph()
        # Independent inventory: seven pinned production theorem/typing pairs
        # and both unsliced test theorem roles for every standard crate.
        modules = {
            "core": ["any-outline-unproved", "mem-unproved", "object-unproved",
                     "slice-disjoint-unproved"],
            "alloc": ["alloc-unproved", "object-unproved", "vec-unproved"],
            "std": ["error-unproved", "object-unproved", "rc-object-counts-unproved",
                    "string-unproved", "sync-arc-object-counts-unproved"],
            "access": [], "global": [], "heap": [], "os": [],
        }
        paths = {}
        def artifact(name):
            if name in paths:
                return paths[name]
            fragment = len(graph["pathFragments"]) + 20
            graph["pathFragments"].append({"id": fragment, "label": name})
            identifier = len(graph["artifacts"]) + 30
            graph["artifacts"].append({"id": identifier, "pathFragmentId": fragment})
            paths[name] = identifier
            return identifier
        for crate, omitted in modules.items():
            output_prefix = f"bazel-out/k8-fastbuild/bin/external/rattle+/library/{crate}/{crate}"
            root = f"external/rattle+/library/{crate}/src/lib.rt"
            for tests in (False, True):
                target = len(graph["targets"]) + 1
                graph["targets"].append({"id": target, "label":
                    f"@@rattle+//library/{crate}:{crate}" + (".tests" if tests else "")})
                roles = ("tests.theorem", "tests.linked-theorem") if tests else ("theorem", "typing")
                for role in roles:
                    step = "typing" if role == "typing" else "theorem"
                    output = output_prefix + "." + role
                    words = ["bazel-out/k8-fastbuild/bin/external/rattle+/rattle", step,
                             "--crate-name", crate, "--output", output]
                    if tests:
                        words.append("--tests")
                    if step == "theorem":
                        for name in omitted:
                            words.extend(("--unproved-module", name))
                        if not tests:
                            words.append("--sliced")
                        words.extend(("--untracked", root))
                        source = root
                    else:
                        source = output_prefix + ".theorem"
                        words.extend((source, "--sliced"))
                    input_set = len(graph["depSetOfFiles"]) + 1
                    graph["depSetOfFiles"].append({"id": input_set, "directArtifactIds": [artifact(source)]})
                    graph["actions"].append({"targetId": target, "mnemonic":
                         "RattleTheorem" if step == "theorem" else "RattleTyping",
                         "outputIds": [artifact(output), artifact(output + ".cache")],
                         "inputDepSetIds": [input_set], "arguments": words})
        return graph

    def test_pinned_standard_flags_are_not_application_waivers(self):
        good = self.standard_graph()
        accepted = self.invoke(good)
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        self.assertEqual(len(accepted.flag_receipt["standard_proof_roles"]), 28)
        self.assertEqual(accepted.flag_receipt["approved_upstream_slice_actions"], 14)
        self.assertEqual(accepted.flag_receipt["approved_upstream_module_actions"], 9)
        # Equivalent fully expanded versus parameter-file invocation.
        variation = copy.deepcopy(good)
        action = variation["actions"][4]
        action["paramFiles"] = [{"execPath": "core.args", "arguments": action["arguments"][2:]}]
        action["arguments"] = action["arguments"][:2] + ["@core.args"]
        equivalent = self.invoke(variation)
        self.assertEqual(equivalent.returncode, 0, equivalent.stderr)
        self.assertEqual(equivalent.flag_receipt, accepted.flag_receipt)
        def args(g, index=4):
            return g["actions"][index]["arguments"]
        def replace(g, old, new, index=4):
            words = args(g, index)
            words[words.index(old)] = new
        def add_param(g, tokens):
            action = g["actions"][0]
            action["arguments"].insert(2, "@hidden.args")
            action["paramFiles"] = [{"execPath": "hidden.args", "arguments": tokens}]
        for label, change in (
            ("root unproved", lambda g: args(g, 0).extend(("--unproved-module", "mem-unproved"))),
            ("root sliced", lambda g: args(g, 0).append("--sliced")),
            ("root fallback", lambda g: args(g, 0).append("--fallback")),
            ("root hidden axiom", lambda g: add_param(g, ["--axiom=evil"])),
            ("unreferenced param", lambda g: g["actions"][4].update(paramFiles=[
                {"execPath": "unused.args", "arguments": ["--axiom=evil"]}])),
            ("unresolved param", lambda g: args(g, 4).append("@missing")),
            ("cyclic param", lambda g: add_param(g, ["@hidden.args"])),
            ("wrong upstream repo", lambda g: g["targets"][2].update(
                label="@@rattle+other//library/core:core")),
            ("wrong upstream package", lambda g: g["targets"][2].update(
                label="@@rattle+//other/core:core")),
            ("Fang target", lambda g: g["targets"][2].update(label="@@fang+//:fang")),
            ("wrong standard compiler", lambda g: args(g).__setitem__(0, "external/other/rattle")),
            ("wrong crate", lambda g: replace(g, "core", "std")),
            ("wrong module", lambda g: replace(g, "mem-unproved", "new-unproved")),
            ("wrong flag shape", lambda g: replace(g, "--unproved-module", "--unproved-module=mem-unproved")),
            ("missing module", lambda g: args(g).__delitem__(slice(6, 8))),
            ("duplicate module", lambda g: args(g).__setitem__(9, "any-outline-unproved")),
            ("missing slice", lambda g: args(g).remove("--sliced")),
            ("duplicate slice", lambda g: args(g).insert(-2, "--sliced")),
            ("slice with value", lambda g: args(g).insert(-2, "wrong")),
            ("wrong slice form", lambda g: replace(g, "--sliced", "--sliced=true")),
            ("wrong action mnemonic", lambda g: g["actions"][4].update(mnemonic="RattleBodies")),
            ("wrong output", lambda g: args(g).__setitem__(5, self.verdict)),
            ("wrong graph output", lambda g: g["actions"][4]["outputIds"].__setitem__(0, 10)),
            ("duplicate graph output", lambda g: g["actions"][4]["outputIds"].append(
                g["actions"][4]["outputIds"][0])),
            ("wrong graph input", lambda g: g["depSetOfFiles"][4]["directArtifactIds"].__setitem__(0, 12)),
            ("wrong source root", lambda g: args(g).__setitem__(-1, "other.rt")),
            ("standard typing omission", lambda g: args(g, 5).extend(("--unproved-module", "mem-unproved"))),
            ("sliced test theorem", lambda g: args(g, 6).insert(-2, "--sliced")),
            ("untagged test theorem", lambda g: args(g, 6).remove("--tests")),
            ("standard axiom", lambda g: args(g).extend(("--axiom", "evil"))),
            ("unknown standard option", lambda g: args(g).append("--profile")),
            ("duplicate proof action", lambda g: g["actions"].append(copy.deepcopy(g["actions"][4]))),
        ):
            with self.subTest(label=label):
                graph = copy.deepcopy(good)
                change(graph)
                refused = self.invoke(graph)
                self.assertNotEqual(refused.returncode, 0)
                self.assertIn("unapproved proof flag", refused.stderr)
                self.assertNotIn("evil", refused.stderr)
                self.assertIsNotNone(refused.flag_receipt)
                self.assertIn("refusal", refused.flag_receipt)
                self.assertNotIn("evil", json.dumps(refused.flag_receipt))


if __name__ == "__main__":
    unittest.main()
