#!/usr/bin/env python3
"""Keep the evidence that one build of the stream server ran by itself: from Bazel's execution log, its action graph, the
checked-out commit and the installed file. The record holds the commands of Fang and of the server and every file that they
read or made, with its artifact, maker and hash. Its paths are those of the build and none is that of the machine. What the
graph and the log say about these actions stays beside it as its witness, so a replay makes the record again. The witness is
made of named fields only, and each of them is compared with the rules, with the record or with another field of it: nothing else
of the log or the graph is kept. The log of the job is public too, so a refusal names nothing that these rules do not have."""

import argparse
import hashlib
import json
import lzma
from pathlib import Path, PurePosixPath
import re
import sys
import traceback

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
OUT = "bazel-out/k8-fastbuild/bin"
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


def shown(names):
    """Names for a message. The log of the job is public, so a name that these rules do not have is only counted."""
    names = sorted(map(str, names))
    found = [name for name in names if name in NAMES or name_of(name) in NAMES and "/" not in name]
    return ", ".join([*found[:3], *([f"{len(found) - 3} more"] if len(found) > 3 else []), *([f"{len(names) - len(found)} that the rules do not have"] if len(names) > len(found) else [])]) or "none"


def step_of(key):
    """An action for a message, by its name if the rules have it."""
    return f"{key[1]} of {key[0]}" if key in ACTIONS or key in BEHIND or f"{key[0]} {key[1]}" in NAMES else "an action that the rules do not have"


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
    need(HASH.fullmatch(value) and digest.get("hashFunctionName", "SHA-256") == "SHA-256", f"{shown([name_of(file['path'])])} has no SHA-256 in the log")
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
    need(set(found) <= set(wanted), f"{what} has a flag that this build must not have")
    for flag, values in wanted.items():
        need(len(found.get(flag, ())) == len(values), f"{what} has {flag} {len(found.get(flag, ()))} times and not {len(values)} times")
    for flag, values in wanted.items():
        # Only the order of specifications and proofs is that of the rules' search.
        need((sorted(found[flag], key=str) if flag in ROLES.get(key, ()) and values else found.get(flag, [])) == values, f"{what} has other values of {flag}")


# Every field that Bazel 9.3.1 gives the parts of a graph and of a log, also those that nobody reads here. A field with another name
# is refused, by its name and never by its value. The witness has none of them just because it stands here: see `witness_of`.
GRAPH_FIELDS = {
    "the graph": "artifacts actions targets depSetOfFiles configuration aspectDescriptors ruleClasses pathFragments",
    "a target of the graph": "id label ruleClassId", "a path fragment of the graph": "id label parentId",
    "an artifact of the graph": "id pathFragmentId isTreeArtifact", "a set of files of the graph": "id directArtifactIds transitiveDepSetIds",
    "an action of the graph": "targetId aspectDescriptorIds actionKey mnemonic configurationId arguments environmentVariables inputDepSetIds outputIds discoversInputs "
                              "executionInfo paramFiles primaryOutputId executionPlatform templateContent substitutions fileContents unresolvedSymlinkTarget isExecutable",
    "a variable of the graph": "key value"}
LOG_FIELDS = {
    "an entry of the log": "commandArgs environmentVariables platform inputs listedOutputs remotable cacheable timeoutMillis mnemonic actualOutputs runner cacheHit status exitCode "
                           "remoteCacheable targetLabel digest metrics",
    "a variable of the log": "name value", "a file of the log": "path symlinkTargetPath digest isTool", "a digest of the log": "hash sizeBytes hashFunctionName"}


def known(item, what, fields=GRAPH_FIELDS | LOG_FIELDS):
    # Not by its name, which can say as much as a value.
    more = len(set(item) - set(fields[what].split())) if isinstance(item, dict) else "no"
    need(more == 0, f"{what} has fields that this harness does not know: {more}")
    return item


def by_id(items, what):
    found = {known(item, what)["id"]: item for item in items}
    need(len(found) == len(items) and all(type(number) is int for number in found), f"the graph has an id twice, or a strange one, for {what}")
    return found


