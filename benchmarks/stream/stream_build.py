#!/usr/bin/env python3
"""Keep the evidence that one build of the stream server ran by itself: from Bazel's execution log, its action graph, the
checked-out commit and the installed file. The record holds the commands of Fang and of the server and every file that they
read or made, with its artifact, maker and hash. Its paths are those of the build and none is that of the machine. The
whole graph and the log's entries for these actions stay beside it as its witness, so a replay makes the record again."""

import argparse
import hashlib
import json
import lzma
from pathlib import Path
import re
import sys

ARMS = ("base-1", "head-1", "base-2", "head-2")
FANG, SERVER = "@@fang+//:fang", "//stream:stream_server"
# Every action that the build must run for Fang and for the server, with what it makes. The name of the first file and the
# compiler's command decide what it is.
ACTIONS = {
    (FANG, "RattleInterface"): ("fang.rti", "fang.rtc"),
    (FANG, "RattleBodies"): ("fang.rtb", "fang.rtg"),
    (FANG, "RattleContracts"): ("fang.contracts", "fang.contracts.below", "fang.contracts.cache", "fang.contracts.layouts", "fang.contracts.records"),
    (FANG, "RattleTheorem"): ("fang.theorem", "fang.theorem.cache"),
    (FANG + ".tests", "RattleTheorem"): ("fang.tests.theorem", "fang.tests.theorem.cache"),
    (FANG, "RattleTyping"): ("fang.typing", "fang.typing.cache"),
    (SERVER, "RattleBodies"): ("stream_server.rtb", "stream_server.rtg"),
    (SERVER, "RattleTheorem"): ("stream_server.theorem", "stream_server.theorem.cache"),
    (SERVER + ".tests", "RattleTheorem"): ("stream_server.tests.theorem", "stream_server.tests.theorem.cache"),
    (SERVER, "RattleVerdict"): ("stream_server.verdict", "stream_server.verdict.cache"),
    (SERVER, "RattlePublish"): ("stream_server",),
}
# The logic of the pinned compiler, in the order of every command: the names and their folders. The verdict reads all of it,
# and the steps before it all but the last.
LOGIC = tuple((name, "external/rattle+" + folder) for name, folder in (
    ("std", "/antt/lib/src"), ("native", "/antt/lib/native/src"), ("collections", "/antt/port/collections/src"), ("seplogic", "/antt/port/seplogic/src"),
    ("RattleIntegers", "/logic/semantics/integers/src"), ("RattleTrees", "/logic/semantics/trees/src"), ("RattleIeee", "/logic/semantics/ieee/src"),
    ("RattleLanguage", "/logic/semantics/language/src"), ("RattleTypeCheck", "/logic/guarantees/typecheck/src"),
    ("RattleMemory", "/logic/semantics/memory/src"), ("RattleDenotation", "/logic/semantics/denotation/src"),
    ("RattleMachine", "/logic/semantics/machine/src"), ("RattleGuarantees", "/logic/guarantees/src"), ("RattleLinuxInputs", "/logic/linux/inputs/src"),
    ("RattleAssembly", "/logic/assembly/src"), ("RattleRoutines", "/logic/routines/src"),
    ("RattleCallTable", "+call_table+call_table/src"), ("RattleLinux", "/logic/linux/calls/src"),
    ("RattleAssertions", "/logic/assertions/src"), ("RattleTriples", "/logic/triples/src"), ("RattleOwnership", "/logic/ownership/src"),
    ("RattleSpecs", "/logic/specs/src"), ("RattleLinuxSignatures", "/logic/linux/signatures/src"), ("RattleDescriptions", "/logic/descriptions/src"),
    ("RattleGenerated", "/logic/generated/src"), ("RattleSep", "/logic/sep/src"), ("RattleTypes", "/logic/types/src"),
    ("RattleContracts", "/logic/contracts/src"), ("RattleStatements", "/logic/statements/src"), ("RattleCoroutines", "/logic/coroutines/src"),
    ("RattleTyping", "/logic/typing/src"), ("RattleFutures", "/logic/futures/src"), ("RattleGlue", "/logic/glue/src"), ("reals", "/antt/lib/reals/src"),
    ("RattleFloats", "/logic/floats/src"), ("RattleForeign", "/logic/foreign/src"), ("RattleSwapping", "/logic/swapping/src"),
    ("text", "/antt/lib/native-text/src"), ("RattleChecker", "/logic/checker/src"), ("RattleLinuxDescriptors", "/logic/linux/descriptors/src"),
    ("RattleReordering", "/logic/reordering/src"), ("RattleLinuxHost", "/logic/linux/host/src"),
))
# How many sources these folders have, with the SHA-256 over the folders and over every source with its size: `logic_images`. The
# compiler is a file of its own build, so its hash is pinned here too. Another compiler needs new values in all three.
LOGIC_IMAGES = (1759, "0bbe1f9e537930b499621864a0ba557136df2e691b5976a519ded5bbe664d86e", "5ece5928df0a0ce15feb30f6c41fc9242866a43dd6710b1e95c27a4c115a46e1")
COMPILED = "f33002fbf311d44a0c1d4df229dbcbed5bdb06e401a992fb12f615fdc35747e0"
LIBRARY = ("core", "os", "access", "global", "alloc", "heap", "std")
ALONE = ("-O3", "--no-fallback", "--tests")
# The rules ask for so many threads whatever the machine has: one for the steps that only read code, and twelve where proofs are checked.
THREADS = {"RattleBodies": "1", "RattleInterface": "1", "RattleContracts": "12", "RattleTheorem": "12", "RattleTyping": "12", "RattleVerdict": "12", "RattleLogic": "12"}
ENVIRONMENT = [dict(name="GLIBC_TUNABLES", value="glibc.malloc.top_pad=67108864:glibc.malloc.hugetlb=1:glibc.malloc.tcache_count=1000")]
# In a record `bin/` stands for the folder of Bazel's outputs.
RATTLE, FOLDERS = "bin/external/rattle+/", {FANG: "bin/external/fang+/", SERVER: "bin/stream/"}
COMPILER, FIXTURE, SOURCES = RATTLE + "rattle", "stream/stream_server.rt", "external/fang+/"
PUBLISH = 'cp "$1" "$2"'
HASH, COMMIT = re.compile(r"[0-9a-f]{64}"), re.compile(r"[0-9a-f]{40}")
# The directories among the files. Their hash is that of the list of what is in them.
TREES = (RATTLE + "bazel/checked_logic", RATTLE + "bazel/checked_linux_logic")


