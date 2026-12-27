#!/usr/bin/env python3
"""Baseline-only eight-row diagnostic. No candidate/Axum comparison or qualification."""
import argparse
import contextlib
import hashlib
import json
import math
import os
from pathlib import Path
import re
import resource
import shutil
import stat
import subprocess
import sys
import time

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import measure as primary
import host_guard as host
import strict_build_inputs as source
import strict_graph as graph
import check_native
import client_receipt
import run
import diagnostic_trace as observer
import diagnostic_host as noise
import diagnostic_decoder as decoder_binding

PARENT="2191961da654834b7029d6d13a9cc2101ec66d7e"
PARENT_TREE="1ddb20c538df4e1ec493cf93c4da663400e146cf"
REF="refs/heads/bench/189-generator-late-cluster-diagnostic-prepared-v2"
PRIOR_RUN="51992170499"
PRIOR_ARTIFACT={"id":17930766688,"bytes":14961463,"sha256":"215a792d470da86782a53ad2ff1631cba3cac943f74be07c046291f21f736265"}
PRIOR_DIAGNOSTIC={"run_id":"52009379354","artifact_id":17938629287,"sha256":"6e7567877984a37189951020256566b868c8a10208459743f5f3d572ff621d88"}
SCHEDULE=(("404",1,"U"),("404",1,"I"),("wild",1,"I"),("wild",1,"U"),
          ("wild",2,"U"),("wild",2,"I"),("404",2,"I"),("404",2,"U"))
RATE=3000
COUNT=48000
STDOUT_CAP=16<<20
STDERR_CAP=1<<20
PUBLIC_CAP=128<<20
MEASUREMENT_BUDGET=25*60
JOB_BUDGET=55*60
RESERVE=5*60
EXPECTED={"base":primary.ORIGINAL_V1_2_IMAGES["base"],"U":primary.ORIGINAL_V1_2_IMAGES["client"],
          "I":{"bytes":6423945,"sha256":"26f54fc1d6978549bf55657f51bbb79533ffc428e534702f6b64fe2851eb6709"}}
FIXED_SOURCE_FILES=("diagnostic_client.go","diagnostic_support.go","client.go","client_test.go")


def need(ok):
    if not ok: raise ValueError("fixed baseline-only diagnostic evidence refused")

def write(path,value):
    raw=(json.dumps(value,sort_keys=True,indent=2,allow_nan=False)+"\n").encode()
    need(0<len(raw)<=PUBLIC_CAP)
    with path.open("xb") as file:file.write(raw)

def rewrite(path,value):
    raw=(json.dumps(value,sort_keys=True,indent=2,allow_nan=False)+"\n").encode()
    need(0<len(raw)<=PUBLIC_CAP)
    path.write_bytes(raw)

def git(*args):
    return subprocess.check_output(["git","-C",str(HERE.parents[1]),*args],text=True,timeout=60).strip()

def identity(path):
    return primary.identity(path)

def decoder_stamp(path):
    st=path.lstat()
    need(stat.S_ISREG(st.st_mode) and not path.is_symlink())
    return st.st_dev,st.st_ino,st.st_mode,st.st_size,st.st_mtime_ns,st.st_ctime_ns

def ordinary(path,cap,allow_empty=False):
    st=path.lstat()
    need(stat.S_ISREG(st.st_mode) and not path.is_symlink() and (0 if allow_empty else 1)<=st.st_size<=cap)
    return {"bytes":st.st_size,"sha256":host.digest(path)}

def child_limit():
    _,hard=resource.getrlimit(resource.RLIMIT_FSIZE)
    need(hard==resource.RLIM_INFINITY or hard>=observer.TRACE_CAP)
    resource.setrlimit(resource.RLIMIT_FSIZE,(observer.TRACE_CAP,observer.TRACE_CAP))

def fixed_go():
    path=Path(shutil.which("go") or "").resolve()
    need(path.is_absolute() and path.is_file() and subprocess.check_output([path,"env","GOVERSION"],text=True,timeout=10).strip()=="go1.26.12")
    return path

def i_receipt(binary,test_log):
    need(binary.is_file() and not binary.is_symlink())
    raw=client_receipt.read(test_log)
    need(re.fullmatch(rb"ok[ \t]+command-line-arguments[ \t]+[0-9]+(?:\.[0-9]+)?s\n",raw) is not None)
    go=fixed_go()
    info=subprocess.check_output([go,"version","-m",binary],text=True,timeout=10)
    lines=info.splitlines()
    need(lines and lines[0].endswith(": go1.26.12"))
    fields={}
    for line in lines[1:]:
        if line.startswith("\tbuild\t"):
            key,sep,value=line.split("\t",2)[2].partition("=")
            need(sep and key not in fields);fields[key]=value
    required={"GOOS":"linux","GOARCH":"amd64","GOAMD64":"v1","CGO_ENABLED":"0","-trimpath":"true"}
    need(all(fields.get(k)==v for k,v in required.items()))
    return {"schema":"fang-radix-diagnostic-I-client-v1","go_version":"go1.26.12","build":required,
            "source":{k:ordinary(HERE/k,1<<20) for k in FIXED_SOURCE_FILES},
            "tests":{"exit":0,"sha256":client_receipt.sha(raw)},"binary":identity(binary),
            "research_only":True,"separate_observer_not_production":True}

