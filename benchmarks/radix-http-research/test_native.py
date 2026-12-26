#!/usr/bin/env python3
"""Finite fixture/source receipt controls (hosted CI only).

Synthetic envelopes below do not prove a graph. The real strict graph
checker independently rejects 68 actual corruptions for each arm.
"""
import copy
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_native as native
import strict_build_inputs as source


class NativeControls(unittest.TestCase):
    def test_exact_radix_revision_roles(self):
        self.assertTrue(native.exact_arm(native.BASE,native.BASE_TREE,"radix-http"))
        self.assertTrue(native.exact_arm(native.HEAD,native.HEAD_TREE,"radix-http"))
        for revision,tree,role in ((native.BASE,native.BASE_TREE,"owned"),
                                   (native.HEAD,native.HEAD_TREE,"ordinary"),
                                   (native.BASE,native.HEAD_TREE,"radix-http"),
                                   (native.HEAD,native.BASE_TREE,"radix-http"),
                                   ("0"*40,native.BASE_TREE,"radix-http")):
            self.assertFalse(native.exact_arm(revision,tree,role))

    def test_exact_shared_fixture_and_wrong_source(self):
        repo=Path(__file__).resolve().parents[2]
        fixture=Path(__file__).with_name("radix_server.rt").resolve()
        self.assertEqual(source.digest(source.fixture_bytes("radix-http",repo,fixture))["sha256"],
                         source.FIXTURE_PINS["radix-http"]["sha256"])
        for kind,path in (("ordinary",fixture),("radix-http",None),("unknown",None)):
            with self.subTest(kind=kind,path=path),self.assertRaises(ValueError):
                source.fixture_bytes(kind,repo,path)
        with tempfile.TemporaryDirectory() as temp:
            fake=Path(temp)/"radix_server.rt"
            fake.write_bytes(b"wrong fixture")
            with self.assertRaises(ValueError):
                source.fixture_bytes("radix-http",repo,fake)
            fake.unlink()
            fake.symlink_to(fixture)
            with self.assertRaises(ValueError):
                source.fixture_bytes("radix-http",repo,fake)
            fake.unlink()
            fake.symlink_to(Path(temp)/"missing")
            with self.assertRaises(ValueError):
                source.fixture_bytes("radix-http",repo,fake)

    def test_receipt_identity_corruption_not_actual_graph_proof(self):
        fixture = {"kind": "radix-http", **source.FIXTURE_PINS["radix-http"]}
        compiler = {"bytes": 1, "sha256": source.RATTLE_COMPILER_SHA256}
        src = {"schema": "strict-controlled-source-2", "revision": native.BASE, "tree": native.BASE_TREE,
               "fixture": fixture, "overlay": {"fang_server.rt": source.FIXTURE_PINS["radix-http"]},
               "rattle": {"revision": source.RATTLE, "compiler": compiler}}
        raw = source.canonical_json(src)
        projection = b"synthetic envelope only; not a graph"
        report = {"schema": "strict-controlled-graph-2", "revision": native.BASE, "tree": native.BASE_TREE,
                  "explicit_no_fallback": True, "negative_controls": list(native.graph.CONTROL_NAMES),
                  "raw_graph_sha256": "1" * 64, "projection_sha256": source.digest(projection)["sha256"]}
        elf = b"\x7fELF synthetic envelope only; not an executable"
        image = {"schema": "strict-controlled-image-2", "revision": native.BASE, "tree": native.BASE_TREE,
                 "fixture": fixture, "compiler": compiler, "no_axiom_ledger": True,
                 "graph_sha256": report["raw_graph_sha256"], "source_manifest_sha256": source.digest(raw)["sha256"],
                 **{key: source.digest(elf) for key in ("verdict", "published", "installed")}}
        native.artifact_identity(src, report, image, projection, raw, elf)
        cases = (
            (0, "tree", native.HEAD_TREE),
            (0, "fixture", {"kind": "wrong", **source.FIXTURE_PINS["radix-http"]}),
            (1, "explicit_no_fallback", False),
            (1, "negative_controls", list(native.graph.CONTROL_NAMES)[:-1]),
            (1, "projection_sha256", "0" * 64),
            (2, "no_axiom_ledger", False),
            (2, "installed", source.digest(b"wrong image")),
            (2, "compiler", {"bytes": 1, "sha256": "0" * 64}),
            (2, "source_manifest_sha256", "0" * 64),
        )
        for index, key, bad in cases:
            mutated = copy.deepcopy([src, report, image])
            mutated[index][key] = bad
            with self.subTest(index=index, key=key), self.assertRaises(ValueError):
                native.artifact_identity(*mutated, projection, raw, elf)
        with self.assertRaises(ValueError):
            native.artifact_identity(src, report, image, b"wrong projection", raw, elf)
        with self.assertRaises(ValueError):
            native.artifact_identity(src, report, image, projection, raw, b"wrong executable")


if __name__ == "__main__":
    unittest.main()
