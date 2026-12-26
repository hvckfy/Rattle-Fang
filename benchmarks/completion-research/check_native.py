#!/usr/bin/env python3
"""Bind a live hosted no-fallback O3 research verdict to the published binary.
This is scoped build evidence, not a replacement for #531's proof gates.
"""
import argparse
import hashlib
import json
import re
from pathlib import Path
import stat


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


# These are the only exceptions to the all-action forbidden flag policy.
# Exact upstream rules/BUILD files at Rattle 3237c1496bb7566637d2bacf51c67d8c984d4e56,
# verified against both archived #528 build-only graph projections.
# Slicing and omitted std modules are upstream's fixed library proof model,
# not a waiver for the fixture or Fang. The strict whole-program verdict
# type-checks reached code and cannot use an omitted unproved function.
STANDARD_MODULES = {
    "core": ("any-outline-unproved", "mem-unproved", "object-unproved",
             "slice-disjoint-unproved"),
    "alloc": ("alloc-unproved", "object-unproved", "vec-unproved"),
    "std": ("error-unproved", "object-unproved", "rc-object-counts-unproved",
            "string-unproved", "sync-arc-object-counts-unproved"),
    "access": (), "global": (), "heap": (), "os": (),
}
FORBIDDEN = {"--fallback", "--axiom", "--axioms", "--axiom-ledger",
             "--unproved", "--unproved-module", "--sliced", "--only",
             "--trial", "--no-callees"}
STANDARD_ARG_FLAGS = {"--crate-name", "--library-crates", "--threads", "--output",
                      "--checked-logic", "--logic-hashes", "--logic", "--max-type-depth",
                      "--interface", "--codegen-interface", "--contracts", "--antt", "--spec",
                      "--untracked", "--unproved-module", "--tests", "--sliced"}
STANDARD_OWNERS = {
    f"@@rattle+//library/{crate}:{crate}{suffix}": (crate, bool(suffix))
    for crate in STANDARD_MODULES for suffix in ("", ".tests")
}


def command(action):
    # Aquery was asked for parameter-file contents. Inspect them as argv, not
    # only the visible @file token; reject detached/duplicate/cyclic references.
    params = {}
    for item in action.get("paramFiles", []):
        name = item["execPath"]
        require(name not in params, "duplicate research parameter file")
        params[name] = item["arguments"]
    seen = set()
    def expand(words, active):
        for word in words:
            if word.startswith("@"):
                name = word[1:]
                require(name in params and name not in active and name not in seen,
                        "unresolved or repeated research parameter file")
                seen.add(name)
                yield from expand(params[name], active | {name})
            else:
                yield word
    words = list(expand(action.get("arguments", []), set()))
    require(seen == set(params), "unreferenced research parameter file")
    return words


def one_value(words, flag):
    if words.count(flag) != 1 or any(w.startswith(flag + "=") for w in words):
        return None
    index = words.index(flag) + 1
    return words[index] if index < len(words) else None


