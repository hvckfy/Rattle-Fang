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
        rows = [{"cell": label, "row": {"repetition": r, "framework": arm},
                 "validated": {"eligible_for_latency_comparison": True, "metrics": {"rps": 1000}}}
                for r in range(1, measure.REPETITIONS + 1) for arm in measure.ARMS]
        self.assertEqual(measure.analyze(rows)[label]["status"], "measured-review-required")
        self.assertEqual(measure.analyze(rows)[label]["intervals"]["rps"]["head_base"]["percent"], 0)
        self.assertEqual(measure.analyze(rows[:-1])[label]["status"], "incomplete-or-wire-error")
        rows[-1]["validated"]["eligible_for_latency_comparison"] = False
        rejected = measure.analyze(rows)[label]
        self.assertEqual(rejected["status"], "generator-limited-or-rate-missed")
        self.assertEqual(rejected["intervals"], {})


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
            return subprocess.run([sys.executable, "-I", str(Path(__file__).with_name("check_native.py")),
                                   "--graph", str(root / "graph.json"), "--workspace", str(root),
                                   "--record", str(root / "receipt.json"), "--revision", measure.HEAD,
                                   "--role", "owned"], capture_output=True, text=True, timeout=30)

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



if __name__ == "__main__":
    unittest.main()
