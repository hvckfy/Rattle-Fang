#!/usr/bin/env python3
"""Prospective separate same-owned delayed 20 ms / 4k Phase A only."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import statistics
import subprocess
import sys
import time

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent))
sys.path.insert(0,str(HERE))
import run
import phase_a_host as host
import phase_a_prior as prior
import precision_client
import strict_build_inputs as source
import strict_graph as graph

STATIC_PARENT="9647c068c8e49f7dc4bca321b38e032cf7f0b1cc"
STATIC_TREE="6a6f31be1bc930c09bd53bb3f13df1334f9e5b4d"
REF="refs/heads/bench/553-exclusive-last-owner-mixed-4k-v1"
ARMS=("base-1","head-1","base-2","head-2")
SQUARE=((0,1,3,2),(1,2,0,3),(2,3,1,0),(3,0,2,1))
QUAL_ARMS=("base-1","base-2")
QUAL_REPS=2
REPS=8
CLIENTS=128
BATCH=16
COUNT=98304
RATE=4000
DELAY_MS=20
WORKERS=64
WARM_PER_CLIENT=8
WARM_STAGGER_MS=500
SERVER_LIMIT=0.70
CLIENT_LIMIT=0.70
CLASS_LATE_LIMIT=0.25
CLASS_BLOCKED_LIMIT=0.25
MIN_TICKS=150
CLIENT_TIMEOUT=60
MAX_ROWS=36
ROW_PLANNING_SECONDS=35
MEASUREMENT_BUDGET_SECONDS=90*60
JOB_PLANNING_BUDGET_SECONDS=110*60
FINAL_RESERVE_SECONDS=5*60
T95_DF7=2.365
ENV={"PATH":"/usr/bin:/bin","GOMAXPROCS":"2","LANG":"C.UTF-8","LC_ALL":"C.UTF-8","TZ":"UTC"}


def need(ok,reason):
    if not ok: raise ValueError(reason)


def write(path,value):
    path.write_text(json.dumps(value,sort_keys=True,indent=2,allow_nan=False)+"\n",encoding="utf-8")


def git(*args):
    return subprocess.check_output(["git","-C",str(HERE.parents[1]),*args],text=True,timeout=60).strip()


def identity(path):
    need(path.is_file() and not path.is_symlink() and 0<path.stat().st_size<=128*(1<<20),"wrong bounded executable")
    return {"bytes":path.stat().st_size,"sha256":host.digest(path)}


def require_paced_elapsed(elapsed,clients,count,rate,outer_client_wall_ns=None):
    need(type(elapsed) is type(clients) is type(count) is type(rate) is int
         and elapsed>0 and clients>0 and count>0 and rate>0,"wrong exact paced elapsed inputs")
    final_due_ns=((clients*count-1)*1_000_000_000)//rate
    need(elapsed>=final_due_ns,"paced elapsed precedes exact last due")
    if outer_client_wall_ns is not None:
        need(type(outer_client_wall_ns) is int and 0<elapsed<=outer_client_wall_ns,
             "paced elapsed exceeds actual outer client process window")
    return final_due_ns


def tails(values):
    need(type(values) is list and values and all(type(v) is int and v>0 for v in values),"wrong raw latency roster")
    ordered=sorted(values)
    return {f"p{q}_ms":ordered[math.ceil(q*len(ordered)/100)-1]/1e6 for q in (50,95,99,99.9)} | {
        "count":len(values),"min_ms":ordered[0]/1e6}


def class_indices(clients,count):
    # The exact unchanged Go worker uses (ordinal+requests-remaining+i-1)%2
    # and the supervisor concatenates workers in ordinal order.
    need(type(clients) is type(count) is int and 0<clients<=128 and 0<count<=4096,
         "wrong exact mixed class shape")
    fast=[w*count+i for w in range(clients) for i in range(count) if (w+i)%2==0]
    waiting=[w*count+i for w in range(clients) for i in range(count) if (w+i)%2==1]
    need(len(fast)+len(waiting)==clients*count,"wrong actual mixed index roster")
    return {"fast":fast,"waiting":waiting}


def compare_class_arrays(raw,clients,count):
    lat=raw["latency_ns"];indices=class_indices(clients,count)
    need(type(lat) is list and len(lat)==clients*count,"wrong combined exact mixed array size")
    fast=[lat[i] for i in indices["fast"]]
    waiting=[lat[i] for i in indices["waiting"]]
    need(raw.get("fast_latency_ns")==fast
         and (raw.get("wait_latency_ns")==waiting if waiting else "wait_latency_ns" not in raw)
         and all(type(v) is int and v>0 for v in lat),"wrong exact ordered mixed class partition")
    return indices


def class_components(raw,indices):
    lat=raw["latency_ns"];parts={k:raw[k+"_ns"] for k in ("blocked","late","dial")}
    exchange=[v-sum(p) for v,*p in zip(lat,*parts.values())]
    need(all(v>0 for v in exchange),"invalid exact mixed exchange residual")
    parts={"blocked":parts["blocked"],"late":parts["late"],"connect":parts["dial"],"exchange":exchange}
    result={}
    for name,pool in indices.items():
        need(pool,"missing exact measured mixed class")
        slow=sorted(pool,key=lambda i:lat[i])[-max(1,len(pool)//100):]
        total=sum(lat[i] for i in slow)
        result[name]={"slowest_count":len(slow),"total_latency_ns":total,
                      "slowest_percent_share":{k:sum(v[i] for i in slow)/total for k,v in parts.items()}}
    return result


def phase_wire(raw,clients,count,batch,rate):
    common={"elapsed_ns","connections","latency_ns","errors","fast_latency_ns"}
    paced={"blocked_ns","late_ns","dial_ns","cpu_ns","heartbeat_ns","heartbeat_expirations"}
    index_shape=class_indices(clients,count)
    if index_shape["waiting"]:common.add("wait_latency_ns")
    need(set(raw)==common|(paced if rate else set()) and raw["errors"]==[]
         and type(raw["elapsed_ns"]) is int and raw["elapsed_ns"]>0
         and type(raw["connections"]) is int and raw["connections"]==(
             run.rated_connections(clients,count,batch) if rate else clients*math.ceil(count/batch)),
         "wrong exact raw mixed client wire/count roster")
    indices=compare_class_arrays(raw,clients,count)
    classes={"all":tails(raw["latency_ns"]),"fast":tails(raw["fast_latency_ns"])}
    if indices["waiting"]:
        classes["waiting"]=tails(raw["wait_latency_ns"])
        need(classes["waiting"]["min_ms"]>=DELAY_MS-1,"delayed result returned too early")
    if rate:
        need((clients,count,batch,rate)==(CLIENTS,COUNT//CLIENTS,BATCH,RATE),
             "wrong fixed Phase A paced shape")
        require_paced_elapsed(raw["elapsed_ns"],clients,count,rate)
        parts=[raw[x] for x in ("blocked_ns","late_ns","dial_ns")]
        need(all(type(v) is list and len(v)==clients*count and all(type(x) is int and x>=0 for x in v) for v in parts)
             and all(sum(x)<l for l,*x in zip(raw["latency_ns"],*parts))
             and type(raw["cpu_ns"]) is int and raw["cpu_ns"]>0,"invalid exact paced timing components")
        load=run.rate_metrics(raw,rate,2)
        need(load["connects"]==raw["connections"]-clients,"wrong nonpreopened measured dial timing roster")
        return {"classes":classes,"class_components":class_components(raw,indices),"load":load,
                "client_cpu_us_per_request":raw["cpu_ns"]/1000/(clients*count)}
    return {"classes":classes}


def phase_command(client,port,clients,count,batch,rate,stagger,placement):
    command=[client,"-port",str(port),"-workload","mixed","-clients",str(clients),
             "-requests",str(count),"-batch",str(batch),"-rate",str(rate),"-stagger",str(stagger)+"ms"]
    return run.pinned(command,ENV,placement["client"])


def unpaced(client,port,clients,count,batch,stagger,folder,name,placement):
    command,env=phase_command(client,port,clients,count,batch,0,stagger,placement)
    with (folder/(name+".json")).open("x") as out,(folder/(name+".stderr.log")).open("x") as err:
        result=subprocess.run(command,stdout=out,stderr=err,env=env,timeout=CLIENT_TIMEOUT)
    need(result.returncode==0 and (folder/(name+".stderr.log")).stat().st_size==0,"readiness/warmup wire refused")
    return phase_wire(host.read_json(folder/(name+".json")),clients,count,batch,0)


def launch(binary,stdout,stderr,placement):
    command,env=run.pinned([binary,"--workers=64","--mixed","--deferred","--wait-ms=20"],ENV,placement["server"])
    return subprocess.Popen(command,stdin=subprocess.PIPE,stdout=stdout,stderr=stderr,env=env)


def clean_server(server,row):
    server.stdin.close()
    try:
        row["server_exit"]=server.wait(timeout=10)
    except subprocess.TimeoutExpired:
        server.kill()
        row["server_exit"]=server.wait(timeout=10)
        row["forced_kill"]=True


def validate_switches(value,placement):
    need(set(value)=={"before","after","exact_stable_cohort"} and value["exact_stable_cohort"] is True,
         "wrong actual context switch cohort witness")
    for x in (value["before"],value["after"]):
        need(set(x)=={"threads","affinity","switches"} and type(x["threads"]) is int
             and x["threads"]==host.EXPECTED_SERVER_THREADS and x["affinity"]==sorted(placement["server"])
             and type(x["switches"]) is int and x["switches"]>=0,"wrong exact actual thread-switch snapshot")
    delta=value["after"]["switches"]-value["before"]["switches"]
    need(delta>0,"missing positive process context-switch count")
    return delta


def eligibility(load,cpu,components,tcp,warmup_tcp):
    # All older gate predicates stay: >=99% offered, <90% client CPU,
    # <50% overall late tail and zero TCP. Stronger preregistered Phase A
    # quality also requires both CPU sides <70%, each class's blocked
    # and late top1% share <25%, and at least 150 proc CPU ticks.
    flags=list(load["client_limits"])
    if not load["rate_met"] or load["achieved_ratio"]<0.99:flags.append("offered-rate-missed")
    if load["client_cpu_share"]>=0.90:flags.append("original-client-limit")
    if load["slowest_percent_share"]["late"]>=0.50:flags.append("original-late-limit")
    if load["client_cpu_share"]>=CLIENT_LIMIT:flags.append("client-no-headroom")
    if cpu["server_cpu_share_upper"]>=SERVER_LIMIT:flags.append("server-no-headroom")
    if cpu["proc_delta_ticks"]<MIN_TICKS:flags.append("insufficient-independent-proc-tick-resolution")
    for label in ("fast","waiting"):
        shares=components[label]["slowest_percent_share"]
        if shares["late"]>=CLASS_LATE_LIMIT:flags.append(label+"-late-tail")
        if shares["blocked"]>=CLASS_BLOCKED_LIMIT:flags.append(label+"-blocked-tail")
    if any(tcp.values()):flags.append("measured-tcp-noise")
    if any(warmup_tcp.values()):flags.append("warmup-tcp-noise")
    return flags


def valid_measurement(row,raw,placement):
    need(row["clients"]==CLIENTS and row["count"]==COUNT and row["offered"]==RATE
         and row["batch"]==BATCH and row["wait_ms"]==DELAY_MS and row["workload"]=="mixed-owned-delayed"
         and row["client_exit"]==0,"wrong exact Phase A measured shape")
    data=phase_wire(raw,CLIENTS,COUNT//CLIENTS,BATCH,RATE)
    cpu=host.cpu_delta(row["cpu"]["before"],row["cpu"]["after"],row["cpu"]["hz"],
                       row["cpu"]["resolution_ns"],COUNT,2)
    need(type(row["client_spawned_ns"]) is type(row["client_finished_ns"]) is int
         and row["client_spawned_ns"]>=row["cpu"]["before"]["wall_after_ns"]
         and row["client_finished_ns"]<=row["cpu"]["after"]["wall_before_ns"],"detached actual client/CPU window")
    require_paced_elapsed(raw["elapsed_ns"],CLIENTS,COUNT//CLIENTS,RATE,
                          row["client_finished_ns"]-row["client_spawned_ns"])
    expected=host.process_witness();pair={"parent":expected,"server":expected}
    host.verify_listener_receipt(row["effective_listener"])
    need(row["network_before"]==row["network_after"]==pair and
         row["warmup_tcp"]["network_before"]==row["warmup_tcp"]["network_after"]==pair and
         row["tcp"]["network_before"]==row["tcp"]["network_after"]==pair,"detached isolated TCP measurement scope")
    td=host.tcp_delta(row["tcp"]["before"],row["tcp"]["after"])
    wd=host.tcp_delta(row["warmup_tcp"]["before"],row["warmup_tcp"]["after"])
    switches=validate_switches(row["switches"],placement)
    rss=row["peak_rss"];ready=row["listener_ready_rss"];warm=row["warm_rss"]
    need(rss["status"]==ready["status"]==warm["status"]=="measured"
         and type(rss["value"]) is type(ready["value"]) is type(warm["value"]) is int
         and rss["value"]>=warm["value"]>=ready["value"]>0,"missing exact process RSS/HWM")
    flags=eligibility(data["load"],cpu,data["class_components"],td,wd)
    metrics={"rps":COUNT*1e9/raw["elapsed_ns"],"server_cpu_us_per_request":cpu["server_cpu_us_per_request"],
             "server_cpu_jiffies_us_per_request":cpu["proc_delta_ticks"]*1e6/cpu["ticks_per_second"]/COUNT,
             "client_cpu_us_per_request":data["client_cpu_us_per_request"],"peak_rss_mib":rss["value"]/(1<<20),
             "server_switches_per_request":switches/COUNT}
    for label,values in data["classes"].items():
        for q in (50,95,99,99.9):metrics[f"{label}_p{q}_ms"]=values[f"p{q}_ms"]
    need(all(math.isfinite(v) and v>0 for v in metrics.values()),"invalid exact positive Phase A metrics")
    return {"cpu":cpu,"load":data["load"],"classes":data["classes"],"class_components":data["class_components"],
            "tcp_delta":td,"warmup_tcp_delta":wd,"tcp_network_namespace":expected["network_namespace"],
            "context_switch_delta":switches,"flags":flags,"eligible":not flags,"metrics":metrics,
            "requests_ge_100ms":sum(x>=100_000_000 for x in raw["latency_ns"]),
            "requests_ge_1s":sum(x>=1_000_000_000 for x in raw["latency_ns"])}


def sample(name,phase,rep,arm,binary,client,folder,placement):
    folder.mkdir()
    row={"schema":"fang-553-drop-phase-a-row-v1","phase":phase,"rep":rep,"arm":arm,
         "offered":RATE,"count":COUNT,"clients":CLIENTS,"batch":BATCH,"wait_ms":DELAY_MS,
         "workload":"mixed-owned-delayed","status":"incomplete",
         "binary":identity(binary),"client":identity(client),"placement":placement,
         "physical":{"server":[binary.stat().st_dev,binary.stat().st_ino],
                     "client":[client.stat().st_dev,client.stat().st_ino]},
         "server_exit":None,"client_exit":None,"forced_kill":False}
    server=None
    try:
        with (folder/"server.stdout.log").open("x") as out,(folder/"server.stderr.log").open("x") as err:
            server=launch(binary,out,err,placement)
            try:
                port=run.await_port(server,folder/"server.stdout.log")
                start=host.pid_start(Path("/proc")/str(server.pid))
                host.same_process(server,binary,start)
                need(sorted(os.sched_getaffinity(server.pid))==sorted(placement["server"]),"wrong exact server affinity")
                row["network_before"]=host.bound_network(server.pid)
                row["listener_ready_rss"]=run.peak_rss(server.pid)
                row["effective_listener"]=host.observe_listener(server,binary,start,port)
                row["warmup_tcp"]={"network_before":host.bound_network(server.pid),"before":run.tcp_snapshot()}
                row["readiness"]=unpaced(client,port,1,1,1,0,folder,"readiness",placement)
                row["warmup"]=unpaced(client,port,CLIENTS,WARM_PER_CLIENT,BATCH,WARM_STAGGER_MS,folder,"warmup",placement)
                row["warmup_tcp"]["after"]=run.tcp_snapshot()
                row["warmup_tcp"]["network_after"]=host.bound_network(server.pid)
                row["warm_rss"]=run.peak_rss(server.pid)
                clock,res,hz=host.process_clock(server,binary,start)
                command,env=phase_command(client,port,CLIENTS,COUNT//CLIENTS,BATCH,RATE,0,placement)
                row["tcp"]={"network_before":host.bound_network(server.pid),"before":run.tcp_snapshot()}
                before_threads,before_switches=host.thread_switch_snapshot(server,binary,start,sorted(placement["server"]))
                row["switches"]={"before":before_switches}
                row["cpu"]={"resolution_ns":res,"hz":hz,
                            "before":host.cpu_endpoint(server,binary,start,clock,res,hz)}
                with (folder/"measurement.json").open("x") as co,(folder/"measurement.stderr.log").open("x") as ce:
                    row["client_spawned_ns"]=time.monotonic_ns()
                    result=subprocess.run(command,stdout=co,stderr=ce,env=env,timeout=CLIENT_TIMEOUT)
                    row["client_finished_ns"]=time.monotonic_ns()
                    row["client_exit"]=result.returncode
                row["cpu"]["after"]=host.cpu_endpoint(server,binary,start,clock,res,hz)
                row["tcp"]["after"]=run.tcp_snapshot()
                after_threads,after_switches=host.thread_switch_snapshot(server,binary,start,sorted(placement["server"]))
                row["switches"]["after"]=after_switches
                row["switches"]["exact_stable_cohort"]=before_threads==after_threads
                row["peak_rss"]=run.peak_rss(server.pid)
                host.same_process(server,binary,start)
                row["tcp"]["network_after"]=host.bound_network(server.pid)
                row["network_after"]=host.bound_network(server.pid)
                need((folder/"measurement.stderr.log").stat().st_size==0,"unexpected client stderr")
                row["validated"]=valid_measurement(row,host.read_json(folder/"measurement.json"),placement)
            finally:clean_server(server,row)
        need(row["server_exit"]==0 and not row["forced_kill"] and (folder/"server.stderr.log").stat().st_size==0,
             "exact measured fixture shutdown refused")
        row["status"]="eligible" if row["validated"]["eligible"] else "load-refused"
    except (OSError,ValueError,KeyError,TypeError,RuntimeError,IndexError,subprocess.TimeoutExpired) as e:
        row["status"]="structural-refused";row["refusal"]=type(e).__name__
    finally:
        if server is not None and server.poll() is None:
            server.kill();row["server_exit"]=server.wait(timeout=10);row["forced_kill"]=True
            row["status"]="structural-refused";row["refusal"]="ForcedKill"
    need(identity(binary)==row["binary"] and identity(client)==row["client"],"measured exact image changed")
    row["raw_files"]={p.name:{"bytes":p.stat().st_size,"sha256":host.digest(p)}
                      for p in folder.iterdir() if p.is_file() and not p.is_symlink()}
    path=folder/"row.json";write(path,row)
    return {"name":name,"phase":phase,"rep":rep,"arm":arm,"status":row["status"],
            "row_sha256":host.digest(path),"flags":row.get("validated",{}).get("flags")}


def replay_sample(descriptor,folder,name,phase,rep,arm,binary,client,placement):
    path=folder/name/"row.json"
    need(descriptor["name"]==name and descriptor["phase"]==phase and descriptor["rep"]==rep
         and descriptor["arm"]==arm and descriptor["row_sha256"]==host.digest(path),"wrong scheduled raw receipt")
    row=host.read_json(path)
    need(row["schema"]=="fang-553-drop-phase-a-row-v1" and row["phase"]==phase and row["rep"]==rep and row["arm"]==arm
         and row["offered"]==RATE and row["count"]==COUNT and row["clients"]==CLIENTS and row["batch"]==BATCH
         and row["wait_ms"]==DELAY_MS and row["workload"]=="mixed-owned-delayed"
         and row["binary"]==identity(binary) and row["client"]==identity(client)
         and row["placement"]==placement and row["status"]==descriptor["status"]
         and row["physical"]=={"server":[binary.stat().st_dev,binary.stat().st_ino],
                               "client":[client.stat().st_dev,client.stat().st_ino]},"wrong actual row identity")
    files=list(path.parent.iterdir())
    need(all(p.is_file() and not p.is_symlink() for p in files)
         and row["raw_files"]=={p.name:{"bytes":p.stat().st_size,"sha256":host.digest(p)}
                              for p in files if p.name!="row.json"},"wrong exact raw file roster")
    if row["status"]=="structural-refused":
        need("refusal" in row,"silent structural refusal")
        return row
    need(row["status"] in ("eligible","load-refused") and row["server_exit"]==row["client_exit"]==0
         and row["forced_kill"] is False and set(row["raw_files"])=={
            "server.stdout.log","server.stderr.log","readiness.json","readiness.stderr.log",
            "warmup.json","warmup.stderr.log","measurement.json","measurement.stderr.log"}
         and all((path.parent/k).stat().st_size==0 for k in row["raw_files"] if k.endswith("stderr.log")),
         "incomplete positive measured output")
    need(row["readiness"]==phase_wire(host.read_json(path.parent/"readiness.json"),1,1,1,0)
         and row["warmup"]==phase_wire(host.read_json(path.parent/"warmup.json"),CLIENTS,WARM_PER_CLIENT,BATCH,0),
         "replayed actual readiness/warmup changed")
    result=valid_measurement(row,host.read_json(path.parent/"measurement.json"),placement)
    need(result==row["validated"] and descriptor["flags"]==result["flags"]
         and (row["status"]=="eligible")==result["eligible"],"wrong actual measured raw replay")
    return row

def proved_images(output,originals):
    old=prior.replay(output)
    images={k:identity(v) for k,v in originals.items()}
    need(images==prior.IMAGES and len({(v.stat().st_dev,v.stat().st_ino) for v in originals.values()})==3,
         "fresh exact same-owned/client bytes disagree with original static/client reference")
    client=host.read_json(output/"precision-client.json")
    need(client["schema"]==1 and client["method"]=="research-precision-200us"
         and client["precision_window_ns"]==200000 and client["source"]==precision_client.PINS
         and client["go_test_exit"]==0 and client["go_version"]=="go1.26.12"
         and client["due_order_and_accounting_unchanged"] is True
         and {"bytes":client["binary_bytes"],"sha256":client["binary_sha256"]}==images["client"]
         and host.digest(output/"precision-client-tests.log")==client["test_log_sha256"],
         "detached exact fixed original pacing client")
    records={}
    for key,revision,tree in (("base",prior.BASE,prior.BASE_TREE),("head",prior.HEAD,prior.HEAD_TREE)):
        strict=output/"strict"/("owned-"+key)
        record=host.read_json(output/f"owned-{key}-native.json")
        manifest=host.read_json(strict/"source.json")
        need(record["schema"]=="strict-preboxed-native-1"
             and record["revision"]==revision and record["tree"]==tree and record["role"]=="owned"
             and record["fixture_sha256"]==source.FIXTURE_PINS["owned"]["sha256"]
             and manifest["fixture"]=={"kind":"owned",**source.FIXTURE_PINS["owned"]}
             and manifest["overlay"]["fang_server.rt"]==source.FIXTURE_PINS["owned"]
             and host.digest(strict/"overlay.fang_server.rt")==record["fixture_sha256"]
             and record["native_sha256"]==record["verdict_sha256"]==images[key]["sha256"]
             and record["native_bytes"]==images[key]["bytes"]
             and record["no_fallback"] is True and record["byte_equal"] is True
             and record["declared_axiom_ledger"] is False and record["fixture_root_to_verdict_bound"] is True
             and record["full_fang_source_proof_bound"] is True and record["full_pinned_std_logic_compiler_bound"] is True
             and record["strict_graph_controls"]==list(graph.CONTROL_NAMES)
             and record["compiler_sha256"]==source.RATTLE_COMPILER_SHA256
             and host.digest(strict/"source.json")==record["manifest_sha256"]
             and host.digest(strict/"graph.json")==record["exact_graph_report_sha256"]
             and host.digest(strict/"projection.json")==record["projection_sha256"]
             and host.digest(strict/"image.json")==record["image_receipt_sha256"]
             and identity(strict/"verdict.elf")==identity(strict/"published.elf")==images[key]
             and not (strict/"verdict.elf").samefile(strict/"published.elf"),
             "strict exact actual linked same-owned Fang proof/publication mismatch")
        records[key]=record
    need(len({r["build_rule_sha256"] for r in records.values()})==1,"symmetric strict O3 proof build rules differ")
    return images,records,client,old


def qualifier_plan():
    for rep in range(1,QUAL_REPS+1):
        for arm in (QUAL_ARMS if rep==1 else tuple(reversed(QUAL_ARMS))):
            yield "qualification",rep,arm


def matched_plan():
    for rep in range(1,REPS+1):
        for index in SQUARE[(rep-1)%len(SQUARE)]:
            yield "matched",rep,ARMS[index]


def exact_plan(rows,plan):
    need([(r["phase"],r["rep"],r["arm"]) for r in rows]==list(plan),
         "wrong exact complete predeclared row roster")


def eligible(row):
    return row["status"]=="eligible" and row.get("validated",{}).get("eligible") is True


def qualification_clean(rows):
    exact_plan(rows,qualifier_plan())
    return all(eligible(r) for r in rows)


def interval(values):
    need(len(values)==REPS and all(math.isfinite(v) for v in values),"wrong paired Phase A repetitions")
    avg=statistics.mean(values)
    radius=T95_DF7*statistics.stdev(values)/math.sqrt(len(values))
    return {"n":len(values),"percent":100*math.expm1(avg),"low":100*math.expm1(avg-radius),
            "high":100*math.expm1(avg+radius)}


def analyze(rows):
    exact_plan(rows,matched_plan())
    if not all(eligible(r) for r in rows):
        return {"status":"whole-phase-a-refused-no-comparison",
                "rows":[{"rep":r["rep"],"arm":r["arm"],"status":r["status"],
                         "flags":r.get("validated",{}).get("flags")} for r in rows]}
    by={(r["rep"],r["arm"]):r["validated"]["metrics"] for r in rows}
    keys=set(rows[0]["validated"]["metrics"])
    need(all(set(v)==keys for v in by.values()),"wrong exact positive metric roster")
    absolute={arm:{k:statistics.median(by[rep,arm][k] for rep in range(1,REPS+1)) for k in sorted(keys)}
              for arm in ARMS}
    result={"status":"complete-qualified-phase-a-review-required",
            "absolute_arm_medians":absolute,"intervals":{},"not_capacity_or_merge_clearance":True}
    for key in sorted(keys):
        contrasts={"head_base":[],"base_copies":[],"head_copies":[]}
        for rep in range(1,REPS+1):
            a,b,c,d=(math.log(by[rep,arm][key]) for arm in ARMS)
            contrasts["head_base"].append((b+d-a-c)/2)
            contrasts["base_copies"].append(c-a)
            contrasts["head_copies"].append(d-b)
        result["intervals"][key]={name:interval(values) for name,values in contrasts.items()}
    return result


def budget_status(start_ns,now_ns,remaining_rows,job_start_ns):
    need(type(start_ns) is type(now_ns) is type(remaining_rows) is type(job_start_ns) is int
         and 0<job_start_ns<=start_ns<=now_ns and 0<=remaining_rows<=MAX_ROWS,"wrong Phase A budget inputs")
    elapsed=now_ns-start_ns;job_elapsed=now_ns-job_start_ns
    planned=remaining_rows*ROW_PLANNING_SECONDS*1_000_000_000
    reserve=FINAL_RESERVE_SECONDS*1_000_000_000
    cap=MEASUREMENT_BUDGET_SECONDS*1_000_000_000;job_cap=JOB_PLANNING_BUDGET_SECONDS*1_000_000_000
    return {"remaining_rows":remaining_rows,"elapsed_ns":elapsed,"job_elapsed_ns":job_elapsed,
            "remaining_row_planning_ns":planned,"final_reserve_ns":reserve,
            "measurement_budget_ns":cap,"job_planning_budget_ns":job_cap,
            "prospective_fit":elapsed+planned+reserve<=cap and job_elapsed+planned+reserve<=job_cap,
            "row_allowance_not_worst_case_timeout":True}


def same_scope_cleanup(prep,cleanup,network,current,absent,research,run_id,attempt):
    expected=network["process"]["network_namespace"];initial=network["process"]["init_network_namespace"]
    need(set(prep)=={"schema","research_commit","run_id","attempt","namespace_name","init_cgroup_ns",
                     "init_network_namespace","network_namespace","uid","gid","prepared"}
         and prep["schema"]=="fang-553-drop-phase-a-network-preparation-v1"
         and prep["research_commit"]==research and prep["run_id"]==run_id and prep["attempt"]==attempt
         and prep["namespace_name"]==host.NETNS_NAME and prep["prepared"] is True
         and type(prep["uid"]) is int and type(prep["gid"]) is int
         and prep["uid"]==network["process"]["runner_uid"] and prep["gid"]==network["process"]["runner_gid"]
         and prep["network_namespace"]==expected and prep["init_network_namespace"]==initial
         and cleanup=={"schema":"fang-553-drop-phase-a-network-cleanup-v1","research_commit":research,
                       "run_id":run_id,"attempt":attempt,"namespace_name":host.NETNS_NAME,
                       "network_namespace":expected,"removed":True,"measurement_step_exit":0}
         and cleanup["removed"] is True and type(cleanup["measurement_step_exit"]) is int
         and absent is True and current==initial and current!=expected,"detached exact namespace cleanup")


def verify_cleanup(output):
    report=host.read_json(output/"phase-a-report.json",32*1024*1024)
    prep=host.read_json(output/"network-preparation.json")
    cleanup=host.read_json(output/"network-cleanup.json")
    network=report["network"]
    current=os.readlink("/proc/self/ns/net")
    try:(Path("/run/netns")/host.NETNS_NAME).lstat()
    except FileNotFoundError:absent=True
    else:absent=False
    need(report["schema"]=="fang-553-exclusive-drop-phase-a-v1" and report["status"]=="complete-raw-replay-review-required"
         and report["research"]==os.environ["GITHUB_SHA"] and report["run_id"]==os.environ["GITHUB_RUN_ID"]
         and report["attempt"]=="1"==os.environ["GITHUB_RUN_ATTEMPT"]
         and network["network_preparation_sha256"]==host.digest(output/"network-preparation.json")
         and prep["init_cgroup_ns"]==report["host"]["init_cgroup_ns"],"detached completed isolated Phase A report")
    same_scope_cleanup(prep,cleanup,network,current,absent,report["research"],report["run_id"],report["attempt"])
    with (output/"phase-a-cleanup-verified.json").open("x",encoding="utf-8") as file:
        json.dump({"status":"complete-exact-isolation-cleanup-replay","network":network,
                   "outside_current_namespace":current,"named_namespace_absent":absent,
                   "report_sha256":host.digest(output/"phase-a-report.json"),
                   "preparation_sha256":host.digest(output/"network-preparation.json"),
                   "cleanup_sha256":host.digest(output/"network-cleanup.json"),
                   "not_capacity_or_merge_clearance":True},file,sort_keys=True,indent=2,allow_nan=False)
        file.write("\n")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin-dir",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--verify-cleanup",action="store_true")
    args=parser.parse_args()
    output=args.output.resolve();bin_dir=args.bin_dir.resolve()
    if args.verify_cleanup:
        verify_cleanup(output);return 0
    budget_start=time.monotonic_ns()
    started=os.environ["FANG_RESEARCH_JOB_START_NS"]
    need(started.isascii() and started.isdecimal(),"wrong exact early-hosted monotonic budget start")
    job_start=int(started)
    need(0<job_start<=budget_start,"wrong monotonic actual workflow start")
    head=git("rev-parse","HEAD")
    need(head==os.environ["GITHUB_SHA"] and os.environ["GITHUB_RUN_ATTEMPT"]=="1"
         and os.environ["GITHUB_RUN_ID"].isdigit() and os.environ["GITHUB_RUN_ID"]!=prior.RUN
         and os.environ["GITHUB_REF"]==REF and os.environ["GITHUB_ACTOR"]=="hvckfy"
         and os.environ["GITHUB_ACTOR_ID"]=="174900658"
         and os.environ["GITHUB_REPOSITORY"]=="hvckfy/Rattle-Fang"
         and os.environ["GITHUB_REPOSITORY_ID"]=="1503609059"
         and os.environ["RUNNER_ENVIRONMENT"]=="github-hosted"
         and os.environ["RATTLE_COMMIT"]==source.RATTLE
         and git("rev-list","--parents","-n1","HEAD").split()==[head,STATIC_PARENT]
         and git("rev-list","--parents","-n1",STATIC_PARENT).split()==[STATIC_PARENT,prior.HEAD]
         and git("rev-list","--parents","-n1",prior.HEAD).split()==[prior.HEAD,prior.BASE]
         and git("rev-parse",STATIC_PARENT+"^{tree}")==STATIC_TREE
         and git("rev-parse",prior.BASE+"^{tree}")==prior.BASE_TREE
         and git("rev-parse",prior.HEAD+"^{tree}")==prior.HEAD_TREE
         and git("diff","--name-only",prior.BASE,prior.HEAD).splitlines()==["src/pool/completion.rt"]
         and subprocess.check_output(["bazel","--version"],text=True,timeout=30).strip()=="bazel 9.3.1",
         "wrong exact owner/revision/proof toolchain")
    need(COUNT%CLIENTS==0 and COUNT//CLIENTS==768 and COUNT//CLIENTS<4096 and
         len(list(qualifier_plan()))+len(list(matched_plan()))==MAX_ROWS,"wrong fixed Phase A request/row roster")
    originals={"base":bin_dir/"owned-base","head":bin_dir/"owned-head","client":bin_dir/"client"}
    images,records,client,old=proved_images(output,originals)
    host_data=host.host_identity()
    network=host.network_observation(output,host_data["init_cgroup_ns"])
    queue_calibration=host.calibrate_queue()
    cpus=sorted(os.sched_getaffinity(0))
    need(host_data["cpu_affinity"]==cpus and len(cpus)==4 and host_data["effective_cpu_capacity"]==4.0,
         "wrong actual host four logical capacity")
    split=run.placements(cpus)["split"];placement={"server":split["server"],"client":split["client"]}
    need(not split["core_shared_by_sides"] and host.complete_whole_cores(host_data["topology"],placement),
         "wrong exact disjoint whole core 2+2 split")
    masks={}
    for role in ("server","client"):
        command,env=run.pinned(["/usr/bin/python3","-I","-B","-c","import json,os; print(json.dumps(sorted(os.sched_getaffinity(0))))"],ENV,placement[role])
        masks[role]=json.loads(subprocess.check_output(command,env=env,timeout=5))
        need(masks[role]==sorted(placement[role]),"wrong exact placement probe")
    report={"schema":"fang-553-exclusive-drop-phase-a-v1","status":"incomplete","research":head,"tree":git("rev-parse","HEAD^{tree}"),
            "parent":STATIC_PARENT,"parent_tree":STATIC_TREE,"base":prior.BASE,"base_tree":prior.BASE_TREE,
            "candidate":prior.HEAD,"candidate_tree":prior.HEAD_TREE,
            "run_id":os.environ["GITHUB_RUN_ID"],"attempt":"1","host":host_data,"network":network,
            "placement":placement,"actual_taskset_probe_masks":masks,"effective_listener_calibration":queue_calibration,
            "images":images,"proof_receipts":records,"common_client":client,"prior_static_gate":old,
            "design":{"phase":"A-only-delayed-4k","workers":WORKERS,"clients":CLIENTS,"batch":BATCH,"count":COUNT,
                      "offered":RATE,"wait_ms":DELAY_MS,"per_client":COUNT//CLIENTS,"warmup_count":CLIENTS*WARM_PER_CLIENT,
                      "warmup_stagger_ms":WARM_STAGGER_MS,"qualification_rows":4,"matched_rows":32,
                      "repetitions":REPS,"expected_stable_server_threads":host.EXPECTED_SERVER_THREADS,
                      "client_limit":CLIENT_LIMIT,"server_limit":SERVER_LIMIT,"class_late_limit":CLASS_LATE_LIMIT,
                      "class_blocked_limit":CLASS_BLOCKED_LIMIT,"min_proc_ticks":MIN_TICKS,
                      "measurement_budget_seconds":MEASUREMENT_BUDGET_SECONDS,"job_planning_budget_seconds":JOB_PLANNING_BUDGET_SECONDS,
                      "row_planning_seconds":ROW_PLANNING_SECONDS,"final_reserve_seconds":FINAL_RESERVE_SECONDS,
                      "not_capacity_or_merge_gate":True},
            "qualification":[],"matched":[]}
    receipt=output/"phase-a-report.json"
    def publish():write(receipt,report)
    publish()
    copies=bin_dir/"sample-copies";copies.mkdir()
    rowsdir=output/"phase-a-rows";rowsdir.mkdir()
    remaining=MAX_ROWS
    def guard_budget():
        value=budget_status(budget_start,time.monotonic_ns(),remaining,job_start)
        if not value["prospective_fit"]:
            report["status"]="time-budget-refused-no-comparison"
            report.pop("comparison",None);report["budget_refusal"]=value;publish()
            raise ValueError("fixed entire Phase A budget refused, no comparison")
        return value
    report["initial_budget"]=guard_budget();publish()
    def collect(plan,dest):
        nonlocal remaining
        rows=[]
        for phase,rep,arm in plan:
            guard_budget();need(remaining>0,"fixed remaining Phase A row underflow")
            name=f"{phase}-{rep}-{arm}";system=arm.split("-")[0];target=copies/name
            shutil.copy2(originals[system],target)
            need(identity(target)==images[system] and not target.samefile(originals[system]),"wrong fresh physical image")
            item=sample(name,phase,rep,arm,target,originals["client"],rowsdir/name,placement)
            report[dest].append(item);publish()
            row=replay_sample(item,rowsdir,name,phase,rep,arm,target,originals["client"],placement)
            rows.append(row);remaining-=1
            need(identity(target)==images[system] and all(identity(p)==images[k] for k,p in originals.items()),
                 "immutable Phase A image drift")
            print(name,item["status"],flush=True)
        return rows
    qualification=collect(qualifier_plan(),"qualification")
    report["qualification_clean"]=qualification_clean(qualification);publish()
    if report["qualification_clean"]:
        matched=collect(matched_plan(),"matched");need(remaining==0,"missing exact matched rows")
        guard_budget();report["comparison"]=analyze(matched)
    else:
        need(remaining==len(list(matched_plan())),"wrong fixed baseline-only reservation")
        remaining=0
        report["comparison"]={"status":"baseline-qualification-refused-no-candidate"}
    report["final_budget"]=guard_budget()
    need(len({(p.stat().st_dev,p.stat().st_ino) for p in copies.iterdir()})==
         len(report["qualification"])+len(report["matched"]) and host_data==host.host_identity()
         and network==host.network_observation(output,host_data["init_cgroup_ns"])
         and all(identity(p)==images[k] for k,p in originals.items()),
         "wrong physical copy or final hosted isolation/image identity")
    report["status"]="complete-raw-replay-review-required";publish()
    (output/"summary.md").write_text("# Exclusive last-owner same-owned delayed 4k Phase A\n\n"
         +report["comparison"]["status"]+"\n\nNo zero/delayed-low, capacity, default H1 or merge claim.\n",encoding="utf-8")
    return 0


if __name__=="__main__":
    sys.exit(main())
