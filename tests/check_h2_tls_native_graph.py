"""Bind native H2 owner proof chains to the same pinned logic witness as HTTPS.

The shared native proof checker and its graph controls run first. This
additional check binds the complete local Fang source inventory, the complete
pinned logic hash chain, exact verdict/copy actions and actual materialized
bytes. No raw action, command, or environment is retained.
"""
import argparse
import collections
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "packages/fang-https-openssl/h2"

def load(name, at):
    spec = importlib.util.spec_from_file_location(name, at)
    obj = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj

https = load("exact_https_graph", PACKAGE / "check_graph.py")
native = load("native_graph", ROOT / "tests/check_proof_graph.py")
owner_check = load("native_owner_checks", ROOT / "tests/check_h2_tls_owner.py")
MALLOC_ENV = {"GLIBC_TUNABLES": "glibc.malloc.top_pad=67108864:glibc.malloc.hugetlb=1:glibc.malloc.tcache_count=1000"}
ROLES = (
    ("fang.contracts", "//:fang", "RattleContracts", False, "contracts"),
    ("fang.theorem", "//:fang", "RattleTheorem", False, "linked"),
    ("fang.tests.contracts", "//:fang.tests", "RattleContracts", True, "contracts"),
    ("fang.tests.theorem", "//:fang.tests", "RattleTheorem", True, "standalone"),
    ("fang.tests.linked-theorem", "//:fang.tests", "RattleTheorem", True, "linked"),
    ("fang.typing", "//:fang", "RattleTyping", False, "typing"),
)
VERDICTS = (("protocol_test_harness", "//:protocol_test_harness"),
            ("tests/exchange_loopback", "//tests:exchange_loopback"))

def initialize(raw, directory):
    # Reuse the already strict provider witness methods, not a second
    # implementation of the compiler/check-logic source closure.
    ctx = https.Witness.__new__(https.Witness)
    ctx.graph = https.Graph(raw)
    ctx.path_ids = collections.defaultdict(list)
    ctx.output_producers = collections.defaultdict(list)
    ctx.directory, ctx.repository = directory, "rattle+"
    ctx.records, ctx.logic_chain = {}, {}
    ctx.axioms = []
    for i in ctx.graph.artifacts:
        ctx.path_ids[ctx.graph.path(i)].append(i)
    for action in ctx.graph.actions:
        for i in action.get("outputIds", []):
            ctx.output_producers[int(i)].append(action)
    compiler = str(directory / "external/rattle+/rattle")
    cid = ctx.exact(compiler)
    maker = ctx.only_producer(cid)
    source = "external/rattle+/build/rattle"
    https.require(ctx.graph.owner(maker) == "@@rattle+//:bootstrapped"
                  and maker["mnemonic"] == "Genrule" and ctx.outputs(maker) == {cid},
                  "wrong exact native bootstrapped compiler source maker")
    source_id = ctx.declared(maker, source, source=True)
    setup_id = https.genrule_command(ctx, maker, "cp " + source + " " + compiler, {source_id})
    ctx.compiler = compiler, cid
    ctx.records["compiler"] = ctx.record(maker, cid, {"source": source,
        "source_id": source_id, "setup_id": setup_id})
    ctx.logic, ctx.hash_stages = {}, {}
    for stage, rule in (("compiler", "compiler_logic"), ("stated", "stated_logic"),
                        ("core", "logic"), ("linux", "linux_logic")):
        path = str(directory / "external/rattle+/bazel" / (rule + ".hashes"))
        i = ctx.exact(path)
        action = ctx.only_producer(i)
        https.require(ctx.graph.owner(action) == "@@rattle+//bazel:" + rule and action["mnemonic"] == "Action",
                      "wrong native pinned hash action")
        ctx.records[stage + "_hash"] = ctx.record(action, i)
        ctx.hash_stages[stage] = action, i
    for stage, rule in (("core", "checked_logic"), ("linux", "checked_linux_logic")):
        i = ctx.exact(str(directory / "external/rattle+/bazel" / rule))
        action = ctx.only_producer(i)
        https.require(ctx.graph.owner(action) == "@@rattle+//bazel:" + rule and action["mnemonic"] == "RattleLogic",
                      "wrong native pinned checked-logic action")
        ctx.records[stage + "_logic"] = ctx.record(action, i)
        ctx.logic[stage] = action, i, *ctx.hash_stages[stage]
    https.logic_witness.validate_logic_chain(ctx, https.shared)
    return ctx