def read_graph(graph):
    """The artifacts of an action graph by path, each with its id and whether it is a directory, and its actions with the paths of what
    they read and make."""
    known(graph, "the graph")
    owners, parts = by_id(graph["targets"], "a target of the graph"), by_id(graph["pathFragments"], "a path fragment of the graph")
    sets, items = by_id(graph["depSetOfFiles"], "a set of files of the graph"), by_id(graph["artifacts"], "an artifact of the graph")

    def path_of(number):
        words = []
        while number:
            need(len(words) < 100, "a path of the graph has no end")
            words.append(parts[number]["label"])
            number = parts[number].get("parentId")
        return "/".join(reversed(words))
    paths = {number: path_of(item["pathFragmentId"]) for number, item in items.items()}
    # Bazel leaves the word out where it is false. A text or a number there is no answer.
    need(all(type(item.get("isTreeArtifact", False)) is bool for item in items.values()), "the graph does not say plainly what is a directory")
    artifacts = {path: (number, items[number].get("isTreeArtifact", False)) for number, path in paths.items()}
    need(len(artifacts) == len(paths), "two artifacts of the graph have one path")
    made, steps = set(), []
    for action in graph["actions"]:
        known(action, "an action of the graph")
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
            need(paths[number] not in made, f"two actions of the graph make one file: {shown([name_of(paths[number])])}")
            made.add(paths[number])
        steps.append(dict(owner=owner, mnemonic=mnemonic, arguments=arguments, inputs={paths[number] for number in read}, outputs={paths[number] for number in action["outputIds"]},
                          environment=[dict(name=known(item, "a variable of the graph")["key"], value=item.get("value")) for item in action.get("environmentVariables", ())]))
    need(not any(str(part["label"]).endswith(".verdict.axioms") for part in parts.values()), "the verdict declares a list of axioms")
    return artifacts, steps


def chosen(steps):
    """The graph's action for each of ACTIONS. Fang, the server and their tests have exactly the actions that the rules give them."""
    own = [step for step in steps if step["owner"].startswith(("//", "@@fang"))]
    kinds, wanted = sorted((step["owner"], step["mnemonic"], tuple(sorted(step["outputs"]))) for step in own), sorted(
        (owner, mnemonic, tuple(sorted(f"{OUT}/{(folder_of(owner) + name).removeprefix('bin/')}" for name in outputs))) for owner, mnemonic, outputs in inventory())
    if kinds != wanted:
        more = [step_of(kind[:2]) for kind in kinds if kind not in wanted or kinds.count(kind) > 1]
        raise Refused(f"the graph has other actions of Fang or of the server: more {more[:3]}, missing {[step_of(kind[:2]) for kind in wanted if kind not in kinds][:3]}")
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
# What a message may name: the files, folders and actions of the rules.
NAMES = {*MAKERS, *MAKERS.values(), *SCRIPTS, BUILT, FIXTURE, *TREES, *(f"{owner} {mnemonic}" for owner, mnemonic, _ in inventory()), *(name for _, _, outputs in inventory() for name in outputs)}
NAMES |= {name_of(path) for path in NAMES if "//" not in path}


def evidence(log, graph, fang, server, arm, revision, tree, rattle, run):
    """Check one build. Return its record and the text of the witness that the record is made from. `log` is the text of the execution
    log, `graph` the action graph of the whole server with command lines, `fang` the checkout of the commit, `server` the installed
    file and `run` the id and attempt of the run that built it."""
    entries, cached = [], 0
    for entry in spawns(log):
        known(entry, "an entry of the log")
        own = entry.get("targetLabel", "").startswith(("//", "@@fang"))
        cached += not own and bool(entry.get("cacheHit"))
        if own or (entry.get("targetLabel"), entry.get("mnemonic")) in BEHIND:
            entries.append(entry)
    need(server.is_file() and not server.is_symlink(), "the installed server is not a plain file")
    witness = witness_of(graph, entries)
    record = record_of(witness, dict(
        arm=arm, run=run, revision=revision, tree=tree, rattle_commit=rattle, library_actions_from_a_cache=cached, log_sha256=hashlib.sha256(log.encode()).hexdigest(),
        server=dict(bytes=server.stat().st_size, sha256=hashlib.sha256(server.read_bytes()).hexdigest())))
    check_record(record, arm)
    commit, found = checkout_of(fang), {path: value["sha256"] for path, value in record["files"].items() if value["maker"] is None}
    need(found == commit, f"the sources, specifications and proofs are not those of the commit: {sorted(path if path in commit else 'one that it does not have' for path in found.keys() | commit.keys() if found.get(path) != commit.get(path))[:3]}")
    return record, witness


