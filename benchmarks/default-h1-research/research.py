#!/usr/bin/env python3
"""Exact owner-push, two independent #562 ordinary HTTP/1 research factors."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import runpy
import stat
import subprocess
import sys

if not sys.flags.isolated or not sys.dont_write_bytecode:
    raise SystemExit("research must run with python3 -I -B before importing source modules")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import strict_graph as sg
from strict_build_inputs import canonical_json, digest, exact_json, regular, require, write_new

BASE = "d901ca0b96abeb3f4109b8893a4eb038c2f49a85"
BASE_TREE = "f414b830d9c33596c5f2fc5984f596dac9f46b05"
MASTER = "44a05d44f40c29222fc4e12f43330af151babfae"
PIN = "3237c1496bb7566637d2bacf51c67d8c984d4e56"
COMPILER = "f33002fbf311d44a0c1d4df229dbcbed5bdb06e401a992fb12f615fdc35747e0"
RESEARCH_REF = "refs/heads/bench/562-default-h1-one-factor-v3"
ROSTER_BASE = "f440f1ba62f485f98846882bdb38a63689e870ed6f1a2a481fced0ca7f546c91"
NATIVE_CHECKER = "tests/readiness_identity/check_proofs.py"
NATIVE_SHARD = "tests/readiness_identity/shard_gate.py"
VARIANTS = {
    "router-wrapper": {
        "ref": "refs/heads/bench/562-router-response-wrapper-v1",
        "sha": "b7286bc2df170b43cc8ad4334d65df1935f8f420",
        "tree": "2bbdc3880ecf766300b2a4af19fe13d6815e84f5",
        "count": 308, "roster": ROSTER_BASE,
        "changes": {"src/routing.rt": (
            "015f150ba1a1ea45f0274395f18e6afddf206bcd",
            "287c79e204b39ffc10949d594e7421294185cf4f")},
    },
    "immutable-mode": {
        "ref": "refs/heads/bench/562-immutable-completion-mode-v1",
        "sha": "e4de81b7030c5d9b2fa9bbae50c5593f0432ce6d",
        "tree": "a87644cb0292a79c8bccab1c89c23abbf22751d2",
        "count": 309, "roster": "04d11fd2e876313d84c5f5380c972a1fe360af77fc7e57342d4d965b1dd266ed",
        "changes": {"src/pool.rt": (
            "09db13f9ea94d34de406fe3e50d90a0cb323a808",
            "937344e3800aaf1cc657be8e7cf27c402c8094c8"),
            NATIVE_CHECKER: (
                "e8449b4d80aa91946c86a4cc725cdf633ddb193d",
                "ffc407e77e3c6dc4639641222973749cbf5ae9fb"),
            NATIVE_SHARD: (
                "9f56a6e63d6053e96c735c8314d3e87f19981aa4",
                "9609b8e708bc98feaaea99f2dc7c4ef82ca14ef9")},
    },
}
ORIGINAL_CHECKERS = {
    NATIVE_CHECKER: "e8449b4d80aa91946c86a4cc725cdf633ddb193d",
    NATIVE_SHARD: "9f56a6e63d6053e96c735c8314d3e87f19981aa4",
}
SOURCE_PREFIX = "benchmarks/default-h1-research/"
SOURCE_PATHS = {".github/workflows/controlled-benchmark.yml",
                *(SOURCE_PREFIX + name for name in (
                    "README.md", "research.py", "test_research.py", "strict_build_inputs.py",
                    "strict_graph.py", "strict_logic_inventory.json", "test_strict_build_inputs.py",
                    "observe.py"))}
HEX = re.compile(r"[0-9a-f]{40}\Z")
NUM = re.compile(r"[1-9][0-9]*\Z")
LOG_LIMIT = 16 * 1024 * 1024


def git(root, *words):
    return subprocess.check_output(["git", "-C", str(root), "--no-replace-objects", *words],
                                   stderr=subprocess.PIPE, timeout=120)


def one(root, *words):
    return git(root, *words).decode("ascii").strip()


def leaves(root, revision):
    out = {}
    for entry in git(root, "ls-tree", "-r", "-z", "--full-tree", revision).split(b"\0"):
        if not entry:
            continue
        meta, name = entry.split(b"\t", 1)
        mode, kind, sha = meta.decode("ascii").split()
        path = name.decode("utf-8", errors="strict")
        require(path not in out and kind == "blob" and mode in ("100644", "100755", "120000")
                and HEX.fullmatch(sha) is not None, "invalid exact source leaf roster")
        out[path] = (mode, sha)
    return out


def exact_revision(root, revision, tree):
    require(one(root, "rev-parse", "HEAD") == revision
            and one(root, "rev-parse", "HEAD^{tree}") == tree,
            "wrong exact source checkout revision/tree")


def same_revision(root, revision, tree):
    exact_revision(root, revision, tree)
    require(not git(root, "status", "--porcelain", "--untracked-files=all"),
            "wrong exact clean source checkout")


def native_file_witness(path):
    info = path.lstat()
    return (info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns)


def native_generated(root, directories, status_bytes):
    # The source checkout was exactly clean before Bazel ran. Bazel 9.3.1
    # creates these four convenience aliases; check their actual output
    # identity, and reject every other tracked/untracked/ignored change.
    require(root.name == "native" and root.is_dir() and not root.is_symlink(),
            "unexpected native checkout location")
    require(set(directories) == {"workspace", "output_base", "execution_root",
                                "output_path", "bazel-bin", "bazel-testlogs"}
            and all(p.is_absolute() and p.is_dir() for p in directories.values()),
            "invalid actual native Bazel directory roster")
    workspace, base, execution, out, bin_dir, logs = (directories[name] for name in
        ("workspace", "output_base", "execution_root", "output_path", "bazel-bin", "bazel-testlogs"))
    require(workspace.samefile(root) and not base.resolve().is_relative_to(root.resolve())
            and execution.parent == base / "execroot" and out == execution / "bazel-out"
            and bin_dir.parent.parent == out and bin_dir.name == "bin"
            and logs.parent == bin_dir.parent and logs.name == "testlogs",
            "wrong actual native Bazel workspace/output/configuration binding")
    expected = {"bazel-native": execution, "bazel-out": out,
                "bazel-bin": bin_dir, "bazel-testlogs": logs}
    witnesses, alias_receipts = {}, {}
    for name, target in expected.items():
        path = root / name
        before = native_file_witness(path)
        require(stat.S_ISLNK(before[2]), "native output alias not a symlink")
        link = os.readlink(path)
        require(Path(link).is_absolute() and Path(link) == target
                and path.samefile(target) and native_file_witness(path) == before,
                "native output alias detached from actual Bazel directory")
        witnesses[name] = (before, link)
        alias_receipts[name] = {"output_base_relative": str(target.relative_to(base)),
                                "target_sha256": sha(os.fsencode(link))}
    lock_path = root / "MODULE.bazel.lock"
    lock_raw = None
    try:
        before = native_file_witness(lock_path)
    except FileNotFoundError:
        pass
    else:
        require(stat.S_ISREG(before[2]), "generated native lockfile not regular")
        lock_raw = bounded(lock_path, 16 * 1024 * 1024)
        value = exact_json(lock_raw)
        require(type(value) is dict and type(value.get("lockFileVersion")) is int
                and value["lockFileVersion"] == 28 and native_file_witness(lock_path) == before,
                "unexpected generated Bazel 9.3.1 lockfile")
        witnesses["MODULE.bazel.lock"] = (before, sha(lock_raw))
    rows = status_bytes.split(b"\0")
    require(rows[-1] == b"" and len(rows[:-1]) == len(witnesses)
            and all(row[:3] in (b"?? ", b"!! ") for row in rows[:-1])
            and {row[3:] for row in rows[:-1]} == {os.fsencode(name) for name in witnesses},
            "native checkout contains a tracked or unrelated generated change")
    receipt = {"schema": "fang-562-native-generated-v1", "aliases": alias_receipts,
               "lockfile": None if lock_raw is None else {**digest(lock_raw), "version": 28},
               "only_exact_generated_paths": True}
    return receipt, witnesses, lock_raw


def inspect_native_generated(root, options):
    directories = {}
    for name in ("workspace", "output_base", "execution_root", "output_path",
                 "bazel-bin", "bazel-testlogs"):
        raw = subprocess.check_output(["bazel", "info", *options, name], cwd=root,
                                      stderr=subprocess.PIPE, timeout=120)
        text = raw.decode("utf-8", errors="strict").strip()
        require(text and "\n" not in text and "\r" not in text, "malformed Bazel directory receipt")
        directories[name] = Path(text)
    status = git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--ignored=matching")
    return native_generated(root, directories, status)


def retire_native_generated(root, output, generated):
    receipt, witnesses, lock_raw = generated
    # Only freshly validated exact objects are unlinked; never traverse
    # a convenience symlink or remove any output-base content.
    for name, (before, value) in sorted(witnesses.items()):
        path = root / name
        require(native_file_witness(path) == before, "native generated file changed before cleanup")
        if name == "MODULE.bazel.lock":
            require(sha(bounded(path, 16 * 1024 * 1024)) == value,
                    "generated native lockfile changed before cleanup")
        else:
            require(os.readlink(path) == value, "native generated symlink changed before cleanup")
    if lock_raw is not None:
        write_new(output / "candidate-generated-module-lock.json", lock_raw)
    for name, (before, _) in sorted(witnesses.items()):
        path = root / name
        require(native_file_witness(path) == before, "native generated file changed at cleanup")
        path.unlink()
    require(not git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--ignored=matching"),
            "native checkout not completely clean after exact generated cleanup")
    record = {**receipt, "retired_exact_generated_paths": sorted(witnesses),
              "clean_tracked_untracked_and_ignored": True}
    write_new(output / "native-generated.json", canonical_json(record))
    return record


def source_delta(base, candidate, changes):
    require(len(base) == len(candidate) == 1023 and set(base) == set(candidate),
            "candidate source leaf inventory differs")
    changed = {path for path in base if base[path] != candidate[path]}
    require(changed == set(changes), "candidate changes do not equal one reviewed factor")
    for path, (old, new) in changes.items():
        require(base[path] == ("100644", old) and candidate[path] == ("100644", new),
                "candidate exact changed blob or mode differs")
    return sorted(changed)


def expected_variant(factor):
    require(factor in VARIANTS, "unknown fixed one-factor lane")
    return VARIANTS[factor]


def prepare(root, temp, factor):
    v = expected_variant(factor)
    require(os.environ["CANDIDATE"] == v["sha"] and os.environ["CANDIDATE_TREE"] == v["tree"],
            "matrix candidate identity differs from fixed source manifest")
    head = os.environ["GITHUB_SHA"]
    require(os.environ["GITHUB_REF"] == RESEARCH_REF and HEX.fullmatch(head) is not None,
            "wrong exact owner-push research event identity")
    require(one(root, "rev-parse", "HEAD") == head, "wrong exact owner-push research HEAD")
    require(one(root, "rev-list", "--parents", "-n1", "HEAD").split() == [head, BASE],
            "wrong exact owner-push research parent")
    require(one(root, "rev-parse", BASE + "^{tree}") == BASE_TREE, "wrong exact research base tree")
    require(one(root, "config", "--get", "remote.origin.url") in (
                "https://github.com/hvckfy/Rattle-Fang", "https://github.com/hvckfy/Rattle-Fang.git"),
            "wrong exact research origin")
    require(not git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--ignored=matching"),
            "owner-push research checkout is not clean after bytecode-disabled imports")
    require(temp == Path(os.environ["RUNNER_TEMP"]) / "562" and temp.is_absolute()
            and temp.is_dir() and not temp.is_symlink()
            and {p.name for p in temp.iterdir()} == {"output", "bin", "raw"}
            and all(p.is_dir() and not p.is_symlink() and not any(p.iterdir()) for p in temp.iterdir()),
            "wrong exact empty research scratch preflight")
    before, research = leaves(root, BASE), leaves(root, head)
    require(set(p for p in set(before) | set(research) if before.get(p) != research.get(p)) == SOURCE_PATHS
            and all(research[p][0] == "100644" for p in SOURCE_PATHS),
            "wrong exact research-only source delta")
    local = "refs/heads/562-fixed-local-variant"
    subprocess.run(["git", "-C", str(root), "fetch", "--no-tags", "--no-recurse-submodules",
                    "origin", v["ref"] + ":" + local], check=True, timeout=180)
    require(one(root, "rev-parse", local) == v["sha"]
            and one(root, "rev-parse", v["sha"] + "^{tree}") == v["tree"]
            and one(root, "rev-list", "--parents", "-n1", v["sha"]).split() == [v["sha"], BASE],
            "fixed candidate ref, tree or direct ancestry changed")
    changed = source_delta(before, leaves(root, v["sha"]), v["changes"])
    native = temp / "native"
    subprocess.run(["git", "-C", str(root), "worktree", "add", "--detach", str(native), v["sha"]],
                   check=True, timeout=180)
    same_revision(native, v["sha"], v["tree"])
    require(not git(native, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--ignored=matching"),
            "native worktree not completely clean before Bazel")
    result = {"schema": "fang-562-source-v1", "factor": factor, "base": BASE, "base_tree": BASE_TREE,
              "master_at_original_regression": MASTER, "head": v["sha"], "head_tree": v["tree"],
              "candidate_ref": v["ref"], "research_commit": head,
              "research_tree": one(root, "rev-parse", "HEAD^{tree}"),
              "run_id": os.environ["GITHUB_RUN_ID"], "run_attempt": os.environ["GITHUB_RUN_ATTEMPT"],
              "candidate_changed_paths": changed, "candidate_changed_blobs": v["changes"],
              "native_count": v["count"], "native_roster_sha256": v["roster"],
              "full_original_leaf_count": 1023, "research_delta_paths": sorted(SOURCE_PATHS)}
    write_new(temp / "output" / "source-receipt.json", canonical_json(result))


def bounded(path, upper=LOG_LIMIT):
    require(path.is_file() and not path.is_symlink() and 0 < path.stat().st_size <= upper,
            "missing or unbounded evidence " + path.name)
    return regular(path)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def exchange_receipt(raw):
    text = raw.decode("utf-8", errors="strict")
    prefix = r"^[ \t]*(?:\[[ \t]*\d[\d,]*[ \t]*/[ \t]*\d[\d,]*[ \t]*\][ \t]*)*"
    require(not re.search(prefix + r"(?:ERROR:|fatal\b|panic(?:ked)?\b|internal compiler error\b|segmentation fault\b|killed\b)",
                          text, re.MULTILINE | re.IGNORECASE), "exchange reported fatal diagnostic")
    require(not re.search(r"^//tests:exchange_loopback_test[^\n]*\(cached\)", text, re.MULTILINE),
            "exchange reported cached result")
    require(len(re.findall(r"^INFO: Build completed successfully, [1-9]\d* total actions?$", text, re.MULTILINE)) == 1
            and len(re.findall(r"^//tests:exchange_loopback_test[ \t]+PASSED in [0-9]+(?:\.[0-9]+)?s$", text, re.MULTILINE)) == 1
            and len(re.findall(r"^Executed 1 out of 1 test: 1 test passes\.$", text, re.MULTILINE)) == 1,
            "exchange completion missing or duplicated")
    start = list(re.finditer(r"^=+ Test output for //tests:exchange_loopback_test:$", text, re.MULTILINE))
    end = list(re.finditer(r"^=+$", text, re.MULTILINE))
    require(len(start) == len(end) == 1 and start[0].end() < end[0].start()
            and text[start[0].end():end[0].start()] == "\nexited with 0\n"
            and len(re.findall(r"^exited with [0-9]+$", text, re.MULTILINE)) == 1,
            "exchange exact fresh native output missing or invalid")
    return {"target": "//tests:exchange_loopback_test", "test_exit": 0, "native_exit": 0,
            "log_bytes": len(raw), "log_sha256": sha(raw)}


def exchange_controls():
    valid = ("==================== Test output for //tests:exchange_loopback_test:\n"
             "exited with 0\n====================\n"
             "INFO: Build completed successfully, 1 total action\n"
             "//tests:exchange_loopback_test PASSED in 1.0s\n"
             "Executed 1 out of 1 test: 1 test passes.\n")
    exchange_receipt(valid.encode())
    bad = (
        valid.replace("exited with 0", "exited with 1"),
        valid.replace("exited with 0\n", ""),
        valid.replace("exited with 0\n", "exited with 0\nexited with 0\n"),
        valid.replace("PASSED in", "(cached) PASSED in"),
        valid.replace("PASSED in", "FAILED in"),
        valid.replace("Test output for //tests:exchange_loopback_test", "Test output for //tests:wrong"),
        valid.replace("INFO: Build completed", "[8 / 9] ERROR: unrelated control\nINFO: Build completed"),
        valid + "Executed 1 out of 1 test: 1 test passes.\n",
    )
    for rejected in bad:
        try:
            exchange_receipt(rejected.encode())
        except ValueError:
            continue
        raise ValueError("corrupt exchange envelope accepted")
    return len(bad)


def check_native(root, output, factor):
    v = expected_variant(factor)
    exact_revision(root, v["sha"], v["tree"])
    require(os.environ["FANG_PROOF_HEAD"] == v["sha"] and os.environ["FANG_PROOF_BASE"] == BASE
            and os.environ["RATTLE_COMMIT"] == PIN
            and subprocess.check_output(["bazel", "--version"], cwd=root, text=True).strip() == "bazel 9.3.1",
            "wrong focused proof identity")
    for path, original in ORIGINAL_CHECKERS.items():
        expected = v["changes"].get(path, (original, original))[1]
        require(one(root, "hash-object", "--no-filters", path) == expected
                and (root / path).is_file() and not (root / path).is_symlink(),
                "unexpected exact reviewed candidate checker source")
    options = ["--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"],
               "--sandbox_default_allow_network=false", "--color=no", "--curses=no",
               "--disk_cache=" + str(Path.home() / ".cache/rattle-proofs"),
               "--remote_download_regex=^bazel-out/[^/]+/bin/(protocol_test_harness([.]verdict)?|fang[.]tests[.]test-list)$"]
    generated_before = inspect_native_generated(root, options)
    checker = runpy.run_path(str(root / NATIVE_CHECKER))
    require(checker["NATIVE_DOWNLOAD"] == options[-1], "reviewed native materialization flag differs")
    shard = runpy.run_path(str(root / NATIVE_SHARD))
    names = sorted(checker["NATIVE_NAMES"])
    require(len(names) == len(set(names)) == v["count"]
            and sha(shard["encoded"](names)) == v["roster"],
            "wrong exact candidate static native inventory")
    graph_raw = bounded(output / "candidate-graph.json")
    graph = shard["exact_json"](graph_raw)
    publication = shard["verify_graph"](graph, {
        "head_sha": v["sha"], "base_sha": BASE, "rattle_commit": PIN, "bazel_version": "9.3.1"})
    verdict, = (r for r in graph["checked_actions"] if r["step"] == "verdict")
    ledger = root / (verdict["output"] + ".axioms")
    require(not ledger.is_symlink() and (not ledger.exists() or (ledger.is_file() and ledger.stat().st_size == 0)),
            "nonempty/unexpected actual native axioms ledger")
    require(checker["require_published_bytes"](root, verdict) == publication,
            "actual native publication changed since graph receipt")
    native_raw = bounded(output / "candidate-native.log")
    build_raw = bounded(output / "candidate-build.log")
    baseline = shard["baseline_log_controls"]("readiness-identity", build_raw, native_raw)
    baseline["native_roster"] = checker["actual_test_roster"](
        root, native_raw.decode("utf-8", errors="strict"), verdict, options)
    shard["verify_baseline"](baseline, "readiness-identity")
    require(baseline["native_test_count"] == v["count"]
            and baseline["native_inventory_sha256"] == v["roster"],
            "actual native roster differs from exact candidate inventory")
    listed = bounded(root / baseline["native_roster"]["output"], 1024 * 1024)
    require(sha(listed) == baseline["native_roster"]["list_sha256"],
            "materialized configured test list changed after exact receipt")
    native_verdict = bounded(root / verdict["output"], 128 * 1024 * 1024)
    native_exe = bounded(root / verdict["exact_native_publication"]["output"], 128 * 1024 * 1024)
    require(native_verdict == native_exe and native_exe.startswith(b"\x7fELF")
            and digest(native_exe) == {"bytes": publication["bytes"], "sha256": publication["sha256"]},
            "native retained verdict/published executable differs")
    write_new(output / "candidate-native-list.txt", listed)
    write_new(output / "candidate-native-verdict.elf", native_verdict)
    write_new(output / "candidate-native-published.elf", native_exe)
    exchange_proof = exact_json(bounded(output / "exchange-proof.json"))
    require(exchange_proof["head"] == v["sha"] and exchange_proof["tree"] == v["tree"]
            and exchange_proof["explicit_no_fallback"] is True
            and exchange_proof["explicit_axioms"] == [] and exchange_proof["declared_axiom_ledger"] is False
            and exchange_proof["byte_equal"] is True and exchange_proof["runfile_same_as_publication"] is True
            and len(exchange_proof["actual_graph_rejection_controls"]) == 6,
            "detached or weakened exact exchange proof receipt")
    generated_after = inspect_native_generated(root, options)
    require(generated_before[0] == generated_after[0], "native generated output identities changed")
    generated_record = retire_native_generated(root, output, generated_after)
    same_revision(root, v["sha"], v["tree"])
    result = {"schema": "fang-562-focused-native-v1", "status": "positive-native-exchange-not-merge",
              "factor": factor, "base": BASE, "head": v["sha"], "tree": v["tree"],
              "run_id": os.environ["GITHUB_RUN_ID"], "run_attempt": os.environ["GITHUB_RUN_ATTEMPT"],
              "research_commit": os.environ["GITHUB_SHA"], "native_test_count": v["count"],
              "native_roster_sha256": v["roster"], "native_graph_receipt_sha256": sha(graph_raw),
              "baseline_native_publication": publication, "baseline_native": baseline,
              "exchange": exchange_receipt(bounded(output / "candidate-exchange.log")),
              "exchange_finite_corruptions_rejected": exchange_controls(),
              "exchange_graph": exchange_proof, "native_generated": generated_record,
              "full_mutations_and_PR_gates_required_before_merge": True}
    write_new(output / "focused-proof-receipt.json", canonical_json(result))
    same_revision(root, v["sha"], v["tree"])
    print("FOCUSED CANDIDATE EXACT NATIVE", v["count"], "AND FRESH EXCHANGE PASS; NOT MERGE CLEARANCE", flush=True)


def exchange_roles(g):
    owner = r"//tests:exchange_loopback"
    verdict, vid = g.producer("exchange_loopback.verdict", owner, "RattleVerdict")
    publisher, pid = g.producer("exchange_loopback", owner, "RattlePublish")
    path, published = g.path(vid), g.path(pid)
    require(re.fullmatch(r"bazel-out/[^/]+/bin/tests/exchange_loopback\.verdict", path)
            and published == path.removesuffix(".verdict")
            and verdict["targetId"] == publisher["targetId"] and vid != pid,
            "wrong exact exchange configured verdict and publication")
    words = g.command(verdict)
    require(len(words) > 4 and words[1] == "verdict"
            and words.count("--no-fallback") == 1
            and not any(w == "--fallback" or w == "--axiom" or w.startswith("--axiom=")
                        or w == "--unproved" for w in words)
            and sg.flag_value(words, "--crate-name") == "exchange_loopback"
            and sg.flag_value(words, "--output") == path,
            "weakened or wrong actual exchange verdict")
    require(set(g.path(int(i)) for i in verdict["outputIds"]) == {path, path + ".cache"}
            and all(not g.path(int(i)).endswith(".axioms") for i in verdict["outputIds"]),
            "wrong exchange declared verdict outputs")
    selected = {}
    for name, target, mnemonic in (("exchange_loopback.rtb", owner, "RattleBodies"),
                                   ("exchange_loopback.theorem", owner, "RattleTheorem"),
                                   ("fang.rtb", r"//:fang", "RattleBodies"),
                                   ("fang.typing", r"//:fang", "RattleTyping")):
        action, ident = g.producer(name, target, mnemonic)
        p = g.input_for_argument(verdict, words, ident)
        if name.endswith(".rtb"):
            require(words[words.index(p) - 1] == "--bodies", "wrong exchange body selector")
        if name.startswith("exchange_loopback."):
            source = g.source_input(action, r"tests/exchange\.rt")
            args = g.command(action)
            require(args[-1] == source, "detached exact exchange fixture root")
        selected[name] = {"artifact_id": ident, "path": p, "mnemonic": mnemonic}
    compiler = words[0]
    require(re.fullmatch(r"bazel-out/[^/]+/bin/external/rattle[^/]*/rattle", compiler)
            and sum(g.path(i) == compiler for i in g.inputs(verdict)) == 1,
            "detached actual exchange compiler")
    require({int(i) for i in publisher["outputIds"]} == {pid}
            and g.inputs(publisher) == {vid}
            and g.command(publisher) == ["/bin/bash", "-c", 'cp "$1" "$2"', "", path, published],
            "detached exchange publication")
    wrapper, wid = g.producer("exchange_loopback_test.sh", r"//tests:exchange_loopback_test", "FileWrite")
    wrapper_path = g.path(wid)
    require(wrapper_path == published.removesuffix("exchange_loopback") + "exchange_loopback_test.sh"
            and {int(i) for i in wrapper["outputIds"]} == {wid} and not g.inputs(wrapper),
            "detached exchange wrapper producer")
    return {"verdict": verdict, "verdict_id": vid, "publisher": publisher, "published_id": pid,
            "path": path, "published": published, "selected": selected, "compiler": compiler,
            "wrapper": wrapper, "wrapper_id": wid, "wrapper_path": wrapper_path}


def exchange_graph_controls(g, accepted):
    # Corrupt the actual graph only in memory. Every negative uses
    # exchange_roles, then restore and verify the same accepted result.
    verdict, publisher, wrapper = (accepted[name] for name in ("verdict", "publisher", "wrapper"))
    controls = []
    def reject(action, patch, name):
        saved = dict(action)
        action.update(patch)
        try:
            exchange_roles(g)
        except ValueError:
            controls.append(name)
        else:
            raise ValueError("corrupt actual exchange role accepted: " + name)
        finally:
            action.clear()
            action.update(saved)
    words = g.command(verdict)
    for name, bad in (
        ("missing-no-fallback", [w for w in words if w != "--no-fallback"]),
        ("duplicate-no-fallback", words + ["--no-fallback"]),
        ("unexpected-axiom", words + ["--axiom", "synthetic-control"]),
        ("wrong-root-body", [w for w in words if w != accepted["selected"]["exchange_loopback.rtb"]["path"]]),
    ):
        reject(verdict, {"arguments": bad, "paramFiles": []}, name)
    reject(publisher, {"inputDepSetIds": []}, "detached-publication")
    reject(wrapper, {"mnemonic": "WrongSyntheticControl"}, "wrong-wrapper-producer")
    require(exchange_roles(g) == accepted and len(controls) == 6, "exchange graph controls did not restore")
    return controls


def exchange_graph(root, exec_root, graph_path, output):
    # Pinned program_test explicitly disables fallback for this nonbaseline
    # program. Also bind actual graph, compiler, verdict, publication and
    # generated test wrapper, not that source attribute alone. Full core
    # and O3 proof closure remains a separate required gate.
    raw = bounded(graph_path, 256 * 1024 * 1024)
    g = sg.Graph(exact_json(raw))
    roles = exchange_roles(g)
    controls = exchange_graph_controls(g, roles)
    path, published = roles["path"], roles["published"]
    vid, pid = roles["verdict_id"], roles["published_id"]
    selected, compiler = roles["selected"], roles["compiler"]
    require(sha(bounded(exec_root / compiler, 512 * 1024 * 1024)) == COMPILER,
            "wrong actual exchange compiler bytes")
    original, image = root / path, root / published
    alias = root / "bazel-bin" / "tests" / "exchange_loopback"
    require(alias.is_file() and not alias.is_symlink() and alias.samefile(image),
            "detached physical exchange publication")
    ledger = root / (path + ".axioms")
    require(not ledger.exists() and not ledger.is_symlink(), "unexpected actual exchange axiom ledger")
    proof, native = bounded(original, 128 * 1024 * 1024), bounded(image, 128 * 1024 * 1024)
    require(proof == native and native.startswith(b"\x7fELF") and image.stat().st_mode & 0o111,
            "exchange actual publication differs from checked native verdict")
    wrapper = root / roles["wrapper_path"]
    expected_wrapper = (b"#!/bin/sh\n\nulimit -s 8192 || exit\n"
                        b"tests/exchange_loopback $TEST_TMPDIR < /dev/null > $TEST_TMPDIR/output\n"
                        b"status=$?\necho \"exited with $status\"\n"
                        b"[ $status = 0 ] && cmp /dev/null $TEST_TMPDIR/output\n")
    wrapper_bytes = bounded(wrapper, 4096)
    require(wrapper_bytes == expected_wrapper and wrapper.stat().st_mode & 0o111,
            "actual exchange test wrapper differs from pinned program_test recipe")
    runfile = Path(str(wrapper) + ".runfiles") / "_main/tests/exchange_loopback"
    require(runfile.is_file() and runfile.samefile(image),
            "actual exchange test runfile detached from proved publication")
    testlog = bounded(root / "bazel-testlogs/tests/exchange_loopback_test/test.log")
    require(testlog.endswith(b"exited with 0\n")
            and len(re.findall(rb"^exited with [0-9]+$", testlog, re.MULTILINE)) == 1,
            "wrong actual materialized exchange test log")
    write_new(output / "exchange-wrapper.sh.txt", wrapper_bytes)
    write_new(output / "exchange-test.log", testlog)
    write_new(output / "exchange-verdict.elf", proof)
    write_new(output / "exchange-published.elf", native)
    write_new(output / "exchange-proof.json", canonical_json({
        "schema": "fang-562-exchange-proof-v1", "raw_graph_sha256": sha(raw),
        "verdict": path, "verdict_id": vid, "published": published, "published_id": pid,
        "explicit_no_fallback": True, "explicit_axioms": [], "declared_axiom_ledger": False,
        "compiler_sha256": COMPILER, "selected_root_and_fang_roles": selected,
        "physical_verdict_publication": digest(native), "byte_equal": True,
        "wrapper_id": roles["wrapper_id"], "wrapper": digest(wrapper_bytes),
        "test_log": digest(testlog), "runfile_same_as_publication": True,
        "actual_graph_rejection_controls": controls,
        "head": one(root, "rev-parse", "HEAD"), "tree": one(root, "rev-parse", "HEAD^{tree}"),
        "scope": "exact selected exchange proof root, Fang roles and wrapper; full core/O3 closure separate"}))


def strict_arm(directory, binary, revision, tree, output):
    raw = bounded(directory / "source.json", 128 * 1024 * 1024)
    report_raw = bounded(directory / "graph.json", 128 * 1024 * 1024)
    projection_raw = bounded(directory / "projection.json", 128 * 1024 * 1024)
    image_raw = bounded(directory / "image.json", 128 * 1024 * 1024)
    source, report, image, projection = map(exact_json, (raw, report_raw, image_raw, projection_raw))
    require(source["schema"] == "strict-controlled-source-2"
            and report["schema"] == "strict-controlled-graph-2"
            and image["schema"] == "strict-controlled-image-2"
            and source["revision"] == report["revision"] == image["revision"] == revision
            and source["tree"] == report["tree"] == image["tree"] == tree
            and source["rattle"]["revision"] == PIN
            and source["rattle"]["compiler"] == image["compiler"]
            and image["compiler"]["sha256"] == COMPILER
            and source["overlay"]["fang_server.rt"]["git_blob"] == "800f17476cc7b5805b95e18b5aad61d8d134328a"
            and report["explicit_no_fallback"] is True
            and report["negative_controls"] == list(sg.CONTROL_NAMES)
            and image["graph_sha256"] == report["raw_graph_sha256"]
            and image["source_manifest_sha256"] == sha(raw)
            and report["projection_sha256"] == sha(projection_raw),
            "strict arm source, exact graph, controls, compiler or fixture association differs")
    replayed, used = sg.verify(projection, source)
    extra = {"raw_graph_sha256", "raw_graph_bytes", "projection_sha256", "negative_controls"}
    require(replayed == {name: value for name, value in report.items() if name not in extra}
            and sorted(used) == report["selected_action_indices"], "strict arm projection replay differs")
    records = replayed["records"]
    required = ("fang.contracts", "fang.theorem", "fang.typing", "fang.rti", "fang.rtb",
                "fang_server.theorem", "fang_server.rtb", "publication", "bootstrapped_compiler", "linux_logic")
    require(all(role in records for role in required)
            and records["fang.typing"]["artifact_id"] in records["fang_server.verdict"]["selected_proof_ids"]
            and records["fang.rtb"]["artifact_id"] in records["fang_server.verdict"]["selected_body_ids"]
            and records["publication"]["verdict_artifact_id"] == records["fang_server.verdict"]["artifact_id"],
            "missing strict actual linked Fang proof/body/publisher roles")
    proof_path, published_path = directory / "verdict.elf", directory / "published.elf"
    actual = bounded(binary, 128 * 1024 * 1024)
    require(not proof_path.samefile(published_path)
            and bounded(proof_path, 128 * 1024 * 1024) == bounded(published_path, 128 * 1024 * 1024) == actual
            and actual.startswith(b"\x7fELF") and image["installed"] == image["published"] == image["verdict"] == digest(actual),
            "strict arm retained verdict/publication or installed image differs")
    artifact = {"schema": "fang-562-strict-arm-v1", "revision": revision, "tree": tree,
                "binary": digest(actual), "source_sha256": sha(raw), "graph_report_sha256": sha(report_raw),
                "raw_graph_sha256": report["raw_graph_sha256"], "projection_sha256": sha(projection_raw),
                "image_receipt_sha256": sha(image_raw), "strict_graph_controls": list(sg.CONTROL_NAMES),
                "no_fallback": True, "declared_axiom_ledger": False,
                "full_pinned_Fang_std_compiler_proof_bound": True, "byte_equal": True}
    write_new(output, canonical_json(artifact))
    print("STRICT ORDINARY ELF SOURCE, PROOF, MATERIALIZED BYTES AND GRAPH REPLAY PASS", revision, flush=True)


def layout(output, binary, revision):
    # Read-only ELF analysis on the actual checked installed image. Do not
    # infer dynamic counts or frame sizes merely from static symbol sizes.
    actual = bounded(binary, 128 * 1024 * 1024)
    require(actual.startswith(b"\x7fELF"), "not the actual ELF for layout observation")
    target = output / "layout"
    target.mkdir(mode=0o700)
    receipts = {}
    commands = {
        "readelf.txt": ["readelf", "-W", "-h", "-S", "-s", str(binary)],
        "nm.txt": ["nm", "-S", "-n", "--defined-only", str(binary)],
        "objdump.txt": ["objdump", "-d", "--no-show-raw-insn", str(binary)],
    }
    for name, words in commands.items():
        result = subprocess.run(words, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180, check=True)
        require(not result.stderr and 0 < len(result.stdout) <= 64 * 1024 * 1024,
                "unexpected ELF observation output")
        write_new(target / name, result.stdout)
        version = subprocess.check_output([words[0], "--version"], timeout=30).splitlines()[0].decode("utf-8")
        receipts[name] = {**digest(result.stdout), "tool": version}
    symbols = []
    for line in (target / "nm.txt").read_text(encoding="utf-8").splitlines():
        match = re.fullmatch(r"([0-9a-fA-F]+)\s+([0-9a-fA-F]+)\s+([tT])\s+(.+)", line)
        if match and any(word in match[4] for word in ("exchange_from", "response_wire", "completion_admission",
                "park_completion", "::release", "::serve", "dispatch_mode", "CompletionRun", "dispatch")):
            symbols.append({"address": int(match[1], 16), "bytes": int(match[2], 16), "symbol": match[4]})
    require(len(symbols) <= 4096 and bounded(binary, 128 * 1024 * 1024) == actual,
            "ELF changed during observation or unbounded selected symbols")
    write_new(target / "receipt.json", canonical_json({
        "schema": "fang-562-layout-v1", "revision": revision, "binary": digest(actual),
        "observations": receipts, "selected_symbol_candidates": symbols,
        "scope": "static code/addresses/assembly only; absence may mean optimized/inlined, not runtime call counts"}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--temp", type=Path, required=True)
    p.add_argument("--factor", choices=tuple(VARIANTS), required=True)
    p = sub.add_parser("native")
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--factor", choices=tuple(VARIANTS), required=True)
    p = sub.add_parser("exchange-graph")
    for name in ("root", "exec-root", "graph", "output"):
        p.add_argument("--" + name, type=Path, required=True)
    p = sub.add_parser("strict-arm")
    for name in ("directory", "binary", "output"):
        p.add_argument("--" + name, type=Path, required=True)
    p.add_argument("--revision", required=True)
    p.add_argument("--tree", required=True)
    p = sub.add_parser("layout")
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--binary", type=Path, required=True)
    p.add_argument("--revision", required=True)
    args = parser.parse_args()
    if args.command == "prepare":
        prepare(args.root, args.temp, args.factor)
    elif args.command == "native":
        check_native(args.root, args.output, args.factor)
    elif args.command == "exchange-graph":
        exchange_graph(args.root, args.exec_root, args.graph, args.output)
    elif args.command == "strict-arm":
        require((args.revision, args.tree) in {(BASE, BASE_TREE), *(
            (v["sha"], v["tree"]) for v in VARIANTS.values())}, "unknown strict arm revision/tree")
        strict_arm(args.directory, args.binary, args.revision, args.tree, args.output)
    elif args.command == "layout":
        layout(args.output, args.binary, args.revision)


if __name__ == "__main__":
    main()