def folder_of(owner):
    return FOLDERS[owner.removesuffix(".tests")]


# The one action that makes each file that these actions may read, by the file's path. A source has none.
MAKERS = {folder_of(owner) + name: f"{owner} {mnemonic}" for (owner, mnemonic), outputs in ACTIONS.items() for name in outputs if not name.endswith(".cache")}
MAKERS |= {f"{RATTLE}library/{name}/{name}.{ending}": f"@@rattle+//library/{name}:{name} Rattle{step}" for name in LIBRARY for ending, step in {
    "rti": "Interface", "rtc": "Interface", "rtb": "Bodies", "contracts": "Contracts", "contracts.below": "Contracts", "contracts.layouts": "Contracts",
    "theorem": "Theorem"}.items() if step != "Interface" or name in ("core", "std")}
MAKERS |= {COMPILER: "@@rattle+//:bootstrapped Genrule", RATTLE + "bazel/logic.hashes": "@@rattle+//bazel:logic Action",
           RATTLE + "bazel/linux_logic.hashes": "@@rattle+//bazel:linux_logic Action", **{path: f"@@rattle+//bazel:{Path(path).name} RattleLogic" for path in TREES}}

# What stands behind these: the compiler is a copy of the one that its own build made, four steps hash the logic, each the one before
# with so many more of the folders behind it, and two check it. Both scripts among their inputs are pinned by their contents.
HASHES = (("compiler_logic", 16), ("stated_logic", 21), ("logic", 4), ("linux_logic", 1))
SETUP, HASHER, BUILT = "external/bazel_tools/tools/genrule/genrule-setup.sh", "external/rattle+/bazel/hash_library.sh", "external/rattle+/build/rattle"
SCRIPTS = {SETUP: "2138ccc4608e0a41291680587baced12bb80379b6924c3c4c2d9ef272f99139f", HASHER: "83f38f16f496d135fde6b4e1bdedbbac22f57911d9fbf4d5a7f679937a2c77d5"}
PATH = [dict(name="PATH", value="/bin:/usr/bin:/usr/local/bin")]


def producers(sources):
    """The seven actions that make the compiler, the hashes of the logic and the checked logic, in their order, with the logic's
    sources by name. In their commands `{bin}` stands for Bazel's folder of outputs."""
    rules = RATTLE + "bazel/"

    def full(path):
        return "{bin}/" + path.removeprefix("bin/")
    found = [dict(owner="@@rattle+//:bootstrapped", mnemonic="Genrule", arguments=["/bin/bash", "-c", f"source {SETUP}; cp {BUILT} {full(COMPILER)}"],
                  environment=PATH, reads=[SETUP, BUILT], logic=[0, 0], output=COMPILER)]
    first, before = 0, None
    for name, count in HASHES:
        output = f"{rules}{name}.hashes"
        lines = ["set -e", f"exec > {full(output)}", *([f"cat {full(before)}"] if before else [])]
        lines += [f"bash {HASHER} {library} '{folder}' {' '.join(sources[library])}" for library, folder in LOGIC[first:first + count]]
        found.append(dict(owner=f"@@rattle+//bazel:{name}", mnemonic="Action", arguments=["/bin/bash", "-c", "\n".join(lines)], environment=[],
                          reads=[HASHER, *([before] if before else [])], logic=[first, first + count], output=output))
        first, before = first + count, output
    for output, hashes, count in zip(TREES, ("logic", "linux_logic"), (len(LOGIC) - 1, len(LOGIC))):
        # The second starts from a copy of what the first one checked.
        copied = "" if output == TREES[0] else f"cp -RL {full(TREES[0])}/. {full(output)}\nchmod -R u+w {full(output)}\n"
        found.append(dict(owner=f"@@rattle+//bazel:{name_of(output)}", mnemonic="RattleLogic", environment=ENVIRONMENT, arguments=[
            "/bin/bash", "-c", f'set -e\n{copied}exec {full(COMPILER)} "$@"', "", "logic", "--crate-name", name_of(output), "--output", full(output), "--threads", THREADS["RattleLogic"],
            "--logic-hashes", full(f"{rules}{hashes}.hashes"), *(word for library, folder in LOGIC[:count] for word in ("--logic", f"{library}={folder}"))],
            reads=[COMPILER, f"{rules}{hashes}.hashes", *([TREES[0]] if copied else [])], logic=[0, count], output=output))
    return found


def inventory():
    """Every action that the pinned rules give Fang, the server and the tests of both, with its outputs. Those that are not in
    ACTIONS stand in the graph and do not run."""
    found = []
    for owner, stem in ((FANG, "fang"), (SERVER, "stream_server")):
        for tests in ("", ".tests"):
            steps = [("Bodies", "rtb", "rtg"), ("Interface", "rti", "rtc"), ("Mir", "rtm"), ("TestList", "test-list"),
                     *(("Object", ending) for ending in ("rto", "rts", "crates.rts", "program.rts")),
                     ("Contracts", "contracts", "contracts.below", "contracts.cache", "contracts.layouts", "contracts.records"), ("Theorem", "theorem", "theorem.cache")]
            if tests:
                steps.append(("Theorem", "linked-theorem", "linked-theorem.cache"))
            else:
                steps += [("Typing", "typing", "typing.cache")] if owner == FANG else [("Verdict", "verdict", "verdict.cache")]
            found += [(owner + tests, "Rattle" + step, tuple(sorted(f"{stem}{tests}.{ending}" for ending in endings))) for step, *endings in steps]
    return sorted([*found, (SERVER, "RattlePublish", ("stream_server",))])


