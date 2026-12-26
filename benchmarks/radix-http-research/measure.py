#!/usr/bin/env python3
"""Prospective shared-corpus actual HTTP route scaling, not saturation or merge gate."""
import argparse
import hashlib
import http.client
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
import host_guard as host
import strict_build_inputs as source
import strict_graph as graph
import check_native
import axum_receipt
import client_receipt

BASE="1d9f740dca1430ea5ce5086a0c7fe2598274ce6e"
BASE_TREE="a5d1b89ca3440a4740a3581afc2e43d5f0dfd74d"
INDEXED="974daeb1ef7d3ab68ea3c85b6af1b844d3971cbe"
INDEXED_TREE="d72dd47f7e6f7bf4cd2ccfb1d63e90fc1bc79121"
PRIOR_INTERNAL_RUN="51976579292"
ORIGINAL_V1_2_RUN="51987371863"
ORIGINAL_V1_2_IMAGES={
    "base":{"bytes":561744,"sha256":"0c4c0cb33fce842874348caa2a1f135248771a2cbd38cb8bcae46cfdbe16a383"},
    "indexed":{"bytes":579096,"sha256":"0d31d2d23a68a74c4ad0339e915b95fcb3bee2551fd9f0e9223e0285d42b51fc"},
    "axum":{"bytes":1860952,"sha256":"f9cac718612739e32b1fb355fe7bde26acb8c98f5295cb6139994e2f54d775f6"},
    "client":{"bytes":5965191,"sha256":"c1df290c003a49fafe2894aec9405fbb8ee29e84f910c60456adca80f3decdab"},
}
REF="refs/heads/bench/189-radix-shared-http-v1.3"
SYSTEMS=("base","indexed","axum")
QUAL_ARMS=("base-1","indexed-1","axum-1","base-2","indexed-2","axum-2")
CASES=("literal","param","wild","404","405")
CORE_CASES=CASES[:3]
COUNTS=(2,50,200,1000)
CELLS=tuple((case,n) for case in CASES for n in COUNTS)
CAL_RATES=(2000,3000,4000)
CAL_COUNTS=(2,1000)
CAL_REPS=2
REPS=3
SECONDS=16
CLIENTS=16
BATCH=64
WARM_PER_CLIENT=64
WARM_STAGGER_MS=500
SERVER_LIMIT=0.70
CLIENT_LIMIT=0.70
LATE_LIMIT=0.25
BLOCKED_LIMIT=0.25
CLIENT_TIMEOUT=45
CLIENT_PER_WORKER_LIMIT=4096  # Exact unchanged client.go CLI cap.
MAX_PACED_ROWS=360
MEASUREMENT_BUDGET_SECONDS=150*60
JOB_PLANNING_BUDGET_SECONDS=170*60
ROW_PLANNING_SECONDS=SECONDS+5
FINAL_RESERVE_SECONDS=5*60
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


def status_body(case):
    return {"literal":("GET","/api/focus/fixed?q=x",200,"0001",None),
            "param":("GET","/api/focus/raw?q=x",200,"0002",None),
            "wild":("GET","/api/focus/raw/a?q=x",200,"0002",None),
            "404":("GET","/api/absent?q=x",404,b"Not Found\n".hex(),None),
            "405":("DELETE","/api/focus/raw?q=x",405,b"Method Not Allowed\n".hex(),"POST")}[case]


def wire_specs(cell):
    case,n=cell
    need(cell in CELLS,"wrong exact shared route table")
    method="POST" if case=="405" else "GET"
    target=status_body(case)
    # Exact same order and registered IDs; preflight exercises all route
    # entries on fresh processes, including overlap precedence at focus.
    seq=[(method,"/api/focus/fixed?q=x",200,"0001",None),
         (method,"/api/focus/raw/a?q=x" if case=="wild" else "/api/focus/raw?q=x",200,"0002",None)]
    seq += [(method,f"/api/item/{i}?q=x",200,i.to_bytes(2,"big").hex(),None) for i in range(3,n+1)]
    need(len(seq)==n,"wrong exact registered method-route count")
    return seq+[target]


def semantic_specs(system):
    need(system in SYSTEMS,"wrong semantic control system")
    examples=[("GET","/api/focus/raw?q=x",200,"0001",None),
              ("POST","/api/focus/fixed?q=x",200,"0002",None)]
    # GET param + POST literal divergence and implicit HEAD, stock default
    # fallback semantics: deliberately not included in common timed corpus.
    if system=="axum":
        examples += [("GET","/api/focus/fixed?q=x",405,"","POST"),
                     ("HEAD","/api/focus/raw?q=x",200,"",None)]
    else:
        examples += [("GET","/api/focus/fixed?q=x",200,"0001",None),
                     ("HEAD","/api/focus/raw?q=x",405,"","GET")]
    return examples


def wire_observation(conn,spec,close):
    method,path,status,body,allow=spec
    conn.request(method,path,headers={"Connection":"close" if close else "keep-alive"})
    response=conn.getresponse()
    headers=response.getheaders()
    def values(name):return [v for k,v in headers if k.lower()==name]
    actual={"method":method,"path":path,"status":response.status,"version":response.version,
            "body_hex":response.read(64).hex(),"content_type":values("content-type"),
            "content_length":values("content-length"),"allow":values("allow"),
            "connection_close":response.will_close}
    # All bodies in the exact synthetic corpus are <64 bytes. A full-size
    # bounded read is itself a refusal; never consume an arbitrary body.
    need(len(actual["body_hex"])<128,"oversized synthetic wire response")
    return actual


def expected_wire(actual,spec,close,semantic=False,system=None):
    method,path,status,body,allow=spec
    if semantic and system not in SYSTEMS:
        return False
    # Fang omits Content-Length on HEAD. Stock Axum computes it from
    # the 2-byte successful GET body before stripping it for HEAD.
    length=(["2"] if system=="axum" else []) if semantic and method=="HEAD" else [str(len(bytes.fromhex(body)))]
    return (actual["method"]==method and actual["path"]==path and actual["status"]==status
            and actual["version"]==11 and actual["body_hex"]==body
            and actual["content_type"]==[] and actual["allow"]==([allow] if allow is not None else [])
            and actual["connection_close"]==close and actual["content_length"]==length)