def prove_inputs(output,originals):
    images={k:identity(v) for k,v in originals.items()}
    need(all(images[k]==x for k,x in EXPECTED.items())
         and len({v["sha256"] for v in images.values()})==3
         and len({(p.stat().st_dev,p.stat().st_ino) for p in originals.values()})==3)
    u=client_receipt.receipt(originals["U"],output/"client-tests.log")
    need(host.read_json(output/"precision-client.json")==u and u["binary"]==images["U"])
    i=i_receipt(originals["I"],output/"diagnostic-I-tests.log")
    need(host.read_json(output/"diagnostic-I-client.json")==i and i["binary"]==images["I"])
    strict=output/"strict"/"base"
    record=host.read_json(output/"base-native.json");manifest=host.read_json(strict/"source.json")
    revision,tree=primary.BASE,primary.BASE_TREE
    need(check_native.exact_arm(revision,tree,"radix-http")
         and record["schema"]=="strict-preboxed-native-1"
         and record["revision"]==revision and record["tree"]==tree and record["role"]=="radix-http"
         and record["fixture_sha256"]==source.FIXTURE_PINS["radix-http"]["sha256"]
         and manifest["fixture"]=={"kind":"radix-http",**source.FIXTURE_PINS["radix-http"]}
         and manifest["overlay"]["fang_server.rt"]==source.FIXTURE_PINS["radix-http"]
         and record["native_sha256"]==record["verdict_sha256"]==images["base"]["sha256"]
         and record["native_bytes"]==images["base"]["bytes"]
         and record["no_fallback"] is True and record["byte_equal"] is True
         and record["declared_axiom_ledger"] is False and record["fixture_root_to_verdict_bound"] is True
         and record["full_fang_source_proof_bound"] is True and record["full_pinned_std_logic_compiler_bound"] is True
         and record["strict_graph_controls"]==list(graph.CONTROL_NAMES)
         and record["compiler_sha256"]==source.RATTLE_COMPILER_SHA256
         and host.digest(strict/"source.json")==record["manifest_sha256"]
         and host.digest(strict/"graph.json")==record["exact_graph_report_sha256"]
         and host.digest(strict/"projection.json")==record["projection_sha256"]
         and host.digest(strict/"image.json")==record["image_receipt_sha256"]
         and identity(strict/"verdict.elf")==identity(strict/"published.elf")==images["base"]
         and not (strict/"verdict.elf").samefile(strict/"published.elf"))
    return images,record,u,i

def public_host(actual):
    keep=("schema","cpu_affinity","cpu_model","topology","effective_cpu_capacity",
          "init_cgroup_ns","runner_image","uname","open_file_limit")
    result={k:actual[k] for k in keep}
    # platform.uname includes a randomly assigned cloud hostname; redact it.
    result["uname"]={k:v for k,v in result["uname"].items() if k!="node"}
    result["quota_chain"]=[{"depth":i,"scope":r["scope"],"cpu_max":r["cpu_max"]}
                           for i,r in enumerate(actual["quota_chain"])]
    result["actual_cgroup_identity_verified"]=True
    return result

def wire_preflight(binary,cell,folder,private,placement):
    target=private/("wire-"+cell)
    desc=primary.preflight("base",(cell,2),binary,target,placement)
    try:
        row=primary.replay_wire(private,desc,"base",(cell,2),identity(binary))
        need(row["status"]=="exact-wire-pass")
        # Only exact expected synthetic wire observations are retained,
        # not actual temporary listener, stdout or stderr text.
        write(folder/(cell+".json"),row)
        return {"cell":cell,"status":"exact-wire-pass","receipt_sha256":host.digest(folder/(cell+".json"))}
    finally:
        shutil.rmtree(target)
        need(not target.exists())

def client_command(client,port,cell,clients,count,batch,rate,stagger,placement,trace_dir=None):
    cmd,env=primary.phase_command(client,port,cell,clients,count,batch,rate,stagger,placement)
    if trace_dir is not None:
        need((clients,count,batch,rate,stagger)==(16,3000,64,RATE,0))
        env=dict(env,FANG_RADIX_DIAG_PRIVATE=str(trace_dir))
    return cmd,env

def capture_command(cmd,env,priv,name):
    out=priv/(name+".raw");err=priv/(name+".err")
    with out.open("xb") as co,err.open("xb") as ce:
        begin=time.monotonic_ns()
        result=subprocess.run(cmd,stdout=co,stderr=ce,env=env,timeout=primary.CLIENT_TIMEOUT,preexec_fn=child_limit)
        end=time.monotonic_ns()
    return result.returncode,begin,end,out,err