# The fields of a witness. An action whose command is checked word for word is whole; of every other one there is only what it is and
# what it makes.
NAMED, WHOLE = {"owner", "mnemonic", "outputs"}, {"owner", "mnemonic", "outputs", "arguments", "environment", "inputs"}
RAN = {"owner", "mnemonic", "runner", "cached", "arguments", "environment", "inputs", "outputs", "caches"}
PLAIN_PATH, LABEL = re.compile(r"(?!.*(?:^|/)\.{1,2}(?:/|$))[\w@+.=~-]+(?:/[\w@+.=~-]+)*"), re.compile(r"(?:@@[\w.+~-]*)?//[\w@+.=~/-]*:[\w@+.=~/-]+")
STARTED = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,9})?Z")
RUNNERS = ("processwrapper-sandbox", "linux-sandbox", "local", "disk cache hit", "remote cache hit")


def canonical(path):
    """Whether this is a relative path in its only spelling: no `..`, no `.`, no empty part and no slash at an end. It has no line break,
    NUL or other control character either, because the hash of a directory is that of a list with one line for each file. This is wider
    than PLAIN_PATH, since the proof checker's own files have names like `needs.piece'0.oantt`."""
    return type(path) is str and path.isprintable() and bool(PurePosixPath(path).parts) and not path.startswith("/") and ".." not in path.split("/") and path == PurePosixPath(path).as_posix()


def ran_of(entry, step, trees):
    """What the witness keeps of a log's entry for an action of the graph, after the checks that need the rest of it. The log names the
    files of a directory and the graph the directory, so its files become one image here, and otherwise both name the same files."""
    what = step_of((entry["targetLabel"], entry["mnemonic"]))
    need(type(entry["exitCode"]) is int and entry["exitCode"] == 0 and entry["status"] == "", f"{what} did not end well")
    # Before any path is taken for one below another. What is dropped as a cache or becomes a part of one hash is not looked at again.
    need(all(map(canonical, (*step["inputs"], *step["outputs"], *entry["listedOutputs"], *(row["path"] for name in ("inputs", "actualOutputs") for row in entry[name])))),
         f"{what} has a path that is not a plain relative one")

    def files(rows, doing):
        for row in rows:
            known(known(row, "a file of the log").get("digest") or {}, "a digest of the log")
            need(not row.get("symlinkTargetPath"), f"{what} {doing} a link")
        found = {row["path"]: image(row) for row in rows}
        need(len(found) == len(rows), f"{what} {doing} a file twice")
        return found

    def folded(found, paths):
        """The image of each of these paths, and the files that belong to none."""
        images = {path: found.pop(path) for path in paths if path in found and path not in trees}
        for path in sorted(set(paths) & trees):
            inside = {file.removeprefix(path + "/"): found.pop(file) for file in [file for file in found if file.startswith(path + "/")]}
            need(not any(parent.as_posix() in inside for file in inside for parent in Path(file).parents), f"{what} has a file that is a folder too")
            if inside:
                images[path] = tree_of(inside)
        return images, found
    made, listed = files(entry["actualOutputs"], "made"), entry["listedOutputs"]
    need(sorted(listed) == sorted(step["outputs"]), f"{what} makes other files than the graph says: {shown(name_of(path) for path in {*listed} ^ step['outputs'])}")
    # What a step leaves below its own cache is no part of the evidence.
    caches = [path for path in listed if path.endswith(".cache")]
    made, more = folded({file: found for file, found in made.items() if not any(file.startswith(path + "/") for path in caches)}, set(listed) - set(caches))
    need(not more and set(made) == set(listed) - set(caches), f"{what} made other files than the graph says: {shown(name_of(path) for path in {*more} | (set(listed) - set(caches) - set(made)))}")
    read, more = folded(files(entry["inputs"], "read"), step["inputs"])
    need(not more and set(read) == step["inputs"], f"{what} did not read exactly the files of the graph: {shown(name_of(path) for path in {*more} | (step['inputs'] - set(read)))}")
    return dict(owner=entry["targetLabel"], mnemonic=entry["mnemonic"], runner=entry["runner"], cached=entry["cacheHit"],
                arguments=entry["commandArgs"], environment=[dict(name=known(item, "a variable of the log")["name"], value=item.get("value")) for item in entry["environmentVariables"]],
                inputs=read, outputs=made, caches=sorted(caches))