def launch(binary,case,n,stdout,stderr,placement):
    command,env=run.pinned([binary,f"--case={case}",f"--count={n}"],ENV,placement["server"])
    return subprocess.Popen(command,stdin=subprocess.PIPE,stdout=stdout,stderr=stderr,env=env)


def clean_server(server,row):
    server.stdin.close()
    try:
        row["server_exit"]=server.wait(timeout=10)
    except subprocess.TimeoutExpired:
        server.kill()
        row["server_exit"]=server.wait(timeout=10)
        row["forced_kill"]=True


def preflight(system,cell,binary,folder,placement,semantic=False):
    case,n=("semantics",2) if semantic else cell
    folder.mkdir()
    specs=semantic_specs(system) if semantic else wire_specs(cell)
    row={"system":system,"case":case,"count":n,"semantic_only":semantic,
         "status":"incomplete","expected_roster":specs,"observations":[],
         "binary":identity(binary),"server_exit":None,"forced_kill":False}
    server=None;conn=None
    try:
        with (folder/"server.stdout.log").open("x") as out,(folder/"server.stderr.log").open("x") as err:
            server=launch(binary,case,n,out,err,placement)
            try:
                port=run.await_port(server,folder/"server.stdout.log")
                start=host.pid_start(Path("/proc")/str(server.pid))
                host.same_process(server,binary,start)
                need(sorted(os.sched_getaffinity(server.pid))==sorted(placement["server"]),
                     "actual preflight server affinity changed")
                row["network_before"]=host.bound_network(server.pid)
                row["effective_listener"]=host.observe_listener(server,binary,start,port)
                for i,spec in enumerate(specs):
                    # At most 64 requests per connection, below the common
                    # Fang keepalive cap. Semantic controls each close.
                    if conn is None:
                        conn=http.client.HTTPConnection("127.0.0.1",port,timeout=8)
                    close=semantic or (i+1)%BATCH==0 or i+1==len(specs)
                    actual=wire_observation(conn,spec,close)
                    row["observations"].append(actual)
                    need(expected_wire(actual,spec,close,semantic,system),"exact HTTP status/body/header/reuse mismatch")
                    if close:
                        conn.close();conn=None
                host.same_process(server,binary,start)
                row["network_after"]=host.bound_network(server.pid)
                need(row["network_before"]==row["network_after"],"preflight network identity changed")
            finally:
                if conn is not None:conn.close()
                clean_server(server,row)
        need(row["server_exit"]==0 and not row["forced_kill"]
             and (folder/"server.stderr.log").stat().st_size==0
             and len(row["observations"])==len(specs),"preflight incomplete or abnormal fixture exit")
        row["status"]="exact-wire-pass"
    except (OSError,ValueError,TypeError,KeyError,RuntimeError,IndexError,http.client.HTTPException,subprocess.TimeoutExpired) as e:
        row["status"]="wire-refused";row["refusal"]=type(e).__name__
    finally:
        if server is not None and server.poll() is None:
            server.kill();row["server_exit"]=server.wait(timeout=10);row["forced_kill"]=True;row["status"]="wire-refused"
    need(identity(binary)==row["binary"],"preflight executable changed")
    path=folder/"wire.json";write(path,row)
    return {"system":system,"case":case,"count":n,"status":row["status"],
            "receipt":str(folder.name+"/wire.json"),"sha256":host.digest(path)}


def replay_wire(folder,descriptor,system,cell,image,semantic=False):
    case,n=("semantics",2) if semantic else cell
    path=folder/descriptor["receipt"]
    need(path.parent.parent==folder and path.name=="wire.json" and not path.is_symlink()
         and descriptor["sha256"]==host.digest(path),"detached preflight receipt")
    row=host.read_json(path)
    specs=semantic_specs(system) if semantic else wire_specs(cell)
    need(row["system"]==system and row["case"]==case and row["count"]==n
         and row["semantic_only"] is semantic and row["binary"]==image
         and row["expected_roster"]==[list(x) for x in specs]
         and row["status"]==descriptor["status"],"wrong actual preflight identity")
    if row["status"]!="exact-wire-pass":
        need(row["status"]=="wire-refused" and "refusal" in row,"wrong preflight refusal receipt")
        return row
    expected=host.process_witness()
    host.verify_listener_receipt(row["effective_listener"])
    need(row["network_before"]==row["network_after"]=={"parent":expected,"server":expected}
         and row["server_exit"]==0 and row["forced_kill"] is False
         and len(row["observations"])==len(specs),"incomplete isolated exact wire receipt")
    for i,(actual,spec) in enumerate(zip(row["observations"],specs)):
        close=semantic or (i+1)%BATCH==0 or i+1==len(specs)
        need(expected_wire(actual,spec,close,semantic,system),"replayed exact preflight wire differs")
    return row


def request_count(rate):
    need(type(rate) is int and rate in (1500,2000,3000,4000),"wrong preregistered or derived rate")
    count=math.ceil(rate*SECONDS/CLIENTS)*CLIENTS
    need(count%CLIENTS==0 and 0<count//CLIENTS<=CLIENT_PER_WORKER_LIMIT,
         "fixed duration exceeds exact unchanged client per-worker cap")
    return count


def planned_row_count(cases):
    need(type(cases) is list and len(cases)==len(set(cases))
         and cases==[case for case in CASES if case in cases],
         "wrong exact complete-case planning roster")
    # Two baseline copies for every rate/end count; six qualification
    # arms and three matched rotations with three systems, all counts.
    total=len(cases)*(CAL_REPS*len(CAL_RATES)*len(CAL_COUNTS)
                     +len(QUAL_ARMS)*len(COUNTS)+REPS*len(SYSTEMS)*len(COUNTS))
    need(0<=total<=MAX_PACED_ROWS,"wrong fixed whole-study planning row cap")
    return total


