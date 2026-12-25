#!/usr/bin/env python3
"""Keep the evidence that one build of the stream server ran by itself: from Bazel's execution log, its action graph and the
installed file. The record holds names, counts and hashes, and no path of the machine."""

import argparse
import hashlib
import json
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
# What each action reads of the files that this build made for Fang and for the server.
READS = {
    (FANG, "RattleTheorem"): {"fang.contracts", "fang.contracts.below", "fang.contracts.records"},
    (FANG, "RattleTyping"): {"fang.theorem"},
    (SERVER, "RattleBodies"): {"fang.rti", "fang.rtc"},
    (SERVER, "RattleTheorem"): {"fang.rti", "fang.contracts", "fang.contracts.below"},
    (SERVER + ".tests", "RattleTheorem"): {"fang.rti", "fang.contracts", "fang.contracts.below"},
    (SERVER, "RattleVerdict"): {"fang.rtb", "fang.typing", "stream_server.rtb", "stream_server.theorem"},
    (SERVER, "RattlePublish"): {"stream_server.verdict"},
}
# The flags whose values the commit or the machine decides, with the form of a value. Those of the logic are as many as
# the pinned compiler has. Every other flag and its values, in their order, stand in `command_of`.
# A specification or proof goes by its path in its folder. `lemmas/` stands for `specs/Lemmas/`, and the proofs that give
# implementations their members are read with the specifications.
PLACE = r"(?:[\w-]+/)*[\w-]+\.antt"
PROOFS = rf"({PLACE})=external/fang\+/proofs/\1"
SPECS = rf"({PLACE})=external/fang\+/specs/\1|Lemmas/({PLACE})=external/fang\+/lemmas/\2|\.\./(proofs/Impls(?:\.antt|/{PLACE}))=external/fang\+/\3"
OPEN = {(FANG, "RattleContracts"): {"--antt": SPECS}, (FANG, "RattleTheorem"): {"--antt": PROOFS},
        (FANG + ".tests", "RattleTheorem"): {"--antt": PROOFS, "--spec": SPECS}}
THREADS, LOGIC = r"[1-9]\d*", r"\w+=external/rattle\+(?:\+call_table\+call_table)?/[\w/-]+"
LIBRARY = ("core", "os", "access", "global", "alloc", "heap", "std")
ALONE = ("-O3", "--no-fallback", "--tests")
ENVIRONMENT = [dict(name="GLIBC_TUNABLES", value="glibc.malloc.top_pad=67108864:glibc.malloc.hugetlb=1:glibc.malloc.tcache_count=1000")]
COMPILER = "external/rattle+/rattle"
PUBLISH = 'cp "$1" "$2"'
HASH, COMMIT = re.compile(r"[0-9a-f]{64}"), re.compile(r"[0-9a-f]{40}")


class Refused(ValueError):
    pass


def need(holds, what):
    if not holds:
        raise Refused(what)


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
    need(HASH.fullmatch(value) and digest.get("hashFunctionName", "SHA-256") == "SHA-256", f"{Path(file['path']).name} has no SHA-256 in the log")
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


def command_of(key, out="", folder=""):
    """The flags of an action with their values, without the open ones. So a flag with which a step proves less, tries again
    with a weaker build or assumes something cannot slip in, whatever its name is, and neither can another file."""
    (owner, mnemonic), outputs = key, ACTIONS[key]
    command, served = mnemonic.removeprefix("Rattle").lower(), owner.startswith(SERVER)
    crate, source = ("stream_server", "stream/stream_server.rt") if served else ("fang", "external/fang+/src/lib.rt")
    fang, server, logic = f"{out}/external/fang+/fang", f"{out}/stream/stream_server", f"{out}/external/rattle+/bazel/"

    def library(ending, names=LIBRARY):
        return [f"{out}/external/rattle+/library/{name}/{name}{ending}" for name in names]

    def used(ending):
        return library(ending, ("core",)) + [fang + ending] * served + library(ending, ("std",))
    found = {"--crate-name": [crate], "--output": [f"{folder}/{outputs[0]}"]}
    if command in ("interface", "bodies"):
        return found | {"files": [source], "--interface": used(".rti"), "--codegen-interface": used(".rtc"),
                        "--codegen-output" if command == "interface" else "--export-output": [f"{folder}/{outputs[1]}"]}
    if command == "verdict":
        return found | {"files": library(".theorem") + [fang + ".typing", server + ".theorem"], "--bodies": library(".rtb") + [fang + ".rtb", server + ".rtb"],
                        "--logic-hashes": [logic + "linux_logic.hashes"], "--checked-logic": [logic + "checked_linux_logic"], "-O3": [""], "--no-fallback": [""]}
    found |= {"--logic-hashes": [logic + "logic.hashes"], "--checked-logic": [logic + "checked_logic"],
              "--contracts": library(".contracts") + [fang + ".contracts"] * (served or key == (FANG, "RattleTheorem"))}
    if command == "typing":
        return found | {"files": [fang + ".theorem"]}
    return found | {"--interface": used(".rti"), "--untracked": [source]} | (
        {"--library-crates": [",".join(LIBRARY)]} if command == "contracts" else {}) | ({"--tests": [""]} if owner.endswith(".tests") else {})


