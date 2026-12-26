#!/usr/bin/env python3
"""#565 exact U and one shared post-join allocator diagnostic image, memory only."""
import argparse
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
import run
import rss_measure as prior
import rss_observe as proc
import allocator_observe as observe
import strict_build_inputs as source
import strict_graph as graph
import precision_client
import check_native

PARENT="6fdb2cafae4ca52ba83e3de25f72c3e2c53da547"
PARENT_TREE="4d3de765933a2613401e6c83f9a1d9f900c9e4aa"
ROLES={
    "base": ("ordinary",prior.BASE,prior.BASE_TREE),
    "owned": ("owned",prior.CANDIDATE,prior.CANDIDATE_TREE),
    "observed": ("owned-allocator-postjoin",prior.CANDIDATE,prior.CANDIDATE_TREE),
}
REF="refs/heads/bench/565-postjoin-allocator-v1"
RESIDENCY_FIELDS=("Rss","Pss","Anonymous","Private_Dirty")
ANON_FIELDS=("Rss","Pss","Anonymous","Private_Dirty")

def need(ok,reason):
    if not ok:
        raise ValueError(reason)


def git(*args):
    return subprocess.check_output(["git","-C",str(HERE.parents[1]),*args],text=True,timeout=60).strip()


def identity(path):
    need(path.is_file() and not path.is_symlink() and 0<path.stat().st_size<=128*(1<<20),
         "missing or unbounded exact native image")
    return {"bytes":path.stat().st_size,"sha256":prior.digest(path)}


def prove_inputs(output, originals, precision_receipt):
    images={k:identity(v) for k,v in originals.items()}
    for key in ("base","owned","client"):
        need(images[key]==prior.PRIOR_BINARIES[key], "unmodified original U/client image drift")
    need(images["observed"]["sha256"] not in (images["owned"]["sha256"],images["base"]["sha256"])
         and len({(p.stat().st_dev,p.stat().st_ino) for p in originals.values()})==4,
         "instrumented image aliases original inputs")
    precision=observe.read_json(precision_receipt)
    need(precision["schema"]==1 and precision["method"]=="research-precision-200us"
         and precision["precision_window_ns"]==200000 and precision["source"]==precision_client.PINS
         and precision["binary_sha256"]==images["client"]["sha256"]
         and precision["binary_bytes"]==images["client"]["bytes"]
         and precision["due_order_and_accounting_unchanged"] is True and precision["go_version"]=="go1.26.12"
         and precision["go_test_exit"]==0 and precision["test_log_sha256"]==prior.digest(output/"precision-client-tests.log"),
         "wrong exact original common precision generator")
    records={}
    for key,(family,revision,tree) in ROLES.items():
        record=observe.read_json(output/f"{key}-native.json")
        strict=output/"strict"/key
        manifest=observe.read_json(strict/"source.json")
        need(check_native.exact_arm(revision,tree,family)
             and record["schema"]=="strict-preboxed-native-1"
             and record["revision"]==revision and record["tree"]==tree and record["role"]==family
             and record["fixture_sha256"]==source.FIXTURE_PINS[family]["sha256"]
             and manifest["fixture"]=={"kind":family,**source.FIXTURE_PINS[family]}
             and manifest["overlay"]["fang_server.rt"]==source.FIXTURE_PINS[family]
             and record["native_sha256"]==record["verdict_sha256"]==images[key]["sha256"]
             and record["native_bytes"]==images[key]["bytes"]
             and record["no_fallback"] is True and record["byte_equal"] is True
             and record["declared_axiom_ledger"] is False and record["fixture_root_to_verdict_bound"] is True
             and record["full_fang_source_proof_bound"] is True and record["full_pinned_std_logic_compiler_bound"] is True
             and record["strict_graph_controls"]==list(graph.CONTROL_NAMES)
             and record["compiler_sha256"]==source.RATTLE_COMPILER_SHA256
             and prior.digest(strict/"source.json")==record["manifest_sha256"]
             and prior.digest(strict/"graph.json")==record["exact_graph_report_sha256"]
             and prior.digest(strict/"projection.json")==record["projection_sha256"]
             and prior.digest(strict/"image.json")==record["image_receipt_sha256"]
             and identity(strict/"verdict.elf")==identity(strict/"published.elf")==images[key]
             and not (strict/"verdict.elf").samefile(strict/"published.elf"),
             "strict actual independent fixture/proof/verdict/publication receipt differs")
        records[key]=record
    need(len({r["build_rule_sha256"] for r in records.values()})==1,
         "strict identical proved O3 build rules differ")
    return images,records,precision


