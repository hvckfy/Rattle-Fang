"""Finite refusal controls for the hosted primary-only diagnostic receipt."""
import copy
from pathlib import Path, PurePosixPath
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check

HASHES = ["a" * 64, "b" * 64, check.RUNNER_SHA]
HOST = [0, 1, 2, 3]


def fixture():
    names = [check.NATIVE, *check.BENCH]
    lines = ["ROUTER_EXEC _main 0-3 0 " + " ".join(HASHES) + " primary-only 180", "ok      " + check.NATIVE]
    for name, count in check.BENCH.items():
        for key in check.expected_rows(count):
            n, depth, case, layout, mode, rep = key
            status, ident = check.CASES[case]
            if ident is None:
                ident = 1 if case == "first" else n
            value = {"winner": ident, "body-limits": 64 if case == "reader" else 0,
                "dispatch": status * 65536 + (ident if status == 200 else 0),
                "entry-run": 200 * 65536 + ident, "route-policy": int(layout == "mounted"),
                "log-label": 1}[mode]
            operations, warmup = check.budget(n, case, mode)
            lines.append(f"ROUTER_SAMPLE {n} {depth} {case} {layout} {mode} {rep} {operations} {warmup} 100 {operations*value}")
        lines.append("ok      " + name)
    lines += [f"{len(names)} passed, 0 failed"]
    manifest = "\n".join(f"{i:x} {name}" for i, name in enumerate(names, 1)).encode()
    return lines, manifest


def native_bytes(lines):
    return ("\n".join(lines) + "\n").encode()


class SyntheticGraph:
    def __init__(self):
        self.value = {"pathFragments": [], "artifacts": [], "targets": [], "actions": [], "depSetOfFiles": []}
        self.next = 1

    def ident(self):
        value = self.next
        self.next += 1
        return value

    def path(self, path):
        ident = self.ident()
        self.value["pathFragments"].append({"id": ident, "label": str(path)})
        self.value["artifacts"].append({"id": ident, "pathFragmentId": ident})
        return ident

    def action(self, owner, mnemonic, outputs, inputs=(), arguments=()):
        target, deps = self.ident(), self.ident()
        self.value["targets"].append({"id": target, "label": owner})
        self.value["depSetOfFiles"].append({"id": deps, "directArtifactIds": list(inputs)})
        row = {"targetId": target, "mnemonic": mnemonic, "outputIds": list(outputs),
               "inputDepSetIds": [deps], "arguments": list(arguments)}
        self.value["actions"].append(row)
        return row

    def graph(self):
        return check.gate.Graph(self.value)

    def dependencies(self, action):
        value, = action["inputDepSetIds"]
        return next(x["directArtifactIds"] for x in self.value["depSetOfFiles"] if x["id"] == value)


DIRECTORY = PurePosixPath("bazel-out/k8-fastbuild/bin")


def publication_fixture():
    fixture = SyntheticGraph()
    name = check.PRIMARY
    declared = str(DIRECTORY / (name + ".verdict"))
    published = str(DIRECTORY / name)
    verdict, output = fixture.path(declared), fixture.path(published)
    owner = "//:" + name
    make = fixture.action(owner, "RattleVerdict", [verdict])
    publish = fixture.action(owner, "RattlePublish", [output], [verdict],
                             ["/bin/bash", "-c", 'cp "$1" "$2"', "", declared, published])
    # The configured verdict and publication have the same Bazel target ID.
    publish["targetId"] = make["targetId"]
    return fixture, verdict, output, publish


