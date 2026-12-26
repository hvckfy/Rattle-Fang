#!/usr/bin/env python3
"""CI-only independently compiled native mutation controls for #553.

A theorem/compiler refusal is NOT a native behavioral refusal here. Every
variant needs a successful strict build first, then an uncached actual
Bazel test (exit 3) with the full configured roster and named panics.
"""
import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import stat
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import dual_image as dual
BASE = dual.P
CANDIDATE = dual.I
TREE = dual.I_TREE
PIN = "3237c1496bb7566637d2bacf51c67d8c984d4e56"
INVENTORY = "b4368ea8d91a1e7372d1e4f3eaf97808ac9f1b02e1548814e3090031c4d202ec"
MANIFEST = dual.MUTANTS
SHARDS = ((0, 6), (6, 12), (12, 17), (17, 22))
PATHS = ("src/pool.rt", "src/pool/completion.rt", "src/readiness.rt")
RUNNER_BLOB = "e44204f133c23227190ac2bcdcb00914b4e54d56"
DOWNLOAD = r"--remote_download_regex=^bazel-out/[^/]+/bin/(protocol_test_harness([.]verdict)?|protocol_test_io_harness([.]verdict)?|protocol_test[.]sh|fang[.]tests[.]test-list)$"
NAME = r"fang::[A-Za-z0-9_:]+"
HEX40 = re.compile(r"[0-9a-f]{40}")
HEX64 = re.compile(r"[0-9a-f]{64}")
BUILD_OK = re.compile(r"^INFO: Build completed successfully, [1-9][0-9]* total actions?$", re.M)
TEST_DONE = re.compile(r"^INFO: Build completed, 1 test FAILED, [1-9][0-9]* total actions?$", re.M)
TEST_FAILED = re.compile(r"^//:protocol_test[ \t]+FAILED in [0-9]+(?:\.[0-9]+)?s$", re.M)
EXECUTED = "Executed 1 out of 1 test: 1 fails locally."
NATIVE_HEADER = "==================== Test output for //:protocol_test:"
NATIVE_FOOTER = "=" * 80
RUNNER_OUTPUT = "INFO: From Testing //:protocol_test:"
TEST_LOG_PATH = r"/[A-Za-z0-9._+~/\-]+/execroot/_main/bazel-out/[A-Za-z0-9._+~-]+/testlogs/protocol_test/test[.]log"
RUNNER_FAILED = re.compile(r"FAIL: //:protocol_test \(Exit 1\) \(see ("+TEST_LOG_PATH+r")\)")
LOG_LINE = re.compile(r"[ \t]+("+TEST_LOG_PATH+r")")
STATUS_HINT = re.compile(r"\bBuild[ \t]+(?:completed|did[ \t]+not[ \t]+complete)\b"
                         r"|\bExecuted\b|\bFinished[ \t]+with\b|\bTest[ \t]+output[ \t]+for\b"
                         r"|\bFrom[ \t]+Testing\b|/testlogs/[^\r\n]*test[.]log", re.I)
TARGET_HINT = re.compile(r"^[ \t]*(?:\[[^\r\n]*?\][ \t]*)*(?:(?:INFO|ERROR|WARNING):[ \t]*)?"
                         r"(?:(?:@[^ \t]+)?//|(?:FAIL|PASS|TIMEOUT|FLAKY)\b|=+)", re.I)
PROGRESS = r"^[ \t]*(?:\[[ \t]*\d[\d,]*[ \t]*/[ \t]*\d[\d,]*[ \t]*\][ \t]*)*"
FATAL = re.compile(PROGRESS + r"(?:ERROR:|fatal\b|panic(?:ked)?\b|internal compiler error\b|segmentation fault\b|killed\b)", re.M | re.I)
PANIC = re.compile(r"panicked(?: at [^\r\n:]+:[1-9][0-9]*:[1-9][0-9]*:|: [^\r\n]+)")
ID = re.compile(r"[a-z0-9][a-z0-9-]{0,80}")
IDENT = {"GIT_AUTHOR_NAME": "Fang research", "GIT_AUTHOR_EMAIL": "research@example.invalid",
         "GIT_COMMITTER_NAME": "Fang research", "GIT_COMMITTER_EMAIL": "research@example.invalid",
         "GIT_AUTHOR_DATE": "2026-12-26T00:00:00+00:00", "GIT_COMMITTER_DATE": "2026-12-26T00:00:00+00:00"}


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def blob(raw):
    return hashlib.sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest()


def unique_object(items):
    result = {}
    for key, value in items:
        need(key not in result, "duplicate JSON key")
        result[key] = value
    return result


def decode(raw):
    return json.loads(raw, object_pairs_hook=unique_object)


def bounded(path, limit=16*1024*1024, empty=False):
    need(path.is_file() and not path.is_symlink() and (empty or path.stat().st_size > 0)
         and path.stat().st_size <= limit, "missing or unbounded ordinary evidence")
    return path.read_bytes()


def write_json(path, value):
    with path.open("x", encoding="utf-8") as file:
        json.dump(value, file, sort_keys=True, indent=2, allow_nan=False)
        file.write("\n")


def git(work, *words, env=None, data=None):
    return subprocess.check_output(["git", "-C", str(work), *words], input=data, stderr=subprocess.PIPE,
                                   env=env, timeout=120)


def rev(work, word):
    return git(work, "rev-parse", word).decode("ascii").strip()


def context():
    ctx=dual.context()
    return {**ctx,"head":CANDIDATE,"tree":TREE,"canonical_head":dual.P,"canonical_tree":dual.P_TREE,
            "projection_manifest_sha256":dual.PROJECTION,"mutation_manifest_sha256":MANIFEST}