def residence(snapshot):
    # Signed changes in bytes, not allocation ownership or reclaimed block sizes.
    roll=snapshot["smaps_rollup_bytes"]
    anon=snapshot["map_projection"]["categories"]["private_anon_writable"]
    value={**{"rollup_"+k:roll[k] for k in RESIDENCY_FIELDS},
           **{"private_anon_writable_"+k:anon[k] for k in ANON_FIELDS}}
    need(all(type(v) is int and v>=0 for v in value.values()),"wrong retained residency metrics")
    return value


def difference(after,before):
    need(set(after)==set(before),"wrong exact residency delta roster")
    return {k:after[k]-before[k] for k in before}


def comparison(rows):
    result={}
    for cell in observe.CELLS:
        label=cell[0]
        all_rows=[r for r in rows if r["cell"]==label]
        by={(r["rep"],r["arm"]):r for r in all_rows}
        need(len(all_rows)==len(by)==observe.REPS*len(observe.ARMS)
             and set(by)=={(rep,arm) for rep in (1,2) for arm in observe.ARMS},
             "wrong complete post-scope diagnostic cell roster")
        clean=all(r["status"]=="observed-diagnostic" and r["validated"]["flags"]==[] for r in all_rows)
        group={"whole_cell_all_rows_clean":clean,
               "statuses":[{"rep":r["rep"],"arm":r["arm"],"status":r["status"],
                            "flags":r.get("validated",{}).get("flags")} for r in all_rows],
               "not_a_framework_ranking":True, "historical_8k_refused":cell[3]==8000}
        if not clean:
            group["status"]="whole-cell-refused-no-allocator-comparison"
            result[label]=group
            continue
        group["status"]="descriptive-paired-postjoin-memory-only"
        pairs=[]
        originals=[]
        for rep in (1,2):
            for arm in ("base-U1","owned-U1"):
                row=by[rep,arm]
                originals.append({"rep":rep,"arm":arm,
                                  "quiescent_before_shutdown":residence(row["snapshots"][-1]),
                                  "scope":"original U reference only; not pooled with intervention"})
            pair={}
            for arm in ("allocator-C","allocator-R"):
                row=by[rep,arm]
                before=residence(row["snapshots"][-1])
                scope,after,later=[residence(x["snapshot"]) for x in row["intervention"]["snapshots"]]
                pair[arm]={"pre_stop":before,"post_scope":scope,"post_action":after,"post_1s":later,
                           "shutdown_delta":difference(scope,before),
                           "action_delta":difference(after,scope),
                           "action_1s_delta":difference(later,scope)}
            need(by[rep,"allocator-C"]["binary_identity"]==by[rep,"allocator-R"]["binary_identity"]
                 and by[rep,"allocator-C"]["physical_files"]["server"]!=by[rep,"allocator-R"]["physical_files"]["server"],
                 "different treatment image or aliased independent physical copies")
            # Difference-of-differences, no fit/CI with only two mirrored pairs.
            pairs.append({"rep":rep,"arms":pair,
                          "release_minus_noop_action_delta":difference(
                              pair["allocator-R"]["action_delta"],pair["allocator-C"]["action_delta"]),
                          "release_minus_noop_action_1s_delta":difference(
                              pair["allocator-R"]["action_1s_delta"],pair["allocator-C"]["action_1s_delta"])})
        group["original_U_references"]=originals
        group["post_scope_allocator_pairs"]=pairs
        group["scope"]="Combined calling-main trim plus ended/shared release after full scope. Shutdown deltas separate; signed byte residency changes are not allocated block sizes. No per-worker or production causal claim, no performance inference."
        result[label]=group
    return result

