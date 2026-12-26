"""Tests of the evidence of a build. The log and the graph have the shape of real ones, with the logic, the inputs and the makers
of the pinned rules, and each planted change is refused."""

import contextlib
import copy
import hashlib
import io
import json
import lzma
import pickle
from pathlib import Path
import sys
import tempfile
import unittest
import unittest.mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import stream_build as build
from stream_build import ACTIONS, ARMS, COMPILER, FANG, FIXTURE, LOGIC, RATTLE as LIBRARIES, SERVER, SOURCES, TREES

BIN = "bazel-out/k8-fastbuild/bin"
RATTLE = "3" * 40
BUILDS = {}
RUN = dict(id="123", attempt="1")
# The commit's own files: sources, and the specifications and proofs in every place where the pinned rules look for them.
COMMIT = {name: name for name in ("src/lib.rt", "src/app.rt", "specs/Lib.antt", "specs/Http2/Frames.antt", "lemmas/Bytes.antt", "proofs/Lib.antt", "proofs/Http2/Frames.antt",
                                  "proofs/Impls.antt", "proofs/Impls/A.antt")}
CONTRACTS, THEOREM, TESTS, TYPING = (FANG, "RattleContracts"), (FANG, "RattleTheorem"), (FANG + ".tests", "RattleTheorem"), (FANG, "RattleTyping")
SERVED, VERDICT, PUBLISH = (SERVER, "RattleTheorem"), (SERVER, "RattleVerdict"), (SERVER, "RattlePublish")
PROOF_CACHE = build.FOLDERS[SERVER] + "stream_server.theorem.cache"


def digest(text):
    return dict(hash=hashlib.sha256(text.encode()).hexdigest(), sizeBytes=str(len(text.encode())), hashFunctionName="SHA-256")


def file(path, text):
    return dict(path=path, digest=digest(text), isTool=False, symlinkTargetPath="")


def full(path):
    """The path of a record's file in the log and in the graph."""
    return f"{BIN}/{path.removeprefix('bin/')}" if path.startswith("bin/") else path


RULES = LIBRARIES + "bazel/"
PRODUCERS = build.producers({name: ["A.antt", "B/C.antt"] for name, _ in LOGIC})
REAL_SCRIPTS, build.SCRIPTS = build.SCRIPTS, dict.fromkeys(build.SCRIPTS, digest("library")["hash"])
REAL_COMPILER, build.COMPILED = build.COMPILED, digest("library")["hash"]


class Build:
    """One build: the entries of its log, its action graph and the commit, and ways to plant the same change in all of them."""

    def __init__(self, arm, server="server", library="same", commit=None):
        self.commit = dict(COMMIT if commit is None else commit)
        self.ids, self.owners, self.entries = {}, {}, []
        self.graph = dict(targets=[], actions=[], pathFragments=[], artifacts=[], depSetOfFiles=[])
        own = {SOURCES + name: text for name, text in self.commit.items()} | {FIXTURE: Path(build.__file__).with_name("stream_server.rt").read_text()}

        def content(path):
            name = path.rpartition("/")[2]
            return (own[path] if path in own else server if name in ("stream_server", "stream_server.verdict") else "" if name == "stream_server.tests.theorem"
                    else f"{name} {library}" if path.startswith(tuple(build.FOLDERS.values())) else "library")
        self.logic = [folder + "/" + name for _, folder in LOGIC for name in ("A.antt", "B/C.antt")]
        for number, (key, outputs) in enumerate(ACTIONS.items()):
            folder, count = build.folder_of(key[0]), build.logic_of(key)
            reads = sorted(build.reads_of(key, own))
            if key == PUBLISH:
                arguments = ["/bin/bash", "-c", build.PUBLISH, "", f"{BIN}/stream/stream_server.verdict", f"{BIN}/stream/stream_server"]
            else:
                arguments = [full(COMPILER), key[1].removeprefix("Rattle").lower()]
                arguments += [word for name, root in LOGIC[:count] for word in ("--logic", f"{name}={root}")]
                for flag, values in build.command_of(key, own).items():
                    for value in map(full, values):
                        arguments += [value] if flag == "files" else [flag] if flag in build.ALONE else [flag, value]
            inputs = [found for path in reads for found in ([file(f"{full(path)}/{name}", "library") for name in ("A.oantt", "records/built-in")] if path in TREES
                                                            else [file(full(path), content(path))])] + [file(path, "logic") for path in self.logic[:2 * count]]
            made = [folder + name for name in outputs]
            self.entries.append(dict(
                commandArgs=arguments, environmentVariables=[] if key == PUBLISH else copy.deepcopy(build.ENVIRONMENT), inputs=inputs,
                listedOutputs=sorted(map(full, made)), cacheable=True, mnemonic=key[1], runner="processwrapper-sandbox", cacheHit=False, status="", exitCode=0, targetLabel=key[0],
                actualOutputs=[file(full(path) + ("/part" if path.endswith(".cache") else ""), content(path)) for path in made],
                metrics=dict(startTime=f"2026-12-25T0{ARMS.index(arm)}:00:{number:02}.5Z")))
            self.act(*key, made, [*reads, *self.logic[:2 * count]], list(arguments))
        # What stands in the graph and does not run, and what makes the files of the library.
        for owner, mnemonic, outputs in build.inventory():
            if ACTIONS.get((owner, mnemonic), ("",))[0] not in outputs:
                self.act(owner, mnemonic, [build.folder_of(owner) + name for name in outputs])
        for number, step in enumerate(PRODUCERS):
            def files(path):
                return [file(f"{full(path)}/{name}", "library") for name in ("A.oantt", "records/built-in")] if path in TREES else [file(full(path), content(path))]
            words, part = [word.replace("{bin}", BIN) for word in step["arguments"]], self.logic[2 * step["logic"][0]:2 * step["logic"][1]]
            self.entries.append(dict(
                commandArgs=words, environmentVariables=copy.deepcopy(step["environment"]), inputs=[found for path in step["reads"] for found in files(path)] + [file(path, "logic") for path in part],
                listedOutputs=[full(step["output"])], mnemonic=step["mnemonic"], runner="disk cache hit" if number % 2 else "processwrapper-sandbox", cacheHit=bool(number % 2), status="", exitCode=0,
                targetLabel=step["owner"], actualOutputs=files(step["output"])))
            self.act(step["owner"], step["mnemonic"], [step["output"]], [*step["reads"], *part], list(words))
            self.graph["actions"][-1]["environmentVariables"] = [dict(key=item["name"], value=item["value"]) for item in step["environment"]]
        makers = {}
        for path, maker in build.MAKERS.items():
            if path.startswith(LIBRARIES) and path in self.ids and path not in {step["output"] for step in PRODUCERS}:
                makers.setdefault(maker, []).append(path)
        for maker, paths in makers.items():
            self.act(*maker.split(" "), paths)
        self.entries.append(dict(targetLabel="@@rattle+//library/std:std", mnemonic="RattleTheorem", cacheHit=True, runner="disk cache hit"))

    def artifact(self, path):
        """The id of a file's artifact. Its path is made of parts, as in a real graph."""
        if path not in self.ids:
            folder, _, name = full(path).rpartition("/")
            number = self.ids[path] = len(self.ids) + 1
            self.graph["pathFragments"] += [dict(id=2 * number, label=folder), dict(id=2 * number + 1, label=name, parentId=2 * number)]
            self.graph["artifacts"].append(dict(id=number, pathFragmentId=2 * number + 1) | (dict(isTreeArtifact=True) if path in TREES or path.endswith(".cache") else {}))
        return self.ids[path]

    def act(self, owner, mnemonic, outputs, inputs=(), arguments=()):
        """Add an action to the graph. A part of what it reads comes from another set, as in a real graph."""
        target, number = self.owners.setdefault(owner, len(self.owners) + 1), len(self.graph["depSetOfFiles"]) + 1
        read = [self.artifact(path) for path in inputs]
        self.graph["targets"] = [dict(id=value, label=name) for name, value in self.owners.items()]
        self.graph["depSetOfFiles"] += [dict(id=number, directArtifactIds=read[::2], transitiveDepSetIds=[number + 1]), dict(id=number + 1, directArtifactIds=read[1::2])]
        self.graph["actions"].append(dict(targetId=target, mnemonic=mnemonic, arguments=list(arguments), inputDepSetIds=[number], outputIds=[self.artifact(path) for path in outputs]))
        if (owner, mnemonic) in ACTIONS and (owner, mnemonic) != PUBLISH:
            self.graph["actions"][-1]["environmentVariables"] = [dict(key=item["name"], value=item["value"]) for item in build.ENVIRONMENT]

    def entry(self, key):
        return next(item for item in self.entries if (item["targetLabel"], item["mnemonic"]) == key)

    def steps(self):
        owners = {number: owner for owner, number in self.owners.items()}
        return [(owners[action["targetId"]], action["mnemonic"]) for action in self.graph["actions"]]

    def action(self, key):
        return next(action for action, step in zip(self.graph["actions"], self.steps()) if step == key)

    def edit(self, key, change):
        """The same change of a command in the log and in the graph, as another rule would make it."""
        for arguments in (self.entry(key)["commandArgs"], self.action(key)["arguments"]):
            change(arguments)

    def attach(self, key, path, text="more"):
        self.entry(key)["inputs"].append(file(full(path), text))
        self.graph["depSetOfFiles"][self.action(key)["inputDepSetIds"][0] - 1]["directArtifactIds"].append(self.artifact(path))

    def detach(self, key, path):
        """An action no longer reads a file, neither in the log nor in the graph."""
        found = self.entry(key)
        assert any(item["path"].startswith(full(path)) for item in found["inputs"])
        found["inputs"] = [item for item in found["inputs"] if item["path"] != full(path) and not item["path"].startswith(full(path) + "/")]
        first = self.action(key)["inputDepSetIds"][0] - 1
        for files in self.graph["depSetOfFiles"][first:first + 2]:
            files["directArtifactIds"] = [number for number in files["directArtifactIds"] if number != self.ids[path]]

    def made(self, path, text):
        """Every action that makes a file makes another one."""
        for entry in self.entries:
            for item in entry.get("actualOutputs", ()):
                if item["path"] == full(path):
                    item["digest"] = digest(text)

    def log(self):
        return "\n".join(map(json.dumps, self.entries)) + "\n"

    def check_out(self, folder):
        for name, text in self.commit.items():
            path = Path(folder) / "fang" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        return Path(folder) / "fang"


def pair_of(arm, server="server", library="same", change=lambda made: None, revision=None, installed=None, commit=None):
    # Making a build takes longer than copying one.
    key = arm, server, library, json.dumps(commit)
    made = pickle.loads(BUILDS.setdefault(key, None) or BUILDS.__setitem__(key, pickle.dumps(Build(arm, server, library, commit))) or BUILDS[key])
    change(made)
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / arm
        path.write_text(server if installed is None else installed)
        return build.evidence(made.log(), made.graph, made.check_out(folder), path, arm, revision or ("1" if arm.startswith("base") else "2") * 40, "4" * 40, RATTLE, RUN)


def record(*arguments, **named):
    return pair_of(*arguments, **named)[0]


def metadata(records):
    return dict(run=dict(RUN), revisions=dict(base="1" * 40, head="2" * 40), rattle_commit=RATTLE, binaries={arm: records[arm]["server"] for arm in ARMS})


def add(*more):
    return lambda arguments: arguments.extend(more)


def drop(flag, values=1):
    def edit(arguments):
        while flag in arguments:
            del arguments[arguments.index(flag):arguments.index(flag) + 1 + values]
    return edit


def value(flag, new, at=0):
    return lambda arguments: arguments.__setitem__([place for place, word in enumerate(arguments) if word == flag][at] + 1, new)


