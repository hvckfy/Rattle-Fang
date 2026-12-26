"""Exact hosted base/head native proof, configured native roster and physical wrapper."""
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import stat
import subprocess
import sys
if not sys.flags.isolated or not sys.dont_write_bytecode:
    raise SystemExit("Require -I -B before sibling imports")
sys.path.insert(0,str(Path(__file__).resolve().parent))
from strict_build_inputs import canonical_json, exact_json, digest, write_new, require, RATTLE, RATTLE_COMPILER_SHA256 as COMPILER
import strict_graph as sg

BASE="44a05d44f40c29222fc4e12f43330af151babfae"
HEAD="fd7354c84b7c6fcbfd02c9ab92ecafb5dc5606d3"
TREES={"base":"456f037e5a56e7f24012c2ed569e35e0861daadb","head":"a148caadf872f01877e2e2402d49756d0b7d28ef"}
REVISIONS={"base":BASE,"head":HEAD}
NEW_NAMES={"fang::buffered_connection_policy_preserves_stop_gate_and_wire",
           "fang::deferred_stream_and_upgrade_keep_original_admission_scope",
           "fang::protocol::single_connection_policy_matches_both_original_predicates"}
ROSTER_SHA={"base":"604ff3ccdefad200ee2399c6c4f7c589039cf739a3321f8d87cac689cb89198d",
            "head":"9d39e8435c5c858a7281250d41526c9f404874f65a5c46444c0035c92d9becfa"}
ROSTER_COUNT={"base":293,"head":296}
CHECKER_SHA={"tests/readiness_identity/check_proofs.py":"98cb8102d54def7d1e282ad390ca575f85f34839fe5fc02a1756212730a71fe1",
             "tests/readiness_identity/shard_gate.py":"0331946dc6e401520d35137a16245aa6748eabc416e9977171fa962b86b94356"}
RUNNER_BLOB="e44204f133c23227190ac2bcdcb00914b4e54d56"
DOWNLOAD=r"--remote_download_regex=^bazel-out/[^/]+/bin/(protocol_test_harness([.]verdict)?|protocol_test_io_harness([.]verdict)?|protocol_test[.]sh|fang[.]tests[.]test-list|tests/exchange_loopback([.]verdict)?|tests/exchange_loopback_test[.]sh|external/rattle[^/]*/rattle)$"

def need(ok,why):
    if not ok: raise ValueError(why)
def sha(raw): return hashlib.sha256(raw).hexdigest()
def blob(raw): return hashlib.sha1(f"blob {len(raw)}\0".encode()+raw).hexdigest()
decode=exact_json
def git(root,*args):
    return subprocess.check_output(["git","-C",str(root),"--no-replace-objects",*args],stderr=subprocess.PIPE,timeout=120)
def bounded(path,limit=16*1024*1024,empty=False):
    need(path.is_file() and not path.is_symlink() and (empty or path.stat().st_size>0)
         and path.stat().st_size<=limit,"absent or unbounded exact native evidence")
    return path.read_bytes()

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


def clean_source(work):
    return not git(work,"status","--porcelain=v1","-z","--untracked-files=all","--ignored=matching")


def empty_io_image(raw):
    # This pinned root has no io-clause tests; _harness emits its empty
    # optional image. A nonempty image would require an independently
    # selected proof graph, not the verified plain-harness scope.
    need(raw==b"", "nonempty unbound optional IO harness")
    return {"bytes":0,"sha256":sha(raw)}


