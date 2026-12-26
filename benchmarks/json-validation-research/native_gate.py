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
sys.path.insert(0,str(Path(__file__).resolve().parent))
from strict_build_inputs import canonical_json, exact_json, digest, write_new, RATTLE, RATTLE_COMPILER_SHA256
import exchange_proof as ep

BASE="1d9f740dca1430ea5ce5086a0c7fe2598274ce6e"
HEAD="000e7ba94eb8f34b2d202693c402201e05a1d8fb"
TREES={"base":"a5d1b89ca3440a4740a3581afc2e43d5f0dfd74d","head":"d94210ebb39613a18c1a442a36a0ed077145cc18"}
REVISIONS={"base":BASE,"head":HEAD}
NEW_NAMES={"fang::json::validation_only_string_agrees_with_scalar_cursor",
           "fang::json::validation_only_keeps_document_utf8_size_and_index_bounds"}
RUNNER_BLOB="e44204f133c23227190ac2bcdcb00914b4e54d56"
DOWNLOAD=r"--remote_download_regex=^bazel-out/[^/]+/bin/(protocol_test_harness([.]verdict)?|protocol_test_io_harness([.]verdict)?|protocol_test[.]sh|fang[.]tests[.]test-list)$"
EXCHANGE_DOWNLOAD=r"--remote_download_regex=^bazel-out/[^/]+/bin/(protocol_test_harness([.]verdict)?|protocol_test_io_harness([.]verdict)?|protocol_test[.]sh|fang[.]tests[.]test-list|tests/exchange_loopback([.]verdict)?|external/rattle[^/]*/rattle)$"
NATIVE_ROSTERS={"base":(293,"604ff3ccdefad200ee2399c6c4f7c589039cf739a3321f8d87cac689cb89198d"),
                "head":(295,"e8ce94a5c3364c4d4c6afd5a1e0bfd34baec2bd21a8975d3baec2f87ef2522d4")}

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

def generated_file_witness(path):
    info = path.lstat()
    return (info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns)


def generated_state(root, expected_name, directories, status_bytes, expected_output_base=None):
    # The source checkout was exactly clean before Bazel ran. Bazel 9.3.1
    # creates these four convenience aliases; check their actual output
    # identity, and reject every other tracked/untracked/ignored change.
    need(root.name == expected_name and re.fullmatch(r"[a-z0-9][a-z0-9-]{0,100}",expected_name) and root.is_dir() and not root.is_symlink(),
            "unexpected native checkout location")
    need(set(directories) == {"workspace", "output_base", "execution_root",
                                "output_path", "bazel-bin", "bazel-testlogs"}
            and all(p.is_absolute() and p.is_dir() for p in directories.values()),
            "invalid actual native Bazel directory roster")
    workspace, base, execution, out, bin_dir, logs = (directories[name] for name in
        ("workspace", "output_base", "execution_root", "output_path", "bazel-bin", "bazel-testlogs"))
    need(workspace.samefile(root) and not base.resolve().is_relative_to(root.resolve())
            and (expected_output_base is None or base.samefile(expected_output_base))
            and execution.parent == base / "execroot" and out == execution / "bazel-out"
            and bin_dir.parent.parent == out and bin_dir.name == "bin"
            and logs.parent == bin_dir.parent and logs.name == "testlogs",
            "wrong actual native Bazel workspace/output/configuration binding")
    expected = {"bazel-"+expected_name: execution, "bazel-out": out,
                "bazel-bin": bin_dir, "bazel-testlogs": logs}
    witnesses, alias_receipts = {}, {}
    for name, target in expected.items():
        path = root / name
        before = generated_file_witness(path)
        need(stat.S_ISLNK(before[2]), "native output alias not a symlink")
        link = os.readlink(path)
        need(Path(link).is_absolute() and Path(link) == target
                and path.samefile(target) and generated_file_witness(path) == before,
                "native output alias detached from actual Bazel directory")
        witnesses[name] = (before, link)
        alias_receipts[name] = {"output_base_relative": str(target.relative_to(base)),
                                "target_sha256": sha(os.fsencode(link))}
    lock_path = root / "MODULE.bazel.lock"
    lock_raw = None
    try:
        before = generated_file_witness(lock_path)
    except FileNotFoundError:
        pass
    else:
        need(stat.S_ISREG(before[2]), "generated native lockfile not regular")
        need(0 < lock_path.stat().st_size <= 16 * 1024 * 1024, "unbounded generated native lockfile")
        lock_raw = lock_path.read_bytes()
        value = decode(lock_raw)
        need(type(value) is dict and type(value.get("lockFileVersion")) is int
                and value["lockFileVersion"] == 28 and generated_file_witness(lock_path) == before,
                "unexpected generated Bazel 9.3.1 lockfile")
        witnesses["MODULE.bazel.lock"] = (before, sha(lock_raw))
    rows = status_bytes.split(b"\0")
    need(rows[-1] == b"" and len(rows[:-1]) == len(witnesses)
            and all(row[:3] in (b"?? ", b"!! ") for row in rows[:-1])
            and {row[3:] for row in rows[:-1]} == {os.fsencode(name) for name in witnesses},
            "native checkout contains a tracked or unrelated generated change")
    receipt = {"schema": "fang-564-native-generated-v1", "aliases": alias_receipts,
               "lockfile": None if lock_raw is None else {"bytes":len(lock_raw),"sha256":sha(lock_raw),"version":28},
               "only_exact_generated_paths": True}
    return receipt, witnesses, lock_raw


