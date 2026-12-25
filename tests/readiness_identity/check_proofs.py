"""Hosted-only rejection controls for the production HTTP/1 readiness identity helpers.

Do not infer a semantics failure from a failed build alone. All edits are
isolated in one temporary source snapshot of the exact checked-out commit.
"""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile


ROOT = Path(__file__).resolve().parents[2]
BOUNDS = Path("src/pool/identity.rt")
INPUTS = (".bazelversion", "BUILD.bazel", "MODULE.bazel", "src", "proofs", "specs")
CASES = (
    ("advance", "if turn == EXHAUSTED { return turn; }",
     "if turn >= EXHAUSTED - 1 { return turn; }"),
    ("advance", "    turn + 1\n}", "    turn\n}"),
    ("pack", "if index >= MAX_SLOTS { return None; }",
     "if index >= MAX_SLOTS - 1 { return None; }"),
    ("pack", "if turn == EXHAUSTED { return None; }",
     "if turn >= EXHAUSTED - 1 { return None; }"),
    ("pack", "if deferred { 2147483648u64 }", "if deferred { 1073741824u64 }"),
    ("pack", "(turn as u128) * 4294967296", "(turn as u128) * 4294967295"),
    ("same_turn", "if current == EXHAUSTED { return false; }",
     "if current >= EXHAUSTED - 1 { return false; }"),
    ("same_turn", "    current == reported\n}", "    current <= reported\n}"),
)
EQUIVALENT = ("if index >= MAX_SLOTS { return None; }",
              "if MAX_SLOTS <= index { return None; }")


def build(directory, negative=False):
    # The default root build checks the shared library and the independent
    # crate-with-tests. For each planted defect, let both actions finish even
    # if one rejects it first. Positive controls keep the ordinary build.
    flags = ["--keep_going"] if negative else []
    command = [
        "bazel", "build", *flags,
        "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"],
        "--sandbox_default_allow_network=false", "--color=no", "--curses=no",
        "//:fang",
    ]
    completed = subprocess.run(
        command, cwd=directory, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True, timeout=1200,
    )
    print(completed.stdout, flush=True)
    return completed


def test(directory):
    command = [
        "bazel", "test",
        "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"],
        "--sandbox_default_allow_network=false", "--color=no", "--curses=no",
        "--nocache_test_results", "--test_output=all", "//:protocol_test",
    ]
    completed = subprocess.run(
        command, cwd=directory, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True, timeout=1200,
    )
    print(completed.stdout, flush=True)
    return completed


def replace_one(source, old, new):
    if old == new or source.count(old) != 1:
        raise AssertionError(f"mutation anchor {old!r} is not unique")
    return source.replace(old, new, 1)


def require_rejection(run, name):
    diagnostic = (
        r"^error: `pool-identity-" + re.escape(name) + r"`"
        + r" has goals that its tactic doesn't prove\n[ ]+--> src/pool/identity\.rt:([1-9]\d*):([1-9]\d*)$"
    )
    text = run.stdout
    errors = list(re.finditer(r"^error: .*", text, re.MULTILINE))
    matches = list(re.finditer(diagnostic, text, re.MULTILINE))
    if (run.returncode != 1 or not matches
            or [item.start() for item in matches] != [item.start() for item in errors]):
        raise AssertionError(f"no targeted production proof rejection for {name}")

    # The exact pinned Bazel/compiler output has two failing RattleTheorem
    # actions, each followed by its own diagnostic block and counted footer,
    # then one terminal build failure. Neither undelimited compiler output
    # nor a crash/other action can stand in for the genuine same-target error.
    action_errors = list(re.finditer(r"^ERROR: .*", text, re.MULTILINE))
    recognized = {item.start() for item in [*errors, *action_errors]}
    if (any(item.start() not in recognized for item in
            re.finditer(r"^[ \t]*error:", text, re.MULTILINE | re.IGNORECASE))
            or re.search(r"^[ \t]*(?:fatal(?:\s+error\b|:)|panic(?:ked)?\b|internal (?:compiler )?error\b"
                         r"|segmentation fault\b|killed\b|traceback \(most recent call last\):"
                         r"|thread .+ panicked at\b|exception in thread\b)",
                         text, re.MULTILINE | re.IGNORECASE)):
        raise AssertionError(f"unrelated compiler or fatal error for {name}")

    terminal = "ERROR: Build did NOT complete successfully"
    terminals = [item for item in action_errors if item.group() == terminal]
    if (len(terminals) != 1 or not action_errors or action_errors[-1] is not terminals[0]
            or text[terminals[0].end():].strip()):
        raise AssertionError(f"missing, repeated or nonfinal terminal build summary for {name}")

    owner_pattern = re.compile(
        r"^ERROR: .*Checking the theorem of (//:fang(?:\.tests)?) failed: "
        r"\(Exit 1\): rattle failed: error executing RattleTheorem command"
        r" \(from _library rule target \1\)(?: .*)?$"
    )
    footer_pattern = r"^found\b.*\berrors?$"
    owners = {}
    attributed = []
    attributed_footers = []
    for index, error in enumerate(action_errors[:-1]):
        owner = owner_pattern.fullmatch(error.group())
        if not owner:
            raise AssertionError(f"unrelated theorem/action rejection for {name}")
        tag = owner.group(1)
        if tag in owners:
            raise AssertionError(f"repeated theorem/action owner for {name}")
        segment = text[error.end():action_errors[index + 1].start()]
        found = list(re.finditer(diagnostic, segment, re.MULTILINE))
        footers = list(re.finditer(footer_pattern, segment, re.MULTILINE))
        if not found or len({item.groups() for item in found}) != len(found):
            raise AssertionError(f"missing or repeated exact owner diagnostic for {name}: {tag}")
        expected_footer = f"found {len(found)} " + ("error" if len(found) == 1 else "errors")
        if (len(footers) != 1 or footers[0].group() != expected_footer
                or footers[0].start() < found[-1].end()):
            raise AssertionError(f"missing, miscounted or misplaced diagnostic footer for {name}: {tag}")
        owners[tag] = len(found)
        attributed.extend(error.end() + item.start() for item in found)
        attributed_footers.append(error.end() + footers[0].start())

    if set(owners) != {"//:fang", "//:fang.tests"}:
        raise AssertionError(f"both production and test theorem must reject {name}: {sorted(owners)}")
    if (attributed != [item.start() for item in matches] or sum(owners.values()) != len(matches)
            or attributed_footers != [item.start() for item in
                                     re.finditer(footer_pattern, text, re.MULTILINE)]):
        raise AssertionError(f"compiler diagnostics or footers escaped recognized action attribution for {name}")