def wrapper_receipt(work, verdict, output):
    # Pinned _test_impl emits this exact shell and runfiles. The actual
    # wrapper invokes both harnesses with the configured test-list.
    configured=Path(verdict["output"]).parent
    script=work/configured/"protocol_test.sh"
    alias=work/"bazel-bin"/"protocol_test.sh"
    raw=bounded(script, 4096)
    need(alias.is_file() and not alias.is_symlink() and script.samefile(alias)
         and script.stat().st_mode & 0o111, "wrong actual native wrapper")
    m=re.fullmatch(rb'#!/bin/sh\nexec (\.\./rattle[A-Za-z0-9._+~-]*/bazel/run_tests\.sh) protocol_test_harness protocol_test_io_harness fang\.tests\.test-list "\$@"\n',raw)
    need(m is not None, "wrong pinned native wrapper commands")
    rf=Path(str(alias)+".runfiles")/"_main"
    need(rf.is_dir(), "missing actual native runfiles")
    checks={}
    for name in ("protocol_test_harness", "protocol_test_io_harness", "fang.tests.test-list"):
        materialized=work/configured/name
        linked=rf/name
        need(materialized.is_file() and not materialized.is_symlink() and linked.is_file()
             and linked.samefile(materialized), "detached native wrapper runfile")
        data=bounded(materialized, 32*1024*1024, empty=(name=="protocol_test_io_harness"))
        if name=="protocol_test_io_harness":
            checks[name]=empty_io_image(data)
            (output/"io-harness.elf").write_bytes(data)
        else:
            checks[name]={"bytes":len(data),"sha256":sha(data)}
    runner=rf/m[1].decode("ascii")
    need(runner.is_file() and 0<runner.stat().st_size<=32768, "missing actual pinned Rattle test runner")
    runner_data=runner.read_bytes()
    need(blob(runner_data)==RUNNER_BLOB, "wrong actual pinned Rattle test runner")
    (output/"run-tests.sh").write_bytes(runner_data)
    (output/"wrapper.sh").write_bytes(raw)
    return {"wrapper_sha256":sha(raw), "runner_git_blob":RUNNER_BLOB, "runfiles":checks}



def configured_names(raw):
    names=[];ids=set()
    for line in raw.decode("utf-8","strict").splitlines():
        words=line.split()
        need(2<=len(words)<=4 and re.fullmatch(r"[a-f0-9]{16}",words[0]) and words[0] not in ids
             and re.fullmatch(r"fang::[A-Za-z0-9_:]+",words[1]) and words[1] not in names
             and (len(words)==2 or words[2]=="panics")
             and (len(words)<4 or re.fullmatch(r"(?:[a-f0-9]{2})+",words[3])),
             "malformed native name/ID/optional panic")
        names.append(words[1]);ids.add(words[0])
    need(len(names)>200,"unexpectedly incomplete native roster")
    return names

def check_image(work,arm):
    need(git(work,"rev-parse","HEAD").decode().strip()==REVISIONS[arm]
         and git(work,"rev-parse","HEAD^{tree}").decode().strip()==TREES[arm]
         and not git(work,"status","--porcelain=v1","-z","--untracked-files=no")
         and blob(bounded(work/"src/lib.rt"))==({"base":"f39d19d294bfa6554c7ccf068623deb933516871",
             "head":"3f56933db165b9a4e271cebcf812d7bbd9dbea21"}[arm])
         and blob(bounded(work/"src/protocol.rt"))==({"base":"e4f2489897a58af20b0cb8ee1adb111cb3f2a8b0",
             "head":"728680ccace29bd134a4500ca9296e3515e1d18c"}[arm]),
         "wrong exact source/tree or tracked checkout state")

def call(work, argv, output, timeout=1800):
    with output.open("xb") as file:
        result=subprocess.run(argv,cwd=work,stdout=file,stderr=subprocess.STDOUT,timeout=timeout)
    need(result.returncode==0,"actual native command failed: "+output.name)
    return bounded(output)

def one(root,*args):
    return git(root,*args).decode("ascii").strip()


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