def clean_namespace(prep,cleanup,network,current,absent,research,run_id,attempt):
    expected=network["process"]["network_namespace"]
    initial=network["process"]["init_network_namespace"]
    observe.net_need(set(prep)=={"schema","research_commit","run_id","attempt","namespace_name","init_cgroup_ns",
                     "init_network_namespace","network_namespace","uid","gid","prepared"}
         and prep["schema"]=="fang-565-passive-network-preparation-v1.1"
         and type(prep["init_cgroup_ns"]) is str and re.fullmatch(r"cgroup:\[[1-9][0-9]*\]",prep["init_cgroup_ns"]) is not None
         and type(prep["uid"]) is int and type(prep["gid"]) is int
         and prep["uid"]==network["process"]["runner_uid"] and prep["gid"]==network["process"]["runner_gid"]
         and prep["network_namespace"]==expected and prep["init_network_namespace"]==initial
         and prep["research_commit"]==research and prep["run_id"]==run_id and prep["attempt"]==attempt
         and prep["namespace_name"]==observe.NETNS_NAME and prep["prepared"] is True
         and cleanup=={"schema":"fang-565-passive-network-cleanup-v1.1","research_commit":research,
                       "run_id":run_id,"attempt":attempt,"namespace_name":observe.NETNS_NAME,
                       "network_namespace":expected,"removed":True,"measurement_step_exit":0}
         and cleanup["removed"] is True and type(cleanup["measurement_step_exit"]) is int
         and type(absent) is bool and absent and current==initial and current!=expected)