def witness_of(graph, entries):
    """What the graph and the log say about the actions that the record is made from, as text. The whole graph is read and checked first.
    Kept of it are the actions of Fang and of the server, the seven behind them, and of those that make what these read only that they
    make it. Commands, variables and inputs are kept only where the record compares them whole with what the rules give, so none
    of another action can stand here."""
    artifacts, steps = read_graph(graph)
    own = list(chosen(steps).values())
    whole = own + [step for step in steps if (step["owner"], step["mnemonic"]) in BEHIND]
    read = {path for step in whole for path in step["inputs"]}
    kept = [step if step in whole or step["owner"].startswith(("//", "@@fang")) else dict(step, outputs=step["outputs"] & read) for step in steps]
    kept = [step for step in kept if step["outputs"]]
    named = read.union(*(step["outputs"] for step in kept))
    # The record names the artifacts of all files that these actions read and made, but for the sources of the logic and the caches.
    folders = tuple(folder + "/" for _, folder in LOGIC)
    numbered = {path for step in whole for path in step["inputs"] | step["outputs"] if not path.startswith(folders) and not path.endswith(".cache")}
    starts = [entry["metrics"]["startTime"] for entry in entries if (entry.get("targetLabel"), entry.get("mnemonic")) in ACTIONS]
    need(starts and all(type(start) is str and STARTED.fullmatch(start) for start in starts), "an action of the log does not say when it ran")
    acts = {}
    for step in whole:
        acts.setdefault((step["owner"], step["mnemonic"]), []).append(step)
    rows = []
    for entry in entries:
        key = entry.get("targetLabel"), entry.get("mnemonic")
        need(key in ACTIONS or key in BEHIND, "the build ran an action of Fang or of the server that this harness does not know")
        need(len(acts.get(key, ())) == 1, f"the log and the graph do not have {step_of(key)} once")
        rows.append(ran_of(entry, acts[key][0], {path for path, (_, tree) in artifacts.items() if tree}))
    return written(dict(
        artifacts={path: [artifacts[path][0] if path in numbered else None, artifacts[path][1]] for path in sorted(named)}, started=[min(starts), max(starts)],
        actions=[{name: sorted(step[name]) if isinstance(step[name], set) else step[name] for name in (*sorted(NAMED), *(sorted(WHOLE - NAMED) if step in whole else ()))} 
                 for step in sorted(kept, key=order)],
        log=sorted(rows, key=lambda row: (row["owner"], row["mnemonic"]))))


def order(step):
    return step["owner"], step["mnemonic"], sorted(step["outputs"])


def written(held):
    return json.dumps(held, separators=(",", ":"), sort_keys=True)