def static_roster():
    return dual.roster("witness")


def manifest(names):
    raw = bounded(HERE / "native-mutants.json", 128*1024)
    need(sha(raw) == MANIFEST, "wrong exact mutation manifest")
    value = decode(raw)
    need(set(value) == {"schema", "candidate", "candidate_tree", "mutants"}
         and value["schema"] == 1 and value["candidate"] == CANDIDATE
         and value["candidate_tree"] == TREE and type(value["mutants"]) is list
         and len(value["mutants"]) == 22, "wrong exact mutation design")
    ids, commits, trees = set(), set(), set()
    for shard, (start, end) in enumerate(SHARDS):
        for row in value["mutants"][start:end]:
            need(set(row) == {"id", "path", "old", "new", "mutant_blob", "mutant_sha256",
                              "required_native_failures", "tree", "commit", "shard"}
                 and ID.fullmatch(row["id"]) and row["id"] not in ids
                 and row["path"] in PATHS and row["shard"] == shard
                 and HEX40.fullmatch(row["commit"]) and HEX40.fullmatch(row["tree"])
                 and row["commit"] not in commits and row["tree"] not in trees
                 and HEX40.fullmatch(row["mutant_blob"]) and HEX64.fullmatch(row["mutant_sha256"])
                 and row["old"] and row["old"] != row["new"]
                 and type(row["required_native_failures"]) is list
                 and row["required_native_failures"]
                 and len(set(row["required_native_failures"])) == len(row["required_native_failures"])
                 and set(row["required_native_failures"]) <= set(names), "malformed or duplicate mutation")
            src = dual.source_bytes("witness",row["path"])
            anchor, replacement = row["old"].encode(), row["new"].encode()
            need(src.count(anchor) == 1, "wrong unique mutation anchor")
            mutated = src.replace(anchor, replacement)
            need(blob(mutated) == row["mutant_blob"] and sha(mutated) == row["mutant_sha256"],
                 "wrong exact mutated bytes")
            dual.mutation_projection(row,mutated)
            ids.add(row["id"]); commits.add(row["commit"]); trees.add(row["tree"])
    return value["mutants"]


def status_inventory(lines):
    # Bazel 9.3.1 UiStateTracker and TerminalTestResultNotifier emit
    # separate BuildComplete and terminal test summary events. Admit
    # only canonical status rows, not near-misses or competing outcomes.
    statuses=[]
    for line in lines:
        if BUILD_OK.fullmatch(line): statuses.append(("build-ok",None))
        elif TEST_DONE.fullmatch(line): statuses.append(("build-failed-test",None))
        elif TEST_FAILED.fullmatch(line): statuses.append(("target-failed",None))
        elif line==EXECUTED: statuses.append(("executed-one-failed-locally",None))
        elif line==RUNNER_OUTPUT: statuses.append(("runner-output",None))
        elif (match:=RUNNER_FAILED.fullmatch(line)) is not None:
            need(not any(part in (".","..") for part in match[1].split("/")), "invalid runner failure test.log path")
            statuses.append(("runner-fail-exit-1",match[1]))
        elif (match:=LOG_LINE.fullmatch(line)) is not None:
            need(not any(part in (".","..") for part in match[1].split("/")), "invalid terminal test.log path")
            statuses.append(("test-log-path",match[1]))
        elif STATUS_HINT.search(line) or TARGET_HINT.match(line):
            raise ValueError("unexpected, malformed or contradictory Bazel status row")
    return statuses


def build_result(raw, code):
    text = raw.decode("utf-8", errors="strict")
    need(type(code) is int and code == 0 and text.endswith("\n") and "\r" not in text and "\x00" not in text
         and not FATAL.search(text) and status_inventory(text.split("\n"))==[("build-ok",None)],
         "strict mutant build did not complete successfully")
    return {"exit": code, "bytes": len(raw), "sha256": sha(raw)}


def native_status(raw):
    text=raw.decode("utf-8",errors="strict")
    need(text.endswith("\n") and "\r" not in text and "\x00" not in text, "noncanonical native log line endings")
    start=list(re.finditer(r"^"+re.escape(NATIVE_HEADER)+r"$",text,re.M))
    end=list(re.finditer(r"^"+re.escape(NATIVE_FOOTER)+r"$",text,re.M))
    need(len(start)==len(end)==1 and start[0].end()<end[0].start(), "wrong actual native failure envelope")
    before=text[:start[0].start()]
    after=text[end[0].end():]
    need(not FATAL.search(before+after) and "(cached)" not in before+after,
         "compiler/timeout/cached evidence outside native test envelope")
    pre=status_inventory(before.split("\n"))
    need(len(pre)==2 and pre[0][0]=="runner-fail-exit-1" and pre[1]==("runner-output",None),
         "missing exact actual runner failure before native body")
    path=pre[0][1]
    result=status_inventory(after.split("\n"))
    build=("build-failed-test",None)
    notified=[("target-failed",None),("test-log-path",path),("executed-one-failed-locally",None)]
    # Both orders of the pinned BuildComplete and test notifier are
    # allowed. The notifier's own target/path/executed sequence is fixed.
    need(result==[build]+notified or result==notified+[build],
         "wrong ordered canonical native failure status inventory")
    return text,start[0],end[0],path,[name for name,_ in result]


