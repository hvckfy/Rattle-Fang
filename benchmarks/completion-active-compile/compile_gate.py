#!/usr/bin/env python3
"""#553 P0: one exact GitHub-hosted canonical compile/proof gate, never native execution."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import stat
import subprocess
import sys

BASE = "a0f1d3e39a83a2166fac3fb3bda1da8a60331d96"
BASE_TREE = "f816f5654525a1aa260813c51e697e481501ec19"
CANDIDATE = "472d2bb4530aa234f3e7b4ebf29c7fdeee27f9a6"
TREE = "090dd70fea3a3f2be55a3eb7b294ab48029421f0"
REF = "refs/heads/bench/553-active-notified-canonical-compile-v5"
PIN = "3237c1496bb7566637d2bacf51c67d8c984d4e56"
COMPILER = "f33002fbf311d44a0c1d4df229dbcbed5bdb06e401a992fb12f615fdc35747e0"
ANCESTRY = (
    (CANDIDATE, TREE),
    ("d5c1ddb13abfe82544e6cc8a8f81ae0ee14e57c3", "beb8e6c689dc6b6952364c984cabf88bfd717794"),
    ("d2dd4c8443c7eadf559f0ba333c0347fb4b35db6", "3a6107035049034068b38307a2596a26b7ce15a0"),
    ("c51722d36006c93bfb21f270c22fe8612fdcbdb8", "a491f0ec87729f261146cc47556de03267171556"),
    (BASE, BASE_TREE),
)
FIXED = {
    "src/readiness.rt": "4d78363e527eb635e50e49fd10800f3ba55503e796dfee1a744ec8237c9adac0",
    "src/pool/completion.rt": "477c6bfcc9fde317c95dad0b4cedcb323271b8076c562bedc7f9d2f85390c631",
    "src/pool.rt": "a73ab7a47cf0a3781717605c3bc5a21b9ab79ad6fa143b55209bf4a811948296",
    "tests/readiness_identity/check_proofs.py": "a50b1b336e0a2eec264cb6aea5be01d42d92845f996c06562096c4d2380cf842",
    "tests/readiness_identity/shard_gate.py": "63d2fc35cae777beaf55a1e0c633591df87093563720e8a3edfc46a347afdac5",
}
INPUTS = (".bazelversion", "BUILD.bazel", "MODULE.bazel", "src", "proofs", "specs",
          "tests/BUILD.bazel", "tests/readiness_identity/check_proofs.py",
          "tests/readiness_identity/shard_gate.py")
SOURCE_ROSTER = "4236b6d6a618ab1d15394ae0dc546332ef88ab0a69ba4f2d8c31569184b0f6e5"
SOURCE_COUNT = 64
INVENTORY = "fd4ff51d8637e65c5f294893a0a480015e9bdc1786d7a9e3034028df54a0b0a9"
NATIVE_COUNT = 317
DOWNLOAD = r"--remote_download_regex=^bazel-out/[^/]+/bin/(protocol_test_harness([.]verdict)?|protocol_test_io_harness([.]verdict)?|protocol_test[.]sh|fang[.]tests[.]test-list|external/rattle[^/]*/rattle)$"
ROOT = Path(os.environ["GITHUB_WORKSPACE"]).resolve(strict=True)
COMPILE_PATHS = {".github/workflows/controlled-benchmark.yml",
                 "benchmarks/completion-active-compile/compile_gate.py"}
BUILD_OK = re.compile(r"^INFO: Build completed successfully, [1-9][0-9]* total actions?$")
STATUS_HINT = re.compile(r"\bBuild[ \t]+(?:completed|did[ \t]+not[ \t]+complete)\b"
                         r"|\bExecuted\b|\bFinished[ \t]+with\b|\bTest[ \t]+output[ \t]+for\b"
                         r"|\bFrom[ \t]+Testing\b|/testlogs/[^\r\n]*test[.]log", re.I)
TARGET_HINT = re.compile(r"^[ \t]*(?:\[[^\r\n]*?\][ \t]*)*(?:(?:INFO|ERROR|WARNING):[ \t]*)?"
                         r"(?:(?:@[^ \t]+)?//|(?:FAIL|PASS|TIMEOUT|FLAKY)\b|=+)", re.I)
FATAL = re.compile(r"^[ \t]*(?:\[[ \t]*\d[\d,]*[ \t]*/[ \t]*\d[\d,]*[ \t]*\][ \t]*)*"
                   r"(?:ERROR:|fatal\b|panic(?:ked)?\b|internal compiler error\b|segmentation fault\b|killed\b)", re.M | re.I)


class GateRefusal(ValueError):
    """Fixed local rejection text; never contains graph or process data."""


def need(ok, reason):
    if not ok:
        raise GateRefusal(reason)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def blob(raw):
    return hashlib.sha1(("blob %d\0" % len(raw)).encode() + raw).hexdigest()


def encoded(value):
    return (json.dumps(value, sort_keys=True, indent=2, allow_nan=False) + "\n").encode()


def unique(rows):
    value = {}
    for key, entry in rows:
        need(key not in value, "duplicate JSON key")
        value[key] = entry
    return value


def decode(raw):
    return json.loads(raw.decode("utf-8", errors="strict"), object_pairs_hook=unique)


def read_regular(path, maximum, allow_empty=False):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as file:
        first = os.fstat(file.fileno())
        need(stat.S_ISREG(first.st_mode) and 0 <= first.st_size <= maximum
             and (allow_empty or first.st_size > 0), "wrong bounded regular input")
        raw = file.read(maximum + 1)
        last = os.fstat(file.fileno())
        fields = lambda x: (x.st_dev, x.st_ino, x.st_size, x.st_mode, x.st_mtime_ns)
        need(len(raw) == first.st_size and fields(first) == fields(last), "input bytes changed during read")
    return raw


def git(work, *words):
    return subprocess.check_output(["git", "-C", str(work), *words], stderr=subprocess.PIPE, timeout=120)


def rev(work, word):
    return git(work, "rev-parse", word).decode("ascii").strip()


def owner():
    head = os.environ["GITHUB_SHA"]
    need(re.fullmatch(r"[a-f0-9]{40}", head) and head not in {x[0] for x in ANCESTRY}
         and os.environ["GITHUB_ACTIONS"] == "true"
         and os.environ["GITHUB_REPOSITORY"] == "hvckfy/Rattle-Fang"
         and os.environ["GITHUB_REPOSITORY_ID"] == "1503609059"
         and os.environ["GITHUB_ACTOR"] == os.environ["GITHUB_TRIGGERING_ACTOR"] == "hvckfy"
         and os.environ["GITHUB_ACTOR_ID"] == "174900658"
         and os.environ["GITHUB_REF"] == REF and os.environ["GITHUB_EVENT_NAME"] == "push"
         and os.environ["GITHUB_RUN_ATTEMPT"] == "1"
         and re.fullmatch(r"[1-9][0-9]*", os.environ["GITHUB_RUN_ID"])
         and os.environ["RUNNER_OS"] == "Linux" and os.environ["RUNNER_ARCH"] == "X64"
         and os.environ["RUNNER_KIND"] == "github-hosted"
         and os.environ["CANDIDATE"] == CANDIDATE and os.environ["CANDIDATE_TREE"] == TREE
         and os.environ["BASE"] == BASE and os.environ["BASE_TREE"] == BASE_TREE,
         "wrong exact canonical compile owner environment")
    event = decode(read_regular(Path(os.environ["GITHUB_EVENT_PATH"]), 2 * 1024 * 1024))
    repo = event["repository"]
    need(type(repo["id"]) is int and repo["id"] == 1503609059
         and repo["full_name"] == "hvckfy/Rattle-Fang" and repo["private"] is False
         and type(repo["owner"]["id"]) is int and repo["owner"]["id"] == 174900658
         and type(event["sender"]["id"]) is int and event["sender"]["id"] == 174900658
         and event["sender"]["login"] == "hvckfy" and event["ref"] == REF
         and event["before"] == CANDIDATE and event["after"] == head
         and event["created"] is False and event["deleted"] is False and event["forced"] is False,
         "wrong exact canonical compile owner event")
    need(rev(ROOT, "HEAD") == head and not git(ROOT, "status", "--porcelain", "--untracked-files=all")
         and set(git(ROOT, "diff", "--name-only", CANDIDATE, head).decode().splitlines()) == COMPILE_PATHS,
         "wrong exact compile research source")
    for number, (commit, tree) in enumerate(ANCESTRY, start=1):
        need(rev(ROOT, "HEAD" + "^" * number) == commit
             and rev(ROOT, commit + "^{tree}") == tree, "wrong immutable canonical ancestry tree")
    for commit in (head, *(row[0] for row in ANCESTRY[:-1])):
        need(len(git(ROOT, "rev-list", "--parents", "-n1", commit).split()) == 2,
             "nonlinear canonical research ancestry")
    for path, digest in FIXED.items():
        raw = read_regular(ROOT / path, 4 * 1024 * 1024)
        need(sha(raw) == digest and raw == git(ROOT, "show", CANDIDATE + ":" + path),
             "wrong canonical fixed source")
    return head


def source_receipt(work, after_build=False):
    # Build may create top-level Bazel symlinks and module lock metadata.
    # Require all tracked bytes unchanged, no extra source input, and the
    # actual checked graph's complete pinned source roster; allow no source
    # edits. The initial detached checkout must have no untracked files.
    status_paths = ("--", *INPUTS) if after_build else ()
    need(rev(work, "HEAD") == CANDIDATE and rev(work, "HEAD^{tree}") == TREE
         and not git(work, "diff", "--name-only", "HEAD", "--")
         and not git(work, "status", "--porcelain", "--untracked-files=all", *status_paths),
         "wrong clean canonical source worktree")
    raw = git(work, "ls-tree", "-r", "-z", CANDIDATE, "--", *INPUTS)
    need(raw.endswith(b"\0"), "wrong canonical source roster shape")
    records, manifest, seen = [], [], set()
    for entry in raw[:-1].split(b"\0"):
        meta, name = entry.split(b"\t", 1)
        mode, role, digest = meta.decode("ascii").split(" ")
        path = name.decode("utf-8", errors="strict")
        parts = path.split("/")
        need(mode == "100644" and role == "blob" and re.fullmatch(r"[a-f0-9]{40}", digest)
             and all(part not in ("", ".", "..") for part in parts) and path not in seen,
             "wrong canonical source path")
        seen.add(path)
        file = work / path
        need(file.resolve(strict=True).is_relative_to(work), "canonical source escapes worktree")
        data = read_regular(file, 8 * 1024 * 1024)
        need(blob(data) == digest, "detached canonical source bytes")
        record = {"path": path, "mode": mode, "blob": digest, "bytes": len(data)}
        records.append(record)
        manifest.append({**record, "sha256": sha(data)})
    records.sort(key=lambda r: r["path"])
    manifest.sort(key=lambda r: r["path"])
    need(len(records) == SOURCE_COUNT and sha(encoded(records)) == SOURCE_ROSTER,
         "wrong exact canonical source roster")
    for path, digest in FIXED.items():
        need(next(r["sha256"] for r in manifest if r["path"] == path) == digest, "wrong fixed source in worktree")
    return {"schema": 1, "head": CANDIDATE, "tree": TREE,
            "source_roster_sha256": SOURCE_ROSTER, "files": manifest}


def strict_build(raw, code):
    text = raw.decode("utf-8", errors="strict")
    need(type(code) is int and code == 0 and text.endswith("\n") and "\r" not in text and "\0" not in text
         and not FATAL.search(text), "canonical compile did not complete successfully")
    rows = []
    for line in text.split("\n"):
        if BUILD_OK.fullmatch(line):
            rows.append(line)
        elif STATUS_HINT.search(line) or TARGET_HINT.match(line):
            raise GateRefusal("unexpected, malformed or contradictory compile terminal")
    need(len(rows) == 1, "missing or duplicate canonical compile terminal")
    return {"exit": code, "bytes": len(raw), "sha256": sha(raw), "terminal": rows[0]}


def build_controls():
    ok = b"INFO: Build completed successfully, 2 total actions\n"
    strict_build(ok, 0)
    for raw, code in ((ok+ok,0),(ok,1),(b"",0),(ok.rstrip(),0),
                      (ok+b"INFO: Build completed, 1 test FAILED, 3 total actions\n",0),
                      (ok+b"//:protocol_test PASSED in 1.0s\n",0),
                      (b"ERROR: compiler did not complete\n"+ok,0)):
        try:
            strict_build(raw, code)
        except ValueError:
            continue
        raise GateRefusal("compile terminal corrupt control accepted")
    return 7


def command(work, words, output, timeout):
    try:
        proc = subprocess.run(words, cwd=work, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, timeout=timeout)
    except subprocess.TimeoutExpired as error:
        raw = error.stdout or b""
        if len(raw) <= 16 * 1024 * 1024:
            output.write_bytes(raw)
        raise GateRefusal("bounded canonical command timed out") from None
    need(len(proc.stdout) <= 16 * 1024 * 1024, "unbounded canonical build log")
    output.write_bytes(proc.stdout)
    sys.stdout.buffer.write(proc.stdout)
    sys.stdout.buffer.flush()
    return proc.returncode, proc.stdout


def query(work, words, expression):
    p = subprocess.run([*words, "--output=jsonproto", "--include_commandline=true",
                        "--include_artifacts=true", "--include_param_files=true", expression],
                       cwd=work, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=1200)
    need(p.returncode == 0 and 0 < len(p.stdout) <= 128 * 1024 * 1024, "actual configured graph query failed")
    return p.stdout


def runner_graph(value, report, checker, source):
    """Bind the compiled list and wrapper to the SAME actual Rattle graph.

    A FileWrite script has no graph inputs; the actual runfiles links are
    bound separately to its exact configured publication/list artifacts.
    There is no Rustc link action in this pinned Rattle harness.
    """
    indexed, expand = checker["indexed"], checker["expand_args"]
    fragments, artifacts, targets, depsets = (
        indexed(value[k]) for k in ("pathFragments","artifacts","targets","depSetOfFiles"))
    path_cache, input_cache = {}, {}
    def path(number):
        number = int(number)
        if number in path_cache:
            return path_cache[number]
        ident = int(artifacts[number]["pathFragmentId"])
        seen, pieces = set(), []
        while ident:
            need(ident not in seen and ident in fragments, "bad configured runner path")
            seen.add(ident)
            item = fragments[ident]
            label = item["label"]
            need(isinstance(label, str) and label and not any(p in ("",".","..") for p in label.split("/")),
                 "bad configured path component")
            pieces.append(label)
            ident = int(item.get("parentId", 0))
        result = "/".join(reversed(pieces))
        path_cache[number] = result
        return result
    def inputs(action):
        key = id(action)
        if key in input_cache:
            return input_cache[key]
        seen, pending, result = set(), list(action.get("inputDepSetIds", [])), set()
        while pending:
            number = int(pending.pop())
            if number in seen:
                continue
            need(number in depsets, "detached runner input dep-set")
            seen.add(number)
            group = depsets[number]
            result.update(int(i) for i in group.get("directArtifactIds", []))
            pending.extend(group.get("transitiveDepSetIds", []))
        need(result <= set(artifacts), "detached runner input artifact")
        input_cache[key] = result
        return result
    by_path, producers = {}, {}
    for number in artifacts:
        by_path.setdefault(path(number), []).append(number)
    for action in value["actions"]:
        for number in action.get("outputIds", []):
            producers.setdefault(int(number), []).append(action)
    def artifact(name, source_only=False):
        numbers = by_path.get(name, [])
        need(len(numbers) == 1, "missing or competing exact runner artifact")
        number = numbers[0]
        if source_only:
            need(number not in producers, "runner source has a competing producer")
        return number
    def maker(number, owner_label, mnemonic):
        actions = producers.get(number, [])
        need(len(actions) == 1, "missing or competing exact runner producer")
        action = actions[0]
        need(targets[int(action["targetId"])]["label"] == owner_label
             and action["mnemonic"] == mnemonic, "wrong exact runner producer role")
        return action
    def flag_values(argv, flag):
        need(not any(word.startswith(flag+"=") for word in argv), "malformed runner selector")
        values = []
        for j, word in enumerate(argv):
            if word == flag:
                need(j+1 < len(argv) and not argv[j+1].startswith("--"), "missing runner selector value")
                values.append(argv[j+1])
        return values
    records = {Path(r["output"]).name:r for r in report["checked_actions"]}
    need(len(records) == len(report["checked_actions"]) == 8
         and set(records) == set(checker["CLAIMS"]), "wrong exact proof role roster")
    verdict = records["protocol_test_harness.verdict"]
    configured = Path(verdict["output"]).parent
    need(len(configured.parts) == 3 and configured.parts[0] == "bazel-out" and configured.parts[-1] == "bin",
         "wrong configured canonical runner directory")
    compiler_ids, compiler_maker_ids, compiler_source_ids = set(),set(),set()
    selected_actions = {}
    for name, record in records.items():
        number = artifact(record["output"])
        need(number == record["output_id"], "detached exact proof role artifact")
        action = maker(number, record["owner"], record["mnemonic"])
        selected_actions[name] = action
        selected = [(p,i) for p,i in record["actual_checked_input_paths_and_ids"].items()
                    if re.fullmatch(re.escape(str(configured))+r"/external/rattle[^/]*/rattle",p)]
        need(len(selected) == 1, "wrong shared proof compiler input count")
        cpath,cid = selected[0]
        need(artifact(cpath) == cid and cid in inputs(action), "detached exact proof compiler input")
        compiler_ids.add((cpath,cid))
        binding = record["verified_producer_inputs"]
        compiler_maker_ids.add(binding["compiler_maker_target_id"])
        compiler_source_ids.add(binding["compiler_source_id"])
    need(len(compiler_ids) == len(compiler_maker_ids) == len(compiler_source_ids) == 1,
         "ordinary/test proof compiler identity differs")
    (cpath,cid), = compiler_ids
    repo = Path(cpath).parent.name
    need(re.fullmatch(r"rattle(?:[+~][A-Za-z0-9._+~-]*)?",repo) is not None, "wrong exact runner compiler repository")
    compiler_action = maker(cid,"@@"+repo+"//:bootstrapped","Genrule")
    csource = artifact("external/"+repo+"/build/rattle",source_only=True)
    need(csource in inputs(compiler_action) and compiler_source_ids == {csource}
         and compiler_maker_ids == {int(compiler_action["targetId"])}, "detached shared bootstrapped compiler")
    base_binding = records["fang.theorem"]["verified_producer_inputs"]
    base_logic = base_binding["checked_logic_source_binding"]
    linux_binding = verdict["verified_producer_inputs"]
    linux_logic = linux_binding["checked_logic_source_binding"]
    for name, record in records.items():
        b = record["verified_producer_inputs"]
        logic = b["checked_logic_source_binding"]
        if name != "protocol_test_harness.verdict":
            need(logic == base_logic and b["checked_logic_maker_target_id"] == base_binding["checked_logic_maker_target_id"]
                 and b["logic_hash_maker_target_id"] == base_binding["logic_hash_maker_target_id"],
                 "ordinary/test checked logic identity differs")
        need(logic["compiler_id"] == cid, "checked logic uses different compiler")
    stages = base_binding["logical_hash_stages"]
    need([x["role"] for x in stages] == ["compiler_logic","stated_logic","logic","linux_logic"]
         and stages[0]["predecessor_id"] is None
         and all(stages[i]["predecessor_id"] == stages[i-1]["output_id"] for i in range(1,len(stages)))
         and base_logic["predecessor_id"] is None
         and linux_logic["predecessor_id"] == base_logic["output_id"]
         and linux_binding["checked_linux_base_logic_id"] == base_logic["output_id"]
         and base_logic["hash_id"] == stages[2]["output_id"]
         and linux_logic["hash_id"] == stages[3]["output_id"]
         and base_logic["target_id"] == base_binding["checked_logic_maker_target_id"]
         and linux_logic["target_id"] == linux_binding["checked_logic_maker_target_id"]
         and stages[2]["target_id"] == base_binding["logic_hash_maker_target_id"]
         and stages[3]["target_id"] == linux_binding["logic_hash_maker_target_id"],
         "detached ordinary/test/Linux proof logic chain")
    # Both proof owners and the compiled test list read the root glob's
    # entire exact physical source manifest, not just its root filename.
    src_names = {r["path"] for r in source["files"] if r["path"].startswith("src/")}
    need(len(src_names) == 51 and "src/lib.rt" in src_names, "wrong exact root source roster")
    src_ids = {name:artifact(name,source_only=True) for name in src_names}
    for name in ("fang.theorem","fang.tests.theorem","fang.tests.linked-theorem"):
        declared = {number for number in inputs(selected_actions[name]) if path(number).startswith("src/")}
        need(declared == set(src_ids.values()), "ordinary/test theorem source identity differs")
    name = str(configured/"fang.tests.test-list")
    number = artifact(name)
    list_action = maker(number,"//:fang.tests","RattleTestList")
    argv = expand(list_action)
    need([int(x) for x in list_action["outputIds"]] == [number]
         and len(argv) >= 3 and argv[0] == cpath and argv[1] == "test-list"
         and flag_values(argv,"--crate-name") == ["fang"] and flag_values(argv,"--output") == [name]
         and argv.count("--tests") == 1 and argv[-1] == "src/lib.rt"
         and not any(word in ("--fallback","--axiom","--if-io-tests","--only","--trial")
                     or word.startswith(("--fallback=","--axiom=","--if-io-tests=","--only=","--trial=")) for word in argv),
         "wrong exact compiled test-list command")
    list_inputs = inputs(list_action)
    need(cid in list_inputs and {i for i in list_inputs if path(i).startswith("src/")} == set(src_ids.values()),
         "compiled test list detached from proof compiler or sources")
    interfaces = {}
    # Pinned _compile/_run_source_step use the crate's exact direct
    # core+std interfaces and codegen interfaces, not arbitrary binaries.
    for crate in ("core","std"):
        prefix = configured/"external"/repo/"library"/crate/crate
        ipath,cgpath = str(prefix)+".rti",str(prefix)+".rtc"
        iid,cgid = artifact(ipath),artifact(cgpath)
        interface_maker = maker(iid,"@@"+repo+"//library/"+crate+":"+crate,"RattleInterface")
        need(producers.get(cgid) == [interface_maker] and {int(x) for x in interface_maker["outputIds"]} == {iid,cgid}
             and cid in inputs(interface_maker) and {iid,cgid} <= list_inputs,
             "detached compiled test-list interface producer")
        interfaces[crate] = {"interface":ipath,"interface_id":iid,"codegen_interface":cgpath,
                             "codegen_interface_id":cgid,"owner":int(interface_maker["targetId"])}
    need(flag_values(argv,"--interface") == [x["interface"] for x in interfaces.values()]
         and flag_values(argv,"--codegen-interface") == [x["codegen_interface"] for x in interfaces.values()]
         and {i for i in list_inputs if path(i).endswith((".rti",".rtc"))}
             == {i for x in interfaces.values() for i in (x["interface_id"],x["codegen_interface_id"])},
         "wrong exact compiled test-list interface inputs")
    # The proved publication is already exact byte-equal by the pinned
    # checker. Tie its artifact ID into the compiled runner graph here.
    published = verdict["exact_native_publication"]
    plain_id = artifact(published["output"])
    plain = maker(plain_id,"//:protocol_test_harness","RattlePublish")
    need(plain_id == published["output_id"] and inputs(plain) == {verdict["output_id"]}
         and int(plain["targetId"]) == published["target_id"],
         "detached exact proved plain runner publication")
    io_verdict_path,io_path = str(configured/"protocol_test_io_harness.verdict"),str(configured/"protocol_test_io_harness")
    io_vid,io_id = artifact(io_verdict_path),artifact(io_path)
    io_verdict = maker(io_vid,"//:protocol_test_io_harness","RattleVerdict")
    io_pub = maker(io_id,"//:protocol_test_io_harness","RattlePublish")
    need(io_id != plain_id and io_vid != io_id and set(map(int,io_pub["outputIds"])) == {io_id}
         and inputs(io_pub) == {io_vid} and int(io_pub["targetId"]) == int(io_verdict["targetId"])
         and expand(io_pub) == ["/bin/bash","-c",'cp "$1" "$2"',"",io_verdict_path,io_path],
         "detached optional empty IO publication")
    script_path = str(configured/"protocol_test.sh")
    script_id = artifact(script_path)
    wrapper = maker(script_id,"//:protocol_test","FileWrite")
    need([int(i) for i in wrapper["outputIds"]] == [script_id] and not inputs(wrapper)
         and len({script_id,number,plain_id,io_id,io_vid}) == 5,
         "wrong exact compiled wrapper output")
    return {"configured":str(configured),"repo":repo,"compiler_path":cpath,"compiler_id":cid,
            "compiler_source_id":csource,"ordinary_checked_logic":base_logic,
            "linux_checked_logic":linux_logic,"logical_hash_stage_ids":[x["output_id"] for x in stages],
            "source_ids_sha256":sha(encoded(src_ids)),"source_count":len(src_ids),
            "list":{"output":name,"output_id":number,"owner":"//:fang.tests","mnemonic":"RattleTestList",
                    "interfaces":interfaces},
            "script":{"output":script_path,"output_id":script_id,"owner":"//:protocol_test","mnemonic":"FileWrite"},
            "plain":{"output":published["output"],"output_id":plain_id},
            "io":{"verdict":io_verdict_path,"verdict_id":io_vid,"output":io_path,"output_id":io_id},
            "native_execution":False}


def runner_graph_controls(value, report, checker, source, receipt):
    # Corrupt copies of the actual selected action rows, never substitute
    # another graph implementation or accept a modified actual graph.
    list_id, script_id, io_id = receipt["list"]["output_id"],receipt["script"]["output_id"],receipt["io"]["output_id"]
    def action_for(identifier):
        rows = [a for a in value["actions"] if identifier in set(map(int,a.get("outputIds",[])))]
        need(len(rows) == 1, "runner corrupt control anchor")
        return rows[0]
    la,wa,ia = (action_for(i) for i in (list_id,script_id,io_id))
    def change_action(old,new):
        return {**value,"actions":[new if row is old else row for row in value["actions"]]}
    def drop_action(old):
        return {**value,"actions":[row for row in value["actions"] if row is not old]}
    controls = [
        ("list-wrong-owner",change_action(la,{**la,"targetId":wa["targetId"]}),report),
        ("list-missing-producer",drop_action(la),report),
        ("wrapper-duplicate-producer",{**value,"actions":[*value["actions"],dict(wa)]},report),
        ("wrapper-wrong-kind",change_action(wa,{**wa,"mnemonic":"RattlePublish"}),report),
    ]
    # A new empty input set detaches every actual input, not a path
    # spelling. The same validator must reject both compiler/list and IO
    # publication edge loss.
    fresh = max(int(r["id"]) for r in value["depSetOfFiles"])+1
    broken_set = [*value["depSetOfFiles"],{"id":fresh,"directArtifactIds":[]}]
    for name, action in (("list-detached-inputs",la),("io-detached-verdict",ia)):
        changed = change_action(action,{**action,"inputDepSetIds":[fresh]})
        controls.append((name,{**changed,"depSetOfFiles":broken_set},report))
    # Corrupt the separately produced proof receipt's checked Linux
    # predecessor; no change to the actual verified graph is admitted.
    rows = []
    for r in report["checked_actions"]:
        if r["step"] == "verdict":
            binding = r["verified_producer_inputs"]
            logic = binding["checked_logic_source_binding"]
            r = {**r,"verified_producer_inputs":{**binding,"checked_logic_source_binding":{**logic,"predecessor_id":-1}}}
        rows.append(r)
    controls.append(("logic-detached-predecessor",value,{**report,"checked_actions":rows}))
    checked = []
    for name, graph, proof in controls:
        try:
            runner_graph(graph, proof, checker, source)
        except GateRefusal:
            checked.append(name)
        else:
            raise GateRefusal("corrupt runner graph accepted")
    return checked


def compiled_list(work, receipt, checker, output):
    item = receipt["list"]
    actual, alias = work/item["output"],work/"bazel-bin"/"fang.tests.test-list"
    need(alias.is_file() and not alias.is_symlink() and actual.samefile(alias)
         and actual.parent.resolve(strict=True) == (work/"bazel-bin").resolve(strict=True),
         "detached materialized compiled roster")
    data = read_regular(actual, 1024*1024)
    text = data.decode("utf-8", errors="strict")
    need(text.endswith("\n"), "unterminated compiled test-list")
    names, ids = [], set()
    for line in text.split("\n")[:-1]:
        match = re.fullmatch(r"([0-9a-f]{16}) (fang::[A-Za-z0-9_:]+)(?: panics ((?:[0-9a-f]{2})*))?",line)
        need(match is not None and match[1] not in ids, "malformed or ignored compiled roster row")
        ids.add(match[1])
        names.append(match[2])
    expected = checker["NATIVE_NAMES"]
    need(type(expected) is tuple and sorted(expected) == list(expected)
         and len(names) == len(set(names)) == len(expected) == NATIVE_COUNT
         and sorted(names) == list(expected) and sha(encoded(list(expected))) == INVENTORY,
         "wrong exact compiled canonical roster")
    (output/"compiled-test-list.txt").write_bytes(data)
    return {**item,"list_sha256":sha(data),"test_count":len(names),"inventory_sha256":INVENTORY,"native_execution":False}


def runfile_link(actual, linked):
    need(actual.is_file() and not actual.is_symlink() and linked.is_file() and linked.samefile(actual),
         "detached compiled runner runfile")


def wrapper_bytes(raw, repo):
    expected = ('#!/bin/sh\nexec ../'+repo+'/bazel/run_tests.sh protocol_test_harness protocol_test_io_harness '
                'fang.tests.test-list "$@"\n').encode("ascii")
    need(raw == expected, "wrong exact compiled runner script")


def physical_runner(work, rattle, receipt, roster, publication, output):
    script = work/receipt["script"]["output"]
    alias = work/"bazel-bin"/"protocol_test.sh"
    raw = read_regular(script,4096)
    need(alias.is_file() and not alias.is_symlink() and script.samefile(alias) and script.stat().st_mode & 0o111,
         "wrong materialized compiled runner wrapper")
    wrapper_bytes(raw,receipt["repo"])
    runfiles = Path(str(alias)+".runfiles")/"_main"
    need(runfiles.is_dir(),"missing compiled runner runfiles")
    for item in (receipt["plain"],receipt["io"],receipt["list"]):
        path = work/item["output"]
        runfile_link(path,runfiles/Path(item["output"]).name)
    need(sha(read_regular(work/receipt["plain"]["output"],32*1024*1024)) == publication["sha256"]
         and sha(read_regular(work/receipt["list"]["output"],1024*1024)) == roster["list_sha256"],
         "compiled runner runfile bytes differ from proof/list receipts")
    io_v = read_regular(work/receipt["io"]["verdict"],32*1024*1024,allow_empty=True)
    io = read_regular(work/receipt["io"]["output"],32*1024*1024,allow_empty=True)
    need(io_v == io == b"", "nonempty unbound optional IO verdict or publication")
    source = read_regular(rattle/"bazel/run_tests.sh",32768)
    runner = runfiles/".."/receipt["repo"]/"bazel/run_tests.sh"
    need(runner.is_file(), "missing actual pinned Rattle runner runfile")
    linked = read_regular(runner.resolve(strict=True),32768)
    need(source == linked and blob(source) == "e44204f133c23227190ac2bcdcb00914b4e54d56",
         "wrong pinned Rattle test runner source bytes")
    (output/"compiled-wrapper.sh").write_bytes(raw)
    (output/"compiled-run-tests.sh").write_bytes(source)
    (output/"optional-io-verdict.elf").write_bytes(io_v)
    (output/"optional-io-published.elf").write_bytes(io)
    # A byte-identical detached file is still not the actual runfile.
    import tempfile
    controls=[]
    with tempfile.TemporaryDirectory(prefix="canonical-p0-runner-") as directory:
        real,wrong = Path(directory)/"real",Path(directory)/"wrong"
        real.write_bytes(b"identical");wrong.write_bytes(b"identical")
        try:
            runfile_link(real,wrong)
        except GateRefusal:
            controls.append("physically-detached-equal-bytes")
        else:
            raise GateRefusal("detached materialized runner control accepted")
    try:
        wrapper_bytes(raw.replace(b"protocol_test_harness",b"other_harness",1),receipt["repo"])
    except GateRefusal:
        controls.append("wrong-actual-runner-command")
    else:
        raise GateRefusal("wrong runner command control accepted")
    return {"wrapper_sha256":sha(raw),"runner_git_blob":blob(source),"runner_sha256":sha(source),
            "actual_plain_runfile_sha256":publication["sha256"],"actual_list_runfile_sha256":roster["list_sha256"],
            "optional_io_image":{"bytes":0,"sha256":sha(io)},"physical_controls":controls,
            "native_execution":False}

def run_gate():
    temp = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    work, output = temp/"fang-553-canonical-p0-work", temp/"fang-553-canonical-p0-output"
    output.mkdir(mode=0o700)
    head = os.environ["GITHUB_SHA"]
    phase = "owner-source"
    made = False
    def mark(status, reason=None, detail=None):
        value = {"schema":1,"status":status,"phase":phase,"research_commit":head,
                 "head":CANDIDATE,"tree":TREE,"run_id":os.environ["GITHUB_RUN_ID"],
                 "run_attempt":os.environ["GITHUB_RUN_ATTEMPT"],"native_execution":False,"benchmark":False}
        if reason is not None:
            value["error_type"] = reason
        if detail is not None:
            value["diagnostic"] = detail
        pending = output/"phase.tmp"
        pending.write_bytes(encoded(value))
        pending.replace(output/"phase.json")
    def next_phase(name):
        nonlocal phase
        phase = name
        mark("running")
    try:
        mark("running")
        need(owner() == head and not work.exists(), "canonical compile source already exists")
        git(ROOT, "worktree", "add", "--detach", str(work), CANDIDATE)
        made = True
        source = source_receipt(work)
        (output/"source.json").write_bytes(encoded(source))
        next_phase("pinned-toolchain")
        rattle = Path(os.environ["RATTLE_WORKSPACE"]).resolve(strict=True)
        need(os.environ["RATTLE_COMMIT"] == PIN and rattle.name == "rattle"
             and rev(rattle.parent, "HEAD") == PIN
             and not git(rattle.parent, "status", "--porcelain", "--untracked-files=no")
             and sha(read_regular(rattle/"build/rattle", 128*1024*1024)) == COMPILER
             and read_regular(work/".bazelversion", 32) == b"9.3.1\n"
             and subprocess.check_output(["bazel", "--version"], cwd=work, timeout=300).strip() == b"bazel 9.3.1",
             "wrong pinned canonical compiler")
        os.environ["FANG_PROOF_HEAD"] = CANDIDATE
        os.environ["FANG_PROOF_BASE"] = BASE
        checker = runpy.run_path(str(work/"tests/readiness_identity/check_proofs.py"))
        next_phase("finite-graph-controls")
        count = build_controls()
        for name in ("check_graph_fixtures","diagnostic_controls","publication_byte_controls","native_inventory_controls"):
            checker[name]()
        options = ["--override_module=rattle="+str(rattle), "--sandbox_default_allow_network=false",
                   "--color=no", "--curses=no", "--disk_cache="+str(Path.home()/".cache/rattle-proofs")]
        next_phase("actual-canonical-compile")
        code, raw = command(work, ["bazel","build",*options,DOWNLOAD,"//:fang","//:protocol_test_harness","//:protocol_test"],
                            output/"canonical-build.log", 3600)
        built = strict_build(raw, code)
        next_phase("actual-proof-graph")
        graph = query(work, ["bazel","aquery",*options], "deps(//:fang + //:protocol_test_harness + //:protocol_test)")
        raw_graph = temp/"fang-553-canonical-p0-graph.json"
        with raw_graph.open("xb") as file:
            file.write(graph)
        try:
            checker["check_graph"](raw_graph, output/"proof-graph.json")
        finally:
            raw_graph.unlink()
        report_raw = read_regular(output/"proof-graph.json", 16*1024*1024)
        report = decode(report_raw)
        need(report["head_sha"] == CANDIDATE and report["base_sha"] == BASE and report["rattle_commit"] == PIN
             and report["bazel_version"] == "9.3.1" and report["raw_graph_sha256"] == sha(graph),
             "wrong actual canonical proof graph identity")
        verdict, = (r for r in report["checked_actions"] if r["step"] == "verdict")
        need(verdict["explicit_no_fallback"] is True and verdict["explicit_axioms"] == []
             and verdict["declared_axiom_ledger"] is False, "canonical proof gate waived")
        configured = Path(verdict["output"]).parent
        next_phase("actual-materialized-proof")
        ledger = work/configured/"protocol_test_harness.verdict.axioms"
        alias = work/"bazel-bin"/"protocol_test_harness.verdict.axioms"
        for path in (ledger, alias):
            need(not path.is_symlink() and not (path.exists() and (not path.is_file() or path.stat().st_size != 0)),
                 "unexpected actual canonical axiom ledger")
        v = read_regular(work/verdict["output"], 32*1024*1024)
        p = read_regular(work/verdict["exact_native_publication"]["output"], 32*1024*1024)
        same = verdict["actual_native_publication_bytes"]
        need(v == p and same == {"byte_equal":True,"bytes":len(v),"sha256":sha(v)}, "detached canonical proof bytes")
        (output/"canonical-verdict.elf").write_bytes(v)
        (output/"canonical-published.elf").write_bytes(p)
        compiler_paths = {path for record in report["checked_actions"] for path in record["actual_checked_input_paths_and_ids"]
                          if re.fullmatch(re.escape(str(configured))+r"/external/rattle[^/]*/rattle", path)}
        need(len(compiler_paths) == 1, "wrong exact configured compiler materialization")
        compiler_path, = compiler_paths
        need(sha(read_regular(work/compiler_path, 128*1024*1024)) == COMPILER, "wrong configured compiler bytes")
        next_phase("actual-compiled-roster-runner")
        value = decode(graph)
        runner = runner_graph(value, report, checker, source)
        need(runner["compiler_path"] == compiler_path, "detached runner compiler receipt")
        controls = runner_graph_controls(value, report, checker, source, runner)
        roster = compiled_list(work, runner, checker, output)
        physical = physical_runner(work, rattle, runner, roster, same, output)
        runner_receipt = {"schema":1,"head":CANDIDATE,"tree":TREE,"raw_graph_sha256":sha(graph),
                          "graph":runner,"compiled_roster":roster,"physical":physical,
                          "graph_controls":controls,"native_execution":False}
        (output/"compiled-runner-receipt.json").write_bytes(encoded(runner_receipt))
        need(source_receipt(work, after_build=True) == source, "canonical source changed during compilation")
        next_phase("canonical-shutdown")
        subprocess.run(["bazel","shutdown"], cwd=work, check=True, timeout=60)
        receipt = {"schema":1,"status":"canonical-compiled-proof-only", "research_commit":head,
                   "head":CANDIDATE,"tree":TREE,"base":BASE,
                   "run_id":os.environ["GITHUB_RUN_ID"],"run_attempt":"1","rattle_commit":PIN,"bazel_version":"9.3.1",
                   "source_receipt_sha256":sha(encoded(source)),"build":built,"proof_graph_sha256":sha(report_raw),
                   "raw_graph_sha256":report["raw_graph_sha256"],"publication":same,
                   "explicit_no_fallback":True,"explicit_axioms":[],"declared_axiom_ledger":False,
                   "actual_ledger_empty_or_absent":True,"configured_compiler_sha256":COMPILER,
                   "compiled_runner_receipt_sha256":sha(encoded(runner_receipt)),
                   "optional_io_image":physical["optional_io_image"],"compiled_roster":roster,
                   "finite_compile_terminal_controls":count,"native_execution":False,"exchange_execution":False,
                   "benchmark":False,"witness_image_constructed":False,"merge_clearance":False}
        (output/"canonical-compile-receipt.json").write_bytes(encoded(receipt))
        next_phase("canonical-compile-only-complete")
        mark("complete")
        print("Exact canonical P0 compile and proof publication passed; native execution NOT performed.", flush=True)
    except Exception as error:
        # Own GateRefusal text is fixed. An external/checker assertion may
        # contain an arbitrary path or argument, so retain only its digest.
        detail = str(error) if isinstance(error, GateRefusal) else sha(str(error).encode("utf-8", errors="replace"))
        mark("failed",type(error).__name__,detail)
        if made:
            try:
                subprocess.run(["bazel","shutdown"], cwd=work, timeout=60, check=False,
                               stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            except Exception:
                pass
        raise SystemExit("Canonical P0 refused during " + phase + " (" + type(error).__name__ + ")") from None


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify-source", action="store_true")
    args = parser.parse_args()
    if args.verify_source:
        owner()
        print("Exact canonical owner, ancestry and source seal verified.", flush=True)
    else:
        run_gate()