def read_witness(witness):
    """The parts of a witness, if it has exactly the fields that `witness_of` gives it, each of its kind."""
    held = json.loads(witness)
    need(written(held) == witness, "the witness is not written as this harness writes it")
    need(set(held) == {"artifacts", "actions", "log", "started"}, "the witness has other parts")
    need(type(held["started"]) is list and len(held["started"]) == 2 and all(type(start) is str and STARTED.fullmatch(start) for start in held["started"]) and held["started"] == sorted(held["started"]), "the witness does not say when the build ran")

    def paths(found, ending=""):
        return all(type(path) is str and PLAIN_PATH.fullmatch(path) and len(path) <= 300 and path.endswith(ending) for path in found)

    def words(row):
        return all(type(word) is str for word in row["arguments"]) and all(set(item) == {"name", "value"} and {type(item["name"]), type(item["value"])} == {str} for item in row["environment"])

    def label(row):
        return type(row["owner"]) is str and LABEL.fullmatch(row["owner"]) and type(row["mnemonic"]) is str and re.fullmatch("[A-Za-z]+", row["mnemonic"])
    need(paths(held["artifacts"]) and all(type(found) is list and len(found) == 2 and type(found[1]) is bool and (found[0] is None or type(found[0]) is int and 0 < found[0] < 2 ** 31)
                                          for found in held["artifacts"].values()), "the witness has a strange artifact")
    numbers = [number for number, _ in held["artifacts"].values() if number is not None]
    need(len(set(numbers)) == len(numbers), "the witness has a strange artifact")
    steps, makers, named = [], {}, set()
    for row in held["actions"]:
        whole = set(row) == WHOLE
        need((whole or set(row) == NAMED) and label(row) and row["outputs"] and all(type(row[name]) is list and row[name] == sorted(set(row[name])) for name in ("outputs", *(("inputs",) if whole else ()))) and (not whole or words(row)),
             "the witness has a strange action")
        step = dict(row, outputs=set(row["outputs"]), whole=whole, **dict(inputs=set(row["inputs"])) if whole else {})
        need(not step["outputs"] & set(makers), "two actions of the witness make one file")
        makers |= dict.fromkeys(step["outputs"], f"{step['owner']} {step['mnemonic']}")
        named |= step["outputs"] | step.get("inputs", set())
        steps.append(step)
    need(held["actions"] == sorted(held["actions"], key=order), "the actions of the witness are in another order")
    need(named == set(held["artifacts"]), "the witness has other artifacts than its actions name")
    entries = {}
    for row in held["log"]:
        what = step_of((str(row.get("owner")), str(row.get("mnemonic")))) if isinstance(row, dict) else "an action"
        for holds, name in ((set(row) == RAN and label(row), "fields"), (lambda: words(row), "words"), (lambda: type(row["cached"]) is bool and row["runner"] in RUNNERS, "runner"),
                            (lambda: paths(row["inputs"]) and paths(row["outputs"]) and paths(row["caches"], ".cache") and row["caches"] == sorted(set(row["caches"])), "paths"),
                            (lambda: all(is_image(found, *(("files",) if held["artifacts"].get(path, [0, False])[1] else ())) for rows in ("inputs", "outputs") for path, found in row[rows].items()), "files")):
            need(holds() if callable(holds) else holds, f"the witness has strange {name} for {what}")
        key = row["owner"], row["mnemonic"]
        need(key in ACTIONS or key in BEHIND, "the build ran an action that this harness does not know")
        need(key not in entries, f"the build ran {step_of(key)} twice")
        entries[key] = row
    need(set(ACTIONS) <= set(entries), f"the log does not hold every action of Fang and of the server: {sorted(set(ACTIONS) - set(entries))}")
    need([(row["owner"], row["mnemonic"]) for row in held["log"]] == sorted(entries), "the entries of the witness are in another order")
    # Of an action whose command is not here, only what the others read, unless the rules say what it makes.
    read = {path for step in steps if step["whole"] for path in step["inputs"]}
    need(all(step["whole"] or step["owner"].startswith(("//", "@@fang")) or step["outputs"] <= read for step in steps), "an action of the witness makes a file that nobody reads")
    return held["artifacts"], makers, steps, entries, held["started"]