def proof_flags(actions, targets, action_paths, input_paths, makers, diagnostic):
    standard_seen = set()
    summary = {"graph_actions": len(actions), "rattle_actions": 0,
               "standard_proof_roles": [], "approved_upstream_slice_actions": 0,
               "approved_upstream_module_actions": 0}
    for action in actions:
        mnemonic = action.get("mnemonic", "")
        if not mnemonic.startswith("Rattle"):
            continue
        summary["rattle_actions"] += 1
        owner = targets[int(action["targetId"])]
        known = STANDARD_OWNERS.get(owner)
        flags = []
        standard = known is not None and mnemonic in ("RattleTheorem", "RattleTyping")
        # No raw argv, labels, output paths, or unknown flag values are ever
        # retained. A fixed reason and known flag/count make failures diagnosable.
        def refuse(reason):
            category = owner if known is not None else (
                "fixture" if owner == "//:server" else "other")
            summary["refusal"] = {
                "category": category,
                "action_kind": mnemonic if mnemonic in
                ("RattleTheorem", "RattleTyping", "RattleVerdict",
                 "RattleBodies", "RattleContracts", "RattleInterface",
                 "RattleLogic", "RattleObject", "RattlePublish",
                 "RattleMir", "RattleTestList") else "other",
                "forbidden_flag_counts": {flag: flags.count(flag) for flag in sorted(set(flags))},
                "reason": reason,
            }
            diagnostic.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
            raise ValueError("unapproved proof flag in research graph: " + reason)

        try:
            words = command(action)
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
            refuse("malformed research parameter file or argv")
        flags = [w.split("=", 1)[0] for w in words
                 if w.split("=", 1)[0] in FORBIDDEN]
        if not standard:
            if flags:
                refuse("outside pinned standard proof role")
            continue

        if any(w.startswith("-") and w not in STANDARD_ARG_FLAGS for w in words):
            refuse("unexpected standard proof option")
        crate, tests = known
        step = "theorem" if mnemonic == "RattleTheorem" else "typing"
        suffixes = (".tests.theorem", ".tests.linked-theorem") if tests else ("." + step,)
        output = one_value(words, "--output")
        # Exact canonical repository component -- no aliases or prefix match.
        match = re.fullmatch(r"bazel-out/([A-Za-z0-9._-]+)/bin/external/rattle[+]/library/"
                             + re.escape(crate) + "/" + re.escape(crate)
                             + "(" + "|".join(re.escape(suffix) for suffix in suffixes) + ")",
                             output or "")
        if (match is None or tests and step != "theorem" or len(words) < 2 or
                words[0] != f"bazel-out/{match.group(1)}/bin/external/rattle+/rattle" or
                words[1] != step or one_value(words, "--crate-name") != crate or
                words.count("--tests") != int(tests) or
                any(w.startswith("--tests=") for w in words)):
            refuse("wrong pinned standard command or role")
        role = (crate, match.group(2))
        if role in standard_seen:
            refuse("duplicate pinned standard proof role")
        standard_seen.add(role)
        # Match the command to the uniquely produced standard proof and cache.
        if (len(action.get("outputIds", [])) != 2 or
                action_paths(action) != {output, output + ".cache"} or
                any(makers(name) != [action] for name in (output, output + ".cache"))):
            refuse("wrong pinned standard proof outputs")
        if step == "theorem":
            root = f"external/rattle+/library/{crate}/src/lib.rt"
            if words[-2:] != ["--untracked", root] or root not in input_paths(action):
                refuse("wrong pinned standard theorem source")
        else:
            theorem = output.removesuffix(".typing") + ".theorem"
            if words.count(theorem) != 1 or theorem not in input_paths(action):
                refuse("wrong pinned standard typing input")

        # An upstream ordinary theorem/typing has exactly one --sliced.
        # Its unsliced test theorem(s) have none. Only the theorem receives
        # exactly the ordered module list from that crate's pinned BUILD.
        modules = STANDARD_MODULES[crate] if step == "theorem" else ()
        wanted = (["--unproved-module"] * len(modules)
                  + ([] if tests else ["--sliced"]))
        values = [words[i + 1] if i + 1 < len(words) else None
                  for i, word in enumerate(words) if word == "--unproved-module"]
        if (flags != wanted or tuple(values) != modules or
                any(w.split("=", 1)[0] in FORBIDDEN and "=" in w for w in words)):
            refuse("wrong exact pinned standard proof flags")
        if not tests and ((step == "theorem" and words[-3] != "--sliced") or
                          (step == "typing" and words[-1] != "--sliced")):
            refuse("wrong pinned slicing position")
        summary["standard_proof_roles"].append(crate + match.group(2))
        summary["approved_upstream_slice_actions"] += int(not tests)
        summary["approved_upstream_module_actions"] += int(bool(modules))
    summary["standard_proof_roles"].sort()
    diagnostic.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--graph", type=Path, required=True)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--record", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--role", choices=("legacy", "owned"), required=True)
    args = parser.parse_args()
    graph = json.loads(args.graph.read_bytes())
    targets = {int(t["id"]): t["label"] for t in graph["targets"]}
    frags = {int(f["id"]): f for f in graph["pathFragments"]}
    artifacts = {int(a["id"]): int(a["pathFragmentId"]) for a in graph["artifacts"]}
    sets = {int(d["id"]): d for d in graph["depSetOfFiles"]}
    require(len(targets) == len(graph["targets"]) and len(frags) == len(graph["pathFragments"]) and
            len(artifacts) == len(graph["artifacts"]) and len(sets) == len(graph["depSetOfFiles"]),
            "duplicate action-graph IDs")

    def path(fragment):
        item = frags[fragment]
        label = item["label"]
        parent = int(item.get("parentId", 0))
        return f"{path(parent)}/{label}" if parent else label

    def files(action):
        found, seen = set(), set()
        def visit(dep):
            if dep in seen:
                return
            seen.add(dep)
            item = sets[dep]
            found.update(map(int, item.get("directArtifactIds", [])))
            for child in item.get("transitiveDepSetIds", []):
                visit(int(child))
        for dep in action.get("inputDepSetIds", []):
            visit(int(dep))
        return found

    def outputs(action):
        return list(map(int, action.get("outputIds", [])))

    def owns(action):
        return targets[int(action["targetId"])] == "//:server"

    by_path = {}
    for aid, fragment in artifacts.items():
        by_path.setdefault(path(fragment), []).append(aid)
    def single_path(name):
        ids = by_path.get(name, [])
        require(len(ids) == 1, "missing or ambiguous exact path")
        return ids[0]

    actions = graph["actions"]
    def makers(artifact):
        return [action for action in actions if artifact in outputs(action)]

    def step_for_output(artifact, mnemonic, compiler_step, output_name):
        producers = makers(artifact)
        require(len(producers) == 1, "missing or competing producer of fixture " + compiler_step)
        action = producers[0]
        require(owns(action) and action.get("mnemonic") == mnemonic,
                "wrong owner or action kind for fixture " + compiler_step)
        words = command(action)
        require(len(words) >= 2 and Path(words[0]).name == "rattle" and words[1] == compiler_step and
                words.count("--output") == 1 and
                words[words.index("--output") + 1] == output_name,
                "wrong command or declared output for fixture " + compiler_step)
        return action

    def output_paths(action):
        return {path(artifacts[a]) for a in outputs(action)}

    def input_paths(action):
        return {path(artifacts[a]) for a in files(action)}

    def makers_of_path(name):
        ids = by_path.get(name, [])
        return makers(ids[0]) if len(ids) == 1 else []

    # Store only a bounded structural diagnostic; the original graph may
    # contain arbitrary command/environment strings and is not published.
    flag_summary = proof_flags(actions, targets, output_paths, input_paths,
                               makers_of_path, args.record.with_suffix(".flags.json"))
    verdicts = [x for x in actions if owns(x) and x.get("mnemonic") == "RattleVerdict"]
    require(len(verdicts) == 1, "expected exactly one research verdict")
    verdict = verdicts[0]
    words = command(verdict)
    require(len(words) >= 2 and Path(words[0]).name == "rattle" and words[1] == "verdict",
            "research action is not the pinned compiler verdict command")
    require(words.count("-O3") == 1, "research verdict does not use O3")
    require(not any(w.split("=", 1)[0] in {"--baseline", "--whole-program", "--profile", "--fuel", "--tests", "--if-io-tests"}
                    for w in words), "unapproved root verdict mode")
    require(not any(str(f.get("label", "")).endswith(".verdict.axioms") for f in graph["pathFragments"]),
            "graph declares a verdict axiom ledger")
    require(words.count("--no-fallback") == 1 and not any(w.startswith("--no-fallback=") for w in words),
            "research verdict does not require the no-fallback proof")
    require(words.count("--output") == 1, "ambiguous verdict output")
    name = words[words.index("--output") + 1]
    require(name.startswith("bazel-out/") and name.endswith("/bin/server.verdict"),
            "unexpected research verdict path")
    require(".." not in Path(name).parts and not Path(name).is_absolute(), "unexpected verdict traversal")
    name = Path(name)
    program = name.with_suffix("")
    proof_id, executable_id = single_path(name.as_posix()), single_path(program.as_posix())
    require(proof_id in outputs(verdict) and makers(proof_id) == [verdict],
            "verdict does not uniquely produce its declared path")

    # Exact pinned rules.bzl/proofs.bzl source bindings. A program's
    # verdict does not read the root source directly: its own RattleBodies
    # uses _run_source_step and the RattleTheorem uses _run_crate_step,
    # then _verdict/prove_and_compile consume the exact .rtb and theorem.
    root_name = "server.rt"
    root_id = single_path(root_name)
    require(not makers(root_id), "fixture source is not an original input")
    fixture = args.workspace / root_name
    require(stat.S_ISREG(fixture.lstat().st_mode) and not fixture.is_symlink(),
            "fixture source is not a plain file")
    body_name = program.with_suffix(".rtb").as_posix()
    theorem_name = program.with_suffix(".theorem").as_posix()
    body_id = single_path(body_name)
    theorem_id = single_path(theorem_name)
    body = step_for_output(body_id, "RattleBodies", "bodies", body_name)
    theorem = step_for_output(theorem_id, "RattleTheorem", "theorem", theorem_name)
    for action in (body, theorem):
        args_of_step = command(action)
        inputs_of_step = files(action)
        require(root_id in inputs_of_step and args_of_step.count(root_name) == 1 and args_of_step[-1] == root_name,
                "fixture root is missing from source action input or command")
        own_sources = {a for a in inputs_of_step
                       if path(artifacts[a]).endswith(".rt") and
                       not path(artifacts[a]).startswith(("external/", "bazel-out/"))}
        require(own_sources == {root_id}, "source action reads an unexpected own Rattle source")
    verdict_inputs = files(verdict)
    require({body_id, theorem_id} <= verdict_inputs, "verdict misses the exact fixture body or theorem artifact")
    require(words.count(body_name) == 1 and words.index(body_name) > 0 and
            words[words.index(body_name) - 1] == "--bodies",
            "verdict does not name its fixture body as a body")
    require(words.count(theorem_name) == 1 and words[-1] == theorem_name,
            "verdict does not name its own fixture theorem in the final position")

    require(not any(path(artifacts[a]).endswith(".axioms") for a in outputs(verdict)),
            "declared research axiom ledger")
    publishers = [x for x in actions if executable_id in outputs(x)]
    require(len(publishers) == 1 and owns(publishers[0]) and publishers[0].get("mnemonic") == "RattlePublish",
            "research executable publication has ambiguous owner or kind")
    publisher = publishers[0]
    require(files(publisher) == {proof_id}, "research binary publication reads more or less than the exact verdict")
    require(outputs(publisher) == [executable_id], "research publication output mismatch")
    require(publisher.get("arguments") == ["/bin/bash", "-c", 'cp "$1" "$2"', "", name.as_posix(), program.as_posix()],
            "unexpected research publication command")

    proved, executable = args.workspace / name, args.workspace / program
    for p in (proved, executable):
        require(stat.S_ISREG(p.lstat().st_mode) and not p.is_symlink() and p.stat().st_size > 0,
                "verdict or native executable is empty or nonregular")
    require(bool(executable.stat().st_mode & stat.S_IXUSR), "native binary not executable")
    require(proved.stat().st_size == executable.stat().st_size and digest(proved) == digest(executable),
            "published executable differs from the verdict")
    with proved.open("rb") as a, executable.open("rb") as b:
        while True:
            x, y = a.read(1 << 20), b.read(1 << 20)
            require(x == y, "native publication byte inequality")
            if not x:
                break
    ledger = proved.with_name(proved.name + ".axioms")
    require(not ledger.exists() or (not ledger.is_symlink() and ledger.is_file() and ledger.stat().st_size == 0),
            "nonempty/unexpected axiom ledger")
    args.record.write_text(json.dumps({
        "role": args.role, "revision": args.revision, "graph_sha256": digest(args.graph),
        "native_sha256": digest(executable), "native_bytes": executable.stat().st_size,
        "verdict_sha256": digest(proved), "no_fallback": True, "byte_equal": True,
        "declared_axiom_ledger": False, "verdict_id": proof_id, "published_id": executable_id,
        "fixture_sha256": digest(fixture),
        "fixture_source_id": root_id, "fixture_bodies_id": body_id,
        "fixture_theorem_id": theorem_id, "fixture_root_to_verdict_bound": True,
        "upstream_proof_flags": flag_summary,
        "build_rule_sha256": digest(args.workspace / "BUILD.bazel"),
    }, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