class Refused(ValueError):
    pass


def need(holds, what):
    if not holds:
        raise Refused(what)


def name_of(path):
    return path.rpartition("/")[2]


def spawns(text):
    """The entries of an execution log in JSON, which stand one after another."""
    decoder, position, found = json.JSONDecoder(), 0, []
    while position < len(text):
        entry, position = decoder.raw_decode(text, position)
        found.append(entry)
        while position < len(text) and text[position].isspace():
            position += 1
    return found


def image(file):
    """Size and SHA-256 of a file in the log. Bazel may leave out what is zero, but never the hash of a file with bytes."""
    digest = file.get("digest") or {}
    size, value = int(digest.get("sizeBytes") or 0), digest.get("hash") or ""
    if not size and not value:
        value = hashlib.sha256(b"").hexdigest()
    need(HASH.fullmatch(value) and digest.get("hashFunctionName", "SHA-256") == "SHA-256", f"{name_of(file['path'])} has no SHA-256 in the log")
    return dict(bytes=size, sha256=value)


def values_of(arguments):
    """The values of each flag, in order. What stands alone, the file that a command works on, is listed under `files`."""
    found, rest = {}, iter(arguments)
    for argument in rest:
        if not argument.startswith("-"):
            found.setdefault("files", []).append(argument)
        else:
            found.setdefault(argument, []).append("" if argument in ALONE else next(rest, None))
    return found


def is_member(path):
    """Whether a proof gives implementations their members. The rules let the contracts read it with the specifications."""
    return path == SOURCES + "proofs/Impls.antt" or path.startswith(SOURCES + "proofs/Impls/")


def antt_of(files, role):
    """The specifications or the proofs among the files, each with the name that the pinned rules give it in a command."""
    found = {}
    for path in files:
        name = path.removeprefix(SOURCES)
        if name.startswith("proofs/") and role == "proofs":
            found[path] = name.removeprefix("proofs/")
        elif role == "specs" and is_member(path):
            found[path] = "../" + name
        elif role == "specs" and name.startswith("specs/"):
            found[path] = name.removeprefix("specs/")
        elif role == "specs" and name.startswith("lemmas/"):
            found[path] = "Lemmas/" + name.removeprefix("lemmas/")
    return found


ROLES = {(FANG, "RattleContracts"): {"--antt": "specs"}, (FANG, "RattleTheorem"): {"--antt": "proofs"},
         (FANG + ".tests", "RattleTheorem"): {"--antt": "proofs", "--spec": "specs"}}


def command_of(key, files=()):
    """The flags of an action with their values, without the logic. The specifications and proofs
    are all those among the files. So a flag with which a step proves less, tries again with a weaker build or assumes
    something cannot slip in, whatever its name is, and neither can another file."""
    (owner, mnemonic), outputs, folder = key, ACTIONS[key], folder_of(key[0])
    command, served = mnemonic.removeprefix("Rattle").lower(), owner.startswith(SERVER)
    crate, source = ("stream_server", FIXTURE) if served else ("fang", SOURCES + "src/lib.rt")
    fang, server, logic = FOLDERS[FANG] + "fang", FOLDERS[SERVER] + "stream_server", RATTLE + "bazel/"

    def library(ending, names=LIBRARY):
        return [f"{RATTLE}library/{name}/{name}{ending}" for name in names]

    def used(ending):
        return library(ending, ("core",)) + [fang + ending] * served + library(ending, ("std",))
    found = {"--crate-name": [crate], "--output": [folder + outputs[0]], "--threads": [THREADS[mnemonic]]}
    if command in ("interface", "bodies"):
        return found | {"files": [source], "--interface": used(".rti"), "--codegen-interface": used(".rtc"),
                        "--codegen-output" if command == "interface" else "--export-output": [folder + outputs[1]]}
    if command == "verdict":
        return found | {"files": library(".theorem") + [fang + ".typing", server + ".theorem"], "--bodies": library(".rtb") + [fang + ".rtb", server + ".rtb"],
                        "--logic-hashes": [logic + "linux_logic.hashes"], "--checked-logic": [logic + "checked_linux_logic"], "-O3": [""], "--no-fallback": [""]}
    found |= {"--logic-hashes": [logic + "logic.hashes"], "--checked-logic": [logic + "checked_logic"],
              "--contracts": library(".contracts") + [fang + ".contracts"] * (served or key == (FANG, "RattleTheorem"))}
    if command == "typing":
        return found | {"files": [fang + ".theorem"]}
    found |= {flag: sorted(f"{name}={path}" for path, name in antt_of(files, role).items()) for flag, role in ROLES.get(key, {}).items()}
    return found | {"--interface": used(".rti"), "--untracked": [source]} | (
        {"--library-crates": [",".join(LIBRARY)]} if command == "contracts" else {}) | ({"--tests": [""]} if owner.endswith(".tests") else {})


def logic_of(key):
    """How many entries of LOGIC the command of an action has."""
    return {"RattleVerdict": len(LOGIC), "RattleContracts": len(LOGIC) - 1, "RattleTheorem": len(LOGIC) - 1, "RattleTyping": len(LOGIC) - 1}.get(key[1], 0)