def open_of(key):
    """The open flags of an action, each with the form of a value and with the number of values, if that is fixed."""
    found = {"--threads": (THREADS, 1)} | {flag: (form, None) for flag, form in OPEN.get(key, {}).items()}
    if key[1] not in ("RattleInterface", "RattleBodies"):
        found["--logic"] = LOGIC, 42 if key[1] == "RattleVerdict" else 41
    return found


def check_flags(key, flags):
    """How often each flag occurs."""
    what, fixed, opened = f"the {key[1].removeprefix('Rattle').lower()} command of {key[0]}", command_of(key), open_of(key)
    need(set(flags) <= {*fixed, *opened}, f"{what} has a flag that this build must not have: {sorted(set(flags) - {*fixed, *opened})}")
    counts = {flag: len(values) for flag, values in fixed.items()} | {flag: number for flag, (_, number) in opened.items()}
    for flag, number in counts.items():
        need(type(flags.get(flag)) is int and flags[flag] >= 1 and number in (None, flags[flag]), f"{what} has {flag} {flags.get(flag, 0)} times")


def check_command(key, arguments, out, folder):
    """The whole command after the name of the step. Returns how often each flag occurs."""
    found = values_of(arguments)
    flags = {flag: len(values) for flag, values in sorted(found.items())}
    check_flags(key, flags)
    for flag, values in command_of(key, out, folder).items():
        need(found[flag] == values, f"{key[1]} of {key[0]} has other values of {flag}")
    for flag, (form, _) in open_of(key).items():
        need(all(re.fullmatch(form, value or "") for value in found[flag]) and len({value.partition("=")[0] for value in found[flag]}) == len(found[flag]),
             f"{key[1]} of {key[0]} has a strange or repeated value of {flag}")
    return flags


def commands_of(graph):
    """The commands of an action graph by owner and kind. No command may read its arguments from a file."""
    owners, found = {item["id"]: item["label"] for item in graph["targets"]}, {}
    for action in graph["actions"]:
        need(not any(argument.startswith("@") for argument in action.get("arguments", ())), "a command of the graph reads its arguments from a file")
        found.setdefault((owners[action["targetId"]], action["mnemonic"]), []).append(action.get("arguments", []))
    need(not any(str(item.get("label", "")).endswith(".verdict.axioms") for item in graph.get("pathFragments", ())), "the verdict declares a list of axioms")
    return found