def role(ctx, path, owner, mnemonic):
    i = ctx.exact(str(ctx.directory / path))
    action = ctx.only_producer(i)
    https.require(ctx.graph.owner(action) == owner and action["mnemonic"] == mnemonic,
                  "wrong native selected exact role")
    return action, i

def test_list_producer(ctx, source):
    # Pinned rules.bzl _compile/_run_source_step/_run_step produce the
    # list from the complete with-tests crate, with direct core/std
    # interfaces and their codegen interfaces (not from a handwritten list).
    a, identity = role(ctx, "fang.tests.test-list", "//:fang.tests", "RattleTestList")
    executable, compiler_id = ctx.compiler
    src_ids = {ctx.declared(a, path, source=True) for path in source}
    interfaces, codegen = [], []
    for name in ("core", "std"):
        prefix = str(ctx.directory / "external/rattle+/library" / name / name)
        i = ctx.declared(a, prefix + ".rti")
        pair = ctx.declared(a, prefix + ".rtc")
        maker = ctx.only_producer(i)
        https.require(ctx.graph.owner(maker) == "@@rattle+//library/" + name + ":" + name
                      and maker["mnemonic"] == "RattleInterface" and ctx.outputs(maker) == {i, pair}
                      and ctx.only_producer(pair) is maker,
                      "wrong native test-list dependency interface pair")
        interfaces.append(i)
        codegen.append(pair)
    # Fang is not an immutable standard-library crate: crate_words
    # supplies no --library-crates. Default threads=1 and empty limits.
    expected = [executable, "test-list", "--crate-name", "fang", "--tests",
                "--threads", "1", "--output", ctx.graph.path(identity)]
    for flag, ids in (("--interface", interfaces), ("--codegen-interface", codegen)):
        for i in ids:
            expected.extend([flag, ctx.graph.path(i)])
    expected.append("src/lib.rt")
    https.require(ctx.graph.command(a) == expected
                  and ctx.outputs(a) == {identity}
                  and ctx.graph.inputs(a) == src_ids | set(interfaces) | set(codegen) | {compiler_id},
                  "wrong exact generated native test-list command and input/output scope")
    https.require_environment(a, MALLOC_ENV, "wrong exact native test-list environment")
    ctx.records["native-test-list"] = ctx.record(a, identity, {"source_count": len(src_ids),
        "root_id": ctx.exact("src/lib.rt"), "source_ids": sorted(src_ids),
        "interfaces": interfaces, "codegen": codegen, "compiler_id": compiler_id})