def validate_client(out,err,code,clients,count,batch,rate,dest):
    evidence={"stdout":ordinary(out,STDOUT_CAP),"stderr":ordinary(err,STDERR_CAP,allow_empty=True),"exit":code}
    need(code==0 and evidence["stderr"]["bytes"]==0)
    raw=host.read_json(out,STDOUT_CAP)
    result=primary.phase_wire(raw,clients,count,batch,rate)
    # Strictly validated fixed JSON wire only; arbitrary failure text stays private.
    with dest.open("xb") as stream:stream.write(out.read_bytes())
    need(ordinary(dest,STDOUT_CAP)==evidence["stdout"])
    return result,evidence,raw

def unpaced(u,port,cell,clients,count,batch,stagger,priv,name,dest,placement):
    cmd,env=client_command(u,port,cell,clients,count,batch,0,stagger,placement)
    code,begin,end,out,err=capture_command(cmd,env,priv,name)
    row,evidence,_=validate_client(out,err,code,clients,count,batch,0,dest)
    return row,evidence

def attempt_identity(binding):
    return {"decoder_image":binding["decoder"],"tool_receipt":binding["tool_receipt"],
            "fresh_tiny_report":binding["tiny_report"],"invocation":decoder_binding.dt.INVOCATION}

def validate_attempt(attempt,binding,accepted):
    base=attempt_identity(binding)
    need(type(attempt) is dict and all(attempt.get(k)==v for k,v in base.items()))
    if "decoder" not in attempt:
        need(set(attempt)==set(base)|{"parse_status","selected_model_status"}
             and attempt["parse_status"]==attempt["selected_model_status"]=="not-reached" and not accepted)
        return
    need(set(attempt)==set(base)|{"decoder","parse_status","selected_model_status"}
         and attempt["parse_status"] in ("accepted","refused")
         and attempt["selected_model_status"] in ("accepted","refused","not-reached"))
    result=observer.validate_stream(attempt["decoder"])
    if attempt["selected_model_status"] in ("accepted","refused"):
        need(result["status"]=="admitted" and attempt["parse_status"]=="accepted")
    if attempt["parse_status"]=="refused":need(attempt["selected_model_status"]=="not-reached")
    need(accepted==(attempt["selected_model_status"]=="accepted"))

def trace_receipt(private,raw,outer,go,folder,raw_report,decoder,binding,attempt):
    trace=private/"trace.bin";anchor=private/"anchors.json"
    original=observer.bounded_file(trace,observer.TRACE_CAP)
    anchor_id=ordinary(anchor,1<<20)
    data=host.read_json(anchor,1<<20)
    need(decoder_binding.prep.executable(decoder)==binding["decoder"])
    parsed=observer.decode_model(go,decoder,trace,private/"decoder.err",attempt)
    need(decoder_binding.prep.executable(decoder)==binding["decoder"])
    attempt["selected_model_status"]="refused"
    metric=observer.metric_replay(data,raw["elapsed_ns"],outer,original["bytes"])
    timeline=observer.modeled_timeline(parsed,data["anchors"],raw["elapsed_ns"],outer)
    assoc=observer.associations(raw_report,timeline)
    need(observer.bounded_file(trace,observer.TRACE_CAP)==original and ordinary(anchor,1<<20)==anchor_id)
    # The validated anchor JSON contains only the fixed sanitized fields;
    # retain its exact original bytes, unlike the private raw trace.
    with (folder/"anchors.json").open("xb") as stream:stream.write(anchor.read_bytes())
    need(ordinary(folder/"anchors.json",1<<20)==anchor_id)
    write(folder/"timeline.json",timeline)
    write(folder/"associations.json",assoc)
    attempt["selected_model_status"]="accepted"
    validate_attempt(attempt,binding,True)
    result={"schema":"fang-radix-go-trace-result-prepared-v1","status":"selected-parsed-model-replayed",
            "raw_trace":original,"raw_anchor":anchor_id,"go_version":"go1.26.12","decoder":decoder_binding.dt.INVOCATION,
            "decoder_attempt":attempt,
            "metric_deltas":metric,"all_metrics_available":all(v["status"]=="measured" for v in metric.values()),
            "selected":{"anchors":ordinary(folder/"anchors.json",PUBLIC_CAP),
                        "timeline":ordinary(folder/"timeline.json",PUBLIC_CAP),
                        "associations":ordinary(folder/"associations.json",PUBLIC_CAP)},
            "raw_trace_not_uploaded":True,"physical_overlap_or_cause_claim":False}
    write(folder/"trace-receipt.json",result)
    return result