def native_failure(raw, code, names, expected, actual_test_log):
    need(type(code) is int and code == 3, "not a fresh actual Bazel local test failure")
    text,start,end,_,order=native_status(raw)
    # Bazel 9.3.1 TestLogHelper removes exactly this local test-log header
    # delimiter before printing the console envelope. Bind the real file,
    # not only a string that resembles named test results.
    marker=b"-----------------------------------------------------------------------------\n"
    need(actual_test_log.count(marker)==1 and
         actual_test_log.split(marker,1)[1]==text[start.end()+1:end.start()].encode("utf-8"),
         "actual local test.log differs from console native body")
    body_text=text[start.end():end.start()]
    need(body_text.endswith("\n"), "unterminated native failure body")
    body=body_text.split("\n")[:-1]
    need(body and body[0]=="" and len(body)>=3, "missing actual native failure body")
    summary=re.fullmatch(r"(0|[1-9][0-9]*) passed, ([1-9][0-9]*) failed",body[-1])
    need(summary is not None, "missing exact failed native summary")
    observed, failed, diagnostic = [], [], []
    for line in body[1:-1]:
        need(len(line) <= 8192 and all(ord(ch) >= 32 or ch == "\t" for ch in line),
             "invalid bounded test output line")
        positive = re.fullmatch(r"ok[ \t]+("+NAME+r")", line)
        negative = re.fullmatch(r"FAILED[ \t]+("+NAME+r"): panicked", line)
        if positive:
            need(not diagnostic, "panic diagnostic without failed test")
            observed.append(positive[1])
        elif negative:
            need(diagnostic and PANIC.fullmatch(diagnostic[0]) is not None,
                 "named test failure without actual Rattle panic diagnostic")
            observed.append(negative[1])
            failed.append(negative[1])
            diagnostic = []
        else:
            core_dump=line=="timeout: the monitored command dumped core"
            need(not re.match(r"^(?:ok[ \t]|FAILED\b|ignored\b|[0-9]+ passed,)", line)
                 and not STATUS_HINT.search(line) and (core_dump or not TARGET_HINT.match(line))
                 and (diagnostic or PANIC.fullmatch(line) is not None)
                 and len(diagnostic) < 64, "unknown test line or unexpected native outcome")
            # GNU timeout reports the actual SIGILL panic this way. It is
            # not its external timeout status (which is never accepted).
            if line.startswith("timeout:"):
                need(line=="timeout: the monitored command dumped core" and diagnostic,
                     "unexpected native timeout diagnostic")
            need(not diagnostic or diagnostic[-1]!="timeout: the monitored command dumped core",
                 "unexpected line after actual core-dump diagnostic")
            diagnostic.append(line)
    need(not diagnostic and len(observed) == len(set(observed)) == len(names) == 320
         and set(observed) == set(names) and set(expected) <= set(failed)
         and int(summary[1])+int(summary[2]) == 320 and int(summary[2]) == len(failed)
         and len(failed) == len(set(failed)), "incomplete native roster or missing targeted actual refusal")
    return {"exit": code, "bytes": len(raw), "sha256": sha(raw),
            "native_count": len(observed), "passed": int(summary[1]), "failed": sorted(failed),
            "test_log_sha256":sha(actual_test_log), "test_log_bytes":len(actual_test_log),
            "terminal_status_order":order,
            "reported_names": observed, "required_failures": list(expected)}


def parse_list(raw, expected):
    # Pinned compiler/cli/rattle/src/testing.rt list_of writes 16 lowercase
    # hex digits, one space and the name. An expected panic writes exactly
    # " panics " plus an even-length lowercase hex byte string (possibly
    # empty). Ignored tests and noncanonical rows are not this roster.
    text=raw.decode("utf-8",errors="strict")
    need(text.endswith("\n"), "unterminated native test-list")
    names,ids=[],set()
    for line in text.split("\n")[:-1]:
        match=re.fullmatch(r"([0-9a-f]{16}) ("+NAME+r")(?: panics ((?:[0-9a-f]{2})*))?",line)
        need(match is not None and match[1] not in ids, "malformed or ignored configured test-list row")
        ids.add(match[1]);names.append(match[2])
    need(len(expected) in (317,320) and len(names)==len(set(names))==len(expected)
         and set(names)==set(expected), "wrong exact materialized image test roster")
    return names


def empty_io_image(raw):
    # This pinned root has no io-clause tests; _harness emits its empty
    # optional image. A nonempty image would require an independently
    # selected proof graph, not the verified plain-harness scope.
    need(raw==b"", "nonempty unbound optional IO harness")
    return {"bytes":0,"sha256":sha(raw)}


def command(work, words, output, timeout, env=None):
    try:
        p = subprocess.run(words, cwd=work, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           env=env, timeout=timeout)
    except subprocess.TimeoutExpired as error:
        raw = error.stdout or b""
        if len(raw) <= 16*1024*1024:
            output.write_bytes(raw)
        raise ValueError("bounded hosted command timed out") from None
    need(len(p.stdout) <= 16*1024*1024, "unbounded hosted command output")
    output.write_bytes(p.stdout)
    return p.returncode, p.stdout


def query(work, words, expr):
    p = subprocess.run([*words, "--output=jsonproto", "--include_commandline=true", "--include_artifacts=true",
                        "--include_param_files=true", expr], cwd=work,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=1200)
    need(p.returncode == 0 and 0 < len(p.stdout) <= 128*1024*1024, "actual configured graph query failed")
    return p.stdout