def verify_cleanup(output):
    report=observe.read_json(output/"allocator-postjoin.json",16*1024*1024)
    prep=observe.read_json(output/"network-preparation.json",1024*1024)
    cleanup=observe.read_json(output/"network-cleanup.json",1024*1024)
    network=report["network_isolation"]
    research=report["source"]["head"]
    run_id=report["run_id"];attempt=os.environ["GITHUB_RUN_ATTEMPT"]
    need(report["early_controls"]==observe.read_json(output/"early-controls.json")
         and report["early_controls_sha256"]==prior.digest(output/"early-controls.json"),
         "retained early command control receipt changed")
    observe.verify_early_controls(output/"early-controls",report["early_controls"],report["images"]["observed"],
                                  {"parent":network["process"],"server":network["process"]})
    need(network["network_preparation_sha256"]==prior.digest(output/"network-preparation.json")
         and prep["init_cgroup_ns"]==report["host"]["init_cgroup_ns"]
         and report["schema"]=="fang-565-postjoin-allocator-run-v1"
         and report["status"] in ("complete-diagnostic-raw-review-required","complete-diagnostic-raw-with-refusals")
         and report["schedule"]==[[rep,cell[0],arm] for rep,cell,arm in observe.schedule()]
         and len(report["samples"])==16
         and [[r["rep"],r["cell"],r["arm"]] for r in report["samples"]]==report["schedule"]
         and all(r["status"] in ("observed-diagnostic","observed-load-refused") for r in report["samples"])
         and research==os.environ["GITHUB_SHA"] and run_id==os.environ["GITHUB_RUN_ID"]
         and report["run_attempt"]==1 and attempt=="1",
         "detached complete isolated owner diagnostic receipt")
    path=Path("/run/netns")/observe.NETNS_NAME
    current=os.readlink("/proc/self/ns/net")
    try:
        path.lstat()
    except FileNotFoundError:
        absent=True
    else:
        absent=False
    clean_namespace(prep,cleanup,network,current,absent,research,run_id,attempt)
    with (output/"allocator-cleanup-verified.json").open("x",encoding="utf-8") as file:
        json.dump({"status":"complete-exact-isolation-cleanup-replay","network":network,
                   "outside_current_namespace":current,"named_namespace_absent":absent,
                   "preparation_sha256":prior.digest(output/"network-preparation.json"),
                   "cleanup_sha256":prior.digest(output/"network-cleanup.json"),
                   "allocator_result_sha256":prior.digest(output/"allocator-postjoin.json"),
                   "not_a_production_candidate":True},file,sort_keys=True,indent=2,allow_nan=False)
        file.write("\n")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin-dir",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--precision-receipt",type=Path,required=True)
    parser.add_argument("--verify-cleanup",action="store_true")
    args=parser.parse_args()
    output=args.output.resolve()
    if args.verify_cleanup:
        verify_cleanup(output)
        return 0
    bin_dir=args.bin_dir.resolve()
    head=git("rev-parse","HEAD")
    need(os.environ["GITHUB_SHA"]==head and os.environ["GITHUB_RUN_ATTEMPT"]=="1"
         and os.environ["GITHUB_RUN_ID"].isdigit()
         and os.environ["GITHUB_RUN_ID"] not in ("51979095527","51967054993",prior.PRIOR_RUN)
         and os.environ["RATTLE_COMMIT"]==source.RATTLE
         and os.environ["GITHUB_REF"]==REF and os.environ["GITHUB_ACTOR"]=="hvckfy"
         and os.environ["GITHUB_ACTOR_ID"]=="174900658"
         and os.environ["GITHUB_REPOSITORY"]=="hvckfy/Rattle-Fang"
         and os.environ["GITHUB_REPOSITORY_ID"]=="1503609059"
         and os.environ["RUNNER_ENVIRONMENT"]=="github-hosted"
         and git("rev-list","--parents","-n1","HEAD").split()==[head,PARENT]
         and git("rev-parse",PARENT+"^{tree}")==PARENT_TREE
         and git("rev-parse",prior.BASE+"^{tree}")==prior.BASE_TREE
         and git("rev-parse",prior.CANDIDATE+"^{tree}")==prior.CANDIDATE_TREE
         and subprocess.check_output(["bazel","--version"],text=True,timeout=30).strip()=="bazel 9.3.1",
         "wrong exact fresh owner research ancestry")
    need(run.CLIENT_TIMEOUT==120 and run.SERVER_TIMEOUT==10, "wrong prior timeout pin")
    run.CLIENT_TIMEOUT=prior.CLIENT_TIMEOUT
    originals={name:bin_dir/name for name in (*ROLES,"client")}
    images,records,precision=prove_inputs(output,originals,args.precision_receipt)
    host=proc.host_identity()
    network=observe.network_observation(output,host["init_cgroup_ns"])
    cpus=sorted(os.sched_getaffinity(0))
    need(len(cpus)==4 and host["cpu_affinity"]==cpus and host["effective_cpu_capacity"]==4.0,
         "requires actual full four-logical CPU capacity")
    split=run.placements(cpus)["split"]
    placement={"server":split["server"],"client":split["client"]}
    need(len(placement["server"])==len(placement["client"])==2 and not split["core_shared_by_sides"]
         and proc.complete_whole_cores(host["topology"],placement),
         "requires disjoint exact complete physical core groups")
    env={"PATH":"/usr/bin:/bin","GOMAXPROCS":"2","LANG":"C.UTF-8","LC_ALL":"C.UTF-8","TZ":"UTC"}
    masks={}
    for kind in ("server","client"):
        command,child_env=run.pinned(["/usr/bin/python3","-I","-B","-c","import os,json; print(json.dumps(sorted(os.sched_getaffinity(0))))"],
                                     env,placement[kind])
        masks[kind]=json.loads(subprocess.check_output(command,env=child_env,timeout=5))
        need(masks[kind]==sorted(placement[kind]), "wrong actual taskset placement probe")
    # Actual negative commands, exact source-specific refusal marker, separate from timed rows.
    process_network={"parent":network["process"],"server":network["process"]}
    controls=observe.actual_early_controls(originals["observed"],output/"early-controls",env,placement,process_network)
    observe.verify_early_controls(output/"early-controls",observe.read_json(output/"early-controls.json"),
                                  images["observed"],process_network)
    rowsdir=output/"allocator-diagnostics"
    rowsdir.mkdir()
    copies=bin_dir/"allocator-diagnostic-copies"
    copies.mkdir()
    files=("allocator_observe.py","allocator_measure.py","owned_allocator_postjoin_server.rt",
           "owner_observe.py","owner_measure.py","owned_observed_server.rt","rss_measure.py","rss_observe.py",
           "strict_build_inputs.py","strict_graph.py","check_native.py","strict_logic_inventory.json",
           "owned_server.rt","precision_client.py","rss-build-owned-allocator.sh",
           "verify_owner_allocator.py","test_allocator_postjoin.py","test_owner_observe.py","ALLOCATOR-POSTJOIN.md")
    report={"schema":"fang-565-postjoin-allocator-run-v1","status":"incomplete",
            "source":{"head":head,"tree":git("rev-parse","HEAD^{tree}"),"parent":PARENT,
                      "base":prior.BASE,"owned":prior.CANDIDATE,
                      "harness_sha256":{**{name:prior.digest(HERE/name) for name in files},
                                        "benchmarks/run.py":prior.digest(HERE.parent/"run.py")}},
            "run_id":os.environ["GITHUB_RUN_ID"],"run_attempt":1,"host":host,"network_isolation":network,"placement":placement,
            "taskset_probe_masks":masks,"images":images,"proof_receipts":records,
            "precision":precision,"precision_receipt_sha256":prior.digest(args.precision_receipt),
            "schedule":[[rep,cell[0],arm] for rep,cell,arm in observe.schedule()],
            "prior_protected":{"run":"51979095527","artifact":"17925185839","head":PARENT,
              "scope":"original separate passive owner cohort; not pooled with new U/I observations"},
            "notes":{"not_a_production_candidate":True,"no_queue_shrink":True,"no_internal_charge_census":True,
                     "intervention":"one standard calling-main trim plus ended/shared release after full outer scope",
                     "8k":"memory diagnostic only even if fresh clean","U":"unchanged original U1 passive reference",
                     "I":"one shared separate post-scope image, no C/R choice until identical drained barrier"},
            "early_controls":controls,"early_controls_sha256":prior.digest(output/"early-controls.json"),"samples":[]}
    receipt=output/"allocator-postjoin.json"
    observe.json_write(receipt,report)
    for rep,cell,arm in observe.schedule():
        image=observe.IMAGE[arm]
        destination=copies/f"{rep}-{cell[0]}-{arm}"
        shutil.copy2(originals[image],destination)
        need(identity(destination)==images[image] and not destination.samefile(originals[image]),
             "wrong physical exact server copy")
        control=observe.sample(rep,cell,arm,destination,originals["client"],rowsdir,env,placement)
        need(control["binary_identity"]=={"server":images[image],"client":images["client"]}
             and identity(destination)==images[image] and all(identity(p)==images[k] for k,p in originals.items()),
             "sample detached from immutable originals")
        report["samples"].append(control)
        observe.json_write(receipt,report)
        print(f"{rep} {cell[0]} {arm} {control['status']}",flush=True)
    need(len({(p.stat().st_dev,p.stat().st_ino) for p in copies.iterdir()})==len(report["schedule"])
         and len(report["samples"])==len(report["schedule"])==16
         and [cp.name for cp in sorted(copies.iterdir())]==sorted(f"{r}-{c[0]}-{a}" for r,c,a in observe.schedule()),
         "wrong complete physical copy or sample roster")
    rows=[]
    for item,(rep,cell,arm) in zip(report["samples"],observe.schedule()):
        row=observe.replay_sample(rowsdir,item,rep,cell,arm,{"server":images[observe.IMAGE[arm]],"client":images["client"]})
        need(row["placement"]==placement, "wrong replayed placement")
        rows.append(row)
    observe.verify_early_controls(output/"early-controls",observe.read_json(output/"early-controls.json"),
                                  images["observed"],process_network)
    need(report["early_controls"]==observe.read_json(output/"early-controls.json")
         and report["early_controls_sha256"]==prior.digest(output/"early-controls.json"),
         "early command control evidence changed")
    need(all(identity(p)==images[k] for k,p in originals.items()) and host==proc.host_identity()
         and network==observe.network_observation(output,host["init_cgroup_ns"]),
         "exact input, host or isolated network identity changed")
    report["allocator_diagnostic"]=comparison(rows)
    report["status"]="complete-diagnostic-raw-with-refusals" if any(r["status"]!="observed-diagnostic" for r in rows) \
        else "complete-diagnostic-raw-review-required"
    observe.json_write(receipt,report)
    (output/"summary.md").write_text(
        "# #565 post-outer-scope allocator diagnostic (research only)\n\n"
        "16 raw U/I observations; no production/performance merge clearance.\n\n"+
        "\n".join(f"- {k}: {v['status']}" for k,v in report["allocator_diagnostic"].items())+"\n",
        encoding="utf-8")
    return 1 if any(r["status"]=="refused-diagnostic" for r in rows) else 0


if __name__=="__main__":
    sys.exit(main())