def row_sample(cell,rep,arm,binary,u,client,folder,private,placement,host_data,go,decoder,binding):
    folder.mkdir();private.mkdir(mode=0o700)
    row={"schema":"fang-radix-generator-row-prepared-v1","case":cell,"routes":2,"rep":rep,"arm":arm,
         "offered":RATE,"count":COUNT,"clients":16,"batch":64,"status":"incomplete",
         "binary":identity(binary),"client":identity(client),"warmup_client":identity(u),
         "placement":placement,"server_exit":None,"client_exit":None,"forced_kill":False,
         "diagnostic_status":"not-requested" if arm=="U" else "not-completed"}
    if arm=="I":
        row["trace_attempt"]=attempt_identity(binding)|{"parse_status":"not-reached","selected_model_status":"not-reached"}
    need(decoder_binding.prep.executable(decoder)==binding["decoder"])
    server=None
    try:
        with (private/"server.raw").open("xb") as out,(private/"server.err").open("xb") as err:
            server=primary.launch(binary,cell,2,out,err,placement)
            try:
                port=run.await_port(server,private/"server.raw")
                start=host.pid_start(Path("/proc")/str(server.pid))
                host.same_process(server,binary,start)
                need(sorted(os.sched_getaffinity(server.pid))==sorted(placement["server"]))
                row["network_before"]=host.bound_network(server.pid)
                row["listener_ready_rss"]=run.peak_rss(server.pid)
                row["effective_listener"]=host.observe_listener(server,binary,start,port)
                row["warmup_tcp"]={"network_before":host.bound_network(server.pid),"before":run.tcp_snapshot()}
                row["readiness"],ready_e=unpaced(u,port,cell,1,1,1,0,private,"readiness",folder/"readiness.json",placement)
                row["warmup"],warm_e=unpaced(u,port,cell,16,64,64,500,private,"warmup",folder/"warmup.json",placement)
                row["client_evidence"]={"readiness":ready_e,"warmup":warm_e}
                row["warmup_tcp"]["after"]=run.tcp_snapshot()
                row["warmup_tcp"]["network_after"]=host.bound_network(server.pid)
                row["warm_rss"]=run.peak_rss(server.pid)
                clock,res,hz=host.process_clock(server,binary,start)
                cmd,env=client_command(client,port,cell,16,3000,64,RATE,0,placement,private if arm=="I" else None)
                before_ids,before_noise=noise.snapshot(host_data,sorted(placement["client"]))
                row["tcp"]={"network_before":host.bound_network(server.pid),"before":run.tcp_snapshot()}
                row["cpu"]={"resolution_ns":res,"hz":hz,
                            "before":host.cpu_endpoint(server,binary,start,clock,res,hz)}
                code,begin,end,raw_file,err_file=capture_command(cmd,env,private,"measurement")
                row["client_spawned_ns"]=begin;row["client_finished_ns"]=end;row["client_exit"]=code
                row["cpu"]["after"]=host.cpu_endpoint(server,binary,start,clock,res,hz)
                row["tcp"]["after"]=run.tcp_snapshot()
                row["peak_rss"]=run.peak_rss(server.pid)
                host.same_process(server,binary,start)
                row["tcp"]["network_after"]=host.bound_network(server.pid)
                row["network_after"]=host.bound_network(server.pid)
                after_ids,after_noise=noise.snapshot(host_data,sorted(placement["client"]))
                need(before_ids==after_ids)
                row["host_counters"]={"before":before_noise,"after":after_noise,
                                      "same_actual_cgroup_chain":True,"delta":noise.replay(before_noise,after_noise)}
                _,measure_e,raw=validate_client(raw_file,err_file,code,16,3000,64,RATE,folder/"measurement.json")
                row["client_evidence"]["measurement"]=measure_e
                row["validated"]=primary.valid_measurement(row,raw,(cell,2))
            finally:primary.clean_server(server,row)
        need(row["server_exit"]==0 and not row["forced_kill"])
        ready=ordinary(private/"server.raw",8192)
        err=ordinary(private/"server.err",STDERR_CAP,allow_empty=True)
        need(err["bytes"]==0 and (private/"server.raw").read_bytes()==f"READY {port}\n".encode())
        row["server_evidence"]={"ready_line_exact":True,"stdout":ready,"stderr":err}
        row["status"]="eligible" if row["validated"]["eligible"] else "load-refused"
        raw_report=observer.raw_diagnostics(raw)
        write(folder/"raw-diagnostics.json",raw_report)
        if arm=="I":
            try:
                tr=trace_receipt(private,raw,end-begin,go,folder,raw_report,decoder,binding,row["trace_attempt"])
                row["diagnostic_status"]="selected-parsed-model-replayed"
                row["trace_metrics_all_available"]=tr["all_metrics_available"]
            except (OSError,ValueError,TypeError,KeyError,IndexError,RuntimeError,subprocess.SubprocessError):
                # Raw trace/decoded error details stay private, including on refusal.
                row["diagnostic_status"]="trace-refused"
                if row["trace_attempt"]["selected_model_status"]=="accepted":
                    row["trace_attempt"]["selected_model_status"]="refused"
                validate_attempt(row["trace_attempt"],binding,False)
                for name in ("anchors.json","timeline.json","associations.json","trace-receipt.json"):
                    p=folder/name
                    if p.exists():p.unlink()
                row["trace_failure"]={"reason":"fixed-trace-model-or-bounded-decoder-refused"}
                for name,cap in (("trace.bin",observer.TRACE_CAP),("anchors.json",1<<20),("decoder.err",observer.STDERR_CAP)):
                    p=private/name
                    try:row["trace_failure"][name]=ordinary(p,cap,allow_empty=True)
                    except (OSError,ValueError):pass
    except (OSError,ValueError,KeyError,TypeError,RuntimeError,IndexError,subprocess.SubprocessError) as e:
        row["status"]="structural-refused";row["refusal"]=type(e).__name__
        # Bounded digest metadata only for unvalidated output.
        row["private_failure"]={}
        allowed={"readiness.raw","readiness.err","warmup.raw","warmup.err","measurement.raw","measurement.err",
                 "server.raw","server.err","trace.bin","anchors.json","decoder.err"}
        for p in private.iterdir():
            if p.name in allowed and p.is_file() and not p.is_symlink():
                try:row["private_failure"][p.name]=ordinary(p,observer.TRACE_CAP,allow_empty=True)
                except (OSError,ValueError):pass
    finally:
        if server is not None and server.poll() is None:
            server.kill();row["server_exit"]=server.wait(timeout=10);row["forced_kill"]=True
            row["status"]="structural-refused";row["refusal"]="ForcedKill"
        shutil.rmtree(private)
        need(not private.exists() and not private.is_symlink())
    row["private_raw_removed"]=True
    need(identity(binary)==row["binary"] and identity(client)==row["client"] and identity(u)==row["warmup_client"]
         and decoder_binding.prep.executable(decoder)==binding["decoder"])
    row["raw_files"]={p.name:ordinary(p,PUBLIC_CAP) for p in folder.iterdir()}
    write(folder/"row.json",row)
    return {"name":folder.name,"cell":cell,"rep":rep,"arm":arm,"row_sha256":host.digest(folder/"row.json"),
            "status":row["status"],"diagnostic_status":row["diagnostic_status"]}