def reads_of(key, files):
    """The files that an action reads, without the sources of the logic: the compiler, what its command names, what the rules
    pass beside a file, and every source of its crate."""
    owner, mnemonic = key
    if mnemonic == "RattlePublish":
        return {FOLDERS[SERVER] + "stream_server.verdict"}
    command = command_of(key, files)
    found = {COMPILER} | {value for flag, values in command.items() if not flag.endswith("output") for value in values if value.startswith(("bin/", SOURCES, FIXTURE))}
    found |= {path for role in ROLES.get(key, {}).values() for path in antt_of(files, role)}
    if mnemonic in ("RattleContracts", "RattleTheorem"):
        found |= {path + ".below" for path in command["--contracts"]}
    if mnemonic == "RattleTyping":
        found |= {path + ".layouts" for path in command["--contracts"]}
    if key == (FANG, "RattleTheorem"):
        found.add(FOLDERS[FANG] + "fang.contracts.records")
    if owner.startswith(FANG) and mnemonic != "RattleTyping":
        found |= {path for path in files if path.startswith(SOURCES + "src/")}
    return found


def check_command(key, arguments, files):
    """The whole command of an action, with the paths of a record and without the entries of the logic."""
    what = f"the {key[1].removeprefix('Rattle').lower()} command of {key[0]}"
    need(isinstance(arguments, list) and all(type(argument) is str for argument in arguments), f"{what} is not a list of words")
    if key[1] == "RattlePublish":
        need(arguments == ["/bin/bash", "-c", PUBLISH, "", FOLDERS[SERVER] + "stream_server.verdict", FOLDERS[SERVER] + "stream_server"],
             "the server is not published by a copy of its verdict")
        return
    need(arguments[:2] == [COMPILER, key[1].removeprefix("Rattle").lower()], f"{what} is not that of the compiler")
    found, wanted = values_of(arguments[2:]), command_of(key, files)
    need(set(found) <= set(wanted), f"{what} has a flag that this build must not have: {sorted(set(found) - set(wanted))}")
    for flag, values in wanted.items():
        need(len(found.get(flag, ())) == len(values), f"{what} has {flag} {len(found.get(flag, ()))} times and not {len(values)} times")
    for flag, values in wanted.items():
        # Only the order of specifications and proofs is that of the rules' search.
        need((sorted(found[flag], key=str) if flag in ROLES.get(key, ()) and values else found.get(flag, [])) == values, f"{what} has other values of {flag}")


def by_id(items, what):
    found = {item["id"]: item for item in items}
    need(len(found) == len(items), f"the graph has an id of two {what}")
    return found


def read_graph(graph):
    """The artifacts of an action graph by path, and its actions with the paths of what they read and make."""
    owners, parts = by_id(graph["targets"], "targets"), by_id(graph["pathFragments"], "path fragments")
    sets, items = by_id(graph["depSetOfFiles"], "sets of files"), by_id(graph["artifacts"], "artifacts")

    def path_of(number):
        words = []
        while number:
            need(len(words) < 100, "a path of the graph has no end")
            words.append(parts[number]["label"])
            number = parts[number].get("parentId")
        return "/".join(reversed(words))
    paths = {number: path_of(item["pathFragmentId"]) for number, item in items.items()}
    artifacts = {path: items[number] for number, path in paths.items()}
    need(len(artifacts) == len(paths), "two artifacts of the graph have one path")
    makers, steps = {}, []
    for action in graph["actions"]:
        owner, mnemonic, arguments = owners[action["targetId"]]["label"], action["mnemonic"], action.get("arguments", [])
        need(not (mnemonic.startswith("Rattle") and any(argument.startswith("@") for argument in arguments)), "a command of the graph reads its arguments from a file")
        todo, seen, read = list(action.get("inputDepSetIds", ())), set(), set()
        while todo:
            number = todo.pop()
            if number not in seen:
                seen.add(number)
                read.update(sets[number].get("directArtifactIds", ()))
                todo += sets[number].get("transitiveDepSetIds", ())
        for number in action["outputIds"]:
            need(paths[number] not in makers, f"two actions of the graph make {name_of(paths[number])}")
            makers[paths[number]] = f"{owner} {mnemonic}"
        steps.append(dict(owner=owner, mnemonic=mnemonic, arguments=arguments, inputs={paths[number] for number in read}, outputs={paths[number] for number in action["outputIds"]},
                          environment=[dict(name=item["key"], value=item["value"]) for item in action.get("environmentVariables", ())]))
    need(not any(str(part["label"]).endswith(".verdict.axioms") for part in parts.values()), "the verdict declares a list of axioms")
    return artifacts, makers, steps


def chosen(steps):
    """The graph's action for each of ACTIONS. Fang, the server and their tests have exactly the actions that the rules give them."""
    own = [step for step in steps if step["owner"].startswith(("//", "@@fang"))]
    kinds = sorted((step["owner"], step["mnemonic"], tuple(sorted(name_of(path) for path in step["outputs"]))) for step in own)
    wanted = inventory()
    if kinds != wanted:
        more = [kind for kind in kinds if kind not in wanted or kinds.count(kind) > 1]
        raise Refused(f"the graph has other actions of Fang or of the server: more {more[:3]}, missing {[kind for kind in wanted if kind not in kinds][:3]}")
    return {key: next(step for step in own if (step["owner"], step["mnemonic"]) == key and outputs[0] in {name_of(path) for path in step["outputs"]})
            for key, outputs in ACTIONS.items()}


def tree_of(images):
    """The hash of a directory or folder: that of the list of its files with their hashes."""
    lines = "".join(f"{value['sha256']}  {path}\n" for path, value in sorted(images.items()))
    return dict(files=len(images), bytes=sum(value["bytes"] for value in images.values()), sha256=hashlib.sha256(lines.encode()).hexdigest())


def logic_images(rows):
    """How many sources the folders of the logic have together, and two hashes: over the names and folders with the image of each folder,
    and over them with each source's path, size and content."""
    folders = "".join(f"{row['name']}={row['folder']} {row['files']} {row['bytes']} {row['sha256']}\n" for row in rows)
    lines = "".join(f"{row['name']}={row['folder']} {row['files']}\n" + "".join(f"{value['bytes']} {value['sha256']}  {path}\n" for path, value in sorted(row["sources"].items())) for row in rows)
    return sum(len(row["sources"]) for row in rows), *(hashlib.sha256(text.encode()).hexdigest() for text in (folders, lines))