def check(raw, directory, source_sets):
    ctx = initialize(raw, directory)
    source, proofs, specs = map(set, source_sets)
    test_list_producer(ctx, source)
    for leaf, owner, mnemonic, tests, kind in ROLES:
        a, i = role(ctx, leaf, owner, mnemonic)
        step = "contracts" if kind == "contracts" else "typing" if kind == "typing" else "theorem"
        argv = ctx.inspect_flags(a, i, step, "fang", tests and step != "typing")
        if kind != "typing":
            https.require(argv[-2:] == ["--untracked", "src/lib.rt"] and argv.count("src/lib.rt") == 1
                          and ctx.declared(a, "src/lib.rt", source=True) == ctx.exact("src/lib.rt"),
                          "wrong exact root association of native proof")
        actual = set(ctx.graph.path(v) for v in ctx.graph.inputs(a))
        local = {x for x in actual if x.startswith(("src/", "proofs/", "specs/"))}
        wanted = (set() if kind == "typing" else
                  source | (specs if kind == "contracts" else proofs | (specs if kind == "standalone" else set())))
        https.require(local == wanted, "wrong complete native Fang source scope")
        for path in sorted(wanted):
            ctx.declared(a, path, source=True)
        for flag, inventory in (("--antt", specs if kind == "contracts" else proofs if kind in ("linked", "standalone") else set()),
                                ("--spec", specs if kind == "standalone" else set())):
            words = https.values(argv, flag)
            selectors = [part.partition("=")[2] for part in words]
            https.require(len(selectors) == len(set(selectors)) and set(selectors) == inventory,
                          "wrong complete native selected proof/spec path inventory")
        ctx.records[leaf] = ctx.record(a, i, {"local_source_count": len(local)})
    for target, owner in VERDICTS:
        verdict, v = role(ctx, target + ".verdict", owner, "RattleVerdict")
        argv = ctx.inspect_flags(verdict, v, "verdict", Path(target).name, False, verdict=True)
        https.require(not https.forbidden(argv, ["--axiom", "--image", "--foreign-stack"])
                      and ctx.outputs(verdict) == {v, ctx.exact(str(ctx.directory / (target + ".verdict.cache")))}
                      and ctx.only_producer(ctx.exact(str(ctx.directory / (target + ".verdict.cache")))) is verdict,
                      "unexpected native conditional ledger/image/competing cache maker")
        publication, p = role(ctx, target, owner, "RattlePublish")
        vp, pp = ctx.graph.path(v), ctx.graph.path(p)
        https.require(ctx.outputs(publication) == {p} and ctx.graph.inputs(publication) == {v}
                      and not publication.get("environmentVariables", [])
                      and ctx.graph.command(publication) == ["/bin/bash", "-c", 'cp "$1" "$2"', "", vp, pp],
                      "wrong exact native verdict publication copy")
        ctx.records[target + ".verdict"] = ctx.record(verdict, v)
        ctx.records[target + ".publication"] = ctx.record(publication, p, {"verdict_id": v})
    return https.sanitize(ctx.records)

def materialized(root, directory):
    # The graph identifies the configured Bazel output directory. The
    # convenience alias may be a parent symlink, but it must denote that
    # exact directory, not another cached build with byte-identical copies.
    out, configured = root / "bazel-bin", root / directory
    try:
        same_directory = (out.is_dir() and configured.is_dir()
                          and out.resolve(strict=True) == configured.resolve(strict=True))
    except OSError as error:
        raise AssertionError("missing exact native configured output directory") from error
    https.require(same_directory, "native bazel-bin alias is not the selected graph output directory")

    def exact(relative):
        p, declared = out / relative, configured / relative
        https.require(not p.is_symlink() and p.is_file() and not declared.is_symlink()
                      and declared.is_file() and p.samefile(declared),
                      "native materialized file is not the exact configured graph artifact")
        return p

    evidence = {"test-list": https.file_digest(exact("fang.tests.test-list"))}
    for target, _ in VERDICTS:
        pub = exact(target)
        verdict = exact(target + ".verdict")
        ledger = Path(str(verdict) + ".axioms")
        https.equal_executables(verdict, pub)
        https.require(not ledger.is_symlink() and (not ledger.exists() or
                      (exact(target + ".verdict.axioms").stat().st_size == 0)),
                      "nonempty/unexpected native axiom ledger")
        evidence[target] = {"verdict": https.file_digest(verdict), "publication": https.file_digest(pub),
                            "axiom_ledger_bytes": 0}
    return evidence

