"""Tests of the evidence of a build. The log and the graph have the shape of real ones, and each planted change is refused."""

import contextlib
import copy
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import stream_build as build
from stream_build import ACTIONS, ARMS, FANG, SERVER

BIN = "bazel-out/k8-fastbuild/bin"
RATTLE = "3" * 40
RUN = dict(id="123", attempt="1")
LISTED = {"--threads": ["4"], "--antt": ["Lib.antt=external/fang+/%s/Lib.antt"], "--spec": ["Lib.antt=external/fang+/specs/Lib.antt"]}


def digest(text):
    return dict(hash=hashlib.sha256(text.encode()).hexdigest(), sizeBytes=str(len(text)), hashFunctionName="SHA-256")


def file(path, text):
    return dict(path=path, digest=digest(text), isTool=False, symlinkTargetPath="")


def folder_of(owner):
    return f"{BIN}/external/fang+" if owner.startswith("@@") else f"{BIN}/stream"


def command_line(key, folder):
    """The arguments of an action in the shape of the real ones."""
    kind = key[1].removeprefix("Rattle").lower()
    opened = {flag: [value.replace("%s", "specs" if kind == "contracts" else "proofs") for value in LISTED.get(flag, ())] for flag in build.open_of(key)}
    if "--logic" in opened:
        opened["--logic"] = [f"L{number}=external/rattle+/logic/l{number}/src" for number in range(build.open_of(key)["--logic"][1])]
    found = [f"{BIN}/{build.COMPILER}", kind]
    for flag, values in (build.command_of(key, BIN, folder) | opened).items():
        for value in values:
            found += [value] if flag == "files" else [flag] if flag in build.ALONE else [flag, value]
    return found


def build_of_arm(arm, server="server", library="same"):
    """The entries of the log and the graph of one build."""
    entries, graph = [], dict(targets=[], actions=[], pathFragments=[])

    def content(name):
        return server if name in ("stream_server", "stream_server.verdict") else "" if name == "stream_server.tests.theorem" else f"{name} {library}"
    made = {name: f"{folder_of(owner)}/{name}" for (owner, _), outputs in ACTIONS.items() for name in outputs}
    for number, (key, outputs) in enumerate(ACTIONS.items()):
        (owner, mnemonic), folder = key, folder_of(key[0])
        inputs = [file(made[name], content(name)) for name in sorted(build.READS.get(key, ()))]
        if mnemonic == "RattlePublish":
            arguments = ["/bin/bash", "-c", build.PUBLISH, "", f"{folder}/stream_server.verdict", f"{folder}/stream_server"]
        else:
            arguments = command_line(key, folder)
            # The checked logic is a directory, and the log names the files in it.
            inputs += [file(path + "/A.oantt" * path.endswith("logic"), "library") for path in arguments[2:] if path.startswith(BIN) and path not in made.values()]
            inputs += [file(arguments[0], "compiler"), file("external/fang+/src/lib.rt", library), file("stream/stream_server.rt", "fixture")]
        entries.append(dict(
            commandArgs=arguments, environmentVariables=[] if mnemonic == "RattlePublish" else copy.deepcopy(build.ENVIRONMENT), inputs=inputs,
            listedOutputs=sorted(f"{folder}/{name}" for name in outputs), cacheable=True,
            mnemonic=mnemonic, runner="processwrapper-sandbox", cacheHit=False, status="", exitCode=0, targetLabel=owner,
            actualOutputs=[file(f"{folder}/{name}" + ("/part" if name.endswith(".cache") else ""), content(name)) for name in outputs],
            metrics=dict(startTime=f"2026-12-25T0{ARMS.index(arm)}:00:{number:02}.5Z")))
        graph["targets"].append(dict(id=number, label=owner))
        graph["actions"].append(dict(targetId=number, mnemonic=mnemonic, arguments=list(arguments)))
    entries.append(dict(targetLabel="@@rattle+//library/std:std", mnemonic="RattleTheorem", cacheHit=True, runner="disk cache hit"))
    return entries, graph