def list_receipt(work, raw, verdict, checker, names, output):
    value = decode(raw)
    indexed, expand = checker["indexed"], checker["expand_args"]
    fragments = indexed(value["pathFragments"]); artifacts = indexed(value["artifacts"]); targets = indexed(value["targets"])
    def path(number):
        ident = int(artifacts[int(number)]["pathFragmentId"])
        seen, pieces = set(), []
        while ident:
            need(ident not in seen and ident in fragments, "bad configured test-list path")
            seen.add(ident); item=fragments[ident]; label=item["label"]
            need(isinstance(label, str) and label and not any(p in ("",".","..") for p in label.split("/")),
                 "bad configured path component")
            pieces.append(label); ident=int(item.get("parentId",0))
        return "/".join(reversed(pieces))
    configured = Path(verdict["output"]).parent
    need(len(configured.parts) == 3 and configured.parts[0] == "bazel-out" and configured.parts[-1] == "bin",
         "wrong configured mutant native directory")
    name = str(configured/"fang.tests.test-list")
    found = [(int(o),a) for a in value["actions"] for o in a.get("outputIds",[]) if path(o)==name]
    need(len(found) == 1, "missing or duplicate mutant test-list producer")
    number, action = found[0]; argv = expand(action)
    def selected(flag):
        positions=[i for i,w in enumerate(argv) if w==flag]
        need(len(positions)==1 and positions[0]+1<len(argv), "missing exact test-list selector")
        return argv[positions[0]+1]
    need(targets[int(action["targetId"])]["label"] == "//:fang.tests" and action["mnemonic"] == "RattleTestList"
         and [int(x) for x in action["outputIds"]] == [number]
         and len(argv)>=3 and re.fullmatch(re.escape(str(configured))+r"/external/rattle[^/]*/rattle",argv[0])
         and argv[1]=="test-list" and selected("--crate-name")=="fang" and selected("--output")==name
         and argv.count("--tests")==1 and argv[-1]=="src/lib.rt"
         and not any(w in ("--fallback","--axiom","--if-io-tests","--only","--trial") for w in argv),
         "wrong exact mutant test-list role")
    actual, alias = work/name, work/"bazel-bin"/"fang.tests.test-list"
    need(actual.is_file() and not actual.is_symlink() and alias.is_file() and not alias.is_symlink()
         and actual.samefile(alias) and actual.parent.resolve(strict=True)==(work/"bazel-bin").resolve(strict=True),
         "detached actual mutant test-list output")
    data = bounded(actual, 1024*1024)
    roster = parse_list(data, names)
    (output/"test-list.txt").write_bytes(data)
    return {"output":name, "output_id":number, "owner":"//:fang.tests", "mnemonic":"RattleTestList",
            "raw_graph_sha256":sha(raw), "list_sha256":sha(data), "test_count":len(roster),
            "inventory_sha256":INVENTORY}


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