def alias_controls():
    # Finite evidence-checker canaries only. These never replace the actual
    # graph/outputs with synthetic evidence and never touch actual Bazel files.
    with tempfile.TemporaryDirectory(prefix="fang-h2-native-alias-") as temp:
        root = Path(temp)
        directory = Path("bazel-out/candidate/bin")
        producer = root / directory
        decoy = root / "bazel-out/other/bin"
        for folder in (producer, decoy):
            folder.mkdir(parents=True)
            (folder / "fang.tests.test-list").write_bytes(b"0011223344556677 fang::fixture\n")
            for target, _ in VERDICTS:
                path = folder / target
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"proved")
                Path(str(path) + ".verdict").write_bytes(b"proved")
        alias = root / "bazel-bin"
        alias.symlink_to(producer, target_is_directory=True)
        baseline = materialized(root, directory)
        def refused(label):
            try:
                materialized(root, directory)
            except AssertionError:
                return label
            raise AssertionError("accepted wrong native materialization: " + label)
        alias.unlink()
        alias.symlink_to(decoy, target_is_directory=True)
        result = [refused("byte-identical-wrong-configured-directory")]
        alias.unlink()
        alias.symlink_to(producer, target_is_directory=True)
        verdict = producer / "protocol_test_harness.verdict"
        verdict.unlink()
        verdict.symlink_to(decoy / verdict.name)
        result.append(refused("leaf-symlink-to-identical-verdict"))
        verdict.unlink()
        verdict.write_bytes(b"proved")
        listing = producer / "fang.tests.test-list"
        listing.unlink()
        result.append(refused("missing-configured-test-list"))
        listing.write_bytes(b"0011223344556677 fang::fixture\n")
        https.require(materialized(root, directory) == baseline, "restored alias proof bytes changed")
        return result + ["restored-exact-alias"]