def testlist_fixture():
    fixture = SyntheticGraph()
    repository = DIRECTORY / "external/rattle+"
    compiler = fixture.path(repository / "rattle")
    paths = ["src/lib.rt", "src/routing/dispatch_bench.rt"]
    sources = [fixture.path(p) for p in paths]
    interfaces, layouts, dependency_ids, makers = [], [], [], []
    for crate in ("core", "std"):
        path = repository / "library" / crate / crate
        interface, layout = str(path) + ".rti", str(path) + ".rtc"
        interfaces.append(interface)
        layouts.append(layout)
        pair = [fixture.path(interface), fixture.path(layout)]
        dependency_ids.extend(pair)
        makers.append(fixture.action(f"@@rattle+//library/{crate}:{crate}", "RattleInterface", pair))
    listing = fixture.path(DIRECTORY / check.LIST)
    arguments = [str(repository / "rattle"), "test-list", "--crate-name", "fang", "--tests",
                 "--threads", "1", "--output", str(DIRECTORY / check.LIST)]
    arguments += [word for p in interfaces for word in ("--interface", p)]
    arguments += [word for p in layouts for word in ("--codegen-interface", p)]
    arguments += ["src/lib.rt"]
    action = fixture.action("//:fang.tests", "RattleTestList", [listing],
                            [compiler, *sources, *dependency_ids], arguments)
    return fixture, compiler, paths, listing, action, sources, dependency_ids, makers