def inspect_generated_state(root, expected_name, prefix, options, expected_output_base=None):
    directories = {}
    for name in ("workspace", "output_base", "execution_root", "output_path",
                 "bazel-bin", "bazel-testlogs"):
        raw = subprocess.check_output([*prefix, "info", *options, name], cwd=root,
                                      stderr=subprocess.PIPE, timeout=120)
        text = raw.decode("utf-8", errors="strict").strip()
        need(text and "\n" not in text and "\r" not in text, "malformed Bazel directory receipt")
        directories[name] = Path(text)
    status = git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--ignored=matching")
    return replay_generated(generated_state(root, expected_name, directories, status, expected_output_base)[0],expected_name)


def replay_generated(record, expected_name):
    need(type(record) is dict and set(record)=={"schema","aliases","lockfile","only_exact_generated_paths"}
         and record["schema"]=="fang-564-native-generated-v1" and record["only_exact_generated_paths"] is True,
         "wrong exact generated path receipt")
    aliases=record["aliases"]
    need(type(aliases) is dict and set(aliases)=={"bazel-"+expected_name,"bazel-out","bazel-bin","bazel-testlogs"},
         "wrong exact generated alias roster")
    for value in aliases.values():
        need(type(value) is dict and set(value)=={"output_base_relative","target_sha256"}
             and type(value["output_base_relative"]) is str
             and type(value["target_sha256"]) is str and re.fullmatch(r"[a-f0-9]{64}",value["target_sha256"]),
             "malformed generated alias receipt")
    execution=aliases["bazel-"+expected_name]["output_base_relative"]
    out=aliases["bazel-out"]["output_base_relative"]
    bin_dir=aliases["bazel-bin"]["output_base_relative"]
    logs=aliases["bazel-testlogs"]["output_base_relative"]
    need(re.fullmatch(r"execroot/[A-Za-z0-9_+~-]+",execution) and out==execution+"/bazel-out"
         and re.fullmatch(re.escape(out)+r"/[A-Za-z0-9._+~-]+/bin",bin_dir)
         and logs==bin_dir.removesuffix("/bin")+"/testlogs",
         "detached generated output relative paths")
    lock=record["lockfile"]
    need(lock is None or (type(lock) is dict and set(lock)=={"bytes","sha256","version"}
         and type(lock["bytes"]) is int and 0<lock["bytes"]<=16*1024*1024
         and type(lock["version"]) is int and lock["version"]==28
         and type(lock["sha256"]) is str and re.fullmatch(r"[a-f0-9]{64}",lock["sha256"])),
         "wrong exact optional generated lock receipt")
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
         and blob(bounded(work/"src/json.rt"))==({"base":"4ead536f5b4b574c98e5d0ed2ae9ad4535c5bf16",
             "head":"7d226060dffb75775ca61c4a1629155c748e0d58"}[arm]),
         "wrong exact source/tree or tracked checkout state")

def call(work, argv, output, timeout=1800):
    with output.open("xb") as file:
        result=subprocess.run(argv,cwd=work,stdout=file,stderr=subprocess.STDOUT,timeout=timeout)
    need(result.returncode==0,"actual native command failed: "+output.name)
    return bounded(output)