def record_of(witness, given):
    """The record of a build from its witness, when it is made and again in every replay. `given` is what the witness does not have."""
    artifacts, makers, everything, entries, started = read_witness(witness)
    others, steps = [step for step in everything if (step["owner"], step["mnemonic"]) in BEHIND], chosen(everything)
    need(all(step["whole"] is (step in others or any(step is found for found in steps.values())) for step in everything), "the witness has a command that no record compares, or lacks one")
    out = OUT
    files, logic, rows, used = {}, {}, [], set()

    def number(path):
        need(artifacts[path][0] is not None, "an action reads a source of the logic that is not its to read, or the witness lacks the artifact of a file")
        used.add(path)
        return artifacts[path][0]

    def short(word):
        # What already looks like a path of a record would be taken for one of the build's.
        need(not re.search(r"(?:^|=)bin/", word), "the build names a path that starts with bin/")
        return "bin/" + word.removeprefix(out + "/") if word.startswith(out + "/") else word

    def keep(path, value, what):
        """Keep a file with its artifact and maker. Whoever reads it again must find the same one."""
        found = dict(id=number(path), maker=makers.get(path), **typed(path, value))
        need(files.setdefault(short(path), found) == found, f"{what} read another {shown([name_of(path)])} than another action read or made")

    def is_tree(path):
        """Whether the graph declares a directory there."""
        return artifacts[path][1]

    def typed(path, value):
        return dict(tree=is_tree(path), files=1) | value

    def read_by(entry, step, what):
        """What an action read, by the paths of the graph, each with its image."""
        need(set(entry["inputs"]) == step["inputs"], f"{what} did not read exactly the files of the graph: {shown(name_of(path) for path in set(entry['inputs']) ^ step['inputs'])}")
        return dict(entry["inputs"])
    for key in ACTIONS:
        entry, step, (owner, mnemonic) = entries[key], steps[key], key
        what = f"{mnemonic} of {owner}"
        need(entry["cached"] is False and not re.search("cache|remote", entry["runner"]), f"{what} came from a cache")
        need(entry["environment"] == ([] if mnemonic == "RattlePublish" else ENVIRONMENT), f"{what} ran in another environment")
        need(entry["environment"] == step["environment"], f"{what} ran in an environment that is not the graph's")
        need(entry["arguments"] == step["arguments"], f"{what} ran a command that is not the graph's")
        # One plain file for each output and no other, and below the path of a cache whatever the step left there.
        need(step["outputs"] == {f"{out}/{(folder_of(owner) + name).removeprefix('bin/')}" for name in ACTIONS[key]}
             and set(entry["caches"]) == {path for path in step["outputs"] if path.endswith(".cache")} and set(entry["outputs"]) == step["outputs"] - set(entry["caches"]),
             f"{what} makes other files: {shown(name_of(path) for path in {*entry['outputs'], *entry['caches']} ^ step['outputs'])}")
        need(all(is_tree(path) == path.endswith(".cache") for path in step["outputs"]), f"{what} makes a directory in place of a file, or a file in place of a directory")
        for path, made in sorted(entry["outputs"].items()):
            keep(path, made, what)
        named = read_by(entry, step, what)
        words, count = [], logic_of(key)
        pairs = []
        rest = iter(step["arguments"])
        for word in rest:
            pairs.append(next(rest, None)) if word == "--logic" else words.append(short(word))
        need(pairs == [f"{name}={folder}" for name, folder in LOGIC[:count]], f"{what} does not have the logic of the pinned compiler")
        texts = [path for path in named if path.endswith(".antt") and path not in makers and not path.startswith(SOURCES)] if count else []
        for name, folder in LOGIC[:count]:
            found = {path: named.pop(path) for path in texts if path.startswith(folder + "/")}
            need(found and logic.setdefault(name, found) == found, f"{what} read other sources of {name}")
        for path, found in sorted(named.items()):
            keep(path, found, what)
        rows.append(dict(owner=owner, mnemonic=mnemonic, runner=entry["runner"], arguments=words, logic=count, inputs=sorted(number(path) for path in named),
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
        need(entry["environment"] == step["environment"], f"{what} ran in an environment that is not the graph's")
        need(entry["arguments"] == step["arguments"], f"{what} ran a command that is not the graph's")
        need(step["outputs"] == {output} and not entry["caches"] and set(entry["outputs"]) == {output}, f"{what} makes other files: {shown(name_of(path) for path in {*step['outputs'], *entry['outputs'], *entry['caches']} - {output})}")
        need(not any("{bin}" in word for word in step["arguments"]), f"{what} has a word that a record uses for Bazel's folder")
        named = read_by(entry, step, what)
        for name, folder in LOGIC[slice(*wanted["logic"])]:
            images = {path: named.pop(path) for path in logic[name] if path in named}
            need(images == logic[name], f"{what} read other sources of {name}")
        making.append(dict(owner=key[0], mnemonic=key[1], runner=entry["runner"], cached=entry["cached"], arguments=[word.replace(out + "/", "{bin}/") for word in step["arguments"]],
                           environment=entry["environment"], logic=wanted["logic"],
                           inputs={short(path): dict(id=number(path), maker=makers.get(path), **typed(path, read)) for path, read in sorted(named.items())},
                           output=dict(path=wanted["output"], id=number(output), **typed(output, entry["outputs"][output]))))
    need(used == {path for path, (found, _) in artifacts.items() if found is not None}, "the witness has the artifact of a file that no record names")
    return dict(
        given, witness_sha256=hashlib.sha256(witness.encode()).hexdigest(), started=started[0], last_started=started[1], actions=rows, files=dict(sorted(files.items())), producers=making,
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
        need((path in MAKERS or source) and not {"", ".", ".."} & set(path.split("/")), f"{arm} has a file that no action of Fang or of the server may read or make: {shown([path])}")
        need(value["maker"] == MAKERS.get(path), f"{arm} has {shown([path])} from {value['maker'] if value['maker'] in NAMES else 'an action that the rules do not have' if value['maker'] else None}")
        need(has_shape(value, path), f"{arm} has {shown([path])} as {'a directory' if value['tree'] else 'a file'} with {value['files']} files")
        need(type(value["id"]) is int, f"{arm} does not name the artifact of {shown([path])}")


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
    need(made[COMPILER]["sha256"] == COMPILED, f"{arm} has another compiler than the pinned one")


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
    need(logic_images(logic) == LOGIC_IMAGES, f"{arm} has other sources of the logic than the pinned compiler")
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
        need(len(set(read)) == len(read) and set(read) == wanted, f"{arm} has {key[1]} of {key[0]} with other inputs: {shown(set(read) ^ wanted)}")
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
        packed = lzma.LZMADecompressor(lzma.FORMAT_XZ)
        witness = packed.decompress((folder / witness_name(record["arm"])).read_bytes(), max_length=100_000_000).decode()
        need(packed.eof and not packed.unused_data, f"the witness of {record['arm']} cannot be read, or has something behind it")
    except (OSError, EOFError, lzma.LZMAError, UnicodeDecodeError) as error:
        raise Refused(f"the witness of {record['arm']} cannot be read: {type(error).__name__}") from error
    try:
        again = record_of(witness, {name: record[name] for name in GIVEN})
    except (KeyError, TypeError, IndexError, AttributeError, StopIteration, RecursionError, ArithmeticError, json.JSONDecodeError) as error:
        raise Refused(f"the witness of {record['arm']} is malformed: {type(error).__name__}") from error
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
        # The log of the job is public, so what another error quotes stays out: it can be a value from the log or the graph.
        where = f"{type(error).__name__} in line {traceback.extract_tb(error.__traceback__)[-1].lineno} of {Path(traceback.extract_tb(error.__traceback__)[-1].filename).name}"
        print(f"the build {args.arm} is refused: {error if isinstance(error, Refused) else where}", file=sys.stderr)
        return 1
    print(f"{args.arm}: {sentence(record)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