def budget_status(start_ns,now_ns,remaining_rows,job_start_ns):
    need(type(start_ns) is type(now_ns) is type(remaining_rows) is type(job_start_ns) is int
         and 0<job_start_ns<=start_ns<=now_ns and 0<=remaining_rows<=MAX_PACED_ROWS,
         "wrong finite measurement budget inputs")
    elapsed=now_ns-start_ns
    planned=remaining_rows*ROW_PLANNING_SECONDS*1_000_000_000
    reserve=FINAL_RESERVE_SECONDS*1_000_000_000
    cap=MEASUREMENT_BUDGET_SECONDS*1_000_000_000
    job_cap=JOB_PLANNING_BUDGET_SECONDS*1_000_000_000
    job_elapsed=now_ns-job_start_ns
    return {"remaining_rows":remaining_rows,"elapsed_ns":elapsed,"job_elapsed_ns":job_elapsed,
            "remaining_row_planning_ns":planned,"final_reserve_ns":reserve,
            "measurement_budget_ns":cap,"job_planning_budget_ns":job_cap,
            "prospective_fit":elapsed+planned+reserve<=cap and job_elapsed+planned+reserve<=job_cap,
            "row_allowance_not_worst_case_timeout":True}


def tails(values):
    need(type(values) is list and values and all(type(v) is int and v>0 for v in values),"wrong raw latency roster")
    ordered=sorted(values)
    return {f"p{q}_ms":ordered[math.ceil(q*len(ordered)/100)-1]/1e6 for q in (50,95,99,99.9)}


def require_paced_elapsed(elapsed,clients,count,rate,outer_client_wall_ns=None):
    need(type(elapsed) is type(clients) is type(count) is type(rate) is int
         and elapsed>0 and clients>0 and count>0 and rate>0,
         "wrong exact paced elapsed inputs")
    final_due_ns=((clients*count-1)*1_000_000_000)//rate
    need(elapsed>=final_due_ns,"paced elapsed precedes the last preregistered due time")
    if outer_client_wall_ns is not None:
        need(type(outer_client_wall_ns) is int and 0<elapsed<=outer_client_wall_ns,
             "paced elapsed exceeds the actual outer client process window")
    return final_due_ns


def require_timed_connections(connections,measured_connects,clients,batch):
    need(type(connections) is type(measured_connects) is type(clients) is type(batch) is int
         and connections>=clients>0 and batch>0 and measured_connects>=0
         and measured_connects==connections-(clients if batch>1 else 0),
         "wrong exact measured non-preopened connection timing roster")


def phase_wire(raw,clients,count,batch,rate):
    common={"elapsed_ns","connections","latency_ns","errors"}
    paced={"blocked_ns","late_ns","dial_ns","cpu_ns","heartbeat_ns","heartbeat_expirations"}
    need(set(raw)==common|(paced if rate else set()) and raw["errors"]==[]
         and type(raw["elapsed_ns"]) is int and raw["elapsed_ns"]>0
         and len(raw["latency_ns"])==clients*count
         and type(raw["connections"]) is int and raw["connections"]==(run.rated_connections(clients,count,batch) if rate else clients*math.ceil(count/batch)),
         "wrong exact raw client wire/count roster")
    yield_tails=tails(raw["latency_ns"])
    if rate:
        require_paced_elapsed(raw["elapsed_ns"],clients,count,rate)
        parts=[raw[x] for x in ("blocked_ns","late_ns","dial_ns")]
        need(all(type(v) is list and len(v)==clients*count and all(type(x) is int and x>=0 for x in v) for v in parts)
             and all(sum(x)<l for l,*x in zip(raw["latency_ns"],*parts))
             and type(raw["cpu_ns"]) is int and raw["cpu_ns"]>0,"invalid paced timing components")
        load=run.rate_metrics(raw,rate,2)
        # In the paced profile, one initial already-opened connection per
        # worker is outside per-request dial timing for batch > 1.
        require_timed_connections(raw["connections"],load["connects"],clients,batch)
        return {"tails":yield_tails,"load":load,"client_cpu_us_per_request":raw["cpu_ns"]/1000/(clients*count)}
    return {"tails":yield_tails}


def phase_command(client,port,case,clients,count,batch,rate,stagger,placement):
    command=[client,"-port",str(port),"-workload","radix-"+case,"-clients",str(clients),
             "-requests",str(count),"-batch",str(batch),"-rate",str(rate),"-stagger",str(stagger)+"ms"]
    return run.pinned(command,ENV,placement["client"])


def unpaced(client,port,case,clients,count,batch,stagger,folder,name,placement):
    command,env=phase_command(client,port,case,clients,count,batch,0,stagger,placement)
    with (folder/(name+".json")).open("x") as out,(folder/(name+".stderr.log")).open("x") as err:
        result=subprocess.run(command,stdout=out,stderr=err,env=env,timeout=CLIENT_TIMEOUT)
    need(result.returncode==0 and (folder/(name+".stderr.log")).stat().st_size==0,
         "readiness or paced-spread warmup wire refused")
    return phase_wire(host.read_json(folder/(name+".json")),clients,count,batch,0)


def server_has_headroom(cpu):
    # The upper CPU bound and inner wall window jointly give a conservative
    # share; a bracket straddling the headroom threshold is not eligible.
    return cpu["server_cpu_share_upper"]<SERVER_LIMIT