def checkout_of(fang):
    """The SHA-256 of every source, specification and proof of the checked-out commit, as the pinned rules find them, and of the server's source."""
    found = {SOURCES + path.relative_to(fang).as_posix(): path for folder, pattern in (("src", "*"), ("specs", "*.antt"), ("lemmas", "*.antt"), ("proofs", "*.antt"))
             for path in (fang / folder).rglob(pattern) if path.is_file()}
    return {path: hashlib.sha256(file.read_bytes()).hexdigest() for path, file in (found | {FIXTURE: Path(__file__).resolve().with_name("stream_server.rt")}).items()}


BEHIND = tuple((step["owner"], step["mnemonic"]) for step in producers({name: [] for name, _ in LOGIC}))


def evidence(log, graph, fang, server, arm, revision, tree, rattle, run):
    """Check one build. Return its record and the text of its witness: the whole action graph and the log's entries that the record
    is made from. `log` is the text of the execution log, `graph` the action graph of the whole server with command lines, `fang`
    the checkout of the commit, `server` the installed file and `run` the id and attempt of the run that built it."""
    entries, cached = [], 0
    for entry in spawns(log):
        own = entry.get("targetLabel", "").startswith(("//", "@@fang"))
        cached += not own and bool(entry.get("cacheHit"))
        if own or (entry.get("targetLabel"), entry.get("mnemonic")) in BEHIND:
            entries.append(entry)
    need(server.is_file() and not server.is_symlink(), "the installed server is not a plain file")
    witness = json.dumps(dict(graph=graph, log=entries), separators=(",", ":"))
    record = record_of(witness, dict(
        arm=arm, run=run, revision=revision, tree=tree, rattle_commit=rattle, library_actions_from_a_cache=cached, log_sha256=hashlib.sha256(log.encode()).hexdigest(),
        server=dict(bytes=server.stat().st_size, sha256=hashlib.sha256(server.read_bytes()).hexdigest())))
    check_record(record, arm)
    commit, found = checkout_of(fang), {path: value["sha256"] for path, value in record["files"].items() if value["maker"] is None}
    need(found == commit, f"the sources, specifications and proofs are not those of the commit: {sorted(path for path in found.keys() | commit.keys() if found.get(path) != commit.get(path))[:3]}")
    return record, witness