def graph_controls(raw, directory, sources):
    # The shared native checker has its own wider finite graph controls.
    # These are controls only for the added exact list/root/Genrule/copy.
    base = check(raw, directory, sources)
    found = []
    def action(candidate, artifact):
        makers = [a for a in candidate["actions"] if artifact in map(int, a.get("outputIds", []))]
        https.require(len(makers) == 1, "control must target one real graph producer")
        return makers[0]
    def mutate_args(candidate, identity, change):
        a = action(candidate, identity)
        a["arguments"] = change(list(https.Graph(candidate).command(a)))
        a.pop("paramFiles", None)
    def mutate_inputs(candidate, identity, change):
        a = action(candidate, identity)
        ids = https.Graph(candidate).inputs(a)
        change(ids)
        maximum = max(int(d["id"]) for d in candidate["depSetOfFiles"]) + 1
        candidate["depSetOfFiles"].append({"id": maximum, "directArtifactIds": sorted(ids)})
        a["inputDepSetIds"] = [maximum]
    def reject(label, change):
        q = copy.deepcopy(raw)
        change(q)
        try:
            check(q, directory, sources)
        except (AssertionError, KeyError, ValueError):
            found.append(label)
        else:
            raise AssertionError("accepted exact native graph mutation: " + label)
    compiler = base["compiler"]["artifact_id"]
    maker_source = base["compiler"]["source_id"]
    maker_setup = base["compiler"]["setup_id"]
    test_list = base["native-test-list"]["artifact_id"]
    source_id = base["native-test-list"]["root_id"]
    other_source = next(i for i in base["native-test-list"]["source_ids"] if i != source_id)
    test_iface = base["native-test-list"]["interfaces"][0]
    verdict = base["protocol_test_harness.verdict"]["artifact_id"]
    theorem = base["fang.theorem"]["artifact_id"]
    for target, _ in VERDICTS:
        pub = base[target + ".publication"]["artifact_id"]
        reject(target + "/noop-copy", lambda q, i=pub: mutate_args(q, i, lambda args:
                   args[:2] + ["true"] + args[3:]))
        reject(target + "/wrong-verdict-copy", lambda q, i=pub: mutate_args(q, i, lambda args:
                   args[:-2] + [args[-2] + ".wrong", args[-1]]))
        reject(target + "/extra-input", lambda q, i=pub: mutate_inputs(q, i, lambda ids: ids.add(source_id)))
    reject("compiler-maker-detached-source", lambda q: mutate_inputs(q, compiler, lambda ids: ids.remove(maker_source)))
    reject("compiler-maker-detached-setup", lambda q: mutate_inputs(q, compiler, lambda ids: ids.remove(maker_setup)))
    reject("compiler-maker-extra-input", lambda q: mutate_inputs(q, compiler, lambda ids: ids.add(source_id)))
    reject("compiler-maker-wrong-env", lambda q: action(q, compiler).__setitem__(
        "environmentVariables", [{"key": "PATH", "value": "/tmp"}]))
    reject("compiler-maker-no-op", lambda q: mutate_args(q, compiler, lambda args: args[:2] + ["true"]))
    reject("proof-root-flag-missing", lambda q: mutate_args(q, theorem, lambda args: args[:-2] + args[-1:]))
    reject("proof-root-flag-repeated", lambda q: mutate_args(q, theorem, lambda args:
        args[:-2] + ["--untracked"] + args[-2:]))
    reject("proof-root-wrong-path", lambda q: mutate_args(q, theorem, lambda args:
        args[:-1] + [https.Graph(q).path(other_source)]))
    reject("proof-root-nonfinal", lambda q: mutate_args(q, theorem, lambda args:
        args[:2] + args[-2:] + args[2:-2]))
    reject("test-list-wrong-producer-role", lambda q: action(q, test_list).__setitem__("mnemonic", "Genrule"))
    reject("test-list-detached-compiler", lambda q: mutate_inputs(q, test_list, lambda ids: ids.remove(compiler)))
    reject("test-list-missing-root", lambda q: mutate_inputs(q, test_list, lambda ids: ids.remove(source_id)))
    reject("test-list-missing-other-source", lambda q: mutate_inputs(q, test_list, lambda ids: ids.remove(other_source)))
    reject("test-list-extra-input", lambda q: mutate_inputs(q, test_list, lambda ids: ids.add(verdict)))
    reject("test-list-missing-interface", lambda q: mutate_inputs(q, test_list, lambda ids: ids.remove(test_iface)))
    reject("test-list-missing-tests", lambda q: mutate_args(q, test_list, lambda args: [a for a in args if a != "--tests"]))
    reject("test-list-wrong-root", lambda q: mutate_args(q, test_list, lambda args:
        args[:-1] + [https.Graph(q).path(other_source)]))
    reject("test-list-wrong-env", lambda q: action(q, test_list).__setitem__("environmentVariables", []))
    # Equivalent order independent of the graph's serialized action rows.
    q = copy.deepcopy(raw)
    q["actions"].reverse()
    https.require(check(q, directory, sources) == base, "reordered native graph not equivalent")
    return found + ["reordered-actions-accepted"]

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("graph", type=Path)
    parser.add_argument("record", type=Path)
    parser.add_argument("--native-log", required=True, type=Path)
    args = parser.parse_args()
    raw = json.loads(args.graph.read_bytes())
    graph = native.Graph(raw)
    dirs = {Path(p).parent for p in graph.paths.values() if
            re.fullmatch(r"bazel-out/[^/]+/bin/protocol_test_harness\.verdict", p)}
    https.require(len(dirs) == 1, "wrong native selected output directory")
    directory = next(iter(dirs))
    sources = https.git_sources()
    built = materialized(ROOT, directory)
    observed = owner_check.native(subprocess.CompletedProcess([], 0, args.native_log.read_text()), ROOT)
    https.require(built["test-list"]["sha256"] == observed["test_list_sha256"],
                  "native runner inventory not bound to exact materialized test-list")
    list_controls = owner_check.list_controls(owner_check.regular(ROOT / "bazel-bin/fang.tests.test-list"), observed)
    record = {"actual": check(raw, directory, sources),
              "graph_controls": graph_controls(raw, directory, sources),
              "materialized": built,
              "native_runner": {"executed": [n.replace("::", "/") for n in observed["executed"]],
                                "ignored": [n.replace("::", "/") for n in observed["ignored"]],
                                "expected_panics": [n.replace("::", "/") for n in observed["expected_panics"]],
                                "passed_count": observed["passed_count"], "failed_count": observed["failed_count"],
                                "test_list_sha256": observed["test_list_sha256"], "log_sha256": observed["log_sha256"]},
              "native_list_controls": list_controls,
              "materialization_controls": https.materialization_controls() + alias_controls(),
              "graph_sha256": hashlib.sha256(args.graph.read_bytes()).hexdigest()}
    args.record.write_text(json.dumps(https.sanitize(record), indent=2, sort_keys=True) + "\n")
    print("Exact native source inventory, pinned compiler/logic and materialized proof publications checked")

if __name__ == "__main__":
    main()