def diagnostic_controls():
    # Finite checker controls only. They never substitute for the actual
    # mutated compiler actions. Accept both owner orderings and independently
    # counted diagnostic blocks, not a global count or a build failure alone.
    method = "advance"
    error = ("error: `pool-identity-advance` has goals that its tactic doesn't prove\n"
             "  --> src/pool/identity.rt:10:1\n")
    other_locus = error.replace(":10:1", ":11:1")
    summary = "ERROR: Build did NOT complete successfully\n"

    def action(owner, body=error, footer="found 1 error\n"):
        return (f"ERROR: /tmp/fixture/BUILD.bazel:3:15: Checking the theorem of {owner} failed: "
                f"(Exit 1): rattle failed: error executing RattleTheorem command "
                f"(from _library rule target {owner}) fixture-executable\n" + body + footer)

    production = action("//:fang")
    tested = action("//:fang.tests")
    valid = production + tested + summary
    alternate = tested + production + summary
    counted = action("//:fang", error + other_locus, "found 2 errors\n") + tested + summary

    def completed(log, code=1):
        return subprocess.CompletedProcess(args=[], returncode=code, stdout=log)

    for good in (valid, alternate, counted):
        require_rejection(completed(good), method)
    bad = (
        ("wrong exit", valid, 0, "targeted production proof"),
        ("wrong source", valid.replace("src/pool/identity.rt", "src/unrelated.rt", 1), 1,
         "targeted production proof"),
        ("outside action", error + valid, 1, "escaped recognized"),
        ("unattributed footer", "found 1 error\n" + valid, 1, "escaped recognized"),
        ("after terminal", valid + error, 1, "terminal build summary"),
        ("action after terminal", production + summary + tested, 1, "terminal build summary"),
        ("missing terminal", production + tested, 1, "terminal build summary"),
        ("duplicate terminal", valid + summary, 1, "terminal build summary"),
        ("nonblank after terminal", valid + "INFO: unrelated trailing output\n", 1, "terminal build summary"),
        ("missing test owner", production + summary, 1, "both production and test"),
        ("missing production owner", tested + summary, 1, "both production and test"),
        ("duplicate owner", production + production + tested + summary, 1, "repeated theorem/action owner"),
        ("unrelated action", action("//:unrelated") + valid, 1, "unrelated theorem/action"),
        ("unrelated compiler diagnostic", valid.replace(error, "error: unexpected compiler diagnostic\n"
                                                         "  --> src/pool/identity.rt:10:1\n", 1),
         1, "targeted production proof"),
        ("unrelated capitalized diagnostic", "Error: unexpected compiler failure\n" + valid, 1,
         "unrelated compiler or fatal"),
        ("fatal inside action", production + "fatal: compiler crashed\n" + tested + summary,
         1, "unrelated compiler or fatal"),
        ("missing footer", action("//:fang", footer="") + tested + summary, 1, "diagnostic footer"),
        ("wrong footer", action("//:fang", footer="found 2 errors\n") + tested + summary, 1,
         "diagnostic footer"),
        ("duplicate footer", action("//:fang", footer="found 1 error\nfound 1 error\n") + tested + summary,
         1, "diagnostic footer"),
        ("diagnostic after footer", production + other_locus + tested + summary, 1, "diagnostic footer"),
        ("repeated diagnostic location", action("//:fang", error + error, "found 2 errors\n") + tested + summary,
         1, "repeated exact owner diagnostic"),
    )
    for label, log, code, reason in bad:
        try:
            require_rejection(completed(log, code), method)
        except AssertionError as rejected:
            if reason not in str(rejected):
                raise AssertionError("diagnostic fixture rejected for the wrong reason: " + label) from rejected
        else:
            raise AssertionError("diagnostic fixture accepted: " + label)
    require_rejection(completed(valid), method)
    print(f"{len(bad)} exact diagnostic-attribution defects refused; clean, reordered, counted and restored "
          "fixtures accepted (no compiler action run)", flush=True)

def indexed(items):
    result = {}
    for item in items:
        identifier = int(item["id"])
        if identifier in result:
            raise AssertionError("duplicate graph identifier")
        result[identifier] = item
    return result


def expand_args(action):
    params = {}
    for item in action.get("paramFiles", []):
        name = item["execPath"]
        if name in params:
            raise AssertionError("duplicate action parameter file")
        params[name] = item["arguments"]

    def expand(arguments, active):
        for arg in arguments:
            if arg.startswith("@"):
                name = arg[1:]
                if name not in params or name in active:
                    raise AssertionError("unresolved or cyclic action parameter file")
                yield from expand(params[name], active | {name})
            else:
                yield arg
    return list(expand(action["arguments"], set()))


# All claims use the same configured root, not merely a basename in an
# arbitrary dependency. The plain harness consumes the linked test theorem;
# Fang's ordinary typing separately consumes its shared production theorem.
CLAIMS = {
    "fang.theorem": ("//:fang", "RattleTheorem", "theorem", "fang", False),
    "fang.tests.theorem": ("//:fang.tests", "RattleTheorem", "theorem", "fang", True),
    "fang.tests.linked-theorem": ("//:fang.tests", "RattleTheorem", "theorem", "fang", True),
    "fang.typing": ("//:fang", "RattleTyping", "typing", "fang", False),
    "protocol_test_harness.theorem": ("//:protocol_test_harness", "RattleTheorem",
                                     "theorem", "protocol_test_harness", False),
    "protocol_test_harness.verdict": ("//:protocol_test_harness", "RattleVerdict",
                                     "verdict", "protocol_test_harness", False),
    "fang.tests.contracts": ("//:fang.tests", "RattleContracts", "contracts", "fang", True),
    "fang.contracts": ("//:fang", "RattleContracts", "contracts", "fang", False),
}

# The pinned prove_crate declares these three side files on the contracts
# action. Only a crate's own linked/shared theorem takes its .records and
# .below in addition to the contracts; a direct dependent takes .below
# but never those records. Layouts flow to transitive shared typing of
# dependents, not to these scalar theorem or native verdict commands.
CONTRACTS = ("fang.contracts", "fang.tests.contracts")
CONTRACT_SIDES = (".below", ".records", ".layouts")
CONTRACT_SPEC_PATHS = ("specs/Lib.antt", "specs/Framing.antt", "specs/HeadLines.antt",
                       "specs/StreamFrame.antt")