def replay(item,folder,binary,u,client,placement,binding):
    path=folder/"row.json";need(item["row_sha256"]==host.digest(path))
    row=host.read_json(path,PUBLIC_CAP)
    need(row["schema"]=="fang-radix-generator-row-prepared-v1" and row["case"]==item["cell"] and row["routes"]==2
         and row["rep"]==item["rep"] and row["arm"]==item["arm"] and row["status"]==item["status"]
         and row["diagnostic_status"]==item["diagnostic_status"] and row["offered"]==RATE
         and row["count"]==COUNT and row["clients"]==16 and row["batch"]==64
         and row["binary"]==identity(binary) and row["client"]==identity(client)
         and row["warmup_client"]==EXPECTED["U"]==identity(u) and row["placement"]==placement
         and row["private_raw_removed"] is True
         and row["raw_files"]=={p.name:ordinary(p,PUBLIC_CAP) for p in folder.iterdir() if p.name!="row.json"})
    if row["status"]=="structural-refused":
        need("refusal" in row);return row
    need(row["status"] in ("eligible","load-refused") and row["server_exit"]==row["client_exit"]==0
         and row["forced_kill"] is False and row["server_evidence"]["ready_line_exact"] is True
         and row["server_evidence"]["stderr"]["bytes"]==0)
    raw=host.read_json(folder/"measurement.json",STDOUT_CAP)
    result=primary.valid_measurement(row,raw,(row["case"],2))
    need(result==row["validated"] and (row["status"]=="eligible")==result["eligible"])
    for name,clients,count,batch in (("readiness",1,1,1),("warmup",16,64,64)):
        need(row[name]==primary.phase_wire(host.read_json(folder/(name+".json"),STDOUT_CAP),clients,count,batch,0))
    need(set(row["client_evidence"])=={"readiness","warmup","measurement"})
    for name,evidence in row["client_evidence"].items():
        need(set(evidence)=={"stdout","stderr","exit"} and evidence["stdout"]==ordinary(folder/(name+".json"),STDOUT_CAP)
             and evidence["stderr"]=={"bytes":0,"sha256":hashlib.sha256(b"").hexdigest()} and evidence["exit"]==0)
    need(row["host_counters"]["same_actual_cgroup_chain"] is True
         and noise.replay(row["host_counters"]["before"],row["host_counters"]["after"])==row["host_counters"]["delta"])
    raw_report=observer.raw_diagnostics(raw)
    need(raw_report==host.read_json(folder/"raw-diagnostics.json",PUBLIC_CAP))
    if row["arm"]=="U":
        need(row["diagnostic_status"]=="not-requested" and "trace_attempt" not in row)
    elif row["diagnostic_status"]=="selected-parsed-model-replayed":
        receipt=host.read_json(folder/"trace-receipt.json")
        validate_attempt(row["trace_attempt"],binding,True)
        need(receipt["schema"]=="fang-radix-go-trace-result-prepared-v1"
             and receipt["decoder_attempt"]==row["trace_attempt"]
             and receipt["raw_trace_not_uploaded"] is True and receipt["physical_overlap_or_cause_claim"] is False
             and receipt["status"]==row["diagnostic_status"] and receipt["decoder"]==decoder_binding.dt.INVOCATION
             and receipt["selected"]=={name:ordinary(folder/(name+".json"),PUBLIC_CAP) for name in ("anchors","timeline","associations")})
        anchors=host.read_json(folder/"anchors.json")
        outer=row["client_finished_ns"]-row["client_spawned_ns"]
        metrics=observer.metric_replay(anchors,raw["elapsed_ns"],outer,receipt["raw_trace"]["bytes"])
        need(metrics==receipt["metric_deltas"] and receipt["raw_anchor"]==ordinary(folder/"anchors.json",1<<20)
             and row["trace_metrics_all_available"]==receipt["all_metrics_available"]==all(v["status"]=="measured" for v in metrics.values()))
        timeline=host.read_json(folder/"timeline.json",PUBLIC_CAP)
        need(observer.validate_timeline(timeline,anchors["anchors"],raw["elapsed_ns"],outer))
        need(observer.associations(raw_report,timeline)==host.read_json(folder/"associations.json",PUBLIC_CAP))
    else:
        need(row["diagnostic_status"]=="trace-refused" and "trace_failure" in row)
        validate_attempt(row["trace_attempt"],binding,False)
        if "decoder" in row["trace_attempt"]:
            observed_stderr=row["trace_attempt"]["decoder"]["stderr"]
            if observed_stderr is not None:need(row["trace_failure"]["decoder.err"]==observed_stderr)
    expected={"readiness.json","warmup.json","measurement.json","raw-diagnostics.json"}
    if row["diagnostic_status"]=="selected-parsed-model-replayed":expected|={"anchors.json","timeline.json","associations.json","trace-receipt.json"}
    need(set(row["raw_files"])==expected)
    return row

