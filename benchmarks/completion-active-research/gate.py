#!/usr/bin/env python3
"""Actual CI-only source-bound positive/equivalent/negative/restored native controls."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import signal
if not sys.flags.isolated or not sys.dont_write_bytecode:
    raise SystemExit("use exact python3 -I -B research source")
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import dual_image as dual
import native_mutants as nm
import exchange_proof as ep
PIN=dual.PIN
COMPILER="f33002fbf311d44a0c1d4df229dbcbed5bdb06e401a992fb12f615fdc35747e0"
CHECKER="tests/readiness_identity/check_proofs.py"
SHARD="tests/readiness_identity/shard_gate.py"
CHECKER_BLOB="e8449b4d80aa91946c86a4cc725cdf633ddb193d"
SHARD_BLOB="9f56a6e63d6053e96c735c8314d3e87f19981aa4"
EXCHANGE_DOWNLOAD=r"--remote_download_regex=^bazel-out/[^/]+/bin/(protocol_test_harness([.]verdict)?|protocol_test_io_harness([.]verdict)?|protocol_test[.]sh|fang[.]tests[.]test-list|tests/exchange_loopback([.]verdict|_test[.]sh)?|external/rattle[^/]*/rattle)$"
need=dual.need
sha=dual.sha
bounded=nm.bounded
decode=dual.decode

def require(ok, message):
    if not ok:
        raise AssertionError(message)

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
    # Synthetic envelope only; this does not attest execution.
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
        except AssertionError:
            continue
        raise AssertionError("corrupt exchange envelope accepted")
    return len(bad)


def positive_test_log(raw, testlog):
    # Same exact Bazel 9.3.1 TestLogHelper header boundary as mutant
    # native failures; bind fresh actual local test.log to console body.
    text=raw.decode("utf-8",errors="strict")
    start=list(re.finditer(r"^=+ Test output for //:protocol_test:$",text,re.MULTILINE))
    end=list(re.finditer(r"^=+$",text,re.MULTILINE))
    marker=b"-----------------------------------------------------------------------------\n"
    require(len(start)==len(end)==1 and start[0].end()<end[0].start()
            and testlog.count(marker)==1
            and testlog.split(marker,1)[1]==text[start[0].end()+1:end[0].start()].encode(),
            "actual positive local test.log differs from console native body")
    return {"bytes":len(testlog),"sha256":sha(testlog),"exact_console_body":True}



def exact_source(root,kind,options=None):
    generated=dual.check_checkout(root,kind,options)
    for path,blob in ((CHECKER,CHECKER_BLOB),(SHARD,SHARD_BLOB)):
        raw=dual.regular(root/path)
        need(raw==dual.source_bytes(kind,path) and dual.blob(raw)==blob,
             "wrong exact reviewed native/proof checker bytes")
    return generated


def checker_modules(root):
    checker=runpy.run_path(str(root/CHECKER)); shard=runpy.run_path(str(root/SHARD))
    return checker,shard


def receipt_path(out,name):
    return out/name


def write(out,name,value):
    nm.write_json(out/name,value)


def phase(out,kind,label,status):
    fixed=("materialize","toolchain","synthetic","graph-controls","strict-build","fresh-native","native-proof",
           "native-roster","causal-target","exchange","receipt","complete")
    need(label in fixed and status in ("running","complete","failed"),"wrong phase label")
    path=out/"phase.json"; tmp=out/"phase.tmp"
    tmp.write_bytes(dual.encoded({"schema":1,**dual.context(),"kind":kind,"phase":label,"status":status}))
    tmp.replace(path)


def run_gate(kind):
    ctx=dual.context(); p=dual.profile(kind)
    scratch=Path(os.environ["RUNNER_TEMP"])
    work=scratch/dual.work_name(kind)
    out=scratch/"drop-gate-output"
    raw=scratch/"drop-gate-private"
    need(not out.exists() and not raw.exists(),"unexpected prior gate data")
    out.mkdir();raw.mkdir()
    label="materialize";phase(out,kind,label,"running")
    try:
        projection=dual.materialize(work,kind)
        write(out,"image-projection.json",projection)
        label="toolchain";phase(out,kind,label,"running")
        env=dict(os.environ,FANG_PROOF_HEAD=p["head"],FANG_PROOF_BASE=p["base"])
        rattle=Path(os.environ["RATTLE_WORKSPACE"])
        need(os.environ["RATTLE_COMMIT"]==PIN and dual.rev(rattle.parent,"HEAD")==PIN
             and sha(bounded(rattle/"build/rattle",128*1024*1024))==COMPILER
             and (work/".bazelversion").read_bytes()==b"9.3.1\n"
             and subprocess.check_output(["bazel","--version"],cwd=work,text=True).strip()=="bazel 9.3.1",
             "wrong exact pinned toolchain")
        exact_source(work,kind)
        options=["--override_module=rattle="+str(rattle),"--sandbox_default_allow_network=false",
                 "--color=no","--curses=no","--disk_cache="+str(Path.home()/".cache/rattle-proofs"),nm.DOWNLOAD]
        checker,shard=checker_modules(work); names=dual.roster(kind)
        need(tuple(checker["NATIVE_NAMES"])==names,"wrong actual static 308 inventory")
        if kind in dual.POSITIVES:
            label="synthetic";phase(out,kind,label,"running")
            cmd=[sys.executable,"-I","-B",str(HERE/"check_research_envelope.py"),"--workspace",str(work),
                 "--kind",kind,"--output",str(out/"synthetic-envelope.json")]
            code,_=nm.command(work,cmd,raw/"synthetic.log",600,env)
            need(code==0,"exact synthetic envelope controls refused")
        label="graph-controls";phase(out,kind,label,"running")
        code,_=nm.command(work,[sys.executable,"-I","-B",str(work/CHECKER),"--graph-fixtures"],
                          raw/"graph-controls.log",1200,env)
        need(code==0,"pinned finite proof graph controls refused")
        label="strict-build";phase(out,kind,label,"running")
        code,build=nm.command(work,["bazel","build",*options,"//:fang","//:protocol_test_harness","//:protocol_test"],
                              out/"build.log",2400,env)
        build_rec=nm.build_result(build,code)
        exact_source(work,kind,options)
        native=None; test_log=None
        if kind in dual.POSITIVES:
            label="fresh-native";phase(out,kind,label,"running")
            code,native=nm.command(work,["bazel","test",*options,"--nocache_test_results","--test_output=all",
                                        "//:protocol_test"],out/"native.log",1200,env)
            need(code==0,"actual uncached native positive refused")
            test_log=bounded(work/"bazel-testlogs"/"protocol_test"/"test.log")
            (out/"native-test.log").write_bytes(test_log)
            # Original checker separately executes its actual native log grammar.
            code,_=nm.command(work,[sys.executable,"-I","-B",str(work/CHECKER),"--native-log",str(out/"native.log")],
                              raw/"native-log-check.log",600,env)
            need(code==0,"exact fresh native positive log refused")
        label="native-proof";phase(out,kind,label,"running")
        actual_graph=nm.query(work,["bazel","aquery",*options],"deps(//:fang + //:protocol_test_harness)")
        gpath=raw/"native-graph.json";gpath.write_bytes(actual_graph)
        code,_=nm.command(work,[sys.executable,"-I","-B",str(work/CHECKER),"--proof-graph",str(gpath),
                                "--proof-report",str(out/"native-graph.json")],raw/"graph-check.log",1200,env)
        need(code==0,"actual strict native proof graph refused")
        gpath.unlink()
        graph_raw=bounded(out/"native-graph.json");graph=decode(graph_raw)
        need(graph["raw_graph_sha256"]==sha(actual_graph),"wrong actual raw graph association")
        publication=shard["verify_graph"](graph,{"head_sha":p["head"],"base_sha":p["base"],
                                                "rattle_commit":PIN,"bazel_version":"9.3.1"})
        verdict,=(r for r in graph["checked_actions"] if r["step"]=="verdict")
        ledger=work/(verdict["output"]+".axioms")
        need(not ledger.is_symlink() and (not ledger.exists() or (ledger.is_file() and ledger.stat().st_size==0)),
             "unexpected actual native proof axiom ledger")
        v=bounded(work/verdict["output"],32*1024*1024)
        published=bounded(work/verdict["exact_native_publication"]["output"],32*1024*1024)
        need(v==published and v.startswith(b"\x7fELF") and
             publication=={"byte_equal":True,"bytes":len(v),"sha256":sha(v)} and
             checker["require_published_bytes"](work,verdict)==publication,
             "detached actual native verdict/published executable")
        (out/"verdict.elf").write_bytes(v);(out/"published.elf").write_bytes(published)
        exec_root=Path(subprocess.check_output(["bazel","info",*options,"execution_root"],cwd=work,text=True,
                                              stderr=subprocess.PIPE,timeout=120).strip())
        actual_source=exec_root/dual.PATH
        need(actual_source.is_file() and actual_source.samefile(work/dual.PATH)
             and actual_source.read_bytes()==dual.source_bytes(kind,dual.PATH),
             "detached actual selected Fang source from execroot")
        label="native-roster";phase(out,kind,label,"running")
        list_raw=nm.query(work,["bazel","aquery",*options],'mnemonic("RattleTestList", deps(//:protocol_test))')
        roster=nm.list_receipt(work,list_raw,verdict,checker,names,out)
        listing=bounded(out/"test-list.txt",1024*1024)
        wrapper=nm.wrapper_receipt(work,verdict,out)
        need(wrapper["runfiles"]["protocol_test_harness"]["sha256"]==sha(v)
             and wrapper["runfiles"]["fang.tests.test-list"]["sha256"]==roster["list_sha256"],
             "actual wrapper uses detached proof or list")
        target_id=nm.target_row(listing,names)
        baseline=None; causal=None; exchange=None; exchange_graph=None; local_log=None
        if kind in dual.NEGATIVES:
            label="causal-target";phase(out,kind,label,"running")
            causal=nm.run_target(work,verdict,listing,names,kind,out)
            need(causal["configured_test_id"]==target_id and causal["primary_sha256"]==sha(v),
                 "detached actual causal test identity")
        else:
            baseline=shard["baseline_log_controls"]("readiness-identity",build,native)
            native_options=[*options[:-1],checker["NATIVE_DOWNLOAD"]]
            baseline["native_roster"]=checker["actual_test_roster"](
                work,native.decode("utf-8",errors="strict"),verdict,native_options)
            shard["verify_baseline"](baseline,"readiness-identity")
            need(baseline["native_test_count"]==308 and baseline["native_inventory_sha256"]==dual.INVENTORY
                 and baseline["native_roster"]["list_sha256"]==sha(listing)
                 and nm.parse_list(listing,names)==re.findall(r"^ok[ \t]+(fang::[A-Za-z0-9_:]+)$",
                                                             native.decode("utf-8"),re.M),
                 "wrong actual complete native inventory or configured execution order")
            local_log=positive_test_log(native,test_log)
            label="exchange";phase(out,kind,label,"running")
            exopt=[*options[:-1],EXCHANGE_DOWNLOAD]
            code,ex=nm.command(work,["bazel","test",*exopt,"--nocache_test_results","--test_output=all",
                                    "//tests:exchange_loopback_test"],out/"candidate-exchange.log",1200,env)
            need(code==0,"actual fresh native exchange refused")
            exchange=exchange_receipt(ex)
            exraw=nm.query(work,["bazel","aquery",*exopt],"deps(//tests:exchange_loopback_test)")
            exfile=raw/"exchange-graph.json";exfile.write_bytes(exraw)
            exchange_graph=ep.exchange_graph(work,exec_root,exfile,out,ex,ctx,kind)
            exfile.unlink()
        label="receipt";phase(out,kind,label,"running")
        generated=exact_source(work,kind,options)
        synthetic=None
        if kind in dual.POSITIVES:
            sr=bounded(out/"synthetic-envelope.json"); sy=decode(sr)
            need(sy["head"]==p["head"] and sy["base"]==p["base"] and sy["tree"]==p["tree"]
                 and sy["native_name_count"]==308 and sy["native_inventory_sha256"]==dual.INVENTORY
                 and sy["synthetic_rejection_controls"]==67 and sy["actual_mutations_not_run"] is True
                 and all(sy[k]==v for k,v in ctx.items()),"wrong exact synthetic envelope")
            synthetic=sha(sr)
        result={"schema":1,**ctx,"kind":kind,"head":p["head"],"base":p["base"],"tree":p["tree"],
                "source":projection["source"],"source_projection_sha256":sha(bounded(out/"image-projection.json")),
                "native_inventory_sha256":dual.INVENTORY,"native_count":308,
                "build":build_rec,"graph_sha256":sha(graph_raw),"publication":publication,
                "ledger":"empty" if ledger.exists() else "absent","actual_execroot_source_samefile":True,
                "list":roster,"wrapper":wrapper,"selected_test_id":target_id,
                "generated":generated,"synthetic_sha256":synthetic,"baseline":baseline,"local_log":local_log,
                "causal":causal,"exchange":exchange,"exchange_graph":exchange_graph,
                "exchange_finite_corruptions_rejected":exchange_controls() if exchange is not None else None,
                "status":"actual-causal-native-refusal" if kind in dual.NEGATIVES else "fresh-native-positive-not-merge"}
        write(out,"receipt.json",result)
        need(exact_source(work,kind,options)==generated,"generated output or source identity changed")
        subprocess.run(["bazel","shutdown"],cwd=work,check=True,timeout=300)
        phase(out,kind,"complete","complete")
        print("EXACT STRICT RESEARCH GATE",kind,result["status"],flush=True)
    except Exception as error:
        phase(out,kind,label,"failed")
        print("STRICT_RESEARCH_GATE_REFUSED",kind,label,type(error).__name__,file=sys.stderr,flush=True)
        raise SystemExit(1) from None


def replay_one(directory,kind,ctx):
    p=dual.profile(kind); names=dual.roster(kind)
    expected={"phase.json","receipt.json","image-projection.json","build.log","native-graph.json",
              "verdict.elf","published.elf","test-list.txt","io-harness.elf","run-tests.sh","wrapper.sh"}
    if kind in dual.POSITIVES:
        expected|={"synthetic-envelope.json","native.log","native-test.log","candidate-exchange.log",
                   "exchange-wrapper.sh.txt","exchange-test.log","exchange-verdict.elf","exchange-published.elf",
                   "exchange-proof.json"}
    else:
        expected|={"target-stdout.txt","target-stderr.txt"}
    need(directory.is_dir() and not directory.is_symlink() and {f.name for f in directory.iterdir()}==expected,
         "wrong exact retained gate artifact roster")
    phase=decode(bounded(directory/"phase.json"))
    need(phase=={"schema":1,**ctx,"kind":kind,"phase":"complete","status":"complete"},
         "incomplete exact gate phase")
    rr=bounded(directory/"receipt.json");r=decode(rr)
    status="actual-causal-native-refusal" if kind in dual.NEGATIVES else "fresh-native-positive-not-merge"
    need(set(r)=={"schema",*ctx,"kind","head","base","tree","source","source_projection_sha256",
                 "native_inventory_sha256","native_count","build","graph_sha256","publication","ledger",
                 "actual_execroot_source_samefile","list","wrapper","selected_test_id","generated","synthetic_sha256",
                 "baseline","local_log","causal","exchange","exchange_graph","exchange_finite_corruptions_rejected","status"}
         and r["schema"]==1 and all(r[k]==v for k,v in ctx.items())
         and r["kind"]==kind and r["head"]==p["head"] and r["base"]==p["base"] and r["tree"]==p["tree"]
         and r["status"]==status and r["native_count"]==308 and r["native_inventory_sha256"]==dual.INVENTORY
         and r["ledger"] in ("absent","empty") and r["actual_execroot_source_samefile"] is True,
         "wrong exact original gate receipt")
    ir=bounded(directory/"image-projection.json");image=decode(ir)
    source=dual.source_meta(dual.source_bytes(kind,dual.PATH))
    need(sha(ir)==r["source_projection_sha256"] and r["source"]==source
         and image=={"schema":1,**ctx,"kind":kind,"head":p["head"],"base":p["base"],"tree":p["tree"],
                     "source":source,"source_manifest_sha256":dual.PROJECTION,"native_count":308,
                     "native_inventory_sha256":dual.INVENTORY,
                     "local_control_only":kind not in ("original","canonical","restored")},
         "wrong exact source projection replay")
    dual.replay_generated(r["generated"],dual.work_name(kind))
    build=bounded(directory/"build.log")
    need(nm.build_result(build,r["build"]["exit"])==r["build"],"wrong actual strict build replay")
    shard=runpy.run_path(str(dual.ROOT/SHARD))
    gr=bounded(directory/"native-graph.json"); graph=decode(gr)
    need(sha(gr)==r["graph_sha256"] and shard["verify_graph"](graph,{"head_sha":p["head"],"base_sha":p["base"],
         "rattle_commit":PIN,"bazel_version":"9.3.1"})==r["publication"],"detached actual strict native graph replay")
    v=bounded(directory/"verdict.elf",32*1024*1024);pub=bounded(directory/"published.elf",32*1024*1024)
    need(not (directory/"verdict.elf").samefile(directory/"published.elf") and v==pub and v.startswith(b"\x7fELF")
         and r["publication"]=={"byte_equal":True,"bytes":len(v),"sha256":sha(v)},
         "detached actual native byte replay")
    listing=bounded(directory/"test-list.txt",1024*1024); target=nm.target_row(listing,names)
    lr=r["list"];wr=r["wrapper"];wrapper=bounded(directory/"wrapper.sh",4096)
    verdict,=(a for a in graph["checked_actions"] if a["step"]=="verdict")
    need(lr["owner"]=="//:fang.tests" and lr["mnemonic"]=="RattleTestList" and
         lr["output"]==str(Path(verdict["output"]).parent/"fang.tests.test-list")
         and type(lr["output_id"]) is int and lr["output_id"]>0
         and nm.HEX64.fullmatch(lr["raw_graph_sha256"]) and lr["test_count"]==308
         and lr["inventory_sha256"]==dual.INVENTORY and lr["list_sha256"]==sha(listing)
         and target==r["selected_test_id"],"wrong exact selected native roster replay")
    need(set(wr)=={"wrapper_sha256","runner_git_blob","runfiles"} and wr["wrapper_sha256"]==sha(wrapper)
         and wr["runner_git_blob"]==nm.RUNNER_BLOB and set(wr["runfiles"])==
         {"protocol_test_harness","protocol_test_io_harness","fang.tests.test-list"}
         and wr["runfiles"]["protocol_test_harness"]=={"bytes":len(v),"sha256":sha(v)}
         and wr["runfiles"]["fang.tests.test-list"]=={"bytes":len(listing),"sha256":sha(listing)}
         and re.fullmatch(rb'#!/bin/sh\nexec \.\./rattle[A-Za-z0-9._+~-]*/bazel/run_tests\.sh protocol_test_harness protocol_test_io_harness fang\.tests\.test-list "\$@"\n',wrapper)
         and wr["runfiles"]["protocol_test_io_harness"]==nm.empty_io_image(bounded(directory/"io-harness.elf",32*1024*1024,empty=True))
         and dual.blob(bounded(directory/"run-tests.sh",32768))==nm.RUNNER_BLOB,
         "wrong exact actual native wrapper replay")
    if kind in dual.NEGATIVES:
        ca=r["causal"]
        actual=nm.causal_panic(bounded(directory/"target-stdout.txt",65536,empty=True),
                               bounded(directory/"target-stderr.txt",65536),-ca["exit_signal"],kind)
        need(ca=={**actual,"configured_test_id":target,"primary_sha256":sha(v),"actual_fresh_subprocess":True,
                   "fallback_to_io":False} and all(r[k] is None for k in ("synthetic_sha256","baseline","local_log",
                        "exchange","exchange_graph","exchange_finite_corruptions_rejected")),
             "wrong exact causal native negative receipt")
    else:
        sy=bounded(directory/"synthetic-envelope.json");synthetic=decode(sy)
        need(sha(sy)==r["synthetic_sha256"] and synthetic["status"]=="synthetic-controls-only-not-actual-proof"
             and synthetic["kind"]==kind and synthetic["head"]==p["head"] and synthetic["base"]==p["base"]
             and synthetic["tree"]==p["tree"] and all(synthetic[k]==v for k,v in ctx.items())
             and synthetic["native_name_count"]==308 and synthetic["native_inventory_sha256"]==dual.INVENTORY
             and synthetic["synthetic_rejection_controls"]==67 and synthetic["actual_mutations_not_run"] is True,
             "wrong exact synthetic control replay")
        native=bounded(directory/"native.log");testlog=bounded(directory/"native-test.log")
        baseline=shard["baseline_log_controls"]("readiness-identity",build,native)
        lr=r["baseline"]["native_roster"];baseline["native_roster"]=lr
        need(baseline==r["baseline"] and shard["verify_baseline"](baseline,"readiness-identity")==baseline
             and baseline["native_test_count"]==308 and baseline["native_inventory_sha256"]==dual.INVENTORY
             and lr["test_count"]==308 and lr["inventory_sha256"]==dual.INVENTORY and lr["list_sha256"]==sha(listing)
             and nm.parse_list(listing,names)==re.findall(r"^ok[ \t]+(fang::[A-Za-z0-9_:]+)$",native.decode("utf-8"),re.M)
             and r["local_log"]==positive_test_log(native,testlog)
             and r["causal"] is None,"wrong actual full fresh native positive replay")
        exchange=bounded(directory/"candidate-exchange.log")
        need(r["exchange"]==exchange_receipt(exchange)
             and r["exchange_finite_corruptions_rejected"]==exchange_controls()
             and ep.replay(directory,exchange,r["exchange_graph"],ctx,kind)==r["exchange_graph"],
             "wrong actual separate fresh exchange proof replay")
    return {"kind":kind,"head":p["head"],"tree":p["tree"],"status":status,"receipt_sha256":sha(rr),
            "native_publication_sha256":sha(v),"native_inventory_sha256":dual.INVENTORY,
            "causal":r["causal"]}


def aggregate(root,out):
    ctx=dual.context()
    expected={f"fang-553-drop-gate-{ctx['run_id']}-1-{kind}" for kind in dual.KINDS}
    need(root.is_dir() and not root.is_symlink() and {f.name for f in root.iterdir()}==expected,
         "missing exact six same-run native gate artifacts")
    rows=[replay_one(root/f"fang-553-drop-gate-{ctx['run_id']}-1-{kind}",kind,ctx) for kind in dual.KINDS]
    need(rows[1]["head"]==rows[-1]["head"]==dual.P and rows[1]["tree"]==rows[-1]["tree"]==dual.P_TREE
         and all(rows[i]["causal"] is not None for i in (3,4)),
         "not exact restored candidate and both actual causal controls")
    result={"schema":"fang-553-exclusive-drop-aggregate-v1",**ctx,"candidate":dual.P,
            "candidate_tree":dual.P_TREE,"source_manifest_sha256":dual.PROJECTION,
            "rows":rows,"status":"four-positive-two-causal-native-controls-replayed",
            "ordinary_default_gate":"separate","full_current_base_pr_gates_required":True}
    nm.write_json(out,result)
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="command",required=True)
    a=sub.add_parser("gate");a.add_argument("--kind",required=True,choices=dual.KINDS)
    a=sub.add_parser("aggregate");a.add_argument("--input",required=True,type=Path);a.add_argument("--output",required=True,type=Path)
    args=parser.parse_args()
    if args.command=="gate":
        run_gate(args.kind)
    else:
        aggregate(args.input,args.output)

if __name__=="__main__":
    main()