def record_of(witness, given):
    """The record of a build from its witness, when it is made and again in every replay. `given` is what the witness does not have."""
    held = json.loads(witness)
    need(set(held) == {"graph", "log"}, "the witness of a build is malformed")
    entries, (artifacts, makers, steps) = {}, read_graph(held["graph"])
    for entry in held["log"]:
        key = entry.get("targetLabel", ""), entry.get("mnemonic")
        need(key in ACTIONS or key in BEHIND, f"the build ran {key[1]} of {key[0]}, which this harness does not know")
        need(key not in entries, f"the build ran {key[1]} of {key[0]} twice")
        entries[key] = entry
    need(set(ACTIONS) <= set(entries), f"the log does not hold every action of Fang and of the server: {sorted(set(ACTIONS) - set(entries))}")
    others, steps = steps, chosen(steps)
    out = next(iter(steps[SERVER, "RattlePublish"]["outputs"])).removesuffix("/stream/stream_server")
    need(re.fullmatch(r"bazel-out/[\w-]+/bin", out), "the server is not in Bazel's folder of outputs")
    files, logic, rows = {}, {}, []

    def short(word):
        # What already looks like a path of a record would be taken for one of the build's.
        need(not re.search(r"(?:^|=)bin/", word), f"the build names a path that starts with bin/: {word[:200]}")
        return "bin/" + word.removeprefix(out + "/") if word.startswith(out + "/") else word

    def keep(path, value, what):
        """Keep a file with its artifact and maker. Whoever reads it again must find the same one."""
        found = dict(id=artifacts[path]["id"], maker=makers.get(path), **typed(path, value))
        need(files.setdefault(short(path), found) == found, f"{what} read another {name_of(path)} than another action read or made")

    def is_tree(path):
        """Whether the graph declares a directory there."""
        return bool(artifacts[path].get("isTreeArtifact"))

    def typed(path, value):
        return dict(tree=is_tree(path), files=1) | value

    def read_by(entry, step, what):
        """What an action read, by the paths of the graph, each with the files that the log has there."""
        # The log names the files of a directory and the graph names the directory. Otherwise both name the same files.
        read = {file["path"]: image(file) for file in entry["inputs"]}
        need(len(read) == len(entry["inputs"]), f"{what} read a file twice")
        named = {path: {path: read.pop(path)} if path in read else {} for path in step["inputs"] if not is_tree(path)}
        for path in step["inputs"] - set(named):
            named[path] = {file: read.pop(file) for file in [file for file in read if file.startswith(path + "/")]}
        need(not read and all(named.values()), f"{what} did not read exactly the files of the graph: {sorted(map(short, [*read, *(path for path, found in named.items() if not found)]))[:3]}")
        return named

    def image_of(path, found):
        """The image of a file, or of a directory with the files that the log has in it."""
        return typed(path, tree_of({file.removeprefix(path + "/"): value for file, value in found.items()}) if is_tree(path) else found[path])
    for key in ACTIONS:
        entry, step, (owner, mnemonic) = entries[key], steps[key], key
        what = f"{mnemonic} of {owner}"
        # The log states each of these fields for every action, so a missing one is no good sign either.
        need(entry["cacheHit"] is False and entry["runner"] and not re.search("cache|remote", entry["runner"]), f"{what} came from a cache")
        need(type(entry["exitCode"]) is int and entry["exitCode"] == 0 and entry["status"] == "", f"{what} did not end well")
        need(entry["environmentVariables"] == ([] if mnemonic == "RattlePublish" else ENVIRONMENT), f"{what} ran in another environment")
        need(entry["environmentVariables"] == step["environment"], f"{what} ran in an environment that is not the graph's")
        need(entry["commandArgs"] == step["arguments"], f"{what} ran a command that is not the graph's")
        need(sorted(entry["listedOutputs"]) == sorted(step["outputs"]) and step["outputs"] == {f"{out}/{(folder_of(owner) + name).removeprefix('bin/')}" for name in ACTIONS[key]},
             f"{what} makes other files: {entry['listedOutputs']}")
        need(all(is_tree(path) == path.endswith(".cache") for path in step["outputs"]), f"{what} makes a directory in place of a file, or a file in place of a directory")
        made = {file["path"]: file for file in entry["actualOutputs"]}
        for path in sorted(step["outputs"]):
            if not path.endswith(".cache"):
                keep(path, image(made[path]), what)
        named = read_by(entry, step, what)
        words, count = [], logic_of(key)
        pairs = []
        rest = iter(step["arguments"])
        for word in rest:
            pairs.append(next(rest, None)) if word == "--logic" else words.append(short(word))
        need(pairs == [f"{name}={folder}" for name, folder in LOGIC[:count]], f"{what} does not have the logic of the pinned compiler")
        texts = [path for path in named if path.endswith(".antt") and path not in makers and not path.startswith(SOURCES)] if count else []
        for name, folder in LOGIC[:count]:
            found = {path: named.pop(path)[path] for path in texts if path.startswith(folder + "/")}
            need(found and logic.setdefault(name, found) == found, f"{what} read other sources of {name}")
        for path, found in sorted(named.items()):
            keep(path, image_of(path, found), what)
        rows.append(dict(owner=owner, mnemonic=mnemonic, runner=entry["runner"], arguments=words, logic=count, inputs=sorted(artifacts[path]["id"] for path in named),
                         outputs=[files[folder_of(owner) + name]["id"] for name in ACTIONS[key] if not name.endswith(".cache")]))
    # What made the compiler, the hashes and the checked logic. These may come from the cache, which the record says, and the log then
    # still has the command, the environment, and every file that was read and made with its hash.
    sources, making = {name: sorted(path.removeprefix(folder + "/") for path in logic[name]) for name, folder in LOGIC}, []
    for wanted in producers(sources):
        key = wanted["owner"], wanted["mnemonic"]
        what = f"{key[1]} of {key[0]}"
        found = [step for step in others if (step["owner"], step["mnemonic"]) == key]
        need(len(found) == 1 and key in entries, f"the log and the graph do not have {what} once")
        step, entry, output = found[0], entries[key], f"{out}/{wanted['output'].removeprefix('bin/')}"
        need(type(entry["exitCode"]) is int and entry["exitCode"] == 0 and entry["status"] == "", f"{what} did not end well")
        need(entry["environmentVariables"] == step["environment"], f"{what} ran in an environment that is not the graph's")
        need(entry["commandArgs"] == step["arguments"], f"{what} ran a command that is not the graph's")
        need(step["outputs"] == {output} and entry["listedOutputs"] == [output], f"{what} makes other files: {entry['listedOutputs']}")
        need(not any("{bin}" in word for word in step["arguments"]), f"{what} has a word that a record uses for Bazel's folder")
        named = read_by(entry, step, what)
        for name, folder in LOGIC[slice(*wanted["logic"])]:
            images = {path: named.pop(path)[path] for path in logic[name] if path in named}
            need(images == logic[name], f"{what} read other sources of {name}")
        images = {file["path"]: image(file) for file in entry["actualOutputs"]}
        need(images and len(images) == len(entry["actualOutputs"]) and all(path.startswith(output + "/") if is_tree(output) else path == output for path in images),
             f"{what} made other files than the graph says")
        making.append(dict(owner=key[0], mnemonic=key[1], runner=entry["runner"], cached=entry["cacheHit"], arguments=[word.replace(out + "/", "{bin}/") for word in step["arguments"]],
                           environment=entry["environmentVariables"], logic=wanted["logic"],
                           inputs={short(path): dict(id=artifacts[path]["id"], maker=makers.get(path), **image_of(path, read)) for path, read in sorted(named.items())},
                           output=dict(path=wanted["output"], id=artifacts[output]["id"], **image_of(output, images))))
    starts = [entries[key]["metrics"]["startTime"] for key in ACTIONS]
    return dict(
        given, witness_sha256=hashlib.sha256(witness.encode()).hexdigest(), started=min(starts), last_started=max(starts), actions=rows, files=dict(sorted(files.items())), producers=making,
        logic=[dict(name=name, folder=folder, **tree_of(found), sources=dict(sorted(found.items()))) for name, folder in LOGIC
               for found in [{path.removeprefix(folder + "/"): value for path, value in logic[name].items()}]])


GIVEN = ("arm", "run", "revision", "tree", "rattle_commit", "library_actions_from_a_cache", "log_sha256", "server")
KEYS = {*GIVEN, "witness_sha256", "started", "last_started", "actions", "files", "producers", "logic"}


def is_image(value, *more):
    return (isinstance(value, dict) and set(value) == {"bytes", "sha256", *more} and type(value["bytes"]) is int and value["bytes"] >= 0
            and type(value["sha256"]) is str and bool(HASH.fullmatch(value["sha256"])))


def has_shape(value, path):
    """A directory where the rules declare one, with files in it, and one regular file everywhere else."""
    return value["tree"] is (path in TREES) and type(value["files"]) is int and (value["files"] > 0 if value["tree"] else value["files"] == 1)