def proof(arm, root, output):
    # Construct the exact owned path directly from the fixed arm label.
    work=root/("native-"+arm)
    out=output/("native-"+arm)
    out.mkdir()
    subprocess.run(["git","worktree","add","--detach",str(work),REVISIONS[arm]],check=True,timeout=180)
    check_image(work,arm);need(clean_source(work),"unclean prebuild native source")
    checker=runpy.run_path(str(work/"tests/readiness_identity/check_proofs.py"))
    shard=runpy.run_path(str(work/"tests/readiness_identity/shard_gate.py"))
    call(work,[sys.executable,"-I","-B",str(work/"tests/readiness_identity/check_proofs.py"),"--graph-fixtures"],
         out/"finite-graph-controls.log")
    options=["--override_module=rattle="+os.environ["RATTLE_WORKSPACE"],"--sandbox_default_allow_network=false",
             "--color=no","--curses=no","--disk_cache="+str(Path.home()/".cache/rattle-proofs"),DOWNLOAD]
    prefix=["bazel"]
    build=call(work,[*prefix,"build",*options,"//:fang","//:protocol_test_harness","//:protocol_test"],out/"build.log")
    native=call(work,[*prefix,"test",*options,"--nocache_test_results","--test_output=all","//:protocol_test"],out/"native.log")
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
    count,inventory=NATIVE_ROSTERS[arm]
    need(len(names)==baseline["native_test_count"]==count
         and sha(shard["encoded"](sorted(names)))==baseline["native_inventory_sha256"]==inventory,
         "actual exact current-base native roster changed")
    check_image(work,arm)
    exchange_options=[*options[:-1],EXCHANGE_DOWNLOAD]
    exchange_console=call(work,[*prefix,"test",*exchange_options,"--nocache_test_results",
                          "--test_output=all","//tests:exchange_loopback_test"],out/"exchange-console.log")
    exchange_graph=subprocess.check_output([*prefix,"aquery",*exchange_options,"--output=jsonproto",
           "--include_commandline=true","--include_artifacts=true","--include_param_files=true",
           "deps(//tests:exchange_loopback_test)"],cwd=work,stderr=subprocess.PIPE,timeout=1200)
    exec_root=Path(subprocess.check_output([*prefix,"info",*exchange_options,"execution_root"],
                     cwd=work,stderr=subprocess.PIPE,timeout=120).decode("utf-8").strip())
    need(exec_root.is_absolute() and exec_root.is_dir(),"wrong actual exchange execution root")
    exchange_ctx={"head":REVISIONS[arm],"tree":TREES[arm],"base":BASE,"arm":arm,
                  "run_id":os.environ["GITHUB_RUN_ID"],"research_commit":os.environ["GITHUB_SHA"],
                  "attempt":os.environ["GITHUB_RUN_ATTEMPT"]}
    exchange=ep.collect(work,exec_root,exchange_graph,out,exchange_console,exchange_ctx)
    need(ep.replay(out,exchange,exchange_ctx,bounded(work/"tests/exchange.rt"))==exchange,
         "actual exchange receipt replay refused")
    check_image(work,arm)
    generated=inspect_generated_state(work,"native-"+arm,prefix,exchange_options)
    for name,data in (("test-list.txt",lista),("verdict.elf",verdict),("published.elf",published),("test-log.txt",test_log)):
        write_new(out/name,data)
    write_new(out/"graph-receipt.json",canonical_json(g))
    result={"schema":"fang-564-native-proof-v1","arm":arm,"revision":REVISIONS[arm],"tree":TREES[arm],
            "run_id":os.environ["GITHUB_RUN_ID"],"research_commit":os.environ["GITHUB_SHA"],"attempt":os.environ["GITHUB_RUN_ATTEMPT"],
            "baseline":baseline,"publication":publication,"wrapper":wrapper,"names":sorted(names),
            "test_log":digest(test_log),"generated":generated,"graph_receipt":digest((out/"graph-receipt.json").read_bytes()),
            "native_inventory_sha256":inventory,"exchange":exchange,
            "actual_no_fallback":True,"actual_axiom_count":0}
    write_new(out/"receipt.json",canonical_json(result))
    subprocess.run(["bazel","shutdown"],cwd=work,check=True,timeout=120)
    return result

def main():
    root=Path(os.environ["RUNNER_TEMP"])/"564"
    output=root/"output"
    a=proof("base",root,output); b=proof("head",root,output)
    need(set(b["names"])==set(a["names"])|NEW_NAMES and not set(a["names"]).intersection(NEW_NAMES)
         and len(b["names"])==len(a["names"])+2,"candidate native roster is not exact baseline plus two tests")
    write_new(output/"native-pair.json",canonical_json({"schema":"fang-564-native-pair-v1","research_commit":os.environ["GITHUB_SHA"],
         "run_id":os.environ["GITHUB_RUN_ID"],"attempt":os.environ["GITHUB_RUN_ATTEMPT"],
         "base":digest((output/"native-base/receipt.json").read_bytes()),"head":digest((output/"native-head/receipt.json").read_bytes()),
         "base_count":len(a["names"]),"head_count":len(b["names"]),"new_tests":sorted(NEW_NAMES),
         "exact_complete_configured_native_rosters":True,"actual_proofs_no_fallback_zero_axioms":True,
          "actual_exchange_both_no_fallback_zero_axioms":True}))
    print("Both exact native proof, configured rosters and fresh exchange gates PASS; candidate adds exactly two tests.",flush=True)

if __name__=="__main__":
    main()