def word(place, new):
    return lambda arguments: arguments.__setitem__(place, new)


def swap(flag, first, second):
    def edit(arguments):
        places = [place + 1 for place, found in enumerate(arguments) if found == flag]
        arguments[places[first]], arguments[places[second]] = arguments[places[second]], arguments[places[first]]
    return edit


# The fixture's folders hold two small sources each.
REAL_IMAGES = build.LOGIC_IMAGES
TWO = {path: build.image(file(path, "logic")) for path in ("A.antt", "B/C.antt")}
build.LOGIC_IMAGES = build.logic_images([dict(name=name, folder=folder, sources=TWO, **build.tree_of(TWO)) for name, folder in LOGIC])


class Evidence(unittest.TestCase):
    def refuse(self, reason, change, **more):
        with self.subTest(reason=reason), self.assertRaisesRegex((ValueError, KeyError), reason):
            record("base-1", change=change, **more)

    def test_a_good_build_leaves_a_record_without_paths_of_the_machine(self):
        found = record("base-1")
        self.assertEqual(found["server"], dict(bytes=6, sha256=hashlib.sha256(b"server").hexdigest()))
        self.assertEqual((len(found["actions"]), found["library_actions_from_a_cache"], len(found["logic"])), (11, 4, 42))
        self.assertEqual([(row["owner"], row["cached"]) for row in found["producers"]], [(step["owner"], bool(number % 2)) for number, step in enumerate(PRODUCERS)])
        self.assertEqual([row["logic"] for row in found["actions"]], [0, 0, 41, 41, 41, 41, 0, 41, 41, 42, 0])
        self.assertEqual((found["started"], found["last_started"]), ("2026-12-25T00:00:00.5Z", "2026-12-25T00:00:10.5Z"))
        self.assertNotIn("bazel-out", json.dumps(found))
        build.check_record(json.loads(json.dumps(found)), "base-1")

    def test_the_pinned_tables_are_those_of_a_real_build(self):
        """The rest of these tests builds its log from the same tables. These numbers and words come from a build with the pinned compiler."""
        self.assertEqual((len(LOGIC), len(dict(LOGIC)), len(set(dict(LOGIC).values()))), (42, 42, 42))
        self.assertEqual(hashlib.sha256("".join(f"{name}={folder}\n" for name, folder in LOGIC).encode()).hexdigest(), "19b1f4e9bc993a0cc46ab6472d2208e7bbf829dc1b4767c475c423f3b8aba456")
        commit = [SOURCES + name for name in ("src/lib.rt", "specs/Lib.antt", "proofs/Lib.antt")]
        self.assertEqual([len(build.reads_of(key, commit)) for key in ACTIONS], [6, 6, 21, 24, 22, 18, 8, 23, 23, 21, 1])
        self.assertEqual(len(build.inventory()), 45)
        self.assertEqual({path: maker for path, maker in build.MAKERS.items() if path.startswith(RULES)} | {COMPILER: build.MAKERS[COMPILER]}, {
            COMPILER: "@@rattle+//:bootstrapped Genrule", RULES + "logic.hashes": "@@rattle+//bazel:logic Action", RULES + "linux_logic.hashes": "@@rattle+//bazel:linux_logic Action",
            RULES + "checked_logic": "@@rattle+//bazel:checked_logic RattleLogic", RULES + "checked_linux_logic": "@@rattle+//bazel:checked_linux_logic RattleLogic"})
        # The threads that a build has on a machine with four CPUs, for each of the eleven actions but the copy.
        self.assertEqual([build.command_of(key, commit)["--threads"] for key in list(ACTIONS)[:-1]], [["1"]] * 2 + [["12"]] * 4 + [["1"]] + [["12"]] * 3)
        self.assertEqual([step["arguments"][step["arguments"].index("--threads") + 1] for step in PRODUCERS[-2:]], ["12", "12"])
        for mnemonic, flag, endings in (("RattleInterface", "--codegen-output", ("rti", "rtc")), ("RattleBodies", "--export-output", ("rtb", "rtg"))):
            command = build.command_of((FANG, mnemonic), commit)
            self.assertEqual({name: values for name, values in command.items() if name.endswith("output")}, {"--output": [f"bin/external/fang+/fang.{endings[0]}"], flag: [f"bin/external/fang+/fang.{endings[1]}"]})
        self.assertEqual(build.command_of(TESTS, commit), {
            "--crate-name": ["fang"], "--output": ["bin/external/fang+/fang.tests.theorem"], "--threads": ["12"], "--tests": [""], "--untracked": ["external/fang+/src/lib.rt"],
            "--logic-hashes": ["bin/external/rattle+/bazel/logic.hashes"], "--checked-logic": ["bin/external/rattle+/bazel/checked_logic"],
            "--interface": [f"bin/external/rattle+/library/{name}/{name}.rti" for name in ("core", "std")],
            "--contracts": [f"bin/external/rattle+/library/{name}/{name}.contracts" for name in ("core", "os", "access", "global", "alloc", "heap", "std")],
            "--antt": ["Lib.antt=external/fang+/proofs/Lib.antt"], "--spec": ["Lib.antt=external/fang+/specs/Lib.antt"]})

    def test_every_action_must_have_run_in_this_build(self):
        for key in ACTIONS:
            def field(name, value):
                return lambda made: made.entry(key).update({name: value})

            def without(name):
                return lambda made: made.entry(key).pop(name)
            for change, reason in (
                    (field("cacheHit", True), "came from a cache|strange runner"), (field("cacheHit", None), "strange runner"), (field("runner", "disk cache hit"), "came from a cache"),
                    (field("runner", "remote"), "strange runner"), (field("runner", ""), "strange runner"), (without("cacheHit"), "cacheHit"),
                    (field("exitCode", 1), "did not end well"), (field("exitCode", False), "did not end well"), (without("exitCode"), "exitCode"),
                    (field("status", "TIMEOUT"), "did not end well"), (lambda made: made.entries.remove(made.entry(key)), "does not hold every action"),
                    (lambda made: made.entries.append(copy.deepcopy(made.entry(key))), "twice"), (field("listedOutputs", ["other"]), "other files than|makes other files|other actions of Fang or of the server"),
                    (field("targetLabel", key[0] + "x"), "does not know"), (field("mnemonic", "RattleMir"), "does not know"),
                    (lambda made: made.entry(key)["commandArgs"].append("x"), "not the graph's"), (lambda made: made.action(key)["arguments"].append("x"), "not the graph's"),
                    (lambda made: made.edit(key, add("--trial")), "must not have|not published by a copy"),
                    (field("environmentVariables", [dict(name="RATTLE_FALLBACK", value="1")]), "another environment"), (field("actualOutputs", []), "other files than|makes other files|other actions of Fang or of the server"),
                    (lambda made: made.entry(key)["inputs"].append(made.entry(key)["inputs"][0]), "read a file twice"),
                    # The log and the graph must name the same files.
                    (lambda made: made.entry(key)["inputs"].pop(0), "exactly the files of the graph|read another checked_logic"),
                    (lambda made: made.entry(key)["inputs"].append(file("stream/other.rt", "x")), "exactly the files of the graph"),
                    (lambda made: made.graph["depSetOfFiles"][made.action(key)["inputDepSetIds"][0] - 1]["directArtifactIds"].pop(), "exactly the files of the graph")):
                with self.subTest(key=key):
                    self.refuse(reason, change)

    def test_the_graph_has_exactly_the_actions_of_the_rules(self):
        """Another action of the same owner and kind is refused, whatever its command or its output is."""
        for key, outputs in ACTIONS.items():
            def twin(made):
                made.act(*key, [build.folder_of(key[0]) + "other" + name for name in outputs], arguments=["other"])

            def again(made):
                made.graph["actions"].append(copy.deepcopy(made.action(key)))

            def renamed(made):
                made.graph["pathFragments"][2 * made.ids[build.folder_of(key[0]) + outputs[0]] - 1]["label"] = "other"
            for change, reason in ((twin, "other actions of Fang or of the server: more"), (again, "two actions of the graph make"), (renamed, "other actions of Fang or of the server"),
                                   (lambda made: made.graph["actions"].remove(made.action(key)), "other actions of Fang or of the server: more .*missing")):
                with self.subTest(key=key):
                    self.refuse(reason, change)
        for owner, mnemonic, outputs in build.inventory():
            def gone(made):
                made.graph["actions"] = [action for action in made.graph["actions"] if action["outputIds"][0] != made.ids[build.folder_of(owner) + outputs[0]]]
            if outputs[0] not in sum(ACTIONS.values(), ()):
                self.refuse("other actions of Fang or of the server", gone)
        self.refuse("other actions of Fang or of the server", lambda made: made.act(FANG + "2", "RattleTheorem", ["bin/external/fang+/fang2.theorem"]))
        self.refuse("other actions of Fang or of the server", lambda made: made.act(FANG, "Genrule", ["bin/external/fang+/more"]))

    def test_the_graph_names_each_artifact_once(self):
        def twice(name):
            return lambda made: made.graph[name].append(dict(made.graph[name][0]))

        def namesake(made):
            """Another artifact with the path of a proof."""
            path = SOURCES + "proofs/Lib.antt"
            made.graph["artifacts"].append(dict(id=9999, pathFragmentId=2 * made.ids[path] + 1))
        for change, reason in (
                (twice("targets"), "id twice.*a target"), (twice("pathFragments"), "id twice.*a path fragment"), (twice("artifacts"), "id twice.*an artifact"), (twice("depSetOfFiles"), "id twice.*a set of files"),
                (namesake, "two artifacts of the graph have one path"), (lambda made: made.graph["pathFragments"][0].update(parentId=made.graph["pathFragments"][0]["id"]), "has no end"),
                (lambda made: made.graph["pathFragments"].append(dict(id=99999, label="x.verdict.axioms")), "list of axioms"),
                (lambda made: made.graph["pathFragments"].append(dict(id=99999, label="stream_server.verdict.axioms")), "list of axioms"),
                (lambda made: made.graph["actions"][0]["arguments"].append("@x.params"), "from a file")):
            self.refuse(reason, change)

    def test_no_command_may_differ_from_the_pinned_one(self):
        def change(key, edit):
            return lambda made: made.edit(key, edit)
        for key, edit, reason in (
                *((VERDICT, add(*more), "must not have") for more in (("--fallback",), ("--axiom", "x"), ("--axiom=x",), ("--no-fallback=x",), ("--only", "x"), ("-O0",), ("-O3=x",),
                                                                      ("--unproved-module", "x"), ("--trial",), ("--tests",))),
                # The short form of a record is no path of the build.
                *((SERVED, value(flag, found), "starts with bin/") for flag, found in (("--checked-logic", TREES[0]), ("--output", "bin/stream/stream_server.theorem"),
                                                                                      ("--untracked", "x=bin/stream/stream_server.rt"))),
                (SERVED, add("--tests"), "must not have"), (TESTS, drop("--tests", 0), "--tests 0 times"), (TYPING, drop("--contracts"), "--contracts 0 times"),
                (VERDICT, add("-O3"), "-O3 2 times"), (VERDICT, add("--no-fallback"), "--no-fallback 2 times"), (VERDICT, add("--output", "x"), "--output 2 times"),
                (VERDICT, drop("-O3", 0), "-O3 0 times"), (VERDICT, drop("--no-fallback", 0), "--no-fallback 0 times"), (VERDICT, drop("--bodies"), "--bodies 0 times"),
                (VERDICT, drop("--checked-logic"), "--checked-logic 0 times"), (VERDICT, add("x"), "files 10 times"), (SERVED, add("x"), "must not have"),
                (CONTRACTS, drop("--antt"), "--antt 0 times"), (VERDICT, value("--bodies", "evil.rtb", at=8), "other values of --bodies"),
                (SERVED, value("--checked-logic", "evil"), "other values of --checked-logic"), (VERDICT, value("--checked-logic", full(TREES[0])), "other values of --checked-logic"),
                (TYPING, value("--contracts", "evil"), "other values of --contracts"), (SERVED, swap("--contracts", 0, 1), "other values of --contracts"),
                (CONTRACTS, value("--library-crates", "core"), "other values of --library-crates"),
                (SERVED, value("--output", f"{BIN}/stream/other.theorem"), "other values of --output"), (SERVED, value("--crate-name", "x"), "other values of --crate-name"),
                *((key, value("--threads", other), "other values of --threads") for key, other in ((VERDICT, "0"), (VERDICT, "8"), (SERVED, "1"), ((SERVER, "RattleBodies"), "12"))), (VERDICT, add("--threads"), "--threads 2 times"), (VERDICT, drop("--threads"), "--threads 0 times"),
                (SERVED, word(1, "typing"), "not that of the compiler"), (SERVED, word(0, "evil/rattle"), "not that of the compiler"), (SERVED, word(0, "/bin/rattle"), "not that of the compiler"),
                (PUBLISH, word(0, "/evil/bash"), "copy of its verdict"), (PUBLISH, word(2, 'cp /other "$2"'), "copy of its verdict"), (PUBLISH, word(4, f"{BIN}/stream/other"), "copy of its verdict")):
            with self.subTest(key=key):
                self.refuse(reason, change(key, edit))

    def test_the_logic_is_exactly_that_of_the_pinned_compiler(self):
        reason = "does not have the logic of the pinned compiler"
        for key in (key for key in ACTIONS if build.logic_of(key)):
            first, last = LOGIC[0], LOGIC[build.logic_of(key) - 1]
            for edit in (
                    add("--logic", f"More={LOGIC[1][1]}"), add("--logic", "=".join(first)), drop("--logic"), swap("--logic", 0, 1), value("--logic", f"{first[0]}={LOGIC[1][1]}"),
                    value("--logic", f"{first[0]}=external/rattle+/logic/l0/src"), value("--logic", f"other={first[1]}"), value("--logic", first[1]), add("--logic"),
                    lambda arguments: arguments.__delitem__(slice(arguments.index("=".join(last)) - 1, arguments.index("=".join(last)) + 1))):
                with self.subTest(key=key):
                    self.refuse(reason, lambda made: made.edit(key, edit))
            # The verdict has one entry more than the steps before it.
            if key != VERDICT:
                self.refuse(reason, lambda made: made.edit(key, add("--logic", "=".join(LOGIC[-1]))))
            for path, wanted in ((first[1] + "/A.antt", None), (first[1] + "/B/C.antt", None)):
                self.refuse("read other sources of std", lambda made: made.detach(key, path))

            def empty(made):
                for name in ("A.antt", "B/C.antt"):
                    made.detach(key, f"{last[1]}/{name}")
            self.refuse(f"read other sources of {last[0]}", empty)
            self.refuse("read other sources of std", lambda made: made.attach(key, first[1] + "/D.antt"))
            self.refuse("read other sources of std", lambda made: next(item for item in made.entry(key)["inputs"] if item["path"] == first[1] + "/A.antt").update(digest=digest("evil")))
            # A file outside the folders of the logic, one that is no source of the logic, and one that an action makes.
            for path in ("external/rattle+/logic/more/src/A.antt", first[1] + "/A.txt", "external/evil/A.antt"):
                self.refuse("may read or make|not its to read", lambda made: made.attach(key, path))

            def planted(made):
                made.act("@@evil//:evil", "Genrule", [first[1] + "/A.antt"])
            self.refuse("may read or make|read other sources|not its to read", planted)

        # Every step alike has a source less, one more or another one: only the pinned hash shows it.
        def everywhere(change, names="A.antt B/C.antt"):
            def edit(made):
                for key in [key for key in ACTIONS if build.logic_of(key)] + [(step["owner"], step["mnemonic"]) for step in PRODUCERS if step["logic"][0] == 0 != step["logic"][1]]:
                    change(made, key)
                made.edit(("@@rattle+//bazel:compiler_logic", "Action"), lambda words: words.__setitem__(2, words[2].replace(f"'{LOGIC[0][1]}' A.antt B/C.antt", f"'{LOGIC[0][1]}' {names}")))
            return edit
        path = LOGIC[0][1] + "/B/C.antt"
        for change, names in ((lambda made, key: made.detach(key, path), "A.antt"), (lambda made, key: made.attach(key, LOGIC[0][1] + "/D.antt"), "A.antt B/C.antt D.antt"),
                              (lambda made, key: next(item for item in made.entry(key)["inputs"] if item["path"] == path).update(digest=digest("evil")), "A.antt B/C.antt")):
            self.refuse("other sources of the logic than the pinned compiler", everywhere(change, names))
        with unittest.mock.patch.object(build, "LOGIC_IMAGES", REAL_IMAGES):
            self.refuse("other sources of the logic than the pinned compiler", lambda made: None)
        self.refuse("logic of the pinned compiler", lambda made: made.edit((SERVER, "RattleBodies"), add("--logic", "=".join(first))))

    def test_a_commit_may_add_specifications_and_proofs_where_the_rules_find_them(self):
        """Every action that reads them must then name them, by the names that the pinned rules give them."""
        for name in ("specs/Extra.antt", "specs/Http2/More.antt", "lemmas/More.antt", "proofs/Extra.antt", "proofs/Http2/More.antt", "proofs/Impls/B.antt", "src/more.rt", "src/data.txt"):
            with self.subTest(name=name):
                found = record("base-1", commit=COMMIT | {name: "more"})
                self.assertEqual(found["files"][SOURCES + name] | dict(id=0), dict(id=0, maker=None, tree=False, files=1, bytes=4, sha256=digest("more")["hash"]))
        record("base-1", commit={"src/lib.rt": "", "specs/Lib.antt": "", "proofs/Lib.antt": ""})
        # A commit without specifications, without proofs or without both gives the steps no flag for them.
        for names in (("specs/Lib.antt",), ("proofs/Lib.antt",), ()):
            commit = {name: "" for name in ("src/lib.rt", *names)}
            found = record("base-1", commit=commit)
            self.assertEqual({path.removeprefix(SOURCES) for path, value in found["files"].items() if value["maker"] is None and path != FIXTURE}, set(commit))
            for key, roles in build.ROLES.items():
                for flag, role in roles.items():
                    if not build.antt_of(map(SOURCES.__add__, commit), role):
                        self.refuse(f"{flag} 1 times and not 0 times", lambda made: made.edit(key, add(flag, "x")), commit=commit)
        self.assertEqual(build.antt_of(map(SOURCES.__add__, COMMIT), "specs"), {
            SOURCES + "specs/Lib.antt": "Lib.antt", SOURCES + "specs/Http2/Frames.antt": "Http2/Frames.antt", SOURCES + "lemmas/Bytes.antt": "Lemmas/Bytes.antt",
            SOURCES + "proofs/Impls.antt": "../proofs/Impls.antt", SOURCES + "proofs/Impls/A.antt": "../proofs/Impls/A.antt"})
        self.assertEqual(build.antt_of(map(SOURCES.__add__, COMMIT), "proofs"), {SOURCES + name: name[7:] for name in COMMIT if name.startswith("proofs/")})

    def test_each_specification_and_proof_is_bound_to_its_role_source_and_commit(self):
        for key, roles in build.ROLES.items():
            for flag, role in roles.items():
                for path, name in build.antt_of(map(SOURCES.__add__, COMMIT), role).items():
                    named, other = f"{name}={path}", f"{SOURCES}{role}/Other.antt"

                    def quietly(made):
                        """The step neither names nor reads it, as if the rule had overlooked it."""
                        made.edit(key, lambda arguments: arguments.__delitem__(slice(arguments.index(named) - 1, arguments.index(named) + 1)))
                        made.detach(key, path)

                    def renamed(made):
                        made.edit(key, lambda arguments: arguments.__setitem__(arguments.index(named), f"{name}={other}"))
                        made.detach(key, path)
                        made.attach(key, other)

                    def changed(made):
                        next(item for item in made.entry(key)["inputs"] if item["path"] == path).update(digest=digest("evil"))

                    def foreign(made):
                        made.act("@@evil//:evil", "Genrule", [path])
                    for change, reason in (
                            (quietly, f"{flag} . times and not"), (renamed, "times and not"), (foreign, "from an action that the rules do not have"),
                            # Two roles, or two actions, must read one file.
                            (changed, "read another .* than another action|not those of the commit"),
                            (lambda made: made.edit(key, lambda arguments: arguments.__setitem__(arguments.index(named), f"X{named}")), f"other values of {flag}"),
                            (lambda made: made.edit(key, lambda arguments: arguments.__setitem__(arguments.index(named), named.replace(SOURCES, "external/evil/"))), f"other values of {flag}"),
                            (lambda made: made.edit(key, add(flag, named)), f"{flag} . times and not"), (lambda made: made.detach(key, path), "with other inputs"),
                            (lambda made: made.commit.update({path.removeprefix(SOURCES): "other"}), "not those of the commit"),
                            (lambda made: made.commit.pop(path.removeprefix(SOURCES)), "not those of the commit")):
                        with self.subTest(key=key, flag=flag, path=path):
                            self.refuse(reason, change)
        # A file of the commit that no step reads at all, and one that a step reads and the commit does not have.
        for name in ("specs/New.antt", "lemmas/New.antt", "proofs/New.antt", "src/new.rt"):
            self.refuse(f"not those of the commit: .*{name}", lambda made: made.commit.update({name: "new"}))
        self.refuse("with other inputs", lambda made: made.attach((FANG, "RattleBodies"), SOURCES + "src/new.rt"))

        def everywhere(made):
            for key in ((FANG, "RattleInterface"), (FANG, "RattleBodies"), CONTRACTS, THEOREM, TESTS):
                made.attach(key, SOURCES + "src/new.rt")
        self.refuse("not those of the commit: .*one that it does not have", everywhere)

    def test_what_a_step_read_is_exact(self):
        """By path, artifact, maker and hash, for every file of every action."""
        commit = [SOURCES + name for name in COMMIT]
        for key in ACTIONS:
            for path in sorted(build.reads_of(key, commit)):
                with self.subTest(key=key, path=path):
                    self.refuse("with other inputs", lambda made: made.detach(key, path))
            for path in sorted({f"{LIBRARIES}library/std/std.contracts.layouts", "bin/external/fang+/fang.rtg", "bin/stream/stream_server.rtg"}
                               - build.reads_of(key, commit)):
                text = f"{path.rpartition('/')[2]} same" if path.endswith("rtg") else "library"
                with self.subTest(key=key, path=path):
                    self.refuse("with other inputs", lambda made: made.attach(key, path, text))
            for path in ("bin/external/fang+/more", "bin/external/rattle+/more", "external/fang+/more", "external/fang+/specs/more", "stream/more", "/etc/passwd"):
                self.refuse("not a plain relative one" if path[0] == "/" else "may read or make|not its to read", lambda made: made.attach(key, path))
        for path in sorted(path for path in build.MAKERS if path.startswith(LIBRARIES)):
            def moved(made):
                """The same file, from another action."""
                action = next(action for action in made.graph["actions"] if made.ids[path] in action["outputIds"])
                action["outputIds"] = [number for number in action["outputIds"] if number != made.ids[path]]
                made.act("@@evil//:evil", "Genrule", [path])

            def nobody(made):
                made.graph["actions"] = [action for action in made.graph["actions"] if made.ids[path] not in action["outputIds"]]
            behind = path in {step["output"] for step in PRODUCERS}
            self.refuse("other files than|do not have .* once|other artifacts" if behind else f"has {build.re.escape(path)} from an action that the rules do not have", moved)
            self.refuse("do not have .* once" if behind else "from None", nobody)

    def test_the_compiler_and_the_logic_are_made_by_the_pinned_steps(self):
        """Each of the seven steps behind the build, with one thing changed in the log, in the graph or in both."""
        for step in PRODUCERS:
            key = step["owner"], step["mnemonic"]
            name = build.re.escape(f"{key[1]} of {key[0]}")

            def twice(made):
                made.act(*key, ["bin/evil/more"])
            for change, reason in (
                    (lambda made: made.entries.remove(made.entry(key)), f"do not have {name} once"), (lambda made: made.entries.append(copy.deepcopy(made.entry(key))), f"ran {name} twice"),
                    (lambda made: made.action(key).update(mnemonic="Other"), f"do not have {name} once"), (twice, f"do not have {name} once"),
                    (lambda made: made.entry(key).update(exitCode=1), "did not end well"), (lambda made: made.entry(key).update(exitCode=False), "did not end well"),
                    (lambda made: made.entry(key).update(status="TIMEOUT"), "did not end well"), (lambda made: made.entry(key).update(cacheHit=None), "strange runner"),
                    (lambda made: made.entry(key).update(runner=""), "strange runner"),
                    (lambda made: made.entry(key)["environmentVariables"].append(dict(name="A", value="b")), "environment that is not the graph's"),
                    (lambda made: made.action(key)["environmentVariables"].append(dict(key="A", value="b")), "environment that is not the graph's"),
                    (lambda made: (made.entry(key)["environmentVariables"].append(dict(name="A", value="b")), made.action(key)["environmentVariables"].append(dict(key="A", value="b"))), f"another environment of {name}"),
                    (lambda made: made.entry(key)["commandArgs"].append("x"), "command that is not the graph's"), (lambda made: made.action(key)["arguments"].append("x"), "command that is not the graph's"),
                    (lambda made: made.edit(key, add("x")), f"another command of {name}"), (lambda made: made.edit(key, add("{bin}/x")), "word that a record uses"),
                    (lambda made: made.edit(key, lambda words: words.__setitem__(2, words[2] + "; true")), f"another command of {name}"),
                    (lambda made: made.edit(key, lambda words: words.__setitem__(2, words[2].replace("external/rattle+/", "external/evil/").replace("/rattle ", "/evil "))), f"another command of {name}"),
                    (lambda made: made.edit(key, word(0, "/bin/sh")), f"another command of {name}"),
                    (lambda made: made.attach(key, "external/evil/x"), f"{name} with other inputs"), (lambda made: made.entry(key)["inputs"].append(file("external/evil/x", "x")), "did not read exactly"),
                    (lambda made: made.entry(key)["inputs"].append(copy.deepcopy(made.entry(key)["inputs"][0])), "read a file twice"),
                    (lambda made: made.entry(key)["listedOutputs"].append("x"), "other files than|makes other files|other actions of Fang or of the server"), (lambda made: made.action(key)["outputIds"].append(made.artifact("bin/evil/more")), "other files than|makes other files|other actions of Fang or of the server"),
                    (lambda made: made.entry(key)["actualOutputs"].append(file(f"{BIN}/evil", "x")), "makes? other files|made other files"), (lambda made: made.entry(key)["actualOutputs"].clear(), "other files than|makes other files|other actions of Fang or of the server"),
                    (lambda made: made.entry(key)["actualOutputs"].append(copy.deepcopy(made.entry(key)["actualOutputs"][0])), "made a file twice"),
                    (lambda made: made.entry(key)["actualOutputs"][0].update(digest=digest("evil")), "than the one made before|was built with another|not the one that its own build made")):
                self.refuse(reason, change)
            for path in step["reads"]:
                self.refuse("with other inputs", lambda made: made.detach(key, path))
                self.refuse("than the one made before|with another|than the pinned rules|not the one that its own build", lambda made: next(
                    item for item in made.entry(key)["inputs"] if item["path"].startswith(full(path))).update(digest=digest("evil")))
            for library, folder in LOGIC[slice(*step["logic"])]:
                with self.subTest(key=key, library=library):
                    self.refuse(f"read other sources of {library}", lambda made: made.detach(key, folder + "/B/C.antt"))
                    self.refuse(f"read other sources of {library}", lambda made: next(item for item in made.entry(key)["inputs"] if item["path"] == folder + "/A.antt").update(digest=digest("evil")))
            if step["logic"][1] < len(LOGIC):
                self.refuse("with other inputs|not its to read", lambda made: made.attach(key, LOGIC[step["logic"][1]][1] + "/A.antt", "logic"))

    def test_the_pinned_steps_are_those_of_a_real_build(self):
        """Lines of the commands as a real build has them."""
        first, second, *_, last = PRODUCERS
        self.assertEqual(first["arguments"], ["/bin/bash", "-c", "source external/bazel_tools/tools/genrule/genrule-setup.sh; cp external/rattle+/build/rattle {bin}/external/rattle+/rattle"])
        self.assertTrue(second["arguments"][2].startswith("set -e\nexec > {bin}/external/rattle+/bazel/compiler_logic.hashes\nbash external/rattle+/bazel/hash_library.sh std 'external/rattle+/antt/lib/src' A.antt B/C.antt\n"))
        self.assertTrue(PRODUCERS[2]["arguments"][2].startswith("set -e\nexec > {bin}/external/rattle+/bazel/stated_logic.hashes\ncat {bin}/external/rattle+/bazel/compiler_logic.hashes\nbash "))
        self.assertEqual(last["arguments"][2], "set -e\ncp -RL {bin}/external/rattle+/bazel/checked_logic/. {bin}/external/rattle+/bazel/checked_linux_logic\n"
                         "chmod -R u+w {bin}/external/rattle+/bazel/checked_linux_logic\nexec {bin}/external/rattle+/rattle \"$@\"")
        self.assertEqual([step["logic"] for step in PRODUCERS], [[0, 0], [0, 16], [16, 37], [37, 41], [41, 42], [0, 41], [0, 42]])
        self.assertEqual([len(step["arguments"]) for step in PRODUCERS], [3, 3, 3, 3, 3, 95, 97])
        script, folder = "external/rattle+/bazel/hash_library.sh", "bin/external/rattle+/bazel/"
        self.assertEqual([step["reads"] for step in PRODUCERS], [
            ["external/bazel_tools/tools/genrule/genrule-setup.sh", "external/rattle+/build/rattle"], [script], [script, folder + "compiler_logic.hashes"], [script, folder + "stated_logic.hashes"],
            [script, folder + "logic.hashes"], ["bin/external/rattle+/rattle", folder + "logic.hashes"], ["bin/external/rattle+/rattle", folder + "linux_logic.hashes", folder + "checked_logic"]])
        self.assertEqual({step["owner"]: step["environment"] for step in PRODUCERS if step["environment"] != build.ENVIRONMENT}, {
            "@@rattle+//:bootstrapped": [dict(name="PATH", value="/bin:/usr/bin:/usr/local/bin")], **{f"@@rattle+//bazel:{name}": [] for name in ("compiler_logic", "stated_logic", "logic", "linux_logic")}})
        self.assertEqual(REAL_SCRIPTS, {"external/bazel_tools/tools/genrule/genrule-setup.sh": "2138ccc4608e0a41291680587baced12bb80379b6924c3c4c2d9ef272f99139f",
                                        "external/rattle+/bazel/hash_library.sh": "83f38f16f496d135fde6b4e1bdedbbac22f57911d9fbf4d5a7f679937a2c77d5"})
        for path in REAL_SCRIPTS:
            with unittest.mock.patch.dict(build.SCRIPTS, {path: REAL_SCRIPTS[path]}):
                self.refuse(f"another {path.rpartition('/')[2]} than the pinned rules", lambda made: None)

    def test_the_pins_are_those_of_the_real_compiler(self):
        self.assertEqual(REAL_COMPILER, "f33002fbf311d44a0c1d4df229dbcbed5bdb06e401a992fb12f615fdc35747e0")
        # The count and the hash over the folders are those of the hosted A/A run 51781527614.
        self.assertEqual(REAL_IMAGES[:2], (1759, "0bbe1f9e537930b499621864a0ba557136df2e691b5976a519ded5bbe664d86e"))
        # What the two hashes are made of, word for word: the older one has a line for each folder, the newer one also a line for each source.
        rows = [dict(name=name, folder=folder, sources=TWO, **build.tree_of(TWO)) for name, folder in LOGIC]
        folders = "".join(f"{name}={folder} 2 10 {build.tree_of(TWO)['sha256']}\n" for name, folder in LOGIC)
        self.assertEqual(build.logic_images(rows)[:2], (84, hashlib.sha256(folders.encode()).hexdigest()))
        self.assertNotEqual(*build.logic_images(rows)[1:])
        # Each of the pinned values is compared: with one of the real ones in its place, the small fixture is refused.
        with unittest.mock.patch.object(build, "COMPILED", REAL_COMPILER):
            self.refuse("another compiler than the pinned one", lambda made: None)
        for place in range(3):
            pins = list(build.LOGIC_IMAGES)
            pins[place] = REAL_IMAGES[place]
            with self.subTest(place), unittest.mock.patch.object(build, "LOGIC_IMAGES", tuple(pins)):
                self.refuse("other sources of the logic than the pinned compiler", lambda made: None)

    def test_the_graph_has_the_environment_too(self):
        """Another environment of an own action in the graph alone, although the log has the pinned one."""
        more = dict(key="RATTLE_FALLBACK", value="1")
        for key in ACTIONS:
            for change in (lambda found: found.update(environmentVariables=[*found.get("environmentVariables", ()), more]), lambda found: found.update(environmentVariables=[more]),
                           *(() if key == PUBLISH else (lambda found: found.pop("environmentVariables"),))):
                with self.subTest(key):
                    self.refuse("environment that is not the graph's", lambda made: change(made.action(key)))

    def test_a_directory_is_no_file(self):
        """What a rule declares a directory or a file is one in the graph too, whatever the log has below its path."""
        def retype(path):
            def change(made):
                artifact = made.graph["artifacts"][made.ids[path] - 1]
                if not artifact.pop("isTreeArtifact", False):
                    artifact.update(isTreeArtifact=True)
            return change
        for path, reason in ((PROOF_CACHE, "a file in place of a directory|made other files than the graph says"), (build.FOLDERS[SERVER] + "stream_server", "a directory in place of a file|made other files than the graph says"),
                             (TREES[0], "makes? other files|made other files|did not read exactly"), (COMPILER, "did not read exactly"), (PRODUCERS[1]["output"], "makes? other files|made other files|did not read exactly")):
            with self.subTest(path):
                self.refuse(reason, retype(path))

        # The log agrees: one file below the path of a hash list, for the step that makes it and for those that read it.
        def moved(made):
            path = PRODUCERS[1]["output"]
            retype(path)(made)
            for entry in made.entries:
                for item in (*entry.get("inputs", ()), *entry.get("actualOutputs", ())):
                    if item["path"] == full(path):
                        item["path"] += "/part"
        self.refuse("does not name what Action of .*:compiler_logic made", moved)

    def test_the_witness_has_nothing_of_the_rest(self):
        """What the log and the graph say beyond the record can be private, so none of it is kept: not of these actions and not of others."""
        clean, own, behind = pair_of("base-1"), THEOREM, (PRODUCERS[0]["owner"], PRODUCERS[0]["mnemonic"])
        hidden = [dict(key="TOKEN", value="hidden")]

        def planted(made):
            keys = set(ACTIONS) | {(step["owner"], step["mnemonic"]) for step in PRODUCERS}
            others = [action for action, key in zip(made.graph["actions"], made.steps()) if key not in keys]
            self.assertTrue(others)
            for action in others:
                action.update(environmentVariables=hidden, arguments=["--token=hidden"])
            made.act("@@evil//:hidden", "Genrule", ["bin/hidden/file"], arguments=["hidden"])
            maker = next(action for action, key in zip(made.graph["actions"], made.steps()) if key[0].startswith("@@rattle") and key not in keys)
            maker["outputIds"].append(made.artifact("bin/external/rattle+/hidden"))
            for action in made.graph["actions"]:
                action.update(actionKey="hidden", executionInfo=hidden, executionPlatform="hidden", paramFiles=[dict(execPath="hidden", arguments=["hidden"])], fileContents="hidden")
            made.graph.update(configuration=[dict(id=1, mnemonic="hidden")], ruleClasses=[dict(id=1, name="hidden")], aspectDescriptors=["hidden"])
            for entry in made.entries:
                entry.update(platform=dict(properties=hidden), digest=dict(hash="hidden"), timeoutMillis="hidden", metrics=dict(entry.get("metrics", {}), more="hidden"))
            made.entries.append(dict(targetLabel="@@evil//:hidden", mnemonic="Genrule", cacheHit=False, runner="hidden", environmentVariables=[dict(name="TOKEN", value="hidden")]))
        record, witness = pair_of("base-1", change=planted)
        self.assertNotIn("hidden", json.dumps(record) + witness)
        self.assertEqual(witness, clean[1])
        self.assertEqual(dict(record, log_sha256=None), dict(clean[0], log_sha256=None))
        # A field that nobody knows is refused, also where nothing is kept, and the reason does not quote it.
        for name, change in (
                ("the graph", lambda made: made.graph), ("a target", lambda made: made.graph["targets"][-1]), ("a path fragment", lambda made: made.graph["pathFragments"][-1]),
                ("an artifact", lambda made: made.graph["artifacts"][-1]), ("a set of files", lambda made: made.graph["depSetOfFiles"][-1]), ("an action", lambda made: made.graph["actions"][-1]),
                ("a variable", lambda made: made.action(own)["environmentVariables"][0]), *((f"{what} of {key}", lambda made, get=get, key=key: get(made.entry(key))) for key in (own, behind) for what, get in (
                    ("an entry", lambda entry: entry), ("a file", lambda entry: entry["inputs"][-1]), ("a digest", lambda entry: entry["inputs"][-1]["digest"]), ("an output", lambda entry: entry["actualOutputs"][-1]))),
                ("a variable of the log", lambda made: made.entry(own)["environmentVariables"][0]),
                ("an entry of another action", lambda made: made.entries.append(dict(targetLabel="@@evil//:hidden", mnemonic="Genrule")) or made.entries[-1])):
            with self.subTest(name), self.assertRaisesRegex(build.Refused, r"does not know: 1$") as refused:
                pair_of("base-1", change=lambda made: change(made).update(more="hidden"))
            self.assertNotRegex(str(refused.exception), "hidden|more")

    def test_no_reason_quotes_what_the_rules_do_not_have(self):
        """The log of the job is public, so a refusal names files and actions of the rules and only counts the others."""
        theorem = full(build.FOLDERS[SERVER] + "stream_server.theorem")

        def moved(made):
            """An output that nobody reads, in another folder: neither it nor its place may reach a witness."""
            name = made.graph["artifacts"][next(action for action, key in zip(made.graph["actions"], made.steps()) if key == (SERVER, "RattleMir"))["outputIds"][0] - 1]
            made.graph["artifacts"].append(dict(name, id=(new := made.artifact("bin/hidden/stream_server.rtm"))))
            made.graph["artifacts"].pop()
            next(action for action, key in zip(made.graph["actions"], made.steps()) if key == (SERVER, "RattleMir"))["outputIds"] = [new]
        for name, change in (
                ("a word for a field", lambda made: made.graph.update({"hidden words": 1})), ("a source from elsewhere", lambda made: (made.attach((FANG, "RattleBodies"), SOURCES + "src/hidden.rt"), made.act("@@evil//:a", "Genrule", [SOURCES + "src/hidden.rt"]))),
                ("a file read", lambda made: made.entry(SERVED)["inputs"].append(file("home/hidden/token", "x"))), ("a file made", lambda made: made.entry(SERVED)["actualOutputs"].append(file("home/hidden.token", "x"))),
                ("a file listed", lambda made: made.entry(SERVED)["listedOutputs"].append("home/hidden.cache")), ("a file without a hash", lambda made: made.entry(SERVED)["inputs"].append(dict(path="home/hidden"))),
                ("a failed step", lambda made: made.entries.append(dict(made.entry(SERVED), targetLabel="//x:hidden", mnemonic="Hidden", exitCode=1))),
                ("another action of the server", lambda made: made.act("//x:hidden", "Hidden", ["bin/hidden"])), ("a file made twice", lambda made: (made.act("@@evil//:a", "Genrule", ["bin/hidden"]), made.act("@@evil//:b", "Genrule", ["bin/hidden"]))),
                ("a field with a value for a name", lambda made: made.graph.update({"token=hidden": 1})), ("an unread output elsewhere", moved),
                ("another maker", lambda made: (made.attach(SERVED, "bin/hidden/file"), made.act("@@evil//:hidden", "Genrule", ["bin/hidden/file"]))),
                ("a runner", lambda made: made.entry(SERVED).update(runner="hidden horse")), ("a status", lambda made: made.entry(SERVED).update(status="hidden")),
                ("a start", lambda made: made.entry(SERVED)["metrics"].update(startTime="2026-12-24T10:00:00.1234567890hiddenZ"))):
            with self.subTest(name), self.assertRaises(ValueError) as refused:
                pair_of("base-1", change=change)
            self.assertIsInstance(refused.exception, build.Refused)
            self.assertNotRegex(str(refused.exception), "(?i)hidden")
        # The folder of a checked logic is one hash, so a name in it does not reach the witness either.
        inside = pair_of("base-1", change=lambda made: [item.update(path=item["path"] + "-hidden") for entry in made.entries for rows in ("inputs", "actualOutputs")
                                                        for item in entry.get(rows, ()) if item["path"].startswith(full(TREES[0]) + "/")])
        self.assertNotIn("hidden", inside[1] + json.dumps(inside[0]))
        self.assertEqual(build.shown([theorem.rsplit("/", 1)[1], "hidden", COMPILER, "a/stream_server"]), f"{COMPILER}, stream_server.theorem, 2 that the rules do not have")

    def test_no_reason_repeats_a_hash(self):
        """A build in which a file has another hash wherever it is named gets as far as the pins, and their refusals don't say which hash."""
        canary, good = "c0ffee5ec7e7" * 5 + "beef", Build("base-1")
        paths = sorted({item["path"] for entry in good.entries for rows in ("inputs", "actualOutputs") for item in entry.get(rows, ())} - set(good.logic[2:]))

        def planted(*wanted):
            def change(made):
                found = [item for entry in made.entries for rows in ("inputs", "actualOutputs") for item in entry.get(rows, ()) if item["path"] in wanted]
                self.assertTrue(found)
                for item in found:
                    item["digest"] = dict(item["digest"], hash=canary)
            return change
        reasons = []
        for wanted in ((full(COMPILER), build.BUILT), *((path,) for path in paths)):
            with self.subTest(wanted):
                try:
                    pair_of("base-1", change=planted(*wanted))
                except build.Refused as refused:
                    reasons.append(str(refused))
                    self.assertNotRegex(str(refused), "c0ffee|[0-9a-f]{12}")
        self.assertEqual(reasons[0], "base-1 has another compiler than the pinned one")
        self.assertIn("base-1 has other sources of the logic than the pinned compiler", reasons)
        # The same through the command, whose words are in the public log of the job.
        for wanted in ((full(COMPILER), build.BUILT), (SOURCES + "src/lib.rt",), (good.logic[0],)):
            with self.subTest(command=wanted), tempfile.TemporaryDirectory() as name:
                folder, made = Path(name), Build("base-1")
                planted(*wanted)(made)
                for part, text in (("log", made.log()), ("graph", json.dumps(made.graph)), ("server", "server")):
                    (folder / part).write_text(text)
                with contextlib.redirect_stdout(io.StringIO()) as output, contextlib.redirect_stderr(output):
                    code = build.main(["--log", str(folder / "log"), "--graph", str(folder / "graph"), "--fang", str(made.check_out(name)), "--server", str(folder / "server"), "--arm", "base-1",
                                       "--revision", "1" * 40, "--tree", "4" * 40, "--rattle-commit", RATTLE, "--run-id", "123", "--run-attempt", "1", "--output", name])
                self.assertEqual((code, list(folder.glob("*.json*"))), (1, []))
                self.assertRegex(output.getvalue(), "^the build base-1 is refused: .+\n$")
                self.assertNotRegex(output.getvalue(), "c0ffee|[0-9a-f]{12}")

    def test_a_path_has_one_plain_spelling_before_it_belongs_to_a_folder(self):
        """What lies below a cache is dropped and what lies in checked logic becomes a part of one hash, so nothing may only seem to."""
        cache, logic, logic_step = full(PROOF_CACHE), full(TREES[0]), (PRODUCERS[-2]["owner"], PRODUCERS[-2]["mnemonic"])
        inner = Build("base-1").entry(logic_step)["actualOutputs"][0]["path"]
        self.assertTrue(inner.startswith(logic + "/"))
        reason = "has a path that is not a plain relative one"
        for path in (f"{cache}/../outside", f"{cache}/..", f"{cache}/a/../../outside", f"{cache}/./part", f"{cache}//part", f"{cache}/part/", f"./{cache}/more", f"/{cache}/more", "", ".", "..", "/", 1, None):
            self.refuse(reason, lambda made: made.entry(SERVED)["actualOutputs"].append(dict(file("x", "x"), path=path)))
            self.refuse(reason, lambda made: made.entry(SERVED)["listedOutputs"].append(path))
        for path in (f"{logic}/../outside", f"{logic}/records/../../outside", f"{logic}/records/../more", f"{logic}/./more", f"{logic}//more", f"{logic}/more/", f"./{logic}/more", f"/{logic}/more"):
            # In the step that makes the logic and in those that read it alike, so that they agree, and in one of them alone.
            def everywhere(made):
                for entry in made.entries:
                    for rows in ("inputs", "actualOutputs"):
                        if any(item["path"] == inner for item in entry.get(rows, ())):
                            entry[rows].append(file(path, "x"))
            self.refuse(reason, everywhere)
            self.refuse(reason, lambda made: made.entry(logic_step)["actualOutputs"].append(file(path, "x")))
            self.refuse(reason, lambda made: made.entry(SERVED)["inputs"].append(file(path, "x")))

        # A name with a line break could stand for two lines of the list that a directory's hash is made of.
        for mark in ("\n", "\r", "\r\n", "\0", "\t", "\x1b", "\x7f", "\x85", "\u2028", "\u2029", "\u202e", "\ud800", f"\n{'0' * 64}  "):
            for path in (f"{cache}/a{mark}b", f"{cache}/a{mark}", f"{cache}/{mark}b", f"{logic}/a{mark}b", f"{logic}/records{mark}/b"):
                rows = "actualOutputs", "inputs"
                for step, row in ((SERVED, rows[0]),) if path.startswith(cache) else ((logic_step, rows[0]), (SERVED, rows[1])):
                    self.refuse(reason, lambda made: made.entry(step)[row].append(file("x", "x") | dict(path=path)))
            self.refuse(reason, lambda made: made.entry(SERVED)["listedOutputs"].append(cache + mark))

        def respelled(made, log=True):
            """The declared folder of checked logic with another spelling, the same everywhere in the graph and in the log, or in the graph alone."""
            folder, _, name = logic.rpartition("/")
            more = "/../" + folder.rpartition("/")[2]
            made.graph["pathFragments"][2 * made.ids[TREES[0]] - 2]["label"] += more
            for entry in made.entries if log else ():
                if "listedOutputs" in entry:
                    entry["listedOutputs"] = [f"{folder}{more}/{name}" if path == logic else path for path in entry["listedOutputs"]]
                for item in (*entry.get("inputs", ()), *entry.get("actualOutputs", ())):
                    if item["path"].startswith(logic + "/"):
                        item["path"] = f"{folder}{more}/{name}" + item["path"].removeprefix(logic)
        self.refuse(reason, respelled)
        self.refuse(reason, lambda made: respelled(made, log=False))
        # Dots that are a part of a name lead nowhere, and the proof checker's own names have an apostrophe.
        for name in ("..more", "more..", "...", ".more", "a..b/.c", "Rattle-fang-crate-needs.piece'0.oantt", "Rattle-std-crate-link-claims-'.piece'0_0_0_0.oantt"):
            self.assertTrue(record("base-1", change=lambda made: made.entry(SERVED)["actualOutputs"].append(file(f"{cache}/{name}", "x"))))

    def test_the_log_lists_exactly_the_outputs_of_the_graph(self):
        """A listed folder does not stand for what is in it."""
        theorem = full(build.FOLDERS[SERVER] + "stream_server.theorem")
        for key, listed in ((SERVED, [f"{BIN}/stream", full(PROOF_CACHE)]), (SERVED, [theorem]), (SERVED, [theorem, full(PROOF_CACHE), full(PROOF_CACHE)]),
                            *(((step["owner"], step["mnemonic"]), found) for step in PRODUCERS for found in (["bazel-out"], [], [full(step["output"]), "bazel-out/more"]))):
            with self.subTest(key=key, listed=listed):
                self.refuse("makes other files than the graph says", lambda made: made.entry(key).update(listedOutputs=listed))
        # In a directory no file is a folder too.
        self.refuse("a file that is a folder too", lambda made: [entry[rows].append(file(entry[rows][at]["path"] + "/inner", "x")) for entry in made.entries for rows in ("inputs", "actualOutputs")
                                                                 for at in [next((at for at, item in enumerate(entry.get(rows, ())) if item["path"].startswith(full(TREES[0]) + "/")), None)] if at is not None])

    def test_the_graph_says_plainly_what_is_a_directory(self):
        for path in (PROOF_CACHE, TREES[0], COMPILER, SOURCES + "src/lib.rt"):
            for value in ("true", "false", "", 1, 0, None, [], {}):
                with self.subTest(path=path, value=value):
                    self.refuse("plainly what is a directory", lambda made: made.graph["artifacts"][made.ids[path] - 1].update(isTreeArtifact=value))
        self.assertTrue(record("base-1", change=lambda made: made.graph["artifacts"][made.ids[COMPILER] - 1].update(isTreeArtifact=False)))

    def test_a_step_makes_exactly_its_declared_files(self):
        """Below the path of its own cache a step may leave anything. Nothing else may stand among its outputs, and nothing twice."""
        self.assertTrue(record("base-1", change=lambda made: made.entry(SERVED)["actualOutputs"].append(file(full(PROOF_CACHE) + "/a/b", "x"))))
        theorem = full(build.FOLDERS[SERVER] + "stream_server.theorem")
        for change, reason in (
                *((lambda made, path=path: made.entry(SERVED)["actualOutputs"].append(file(path, "x")), "other files than|makes other files|other actions of Fang or of the server") for path in (
                    f"{BIN}/stream/more", f"{full(PROOF_CACHE)}2/part", f"{BIN}/evil/stream_server.theorem.cache/part", full(PROOF_CACHE).removesuffix(".cache") + "/part/x.cache", full(build.FOLDERS[FANG] + "fang.theorem.cache") + "/part")),
                (lambda made: made.entry(SERVED)["actualOutputs"].append(file(theorem, "x")), "made a file twice"),
                (lambda made: made.entry(SERVED)["actualOutputs"].append(file(full(PROOF_CACHE) + "/part", "x")), "made a file twice"),
                (lambda made: made.entry(SERVED)["actualOutputs"].append(file(full(PROOF_CACHE), "x")), "other files than|makes other files|other actions of Fang or of the server"),
                (lambda made: made.entry(SERVED)["listedOutputs"].append(theorem), "other files than|makes other files|other actions of Fang or of the server"),
                (lambda made: made.entry(SERVED)["listedOutputs"].append(full(build.FOLDERS[FANG] + "fang.theorem.cache")), "other files than|makes other files|other actions of Fang or of the server"),
                (lambda made: [item.update(path=theorem + "/part") for item in made.entry(SERVED)["actualOutputs"] if item["path"] == theorem], "other files than|makes other files|other actions of Fang or of the server"),
                (lambda made: made.entry(SERVED)["actualOutputs"][0].update(symlinkTargetPath="/etc/passwd"), "made a link"),
                (lambda made: made.entry(SERVED)["inputs"][0].update(symlinkTargetPath="/etc/passwd"), "read a link")):
            self.refuse(reason, change)

    def test_the_witness_gives_the_record_again(self):
        """The graph and the entries that are kept, and nothing else, make the same record in a replay. Whatever else they say is refused."""
        found, witness = pair_of("base-1")
        found = json.loads(json.dumps(found))
        held = json.loads(witness)
        self.assertEqual((set(held), len(held["log"])), ({"artifacts", "actions", "log", "started"}, 18))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "witness-base-1.json.xz"

            def check(content, record=found):
                path.write_bytes(content)
                build.check_witness(record, Path(folder))

            def sealed(text):
                """A text as a witness, whose hash the record has too."""
                return lzma.compress(text.encode(), preset=0), dict(found, witness_sha256=hashlib.sha256(text.encode()).hexdigest())

            def packed(change):
                changed = json.loads(witness)
                change(changed)
                return sealed(build.written(changed))
            check(lzma.compress(witness.encode()))
            self.assertIs(check(*packed(lambda held: None)), None)
            whole, bare = (next(number for number, row in enumerate(held["actions"]) if ("arguments" in row) is wanted) for wanted in (True, False))
            read = next(iter(held["log"][0]["inputs"]))
            served, made = (next(number for number, row in enumerate(held["log"]) if ((row["owner"], row["mnemonic"]) in ACTIONS) is wanted) for wanted in (True, False))

            def first(change):
                return lambda held: change(held["log"][0])

            def elsewhere(held, mnemonic):
                row = next(row for row in held["actions"] if row["mnemonic"] == mnemonic and "arguments" not in row)
                held["artifacts"]["hidden/token/" + row["outputs"][0].rsplit("/", 1)[1]] = held["artifacts"].pop(row["outputs"][0])
                row["outputs"] = ["hidden/token/" + row["outputs"][0].rsplit("/", 1)[1]]
            secret = [dict(name="TOKEN", value="hidden")]
            for name, change, reason in (
                    ("an entry less", lambda held: held["log"].pop(0), "does not hold every action"), ("a producer less", lambda held: held["log"].pop(), "do not have .* once"),
                    ("an entry twice", lambda held: held["log"].append(held["log"][0]), "twice"), ("a producer twice", lambda held: held["log"].append(held["log"][-1]), "twice"),
                    ("another action", first(lambda row: row.update(owner="@@evil//:evil", mnemonic="Genrule")), "does not know"),
                    ("an action without a file", lambda held: (held["actions"].append(dict(owner="@@hidden//a:b", mnemonic="Hidden", outputs=[])), held["actions"].sort(key=build.order)), "strange action"),
                    ("actions in another order", lambda held: held["actions"].reverse(), "in another order"), ("entries in another order", lambda held: held["log"].reverse(), "in another order"),
                    ("a huge id", lambda held: held["artifacts"][max(held["artifacts"])].__setitem__(0, 10 ** 400), "strange artifact"), ("no id", lambda held: held["artifacts"][max(held["artifacts"])].__setitem__(0, 0), "strange artifact"),
                    *((f"a start {number}", lambda held, start=start: held.update(started=start), "when the build ran") for number, start in enumerate((["2026-12-24T10:00:00." + "1" * 500 + "Z"] * 2, held["started"][:1], held["started"][::-1], [None, None], "2026", held["started"] + ["2027-12-24T10:00:00Z"]))),
                    ("an id that the record does not have", lambda held: held["artifacts"][next(path for path, found in held["artifacts"].items() if found[0] is None)].__setitem__(0, 99999), "that no record names"),
                    ("an id less", lambda held: held["artifacts"][read].__setitem__(0, None), "lacks the artifact"), ("a start for each", first(lambda row: row.update(started="2026-12-24T10:00:00Z")), "strange fields"),
                    ("a cache of a producer", lambda held: next(row for row in held["log"] if (row["owner"], row["mnemonic"]) not in ACTIONS).update(caches=["hidden.cache"]), "makes other files"),
                    ("an unused output elsewhere", lambda held: elsewhere(held, "RattleMir"), "other actions of Fang or of the server"), ("words for a runner", first(lambda row: row.update(runner="correct horse battery staple")), "strange runner"),
                    ("another time", lambda held: held["started"].__setitem__(0, "2026-12-24T00:00:00Z"), "gives another record"),
                    ("another runner", lambda held: held["log"][-1].update(runner="remote cache hit", cached=True), "gives another record"),
                    ("another source", lambda held: [row["inputs"][path].update(sha256="0" * 64) for row in held["log"] for path in row["inputs"] if path.endswith("lib.rt")], "gives another record"),
                    # Nothing can stand in a witness that `witness_of` does not put there.
                    ("a part less", lambda held: held.pop("artifacts"), "other parts"), ("a part more", lambda held: held.update(more="hidden"), "other parts"), ("a graph", lambda held: held.update(graph={}), "other parts"),
                    ("no list", lambda held: held.update(log=[1]), "is malformed"), ("no actions", lambda held: held.update(actions=[]), "other artifacts"),
                    ("a field of an entry", first(lambda row: row.update(platform="hidden")), "strange fields"), ("no field", first(lambda row: row.pop("caches")), "strange fields"),
                    ("a field of an action", lambda held: held["actions"][whole].update(actionKey="hidden"), "strange action"),
                    ("a command of an unused action", lambda held: held["actions"][bare].update(arguments=["hidden"]), "strange action"),
                    ("a whole unused action", lambda held: held["actions"][bare].update(arguments=["hidden"], environment=secret, inputs=[]), "command that no record compares"),
                    ("a variable of a step", lambda held: held["actions"][whole].update(environment=secret), "ran in another environment|not the graph's"),
                    ("a field of a variable", first(lambda row: row["environment"][0].update(more="hidden")), "strange words"), ("a number", first(lambda row: row["arguments"].append(7)), "strange words"),
                    ("a field of a file", first(lambda row: row["inputs"][read].update(note="hidden")), "strange files"), ("a runner", first(lambda row: row.update(runner="hidden=1")), "strange runner"),
                    ("a cache", first(lambda row: row["caches"].append("hidden")), "strange paths"), ("a path", first(lambda row: row["inputs"].update({"../hidden": row["inputs"][read]})), "strange paths"),
                    ("an artifact", lambda held: held["artifacts"].update(hidden=[99999, False]), "other artifacts"), ("a third word", lambda held: held["artifacts"][read].append("hidden"), "strange artifact"),
                    ("an id twice", lambda held: held["artifacts"].update({read: next(value for path, value in held["artifacts"].items() if path != read)}), "strange artifact"),
                    ("a word for true", lambda held: held["artifacts"][read].__setitem__(1, 0), "strange artifact"),
                    ("an output twice", lambda held: held["actions"].append(held["actions"][bare]), "make one file"),
                    # Each word of an action and of an entry has its form, also where no command or environment is compared.
                    *((f"an action's {field} as {value!r}", lambda held, field=field, value=value: (held["actions"][bare].update({field: value}), held["actions"].sort(key=lambda row: tuple(map(str, build.order(row))))), "strange action|is malformed")
                      for field, value in (("owner", "words of somebody"), ("owner", 7), ("mnemonic", "words of somebody"), ("mnemonic", 7), ("mnemonic", ""))),
                    ("outputs in another order", lambda held: next(row for row in held["actions"] if len(row["outputs"]) > 1)["outputs"].reverse(), "strange action"),
                    ("an input of an action twice", lambda held: held["actions"][whole]["inputs"].insert(0, held["actions"][whole]["inputs"][0]), "strange action"),
                    ("inputs that are no list", lambda held: held["actions"][whole].update(inputs=dict.fromkeys(held["actions"][whole]["inputs"], "hidden")), "strange action"),
                    ("a number in a command", lambda held: held["actions"][whole]["arguments"].append(7), "strange action"),
                    *((f"a variable of an action with {field} 7", lambda held, field=field: held["actions"][whole]["environment"].append(dict(dict(name="A", value="b"), **{field: 7})), "strange action") for field in ("name", "value")),
                    *((f"a variable with {field} 7", first(lambda row, field=field: row["environment"].append(dict(dict(name="A", value="b"), **{field: 7}))), "strange words") for field in ("name", "value")),
                    ("a long path", first(lambda row: row["inputs"].update({"a" * 301: row["inputs"][read]})), "strange paths"),
                    *((f"a true {what} {field}", lambda held, pick=pick, field=field: pick(held).update({field: True}), "strange|is malformed") for what, pick in (("entry's", lambda held: held["log"][0]), ("action's", lambda held: held["actions"][bare])) for field in ("owner", "outputs")),
                    *((f"a file that {who} did not read", lambda held, at=at: held["log"][at]["inputs"].pop(next(iter(held["log"][at]["inputs"]))), "did not read exactly") for who, at in (("Fang", served), ("the compiler", made))),
                    *((f"a file that {who} did not make", lambda held, at=at: held["log"][at]["outputs"].pop(next(iter(held["log"][at]["outputs"]))), "makes other files") for who, at in (("Fang", served), ("the compiler", made))),
                    *((f"another file of {who}", lambda held, at=at: held["log"][at]["outputs"].update(hidden=next(iter(held["log"][at]["outputs"].values()))), "makes other files") for who, at in (("Fang", served), ("the compiler", made))),
                    ("a cache less", lambda held: next(row for row in held["log"] if row["caches"])["caches"].clear(), "makes other files"),
                    ("another cache", lambda held: next(row for row in held["log"] if row["caches"]).update(caches=["hidden.cache"]), "makes other files"),
                    ("an unread output", lambda held: (held["actions"].append(dict(owner="@@evil//:evil", mnemonic="Genrule", outputs=["hidden"])), held["actions"].sort(key=build.order), held["artifacts"].update(hidden=[99999, False])), "makes a file that nobody reads")):
                with self.subTest(name), self.assertRaisesRegex(build.Refused, reason):
                    check(*packed(change))
            with self.assertRaisesRegex(build.Refused, "gives another record"):
                check(lzma.compress(witness.encode()), dict(found, witness_sha256="0" * 64))
            # The same content in another spelling, and a name that stands there twice.
            for text in (witness + " ", json.dumps(held), witness.replace('{"actions":', '{"actions":"hidden","actions":', 1), witness.replace('"bytes":', '"bytes":Infinity,"bytes":', 1)):
                with self.subTest(text[:30]), self.assertRaisesRegex(build.Refused, "not written as"):
                    check(*sealed(text))
            for text in ("[" * 200_000, "no JSON"):
                with self.subTest(text[:10]), self.assertRaisesRegex(build.Refused, "is malformed"):
                    check(*sealed(text))
            for content in (b"", b"no archive", lzma.compress(witness.encode())[:-20], lzma.compress(b"\xff"), lzma.compress(witness.encode()) + b"hidden", lzma.compress(witness.encode()) + lzma.compress(b"hidden")):
                with self.subTest(content[:10]), self.assertRaisesRegex(build.Refused, "cannot be read"):
                    check(content)
            path.unlink()
            with self.assertRaisesRegex(build.Refused, "cannot be read"):
                build.check_witness(found, Path(folder))
            with self.assertRaisesRegex(build.Refused, "gives another record"):
                check(lzma.compress(witness.encode()), dict(found, library_actions_from_a_cache=0, actions=[]))

    def test_a_file_may_not_be_made_in_another_folder(self):
        """Not even when the log and the graph agree about it, and no other action reads the file."""
        unread = {path for key, names in ACTIONS.items() for path in (build.folder_of(key[0]) + name for name in names)} - {path for key in ACTIONS for path in build.reads_of(key, [SOURCES + name for name in COMMIT])}
        self.assertTrue(unread)
        for old in sorted(unread - {"bin/stream/stream_server"}):
            def elsewhere(made):
                new = old.replace("bin/", "bin/evil/", 1)
                key = next(key for key, names in ACTIONS.items() if old in {build.folder_of(key[0]) + name for name in names})
                number, action, entry = made.artifact(new), made.action(key), made.entry(key)
                action["outputIds"] = [number if found == made.ids[old] else found for found in action["outputIds"]]
                entry["listedOutputs"] = [full(new) if path == full(old) else path for path in entry["listedOutputs"]]
                for item in entry["actualOutputs"]:
                    item["path"] = full(new) if item["path"] == full(old) else item["path"]
            with self.subTest(path=old):
                self.refuse("other files than|makes other files|other actions of Fang or of the server", elsewhere)

    def test_the_hash_of_a_folder_is_that_of_its_sorted_list(self):
        images = {path: build.image(file(path, path)) for path in ("b", "a")}
        text = "".join(f"{hashlib.sha256(path.encode()).hexdigest()}  {path}\n" for path in ("a", "b"))
        self.assertEqual(build.tree_of(images), dict(files=2, bytes=2, sha256=hashlib.sha256(text.encode()).hexdigest()))

    def test_the_chain_ends_in_the_installed_file(self):
        def read_other(key, path):
            return lambda made: next(item for item in made.entry(key)["inputs"] if item["path"] == full(path)).update(digest=digest("other"))
        for change, installed, reason in (
                (lambda made: None, "other", "not the one that its verdict proved"), (lambda made: made.made("bin/stream/stream_server", "other"), "server", "not the one"),
                (lambda made: made.made("bin/stream/stream_server", "other"), "other", "not the one"),
                (lambda made: made.made("bin/stream/stream_server.verdict", "other"), None, "read another stream_server.verdict"),
                (lambda made: made.made("bin/external/fang+/fang.typing", "other"), None, "read another fang.typing"),
                (read_other(THEOREM, COMPILER), None, "read another rattle"), (read_other(VERDICT, LIBRARIES + "bazel/linux_logic.hashes"), None, "another linux_logic.hashes than"),
                (read_other(VERDICT, LIBRARIES + "library/std/std.theorem"), None, None),
                (read_other(TYPING, LIBRARIES + "bazel/logic.hashes"), None, "read another logic.hashes"), (read_other(SERVED, FIXTURE), None, "read another stream_server.rt"),
                (lambda made: made.entry(TYPING)["inputs"][1].update(digest=digest("other")), None, "read another")):
            if reason:
                self.refuse(reason, change, installed=installed)
            else:
                record("base-1", change=change)  # Only the verdict reads it. The four builds are compared with each other.
        for name, text in (("server", "elsewhere"), ("theorem", "x")):
            def outside(made):
                made.graph["pathFragments"][2 * made.ids["bin/stream/stream_server"] - 2]["label"] = text
            self.refuse("other actions|Bazel's folder", outside)
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "real").write_text("server")
            (Path(folder) / "link").symlink_to("real")
            made = Build("base-1")
            for name in ("link", "missing", "."):
                with self.subTest(name=name), self.assertRaisesRegex(ValueError, "plain file"):
                    build.evidence(made.log(), made.graph, made.check_out(folder), Path(folder) / name, "base-1", "1" * 40, "4" * 40, RATTLE, RUN)

    def test_a_file_counts_only_with_its_sha256(self):
        good = file("a/b", "text")
        self.assertEqual(build.image(good), dict(bytes=4, sha256=hashlib.sha256(b"text").hexdigest()))
        self.assertEqual(build.image(dict(path="a/b")), dict(bytes=0, sha256=hashlib.sha256(b"").hexdigest()))
        for change in (dict(hash="x"), dict(hash=""), dict(hashFunctionName="BLAKE3")):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "has no SHA-256"):
                build.image(dict(good, digest=good["digest"] | change))

    def test_the_command_keeps_a_record_once_and_none_of_a_refused_build(self):
        with tempfile.TemporaryDirectory() as name:
            folder, made = Path(name), Build("head-1")
            (folder / "log").write_text(made.log())
            (folder / "graph").write_text(json.dumps(made.graph))
            command = ["--log", str(folder / "log"), "--graph", str(folder / "graph"), "--fang", str(made.check_out(name)), "--server", str(folder / "server"), "--arm", "head-1",
                       "--revision", "2" * 40, "--tree", "4" * 40, "--rattle-commit", RATTLE, "--run-id", "123", "--run-attempt", "1", "--output", name]
            for content, code in (("other", 1), ("server", 0), ("server", 1)):
                (folder / "server").write_text(content)
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as errors:
                    self.assertEqual(build.main(command), code)
                self.assertEqual("is refused" in errors.getvalue(), bool(code))
                self.assertEqual((folder / "build-head-1.json").exists(), content == "server")
            self.assertEqual(json.loads((folder / "build-head-1.json").read_text()), record("head-1"))
            # The job's log is public, so an error does not quote what it stumbled over.
            made.entry(THEOREM)["inputs"][0]["digest"]["sizeBytes"] = "hidden"
            (folder / "log").write_text(made.log())
            with contextlib.redirect_stderr(io.StringIO()) as errors:
                self.assertEqual(build.main(command), 1)
            self.assertRegex(errors.getvalue(), r"is refused: ValueError in line \d+ of stream_build\.py")
            self.assertNotIn("hidden", errors.getvalue())