def run_variant(root, scratch, out, item, names, ctx):
    name=item["id"]; target=out/name; target.mkdir()
    work=scratch/(name+"-tree"); output_base=scratch/(name+"-bazel")
    phase="checkout"; made=False
    def phase_receipt(status):
        value={"schema":1, **ctx, "id":name, "phase":phase, "status":status}
        path=target/"phase.json"
        tmp=target/"phase.tmp"
        tmp.write_text(json.dumps(value, sort_keys=True)+"\n")
        tmp.replace(path)
    try:
        phase_receipt("running")
        git(root, "worktree", "add", "--detach", str(work), CANDIDATE)
        made=True
        need(rev(work,"HEAD")==CANDIDATE and rev(work,"HEAD^{tree}")==TREE
             and dual.clean_source(work), "wrong clean candidate checkout")
        phase="exact-mutant-source"; phase_receipt("running")
        source=work/item["path"]
        original=bounded(source)
        need(original==git(work,"show",CANDIDATE+":"+item["path"])
             and original.count(item["old"].encode())==1, "wrong exact candidate source")
        data=original.replace(item["old"].encode(),item["new"].encode())
        need(sha(data)==item["mutant_sha256"] and blob(data)==item["mutant_blob"], "wrong exact mutant bytes")
        source.write_bytes(data)
        projection=dual.mutation_projection(item,data)
        write_json(target/"projection.json",projection)
        git(work,"add","--",item["path"])
        actual_tree=git(work,"write-tree").decode("ascii").strip()
        need(actual_tree==item["tree"], "wrong exact separate mutant tree")
        mutant=git(work,"-c","commit.gpgSign=false","commit-tree",actual_tree,"-p",CANDIDATE,
                   "-m","Research mutation "+name,env=dict(os.environ,**IDENT)).decode("ascii").strip()
        need(mutant==item["commit"], "wrong exact local-only mutant commit")
        git(work,"reset","--hard",mutant)
        def exact_source(post_build=False):
            need(rev(work,"HEAD")==mutant and rev(work,"HEAD^{tree}")==item["tree"]
                 and rev(work,"HEAD^")==CANDIDATE and
                 git(work,"diff","--name-only",CANDIDATE,mutant).decode().splitlines()==[item["path"]]
                 and not git(work,"status","--porcelain=v1","-z","--untracked-files=no")
                 and sha(bounded(source))==item["mutant_sha256"], "changed exact mutant source")
            if post_build:
                return dual.inspect_generated_state(work,name+"-tree",prefix,options,output_base)
            need(dual.clean_source(work),"unexpected prebuild mutant source state")
        exact_source()
        checker=runpy.run_path(str(work/"tests/readiness_identity/check_proofs.py"))
        shard=runpy.run_path(str(work/"tests/readiness_identity/shard_gate.py"))
        need(tuple(checker["NATIVE_NAMES"])==tuple(names), "wrong exact mutant checker roster")
        env=dict(os.environ,FANG_PROOF_HEAD=mutant,FANG_PROOF_BASE=CANDIDATE)
        prefix=["bazel","--output_base="+str(output_base)]
        options=["--override_module=rattle="+os.environ["RATTLE_WORKSPACE"],
                 "--sandbox_default_allow_network=false","--color=no","--curses=no",
                 "--disk_cache="+str(Path.home()/".cache/rattle-proofs"),DOWNLOAD]
        phase="strict-proof-compile"; phase_receipt("running")
        code,raw=command(work,[*prefix,"build",*options,"//:fang","//:protocol_test_harness","//:protocol_test"],
                         target/"build.log",1800,env)
        build=build_result(raw,code)
        exact_source(True)
        phase="actual-native-execution"; phase_receipt("running")
        code,raw=command(work,[*prefix,"test",*options,"--nocache_test_results","--test_output=all","//:protocol_test"],
                         target/"native.log",1200,env)
        test_path=work/"bazel-testlogs"/"protocol_test"/"test.log"
        test_log=bounded(test_path)
        (target/"test-log.txt").write_bytes(test_log)
        native=native_failure(raw,code,names,item["required_native_failures"],test_log)
        reported_path=Path(native_status(raw)[3])
        need(reported_path.is_file() and not reported_path.is_symlink() and reported_path.samefile(test_path),
             "actual runner failure path not the retained local test.log")
        exact_source(True)
        phase="strict-graph-publication"; phase_receipt("running")
        raw_graph=query(work,[*prefix,"aquery",*options],"deps(//:fang + //:protocol_test_harness)")
        graph_path=scratch/(name+"-raw-graph.json")
        graph_path.write_bytes(raw_graph)
        code,stdout=command(work,[sys.executable,"-I","-B",str(work/"tests/readiness_identity/check_proofs.py"),
                                "--proof-graph",str(graph_path),"--proof-report",str(target/"graph.json")],
                            target/"graph-check.log",1200,env)
        need(code==0, "strict actual mutant proof graph refused")
        graph_path.unlink()
        graph=decode(bounded(target/"graph.json"))
        need(graph["raw_graph_sha256"]==sha(raw_graph), "wrong raw graph linkage")
        publication=shard["verify_graph"](graph,{"head_sha":mutant,"base_sha":CANDIDATE,
                                               "rattle_commit":PIN,"bazel_version":"9.3.1"})
        verdict,=(r for r in graph["checked_actions"] if r["step"]=="verdict")
        ledger=work/(verdict["output"]+".axioms")
        need(not ledger.is_symlink() and (not ledger.exists() or (ledger.is_file() and ledger.stat().st_size==0)),
             "unexpected mutant axiom ledger")
        ledger_state="empty" if ledger.exists() else "absent"
        v=bounded(work/verdict["output"],32*1024*1024)
        published=bounded(work/verdict["exact_native_publication"]["output"],32*1024*1024)
        need(v==published and sha(v)==verdict["actual_native_publication_bytes"]["sha256"],
             "detached materialized mutant publication")
        (target/"verdict.elf").write_bytes(v); (target/"published.elf").write_bytes(published)
        exec_root=Path(subprocess.check_output([*prefix,"info",options[0],"execution_root"],cwd=work,text=True,
                                             stderr=subprocess.PIPE,timeout=120).strip())
        actual_source=exec_root/item["path"]
        need(actual_source.is_file() and actual_source.samefile(source)
             and sha(actual_source.read_bytes())==item["mutant_sha256"], "detached actual mutated source input")
        phase="native-list-wrapper"; phase_receipt("running")
        list_raw=query(work,[*prefix,"aquery",*options],'mnemonic("RattleTestList", deps(//:protocol_test))')
        roster=list_receipt(work,list_raw,verdict,checker,names,target)
        configured_names=parse_list(bounded(target/"test-list.txt"),names)
        need(configured_names==native["reported_names"], "native execution order differs from configured list")
        wrapper=wrapper_receipt(work,verdict,target)
        need(wrapper["runfiles"]["protocol_test_harness"]["sha256"]==sha(v)
             and wrapper["runfiles"]["fang.tests.test-list"]["sha256"]==roster["list_sha256"],
             "native wrapper uses detached proof or list")
        generated=exact_source(True)
        phase="cleanup"; phase_receipt("running")
        cleanup=subprocess.run([*prefix,"clean","--expunge"],cwd=work,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=300)
        need(cleanup.returncode==0, "owned mutant Bazel cleanup failed")
        git(root,"worktree","remove","--force",str(work))
        made=False
        result={"schema":1,**ctx,"id":name,"shard":item["shard"],"mutant":mutant,
                "mutant_tree":item["tree"],"source_path":item["path"],"source_sha256":item["mutant_sha256"],
                "source_git_blob":item["mutant_blob"],"build":build,"native":native,"publication":publication,
                "proof_graph_sha256":sha(bounded(target/"graph.json")),
                "native_list":roster,"native_wrapper":wrapper,"generated":generated,
                "axiom_ledger":ledger_state,
                "mutant_source_execroot_samefile":True,"actual_test_log_path_samefile":True,
                 "canonical_projection_sha256":sha(bounded(target/"projection.json")),
                "verdict_sha256":sha(v),"verdict_bytes":len(v),
                "status":"actual-targeted-native-refusal"}
        write_json(target/"receipt.json",result)
        phase="complete"; phase_receipt("complete")
        print(name,"compiled and actual named native failures",flush=True)
        return True
    except (OSError,ValueError,KeyError,TypeError,AssertionError,subprocess.SubprocessError) as error:
        phase_receipt("failed")
        print(name,"REFUSED",phase,type(error).__name__,flush=True)
        return False
    finally:
        if made:
            # Owned hosted worktree/output base only; no global cache or
            # home-host cleanup, and a failure never becomes a success.
            try:
                subprocess.run(["bazel","--output_base="+str(output_base),"clean","--expunge"],cwd=work,
                               stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=300)
                git(root,"worktree","remove","--force",str(work))
            except (OSError,subprocess.SubprocessError):
                print(name,"owned failed-worktree cleanup incomplete",flush=True)