def budget(start,job_start,remaining,now):
    need(0<job_start<=start<=now and type(remaining) is list)
    planning=sum(165 if arm=="I" else 35 for _,_,arm in remaining)
    return {"remaining_rows":len(remaining),"planned_seconds":planning,"final_reserve_seconds":RESERVE,
            "measurement_elapsed_ns":now-start,"job_elapsed_ns":now-job_start,
            "prospective_fit":now-start+(planning+RESERVE)*1_000_000_000<=MEASUREMENT_BUDGET*1_000_000_000
                           and now-job_start+(planning+RESERVE)*1_000_000_000<=JOB_BUDGET*1_000_000_000}

def pairs(rows):
    need([(r["case"],r["rep"],r["arm"]) for r in rows]==list(SCHEDULE))
    result=[]
    for cell in ("404","wild"):
        for rep in (1,2):
            u,i=(next(r for r in rows if (r["case"],r["rep"],r["arm"])==(cell,rep,arm)) for arm in ("U","I"))
            item={"cell":cell,"rep":rep,"U_status":u["status"],"I_status":i["status"],"I_trace_status":i["diagnostic_status"]}
            if u["status"]==i["status"]=="eligible" and i["diagnostic_status"]=="selected-parsed-model-replayed" and i.get("trace_metrics_all_available") is True:
                a,b=u["validated"]["metrics"],i["validated"]["metrics"]
                need(set(a)==set(b) and all(v>0 for v in a.values()) and all(v>0 for v in b.values()))
                item["status"]="descriptive-qualified-observer-overhead-only"
                item["descriptive_I_over_U_percent"]={k:100*(b[k]/a[k]-1) for k in sorted(a)}
            else:item["status"]="observer-overhead-not-cleanly-quantifiable"
            result.append(item)
    return {"pairs":result,"no_arm_median_interval_or_candidate_ranking":True}