def text_of(entries):
    return "\n".join(json.dumps(entry, indent=2) for entry in entries) + "\n"


def record(arm, server="server", library="same", change=lambda entries, graph: None, revision=None, installed=None):
    entries, graph = build_of_arm(arm, server, library)
    change(entries, graph)
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / arm
        path.write_text(server if installed is None else installed)
        return build.evidence(text_of(entries), graph, path, arm, revision or ("1" if arm.startswith("base") else "2") * 40, "4" * 40, RATTLE, RUN)


def metadata(records):
    return dict(run=dict(RUN), revisions=dict(base="1" * 40, head="2" * 40), rattle_commit=RATTLE, binaries={arm: records[arm]["server"] for arm in ARMS})


def entry(entries, owner, mnemonic):
    return next(item for item in entries if (item["targetLabel"], item["mnemonic"]) == (owner, mnemonic))


class Evidence(unittest.TestCase):
    def test_a_good_build_leaves_a_record_without_paths(self):
        found = record("base-1")
        self.assertEqual(found["server"], dict(bytes=6, sha256=hashlib.sha256(b"server").hexdigest()))
        self.assertEqual((len(found["actions"]), found["library_actions_from_a_cache"], found["sources"]["count"]), (11, 1, 2))
        self.assertEqual(found["actions"][9]["flags"], {"--bodies": 9, "--checked-logic": 1, "--crate-name": 1, "--logic": 42, "--logic-hashes": 1, "--no-fallback": 1,
                                                          "--output": 1, "--threads": 1, "-O3": 1, "files": 9})
        self.assertEqual((found["started"], found["last_started"]), ("2026-12-25T00:00:00.5Z", "2026-12-25T00:00:10.5Z"))
        self.assertNotIn(BIN, json.dumps(found))
        build.check_record(json.loads(json.dumps(found)), "base-1")

    def test_every_action_must_have_run_in_this_build(self):
        for owner, mnemonic in ACTIONS:
            def field(name, value):
                return lambda entries, graph: entry(entries, owner, mnemonic).update({name: value})

            def gone(entries, graph):
                entries.remove(entry(entries, owner, mnemonic))

            def without(name):
                return lambda entries, graph: entry(entries, owner, mnemonic).pop(name)

            def both(entries, graph):
                """The same other command in the log and in the graph."""
                entry(entries, owner, mnemonic)["commandArgs"].append("--trial")
                next(action for action, target in zip(graph["actions"], graph["targets"])
                     if (target["label"], action["mnemonic"]) == (owner, mnemonic))["arguments"].append("--trial")
            for change, reason in (
                    (field("cacheHit", True), "came from a cache"), (field("cacheHit", None), "came from a cache"), (field("runner", "disk cache hit"), "came from a cache"),
                    (field("runner", "remote"), "came from a cache"), (field("runner", ""), "came from a cache"), (without("cacheHit"), "cacheHit"),
                    (field("exitCode", 1), "did not end well"), (field("exitCode", False), "did not end well"), (without("exitCode"), "exitCode"),
                    (field("status", "TIMEOUT"), "did not end well"), (gone, "does not hold every action"),
                    (lambda entries, graph: entries.append(copy.deepcopy(entry(entries, owner, mnemonic))), "twice"),
                    (field("listedOutputs", ["other"]), "makes other files"), (field("targetLabel", owner + "x"), "does not know"),
                    (lambda entries, graph: entry(entries, owner, mnemonic)["commandArgs"].append("x"), "not the graph's"),
                    (lambda entries, graph: graph["actions"].clear(), "not the graph's"), (both, "must not have|not published by a copy"),
                    (lambda entries, graph: entry(entries, owner, mnemonic)["actualOutputs"].clear(), "fang|stream_server"),
                    (lambda entries, graph: [found.pop("digest") for found in entry(entries, owner, mnemonic)["actualOutputs"]], "no longer|not the one|malformed|read another|no SHA|made")):
                if mnemonic not in ("RattleVerdict", "RattlePublish") and "no longer" in reason:
                    continue  # An empty file is possible there, and what reads it must then have read an empty one.
                with self.subTest(owner=owner, mnemonic=mnemonic, reason=reason), self.assertRaisesRegex((ValueError, KeyError), reason):
                    record("base-1", change=change)

    def test_no_command_may_differ_from_the_pinned_one(self):
        """The same change in the log and in the graph, as another rule would make it."""
        def change(key, edit):
            def both(entries, graph):
                for arguments in (entry(entries, *key)["commandArgs"], graph["actions"][list(ACTIONS).index(key)]["arguments"]):
                    edit(arguments)
            return both

        def add(*more):
            return lambda arguments: arguments.extend(more)

        def drop(flag, values=1):
            def edit(arguments):
                while flag in arguments:
                    del arguments[arguments.index(flag):arguments.index(flag) + 1 + values]
            return edit

        def value(flag, new, at=0):
            return lambda arguments: arguments.__setitem__([place for place, word in enumerate(arguments) if word == flag][at] + 1, new)
        verdict, theorem, tests, typing, contracts = ((SERVER, "RattleVerdict"), (SERVER, "RattleTheorem"), (SERVER + ".tests", "RattleTheorem"),
                                                      (FANG, "RattleTyping"), (FANG, "RattleContracts"))
        for key, edit, reason in (
                *((verdict, add(*more), "must not have") for more in (("--fallback",), ("--axiom", "x"), ("--axiom=x",), ("--no-fallback=x",), ("--only", "x"), ("-O0",), ("-O3=x",),
                                                                      ("--unproved-module", "x"), ("--trial",), ("--tests",))),
                (theorem, add("--tests"), "must not have"), (tests, drop("--tests", 0), "--tests 0 times"), (typing, drop("--contracts"), "--contracts 0 times"),
                (verdict, add("-O3"), "-O3 2 times"), (verdict, add("--no-fallback"), "--no-fallback 2 times"), (verdict, add("--output", "x"), "--output 2 times"),
                (verdict, drop("-O3", 0), "-O3 0 times"), (verdict, drop("--no-fallback", 0), "--no-fallback 0 times"), (verdict, drop("--bodies"), "--bodies 0 times"),
                (verdict, drop("--checked-logic"), "--checked-logic 0 times"), (verdict, drop("--logic"), "--logic 0 times"), (verdict, add("x"), "files 10 times"),
                (theorem, add("x"), "must not have"), (theorem, add("--logic", "L=external/rattle+/x"), "--logic 42 times"), (contracts, drop("--antt"), "--antt 0 times"),
                (verdict, value("--bodies", "evil.rtb", at=8), "other values of --bodies"), (theorem, value("--checked-logic", "evil"), "other values of --checked-logic"),
                (typing, value("--contracts", "evil"), "other values of --contracts"), (contracts, value("--library-crates", "core"), "other values of --library-crates"),
                (theorem, value("--output", f"{BIN}/stream/other.theorem"), "other values of --output"), (theorem, value("--crate-name", "x"), "other values of --crate-name"),
                (verdict, value("--logic", "std=evil"), "strange or repeated value of --logic"), (verdict, value("--logic", "L1=external/rattle+/logic/l1/src"), "strange or repeated value of --logic"),
                (verdict, value("--threads", "0"), "strange or repeated value of --threads"), (contracts, value("--antt", "Lib.antt=external/fang+/proofs/Lib.antt"), "value of --antt"),
                ((FANG, "RattleTheorem"), value("--antt", "Lib.antt=external/fang+/proofs/Other.antt"), "value of --antt"),
                (theorem, lambda arguments: arguments.__setitem__(1, "typing"), "not the compiler's theorem command"),
                (theorem, lambda arguments: arguments.__setitem__(0, "evil/" + build.COMPILER), "not the compiler's theorem command"),
                (theorem, lambda arguments: arguments.__setitem__(0, "/bin/rattle"), "not the compiler's theorem command"), (theorem, add("--threads"), "--threads 2 times")):
            with self.subTest(key=key, reason=reason), self.assertRaisesRegex(ValueError, reason):
                record("base-1", change=change(key, edit))

    def test_a_commit_may_add_specifications_and_proofs_where_the_rules_find_them(self):
        """The names are those that the pinned rules give the files."""
        def adding(key, flag, value):
            def change(entries, graph):
                for arguments in (entry(entries, *key)["commandArgs"], graph["actions"][list(ACTIONS).index(key)]["arguments"]):
                    arguments.extend([flag, value])
            return change
        contracts, theorem, tests = (FANG, "RattleContracts"), (FANG, "RattleTheorem"), (FANG + ".tests", "RattleTheorem")
        place = "external/fang+"
        specs = (f"Extra.antt={place}/specs/Extra.antt", f"Http2/Frames.antt={place}/specs/Http2/Frames.antt", f"Lemmas/Bytes.antt={place}/lemmas/Bytes.antt",
                 f"../proofs/Impls.antt={place}/proofs/Impls.antt", f"../proofs/Impls/A.antt={place}/proofs/Impls/A.antt")
        proofs = (f"Extra.antt={place}/proofs/Extra.antt", f"Http2/Frames.antt={place}/proofs/Http2/Frames.antt")
        for key, flag, good, bad in ((contracts, "--antt", specs, proofs), (tests, "--spec", specs, proofs), (theorem, "--antt", proofs, specs), (tests, "--antt", proofs, specs)):
            for value in good:
                record("base-1", change=adding(key, flag, value))
            for value in (*bad, f"Extra.antt={place}/specs/Other.antt", f"A.antt=external/evil/specs/A.antt", f"../x.antt={place}/specs/../x.antt", "x"):
                with self.subTest(key=key, value=value), self.assertRaisesRegex(ValueError, f"strange or repeated value of {flag}"):
                    record("base-1", change=adding(key, flag, value))

    def test_what_a_step_read_and_its_environment_are_exact(self):
        def inputs(key, keep):
            def change(entries, graph):
                found = entry(entries, *key)
                found["inputs"] = [item for item in found["inputs"] if keep(item["path"])]
            return change
        for key, names in build.READS.items():
            for name in names:
                with self.subTest(key=key, name=name), self.assertRaisesRegex(ValueError, "among its inputs|of what this build made"):
                    record("base-1", change=inputs(key, lambda path: not path.endswith("/" + name)))
        for key in ACTIONS:
            def more(entries, graph):
                entry(entries, *key)["inputs"].append(file(f"{BIN}/external/fang+/fang.contracts.layouts", "fang.contracts.layouts same"))

            def variable(entries, graph):
                entry(entries, *key)["environmentVariables"].append(dict(name="RATTLE_FALLBACK", value="1"))
            for change, reason in ((more, "of what this build made"), (variable, "another environment")):
                with self.subTest(key=key, reason=reason), self.assertRaisesRegex(ValueError, reason):
                    record("base-1", change=change)
        for name in ("core.theorem", "std.rtb", "checked_linux_logic/A.oantt", "linux_logic.hashes"):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "among its inputs"):
                record("base-1", change=inputs((SERVER, "RattleVerdict"), lambda path: not path.endswith("/" + name)))

    def test_the_chain_ends_in_the_installed_file(self):
        def output(owner, mnemonic, name, text):
            def change(entries, graph):
                found = next(item for item in entry(entries, owner, mnemonic)["actualOutputs"] if item["path"].endswith("/" + name))
                found["digest"] = digest(text)
            return change
        for change, installed, reason in (
                (lambda *_: None, "other", "not the one that its verdict proved"), (output(SERVER, "RattlePublish", "stream_server", "other"), "server", "not the one"),
                (output(SERVER, "RattlePublish", "stream_server", "other"), "other", "not the one"),
                (output(SERVER, "RattleVerdict", "stream_server.verdict", "other"), None, "read another stream_server.verdict"),
                (output(FANG, "RattleTyping", "fang.typing", "other"), None, "read another fang.typing"),
                (lambda entries, graph: next(item for item in entry(entries, FANG, "RattleTheorem")["inputs"] if item["path"].endswith(build.COMPILER)).update(digest=digest("other")),
                 None, "one compiler"),
                (lambda entries, graph: entry(entries, FANG, "RattleTheorem")["inputs"].__delitem__(-3), None, r"among its inputs what its command names: \['rattle'\]"),
                (lambda entries, graph: graph["pathFragments"].append(dict(id=1, label="x.verdict.axioms")), None, "list of axioms"),
                (lambda entries, graph: graph["actions"][0]["arguments"].append("@x.params"), None, "from a file")):
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                record("base-1", change=change, installed=installed)

        for place, word in ((0, "/evil/bash"), (2, 'cp /other "$2"'), (4, f"{BIN}/stream/other")):
            def another(entries, graph):
                for arguments in (entry(entries, SERVER, "RattlePublish")["commandArgs"], graph["actions"][10]["arguments"]):
                    arguments[place] = word
            with self.subTest(word=word), self.assertRaisesRegex(ValueError, "copy of its verdict"):
                record("base-1", change=another)
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "real").write_text("server")
            (Path(folder) / "link").symlink_to("real")
            entries, graph = build_of_arm("base-1")
            for name in ("link", "missing", "."):
                with self.subTest(name=name), self.assertRaisesRegex(ValueError, "plain file"):
                    build.evidence(text_of(entries), graph, Path(folder) / name, "base-1", "1" * 40, "4" * 40, RATTLE, RUN)

    def test_a_file_counts_only_with_its_sha256(self):
        good = file("a/b", "text")
        self.assertEqual(build.image(good), dict(bytes=4, sha256=hashlib.sha256(b"text").hexdigest()))
        self.assertEqual(build.image(dict(path="a/b")), dict(bytes=0, sha256=hashlib.sha256(b"").hexdigest()))
        for change in (dict(hash="x"), dict(hash=""), dict(hashFunctionName="BLAKE3")):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "b has no SHA-256"):
                build.image(dict(good, digest=good["digest"] | change))

    def test_the_command_keeps_a_record_once_and_none_of_a_refused_build(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            entries, graph = build_of_arm("head-1")
            (folder / "log").write_text(text_of(entries))
            (folder / "graph").write_text(json.dumps(graph))
            (folder / "server").write_text("other")
            command = ["--log", str(folder / "log"), "--graph", str(folder / "graph"), "--server", str(folder / "server"), "--arm", "head-1",
                       "--revision", "2" * 40, "--tree", "4" * 40, "--rattle-commit", RATTLE, "--run-id", "123", "--run-attempt", "1", "--output", name]
            for content, code in (("other", 1), ("server", 0), ("server", 1)):
                (folder / "server").write_text(content)
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as errors:
                    self.assertEqual(build.main(command), code)
                self.assertEqual("is refused" in errors.getvalue(), bool(code))
                self.assertEqual((folder / "build-head-1.json").exists(), content == "server")
            self.assertEqual(json.loads((folder / "build-head-1.json").read_text()), record("head-1"))


class Records(unittest.TestCase):
    def setUp(self):
        self.records = {arm: record(arm) for arm in ARMS}
        self.metadata = metadata(self.records)

    def refuse(self, change, reason):
        records, kept = copy.deepcopy(self.records), copy.deepcopy(self.metadata)
        change(records, kept)
        with self.assertRaisesRegex(ValueError, reason):
            build.check_records(records, kept)

    def test_no_records_at_all_are_refused(self):
        for record in (None, list(build.KEYS)):
            with self.assertRaisesRegex(ValueError, "missing or malformed"):
                build.check_record(record, "base-1")
        for records in (None, [], list(ARMS)):
            with self.assertRaisesRegex(ValueError, "four builds"):
                build.check_records(records, self.metadata)

    def test_four_builds_of_two_commits(self):
        build.check_records(self.records, self.metadata)
        # The head may differ from the base in everything but the compiler.
        for arm in ("head-1", "head-2"):
            self.records[arm] = record(arm, server="faster", library="new")
        build.check_records(self.records, metadata(self.records))

    def test_a_copied_missing_or_foreign_build_is_refused(self):
        def renamed(source, target):
            def change(records, kept):
                records[target] = dict(copy.deepcopy(records[source]), arm=target, revision=records[target]["revision"])
            return change

        def later(records, kept):
            records["head-1"].update(started="2026-12-25T09:00:00Z", last_started="2026-12-25T09:00:01Z")
        for change, reason in (
                (lambda records, kept: records.pop("head-2"), "four builds"), (lambda records, kept: records.update(other=records["base-1"]), "four builds"),
                (lambda records, kept: records.update({"base-2": records["base-1"]}), "missing or malformed"), (renamed("base-1", "base-2"), "copy of another"),
                (renamed("base-1", "head-1"), "copy of another"), (later, "one after another"),
                (lambda records, kept: records["head-1"].update(revision="1" * 40), "another commit"),
                (lambda records, kept: records["head-1"].update(run=dict(id="122", attempt="1")), "another run"), (lambda records, kept: records["base-1"].update(run=None), "another run"), (lambda records, kept: records["head-1"].update(rattle_commit="5" * 40), "another commit"),
                (lambda records, kept: records["base-2"].update(tree="5" * 40), "other sources"), (lambda records, kept: records["base-2"]["sources"].update(sha256="5" * 64), "other sources"),
                (lambda records, kept: records["base-2"]["actions"][3].update(arguments_sha256="5" * 64), "other commands"),
                (lambda records, kept: records["head-2"]["compiler"].update(sha256="5" * 64), "one compiler"),
                (lambda records, kept: kept["binaries"].update({"head-2": dict(bytes=6, sha256="5" * 64)}), "not the server that its build made")):
            with self.subTest(reason=reason):
                self.refuse(change, reason)

    def test_a_damaged_record_is_refused(self):
        actions = lambda number, **values: lambda records, kept: records["base-1"]["actions"][number].update(values)
        top = lambda **values: lambda records, kept: records["base-1"].update(values)
        for change, reason in (
                (top(extra=1), "malformed"), (top(revision="main"), "commits"), (top(tree=None), "commits"), (top(log_sha256="x"), "hash of its log"),
                (top(sources=dict(count=0, sha256="5" * 64)), "hash of its log"), (top(started="yesterday"), "when it ran"), (top(compiler=dict(bytes=0, sha256="5" * 64)), "does not name its compiler"),
                (top(compiler=None), "does not name its compiler"), (top(server=dict(bytes=0, sha256="5" * 64)), "name its server"),
                (lambda records, kept: records["base-1"]["actions"][2]["flags"].update({"--antt": 0}), "--antt 0 times"),
                (top(server=dict(bytes=True, sha256="5" * 64)), "name its server"), (top(server=dict(bytes=6, sha256="5" * 64)), "not the one that its verdict proved"),
                (lambda records, kept: records["base-1"]["actions"].pop(), "every action"), (lambda records, kept: records["base-1"]["actions"].append(records["base-1"]["actions"][0]), "every action"),
                (actions(3, runner="disk cache hit"), "does not show"), (actions(3, runner=None), "does not show"), (actions(3, arguments_sha256="x"), "does not show"),
                (actions(3, outputs={}), "does not name what"), (actions(3, extra=1), "malformed action"), (actions(9, flags={}), "0 times"),
                (actions(3, arguments=None), "does not show"), (actions(3, outputs={"fang.theorem": None}), "does not name what"),
                (lambda records, kept: records["base-1"]["actions"][9]["flags"].update({"--axiom": 1}), "must not have"),
                (lambda records, kept: records["base-1"]["actions"][9]["flags"].update({"--no-fallback": 2}), "2 times"),
                (lambda records, kept: records["base-1"]["actions"][9]["flags"].update({"--no-fallback": True}), "True times"),
                (lambda records, kept: records["base-1"]["actions"][3]["flags"].update({"--only": 1}), "must not have")):
            with self.subTest(reason=reason):
                self.refuse(change, reason)


if __name__ == "__main__":
    unittest.main()