LOCAL_PROOF_PATHS = ("proofs/Lib.antt", "proofs/Framing.antt",
                     "proofs/HeadLines.antt", "proofs/Invariants.antt",
                     "proofs/StreamFrame.antt")
FANG_SOURCE_PATHS = ("src/lib.rt", "src/pool.rt", "src/readiness.rt", str(BOUNDS),
                     "src/protocol.rt", "src/protocol/head_lines.rt")


def local_antt_sources(name):
    """The pinned root's own named source selections, not its dependencies."""
    _, _, step, crate, _ = CLAIMS[name]
    if step == "contracts":
        return {"--antt": CONTRACT_SPEC_PATHS, "--spec": ()}
    if step == "theorem" and crate == "fang":
        return {"--antt": LOCAL_PROOF_PATHS,
                "--spec": CONTRACT_SPEC_PATHS if name == "fang.tests.theorem" else ()}
    return {"--antt": (), "--spec": ()}


LOCAL_READS = {
    "fang.theorem": ("fang.contracts", (".below", ".records")),
    "fang.tests.linked-theorem": ("fang.tests.contracts", (".below", ".records")),
    "protocol_test_harness.theorem": ("fang.tests.contracts", (".below",)),
}


def check_graph_data(graph):
    targets = indexed(graph["targets"])
    fragments = indexed(graph["pathFragments"])
    artifacts = indexed(graph["artifacts"])
    sets = indexed(graph["depSetOfFiles"])

    def artifact_path(identifier):
        fragment = int(artifacts[int(identifier)]["pathFragmentId"])
        parts, seen = [], set()
        while fragment:
            if fragment in seen:
                raise AssertionError("cyclic graph path")
            seen.add(fragment)
            item = fragments[fragment]
            parts.append(item["label"])
            fragment = int(item.get("parentId", 0))
        return "/".join(reversed(parts))

    def input_ids(action):
        seen, pending, result = set(), list(action.get("inputDepSetIds", [])), set()
        while pending:
            identifier = int(pending.pop())
            if identifier in seen:
                continue
            seen.add(identifier)
            group = sets[identifier]
            result.update(int(value) for value in group.get("directArtifactIds", []))
            pending.extend(group.get("transitiveDepSetIds", []))
        return result

    # Resolve exact producer identities including the side outputs. A
    # similarly named artifact in an unrelated configuration is not evidence.
    all_claimed = tuple(CLAIMS) + tuple(
        name + side for name in CONTRACTS for side in CONTRACT_SIDES)
    selected = {name: [] for name in all_claimed}
    path_ids = {}
    produced_by = {}
    for value in artifacts:
        path_ids.setdefault(artifact_path(value), []).append(value)
    for action in graph["actions"]:
        for raw_id in action.get("outputIds", []):
            identifier = int(raw_id)
            path = artifact_path(identifier)
            produced_by.setdefault(identifier, []).append(action)
            name = Path(path).name
            if name in selected:
                selected[name].append((action, identifier, path))
    if any(len(entries) != 1 for entries in selected.values()):
        raise AssertionError("missing or competing exact proof output")
    selected = {name: entries[0] for name, entries in selected.items()}
    for name, (_, identifier, path) in selected.items():
        if path_ids[path] != [identifier] or len(produced_by[identifier]) != 1:
            raise AssertionError("ambiguous selected artifact identity " + name)
    directory = Path(selected["protocol_test_harness.verdict"][2]).parent
    if (len(directory.parts) != 3 or directory.parts[0] != "bazel-out"
            or directory.parts[-1] != "bin" or not re.fullmatch(r"[A-Za-z0-9._+~-]+", directory.parts[1])):
        raise AssertionError("unexpected proof configuration output directory")
    if any(Path(path).name == "protocol_test_harness.verdict.axioms"
           for path in path_ids):
        raise AssertionError("unexpected declared native protocol axiom ledger")

    def required_values(argv, flag):
        if any(arg.startswith(flag + "=") for arg in argv):
            raise AssertionError("malformed proof flag " + flag)
        values = []
        for offset, arg in enumerate(argv):
            if arg == flag:
                if offset + 1 >= len(argv) or argv[offset + 1].startswith("--"):
                    raise AssertionError("missing flag value " + flag)
                values.append(argv[offset + 1])
        return values

    def flag_value(argv, flag):
        values = required_values(argv, flag)
        if len(values) != 1:
            raise AssertionError("missing or repeated proof flag " + flag)
        return values[0]

    def reject_selector(argv, flag):
        if any(arg == flag or arg.startswith(flag + "=") for arg in argv):
            raise AssertionError("unexpected proof selector " + flag)

    def exact_input(action, path, source=False):
        identifiers = path_ids.get(path, [])
        if len(identifiers) != 1:
            raise AssertionError("missing or competing artifact identity " + path)
        identifier = identifiers[0]
        if identifier not in input_ids(action) or (source and produced_by.get(identifier)):
            raise AssertionError("missing declared input or manufactured source " + path)
        return identifier


    def require_produced_input(consumer, producer, argv):
        action, _, _ = selected[consumer]
        _, identifier, path = selected[producer]
        actual = {value for value in input_ids(action) if Path(artifact_path(value)).name == producer}
        named = [arg for arg in argv if Path(arg).name == producer]
        if actual != {identifier} or named != [path]:
            raise AssertionError("missing, competing or detached proof input " + producer)
        return path, identifier

    # The side artifact must come from the very same RattleContracts
    # action as its primary file, not just exist at a plausible path.
    for name in CONTRACTS:
        action, _, output = selected[name]
        for side in CONTRACT_SIDES:
            producer, _, path = selected[name + side]
            if producer is not action or path != output + side:
                raise AssertionError("detached own contracts side producer " + name + side)

    commands, command_inputs = {}, {}
    contract_output_offsets = {}
    compiler_identity, logic_identities = None, {}

    for name, (owner, mnemonic, step, crate, tests) in CLAIMS.items():
        action, _, output = selected[name]
        if (targets[int(action["targetId"])]["label"] != owner or action["mnemonic"] != mnemonic
                or output != str(directory / name)):
            raise AssertionError("wrong owner, mnemonic or relocated output " + name)
        outputs = [artifact_path(value) for value in action["outputIds"]]
        if outputs.count(output + ".cache") != 1 or any(path.endswith(".verdict.axioms") for path in outputs):
            raise AssertionError("missing proof cache output or unexpected declared axiom ledger")
        argv = expand_args(action)
        commands[name] = argv
        if len(argv) < 3 or argv[1] != step:
            raise AssertionError("missing or wrong proof command")
        executable = Path(argv[0])
        if (executable.name != "rattle" or executable.parent.parent != directory / "external"
                or not re.fullmatch(r"rattle(?:[+~][A-Za-z0-9._+~-]*)?", executable.parent.name)):
            raise AssertionError("unexpected pinned compiler path")
        actual_inputs = {str(executable): exact_input(action, str(executable))}
        identity = (str(executable), actual_inputs[str(executable)])
        if compiler_identity is None:
            compiler_identity = identity
        if identity != compiler_identity:
            raise AssertionError("selected actions disagree on the pinned compiler")

        if (flag_value(argv, "--crate-name") != crate or flag_value(argv, "--output") != output
                or argv.count("--tests") != int(tests) or any(arg.startswith("--tests=") for arg in argv)):
            raise AssertionError("wrong crate, output or test theorem selection")
        # A contracts producer's own exact output is not a contracts input.
        # Record only the single value position just validated by --output.
        # All other occurrences of that spelling remain subject to input checks.
        if name in CONTRACTS:
            contract_output_offsets[name] = argv.index("--output") + 1
        for selector in ("--unproved-module", "--unproved", "--if-io-tests", "--sliced", "--axiom", "--fallback"):
            reject_selector(argv, selector)
        if step == "verdict":
            if argv.count("--no-fallback") != 1 or any(arg.startswith("--no-fallback=") for arg in argv):
                raise AssertionError("native verdict did not use explicit no-fallback")
        else:
            reject_selector(argv, "--no-fallback")
        logic = executable.parent / "bazel"
        for flag, path in (
                ("--checked-logic", logic / ("checked_linux_logic" if step == "verdict" else "checked_logic")),
                ("--logic-hashes", logic / ("linux_logic.hashes" if step == "verdict" else "logic.hashes"))):
            if flag_value(argv, flag) != str(path):
                raise AssertionError("wrong checked logic or hash input " + flag)
            actual_inputs[str(path)] = exact_input(action, str(path))
            identity = (str(path), actual_inputs[str(path)])
            key = (step == "verdict", flag)
            if logic_identities.setdefault(key, identity) != identity:
                raise AssertionError("selected actions disagree on the checked logic")

        if step in ("contracts", "theorem") and crate == "fang":
            if flag_value(argv, "--untracked") != "src/lib.rt":
                raise AssertionError("wrong Fang proof or contracts root source")
            for path in FANG_SOURCE_PATHS:
                actual_inputs[path] = exact_input(action, path, source=True)
        elif step == "theorem":
            root = "external/" + executable.parent.name + "/bazel/harness/plain.rt"
            if flag_value(argv, "--untracked") != root:
                raise AssertionError("wrong plain harness source")
            actual_inputs[root] = exact_input(action, root, source=True)

        # The pinned root globs all local specs and proofs. Bind exactly the
        # named files of the current root to source artifact IDs, not just
        # Lib.antt. Contracts read all four specs; the three Fang theorem
        # actions read all five proofs. Only the nonlinked test theorem
        # additionally reads the four original specs, via --spec.
        expected = local_antt_sources(name)
        named_by_flag = {}
        local_ids = set()
        for flag, paths in expected.items():
            named = [Path(path).name + "=" + path for path in paths]
            supplied = required_values(argv, flag)
            if len(supplied) != len(named) or set(supplied) != set(named):
                raise AssertionError("wrong exact local AnTT source selection for " + name + " " + flag)
            named_by_flag.update((value, flag) for value in named)
            for path in paths:
                identifier = exact_input(action, path, source=True)
                actual_inputs[path] = identifier
                local_ids.add(identifier)

        def own_antt(path):
            return path.startswith(("proofs/", "specs/", "lemmas/")) and path.endswith(".antt")

        # Every own AnTT argument must carry the correct preceding selector;
        # a bare, unselected, duplicate or wrong-flag spelling is not evidence.
        seen_named = set()
        for offset, arg in enumerate(argv):
            if own_antt(arg):
                raise AssertionError("bare local AnTT source argument for " + name)
            _, separator, path = arg.partition("=")
            if separator and own_antt(path):
                flag = named_by_flag.get(arg)
                if (flag is None or offset == 0 or argv[offset - 1] != flag
                        or arg in seen_named):
                    raise AssertionError("bare, duplicate or incorrectly selected local AnTT source for " + name)
                seen_named.add(arg)
        declared_local = {identifier for identifier in input_ids(action)
                          if own_antt(artifact_path(identifier))}
        if seen_named != set(named_by_flag) or declared_local != local_ids:
            raise AssertionError("unselected or detached declared local AnTT source for " + name)
        command_inputs[name] = actual_inputs

    for consumer, producer in (("fang.typing", "fang.theorem"),
                               ("protocol_test_harness.verdict", "fang.tests.linked-theorem"),
                               ("protocol_test_harness.verdict", "protocol_test_harness.theorem")):
        path, identifier = require_produced_input(consumer, producer, commands[consumer])
        command_inputs[consumer][path] = identifier
    # Bind local contracts and their same-producer side inputs to the
    # actual shared/linked/harness consumer actions. All other selected
    # actions must not substitute a local contract. In particular the
    # nonlinked test theorem reads neither its own generated contracts
    # nor any of their side artifacts.
    for name, argv in commands.items():
        action, _, _ = selected[name]
        inputs = input_ids(action)
        expected = LOCAL_READS.get(name)
        contract_flags = required_values(argv, "--contracts")
        output_offset = contract_output_offsets.get(name)
        # The pinned crate step and shared typing name every .contracts
        # input with its own --contracts flag. Check both directions:
        # a detached value, another selector, or a declared but unselected
        # external contracts file cannot satisfy the argument/input chain.
        contract_args = [(offset, arg) for offset, arg in enumerate(argv)
                         if offset != output_offset and arg.endswith(".contracts")]
        if ([arg for _, arg in contract_args] != contract_flags
                or any(offset == 0 or argv[offset - 1] != "--contracts"
                       for offset, _ in contract_args)):
            raise AssertionError("bare or incorrectly selected contracts argument in " + name)
        if len(contract_flags) != len(set(contract_flags)):
            raise AssertionError("repeated --contracts value in " + name)
        selected_contract_ids = set()
        for path in contract_flags:
            identifier = exact_input(action, path)
            selected_contract_ids.add(identifier)
            if path in (str(directory / contract) for contract in CONTRACTS):
                continue
            # A named nonlocal contract can only be an actual contracts
            # output of a crate from the pinned standard library repository.
            # Do not authenticate that library's proof recursively here.
            repo = Path(argv[0]).parent.name
            external = directory / "external" / repo
            producers = produced_by.get(identifier, [])
            if (not path.startswith(str(external) + "/") or not path.endswith(".contracts")
                    or len(producers) != 1 or producers[0]["mnemonic"] != "RattleContracts"
                    or not targets[int(producers[0]["targetId"])]["label"].startswith("@@" + repo + "//")):
                raise AssertionError("unexpected external contracts producer for " + name)
            command_inputs[name][path] = identifier
        actual_contract_ids = {value for value in inputs
                               if artifact_path(value).endswith(".contracts")}
        if selected_contract_ids != actual_contract_ids:
            raise AssertionError("unselected or detached declared contracts input in " + name)
        for contract in CONTRACTS:
            for side in ("", *CONTRACT_SIDES):
                artifact_name = contract + side
                _, identifier, path = selected[artifact_name]
                actual = {value for value in inputs if Path(artifact_path(value)).name == artifact_name}
                named = [arg for offset, arg in enumerate(argv)
                         if offset != output_offset and Path(arg).name == artifact_name]
                needs_local = expected is not None and expected[0] == contract
                required = needs_local and (not side or side in expected[1])
                if actual != ({identifier} if required else set()):
                    raise AssertionError("missing, competing or unexpected local proof input "
                                         + artifact_name + " for " + name)
                if named != ([path] if required and not side else []):
                    raise AssertionError("missing, repeated or detached local proof argument "
                                         + artifact_name + " for " + name)
                if contract_flags.count(path) != int(required and not side):
                    raise AssertionError("wrong local --contracts selection for " + name)
                if required:
                    command_inputs[name][path] = identifier
    records = []
    for name, argv in commands.items():
        owner, mnemonic, step, crate, tests = CLAIMS[name]
        record = {"owner": owner, "mnemonic": mnemonic, "step": step, "crate": crate, "tests": tests,
                  "output": selected[name][2], "output_id": selected[name][1],
                  "argument_count": len(argv),
                  "expanded_arguments_sha256": hashlib.sha256(
                      json.dumps(argv, separators=(",", ":")).encode()).hexdigest(),
                  "actual_checked_input_paths_and_ids": command_inputs[name]}
        if name in CONTRACTS:
            record["same_producer_contract_side_outputs"] = {
                selected[name + side][2]: selected[name + side][1] for side in CONTRACT_SIDES
            }
        if name in ("fang.tests.theorem", "fang.tests.linked-theorem"):
            record["consumes_own_test_contracts"] = name == "fang.tests.linked-theorem"
        if step == "verdict":
            record.update(explicit_no_fallback=True, explicit_axioms=[], declared_axiom_ledger=False)
        records.append(record)
        print(json.dumps(record, sort_keys=True), flush=True)
    print("Native protocol verdict: explicit no fallback, no --axiom and no declared axiom ledger", flush=True)
    return records