def cleanup(output):
    report=host.read_json(output/"generator-report.json",PUBLIC_CAP)
    prep=host.read_json(output/"network-preparation.json")
    gone=host.read_json(output/"network-cleanup.json")
    witness=host.read_json(output/"network-cleanup-identity.json")
    try:(Path("/run/netns")/host.NETNS_NAME).lstat()
    except FileNotFoundError:absent=True
    else:absent=False
    need(report["schema"]=="fang-radix-generator-diagnostic-prepared-v1" and report["status"]=="complete-raw-replay-review-required"
         and report["research"]==os.environ["GITHUB_SHA"] and report["run_id"]==os.environ["GITHUB_RUN_ID"]
         and report["attempt"]=="1"==os.environ["GITHUB_RUN_ATTEMPT"]
         and report["network"]["network_preparation_sha256"]==host.digest(output/"network-preparation.json")
         and report["private_root_removed"] is True
         and report["prepared_decoder_file_stamp_unchanged_during_rows"] is True)
    primary.same_scope_cleanup(prep,gone,report["network"],os.readlink("/proc/self/ns/net"),absent,
                               report["research"],report["run_id"],report["attempt"])
    need(witness=={"schema":"fang-radix-generator-network-cleanup-identity-v1","research_commit":report["research"],
                   "run_id":report["run_id"],"attempt":report["attempt"],"namespace":prep["network_namespace"],
                   "identity_checked":True,"pids_empty":True,"removed":True,"measurement_step_exit":0})
    decoder_clean=decoder_binding.finalize(output,report["decoder_preflight"],report["network"])
    write(output/"generator-cleanup-verified.json",{"status":"complete-exact-isolation-cleanup-replay",
         "report_sha256":host.digest(output/"generator-report.json"),
         "preparation_sha256":host.digest(output/"network-preparation.json"),
         "cleanup_sha256":host.digest(output/"network-cleanup.json"),
         "cleanup_identity_sha256":host.digest(output/"network-cleanup-identity.json"),
         "named_namespace_absent":True,"private_raw_removed":True,"decoder_cleanup":decoder_clean,
         "not_capacity_or_merge_clearance":True})

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin-dir",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--private-root",type=Path,required=True)
    parser.add_argument("--verify-cleanup",action="store_true")
    parser.add_argument("--bind-I",action="store_true")
    args=parser.parse_args()
    output=args.output.resolve();bins=args.bin_dir.resolve();private=args.private_root.resolve()
    if args.bind_I:
        write(output/"diagnostic-I-client.json",i_receipt(bins/"client-i",output/"diagnostic-I-tests.log"));return 0
    if args.verify_cleanup:
        need(not private.exists() and not private.is_symlink())
        cleanup(output);return 0
    start=time.monotonic_ns();job_start=int(os.environ["FANG_RESEARCH_JOB_START_NS"]);head=git("rev-parse","HEAD")
    need(head==os.environ["GITHUB_SHA"] and os.environ["GITHUB_RUN_ATTEMPT"]=="1"
         and os.environ["GITHUB_RUN_ID"].isdigit()
         and os.environ["GITHUB_RUN_ID"] not in (PRIOR_RUN,PRIOR_DIAGNOSTIC["run_id"],decoder_binding.PRIOR["run_id"])
         and os.environ["GITHUB_REF"]==REF and os.environ["GITHUB_ACTOR"]=="hvckfy"
         and os.environ["GITHUB_ACTOR_ID"]=="174900658" and os.environ["GITHUB_REPOSITORY"]=="hvckfy/Rattle-Fang"
         and os.environ["GITHUB_REPOSITORY_ID"]=="1503609059" and os.environ["RUNNER_ENVIRONMENT"]=="github-hosted"
         and os.environ["RATTLE_COMMIT"]==source.RATTLE
         and git("rev-list","--parents","-n1","HEAD").split()==[head,PARENT]
         and git("rev-parse",PARENT+"^{tree}")==PARENT_TREE and git("rev-parse",primary.BASE+"^{tree}")==primary.BASE_TREE
         and subprocess.check_output(["bazel","--version"],text=True,timeout=30).strip()=="bazel 9.3.1"
         and primary.request_count(RATE)==COUNT and primary.SECONDS==16 and primary.CLIENTS==16 and primary.BATCH==64)
    need(private.name=="radix-diag-private" and not private.exists() and not private.is_symlink())
    go=fixed_go();originals={"base":bins/"base","U":bins/"client","I":bins/"client-i"}
    images,proof,u,i=prove_inputs(output,originals)
    actual=host.host_identity()
    network=host.network_observation(output,actual["init_cgroup_ns"])
    # The fresh tiny smoke must be actually admitted, not merely a green job,
    # and the exact prepared path/content identity is used by all I rows.
    binding=decoder_binding.tiny_admitted(output,network)
    decoder=decoder_binding.roots(output)[1]/"trace-decoder"
    need(all(not decoder.samefile(p) for p in originals.values()))
    decoder_file_stamp=decoder_stamp(decoder)
    listener=host.calibrate_queue()
    cpus=sorted(os.sched_getaffinity(0));split=run.placements(cpus)["split"]
    placement={"server":split["server"],"client":split["client"]}
    need(actual["cpu_affinity"]==cpus and len(cpus)==4 and actual["effective_cpu_capacity"]==4.0
         and not split["core_shared_by_sides"] and host.complete_whole_cores(actual["topology"],placement))
    masks={}
    for role in placement:
        cmd,env=run.pinned(["/usr/bin/python3","-I","-B","-c","import json,os; print(json.dumps(sorted(os.sched_getaffinity(0))))"],primary.ENV,placement[role])
        masks[role]=json.loads(subprocess.check_output(cmd,env=env,timeout=5))
        need(masks[role]==sorted(placement[role]))
    report={"schema":"fang-radix-generator-diagnostic-prepared-v1","status":"incomplete","research":head,"tree":git("rev-parse","HEAD^{tree}"),
            "parent":PARENT,"parent_tree":PARENT_TREE,"base":primary.BASE,"base_tree":primary.BASE_TREE,
            "run_id":os.environ["GITHUB_RUN_ID"],"attempt":"1","prior_primary_run":PRIOR_RUN,"prior_primary_artifact":PRIOR_ARTIFACT,
            "prior_generator_diagnostic":PRIOR_DIAGNOSTIC,"decoder_preflight":binding,
            "host":public_host(actual),"network":network,"placement":placement,"taskset_masks":masks,"listener_calibration":listener,
            "images":images,"proof":proof,"U":u,"I":i,
            "design":{"rows":[list(x) for x in SCHEDULE],"rate":RATE,"count":COUNT,"clients":16,"batch":64,
                      "seconds":16,"warmup_count":1024,"warmup_stagger_ms":500,"U_only_readiness_warmup":True,
                      "diagnostic_only":True,"no_primary_qualification_or_candidate_performance":True},
            "wire":[],"rows":[]}
    receipt=output/"generator-report.json"
    def publish():rewrite(receipt,report)
    publish()
    private.mkdir(mode=0o700)
    wires=output/"wire";wires.mkdir();rowsdir=output/"rows";rowsdir.mkdir()
    copies=bins/"diagnostic-copies";copies.mkdir();rows=[];physical=set()
    try:
        for cell in ("404","wild"):
            report["wire"].append(wire_preflight(originals["base"],cell,wires,private,placement));publish()
        remaining=list(SCHEDULE)
        while remaining:
            timing=budget(start,job_start,remaining,time.monotonic_ns())
            if not timing["prospective_fit"]:
                report["status"]="time-budget-refused-no-comparison";report["budget_refusal"]=timing;publish();return 1
            cell,rep,arm=remaining.pop(0)
            label=f"{cell}-{rep}-{arm}";server=copies/(label+"-server");client=copies/(label+"-client")
            shutil.copy2(originals["base"],server);shutil.copy2(originals[arm],client)
            for path,key in ((server,"base"),(client,arm)):
                st=path.stat();pair=(st.st_dev,st.st_ino)
                need(pair not in physical and identity(path)==images[key] and not path.samefile(originals[key]))
                physical.add(pair)
            item=row_sample(cell,rep,arm,server,originals["U"],client,rowsdir/label,private/label,placement,actual,go,decoder,binding)
            report["rows"].append(item);publish()
            row=replay(item,rowsdir/label,server,originals["U"],client,placement,binding);rows.append(row)
            need(all(identity(p)==images[k] for k,p in originals.items())
                 and decoder_binding.prep.executable(decoder)==binding["decoder"]
                 and decoder_stamp(decoder)==decoder_file_stamp)
            print(label,item["status"],item["diagnostic_status"],flush=True)
            if row["status"]=="structural-refused":
                report["status"]="structural-refused-no-comparison";publish();return 1
        need(len(physical)==16 and actual==host.host_identity() and network==host.network_observation(output,actual["init_cgroup_ns"])
             and decoder_binding.tiny_admitted(output,network)==binding
             and decoder_stamp(decoder)==decoder_file_stamp)
        report["prepared_decoder_file_stamp_unchanged_during_rows"]=True
        report["observer_overhead"]=pairs(rows)
        report["diagnostic_scope"]={"all_load_rows_eligible":all(r["status"]=="eligible" for r in rows),
               "all_instrumented_models_admitted":all(r["diagnostic_status"]=="selected-parsed-model-replayed" for r in rows if r["arm"]=="I"),
               "all_measured_and_warmup_tcp_deltas_zero":all(not any(r["validated"]["tcp_delta"].values())
                    and not any(r["validated"]["warmup_tcp_delta"].values()) for r in rows),
               "not_primary_qualification_or_candidate_performance":True}
        report["final_budget"]=budget(start,job_start,[],time.monotonic_ns())
        need(report["final_budget"]["prospective_fit"])
    finally:
        shutil.rmtree(private)
        need(not private.exists() and not private.is_symlink())
        report["private_root_removed"]=True;publish()
    report["status"]="complete-raw-replay-review-required";publish()
    (output/"summary.md").write_text("# Baseline-only generator diagnostic (prepared decoder)\n\nFresh exact tiny smoke admitted before eight fixed rows; no rate selection, Fang/Axum ranking or merge clearance. Go parsed-timeline model is conditional, not physical causal proof.\n",encoding="utf-8")
    return 0

if __name__=="__main__":sys.exit(main())