def evidence(log, graph, server, arm, revision, tree, rattle, run):
    """Check one build and return its record. `log` is the text of the execution log, `graph` the action graph of the whole
    server with command lines, `server` the installed file and `run` the id and attempt of the run that built it."""
    entries, commands = {}, commands_of(graph)
    cached = 0
    for entry in spawns(log):
        owner = entry.get("targetLabel", "")
        if not owner.startswith(("//", "@@fang")):
            cached += bool(entry.get("cacheHit"))
            continue
        key = owner, entry.get("mnemonic")
        need(key in ACTIONS, f"the build ran {key[1]} of {owner}, which this harness does not know")
        need(key not in entries, f"the build ran {key[1]} of {owner} twice")
        entries[key] = entry
    need(set(entries) == set(ACTIONS), f"the log does not hold every action of Fang and of the server: {sorted(set(ACTIONS) - set(entries))}")
    rows, made, compilers, sources = [], {}, set(), {}
    for (owner, mnemonic), outputs in ACTIONS.items():
        entry, what = entries[owner, mnemonic], f"{mnemonic} of {owner}"
        # The log states each of these fields for every action, so a missing one is no good sign either.
        need(entry["cacheHit"] is False and entry["runner"] and not re.search("cache|remote", entry["runner"]), f"{what} came from a cache")
        need(type(entry["exitCode"]) is int and entry["exitCode"] == 0 and entry["status"] == "", f"{what} did not end well")
        need(sorted(Path(path).name for path in entry["listedOutputs"]) == sorted(outputs), f"{what} makes other files: {entry['listedOutputs']}")
        arguments = entry["commandArgs"]
        need(commands.get((owner, mnemonic), []).count(arguments) == 1, f"{what} ran a command that is not the graph's")
        folder = str(Path(entry["listedOutputs"][0]).parent)
        files = {file["path"]: file for file in entry["actualOutputs"]}
        kept = {name: image(files[f"{folder}/{name}"]) for name in outputs if not name.endswith(".cache")}
        made.update({f"{folder}/{name}": value for name, value in kept.items()})
        inputs = {file["path"]: file for file in entry["inputs"]}
        need(entry["environmentVariables"] == ([] if mnemonic == "RattlePublish" else ENVIRONMENT), f"{what} ran in another environment")
        if mnemonic == "RattlePublish":
            need(arguments[:4] == ["/bin/bash", "-c", PUBLISH, ""] and arguments[4:] == [f"{folder}/stream_server.verdict", f"{folder}/stream_server"],
                 "the server is not published by a copy of its verdict")
            flags = {}
        else:
            command = mnemonic.removeprefix("Rattle").lower()
            out = arguments[0].removesuffix("/" + COMPILER)
            need(re.fullmatch(r"bazel-out/[\w-]+/bin", out) and arguments[1] == command, f"{what} is not the compiler's {command} command")
            flags = check_command((owner, mnemonic), arguments[2:], out, folder)
            named = {value for values in command_of((owner, mnemonic), out, folder).values() for value in values if value.startswith(out)}
            # The log names the files of a directory, such as the checked logic, and not the directory.
            there = set(inputs) | {str(Path(path).parent) for path in inputs}
            missing = {arguments[0], *named} - there - {f"{folder}/{name}" for name in outputs}
            need(not missing, f"{what} does not have among its inputs what its command names: {sorted(Path(path).name for path in missing)}")
            compilers.add(tuple(sorted(image(inputs[arguments[0]]).items())))
        sources.update({path: image(file)["sha256"] for path, file in inputs.items() if path.startswith(("external/fang+/", "stream/"))})
        rows.append(dict(owner=owner, mnemonic=mnemonic, runner=entry["runner"], outputs=kept, flags=flags, arguments=len(arguments),
                         arguments_sha256=hashlib.sha256("\0".join(arguments).encode()).hexdigest()))
    # What one of these actions read of another is what that one made in this build, and it read exactly the files that it needs.
    for (owner, mnemonic), entry in entries.items():
        read = {Path(file["path"]).name for file in entry["inputs"] if file["path"] in made}
        need(read == READS.get((owner, mnemonic), set()), f"{mnemonic} of {owner} read {sorted(read)} of what this build made")
        for file in entry["inputs"]:
            need(file["path"] not in made or image(file) == made[file["path"]], f"{mnemonic} of {owner} read another {Path(file['path']).name} than this build made")
    need(len(compilers) == 1, "the actions did not run one compiler")
    need(server.is_file() and not server.is_symlink(), "the installed server is not a plain file")
    installed = dict(bytes=server.stat().st_size, sha256=hashlib.sha256(server.read_bytes()).hexdigest())
    starts = [entry["metrics"]["startTime"] for entry in entries.values()]
    record = dict(
        arm=arm, run=run, revision=revision, tree=tree, rattle_commit=rattle, compiler=dict(next(iter(compilers))), library_actions_from_a_cache=cached,
        log_sha256=hashlib.sha256(log.encode()).hexdigest(), started=min(starts), last_started=max(starts), actions=rows, server=installed,
        sources=dict(count=len(sources), sha256=hashlib.sha256(json.dumps(sorted(sources.items())).encode()).hexdigest()))
    check_record(record, arm)
    return record


KEYS = {"arm", "run", "revision", "tree", "rattle_commit", "compiler", "library_actions_from_a_cache", "log_sha256", "started", "last_started", "actions", "server", "sources"}


def is_image(value):
    return (isinstance(value, dict) and set(value) == {"bytes", "sha256"} and type(value["bytes"]) is int and value["bytes"] >= 0
            and type(value["sha256"]) is str and bool(HASH.fullmatch(value["sha256"])))