def positive_replay(directory,ctx,kind):
    p=dual.profile(kind)
    names=dual.roster(kind)
    expected={"focused-phase.json","focused-proof-receipt.json","synthetic-envelope.json","candidate-graph.json",
              "candidate-build.log","candidate-native.log","candidate-exchange.log","candidate-test-list.txt",
              "candidate-verdict.elf","candidate-published.elf","image-projection.json","wrapper.sh",
              "io-harness.elf","run-tests.sh","candidate-test-log.txt",
              "exchange-wrapper.sh.txt","exchange-test.log","exchange-verdict.elf",
              "exchange-published.elf","exchange-proof.json"}
    need(directory.is_dir() and not directory.is_symlink() and {f.name for f in directory.iterdir()}==expected,
         "wrong exact positive artifact roster")
    phase=decode(bounded(directory/"focused-phase.json"))
    need(phase=={"schema":1,"status":"complete","phase":"proof-native-complete","exit_code":0,
                 "research_commit":ctx["research_commit"],"head":p["head"],"base":p["base"],"kind":kind},
         "incomplete positive hosted proof phase")
    raw=bounded(directory/"focused-proof-receipt.json")
    r=decode(raw)
    need(r["schema"]==1 and r["status"]=="focused-positive-proof-native-ready-not-merge"
         and r["head"]==p["head"] and r["base"]==p["base"] and r["tree"]==p["tree"] and r["kind"]==kind
         and r["native_test_count"]==p["count"] and r["synthetic_rejection_controls"]==67
         and r["required_new_faults"]==sorted(dual.load()["native_rosters"][kind+"_new_names"])
         and r["full_mutations_required_before_merge"] is True, "wrong exact positive receipt")
    image_raw=bounded(directory/"image-projection.json")
    image=decode(image_raw)
    need(sha(image_raw)==r["image_projection_sha256"] and image["kind"]==kind
         and image["head"]==p["head"] and image["base"]==p["base"] and image["tree"]==p["tree"]
         and image["canonical"]==dual.P and image["canonical_tree"]==dual.P_TREE
         and image["witness"]==dual.I and image["witness_tree"]==dual.I_TREE
         and image["projection_sha256"]==dual.PROJECTION and image["projection_groups"]==47
         and image["native_count"]==p["count"] and image["native_inventory_sha256"]==p["inventory"]
         and image["research_commit"]==ctx["research_commit"] and image["run_id"]==ctx["run_id"]
         and image["run_attempt"]==ctx["run_attempt"] and image["five_exact_reversible_source_paths"] is True
         and image["witness_local_only"] is True and image["no_binary_equivalence_claim"] is True,
         "detached exact positive canonical/witness source projection")
    synthetic_raw=bounded(directory/"synthetic-envelope.json")
    synthetic=decode(synthetic_raw)
    need(sha(synthetic_raw)==r["synthetic_envelope_sha256"] and synthetic["status"]=="synthetic-controls-only-not-actual-proof"
         and synthetic["head"]==p["head"] and synthetic["base"]==p["base"] and synthetic["tree"]==p["tree"]
         and synthetic["kind"]==kind and synthetic["research_commit"]==ctx["research_commit"] and synthetic["run_id"]==ctx["run_id"]
         and synthetic["run_attempt"]==ctx["run_attempt"] and synthetic["event"]=="push"
         and synthetic["native_name_count"]==p["count"] and synthetic["native_inventory_sha256"]==p["inventory"]
         and synthetic["synthetic_rejection_controls"]==67 and synthetic["actual_mutations_not_run"] is True,
         "wrong exact positive synthetic envelope")
    # The canonical and witness shard scripts differ in their pinned
    # inventory expectation, not the receipt parsers used here. Both actual
    # local checkers have already independently verified their own graph.
    shard=runpy.run_path(str(HERE.parent.parent/"tests/readiness_identity/shard_gate.py"))
    proof=runpy.run_path(str(HERE/"check_proof_receipt.py"))
    import exchange_proof as ep
    dual.replay_generated(r["generated"],"active-positive-head")
    owner_ctx={k:ctx[k] for k in ("research_commit","run_id","run_attempt")}
    need(ep.replay(directory,bounded(directory/"candidate-exchange.log"),r["exchange_graph"],owner_ctx,kind)==r["exchange_graph"],
         "positive actual exchange proof replay differs")
    graph_raw=bounded(directory/"candidate-graph.json");graph=decode(graph_raw)
    need(sha(graph_raw)==r["candidate_graph_sha256"] and
         shard["verify_graph"](graph,{"head_sha":p["head"],"base_sha":p["base"],"rattle_commit":PIN,"bazel_version":"9.3.1"})
         ==r["baseline_native_publication"], "positive actual graph replay differs")
    v=bounded(directory/"candidate-verdict.elf",32*1024*1024)
    published=bounded(directory/"candidate-published.elf",32*1024*1024)
    need(v==published and r["baseline_native_publication"]=={"byte_equal":True,"bytes":len(v),"sha256":sha(v)},
         "positive actual native publication bytes differ")
    build=bounded(directory/"candidate-build.log");native=bounded(directory/"candidate-native.log")
    replay=shard["baseline_log_controls"]("readiness-identity",build,native)
    stored=r["baseline_native"];lr=stored["native_roster"]
    replay["native_roster"]=lr
    need(replay==stored and shard["verify_baseline"](stored,"readiness-identity")==stored
         and stored["native_test_count"]==p["count"] and stored["native_inventory_sha256"]==p["inventory"],
         "positive exact native log replay differs")
    lista=bounded(directory/"candidate-test-list.txt",1024*1024)
    parse_list(lista,names)
    need(lr["test_count"]==p["count"] and lr["inventory_sha256"]==p["inventory"] and lr["list_sha256"]==sha(lista)
         and proof["exchange_receipt"](bounded(directory/"candidate-exchange.log"))==r["exchange"]
         and proof["positive_test_log"](native,bounded(directory/"candidate-test-log.txt"))==r["materialized_test_log"],
         "positive actual roster, test.log or exchange replay differs")
    wr=r["native_wrapper"]; raw_wrapper=bounded(directory/"wrapper.sh",4096)
    need(set(wr)=={"wrapper_sha256","runner_git_blob","runfiles"} and wr["wrapper_sha256"]==sha(raw_wrapper)
         and wr["runner_git_blob"]==RUNNER_BLOB and set(wr["runfiles"])==
         {"protocol_test_harness","protocol_test_io_harness","fang.tests.test-list"}
         and wr["runfiles"]["protocol_test_harness"]=={"bytes":len(v),"sha256":sha(v)}
         and wr["runfiles"]["fang.tests.test-list"]=={"bytes":len(lista),"sha256":sha(lista)}
         and re.fullmatch(rb'#!/bin/sh\nexec \.\./rattle[A-Za-z0-9._+~-]*/bazel/run_tests\.sh protocol_test_harness protocol_test_io_harness fang\.tests\.test-list "\$@"\n',raw_wrapper)
         and wr["runfiles"]["protocol_test_io_harness"]==empty_io_image(bounded(directory/"io-harness.elf",32*1024*1024,empty=True))
         and blob(bounded(directory/"run-tests.sh",32768))==RUNNER_BLOB,
         "wrong exact positive materialized native wrapper and runner")
    return sha(raw)