def proof(arm, root, output):
    # Construct the exact owned path directly from the fixed arm label.
    work=root/("native-"+arm)/"native"
    work.parent.mkdir()
    out=output/("native-"+arm)
    out.mkdir()
    subprocess.run(["git","worktree","add","--detach",str(work),REVISIONS[arm]],check=True,timeout=180)
    check_image(work,arm);need(clean_source(work),"unclean prebuild native source")
    for path, expected in CHECKER_SHA.items():
        need(sha(bounded(work/path))==expected,"native checker source differs")
    checker=runpy.run_path(str(work/"tests/readiness_identity/check_proofs.py"))
    shard=runpy.run_path(str(work/"tests/readiness_identity/shard_gate.py"))
    call(work,[sys.executable,"-I","-B",str(work/"tests/readiness_identity/check_proofs.py"),"--graph-fixtures"],
         out/"finite-graph-controls.log")
    options=["--override_module=rattle="+os.environ["RATTLE_WORKSPACE"],"--sandbox_default_allow_network=false",
             "--color=no","--curses=no","--disk_cache="+str(Path.home()/".cache/rattle-proofs"),DOWNLOAD]
    prefix=["bazel"]
    build=call(work,[*prefix,"build",*options,"//:fang","//:protocol_test_harness","//:protocol_test"],out/"build.log")
    native=call(work,[*prefix,"test",*options,"--nocache_test_results","--test_output=all","//:protocol_test"],out/"native.log")
    exchange=call(work,[*prefix,"test",*options,"--nocache_test_results","--test_output=all","//tests:exchange_loopback_test"],out/"exchange.log")
    exchange_result=exchange_receipt(exchange)
    exchange_raw=bounded(out/"exchange.log")
    generated_before=inspect_native_generated(work,options)
    exchange_path=root/"raw"/("native-"+arm+"-exchange.json")
    with exchange_path.open("xb") as file:
        subprocess.run([*prefix,"aquery",*options,"--output=jsonproto","--include_commandline=true",
                        "--include_artifacts=true","--include_param_files=true","deps(//tests:exchange_loopback_test)"],
                       cwd=work,stdout=file,stderr=subprocess.PIPE,timeout=1200,check=True)
    exec_root=Path(subprocess.check_output([*prefix,"info",*options,"execution_root"],cwd=work,stderr=subprocess.PIPE,timeout=120).decode().strip())
    exchange_graph(work,exec_root,exchange_path,out)
    exchange_path.unlink()
    exchange_testlog=bounded(out/"exchange-test.log")
    begin=list(re.finditer(rb"^=+ Test output for //tests:exchange_loopback_test:$",exchange_raw,re.MULTILINE))
    end=list(re.finditer(rb"^=+$",exchange_raw,re.MULTILINE))
    separator=b"-----------------------------------------------------------------------------\n"
    need(len(begin)==len(end)==1 and exchange_testlog.count(separator)==1 and begin[0].end()<end[0].start()
         and exchange_testlog.split(separator,1)[1]==exchange_raw[begin[0].end()+1:end[0].start()],
         "actual exchange console and test.log differ")
    source=work/"tests/exchange.rt"
    need(source.is_file() and not source.is_symlink() and (exec_root/"tests/exchange.rt").samefile(source)
         and blob(bounded(source))==one(work,"rev-parse","HEAD:tests/exchange.rt"),
         "actual exchange fixture source detached")
    graph_raw=subprocess.check_output([*prefix,"aquery",*options,"--output=jsonproto","--include_commandline=true",
          "--include_artifacts=true","--include_param_files=true","deps(//:fang + //:protocol_test_harness)"],
          cwd=work,stderr=subprocess.PIPE,timeout=1200)
    need(0<len(graph_raw)<=256*1024*1024,"unbounded actual native graph")
    records=checker["check_graph_data"](exact_json(graph_raw))
    v,=(r for r in records if r["step"]=="verdict")
    publication=checker["require_published_bytes"](work,v)
    v["actual_native_publication_bytes"]=publication
    g={"head_sha":REVISIONS[arm],"base_sha":BASE,"rattle_commit":RATTLE,"bazel_version":"9.3.1",
       "raw_graph_sha256":sha(graph_raw),"checked_actions":records}
    need(shard["verify_graph"](g,{"head_sha":REVISIONS[arm],"base_sha":BASE,"rattle_commit":RATTLE,
         "bazel_version":"9.3.1"})==publication,"actual proof graph replay refused")
    need(v["explicit_no_fallback"] is True and v["explicit_axioms"]==[] and v["declared_axiom_ledger"] is False,
         "native nofallback/axioms weakened")
    ledger=work/(v["output"]+".axioms")
    need(not ledger.is_symlink() and (not ledger.exists() or (ledger.is_file() and ledger.stat().st_size==0)),
         "unexpected native axiom ledger")
    baseline=shard["baseline_log_controls"]("readiness-identity",build,native)
    roster=checker["actual_test_roster"](work,native.decode("utf-8"),v,[*options[:-1],checker["NATIVE_DOWNLOAD"]])
    baseline["native_roster"]=roster
    shard["verify_baseline"](baseline,"readiness-identity")
    need(baseline["native_test_count"]==ROSTER_COUNT[arm]
         and baseline["native_inventory_sha256"]==ROSTER_SHA[arm],
         "actual exact original/three-name candidate roster differs from sealed source")
    lista=bounded(work/roster["output"],1024*1024)
    names=configured_names(lista)
    actual=re.findall(rb"^ok[ \t]+(fang::[A-Za-z0-9_:]+)$",native,re.MULTILINE)
    need(names==[name.decode() for name in actual] and len(names)==roster["test_count"] and sha(lista)==roster["list_sha256"],
         "actual configured roster differs from executed native order")
    wrapper=wrapper_receipt(work,v,out)
    verdict=bounded(work/v["output"],32*1024*1024)
    published=bounded(work/v["exact_native_publication"]["output"],32*1024*1024)
    need(verdict==published and publication=={"byte_equal":True,**digest(verdict)}
         and wrapper["runfiles"]["protocol_test_harness"]==digest(verdict)
         and wrapper["runfiles"]["fang.tests.test-list"]==digest(lista),"detached physical proved native wrapper/list")
    marker=b"-----------------------------------------------------------------------------\n"
    test_log=bounded(work/"bazel-testlogs/protocol_test/test.log")
    start=list(re.finditer(rb"^=+ Test output for //:protocol_test:$",native,re.MULTILINE))
    end=list(re.finditer(rb"^=+$",native,re.MULTILINE))
    need(len(start)==len(end)==1 and test_log.count(marker)==1 and start[0].end()<end[0].start()
         and test_log.split(marker,1)[1]==native[start[0].end()+1:end[0].start()],"detached actual native test.log")
    check_image(work,arm)
    generated_after=inspect_native_generated(work,options)
    need(generated_before[0]==generated_after[0],"native generated output identities changed")
    for name,data in (("test-list.txt",lista),("verdict.elf",verdict),("published.elf",published),("test-log.txt",test_log)):
        write_new(out/name,data)
    write_new(out/"graph-receipt.json",canonical_json(g))
    generated=retire_native_generated(work,out,generated_after)
    need(clean_source(work),"native source not fully clean after exact generated cleanup")
    result={"schema":"fang-563-native-proof-v1","arm":arm,"revision":REVISIONS[arm],"tree":TREES[arm],
            "run_id":os.environ["GITHUB_RUN_ID"],"research_commit":os.environ["GITHUB_SHA"],"attempt":os.environ["GITHUB_RUN_ATTEMPT"],
            "baseline":baseline,"publication":publication,"wrapper":wrapper,"names":sorted(names),
            "test_log":digest(test_log),"generated":generated,"graph_receipt":digest((out/"graph-receipt.json").read_bytes()),
            "exchange":exchange_result,"exchange_finite_corruptions_rejected":exchange_controls(),
            "exchange_graph":digest((out/"exchange-proof.json").read_bytes()),
            "actual_no_fallback":True,"actual_axiom_count":0}
    write_new(out/"receipt.json",canonical_json(result))
    subprocess.run(["bazel","shutdown"],cwd=work,check=True,timeout=120)
    need(clean_source(work),"native source changed after shutdown")
    check_image(work,arm)
    return result

def main():
    root=Path(os.environ["RUNNER_TEMP"])/"563"
    output=root/"output"
    a=proof("base",root,output); b=proof("head",root,output)
    need(set(b["names"])==set(a["names"])|NEW_NAMES and not set(a["names"]).intersection(NEW_NAMES)
         and len(b["names"])==len(a["names"])+3,"candidate native roster is not exact baseline plus three tests")
    write_new(output/"native-pair.json",canonical_json({"schema":"fang-563-native-pair-v1","research_commit":os.environ["GITHUB_SHA"],
         "run_id":os.environ["GITHUB_RUN_ID"],"attempt":os.environ["GITHUB_RUN_ATTEMPT"],
         "base":digest((output/"native-base/receipt.json").read_bytes()),"head":digest((output/"native-head/receipt.json").read_bytes()),
         "base_count":len(a["names"]),"head_count":len(b["names"]),"new_tests":sorted(NEW_NAMES),
         "exact_complete_configured_native_rosters":True,"actual_proofs_no_fallback_zero_axioms":True,
         "actual_both_fresh_exchange":True}))
    print("Both exact native proof/actual roster gates PASS; candidate adds exactly three tests.",flush=True)

if __name__=="__main__":
    main()