def check_record(record, arm):
    """Check a record by itself, when it is made and again in every replay."""
    need(isinstance(record, dict) and set(record) == KEYS and record["arm"] == arm, f"the evidence of the build {arm} is missing or malformed")
    need(all(COMMIT.fullmatch(str(record[name])) for name in ("revision", "tree", "rattle_commit")), f"{arm} does not name its commits")
    need(all(HASH.fullmatch(str(value)) for value in (record["log_sha256"], record["sources"]["sha256"])) and record["sources"]["count"] > 0, f"{arm} has no hash of its log or sources")
    need(all(re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z", str(record[name])) for name in ("started", "last_started")), f"{arm} does not say when it ran")
    need(is_image(record["compiler"]) and record["compiler"]["bytes"] > 0, f"{arm} does not name its compiler")
    need(is_image(record["server"]) and record["server"]["bytes"] > 0, f"{arm} does not name its server")
    rows = record["actions"]
    need([(row["owner"], row["mnemonic"]) for row in rows] == list(ACTIONS), f"{arm} does not hold every action of Fang and of the server once")
    found = {}
    for row in rows:
        outputs = ACTIONS[row["owner"], row["mnemonic"]]
        need(set(row) == {"owner", "mnemonic", "runner", "outputs", "flags", "arguments", "arguments_sha256"}, f"{arm} has a malformed action")
        need(list(row["outputs"]) == [name for name in outputs if not name.endswith(".cache")] and all(map(is_image, row["outputs"].values())),
             f"{arm} does not name what {row['mnemonic']} of {row['owner']} made")
        need(HASH.fullmatch(str(row["arguments_sha256"])) and type(row["arguments"]) is int and not re.search("cache|remote", str(row["runner"] or "cache")),
             f"{arm} does not show that {row['mnemonic']} of {row['owner']} ran")
        if row["mnemonic"] != "RattlePublish":
            check_flags((row["owner"], row["mnemonic"]), row["flags"])
        found.update(row["outputs"])
    need(found["stream_server.verdict"] == found["stream_server"] == record["server"], f"the server of {arm} is not the one that its verdict proved")


def check_records(records, metadata):
    """The four builds are those of this run's commits and executables, and none is a copy of another."""
    need(isinstance(records, dict) and set(records) == set(ARMS), "the evidence of the four builds is not there")
    for arm, record in records.items():
        build = arm.partition("-")[0]
        check_record(record, arm)
        need(record["run"] == metadata["run"], f"{arm} was built in another run")
        need(record["revision"] == metadata["revisions"][build] and record["rattle_commit"] == metadata["rattle_commit"], f"{arm} was built from another commit")
        need(record["server"] == metadata["binaries"][arm], f"{arm} is not the server that its build made")
        need(record["compiler"] == records["base-1"]["compiler"], "the builds did not have one compiler")
        first = records[f"{build}-1"]
        need(all(record[name] == first[name] for name in ("tree", "sources")), f"the two builds of the {build} commit had other sources")
        need([row["arguments_sha256"] for row in record["actions"]] == [row["arguments_sha256"] for row in first["actions"]], f"the two builds of the {build} commit ran other commands")
    need(len({record["log_sha256"] for record in records.values()}) == len({record["started"] for record in records.values()}) == len(ARMS), "one build is a copy of another")
    # They ran one after another in this order.
    need(all(records[before]["last_started"] < records[after]["started"] for before, after in zip(ARMS, ARMS[1:])), "the builds did not run one after another")


def record_name(arm):
    return f"build-{arm}.json"


def sentence(record):
    return (f"tree `{record['tree']}`, {len(record['actions'])} actions of Fang and of the server ran and none came from a cache, "
            f"verdict with -O3 and --no-fallback, no axiom; log `{record['log_sha256']}`, compiler `{record['compiler']['sha256']}`")


def main(arguments=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log", type=Path, required=True, help="bazel build --execution_log_json_file")
    parser.add_argument("--graph", type=Path, required=True, help="bazel aquery --output=jsonproto with command lines, of the server and all below it")
    parser.add_argument("--server", type=Path, required=True, help="the installed executable")
    parser.add_argument("--arm", choices=ARMS, required=True)
    for name in ("--revision", "--tree", "--rattle-commit", "--run-id", "--run-attempt"):
        parser.add_argument(name, required=True)
    parser.add_argument("--output", type=Path, required=True, help="the directory of the results")
    args = parser.parse_args(arguments)
    try:
        record = evidence(args.log.read_text(), json.loads(args.graph.read_text()), args.server, args.arm, args.revision, args.tree, args.rattle_commit,
                          dict(id=args.run_id, attempt=args.run_attempt))
        with (args.output / record_name(args.arm)).open("x") as file:
            print(json.dumps(record, indent=1), file=file)
    except (OSError, KeyError, TypeError, ValueError, IndexError) as error:
        print(f"the build {args.arm} is refused: {error if isinstance(error, Refused) else repr(error)}", file=sys.stderr)
        return 1
    print(f"{args.arm}: {sentence(record)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