def check_files(files, arm):
    """Every file of a record is one that these actions may read or make, with its artifact and the maker that the rules give it."""
    need(isinstance(files, dict) and all(is_image(value, "id", "maker", "tree", "files") for value in files.values()), f"{arm} has a malformed file")
    for path, value in files.items():
        source = path == FIXTURE or path.startswith(SOURCES + "src/") or (path.startswith((SOURCES + "specs/", SOURCES + "lemmas/", SOURCES + "proofs/")) and path.endswith(".antt"))
        need((path in MAKERS or source) and not {"", ".", ".."} & set(path.split("/")), f"{arm} has a file that no action of Fang or of the server may read or make: {path}")
        need(value["maker"] == MAKERS.get(path), f"{arm} has {path} from {value['maker']}")
        need(has_shape(value, path), f"{arm} has {path} as {'a directory' if value['tree'] else 'a file'} with {value['files']} files")
        need(type(value["id"]) is int, f"{arm} does not name the artifact of {path}")


def check_producers(record, arm):
    """What made the compiler, the hashes of the logic and the checked logic: the exact command, environment and inputs that the pinned
    rules give each, with the sources of the logic by name. What one makes is what the next one and the build of Fang read."""
    rows, files = record["producers"], record["files"]
    wanted = producers({row["name"]: sorted(row["sources"]) for row in record["logic"]})
    need(isinstance(rows, list) and len(rows) == len(wanted), f"{arm} does not say how its compiler and its logic were made")
    made, sources = {}, {}
    for row, rule in zip(rows, wanted):
        what, output = f"{rule['mnemonic']} of {rule['owner']}", rule["output"]
        need(isinstance(row, dict) and set(row) == {"owner", "mnemonic", "runner", "cached", "arguments", "environment", "logic", "inputs", "output"}
             and (row["owner"], row["mnemonic"]) == (rule["owner"], rule["mnemonic"]), f"{arm} does not have {what} in its place")
        need(type(row["runner"]) is str and row["runner"] and row["cached"] is row["runner"].endswith("cache hit"), f"{arm} does not say how {what} ran")
        words = row["arguments"]
        need(words == rule["arguments"], f"{arm} has another command of {what}")
        need(row["environment"] == rule["environment"], f"{arm} has another environment of {what}")
        need(row["logic"] == rule["logic"], f"{arm} has {what} with another part of the logic")
        need(set(row["inputs"]) == set(rule["reads"]) and all(is_image(value, "id", "maker", "tree", "files") for value in row["inputs"].values()), f"{arm} has {what} with other inputs")
        for path, value in row["inputs"].items():
            if path.startswith("bin/"):
                need(value == made.get(path), f"{arm} has {what} with another {name_of(path)} than the one made before")
            else:
                need(value["maker"] is None and has_shape(value, path) and type(value["id"]) is int and sources.setdefault(path, value) == value, f"{arm} has {what} with another {name_of(path)}")
                need(value["sha256"] == SCRIPTS.get(path, value["sha256"]), f"{arm} has another {name_of(path)} than the pinned rules")
        found = dict(row["output"])
        need(found.pop("path", None) == output and is_image(found, "id", "tree", "files") and type(found["id"]) is int and found["bytes"] > 0
             and has_shape(found, output), f"{arm} does not name what {what} made")
        made[output] = found | dict(maker=f"{row['owner']} {row['mnemonic']}")
        need(output not in files or files[output] == made[output], f"{arm} was built with another {name_of(output)} than {what} made")
    numbers = {path: value["id"] for path, value in (files | made | sources).items()}
    need(len(set(numbers.values())) == len(numbers), f"{arm} has one artifact for two files")
    need(all(made[COMPILER][name] == sources[BUILT][name] for name in ("bytes", "sha256")), f"the compiler of {arm} is not the one that its own build made")
    need(made[COMPILER]["sha256"] == COMPILED, f"{arm} has another compiler than the pinned one: {made[COMPILER]['sha256']}")