class TestReceipt(unittest.TestCase):
    def test_matrix_order_primary_and_budget(self):
        lines, manifest = fixture()
        names = check.parse_roster(manifest)
        result = check.native_samples(native_bytes(lines), names, HASHES, HOST)
        self.assertEqual(len(result["samples"]), sum(len(list(check.expected_rows(n))) for n in check.COUNTS))
        self.assertEqual(result["pinned_cpu"], 0)
        self.assertEqual(result["native_order"], list(names))
        self.assertEqual(check.budget(1000, "reader-other", "body-limits"), (128, 32))
        self.assertEqual(check.budget(1000, "literal", "body-limits"), (4096, 128))
        index = next(i for i, row in enumerate(lines) if row.startswith("ROUTER_SAMPLE "))
        row = lines[index]
        mutations = [
            lines[:index] + lines[index + 1:],
            lines[:index] + [row] + lines[index:],
            lines[:index] + [row.rsplit(" ", 1)[0] + " 1"] + lines[index + 1:],
            lines[:index] + [row.replace(" 100 ", " 0 ", 1)] + lines[index + 1:],
            lines[:index] + [row.replace(" literal ", " unknown ", 1)] + lines[index + 1:],
            lines[:index] + [row.replace(" 8192 256 ", " 8192 255 ", 1)] + lines[index + 1:],
            lines[:index] + [lines[index + 1], row] + lines[index + 2:],
            lines[:index] + ["ok      " + check.NATIVE] + lines[index:],
            lines[:-1] + ["3 passed, 0 failed"],
            [lines[0].replace("primary-only", "io-fallback")] + lines[1:],
            [lines[0].replace("0-3 0", "0-3 1")] + lines[1:],
            [lines[0].replace("0-3 0", "0-7 0")] + lines[1:],
            [lines[0].replace(HASHES[0], "d" * 64)] + lines[1:],
        ]
        for number, bad in enumerate(mutations):
            with self.subTest(number=number), self.assertRaises(AssertionError):
                check.native_samples(native_bytes(bad), names, HASHES, HOST)
        for bad in (manifest + b"\n1 fang::wrong", b"2 fang::wrong",
                    manifest + b"\nabcdef fang::wrong ignored"):
            with self.assertRaises(AssertionError):
                check.parse_roster(bad)

    def test_console_and_actual_testlog(self):
        lines, _ = fixture()
        raw = native_bytes(["metadata", "==================== Test output for //:routing_benchmark_primary:",
                            *lines, "====================", "status"])
        self.assertEqual(check.normalized_native(raw), native_bytes(lines))
        self.assertEqual(check.testlog_native(native_bytes(["test-launch preamble", *lines])), native_bytes(lines))
        with self.assertRaises(AssertionError):
            check.normalized_native(raw.replace(b"routing_benchmark_primary", b"routing_benchmark"))
        with self.assertRaises(AssertionError):
            check.testlog_native(native_bytes([lines[0], *lines]))

    def test_uncached_bazel_terminal(self):
        lines, manifest = fixture()
        names = check.parse_roster(manifest)
        build = b"INFO: Build completed successfully, 2 total actions\n"
        # Delimit the real native suffix exactly as Bazel --test_output=all does.
        native = native_bytes(["==================== Test output for //:routing_benchmark_primary:",
                               *lines, "====================",
                               "INFO: Build completed successfully, 3 total actions",
                               "//:routing_benchmark_primary PASSED in 4.5s",
                               "Executed 1 out of 1 test: 1 test passes."])
        self.assertEqual(check.bazel_terminal(build, native, len(names))["native_test_count"], len(names))
        # Actual Bazel's BuildComplete can arrive after the test notifier.
        # Ordinary nonterminal progress, target-up-to-date lines, cache-hit
        # counts and timeout-size advisories are not terminal results.
        alternate = native.replace(b"INFO: Build completed successfully, 3 total actions\n", b"")
        alternate += b"There were tests whose specified size is too big. Use the --test_verbose_timeout_warnings command line option to see which ones these are.\n"
        alternate += b"INFO: Build completed successfully, 3 total actions\n"
        self.assertEqual(check.bazel_terminal(build, alternate, len(names))["native_test_count"], len(names))
        progress = (b"INFO: Found 1 test target...\nTarget //:routing_benchmark_primary up-to-date:\n"
                    b"  bazel-bin/routing_benchmark_primary.sh\nINFO: 13 processes: 5 disk cache hit, 3 internal, 5 processwrapper-sandbox.\n")
        self.assertEqual(check.bazel_terminal(progress + build, progress + native, len(names))["native_test_count"], len(names))
        mutations = [
            (build, native.replace(b"PASSED in", b"(cached) PASSED in")),
            (build, native.replace(b"Executed 1 out of 1", b"Executed 0 out of 1")),
            (build, native.replace(b"INFO: Build completed successfully", b"INFO: Missing")),
            (build.replace(b"completed successfully", b"did not complete"), native),
            (build, native + b"Executed 1 out of 1 test: 1 test passes.\n"),
            (build, native + b"[8 / 9] ERROR: unrelated synthetic gate defect\n"),
            (build, native + b"fatal: unrelated synthetic gate defect\n"),
            (build, native.replace(b"//:routing_benchmark_primary PASSED", b"//:wrong PASSED")),
            (build, native + b"ok      fang::unrelated\n"),
            (build + b"INFO: Build completed, 1 test FAILED, 3 total actions\n", native),
            (build, native + b"INFO: Build completed, 1 test FAILED, 3 total actions\n"),
            (build + b"INFO: Build completed successfully, 5 total actions\n", native),
            (build, native + b"INFO: Build completed successfully, 5 total actions\n"),
            (build + b"INFO: Build completed successfully, 5 total actions extra\n", native),
            (build, native + b"//:wrong FAILED in 1.0s\n"),
            (build, native + b"//:wrong PASSED in 1.0s\n"),
            (build, native + b"@@rattle+//:wrong FLAKY in 1.0s\n"),
            (build, native + b"//:routing_benchmark_primary PASSED in 1.0s extra\n"),
            (build, native + b"[8 / 9] INFO: Build did not complete successfully\n"),
            (build, native + b"Executed 1 out of 1 test: 1 test passes. extra\n"),
            (build + b"//:routing_benchmark_primary PASSED in 1.0s\n", native),
            (build, native + b"  /tmp/bazel/testlogs/routing_benchmark_primary/test.log\n"),
            (build, native.replace(b"//:routing_benchmark_primary PASSED in 4.5s\n",
                                   b"//:routing_benchmark_primary PASSED in 4.5s\nINFO: Build completed successfully, 9 total actions\n")),
        ]
        for number, (bad_build, bad_native) in enumerate(mutations):
            with self.subTest(number=number), self.assertRaises(AssertionError):
                check.bazel_terminal(bad_build, bad_native, len(names))

    def test_exact_roster_digest_required(self):
        # The synthetic five-name receipt only exercises syntax and matrix;
        # it must never be accepted as the exact production baseline roster.
        _, manifest = fixture()
        with self.assertRaises(AssertionError):
            check.pinned_roster(manifest)

    def test_native_only_refuses_samples_and_wrong_order(self):
        names = {check.NATIVE:"1",check.WIRE:"2",check.SETUP:"3"}
        lines = ["ROUTER_EXEC _main 0-3 0 " + " ".join(HASHES) + " primary-only 180",
                 *["ok      "+n for n in names], "3 passed, 0 failed"]
        valid=check.exact_native_only(native_bytes(lines),names,HASHES,HOST)
        self.assertEqual(valid["native_order"],list(names))
        for bad in (lines[:1]+["ROUTER_SAMPLE 2 0 literal flat winner 0 8192 256 100 8192"]+lines[1:],
                    lines[:1]+[lines[2],lines[1],lines[3],lines[4]],
                    lines[:-1]+["3 passed, 1 failed"],[lines[0].replace("0-3 0","0-3 1")]+lines[1:]):
            with self.assertRaises(AssertionError):
                check.exact_native_only(native_bytes(bad),names,HASHES,HOST)

    def test_ordinary_native_and_exchange_receipts(self):
        names={check.NATIVE:"1"}
        body=["==================== Test output for //:protocol_test:", "ok      "+check.NATIVE, "1 passed, 0 failed",
              "====================", "INFO: Build completed successfully, 1 total action",
              "//:protocol_test PASSED in 1.0s", "Executed 1 out of 1 test: 1 test passes."]
        receipt,_=check.ordinary_receipt(native_bytes(body),"//:protocol_test",names)
        self.assertEqual(receipt["count"],1)
        for bad in (body+["//:wrong FAILED in 1.0s"],body[:1]+["ignored "+check.NATIVE]+body[2:],
                    body[:2]+["2 passed, 0 failed"]+body[3:]):
            with self.assertRaises(AssertionError):
                check.ordinary_receipt(native_bytes(bad),"//:protocol_test",names)
        exchange=["==================== Test output for //tests:exchange_loopback_test:","exited with 0",
                  "====================","INFO: Build completed successfully, 1 total action",
                  "//tests:exchange_loopback_test PASSED in 1.0s","Executed 1 out of 1 test: 1 test passes."]
        self.assertEqual(check.ordinary_receipt(native_bytes(exchange),"//tests:exchange_loopback_test")[0]["count"],1)
        with self.assertRaises(AssertionError):
            check.ordinary_receipt(native_bytes(exchange[:1]+["exited with 1"]+exchange[2:]),"//tests:exchange_loopback_test")

    def test_primary_elf_format(self):
        raw = bytearray(64)
        raw[:7] = b"\x7fELF\x02\x01\x01"
        struct.pack_into("<HHIQ", raw, 16, 2, 62, 1, 0x401000)
        check.elf64_amd64(raw)
        for offset in (0, 4, 5, 6, 18, 20, 26):
            broken = raw.copy()
            broken[offset] ^= 0x01
            # The entry mutation must zero the complete word, not change a valid nonzero entry.
            if offset == 26:
                struct.pack_into("<Q", broken, 24, 0)
            with self.assertRaises(AssertionError):
                check.elf64_amd64(broken)

    def test_exact_published_primary(self):
        base, verdict, output, action = publication_fixture()
        self.assertEqual(check.exact_publication(base.graph(), DIRECTORY, check.PRIMARY)[:2], (verdict, output))
        for mode in ("detached", "duplicate", "alternate-command", "second-output"):
            fixture, v, out, publish = publication_fixture()
            if mode == "detached": fixture.dependencies(publish)[:] = [out]
            elif mode == "duplicate": fixture.action("//:other", "RattlePublish", [out], [v], [])
            elif mode == "alternate-command": publish["arguments"][2] = "echo"
            else: publish["outputIds"].append(fixture.path("other"))
            with self.subTest(mode=mode), self.assertRaises(AssertionError):
                check.exact_publication(fixture.graph(), DIRECTORY, check.PRIMARY)

    def test_exact_native_list(self):
        fixture, compiler, paths, listing, _, _, _, _ = testlist_fixture()
        self.assertEqual(check.exact_test_list(fixture.graph(), DIRECTORY, compiler, paths)[0], listing)
        for mode in ("detached-source", "extra-source", "wrong-interface", "wrong-flag", "wrong-root",
                     "detached-layout", "wrong-owner", "duplicate-producer"):
            fixture, compiler, paths, listing, action, sources, deps, makers = testlist_fixture()
            if mode == "detached-source": fixture.dependencies(action).remove(sources[0])
            elif mode == "extra-source": fixture.dependencies(action).append(fixture.path("src/unexpected.rt"))
            elif mode == "wrong-interface": fixture.dependencies(action).remove(deps[0])
            elif mode == "wrong-flag": action["arguments"][4] = "--fallback"
            elif mode == "wrong-root": action["arguments"][-1] = "src/other.rt"
            elif mode == "detached-layout": makers[0]["outputIds"].pop()
            elif mode == "wrong-owner": action["targetId"] = makers[0]["targetId"]
            else: fixture.action("//:fang.tests", "RattleTestList", [listing], [], [])
            with self.subTest(mode=mode), self.assertRaises(AssertionError):
                check.exact_test_list(fixture.graph(), DIRECTORY, compiler, paths)

    def test_runfiles_projection(self):
        def runfiles_fixture():
            fixture = SyntheticGraph()
            wrapper, primary, runner, tree, log = [fixture.path(x) for x in
                ("a.sh", "primary", "external/rattle+/bazel/run_tests.sh",
                 DIRECTORY / (check.TARGET + ".sh.runfiles"), "test.log")]
            bound = {wrapper, primary, runner}
            owner = "//:" + check.TARGET
            runfiles = fixture.action(owner, "RunfilesTree", [tree], sorted(bound), [])
            test = fixture.action(owner, "TestRunner", [log], [tree], [])
            return fixture, tree, log, bound, runfiles, test

        fixture, tree, log, bound, runfiles, test = runfiles_fixture()
        graph = fixture.graph()
        self.assertEqual(check.exact_primary_runfiles(graph, DIRECTORY, test, bound)[0], tree)
        test["environmentVariables"] = [{"key": "opaque", "value": "should-not-be-retained"}]
        projection = check.project(fixture.value, graph, set())
        replay = check.gate.Graph(projection)
        replay_test = replay.only_producer(log, "test")
        self.assertEqual(check.exact_primary_runfiles(replay, DIRECTORY, replay_test, bound)[0], tree)
        self.assertNotIn("environmentVariables", projection["actions"][-1])

        for mode in ("detached-tree", "wrong-tree-producer", "duplicate-tree-producer",
                     "artifact-only-transitive", "extra-tree-output"):
            f, tree, log, bound, runfiles, test = runfiles_fixture()
            if mode == "detached-tree": f.dependencies(test)[:] = sorted(bound)
            elif mode == "wrong-tree-producer": runfiles["mnemonic"] = "FileWrite"
            elif mode == "duplicate-tree-producer": f.action("//:" + check.TARGET, "RunfilesTree", [tree], sorted(bound))
            elif mode == "artifact-only-transitive":
                missing = min(bound)
                f.dependencies(runfiles).remove(missing)
                alternate = f.path("other-tree")
                f.action("//:other", "RunfilesTree", [alternate], [missing])
                f.dependencies(runfiles).append(alternate)
            else: runfiles["outputIds"].append(f.path("extra-output"))
            with self.subTest(mode=mode), self.assertRaises(AssertionError):
                check.exact_primary_runfiles(f.graph(), DIRECTORY, test, bound)
        with self.assertRaises(AssertionError):
            check.safe_word("/home/private/value")
        with self.assertRaises(AssertionError):
            check.safe_path("../detached")

    def test_o3_scope(self):
        gate = check.gate
        base = gate.chains([], [], [], harness=check.PRIMARY)
        harness = base["tests"][-1]
        production = base["production"][-1]
        old_plain, old_allowed = gate.PLAIN, gate.ALLOWED
        try:
            gate.PLAIN = gate.PLAIN | {"-O3"}
            gate.ALLOWED = {k: v | ({"-O3"} if k == "verdict" else set()) for k, v in gate.ALLOWED.items()}
            harness = harness._replace(plain=harness.plain + ("-O3",))
            good = ["compiler", "verdict", "--no-fallback", "-O3"]
            gate.parse(harness, good)
            gate.parse(production, good[:-1])
            for link, args in ((harness, good[:-1]), (harness, good + ["-O3"]),
                               (production, good), (harness, good + ["--fallback"]),
                               (harness, good + ["--axiom", "anything"])):
                with self.assertRaises(AssertionError):
                    gate.parse(link, args)
        finally:
            gate.PLAIN, gate.ALLOWED = old_plain, old_allowed


if __name__ == "__main__":
    unittest.main()