def check_graph(path, report_path):
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    print("Raw action graph SHA256: " + digest, flush=True)
    records = check_graph_data(json.loads(raw))
    # Retain only validated relative paths, IDs, selected flags, hashes and
    # the exact association. Never upload the raw graph, argv, action env,
    # param files, filesystem paths outside the checked relative roots or
    # arbitrary process environment values.
    head, base = os.environ["FANG_PROOF_HEAD"], os.environ.get("FANG_PROOF_BASE", "")
    pin = os.environ["RATTLE_COMMIT"]
    if (not re.fullmatch(r"[0-9a-f]{40}", head)
            or (base and not re.fullmatch(r"[0-9a-f]{40}", base))
            or pin != "3237c1496bb7566637d2bacf51c67d8c984d4e56"):
        raise AssertionError("invalid pinned graph association")
    report = {"head_sha": head, "base_sha": base or None, "rattle_commit": pin,
              "bazel_version": "9.3.1", "raw_graph_sha256": digest, "checked_actions": records}
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def graph_fixture():
    # Finite checker controls, not evidence that Bazel emitted these actions.
    # Model the selected pinned actions, with shared artifact IDs, actual
    # paths, a parameter file and a transitive input dep-set.
    directory = "bazel-out/k8-fastbuild/bin/"
    compiler = directory + "external/rattle+/rattle"
    logic = directory + "external/rattle+/bazel/"
    graph = {"targets": [], "artifacts": [], "pathFragments": [], "depSetOfFiles": [], "actions": []}
    by_path = {}

    def artifact(path):
        if path not in by_path:
            identifier = len(graph["artifacts"]) + 1
            by_path[path] = identifier
            graph["artifacts"].append({"id": identifier, "pathFragmentId": identifier})
            graph["pathFragments"].append({"id": identifier, "label": path})
        return by_path[path]

    owner_ids = {}
    for name, (owner, mnemonic, step, crate, tests) in CLAIMS.items():
        if owner not in owner_ids:
            identifier = len(owner_ids) + 1
            owner_ids[owner] = identifier
            graph["targets"].append({"id": identifier, "label": owner})
        output = directory + name
        checked = logic + ("checked_linux_logic" if step == "verdict" else "checked_logic")
        hashes = logic + ("linux_logic.hashes" if step == "verdict" else "logic.hashes")
        args = [compiler, step, "--crate-name", crate, "--output", output,
                "--checked-logic", checked, "--logic-hashes", hashes]
        paths = [compiler, checked, hashes]
        if tests:
            args.append("--tests")
        if step == "theorem" and crate == "fang":
            for proof in LOCAL_PROOF_PATHS:
                args += ["--antt", Path(proof).name + "=" + proof]
                paths.append(proof)
            args += ["--untracked", "src/lib.rt"]
            paths += list(FANG_SOURCE_PATHS)
            if name == "fang.tests.theorem":
                for spec in CONTRACT_SPEC_PATHS:
                    args += ["--spec", Path(spec).name + "=" + spec]
                    paths.append(spec)
        elif step == "contracts":
            args += ["--untracked", "src/lib.rt"]
            paths += list(FANG_SOURCE_PATHS)
            for spec in CONTRACT_SPEC_PATHS:
                args += ["--antt", Path(spec).name + "=" + spec]
                paths.append(spec)
        elif step == "theorem":
            root = "external/rattle+/bazel/harness/plain.rt"
            args += ["--untracked", root]
            paths.append(root)
        elif step == "typing":
            paths.append(directory + "fang.theorem")
            args.append(paths[-1])
        elif step == "verdict":
            args.append("--no-fallback")
            consumed = [directory + "fang.tests.linked-theorem", directory + "protocol_test_harness.theorem"]
            paths += consumed
            args += consumed

        if step != "verdict":
            # A pinned standard-library contracts input is allowed but
            # cannot stand in for the required local contract or side files.
            external_contract = directory + "external/rattle+/library/std.contracts"
            args += ["--contracts", external_contract]
            paths.append(external_contract)
        if name in LOCAL_READS:
            contract, sides = LOCAL_READS[name]
            path = directory + contract
            args += ["--contracts", path]
            paths += [path] + [path + side for side in sides]
        outputs = [artifact(output), artifact(output + ".cache")]
        if name in CONTRACTS:
            outputs += [artifact(output + side) for side in CONTRACT_SIDES]
        dep_id = len(graph["depSetOfFiles"]) + 1
        graph["depSetOfFiles"].append({"id": dep_id, "directArtifactIds": [artifact(path) for path in paths[1:]]})
        graph["depSetOfFiles"].append({"id": dep_id + 1, "directArtifactIds": [artifact(paths[0])],
                                      "transitiveDepSetIds": [dep_id]})
        nominal = output + ".params"
        graph["actions"].append({"targetId": owner_ids[owner], "mnemonic": mnemonic,
                                 "outputIds": outputs,
                                 "inputDepSetIds": [dep_id + 1], "arguments": [compiler, "@" + nominal],
                                 "paramFiles": [{"execPath": nominal, "arguments": args[1:]}]})
    standard_owner = len(owner_ids) + 1
    graph["targets"].append({"id": standard_owner, "label": "@@rattle+//library:std"})
    graph["actions"].append({"targetId": standard_owner, "mnemonic": "RattleContracts",
                             "outputIds": [artifact(external_contract)]})
    return graph, by_path


