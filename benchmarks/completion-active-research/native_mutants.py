#!/usr/bin/env python3
"""Exact native build, source-listed targeted process and wrapper receipts."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import signal
import resource

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import dual_image as dual
INVENTORY=dual.INVENTORY
PIN=dual.PIN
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
    need(len(expected) == 308 and len(names)==len(set(names))==len(expected)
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


def target_row(raw, names):
    parse_list(raw,names)
    found=[line.split(" ") for line in raw.decode("utf-8").splitlines()
           if line.split(" ")[1]==dual.TARGET]
    need(len(found)==1 and len(found[0])==2,
         "wrong target test id or target already expected to panic")
    return found[0][0]


def causal_panic(stdout,stderr,code,kind):
    need(kind in dual.NEGATIVES,"wrong exact negative kind")
    row=dual.load()["variants"][kind]
    marker=row["panic"]
    # Pinned run_tests.sh calls the primary executable with one exact
    # configured ID. Actual prior native logs locate assert! at its call.
    # Require the actual SIGILL and the literal marker at that exact site.
    expected=("panicked at src/pool/completion.rt:"+str(marker["line"])+":"+str(marker["column"])+":\n"+
              marker["message"]+"\n").encode()
    need(type(code) is int and code==-signal.SIGILL and stdout==b"" and stderr==expected,
         "not the exact selected native causal panic")
    return {"exit_signal":signal.SIGILL.value,"stdout_bytes":len(stdout),"stdout_sha256":sha(stdout),
            "stderr_bytes":len(stderr),"stderr_sha256":sha(stderr),
            "panic":marker,"target":dual.TARGET}


def run_target(work,verdict,listing,names,kind,out):
    configured=Path(verdict["output"]).parent
    actual=work/configured/"protocol_test_harness"
    data=bounded(actual,32*1024*1024)
    need(data.startswith(b"\x7fELF") and actual.stat().st_mode & 0o111,
         "wrong selected proved native primary")
    ident=target_row(listing,names)
    # No shell, no fallback to optional IO harness, no TestRunner cache.
    # The fresh exact native subprocess has the same argument/stdio and
    # isolated address space as the pinned run_tests.sh primary.
    def no_core():
        resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    runfiles=Path(str(work/"bazel-bin"/"protocol_test.sh")+".runfiles")/"_main"
    linked=runfiles/"protocol_test_harness"
    need(runfiles.is_dir() and linked.is_file() and linked.samefile(actual),
         "detached exact configured primary runfile")
    p=subprocess.run([str(actual.resolve(strict=True)),ident],cwd=runfiles,stdin=subprocess.DEVNULL,
                     stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=60,preexec_fn=no_core)
    need(len(p.stdout)<=65536 and len(p.stderr)<=65536,"unbounded selected test output")
    (out/"target-stdout.txt").write_bytes(p.stdout)
    (out/"target-stderr.txt").write_bytes(p.stderr)
    record=causal_panic(p.stdout,p.stderr,p.returncode,kind)
    need(bounded(actual,32*1024*1024)==data,"selected native primary changed")
    return {**record,"configured_test_id":ident,"primary_sha256":sha(data),
            "actual_fresh_subprocess":True,"fallback_to_io":False}