def check_record(record, arm):
    """Check a record by itself, when it is made and again in every replay: every command, and that what each action read and made
    is what the pinned rules give it, by artifact, maker and hash."""
    need(isinstance(record, dict) and set(record) == KEYS and record["arm"] == arm, f"the evidence of the build {arm} is missing or malformed")
    need(all(COMMIT.fullmatch(str(record[name])) for name in ("revision", "tree", "rattle_commit")), f"{arm} does not name its commits")
    need(all(HASH.fullmatch(str(record[name])) for name in ("log_sha256", "witness_sha256")), f"{arm} has no hash of its log or of its witness")
    need(all(re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z", str(record[name])) for name in ("started", "last_started")), f"{arm} does not say when it ran")
    need(is_image(record["server"]) and record["server"]["bytes"] > 0, f"{arm} does not name its server")
    files, rows, logic = record["files"], record["actions"], record["logic"]
    check_files(files, arm)
    need([(row["owner"], row["mnemonic"]) for row in rows] == list(ACTIONS), f"{arm} does not hold every action of Fang and of the server once")
    need(all(is_image({name: value for name, value in row.items() if name not in ("name", "folder", "sources")}, "files") and type(row["files"]) is int and row["files"] > 0 for row in logic)
         and [(row["name"], row["folder"]) for row in logic] == list(LOGIC), f"{arm} does not hold the logic of the pinned compiler")
    need(all(isinstance(row["sources"], dict) and all(map(is_image, row["sources"].values())) and tree_of(row["sources"]) == {name: row[name] for name in ("files", "bytes", "sha256")}
             for row in logic), f"{arm} does not list the sources of its logic")
    need(logic_images(logic) == LOGIC_IMAGES, f"{arm} has other sources of the logic than the pinned compiler: {logic_images(logic)}")
    check_producers(record, arm)
    paths = {value["id"]: path for path, value in files.items()}
    for row in rows:
        key, outputs = (row["owner"], row["mnemonic"]), [folder_of(row["owner"]) + name for name in ACTIONS[row["owner"], row["mnemonic"]] if not name.endswith(".cache")]
        need(set(row) == {"owner", "mnemonic", "runner", "arguments", "logic", "inputs", "outputs"}, f"{arm} has a malformed action")
        need(type(row["runner"]) is str and row["runner"] and not re.search("cache|remote", row["runner"]), f"{arm} does not show that {key[1]} of {key[0]} ran")
        check_command(key, row["arguments"], files)
        need(type(row["logic"]) is int and row["logic"] == logic_of(key), f"{arm} has {key[1]} of {key[0]} with another part of the logic")
        need([paths.get(number) for number in row["outputs"]] == outputs, f"{arm} does not name what {key[1]} of {key[0]} made")
        read, wanted = [paths.get(number, "an unknown file") for number in row["inputs"]], reads_of(key, files)
        need(len(set(read)) == len(read) and set(read) == wanted, f"{arm} has {key[1]} of {key[0]} with other inputs: {sorted(set(read) ^ wanted)[:3]}")
    made = [{name: files[FOLDERS[SERVER] + file][name] for name in ("bytes", "sha256")} for file in ("stream_server.verdict", "stream_server")]
    need(made == [record["server"]] * 2, f"the server of {arm} is not the one that its verdict proved")


def check_records(records, metadata):
    """The four builds are those of this run's commits and executables, and none is a copy of another."""
    need(isinstance(records, dict) and set(records) == set(ARMS), "the evidence of the four builds is not there")

    def images(record, wanted):
        return {path: (value["files"], value["bytes"], value["sha256"]) for path, value in record["files"].items() if wanted(path, value)}
    for arm, record in records.items():
        check_record(record, arm)
    for arm, record in records.items():
        build = arm.partition("-")[0]
        need(record["run"] == metadata["run"], f"{arm} was built in another run")
        need(record["revision"] == metadata["revisions"][build] and record["rattle_commit"] == metadata["rattle_commit"], f"{arm} was built from another commit")
        need(record["server"] == metadata["binaries"][arm], f"{arm} is not the server that its build made")
        first, second = (images(found, lambda path, _: path.startswith(RATTLE) or path == FIXTURE) for found in (record, records["base-1"]))
        need(first == second, f"{arm} was built with another library, checked logic or server's source than base-1")
        # What each made is read by a later one or stands among the files above.
        first, second = ([(row["arguments"], {path: (value["files"], value["bytes"], value["sha256"]) for path, value in row["inputs"].items()}) for row in found["producers"]]
                         for found in (record, records["base-1"]))
        need(first == second, f"the compiler or the logic of {arm} was made in another way than that of base-1")
        twin = records[f"{build}-1"]
        first, second = (images(found, lambda _, value: value["maker"] is None) for found in (record, twin))
        need(record["tree"] == twin["tree"] and first == second, f"the two builds of the {build} commit had other sources")
        need([row["arguments"] for row in record["actions"]] == [row["arguments"] for row in twin["actions"]], f"the two builds of the {build} commit ran other commands")
    need(len({record["log_sha256"] for record in records.values()}) == len({record["started"] for record in records.values()}) == len(ARMS), "one build is a copy of another")
    # They ran one after another in this order.
    need(all(records[before]["last_started"] < records[after]["started"] for before, after in zip(ARMS, ARMS[1:])), "the builds did not run one after another")


def check_witness(record, folder):
    """The witness that is kept beside a record gives that same record again."""
    try:
        witness = lzma.decompress((folder / witness_name(record["arm"])).read_bytes()).decode()
    except (OSError, EOFError, lzma.LZMAError, UnicodeDecodeError) as error:
        raise Refused(f"the witness of {record['arm']} cannot be read: {error!r}") from error
    try:
        again = record_of(witness, {name: record[name] for name in GIVEN})
    except (KeyError, TypeError, IndexError, AttributeError, StopIteration, RecursionError, ArithmeticError, json.JSONDecodeError) as error:
        raise Refused(f"the witness of {record['arm']} is malformed: {error!r}") from error
    need(json.loads(json.dumps(again)) == record, f"the witness of {record['arm']} gives another record")


def record_name(arm):
    return f"build-{arm}.json"


def witness_name(arm):
    return f"witness-{arm}.json.xz"


def sentence(record):
    return (f"tree `{record['tree']}`, {len(record['actions'])} actions of Fang and of the server ran and none came from a cache, "
            f"verdict with -O3 and --no-fallback, no axiom; log `{record['log_sha256']}`, compiler `{record['files'][COMPILER]['sha256']}`")


def main(arguments=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log", type=Path, required=True, help="bazel build --execution_log_json_file")
    parser.add_argument("--graph", type=Path, required=True, help="bazel aquery --output=jsonproto with command lines, of the server and all below it")
    parser.add_argument("--fang", type=Path, required=True, help="the checkout of the commit")
    parser.add_argument("--server", type=Path, required=True, help="the installed executable")
    parser.add_argument("--arm", choices=ARMS, required=True)
    for name in ("--revision", "--tree", "--rattle-commit", "--run-id", "--run-attempt"):
        parser.add_argument(name, required=True)
    parser.add_argument("--output", type=Path, required=True, help="the directory of the results")
    args = parser.parse_args(arguments)
    try:
        record, witness = evidence(args.log.read_text(), json.loads(args.graph.read_text()), args.fang, args.server, args.arm, args.revision, args.tree, args.rattle_commit,
                                   dict(id=args.run_id, attempt=args.run_attempt))
        with (args.output / record_name(args.arm)).open("x") as file:
            print(json.dumps(record), file=file)
        with (args.output / witness_name(args.arm)).open("xb") as file:
            file.write(lzma.compress(witness.encode()))
    except (OSError, KeyError, TypeError, ValueError, IndexError) as error:
        print(f"the build {args.arm} is refused: {error if isinstance(error, Refused) else repr(error)}", file=sys.stderr)
        return 1
    print(f"{args.arm}: {sentence(record)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