def valid_measurement(row,raw,cell):
    rate=row["offered"]
    count=request_count(rate)
    need(row["clients"]==CLIENTS and row["count"]==count and row["case"]==cell[0] and row["routes"]==cell[1]
         and row["client_exit"]==0,"wrong exact measured route/client identity")
    data=phase_wire(raw,CLIENTS,count//CLIENTS,BATCH,rate)
    cpu=host.cpu_delta(row["cpu"]["before"],row["cpu"]["after"],row["cpu"]["hz"],
                       row["cpu"]["resolution_ns"],count,2)
    need(type(row["client_spawned_ns"]) is type(row["client_finished_ns"]) is int
         and row["client_spawned_ns"]>=row["cpu"]["before"]["wall_after_ns"] and
         row["client_finished_ns"]<=row["cpu"]["after"]["wall_before_ns"],"detached actual client/CPU window")
    require_paced_elapsed(raw["elapsed_ns"],CLIENTS,count//CLIENTS,rate,
                          row["client_finished_ns"]-row["client_spawned_ns"])
    expected=host.process_witness()
    host.verify_listener_receipt(row["effective_listener"])
    pair={"parent":expected,"server":expected}
    need(row["network_before"]==row["network_after"]==pair and
         row["warmup_tcp"]["network_before"]==row["warmup_tcp"]["network_after"]==pair
         and row["tcp"]["network_before"]==row["tcp"]["network_after"]==pair,
         "detached actual isolated TCP measurement scope")
    delta=host.tcp_delta(row["tcp"]["before"],row["tcp"]["after"])
    warm_delta=host.tcp_delta(row["warmup_tcp"]["before"],row["warmup_tcp"]["after"])
    load=data["load"];flags=list(load["client_limits"])
    if not load["rate_met"]:flags.append("offered-rate-missed")
    if load["client_cpu_share"]>=CLIENT_LIMIT:flags.append("client-no-headroom")
    if not server_has_headroom(cpu):flags.append("server-no-headroom")
    if load["slowest_percent_share"]["late"]>=LATE_LIMIT:flags.append("late-tail")
    if load["slowest_percent_share"]["blocked"]>=BLOCKED_LIMIT:flags.append("blocked-tail")
    if any(delta.values()):flags.append("measured-tcp-noise")
    if any(warm_delta.values()):flags.append("warmup-tcp-noise")
    rss=row["peak_rss"];ready=row["listener_ready_rss"];warm=row["warm_rss"]
    need(rss["status"]==ready["status"]==warm["status"]=="measured"
         and type(rss["value"]) is type(ready["value"]) is type(warm["value"]) is int
         and rss["value"]>=warm["value"]>=ready["value"]>0,"missing exact process RSS/HWM")
    return {"cpu":cpu,"load":load,"tcp_delta":delta,"warmup_tcp_delta":warm_delta,
            "tcp_network_namespace":expected["network_namespace"],"flags":flags,
            "eligible":not flags,"metrics":{"rps":count*1e9/raw["elapsed_ns"],
                "server_cpu_us_per_request":cpu["server_cpu_us_per_request"],
                "client_cpu_us_per_request":data["client_cpu_us_per_request"],
                "peak_rss_mib":rss["value"]/(1<<20),"listener_ready_peak_rss_mib":ready["value"]/(1<<20),
                "warmed_peak_rss_mib":warm["value"]/(1<<20),
                **data["tails"]}}


def sample(name,phase,rep,cell,arm,rate,binary,client,folder,placement):
    case,n=cell
    folder.mkdir()
    count=request_count(rate)
    row={"schema":"radix-http-row-v1","phase":phase,"rep":rep,"case":case,"routes":n,"arm":arm,
         "offered":rate,"count":count,"clients":CLIENTS,"batch":BATCH,"status":"incomplete",
         "binary":identity(binary),"client":identity(client),"placement":placement,
         "physical":{"server":[binary.stat().st_dev,binary.stat().st_ino],
                     "client":[client.stat().st_dev,client.stat().st_ino]},
         "server_exit":None,"client_exit":None,"forced_kill":False}
    server=None
    try:
        with (folder/"server.stdout.log").open("x") as out,(folder/"server.stderr.log").open("x") as err:
            server=launch(binary,case,n,out,err,placement)
            try:
                port=run.await_port(server,folder/"server.stdout.log")
                start=host.pid_start(Path("/proc")/str(server.pid))
                host.same_process(server,binary,start)
                need(sorted(os.sched_getaffinity(server.pid))==sorted(placement["server"]),
                     "actual measured server placement mismatch")
                row["network_before"]=host.bound_network(server.pid)
                row["listener_ready_rss"]=run.peak_rss(server.pid)
                row["effective_listener"]=host.observe_listener(server,binary,start,port)
                row["warmup_tcp"]={"network_before":host.bound_network(server.pid),"before":run.tcp_snapshot()}
                row["readiness"]=unpaced(client,port,case,1,1,1,0,folder,"readiness",placement)
                row["warmup"]=unpaced(client,port,case,CLIENTS,WARM_PER_CLIENT,BATCH,WARM_STAGGER_MS,folder,"warmup",placement)
                row["warmup_tcp"]["after"]=run.tcp_snapshot()
                row["warmup_tcp"]["network_after"]=host.bound_network(server.pid)
                row["warm_rss"]=run.peak_rss(server.pid)
                clock,res,hz=host.process_clock(server,binary,start)
                command,env=phase_command(client,port,case,CLIENTS,count//CLIENTS,BATCH,rate,0,placement)
                row["tcp"]={"network_before":host.bound_network(server.pid),"before":run.tcp_snapshot()}
                row["cpu"]={"resolution_ns":res,"hz":hz,
                            "before":host.cpu_endpoint(server,binary,start,clock,res,hz)}
                with (folder/"measurement.json").open("x") as co,(folder/"measurement.stderr.log").open("x") as ce:
                    row["client_spawned_ns"]=time.monotonic_ns()
                    result=subprocess.run(command,stdout=co,stderr=ce,env=env,timeout=CLIENT_TIMEOUT)
                    row["client_finished_ns"]=time.monotonic_ns()
                    row["client_exit"]=result.returncode
                row["cpu"]["after"]=host.cpu_endpoint(server,binary,start,clock,res,hz)
                row["tcp"]["after"]=run.tcp_snapshot()
                row["peak_rss"]=run.peak_rss(server.pid)
                host.same_process(server,binary,start)
                row["tcp"]["network_after"]=host.bound_network(server.pid)
                row["network_after"]=host.bound_network(server.pid)
                need((folder/"measurement.stderr.log").stat().st_size==0,"unexpected client stderr")
                row["validated"]=valid_measurement(row,host.read_json(folder/"measurement.json"),cell)
            finally:clean_server(server,row)
        need(row["server_exit"]==0 and not row["forced_kill"] and (folder/"server.stderr.log").stat().st_size==0,
             "measured fixture shutdown refused")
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
    return {"name":name,"phase":phase,"rep":rep,"case":case,"routes":n,"arm":arm,"rate":rate,
            "status":row["status"],"row_sha256":host.digest(path),"flags":row.get("validated",{}).get("flags")}


def replay_sample(descriptor,folder,name,phase,rep,cell,arm,rate,physical_server,client,placement):
    case,n=cell
    path=folder/name/"row.json"
    need(descriptor["name"]==name and descriptor["phase"]==phase and descriptor["rep"]==rep
         and descriptor["case"]==case and descriptor["routes"]==n and descriptor["arm"]==arm
         and descriptor["rate"]==rate and descriptor["row_sha256"]==host.digest(path),
         "wrong scheduled raw sample receipt")
    row=host.read_json(path)
    need(row["schema"]=="radix-http-row-v1" and row["case"]==case and row["routes"]==n
         and row["phase"]==phase and row["rep"]==rep and row["arm"]==arm and row["offered"]==rate
         and row["count"]==request_count(rate) and row["clients"]==CLIENTS and row["batch"]==BATCH
         and row["binary"]==identity(physical_server) and row["client"]==identity(client)
         and row["placement"]==placement and row["status"]==descriptor["status"]
         and row["physical"]=={"server":[physical_server.stat().st_dev,physical_server.stat().st_ino],
                              "client":[client.stat().st_dev,client.stat().st_ino]},
         "detached physical raw measured image/shape")
    files=list(path.parent.iterdir())
    need(all(p.is_file() and not p.is_symlink() for p in files)
         and row["raw_files"]=={p.name:{"bytes":p.stat().st_size,"sha256":host.digest(p)}
                              for p in files if p.name!="row.json"},
         "wrong exact raw file roster")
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
    result=valid_measurement(row,host.read_json(path.parent/"measurement.json"),cell)
    need(result==row["validated"] and descriptor["flags"]==result["flags"]
         and (row["status"]=="eligible")==result["eligible"],"wrong actual measured raw replay")
    return row


def require_original_image_bytes(images):
    need(type(images) is dict and set(images)==set(ORIGINAL_V1_2_IMAGES)
         and all(type(value) is dict and type(value.get("bytes")) is int
                 and value==ORIGINAL_V1_2_IMAGES[key] for key,value in images.items()),
         "fresh actual images differ from the original V1.2 exact executable bytes")


def proved_images(output,originals,scratch):
    images={k:identity(v) for k,v in originals.items()}
    require_original_image_bytes(images)
    need(len({(p.stat().st_dev,p.stat().st_ino) for p in originals.values()})==4
         and len({images[k]["sha256"] for k in SYSTEMS})==3,"wrong distinct image roster")
    actual_client=client_receipt.receipt(originals["client"],output/"client-tests.log")
    need(host.read_json(output/"precision-client.json")==actual_client and actual_client["binary"]==images["client"],
         "detached exact fixed pacing client")
    records={}
    for key,revision,tree in (("base",BASE,BASE_TREE),("indexed",INDEXED,INDEXED_TREE)):
        strict=output/"strict"/key
        record=host.read_json(output/f"{key}-native.json")
        manifest=host.read_json(strict/"source.json")
        need(check_native.exact_arm(revision,tree,"radix-http")
             and record["schema"]=="strict-preboxed-native-1"
             and record["revision"]==revision and record["tree"]==tree and record["role"]=="radix-http"
             and record["fixture_sha256"]==source.FIXTURE_PINS["radix-http"]["sha256"]
             and manifest["fixture"]=={"kind":"radix-http",**source.FIXTURE_PINS["radix-http"]}
             and manifest["overlay"]["fang_server.rt"]==source.FIXTURE_PINS["radix-http"]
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
             "strict exact actual linked Fang proof/fixture/publication mismatch")
        records[key]=record
    need(len({r["build_rule_sha256"] for r in records.values()})==1,"symmetric strict O3 proof build rules differ")
    axum=axum_receipt.verify(output,originals["axum"],scratch)
    need(axum["actual_elf"]==images["axum"],"detached actual stock Axum fixture native bytes")
    return images,records,actual_client,axum


def calibration_plan(cases):
    cells=[(case,n) for case in cases for n in CAL_COUNTS]
    for rep in range(1,CAL_REPS+1):
        order=cells if rep==1 else list(reversed(cells))
        for cell in order:
            # Preregistered rate rotations per stable cell, mirroring cell
            # order across baseline copies. Every lower/higher rung has the
            # identical complete roster and is spread across runner time.
            shift=(cells.index(cell)+rep-1)%len(CAL_RATES)
            rates=CAL_RATES[shift:]+CAL_RATES[:shift]
            for rate in rates:
                yield "calibration",rep,cell,"base",rate


def select_rate(rows,cases):
    expected=list(calibration_plan(cases))
    need([(r["phase"],r["rep"],(r["case"],r["routes"]),r["arm"],r["offered"]) for r in rows]==expected,
         "wrong complete baseline-only calibration roster")
    by={rate:all(r["status"]=="eligible" for r in rows if r["offered"]==rate) for rate in CAL_RATES}
    highest=0
    for rate in CAL_RATES:
        if not by[rate]:break
        highest=rate
    # Fixed conservative 75% rule, rounded down to500. Never adapt
    # based on candidate or Axum measurements, and no retry.
    selected=(highest*3//4//500)*500
    return {"by_rate":by,"highest_clean_prefix":highest,"selected_common_rate":selected or None}


def qualifier_plan(cases,rate):
    for i,cell in enumerate((case,n) for case in cases for n in COUNTS):
        order=QUAL_ARMS[i%6:]+QUAL_ARMS[:i%6]
        for arm in order:
            yield "qualification",1,cell,arm,rate


def qualified_cases(rows,cases,rate):
    expected=list(qualifier_plan(cases,rate))
    need([(r["phase"],r["rep"],(r["case"],r["routes"]),r["arm"],r["offered"]) for r in rows]==expected,
         "wrong complete all-system two-copy fresh qualification roster")
    return {case:all(r["status"]=="eligible" for r in rows if r["case"]==case) for case in cases}


def matched_plan(cases,rate):
    cells=[(case,n) for case in cases for n in COUNTS]
    for rep in range(1,REPS+1):
        seq=cells if rep%2 else list(reversed(cells))
        for cell in seq:
            # Rotate every complete triplet; each system occupies each
            # position over three repetitions on that identical cell.
            cell_rotation=(rep-1 + cells.index(cell))%3
            arm_order=SYSTEMS[cell_rotation:]+SYSTEMS[:cell_rotation]
            for arm in arm_order:
                yield "matched",rep,cell,arm,rate


def analyze(rows,cases,rate):
    expected=list(matched_plan(cases,rate))
    need([(r["phase"],r["rep"],(r["case"],r["routes"]),r["arm"],r["offered"]) for r in rows]==expected,
         "wrong complete matched measurement roster")
    result={}
    for case in cases:
        block=[r for r in rows if r["case"]==case]
        if not all(r["status"]=="eligible" for r in block):
            result[case]={"status":"whole-four-count-matched-block-refused",
                          "rows":[{"rep":r["rep"],"routes":r["routes"],"arm":r["arm"],"status":r["status"],
                                   "flags":r.get("validated",{}).get("flags")} for r in block]}
            continue
        by={(r["rep"],r["routes"],r["arm"]):r["validated"]["metrics"] for r in block}
        counts={}
        for n in COUNTS:
            by_system={}
            for arm in SYSTEMS:
                pairs=[]
                for rep in range(1,REPS+1):
                    value=by[rep,n,arm];own2=by[rep,2,arm]
                    ratio=value["server_cpu_us_per_request"]/own2["server_cpu_us_per_request"]
                    pairs.append({"rep":rep,"absolute":value,
                                  "own_2_route_cpu_us_per_request":own2["server_cpu_us_per_request"],
                                  "cpu_relative_to_own_2":ratio,"cpu_change_vs_own_2_percent":100*(ratio-1)})
                metrics=pairs[0]["absolute"].keys()
                by_system[arm]={"replicates":pairs,
                    "median_absolute":{k:statistics.median(p["absolute"][k] for p in pairs) for k in metrics},
                    "median_cpu_relative_to_own_2":statistics.median(p["cpu_relative_to_own_2"] for p in pairs)}
            contrast={}
            for first,second,tag in (("base","indexed","indexed-vs-base"),("axum","indexed","indexed-vs-axum")):
                contrast[tag]=[{"rep":rep,
                    "percent_change":{k:100*(by[rep,n,second][k]/by[rep,n,first][k]-1)
                    for k in ("server_cpu_us_per_request","peak_rss_mib","p99_ms","p99.9_ms","rps")}}
                    for rep in range(1,REPS+1)]
            counts[str(n)]={"systems":by_system,"matched_descriptive_contrasts":contrast}
        result[case]={"status":"complete-qualified-descriptive-paired-research","offered":rate,"counts":counts,
                      "not_capacity_or_regression_acceptance":True}
    return result


def same_scope_cleanup(prep,cleanup,network,current,absent,research,run_id,attempt):
    expected=network["process"]["network_namespace"]
    initial=network["process"]["init_network_namespace"]
    need(set(prep)=={"schema","research_commit","run_id","attempt","namespace_name","init_cgroup_ns",
                     "init_network_namespace","network_namespace","uid","gid","prepared"}
         and prep["schema"]=="fang-radix-http-network-preparation-v1"
         and prep["research_commit"]==research and prep["run_id"]==run_id and prep["attempt"]==attempt
         and prep["namespace_name"]==host.NETNS_NAME and prep["prepared"] is True
         and type(prep["uid"]) is int and type(prep["gid"]) is int
         and prep["uid"]==network["process"]["runner_uid"] and prep["gid"]==network["process"]["runner_gid"]
         and prep["network_namespace"]==expected and prep["init_network_namespace"]==initial
         and cleanup=={"schema":"fang-radix-http-network-cleanup-v1","research_commit":research,
                       "run_id":run_id,"attempt":attempt,"namespace_name":host.NETNS_NAME,
                       "network_namespace":expected,"removed":True,"measurement_step_exit":0}
         and cleanup["removed"] is True and type(cleanup["measurement_step_exit"]) is int
         and absent is True and current==initial and current!=expected,"detached exact namespace cleanup")


def verify_cleanup(output):
    report=host.read_json(output/"radix-http-report.json",32*1024*1024)
    prep=host.read_json(output/"network-preparation.json")
    cleanup=host.read_json(output/"network-cleanup.json")
    network=report["network"]
    current=os.readlink("/proc/self/ns/net")
    try:(Path("/run/netns")/host.NETNS_NAME).lstat()
    except FileNotFoundError:absent=True
    else:absent=False
    need(report["schema"]=="radix-http-research-v1" and report["status"]=="complete-raw-replay-review-required"
         and report["research"]==os.environ["GITHUB_SHA"] and report["run_id"]==os.environ["GITHUB_RUN_ID"]
         and report["attempt"]=="1"==os.environ["GITHUB_RUN_ATTEMPT"]
         and network["network_preparation_sha256"]==host.digest(output/"network-preparation.json")
         and prep["init_cgroup_ns"]==report["host"]["init_cgroup_ns"],"detached completed isolated report")
    same_scope_cleanup(prep,cleanup,network,current,absent,report["research"],report["run_id"],report["attempt"])
    with (output/"radix-http-cleanup-verified.json").open("x",encoding="utf-8") as file:
        json.dump({"status":"complete-exact-isolation-cleanup-replay","network":network,
                   "outside_current_namespace":current,"named_namespace_absent":absent,
                   "report_sha256":host.digest(output/"radix-http-report.json"),
                   "preparation_sha256":host.digest(output/"network-preparation.json"),
                   "cleanup_sha256":host.digest(output/"network-cleanup.json"),
                   "not_capacity_or_merge_clearance":True},file,sort_keys=True,indent=2,allow_nan=False)
        file.write("\n")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin-dir",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--axum-scratch",type=Path,required=True)
    parser.add_argument("--verify-cleanup",action="store_true")
    args=parser.parse_args()
    output=args.output.resolve();bin_dir=args.bin_dir.resolve();scratch=args.axum_scratch.resolve()
    if args.verify_cleanup:
        verify_cleanup(output);return 0
    budget_start=time.monotonic_ns()
    started=os.environ["FANG_RESEARCH_JOB_START_NS"]
    need(started.isascii() and started.isdecimal(),"wrong exact early-hosted monotonic budget start")
    job_start=int(started)
    need(0<job_start<=budget_start,"wrong monotonic actual workflow start")
    head=git("rev-parse","HEAD")
    need(head==os.environ["GITHUB_SHA"] and os.environ["GITHUB_RUN_ATTEMPT"]=="1"
         and os.environ["GITHUB_RUN_ID"].isdigit() and os.environ["GITHUB_RUN_ID"] not in (PRIOR_INTERNAL_RUN,ORIGINAL_V1_2_RUN)
         and os.environ["GITHUB_REF"]==REF and os.environ["GITHUB_ACTOR"]=="hvckfy"
         and os.environ["GITHUB_ACTOR_ID"]=="174900658"
         and os.environ["GITHUB_REPOSITORY"]=="hvckfy/Rattle-Fang"
         and os.environ["GITHUB_REPOSITORY_ID"]=="1503609059"
         and os.environ["RUNNER_ENVIRONMENT"]=="github-hosted"
         and os.environ["RATTLE_COMMIT"]==source.RATTLE
         and git("rev-list","--parents","-n1","HEAD").split()==[head,INDEXED]
         and git("rev-parse",BASE+"^{tree}")==BASE_TREE
         and git("rev-parse",INDEXED+"^{tree}")==INDEXED_TREE
         and git("diff","--name-only",BASE,INDEXED).splitlines()==["src/routing.rt"]
         and git("rev-list","--count",BASE+".."+INDEXED)=="2"
         and subprocess.check_output(["bazel","--version"],text=True,timeout=30).strip()=="bazel 9.3.1",
         "wrong exact owner/revision/proof toolchain")
    originals={name:bin_dir/name for name in (*SYSTEMS,"client")}
    images,records,client,axum=proved_images(output,originals,scratch)
    host_data=host.host_identity()
    network=host.network_observation(output,host_data["init_cgroup_ns"])
    queue_calibration=host.calibrate_queue()
    cpus=sorted(os.sched_getaffinity(0))
    need(host_data["cpu_affinity"]==cpus and len(cpus)==4 and host_data["effective_cpu_capacity"]==4.0,
         "wrong actual host four logical capacity")
    split=run.placements(cpus)["split"]
    placement={"server":split["server"],"client":split["client"]}
    need(not split["core_shared_by_sides"] and host.complete_whole_cores(host_data["topology"],placement),
         "wrong exact disjoint whole core 2+2 split")
    masks={}
    for role in ("server","client"):
        command,env=run.pinned(["/usr/bin/python3","-I","-B","-c","import json,os; print(json.dumps(sorted(os.sched_getaffinity(0))))"],ENV,placement[role])
        masks[role]=json.loads(subprocess.check_output(command,env=env,timeout=5))
        need(masks[role]==sorted(placement[role]),"wrong actual placement probe")
    report={"schema":"radix-http-research-v1","status":"incomplete","research":head,"tree":git("rev-parse","HEAD^{tree}"),
            "parent":INDEXED,"parent_tree":INDEXED_TREE,"base":BASE,"base_tree":BASE_TREE,
            "run_id":os.environ["GITHUB_RUN_ID"],"attempt":"1","host":host_data,"network":network,
            "placement":placement,"actual_taskset_probe_masks":masks,"effective_listener_calibration":queue_calibration,
            "images":images,"same_original_v1_2_images":ORIGINAL_V1_2_IMAGES,"original_v1_2_run":ORIGINAL_V1_2_RUN,
            "proof_receipts":records,
            "common_client":client,"stock_axum":axum,"prior_internal":{"run":PRIOR_INTERNAL_RUN,
               "scope":"separate actual in-process historical #189 matched lookup/dispatch, not actual HTTP or capacity"},
            "design":{"counts":COUNTS,"cases":CASES,"core_cases":CORE_CASES,"cal_rates":CAL_RATES,"seconds":SECONDS,
                      "clients":CLIENTS,"batch":BATCH,"warmup_stagger_ms":WARM_STAGGER_MS,"match_reps":REPS,
                      "calibration_order":"mirrored-cell-order-balanced-rate-rotation",
                      "client_per_worker_limit":CLIENT_PER_WORKER_LIMIT,"max_paced_rows":MAX_PACED_ROWS,
                      "measurement_budget_seconds":MEASUREMENT_BUDGET_SECONDS,
                      "job_planning_budget_seconds":JOB_PLANNING_BUDGET_SECONDS,
                      "row_planning_seconds":ROW_PLANNING_SECONDS,"final_reserve_seconds":FINAL_RESERVE_SECONDS,
                      "fixed_target_not_uniform_traffic":True,"not_capacity_or_merge_gate":True},
            "semantic_controls":[],"wire_preflight":[],"calibration":[],"qualification":[],"matched":[]}
    receipt=output/"radix-http-report.json"
    def publish():write(receipt,report)
    publish()
    wire_dir=output/"wire-preflight";wire_dir.mkdir()
    semantic_rows=[]
    for arm in SYSTEMS:
        descriptor=preflight(arm,None,originals[arm],wire_dir/f"semantics-{arm}",placement,True)
        report["semantic_controls"].append(descriptor);publish()
        semantic_rows.append(replay_wire(wire_dir,descriptor,arm,None,images[arm],True))
    compatible={case:True for case in CASES}
    for cell in CELLS:
        wire_rows=[]
        for arm in SYSTEMS:
            descriptor=preflight(arm,cell,originals[arm],wire_dir/f"{cell[0]}-{cell[1]}-{arm}",placement)
            report["wire_preflight"].append(descriptor);publish()
            wire_rows.append(replay_wire(wire_dir,descriptor,arm,cell,images[arm]))
        cell_ok=all(r["status"]=="exact-wire-pass" for r in wire_rows)
        if cell_ok:
            cell_ok=all(r["observations"]==wire_rows[0]["observations"] for r in wire_rows)
        compatible[cell[0]]=compatible[cell[0]] and cell_ok
    report["compatible_shared_cases"]=compatible
    report["semantic_control_expected_divergence_all_observed"]=all(r["status"]=="exact-wire-pass" for r in semantic_rows)
    cases=[case for case in CASES if compatible[case]]
    publish()
    if not all(compatible[c] for c in CORE_CASES) or not report["semantic_control_expected_divergence_all_observed"]:
        report["status"]="core-wire-or-semantic-preflight-refused-no-timing";publish();return 1
    copies=bin_dir/"sample-copies";copies.mkdir()
    samples=output/"http-rows";samples.mkdir()
    remaining_budget_rows=planned_row_count(cases)
    report["initial_whole_study_budget"]=budget_status(budget_start,time.monotonic_ns(),remaining_budget_rows,job_start)
    publish()
    def require_remaining_budget():
        value=budget_status(budget_start,time.monotonic_ns(),remaining_budget_rows,job_start)
        if not value["prospective_fit"]:
            report["status"]="prospective-time-budget-refused-no-comparison"
            report.pop("comparisons",None)
            report["budget_refusal"]=value
            publish()
            raise ValueError("fixed whole-study time budget refused; no partial comparison")
        return value
    require_remaining_budget()
    def collect(plan,dest):
        nonlocal remaining_budget_rows
        rows=[]
        for phase,rep,cell,arm,rate in plan:
            require_remaining_budget()
            need(remaining_budget_rows>0,"fixed whole-study remaining row underflow")
            label=f"{phase}-{rep}-{cell[0]}-{cell[1]}-{arm}-{rate}"
            system=arm.split("-")[0]
            target=copies/label
            shutil.copy2(originals[system],target)
            need(identity(target)==images[system] and not target.samefile(originals[system]),"wrong fresh physical image")
            item=sample(label,phase,rep,cell,arm,rate,target,originals["client"],samples/label,placement)
            report[dest].append(item);publish()
            row=replay_sample(item,samples,label,phase,rep,cell,arm,rate,target,originals["client"],placement)
            rows.append(row)
            remaining_budget_rows-=1
            need(identity(target)==images[system] and all(identity(p)==images[k] for k,p in originals.items()),
                 "immutable native image drift")
            print(label,item["status"],flush=True)
        return rows
    calibration=collect(calibration_plan(cases),"calibration")
    selection=select_rate(calibration,cases)
    report["selection"]=selection;publish()
    rate=selection["selected_common_rate"]
    if rate is not None:
        qualification=collect(qualifier_plan(cases,rate),"qualification")
        qualified=qualified_cases(qualification,cases,rate)
        report["qualification_by_complete_case"]=qualified;publish()
        admitted=[case for case in cases if qualified[case]]
        # Drop only entire cases already refused by the fixed qualification,
        # never rows or rates because of the budget. No adaptive truncation.
        matched=list(matched_plan(admitted,rate))
        need(remaining_budget_rows==len(list(matched_plan(cases,rate))) and len(matched)<=remaining_budget_rows,
             "wrong fixed prequalification measurement reservation")
        remaining_budget_rows=len(matched)
        measured=collect(matched,"matched")
        require_remaining_budget()
        need(remaining_budget_rows==0,"incomplete declared matched roster")
        report["comparisons"]=analyze(measured,admitted,rate)
    else:
        report["qualification_by_complete_case"]={}
        report["comparisons"]={}
        # No baseline-only all-clean prefix: the existing refusal forbids
        # qualification/timing, not a budget-based dropped row.
        remaining_budget_rows=0
    report["final_whole_study_budget"]=require_remaining_budget()
    need(len({(p.stat().st_dev,p.stat().st_ino) for p in copies.iterdir()})==
         len(report["calibration"])+len(report["qualification"])+len(report["matched"])
         and host_data==host.host_identity()
         and network==host.network_observation(output,host_data["init_cgroup_ns"])
         and all(identity(p)==images[k] for k,p in originals.items()),
         "wrong distinct physical copy or final hosted isolation/image identity")
    report["status"]="complete-raw-replay-review-required";publish()
    summary=["# Actual shared-corpus HTTP route scaling (descriptive, no capacity or merge claim)",
             f"Common offered rate: {rate if rate is not None else 'refused'}",
             f"Compatible cases: {', '.join(cases)}",
             "No historic param/catch-all conflict, implicit HEAD or overlapping method precedence comparison."]
    for case,value in report["comparisons"].items():
        summary.append(f"- {case}: {value['status']}")
    (output/"summary.md").write_text("\n\n".join(summary)+"\n",encoding="utf-8")
    return 0


if __name__=="__main__":
    sys.exit(main())