def aggregate(root, positive, witness, output, ctx, items, names):
    # Exact same-run artifact names and roster, not arbitrary supplied
    # receipts. Replay every original raw native/build log and strict graph.
    expected_dirs={f"fang-553-dual-mutants-{ctx['run_id']}-1-{n}" for n in range(4)}
    need({p.name for p in root.iterdir()}==expected_dirs and all(p.is_dir() and not p.is_symlink() for p in root.iterdir()),
         "wrong four downloaded mutant artifacts")
    shard=runpy.run_path(str(HERE.parent.parent/"tests/readiness_identity/shard_gate.py"))
    rows=[]
    for number,(start,end) in enumerate(SHARDS):
        directory=root/f"fang-553-dual-mutants-{ctx['run_id']}-1-{number}"
        expected=items[start:end]
        index=decode(bounded(directory/"shard.json"))
        need(index=={"schema":1,**ctx,"shard":number,"ids":[x["id"] for x in expected],"status":"complete"}
             and {p.name for p in directory.iterdir()}=={"shard.json",*[x["id"] for x in expected]},
             "wrong exact complete shard roster")
        for item in expected:
            target=directory/item["id"]
            need(target.is_dir() and not target.is_symlink() and
                 {p.name for p in target.iterdir()}=={"phase.json","receipt.json","build.log","native.log",
                    "graph.json","graph-check.log","test-list.txt","wrapper.sh","verdict.elf","published.elf",
                    "test-log.txt","io-harness.elf","run-tests.sh","projection.json"},
                 "wrong exact retained mutant evidence roster")
            phase=decode(bounded(target/"phase.json"))
            need(phase=={"schema":1,**ctx,"id":item["id"],"phase":"complete","status":"complete"},
                 "incomplete actual mutant phase")
            receipt_raw=bounded(target/"receipt.json")
            r=decode(receipt_raw)
            keys={"schema",*ctx,"id","shard",
                  "mutant","mutant_tree","source_path","source_sha256","source_git_blob","build","native","publication",
                  "proof_graph_sha256","native_list","native_wrapper","generated","axiom_ledger","mutant_source_execroot_samefile",
                  "actual_test_log_path_samefile","canonical_projection_sha256","verdict_sha256","verdict_bytes","status"}
            need(set(r)==keys and r["schema"]==1 and all(r[k]==v for k,v in ctx.items())
                 and r["status"]=="actual-targeted-native-refusal" and r["id"]==item["id"] and r["shard"]==number
                 and r["mutant"]==item["commit"] and r["mutant_tree"]==item["tree"]
                 and r["source_path"]==item["path"] and r["source_sha256"]==item["mutant_sha256"]
                 and r["source_git_blob"]==item["mutant_blob"] and r["mutant_source_execroot_samefile"] is True
                 and r["actual_test_log_path_samefile"] is True
                 and r["axiom_ledger"] in ("absent","empty"), "wrong original actual mutant receipt")
            dual.replay_generated(r["generated"],item["id"]+"-tree")
            projection_raw=bounded(target/"projection.json")
            need(sha(projection_raw)==r["canonical_projection_sha256"]
                 and decode(projection_raw)==dual.mutation_projection(item), "wrong exact mutant canonical source projection replay")
            need(build_result(bounded(target/"build.log"),r["build"]["exit"])==r["build"]
                 and native_failure(bounded(target/"native.log"),r["native"]["exit"],names,item["required_native_failures"],
                                    bounded(target/"test-log.txt"))==r["native"],
                 "actual retained mutant log replay differs")
            graph_raw=bounded(target/"graph.json"); graph=decode(graph_raw)
            need(sha(graph_raw)==r["proof_graph_sha256"] and
                 shard["verify_graph"](graph,{"head_sha":item["commit"],"base_sha":CANDIDATE,
                                            "rattle_commit":PIN,"bazel_version":"9.3.1"})==r["publication"],
                 "wrong actual strict mutant graph replay")
            verdict,=(x for x in graph["checked_actions"] if x["step"]=="verdict")
            v=bounded(target/"verdict.elf",32*1024*1024); p=bounded(target/"published.elf",32*1024*1024)
            need(v==p and len(v)==r["verdict_bytes"]==verdict["actual_native_publication_bytes"]["bytes"]
                 and sha(v)==r["verdict_sha256"]==verdict["actual_native_publication_bytes"]["sha256"],
                 "mutant proof/native materialized bytes differ")
            lista=bounded(target/"test-list.txt",1024*1024); roster=parse_list(lista,names)
            lr=r["native_list"]
            need(set(lr)=={"output","output_id","owner","mnemonic","raw_graph_sha256","list_sha256","test_count","inventory_sha256"}
                 and lr["output"]==str(Path(verdict["output"]).parent/"fang.tests.test-list")
                 and type(lr["output_id"]) is int and lr["output_id"]>0
                 and lr["owner"]=="//:fang.tests" and lr["mnemonic"]=="RattleTestList"
                 and HEX64.fullmatch(lr["raw_graph_sha256"]) and lr["test_count"]==320
                 and lr["inventory_sha256"]==INVENTORY and lr["list_sha256"]==sha(lista)
                 and roster==r["native"]["reported_names"], "detached materialized native roster")
            wr=r["native_wrapper"]; raw=bounded(target/"wrapper.sh",4096)
            need(set(wr)=={"wrapper_sha256","runner_git_blob","runfiles"} and wr["wrapper_sha256"]==sha(raw)
                 and wr["runner_git_blob"]==RUNNER_BLOB and set(wr["runfiles"])==
                 {"protocol_test_harness","protocol_test_io_harness","fang.tests.test-list"}
                 and wr["runfiles"]["protocol_test_harness"]=={"bytes":len(v),"sha256":sha(v)}
                 and wr["runfiles"]["fang.tests.test-list"]=={"bytes":len(lista),"sha256":sha(lista)}
                 and re.fullmatch(rb'#!/bin/sh\nexec \.\./rattle[A-Za-z0-9._+~-]*/bazel/run_tests\.sh protocol_test_harness protocol_test_io_harness fang\.tests\.test-list "\$@"\n',raw),
                 "wrong exact native wrapper receipt")
            io=wr["runfiles"]["protocol_test_io_harness"]
            io_bytes=bounded(target/"io-harness.elf",32*1024*1024,empty=True)
            need(io==empty_io_image(io_bytes)
                 and blob(bounded(target/"run-tests.sh",32768))==RUNNER_BLOB, "detached IO harness or runner bytes")
            rows.append({"id":item["id"],"shard":number,"mutant":item["commit"],"tree":item["tree"],
                         "receipt_sha256":sha(receipt_raw),"native_log_sha256":r["native"]["sha256"],
                         "required_failures":item["required_native_failures"],"actual_failures":r["native"]["failed"],
                         "strict_graph_sha256":r["proof_graph_sha256"],"verdict_sha256":r["verdict_sha256"],
                          "canonical_projection_sha256":r["canonical_projection_sha256"],
                          "canonical_mutant_tree":decode(projection_raw)["canonical_tree"]})
    need(len(rows)==22 and [row["id"] for row in rows]==[x["id"] for x in items],
         "missing or repeated actual native mutant")
    canonical_sha=positive_replay(positive,ctx,"canonical")
    witness_sha=positive_replay(witness,ctx,"witness")
    write_json(output,{"schema":1,**ctx,"status":"all-22-actual-witness-mutants-refused",
                       "native_roster_sha256":INVENTORY,"mutant_count":22,"shard_sizes":[6,6,5,5],"rows":rows,
                       "canonical_positive_receipt_sha256":canonical_sha,
                       "witness_positive_receipt_sha256":witness_sha,
                       "witness_benchmarked":False,"no_binary_equivalence_claim":True})


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="command",required=True)
    run=sub.add_parser("run"); run.add_argument("--shard",type=int,choices=range(4),required=True)
    run.add_argument("--scratch",type=Path,required=True);run.add_argument("--output",type=Path,required=True)
    ag=sub.add_parser("aggregate");ag.add_argument("--input",type=Path,required=True)
    ag.add_argument("--positive",type=Path,required=True);ag.add_argument("--witness",type=Path,required=True)
    ag.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    ctx=context();names=static_roster();items=manifest(names)
    if args.command=="aggregate":
        aggregate(args.input,args.positive,args.witness,args.output,ctx,items,names)
        return 0
    need(os.environ["RATTLE_COMMIT"]==PIN and subprocess.check_output(["bazel","--version"],text=True).strip()=="bazel 9.3.1",
         "wrong exact mutation toolchain")
    args.scratch.mkdir();args.output.mkdir()
    witness_work=args.scratch/"local-witness-image"
    dual.materialize(witness_work,"witness")
    start,end=SHARDS[args.shard]
    results=[]
    for item in items[start:end]:
        results.append(run_variant(HERE.parent.parent,args.scratch,args.output,item,names,ctx))
    dual.git(dual.ROOT,"worktree","remove","--force",str(witness_work))
    all_pass=all(results) and len(results)==end-start
    write_json(args.output/"shard.json",{"schema":1,**ctx,"shard":args.shard,
        "ids":[x["id"] for x in items[start:end]],"status":"complete" if all_pass else "failed"})
    return 0 if all_pass else 1


if __name__=="__main__":
    sys.exit(main())