def check_graph_fixtures():
    import copy

    graph, paths = graph_fixture()
    records = check_graph_data(graph)
    if len(records) != len(CLAIMS):
        raise AssertionError("missing finite graph evidence")
    # Both legitimate contracts producers name a unique own --output;
    # neither that argument nor its artifact is a consumed contracts input.
    for contract in CONTRACTS:
        record, = (item for item in records if Path(item["output"]).name == contract)
        if record["output"] in record["actual_checked_input_paths_and_ids"]:
            raise AssertionError("own contracts output was reported as an input")
    # Arbitrary nonselected command and environment content must not enter
    # the retained record. Only actual checked paths/IDs and command hashes
    # are kept; this is a finite output-shape control, not a proof action.
    private_fixture = copy.deepcopy(graph)
    marker = "fixture-secret-not-an-actual-secret"
    private_fixture["actions"][0]["environmentVariables"] = [{"key": "TOKEN", "value": marker}]
    private_fixture["actions"][0]["paramFiles"][0]["arguments"] += ["--env", "fang/FIXTURE=" + marker]
    serialized = json.dumps(check_graph_data(private_fixture))
    if marker in serialized or "environmentVariables" in serialized or "paramFiles" in serialized:
        raise AssertionError("unselected graph content escaped the scrubbed record")

    def refused(change, reason=None):
        bad = copy.deepcopy(graph)
        change(bad)
        try:
            check_graph_data(bad)
        except AssertionError as rejected:
            if reason is not None and reason not in str(rejected):
                raise AssertionError("proof graph fixture rejected for the wrong reason") from rejected
            return
        raise AssertionError("malformed proof graph accepted")

    def params(bad, index):
        return bad["actions"][index]["paramFiles"][0]["arguments"]

    def detach_contract_selector(bad, index, path):
        argv = params(bad, index)
        offset = argv.index(path)
        if offset == 0 or argv[offset - 1] != "--contracts":
            raise ValueError("fixture contracts selector missing")
        del argv[offset - 1]

    def remove_contract_selection(bad, index, path):
        argv = params(bad, index)
        offset = argv.index(path)
        if offset == 0 or argv[offset - 1] != "--contracts":
            raise ValueError("fixture contracts selector missing")
        del argv[offset - 1:offset + 1]

    def remove_input(bad, index, path):
        for dep in bad["depSetOfFiles"][index * 2:index * 2 + 2]:
            if paths[path] in dep["directArtifactIds"]:
                dep["directArtifactIds"].remove(paths[path])
                return
        raise ValueError("fixture input missing")

    directory = "bazel-out/k8-fastbuild/bin/"
    compiler = directory + "external/rattle+/rattle"
    logic = directory + "external/rattle+/bazel/"
    for index, (_, _, step, _, tests) in enumerate(CLAIMS.values()):
        for flag in ("--unproved-module", "--unproved", "--if-io-tests", "--sliced", "--axiom", "--fallback"):
            reason = "unexpected proof selector " + flag
            refused(lambda bad, i=index, f=flag: params(bad, i).extend([f]), reason)
            refused(lambda bad, i=index, f=flag: params(bad, i).append(f + "=bad"), reason)
        for path in (compiler, logic + ("checked_linux_logic" if step == "verdict" else "checked_logic"),
                     logic + ("linux_logic.hashes" if step == "verdict" else "logic.hashes")):
            refused(lambda bad, i=index, p=path: remove_input(bad, i, p))
        for flag in ("--crate-name", "--output", "--checked-logic", "--logic-hashes"):
            refused(lambda bad, i=index, f=flag: params(bad, i).__setitem__(
                params(bad, i).index(f) + 1, "wrong/detached"))
        refused(lambda bad, i=index: bad["actions"][i]["outputIds"].pop())
        refused(lambda bad, i=index: bad["actions"][i]["outputIds"].remove(
            paths[directory + tuple(CLAIMS)[i] + ".cache"]))
        if tests:
            refused(lambda bad, i=index: params(bad, i).remove("--tests"))
        else:
            refused(lambda bad, i=index: params(bad, i).append("--tests"))
    for index in (0, 1, 2, 6, 7):
        for path in FANG_SOURCE_PATHS:
            refused(lambda bad, i=index, p=path: remove_input(bad, i, p),
                    "missing declared input or manufactured source")
    for index, path in ((3, "fang.theorem"), (5, "fang.tests.linked-theorem"),
                        (5, "protocol_test_harness.theorem"), (2, "fang.tests.contracts")):
        refused(lambda bad, i=index, p=path: remove_input(bad, i, directory + p))
        refused(lambda bad, i=index, p=path: params(bad, i).remove(directory + p))
    own = directory + "fang.tests.contracts"
    refused(lambda bad: detach_contract_selector(bad, 2, own))
    refused(lambda bad: params(bad, 2).extend(["--contracts", own]))
    refused(lambda bad: params(bad, 1).extend(["--contracts", own]))
    refused(lambda bad: bad["depSetOfFiles"][2]["directArtifactIds"].append(paths[own]))
    # Each current local proof/spec file has both its real selector and
    # unique declared source ID checked. Corrupt those independently,
    # including the HeadLines and Invariants files introduced by #503.
    def detach_local_selector(bad, index, value):
        argv = params(bad, index)
        offset = argv.index(value)
        del argv[offset - 1]

    def omit_local_selection(bad, index, value):
        argv = params(bad, index)
        offset = argv.index(value)
        del argv[offset - 1:offset + 1]

    for index, name in enumerate(CLAIMS):
        selections = local_antt_sources(name)
        allowed = {path for values in selections.values() for path in values}
        for flag, selected_paths in selections.items():
            for path in selected_paths:
                named = Path(path).name + "=" + path
                refused(lambda bad, i=index, p=path: remove_input(bad, i, p),
                        "missing declared input or manufactured source")
                refused(lambda bad, i=index, v=named: omit_local_selection(bad, i, v),
                        "wrong exact local AnTT source selection")
                refused(lambda bad, i=index, v=named: detach_local_selector(bad, i, v),
                        "wrong exact local AnTT source selection")
                refused(lambda bad, i=index, v=named: params(bad, i).__setitem__(
                    params(bad, i).index(v), v.split("=", 1)[0] + "=detached/" + Path(v.split("=", 1)[1]).name),
                    "wrong exact local AnTT source selection")
                refused(lambda bad, i=index, v=named: params(bad, i).__setitem__(
                    params(bad, i).index(v) - 1, "--interface"),
                    "wrong exact local AnTT source selection")
                refused(lambda bad, i=index, f=flag, v=named: params(bad, i).extend([f, v]),
                        "wrong exact local AnTT source selection")
                refused(lambda bad, i=index, v=named: params(bad, i).append(v),
                        "bare, duplicate or incorrectly selected local AnTT source")
                refused(lambda bad, i=index, p=path: params(bad, i).append(p),
                        "bare local AnTT source argument")
        for path in sorted(set(LOCAL_PROOF_PATHS + CONTRACT_SPEC_PATHS) - allowed):
            refused(lambda bad, i=index, p=path:
                    bad["depSetOfFiles"][i * 2]["directArtifactIds"].append(paths[p]),
                    "unselected or detached declared local AnTT source")


    # Both own contracts producers and every same-producer side output
    # are checked. Plant missing output, competing producer, relocated
    # output and detached consumer IDs/args independently.
    name_index = {name: index for index, name in enumerate(CLAIMS)}
    for contract in CONTRACTS:
        producer = name_index[contract]
        own_output = directory + contract
        own_identifier = paths[own_output]
        # Exempt the one validated output argument position, never the path
        # itself. A bare/other-selector duplicate, repeated or malformed
        # output selector, or self dependency must still be rejected.
        refused(lambda bad, i=producer, p=own_output: params(bad, i).append(p),
                "bare or incorrectly selected contracts argument")
        refused(lambda bad, i=producer, p=own_output: params(bad, i).extend(["--interface", p]),
                "bare or incorrectly selected contracts argument")
        refused(lambda bad, i=producer, p=own_output: params(bad, i).extend(["--output", p]),
                "missing or repeated proof flag --output")
        refused(lambda bad, i=producer, p=own_output: params(bad, i).append("--output=" + p),
                "malformed proof flag --output")
        refused(lambda bad, i=producer: params(bad, i).__setitem__(
            params(bad, i).index("--output"), "--contracts"),
                "missing or repeated proof flag --output")
        refused(lambda bad, i=producer, p=own_output: params(bad, i).__setitem__(
            params(bad, i).index("--output") + 1, "detached/" + Path(p).name),
                "wrong crate, output or test theorem selection")
        refused(lambda bad, i=producer, p=own_output: params(bad, i).extend(["--contracts", p]),
                "missing declared input or manufactured source")
        refused(lambda bad, i=producer, v=own_identifier:
                bad["depSetOfFiles"][i * 2]["directArtifactIds"].append(v),
                "unselected or detached declared contracts input")

        def select_self(bad, i=producer, p=own_output, v=own_identifier):
            params(bad, i).extend(["--contracts", p])
            bad["depSetOfFiles"][i * 2]["directArtifactIds"].append(v)

        refused(select_self, "missing, competing or unexpected local proof input")
        for side in CONTRACT_SIDES:
            path = own_output + side
            refused(lambda bad, i=producer, p=path: params(bad, i).extend(["--interface", p]),
                    "missing, repeated or detached local proof argument")
            refused(lambda bad, i=producer, v=paths[path]:
                    bad["depSetOfFiles"][i * 2]["directArtifactIds"].append(v),
                    "missing, competing or unexpected local proof input")
        for side in ("", *CONTRACT_SIDES):
            path = directory + contract + side
            identifier = paths[path]
            refused(lambda bad, i=producer, v=identifier:
                    bad["actions"][i]["outputIds"].remove(v))
            refused(lambda bad, v=identifier:
                    bad["actions"][3]["outputIds"].append(v))
            def move_output(bad, i=producer, v=identifier):
                bad["actions"][i]["outputIds"].remove(v)
                bad["actions"][3]["outputIds"].append(v)
            refused(move_output)
            refused(lambda bad, i=producer, v=identifier:
                    bad["actions"][i]["outputIds"].append(v))
            refused(lambda bad, v=identifier, p=path:
                    bad["pathFragments"][v - 1].__setitem__("label", "detached/" + Path(p).name))

    for name, (contract, sides) in LOCAL_READS.items():
        index = name_index[name]
        path = directory + contract
        refused(lambda bad, i=index, p=path: remove_input(bad, i, p))
        refused(lambda bad, i=index, p=path: params(bad, i).remove(p))
        refused(lambda bad, i=index, p=path: detach_contract_selector(bad, i, p))
        refused(lambda bad, i=index, p=path: params(bad, i).extend(["--contracts", p]))
        refused(lambda bad, i=index, p=path: params(bad, i).append("--contracts=" + p))
        refused(lambda bad, i=index, p=path: params(bad, i).__setitem__(
            params(bad, i).index(p), "detached/" + Path(p).name))
        for side in sides:
            side_path = path + side
            refused(lambda bad, i=index, p=side_path: remove_input(bad, i, p))
            refused(lambda bad, i=index, p=side_path: params(bad, i).append(p))
        for wrong in CONTRACTS:
            if wrong != contract:
                refused(lambda bad, i=index, p=directory + wrong:
                        bad["depSetOfFiles"][i * 2]["directArtifactIds"].append(paths[p]))

    for contract in CONTRACTS:
        for side in ("", *CONTRACT_SIDES):
            path = directory + contract + side
            refused(lambda bad, p=path:
                    bad["depSetOfFiles"][2]["directArtifactIds"].append(paths[p]))
            refused(lambda bad, p=path: params(bad, 1).extend(["--contracts", p]))
    # A detached side-input ID with the same spelling is not the selected
    # producer's output. Duplicating the path under another artifact ID
    # must also be refused if only the canonical path is consumed.
    def duplicate_identity(bad, path):
        identifier = len(bad["artifacts"]) + 1
        bad["artifacts"].append({"id": identifier, "pathFragmentId": paths[path]})

    refused(lambda bad: duplicate_identity(bad, directory + "fang.contracts.below"))
    refused(lambda bad: duplicate_identity(bad, directory + "fang.tests.contracts"))
    external_contract = directory + "external/rattle+/library/std.contracts"
    refused(lambda bad: bad["actions"][-1].__setitem__("mnemonic", "FileWrite"))
    refused(lambda bad: bad["targets"][-1].__setitem__("label", "//:unrelated"))
    refused(lambda bad: remove_input(bad, 0, external_contract))
    # Detach the external selector separately from the local selection,
    # use a wrong selector, or leave the declared input wholly unselected.
    refused(lambda bad: detach_contract_selector(bad, 0, external_contract))
    refused(lambda bad: params(bad, 0).__setitem__(
        params(bad, 0).index(external_contract) - 1, "--interface"))
    refused(lambda bad: remove_contract_selection(bad, 0, external_contract))
    refused(lambda bad: params(bad, 0).append(external_contract))
    refused(lambda bad: params(bad, 0).append(
        directory + "external/rattle+/library/unselected.contracts"))
    refused(lambda bad: params(bad, 0).extend(["--contracts", external_contract]))
    refused(lambda bad: params(bad, 3).extend(["--contracts", directory + "fang.theorem"]))
    refused(lambda bad: params(bad, 0).extend(["--contracts", directory + "fang.contracts.records"]))
    def detached_ledger(bad):
        identifier = len(bad["artifacts"]) + 1
        fragment = len(bad["pathFragments"]) + 1
        bad["pathFragments"].append({"id": fragment,
                                     "label": directory + "protocol_test_harness.verdict.axioms"})
        bad["artifacts"].append({"id": identifier, "pathFragmentId": fragment})
    refused(detached_ledger)
    refused(lambda bad: params(bad, 5).remove("--no-fallback"))
    refused(lambda bad: params(bad, 5).append("--no-fallback"))
    refused(lambda bad: params(bad, 5).append("--no-fallback=bad"))
    refused(lambda bad: bad["actions"].append(copy.deepcopy(bad["actions"][0])))
    refused(lambda bad: bad["actions"][0]["paramFiles"].append(
        copy.deepcopy(bad["actions"][0]["paramFiles"][0])))
    refused(lambda bad: bad["targets"][0].__setitem__("label", "//:wrong"))
    print("Finite graph fixtures reject missing/detached/repeated contracts producers, side inputs and flags, "
          "wrong selection, prohibited proof flags, and duplicate claims", flush=True)