def producer_damage(number):
    """One field of a step behind the build changed in a record, and why that is refused."""
    def row(change):
        return lambda record: change(record["producers"][number])
    path = PRODUCERS[number]["reads"][-1]
    return ((row(lambda found: found.update(more=1)), "in its place"), (row(lambda found: found.pop("cached")), "in its place"), (row(lambda found: found.update(owner="@@evil//:evil")), "in its place"),
            (row(lambda found: found.update(runner="")), "does not say how"), (row(lambda found: found.update(cached=1)), "does not say how"), (row(lambda found: found.update(cached=not found["cached"])), "does not say how"), (row(lambda found: found["arguments"].append("x")), "another command"),
            (row(lambda found: found["arguments"].__setitem__(2, None)), "another command"), (row(lambda found: found["arguments"].__setitem__(-1, "x")), "another command"),
            (row(lambda found: found.update(environment=[dict(name="A", value="b")])), "another environment"), (row(lambda found: found.update(logic=[1, 1])), "another part of the logic"),
            (row(lambda found: found["inputs"].pop(path)), "with other inputs"), (row(lambda found: found["inputs"].update(x=dict(found["inputs"][path]))), "with other inputs"),
            (row(lambda found: found["inputs"][path].update(sha256="x")), "with other inputs"), (row(lambda found: found["inputs"][path].update(id=None)), "the one made before|with another"),
            (row(lambda found: found["inputs"][path].update(maker="@@evil//:evil Genrule")), "the one made before|with another"), (row(lambda found: found["inputs"][path].update(files=9)), "the one made before|with another"),
            (row(lambda found: found["output"].update(path="bin/x")), "does not name what"), (row(lambda found: found["output"].update(bytes=0)), "does not name what"),
            (row(lambda found: found["output"].update(id=None)), "does not name what"), (row(lambda found: found["output"].update(sha256="x")), "does not name what"), (row(lambda found: found.update(runner=7)), "does not say how"),
                (lambda record: record["producers"].__setitem__(number, list(record["producers"][number])), "in its place"), *((row(lambda found, files=files: found["output"].update(files=files)), "does not name what") for files in (0, None, "x")), (row(lambda found: found["output"].update(tree=not found["output"]["tree"])), "does not name what"),
                *((row(lambda found, path=path: found["inputs"][path].update(tree=not found["inputs"][path]["tree"])), "with another|than the one made before") for path in PRODUCERS[number]["reads"]), (row(lambda found: found["output"].update(sha256="5" * 64)), "the one made before|was built with another"))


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
        # The head may differ from the base in everything but the compiler with its library and logic, and the server's source.
        for arm in ("head-1", "head-2"):
            self.records[arm] = record(arm, server="faster", library="new", commit=COMMIT | {"src/lib.rt": "new", "specs/New.antt": "new"})
        build.check_records(self.records, metadata(self.records))

    def test_a_copied_missing_or_foreign_build_is_refused(self):
        def renamed(source, target):
            def change(records, kept):
                records[target] = dict(copy.deepcopy(records[source]), arm=target, revision=records[target]["revision"])
            return change

        def later(records, kept):
            records["head-1"].update(started="2026-12-25T09:00:00Z", last_started="2026-12-25T09:00:01Z")

        def other(arm, path):
            return lambda records, kept: records[arm]["files"][path].update(sha256="5" * 64)

        def alike(arm, *paths, **new):
            """A file has another hash, or another size, wherever the record of a build has it."""
            def change(records, kept):
                for path in paths:
                    found = [records[arm]["files"].get(path, {})] + [row["inputs"].get(path, {}) for row in records[arm]["producers"]] + [
                        row["output"] for row in records[arm]["producers"] if row["output"]["path"] == path]
                    for item in filter(None, found):
                        item.update(new or dict(sha256="5" * 64))
            return change
        for change, reason in (
                (lambda records, kept: records.pop("head-2"), "four builds"), (lambda records, kept: records.update(other=records["base-1"]), "four builds"),
                (lambda records, kept: records.update({"base-2": records["base-1"]}), "missing or malformed"), (renamed("base-1", "base-2"), "copy of another"),
                (renamed("base-1", "head-1"), "copy of another"), (later, "one after another"),
                (lambda records, kept: records["head-1"].update(revision="1" * 40), "another commit"),
                (lambda records, kept: records["head-1"].update(run=dict(id="122", attempt="1")), "another run"), (lambda records, kept: records["base-1"].update(run=None), "another run"),
                (lambda records, kept: records["head-1"].update(rattle_commit="5" * 40), "another commit"),
                (lambda records, kept: records["base-2"].update(tree="5" * 40), "other sources"),
                *((other("base-2", SOURCES + name), "other sources") for name in COMMIT), (other("base-2", FIXTURE), "another library, checked logic or server's source"),
                (lambda records, kept: swap("--antt", 0, 1)(records["base-2"]["actions"][3]["arguments"]), "other commands"),
                (alike("head-2", COMPILER, build.BUILT), "another compiler than the pinned one"), (alike("head-1", LIBRARIES + "bazel/linux_logic.hashes"), "another library, checked logic"),
                (alike("head-1", TREES[1]), "another library, checked logic"), (other("head-1", TREES[1]), "another checked_linux_logic than"), (other("head-2", COMPILER), "another rattle than"),
                (lambda records, kept: records["head-1"]["files"][TREES[0]].update(files=3), "another checked_logic than"),
                # The two lists that no step of Fang reads.
                (alike("head-1", LIBRARIES + "bazel/compiler_logic.hashes", bytes=5), "made in another way"), (alike("head-1", LIBRARIES + "bazel/compiler_logic.hashes"), "made in another way"), (alike("base-2", LIBRARIES + "bazel/stated_logic.hashes"), "made in another way"),
                (lambda records, kept: [row["arguments"].__setitem__(row["arguments"].index("--threads") + 1, "8") for row in records["head-1"]["producers"] if "--threads" in row["arguments"]], "another command of RattleLogic"),
                (other("base-2", LIBRARIES + "library/std/std.theorem"), "another library, checked logic"), (lambda records, kept: records["head-2"]["logic"][7].update(sha256="5" * 64), "does not list the sources of its logic"),
                (lambda records, kept: kept["binaries"].update({"head-2": dict(bytes=6, sha256="5" * 64)}), "not the server that its build made")):
            with self.subTest(reason=reason):
                self.refuse(change, reason)

    def test_a_damaged_record_is_refused(self):
        def actions(number, **values):
            return lambda records, kept: records["base-1"]["actions"][number].update(values)

        def top(**values):
            return lambda records, kept: records["base-1"].update(values)

        def files(path, **values):
            return lambda records, kept: records["base-1"]["files"][path].update(values)

        def edit(number, change):
            return lambda records, kept: change(records["base-1"]["actions"][number]["arguments"])

        def base(change):
            return lambda records, kept: change(records["base-1"])
        theorem, proof, verdict = "bin/external/fang+/fang.theorem", SOURCES + "proofs/Lib.antt", "bin/stream/stream_server.verdict"
        for change, reason in (
                (top(extra=1), "malformed"), (top(revision="main"), "commits"), (top(tree=None), "commits"), (top(log_sha256="x"), "hash of its log"), (top(started="yesterday"), "when it ran"),
                (top(server=dict(bytes=0, sha256="5" * 64)), "name its server"), (top(server=dict(bytes=True, sha256="5" * 64)), "name its server"),
                (top(server=dict(bytes=6, sha256="5" * 64)), "not the one that its verdict proved"), (files(verdict, sha256="5" * 64), "not the one that its verdict proved"),
                (files("bin/stream/stream_server", bytes=7), "not the one that its verdict proved"),
                (base(lambda record: record["actions"].pop()), "every action"), (base(lambda record: record["actions"].append(record["actions"][0])), "every action"),
                (actions(3, runner="disk cache hit"), "does not show"), *((actions(3, runner=runner), "does not show") for runner in (None, "", True, 1, ["sandbox"])), (actions(3, extra=1), "malformed action"),
                (actions(3, outputs=[]), "does not name what"), (base(lambda record: record["actions"][3].update(outputs=record["actions"][4]["outputs"])), "does not name what"),
                (actions(3, arguments=None), "not a list of words"), (actions(3, arguments=[COMPILER, "theorem", None]), "not a list of words"), (actions(3, arguments=[]), "not that of the compiler"),
                (actions(3, logic=42), "another part of the logic"), (actions(3, logic=41.0), "another part of the logic"), (actions(9, logic=41), "another part of the logic"), (actions(0, logic=41), "another part of the logic"),
                (edit(9, add("--axiom", "x")), "must not have"), (edit(9, add("--no-fallback")), "2 times"), (edit(9, drop("--no-fallback", 0)), "0 times"), (edit(3, add("--only", "x")), "must not have"),
                (edit(9, add("--logic", "=".join(LOGIC[0]))), "must not have"), (edit(2, drop("--antt")), "--antt 0 times"), (edit(10, word(4, "bin/stream/other")), "copy of its verdict"),
                (base(lambda record: record["actions"][3]["inputs"].pop()), "with other inputs"), (base(lambda record: record["actions"][3]["inputs"].append(record["actions"][3]["inputs"][0])), "with other inputs"),
                (base(lambda record: record["actions"][3]["inputs"].append(99999)), "with other inputs: .*that the rules do not have"),
                (base(lambda record: record["actions"][6]["inputs"].append(record["files"][proof]["id"])), "with other inputs"),
                (top(files=None), "malformed file"), (files(theorem, more=1), "malformed file"), (files(theorem, sha256="x"), "malformed file"), (files(theorem, bytes=-1), "malformed file"),
                (files(theorem, maker=None), "from None"), (files(theorem, maker=f"{FANG} RattleTyping"), "from @@fang"), (files(proof, maker="@@evil//:evil Genrule"), "from an action that the rules do not have"),
                (files(theorem, tree=True), "as a directory with 1 files"), (files(theorem, tree=None), "as a file with 1 files"), (files(TREES[0], tree=False), "as a file with 2 files"), (files(theorem, files=2), "with 2 files"), (files(theorem, files=True), "with True files"), (files(TREES[0], files=0), "with 0 files"),
                (files(theorem, id=None), "does not name the artifact"), (files(theorem, id=True), "does not name the artifact"),
                (base(lambda record: record["files"][theorem].update(id=record["files"][proof]["id"])), "one artifact for two files"),
                (base(lambda record: record["files"].pop(proof)), "0 times|. times and not|other inputs"), (base(lambda record: record["files"].pop(theorem)), "does not name what"),
                *((base(lambda record, path=path: record["files"].update({path: dict(record["files"][proof], id=99999)})), "may read or make|not its to read") for path in (
                    "/etc/passwd", "external/fang+/specs/../x.antt", "external/fang+/src//x.rt", "external/fang+/specs/x.rt", "stream/x.rt", "external/evil/x.antt")),
                (base(lambda record: record["files"].update({SOURCES + "src/x.rt": dict(record["files"][proof], id=99999)})), "with other inputs"),
                (base(lambda record: record["files"].update({LIBRARIES + "library/os/os.rti": dict(record["files"][LIBRARIES + "library/std/std.rti"], id=99999, maker="@@rattle+//library/os:os RattleInterface")})),
                 "may read or make|not its to read"),
                (files(COMPILER, bytes=0), "another rattle than"), (base(lambda record: record["logic"].pop()), "does not hold the logic"), (base(lambda record: record["logic"].reverse()), "does not hold the logic"),
                (base(lambda record: record["logic"][5].update(folder="external/evil")), "does not hold the logic"), (base(lambda record: record["logic"][5].update(files=0)), "does not hold the logic"),
                (base(lambda record: record["logic"][5].update(files=True)), "does not hold the logic"),
                (base(lambda record: record["logic"][5]["sources"].pop("A.antt")), "does not list the sources"), (base(lambda record: record["logic"][5]["sources"].update(x=None)), "does not list the sources"),
                (base(lambda record: record["logic"][5].update(sources=[])), "does not list the sources"), (top(producers=None), "does not say how its compiler"), (base(lambda record: record["producers"].pop()), "does not say how its compiler"),
                (base(lambda record: record["producers"].reverse()), "in its place"), *((base(change), reason) for number in range(7) for change, reason in producer_damage(number)),
                # A source that takes another artifact's number, and lists that no step of Fang reads with more than one file.
                *((base(lambda record, path=path: [row["inputs"][path].update(id=record["files"][theorem]["id"]) for row in record["producers"] if path in row["inputs"]]), "one artifact for two files")
                  for path in (build.SETUP, build.BUILT, build.HASHER)),
                (base(lambda record: (record["producers"][1]["output"].update(files=2), record["producers"][2]["inputs"][PRODUCERS[1]["output"]].update(files=2))), "does not name what"),
                # A byte more in one source of the logic and one less in another: their sum stays the same.
                (base(lambda record: (record["logic"][5]["sources"]["A.antt"].update(bytes=6), record["logic"][5]["sources"]["B/C.antt"].update(bytes=4))), "other sources of the logic"), (base(lambda record: record["logic"][5].update(sha256=None)), "does not hold the logic")):
            with self.subTest(reason=reason):
                self.refuse(change, reason)


if __name__ == "__main__":
    unittest.main()