def main():
    snapshot = subprocess.check_output(
        ["git", "archive", "HEAD", "--", *INPUTS], cwd=ROOT, timeout=60,
    )
    with tempfile.TemporaryDirectory(prefix="fang-readiness-identity-proof-") as directory:
        work = Path(directory)
        with tarfile.open(fileobj=io.BytesIO(snapshot), mode="r:") as archive:
            archive.extractall(work, filter="data")
        bounds = work / BOUNDS
        original_bytes = bounds.read_bytes()
        original = original_bytes.decode("utf-8")

        def require_snapshot(expected):
            if bounds.read_bytes() != expected:
                raise AssertionError("readiness identity fixture bytes differ from the expected snapshot")

        def install(expected):
            bounds.write_bytes(expected)
            require_snapshot(expected)

        try:
            equivalent_bytes = replace_one(original, *EQUIVALENT).encode("utf-8")
            install(equivalent_bytes)
            if build(work).returncode != 0:
                raise AssertionError("equivalent guard did not prove")
            require_snapshot(equivalent_bytes)
            if test(work).returncode != 0:
                raise AssertionError("equivalent guard did not pass the actual native tests")
            require_snapshot(equivalent_bytes)
            print("equivalent readiness identity guard accepted by native tests", flush=True)
            for name, old, new in CASES:
                mutated = replace_one(original, old, new).encode("utf-8")
                install(mutated)
                print(f"{name}: {old!r} -> {new!r}", flush=True)
                require_rejection(build(work, negative=True), name)
                require_snapshot(mutated)
                print(f"both production and test theorem reject {name}: {old!r}", flush=True)
                install(original_bytes)
            require_snapshot(original_bytes)
            if build(work).returncode != 0:
                raise AssertionError("restored original identity did not prove")
            require_snapshot(original_bytes)
            if test(work).returncode != 0:
                raise AssertionError("restored original identity did not pass the actual native tests")
            require_snapshot(original_bytes)
            print("restored original readiness identity accepted by native tests", flush=True)
        finally:
            try:
                install(original_bytes)
            finally:
                subprocess.run(["bazel", "shutdown"], cwd=work, check=False, timeout=60)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--proof-graph", type=Path)
    group.add_argument("--graph-fixtures", action="store_true")
    parser.add_argument("--proof-report", type=Path)
    args = parser.parse_args()
    if (args.proof_graph is None) != (args.proof_report is None):
        parser.error("--proof-graph and --proof-report must be used together")
    if args.proof_graph is not None:
        check_graph(args.proof_graph, args.proof_report)
    elif args.graph_fixtures:
        check_graph_fixtures()
        diagnostic_controls()
    else:
        main()
