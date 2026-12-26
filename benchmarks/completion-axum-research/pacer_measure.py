#!/usr/bin/env python3
"""#565 CI-only fixed 108-row method qualification. No server ranking."""
import argparse
import hashlib
import heapq
import json
import math
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import time

if not sys.flags.isolated or not sys.dont_write_bytecode:
    raise SystemExit("use python3 -I -B")
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import pacer_client as pc
import rss_measure as rss
run=rss.run

PARENT="0b7e15ad2c64351f994526e9a3051b9cf7bf9e91"
PARENT_TREE="9cf384507ecdcaae43a2983ed850a1ba03562982"
EXPECTED=108
OLD,NEW=pc.MODES
RATE_BRIDGE=(1000,4000)
OLD_RATES=(1000,4000,8000)
LATE_P99_NS=250_000
LATE_P999_NS=1_000_000
WINDOWS=((1_000_000,250_000),(10_000_000,1_000_000))
JOB_LIMIT=180*60
RESERVE=600
READY_CAP=5
WARM_CAP=10
SERVER_CAP=10
ROW_OVERHEAD=5
POLL_ALLOWANCE=1
KILL_ALLOWANCE=3
MAX_PHASE_BYTES=32*1024*1024
MAX_LOG_BYTES=1024*1024
FILES={"server.stdout.log","server.stderr.log","readiness.json","readiness.stderr.log",
       "warmup.json","warmup.stderr.log","measurement.json","measurement.stderr.log"}
CHILD_ENV={"PATH":"/usr/bin:/bin","GOMAXPROCS":"2","LANG":"C.UTF-8","LC_ALL":"C.UTF-8","TZ":"UTC"}
NETNS_NAME="fang-565-writer-v1"
NET_META=("FANG_RESEARCH_INIT_NET_NS","FANG_RESEARCH_EXPECT_NET_NS","FANG_RESEARCH_UID","FANG_RESEARCH_GID")
CAPS=("CapPrm","CapEff","CapAmb")

def need(ok):
    if not ok: raise ValueError("fixed pacer qualification evidence refused")

def sha(raw):return hashlib.sha256(raw).hexdigest()
def digest(path):return rss.digest(path)
def raw(path,cap=MAX_PHASE_BYTES,empty=False):
    return pc.regular(path,cap,empty)
def read_json(path,cap=MAX_PHASE_BYTES):
    def pairs(items):
        result={}
        for k,v in items:
            need(k not in result)
            result[k]=v
        return result
    def finite(x):
        value=float(x);need(math.isfinite(value));return value
    def constant(_):raise ValueError("nonfinite JSON")
    return json.loads(raw(path,cap),object_pairs_hook=pairs,parse_float=finite,parse_constant=constant)

def write(path,value):
    with path.open("x",encoding="utf-8") as f:json.dump(value,f,sort_keys=True,indent=2,allow_nan=False);f.write("\n")

def git(*args):
    return subprocess.check_output(["git",*args],cwd=HERE.parents[1],text=True,timeout=30).strip()

def validate_process_network(initial,expected,current,uid,gid,credentials,capabilities):
    need(all(type(v) is str and re.fullmatch(r"net:\[[1-9][0-9]*\]",v) is not None
             for v in (initial,expected,current)) and current==expected and current!=initial)
    need(type(uid) is int and uid>0 and type(gid) is int and gid>0
         and type(credentials) is tuple and len(credentials)==4
         and all(type(v) is int for v in credentials) and credentials==(uid,uid,gid,gid)
         and type(capabilities) is dict and set(capabilities)==set(CAPS)
         and all(v=="0000000000000000" for v in capabilities.values()))
    return {"network_namespace":current,"init_network_namespace":initial,
            "runner_uid":uid,"runner_gid":gid,
            "capabilities":capabilities,"no_permitted_effective_ambient_caps":True}

def validate_network(initial,expected,current,links,routes4,routes6,uid,gid,credentials,capabilities):
    process=validate_process_network(initial,expected,current,uid,gid,credentials,capabilities)
    need(type(links) is list and len(links)==1 and type(links[0]) is dict
         and links[0].get("ifname")=="lo" and type(links[0].get("flags")) is list
         and all(type(v) is str for v in links[0]["flags"])
         and {"UP","LOOPBACK"}<=set(links[0]["flags"]) and routes4==[] and routes6==[])
    # Only the single validated loopback's flags, no addresses or unrelated host data.
    return {"process":process,"namespace_name":NETNS_NAME,"loopback_only":True,
            "links":[{"ifname":"lo","flags":sorted(links[0]["flags"])}],
            "nonlocal_routes4":routes4,"nonlocal_routes6":routes6}

def expected_net_values():
    initial,expected,uid,gid=[os.environ[k] for k in NET_META]
    need(all(re.fullmatch(r"[1-9][0-9]*",v) is not None for v in (uid,gid)))
    return initial,expected,int(uid),int(gid)

def status_caps(status):
    pairs=re.findall(r"(?m)^(CapPrm|CapEff|CapAmb):[ \t]+([0-9a-f]{16})$",status)
    need(len(pairs)==len({k for k,_ in pairs})==3)
    return dict(pairs)

def process_witness(pid=None):
    initial,expected,uid,gid=expected_net_values()
    if pid is None:
        proc=Path("/proc/self")
        credentials=(os.getuid(),os.geteuid(),os.getgid(),os.getegid())
        status=proc.joinpath("status").read_text()
    else:
        need(type(pid) is int and pid>0)
        proc=Path(f"/proc/{pid}")
        status=proc.joinpath("status").read_text()
        pairs=re.findall(r"(?m)^(Uid|Gid):[ \t]+([0-9]+)[ \t]+([0-9]+)[ \t]+([0-9]+)[ \t]+([0-9]+)$",status)
        need(len(pairs)==len({p[0] for p in pairs})==2)
        identities={p[0]:tuple(int(x) for x in p[1:]) for p in pairs}
        need(identities=={"Uid":(uid,uid,uid,uid),"Gid":(gid,gid,gid,gid)})
        credentials=identities["Uid"][:2]+identities["Gid"][:2]
    current=os.readlink(proc/"ns/net")
    return validate_process_network(initial,expected,current,uid,gid,credentials,status_caps(status))

def network_observation(output,init_cgroup_ns):
    initial,expected,uid,gid=expected_net_values()
    process=process_witness()
    links=pc.exact_json(subprocess.check_output(["ip","-j","link","show"],timeout=10))
    routes4=pc.exact_json(subprocess.check_output(["ip","-4","-j","route","show"],timeout=10))
    routes6=pc.exact_json(subprocess.check_output(["ip","-6","-j","route","show"],timeout=10))
    network=validate_network(initial,expected,process["network_namespace"],links,routes4,routes6,uid,gid,
                             (os.getuid(),os.geteuid(),os.getgid(),os.getegid()),process["capabilities"])
    prep_path=output/"network-preparation.json"
    prep=read_json(prep_path,1024*1024)
    need(prep=={"schema":"fang-565-pacer-network-preparation-v1.1",
                "research_commit":os.environ["GITHUB_SHA"],"run_id":os.environ["GITHUB_RUN_ID"],
                "attempt":os.environ["GITHUB_RUN_ATTEMPT"],"namespace_name":NETNS_NAME,
                "init_cgroup_ns":init_cgroup_ns,"init_network_namespace":initial,
                "network_namespace":expected,"uid":uid,"gid":gid,"prepared":True}
         and type(prep["uid"]) is int and type(prep["gid"]) is int and prep["prepared"] is True)
    return {**network,"network_preparation_sha256":digest(prep_path)}

def validate_row_network(witness,expected):
    need(type(witness) is dict and set(witness)=={"before","after","phases"}
         and witness["before"]==witness["after"]==expected
         and type(witness["phases"]) is list and len(witness["phases"])==3)
    for name,p in zip(("readiness","warmup","measurement"),witness["phases"]):
        need(type(p) is dict and set(p)=={"phase","before","after","server_before","server_after"}
             and p["phase"]==name and p["before"]==p["after"]==expected
             and p["server_before"]==p["server_after"]==(expected if name=="measurement" else None))

def row_with_network(row,folder,item,placement,witness,expected):
    value=row_result(folder,item,placement,row)
    if value["checked"] is not None:
        try:validate_row_network(witness,expected)
        except (ValueError,TypeError,KeyError):
            return {"checked":None,"invalid":"exact-network-phase-witness-refused"}
    return value

def clean_namespace(prep,cleanup,network,current,absent,research,run_id,attempt):
    expected=network["process"]["network_namespace"]
    initial=network["process"]["init_network_namespace"]
    need(set(prep)=={"schema","research_commit","run_id","attempt","namespace_name","init_cgroup_ns",
                     "init_network_namespace","network_namespace","uid","gid","prepared"}
         and prep["schema"]=="fang-565-pacer-network-preparation-v1.1"
         and type(prep["init_cgroup_ns"]) is str and re.fullmatch(r"cgroup:\[[1-9][0-9]*\]",prep["init_cgroup_ns"]) is not None
         and type(prep["uid"]) is int and type(prep["gid"]) is int
         and prep["uid"]==network["process"]["runner_uid"] and prep["gid"]==network["process"]["runner_gid"]
         and prep["network_namespace"]==expected and prep["init_network_namespace"]==initial
         and prep["research_commit"]==research and prep["run_id"]==run_id and prep["attempt"]==attempt
         and prep["namespace_name"]==NETNS_NAME and prep["prepared"] is True
         and cleanup=={"schema":"fang-565-pacer-network-cleanup-v1.1","research_commit":research,
                       "run_id":run_id,"attempt":attempt,"namespace_name":NETNS_NAME,
                       "network_namespace":expected,"removed":True,"measurement_step_exit":0}
         and cleanup["removed"] is True and type(cleanup["measurement_step_exit"]) is int
         and type(absent) is bool and absent and current==initial and current!=expected)

def cell_at(rate):
    cells=[x for x in rss.CELLS if x[3]==rate]
    need(len(cells)==1);return cells[0]

def ceildiv(n,d):return (n+d-1)//d

def measure_cap(rate):
    # Old 45s remains an upper limit. Predeclared finite cap covers
    # every eligible paced duration plus 8s setup/export/cleanup.
    n=cell_at(rate)[5]
    return min(rss.CLIENT_TIMEOUT,ceildiv(n*100,rate*99)+8)

def row_cap(rate):
    return SERVER_CAP+READY_CAP+WARM_CAP+measure_cap(rate)+SERVER_CAP+ROW_OVERHEAD

def schedule():
    rows=[]
    for rep in (1,2):
        cells=rss.CELLS if rep==1 else tuple(reversed(rss.CELLS))
        arms=rss.ARMS if rep==1 else tuple(reversed(rss.ARMS))
        for cell in cells:
            rate=cell[3]
            for arm in arms:
                if rate in OLD_RATES:
                    old_first=(rss.ARMS.index(arm)+rss.RATES.index(rate)+rep)%2==0
                    methods=(OLD,NEW) if old_first else (NEW,OLD)
                else: methods=(NEW,)
                for method in methods:
                    rows.append({"index":len(rows),"rep":rep,"rate":rate,"arm":arm,"method":method,
                                 "cap_s":row_cap(rate)})
    need(len(rows)==EXPECTED and len({(r["rep"],r["rate"],r["arm"],r["method"]) for r in rows})==EXPECTED)
    return rows

def budget(start,checked,rows):
    need(type(start) is int and type(checked) is int and 0<start<=checked and rows==schedule())
    remaining=sum(r["cap_s"]+POLL_ALLOWANCE+KILL_ALLOWANCE for r in rows)+RESERVE
    elapsed=checked-start
    need(elapsed+remaining*1_000_000_000<=JOB_LIMIT*1_000_000_000)
    return {"job_limit_s":JOB_LIMIT,"start_ns":start,"check_ns":checked,"elapsed_ns":elapsed,
            "scheduled_rows":len(rows),"remaining_bound_s":remaining,
            "poll_allowance_s":POLL_ALLOWANCE,"kill_allowance_s":KILL_ALLOWANCE,"reserve_s":RESERVE}

def row_name(item):
    return f"{item['index']:03d}-{item['rep']}-{item['rate']}-{item['method']}-{item['arm']}"

def expected_logs(item):
    rate,rep,arm=item["rate"],item["rep"],item["arm"]
    return f"mixed-20-{rate}-mixed-keep-alive-512-{rep}-{arm}"

def inventory(folder,item):
    log=folder/expected_logs(item)
    if not log.exists():return {}
    need(log.is_dir() and not log.is_symlink())
    files={p.name for p in log.iterdir()}
    need(files<=FILES)
    result={}
    for name in sorted(files):
        v=raw(log/name,MAX_PHASE_BYTES if name.endswith(".json") else MAX_LOG_BYTES,empty=True)
        result[name]={"bytes":len(v),"sha256":sha(v)}
    return result

def ordinal_due(worker,request,clients,rate):
    return (request*clients+worker)*1_000_000_000//rate

def quantile(values,numerator,denominator):
    need(values and 0<numerator<=denominator)
    ordered=sorted(values)
    return ordered[ceildiv(len(ordered)*numerator,denominator)-1]

def rolling(values,window):
    need(values and type(window) is int and window>0)
    ordered=sorted(values);lo=0;maximum=0
    for hi,t in enumerate(ordered):
        while t-ordered[lo]>=window:lo+=1
        maximum=max(maximum,hi-lo+1)
    return maximum


def writer_gap(rate):
    need(type(rate) is int and rate>0)
    return max(ceildiv(w,ceildiv(rate*(w+j),1_000_000_000)+1) for w,j in WINDOWS)

def writer_geometry(raw_data,cell):
    rate,clients,n=cell[3:]
    per=n//clients
    p=raw_data["pacing"]
    writer=p["writer"]
    arrays=("free_after_ns","deadline_set_ns","write_ready_ns","observed_ns","observed_seq",
            "decision_watermark","write_seq","read_resume_ns","close_start_ns","close_end_ns")
    need(type(writer) is dict and set(writer)=={"counts",*arrays})
    c=writer["counts"]
    integers={"minimum_gap_ns","published","notified","observed","reserved","writes","returned","finish_notify",
              "event_read_sum","event_reads","writer_timer_arms","writer_timer_fired","writer_timer_cancelled",
              "interrupted_wait_or_read","max_queue","max_heap","writer_timer_created","eventfd_created",
              "epoll_created","writer_timer_closed","eventfd_closed","epoll_closed","preconnected"}
    booleans={"finish_reconciled","admission_closed","leases_empty"}
    need(type(c) is dict and set(c)==integers|booleans
         and all(type(c[k]) is int and c[k]>=0 for k in integers)
         and all(c[k] is True for k in booleans)
         and all(c[k]==n for k in ("published","notified","observed","reserved","writes","returned"))
         and all(c[k]==1 for k in ("finish_notify","writer_timer_created","writer_timer_closed",
                                      "eventfd_created","eventfd_closed","epoll_created","epoll_closed"))
         and c["event_read_sum"]==n+1 and 0<c["event_reads"]<=n+1
         and c["writer_timer_arms"]==c["writer_timer_fired"]<=n
         and c["writer_timer_cancelled"]==0 and 1<=c["max_queue"]<=c["max_heap"]<=clients
         and c["preconnected"]==clients and c["minimum_gap_ns"]==writer_gap(rate))
    elapsed=raw_data["elapsed_ns"]
    for k in arrays:
        need(type(writer[k]) is list and len(writer[k])==n and all(type(x) is int and 0<=x<=elapsed for x in writer[k]))
    free,deadline,ready,observed,observe_seq,watermark,write_seq,resume,closed_start,closed_end=[writer[k] for k in arrays]
    lat,blocked,late,dial=[raw_data[k] for k in ("latency_ns","blocked_ns","late_ns","dial_ns")]
    release,before,after=[p[k] for k in ("release_ns","before_write_ns","after_write_ns")]
    need(sorted(observe_seq)==sorted(write_seq)==list(range(1,n+1)))
    order_observed=sorted(range(n),key=lambda i:observe_seq[i])
    order_written=sorted(range(n),key=lambda i:write_seq[i])
    need(all(observed[a]<=observed[b] for a,b in zip(order_observed,order_observed[1:])))
    ordinals=[(i%per)*clients+i//per for i in range(n)]
    heap=[];arrivals=0;max_heap=0;prev=None
    for i in order_written:
        mark=watermark[i]
        need(arrivals<=mark<=n and observe_seq[i]<=mark)
        while arrivals<mark:
            j=order_observed[arrivals]
            need(observed[j]<=before[i])
            heapq.heappush(heap,(ordinals[j],j));arrivals+=1
        max_heap=max(max_heap,len(heap))
        need(heap and heapq.heappop(heap)==(ordinals[i],i))
        # One owner cannot observe another arrival during its reserved,
        # synchronous actual write. Any later snapshot follows the call.
        if arrivals<n:need(observed[order_observed[arrivals]]>=after[i])
        if prev is not None:need(before[i]-before[prev]>=c["minimum_gap_ns"] and after[prev]<=before[i])
        prev=i
    need(arrivals==n and not heap and max_heap==c["max_heap"])
    added=[];adjusted=[];residual=[];closures=0
    queue_wait=[];handoff=[];write_call=[]
    for worker in range(clients):
        first=rss.BATCH-worker*rss.BATCH//clients
        previous_free=0;previous_close=0
        for j in range(per):
            i=worker*per+j;due=ordinal_due(worker,j,clients,rate)
            need(blocked[i]==max(0,previous_free-due) and previous_free<=release[i]
                 and previous_close<=release[i] and release[i]+dial[i]<=deadline[i]
                 <=ready[i]<=observed[i]<=before[i]<=after[i]<=resume[i]<=due+lat[i]<=free[i]<=elapsed)
            need((dial[i]>0)==(j>0 and previous_close>0))
            closing=j==per-1 or (j+1>=first and (j+1-first)%rss.BATCH==0)
            if closing:
                need(0<free[i]<=closed_start[i]<=closed_end[i]<=elapsed)
                closures+=1
            else:need(closed_start[i]==closed_end[i]==0)
            previous_free=free[i];previous_close=closed_end[i]
            wait=before[i]-ready[i];post=resume[i]-after[i]
            added.append(wait+post);adjusted.append(late[i]+wait+post)
            value=lat[i]-blocked[i]-late[i]-dial[i]-wait-post
            need(value>0)
            residual.append(value)
            queue_wait.append(wait);handoff.append(post);write_call.append(after[i]-before[i])
    need(closures==raw_data["connections"])
    classes=rss.raw_class_indices(clients,per)
    need(all(residual[i]>=(cell[2]-1)*1_000_000 for i in classes["waiting"]))
    need(run.LATE_TAIL_LIMIT==0.5)
    flags=[]
    p99=quantile(adjusted,99,100);p999=quantile(adjusted,999,1000)
    if p99>LATE_P99_NS:flags.append("writer-adjusted-late-p99")
    if p999>LATE_P999_NS:flags.append("writer-adjusted-late-p99.9")
    tail_shares={}
    for name,rows in {"all":list(range(n)),**classes}.items():
        tail=sorted(rows,key=lambda i:lat[i])[-max(1,len(rows)//100):]
        total=sum(lat[i] for i in tail);extra=sum(adjusted[i] for i in tail)
        need(total>0)
        tail_shares[name]=extra/total
        if extra*2>=total:flags.append(name+"-writer-adjusted-late-sends")
    return {"minimum_gap_ns":c["minimum_gap_ns"],"counts":c,"added_client_delay_p99_ns":quantile(added,99,100),
            "added_client_delay_p99_9_ns":quantile(added,999,1000),"adjusted_late_p99_ns":p99,
            "adjusted_late_p99_9_ns":p999,"adjusted_late_tail_shares":tail_shares,
            "write_queue_wait_p99_ns":quantile(queue_wait,99,100),"write_queue_wait_p99_9_ns":quantile(queue_wait,999,1000),
            "read_handoff_p99_ns":quantile(handoff,99,100),"read_handoff_p99_9_ns":quantile(handoff,999,1000),
            "write_call_p99_ns":quantile(write_call,99,100),"write_call_p99_9_ns":quantile(write_call,999,1000),
            "adjusted_residual_min_ns":min(residual),"adjusted_waiting_residual_min_ns":min(residual[i] for i in classes["waiting"]),
            "scope":"conservative client-delay accounting; adjusted residual is not isolated server latency",
            "flags":flags}

def shape(raw_data,cell,method):
    rate,clients,n=cell[3:]
    need(method in pc.MODES and n%clients==0)
    p=raw_data["pacing"]
    fields={"method","setup_elapsed_ns","setup_cpu_ns","timers_created",
         "timers_closed","worker_timer_arms","release_ns","before_write_ns","after_write_ns"}
    if method==NEW:fields.add("writer")
    need(type(p) is dict and set(p)==fields and p["method"]==method)
    need(type(p["setup_elapsed_ns"]) is int and 0<p["setup_elapsed_ns"]<=measure_cap(rate)*1_000_000_000
         and type(p["setup_cpu_ns"]) is int and 0<p["setup_cpu_ns"]<=2*(p["setup_elapsed_ns"]+1_000_000))
    total=clients if method==NEW else 0
    need(all(type(p[k]) is int and p[k]==total for k in ("timers_created","timers_closed")))
    per_client=n//clients
    arms=p["worker_timer_arms"]
    need(type(arms) is list and len(arms)==clients and all(type(x) is int and 0<=x<=per_client for x in arms)
         and ((0<sum(arms)<=n) if method==NEW else sum(arms)==0))
    release,before,after=[p[k] for k in ("release_ns","before_write_ns","after_write_ns")]
    lat,blocked,late,dial=[raw_data[k] for k in ("latency_ns","blocked_ns","late_ns","dial_ns")]
    elapsed=raw_data["elapsed_ns"]
    need(type(elapsed) is int and elapsed>0)
    arrays=(release,before,after,lat,blocked,late,dial)
    need(all(type(v) is list and len(v)==n and all(type(x) is int and 0<=x<=elapsed for x in v) for v in arrays)
         and all(x>0 for x in lat))
    due_offsets=[];send_lag=[];inversions=0;prev_before=None
    for request in range(per_client):
        for worker in range(clients):
            i=worker*per_client+request;due=ordinal_due(worker,request,clients,rate)
            need(due<=release[i]<=before[i]<=after[i]<=due+lat[i]<=elapsed
                 and release[i]==due+blocked[i]+late[i] and release[i]+dial[i]<=before[i]
                 and (request==0 or release[i]>=ordinal_due(worker,request-1,clients,rate)+lat[i-1]))
            if prev_before is not None and before[i]<prev_before:inversions+=1
            prev_before=before[i];due_offsets.append(due);send_lag.append(before[i]-due)
    need(due_offsets==sorted(set(due_offsets)) and len(due_offsets)==n)
    p99=quantile(late,99,100);p999=quantile(late,999,1000)
    windows={}
    flags=[]
    if p99>LATE_P99_NS:flags.append("late-p99")
    if p999>LATE_P999_NS:flags.append("late-p99.9")
    for w,jitter in WINDOWS:
        limit=ceildiv(rate*(w+jitter),1_000_000_000)+1
        actual=rolling(before,w)
        windows[str(w)]={"actual_max_before_write":actual,"limit":limit,
                         "actual_max_release":rolling(release,w),"nominal_due_max":rolling(due_offsets,w)}
        if actual>limit:flags.append(f"before-write-burst-{w}")
    chronological=sorted(before)
    gaps=[b-a for a,b in zip(chronological,chronological[1:])]
    writer=writer_geometry(raw_data,cell) if method==NEW else None
    if writer is not None:flags.extend(writer["flags"])
    return {"writer":writer,"method":method,"count":n,"timer_arms":sum(arms),"timers_created":total,"timers_closed":total,
            "setup_elapsed_ns":p["setup_elapsed_ns"],"setup_cpu_ns":p["setup_cpu_ns"],
            "release_late_p99_ns":p99,"release_late_p99_9_ns":p999,
            "before_write_due_lag_p99_ns":quantile(send_lag,99,100),
            "before_write_due_lag_p99_9_ns":quantile(send_lag,999,1000),
            "adjacent_ordinal_before_write_inversions":inversions,
            "before_write_gap_p50_ns":quantile(gaps,50,100),"before_write_gap_p99_ns":quantile(gaps,99,100),
            "rolling":windows,"flags":flags,"extra_eligible":not flags}

def checked_row(row,folder,item,placement):
    need(row.get("logs")==expected_logs(item) and row.get("framework")==item["arm"]
         and type(row.get("repetition")) is int and row["repetition"]==item["rep"])
    inv=inventory(folder,item)
    need(set(inv)==FILES)
    common={"elapsed_ns","connections","latency_ns","errors","fast_latency_ns"}
    rated=common|{"wait_latency_ns","blocked_ns","late_ns","dial_ns","cpu_ns","heartbeat_ns","heartbeat_expirations","pacing"}
    for name in ("readiness","warmup","measurement"):
        d=read_json(folder/expected_logs(item)/(name+".json"))
        expected=common if name=="readiness" else common|{"wait_latency_ns"} if name=="warmup" else rated
        need(set(d)==expected)
    cell=cell_at(item["rate"])
    original=rss.validate_sample(row,folder,cell,placement,item["arm"])
    geometry=shape(d,cell,item["method"])
    cpu=row["measurement"]["server_cpu_window"]
    child=row["measurement"]["client_cpu"]["seconds"]
    need(type(child) in (float,int) and math.isfinite(child) and child>0)
    geometry["full_client_cpu_per_schedule_capacity_share_diagnostic"]=child*1_000_000_000/d["elapsed_ns"]/2
    geometry["server_proc_cpu_per_schedule_capacity_share_diagnostic"]=cpu["delta_ticks"]*1_000_000_000/cpu["ticks_per_second"]/d["elapsed_ns"]/2
    old_ok=rss.eligible({"validated":original})
    return {"original":original,"shape":geometry,"old_gates":old_ok,
            "method_eligible":old_ok and (item["method"]==OLD or geometry["extra_eligible"])}

def row_result(folder,item,placement,row):
    try:return {"checked":checked_row(row,folder,item,placement),"invalid":None}
    except (OSError,ValueError,TypeError,KeyError,RuntimeError,AssertionError,OverflowError):
        return {"checked":None,"invalid":"raw-original-or-shape-validation-refused"}

def files_for(bin_dir,item):
    return {"server":bin_dir/f"pacer-rep-{item['rep']}"/item["arm"],
            "client":bin_dir/pc.mode_binary_name(item["method"])}

def image_receipt(paths):
    need(all(p.is_file() and not p.is_symlink() for p in paths.values()))
    stat={k:[p.stat().st_dev,p.stat().st_ino] for k,p in paths.items()}
    need(len({tuple(x) for x in stat.values()})==len(paths))
    return {"identity":run.binary_identity(paths),"physical":stat}

def row_main(bin_dir,folder,item,placement):
    need(folder.is_dir() and not folder.is_symlink()
         and set(placement)=={"server","client"} and all(len(v)==2 for v in placement.values()))
    paths=files_for(bin_dir,item)
    images=image_receipt(paths)
    net_before=process_witness()
    phases=[]
    diagnostic=rss.diagnostic_for(cell_at(item["rate"]),placement,item["arm"])
    need(run.CLIENT_TIMEOUT==120 and run.SERVER_TIMEOUT==SERVER_CAP)
    # Exact original request_phase/sample, with fixed stricter private
    # bounded per-phase outer deadlines. No changes inside timed client.
    original=run.request_phase
    def bounded(*args,**kwargs):
        phase=args[7]
        need(phase in ("readiness","warmup","measurement"))
        cap={"readiness":READY_CAP,"warmup":WARM_CAP,"measurement":measure_cap(item["rate"])}[phase]
        previous=run.CLIENT_TIMEOUT
        # The original call's pid argument is present for measurement.
        # All witnesses are outside request_phase's own timed/CPU window.
        server_pid=args[9] if phase=="measurement" else None
        if phase=="measurement":need(type(server_pid) is int and server_pid>0)
        p={"phase":phase,"before":process_witness(),"after":None,
           "server_before":process_witness(server_pid) if server_pid is not None else None,"server_after":None}
        phases.append(p)
        run.CLIENT_TIMEOUT=cap
        try:return original(*args,**kwargs)
        finally:
            run.CLIENT_TIMEOUT=previous
            p["after"]=process_witness()
            p["server_after"]=process_witness(server_pid) if server_pid is not None else None
    run.request_phase=bounded
    try:
        try:
            row=run.sample(item["arm"],"mixed",512,"keep-alive",item["rep"],
                {item["arm"]:paths["server"],"client":paths["client"]},folder,CHILD_ENV.copy(),diagnostic)
        except (OSError,ValueError,KeyError,TypeError,RuntimeError,subprocess.TimeoutExpired):
            row={"framework":item["arm"],"repetition":item["rep"],"status":"failed","reason":"original-harness-exception"}
    finally:run.request_phase=original
    if row.get("reason") is not None:row["reason"]="original-harness-refused"
    need(image_receipt(paths)==images)
    net={"before":net_before,"after":process_witness(),"phases":phases}
    value={"item":item,"images":images,"row":row,"raw":inventory(folder,item),"network":net,
           "validation":row_with_network(row,folder,item,placement,net,net_before)}
    write(folder/"row.json",value)

def clean_group(pid):
    try:os.killpg(pid,0)
    except ProcessLookupError:return True
    return False

def run_row(bin_dir,folder,item,placement):
    paths=files_for(bin_dir,item)
    images=image_receipt(paths)
    net_before=process_witness()
    row_env={**CHILD_ENV,**{k:os.environ[k] for k in NET_META}}
    command=[sys.executable,"-I","-B",str(Path(__file__).resolve()),"row",
             "--bin-dir",str(bin_dir),"--output",str(folder),"--index",str(item["index"]),
             "--placement",json.dumps(placement,sort_keys=True,separators=(",",":"))]
    started=time.monotonic_ns()
    timed_out=False
    cap=item["cap_s"]
    log=folder/"supervisor.log"
    with log.open("xb") as out:
        child=subprocess.Popen(command,env=row_env,stdout=out,stderr=subprocess.STDOUT,start_new_session=True)
        try:
            exit_code=child.wait(timeout=cap)
        except subprocess.TimeoutExpired:
            timed_out=True
            try:os.killpg(child.pid,signal.SIGKILL)
            except ProcessLookupError:pass
            exit_code=child.wait(timeout=KILL_ALLOWANCE)
        finished=time.monotonic_ns()
        if not clean_group(child.pid):
            # Never continue another sample over a surviving prior server/client.
            try:os.killpg(child.pid,signal.SIGKILL)
            except ProcessLookupError:pass
            raise ValueError("unclosed isolated qualification process group")
    want=inventory(folder,item)
    net_after=process_witness()
    need(image_receipt(paths)==images and net_before==net_after)
    elapsed=finished-started
    wall_ok=0<elapsed<=(cap+POLL_ALLOWANCE)*1_000_000_000
    if not timed_out and exit_code==0 and wall_ok:
        rec=read_json(folder/"row.json",4*1024*1024)
        need(set(rec)=={"item","images","row","raw","validation","network"}
             and rec["item"]==item and rec["images"]==images and rec["raw"]==want
             and rec["validation"]==row_with_network(rec["row"],folder,item,placement,rec["network"],net_before))
        qualified=rec["validation"]["checked"]
        validation=rec["validation"]
    else:
        qualified=None
        validation={"checked":None,"invalid":"supervisor-timeout-or-wall-cap-or-exit"}
    value={"item":item,"images":images,"start_ns":started,"finish_ns":finished,"wall_ns":elapsed,
           "timed_out":timed_out,"exit_code":exit_code,"wall_ok":wall_ok,
           "raw":want,"network_before":net_before,"network_after":net_after,
           "supervisor_log_sha256":sha(raw(log,MAX_LOG_BYTES,empty=True)),
           "row_receipt_sha256":digest(folder/"row.json") if (folder/"row.json").exists() else None,
           "validation":validation}
    write(folder/"supervisor.json",value)
    return value

def bridge_and_qualification(rows):
    need([r["item"] for r in rows]==schedule())
    per={}
    for rate in rss.RATES:
        m={}
        for method in (OLD,NEW):
            selected=[x for x in rows if x["item"]["rate"]==rate and x["item"]["method"]==method]
            need(len(selected)==(12 if method==NEW or rate in OLD_RATES else 0))
            checked=[x["validation"]["checked"] for x in selected if x["validation"]["checked"] is not None]
            counts={}
            for x in selected:
                v=x["validation"]
                if v["checked"] is not None:
                    c=v["checked"]
                    need(type(c["old_gates"]) is bool and type(c["shape"]["extra_eligible"]) is bool
                         and type(c["method_eligible"]) is bool
                         and c["method_eligible"]==(c["old_gates"] and (method==OLD or c["shape"]["extra_eligible"])))
                reasons=([v["invalid"]] if v["checked"] is None else
                         v["checked"]["original"]["flags"]+v["checked"]["shape"]["flags"]+
                         ([] if v["checked"]["original"]["rate_met"] else ["rate-missed"]))
                for reason in reasons:counts[reason]=counts.get(reason,0)+1
            m[method]={"attempts":len(selected),"valid_structure":len(checked),
                       "original_eligible":sum(x["old_gates"] for x in checked),
                       "extra_shape_eligible":sum(x["shape"]["extra_eligible"] for x in checked),
                       "required_method_eligible":sum(x["method_eligible"] for x in checked),
                       "all_required":bool(selected) and len(checked)==len(selected) and all(x["method_eligible"] for x in checked),
                       "refusal_or_extra_diagnostics":counts,
                       "client_cpu_us_per_request_range":[min(x["original"]["metrics"]["client_cpu_us_per_request"] for x in checked),
                                                         max(x["original"]["metrics"]["client_cpu_us_per_request"] for x in checked)] if checked else None}
        per[str(rate)]=m
    bridge={str(r):all(per[str(r)][m]["all_required"] for m in (OLD,NEW)) for r in RATE_BRIDGE}
    bridge_ok=all(bridge.values())
    admitted={str(rate):bridge_ok and per[str(rate)][NEW]["all_required"] for rate in rss.RATES}
    return {"bridge_1k_4k":bridge,"bridge_required":bridge_ok,
            "old_shape_is_diagnostic":True,"old_8k_is_exploratory":True,
            "writer_method_qualified":admitted,"method_rows":per,
            "status":"qualified-all-rates" if all(admitted.values()) else "complete-refusals-retained",
            "server_ranking":False,"timed_comparison_rows":0}

def bind_context(bin_dir,output):
    cpus=sorted(os.sched_getaffinity(0));need(len(cpus)==4)
    host=rss.rss_observe.host_identity()
    need(host["cpu_affinity"]==cpus and host["effective_cpu_capacity"]==4.0
         and type(host["open_file_limit"]) is int and (host["open_file_limit"]==-1 or host["open_file_limit"]>=2048))
    net=network_observation(output,host["init_cgroup_ns"])
    split=run.placements(cpus)["split"]
    placement={"server":split["server"],"client":split["client"]}
    need(all(len(v)==2 for v in placement.values()) and not split["core_shared_by_sides"]
         and rss.rss_observe.complete_whole_cores(host["topology"],placement))
    masks={}
    for kind in ("server","client"):
        command,env=run.pinned(["/usr/bin/python3","-I","-c","import json,os;print(json.dumps(sorted(os.sched_getaffinity(0))))"],
                               CHILD_ENV.copy(),placement[kind])
        masks[kind]=json.loads(subprocess.check_output(command,env=env,timeout=5))
        need(masks[kind]==sorted(placement[kind]))
    research=git("rev-parse","HEAD")
    need(re.fullmatch(r"[a-f0-9]{40}",research) is not None
         and git("rev-list","--parents","-n1","HEAD").split()==[research,PARENT]
         and git("rev-parse",PARENT+"^{tree}")==PARENT_TREE
         and git("rev-parse",rss.BASE+"^{tree}")==rss.BASE_TREE
         and git("rev-parse",rss.CANDIDATE+"^{tree}")==rss.CANDIDATE_TREE
         and os.environ["GITHUB_SHA"]==research and os.environ["GITHUB_RUN_ATTEMPT"]=="1"
         and re.fullmatch(r"[1-9][0-9]*",os.environ["GITHUB_RUN_ID"]) is not None
         and os.environ["GITHUB_RUN_ID"] not in (rss.PRIOR_RUN,"51967054993")
         and os.environ["RATTLE_COMMIT"]=="3237c1496bb7566637d2bacf51c67d8c984d4e56"
         and subprocess.check_output(["bazel","--version"],text=True,timeout=10).strip()=="bazel 9.3.1")
    originals={name:bin_dir/name for name in (*rss.SYSTEMS,"client")}
    initial=image_receipt(originals)
    need(initial["identity"]==rss.PRIOR_BINARIES)
    precision=read_json(output/"precision-client.json",1024*1024)
    need(precision["schema"]==1 and precision["method"]=="research-precision-200us"
         and precision["precision_window_ns"]==200000 and precision["source"]==rss.precision_client.PINS
         and precision["binary_sha256"]==digest(originals["client"])
         and precision["binary_bytes"]==originals["client"].stat().st_size
         and precision["due_order_and_accounting_unchanged"] is True
         and precision["go_version"]=="go1.26.12" and precision["go_test_exit"]==0
         and precision["test_log_sha256"]==digest(output/"precision-client-tests.log"))
    records={key:read_json(output/f"{key}-native.json",4*1024*1024) for key in rss.FANG_ROW_PINS}
    for key,(family,revision,revision_tree,fixture) in rss.FANG_ROW_PINS.items():
        record=records[key];strict=output/"strict"/key
        need(record["schema"]=="strict-preboxed-native-1" and record["revision"]==revision
             and record["tree"]==revision_tree and record["role"]==family and record["fixture_sha256"]==fixture
             and record["native_sha256"]==record["verdict_sha256"]==digest(originals[key])
             and record["native_bytes"]==originals[key].stat().st_size and record["no_fallback"] is True
             and record["byte_equal"] is True and record["declared_axiom_ledger"] is False
             and record["fixture_root_to_verdict_bound"] is True and record["full_fang_source_proof_bound"] is True
             and record["full_pinned_std_logic_compiler_bound"] is True
             and record["strict_graph_controls"]==list(rss.strict_graph.CONTROL_NAMES)
             and record["compiler_sha256"]==rss.RATTLE_COMPILER_SHA256
             and digest(strict/"source.json")==record["manifest_sha256"]
             and digest(strict/"graph.json")==record["exact_graph_report_sha256"]
             and digest(strict/"projection.json")==record["projection_sha256"]
             and digest(strict/"image.json")==record["image_receipt_sha256"]
             and digest(strict/"verdict.elf")==digest(strict/"published.elf")==record["native_sha256"])
    need(len({r["build_rule_sha256"] for r in records.values()})==1)
    rust=rss.axum_receipt.verify(output,originals["axum"])
    pacer=pc.verify(output/"pacer-source.json",bin_dir,output)
    generators=image_receipt({m:bin_dir/pc.mode_binary_name(m) for m in pc.MODES})
    need(generators["identity"]=={m:pacer["modes"][m]["binary"] for m in pc.MODES}
         and len({tuple(x) for x in (*initial["physical"].values(),*generators["physical"].values())})==6
         and len({v["sha256"] for v in (*initial["identity"].values(),*generators["identity"].values())})==6)
    return {"research":research,"tree":git("rev-parse","HEAD^{tree}"),"parent":PARENT,"parent_tree":PARENT_TREE,
            "run_id":os.environ["GITHUB_RUN_ID"],"run_attempt":os.environ["GITHUB_RUN_ATTEMPT"],
            "runner_image":os.environ["ImageVersion"],"placement":placement,"actual_masks":masks,"host":host,"network":net,
            "original_images":initial,"generators":generators,"pacer":pacer,
            "pacer_receipt_sha256":digest(output/"pacer-source.json"),"native_receipts":records,
            "axum_receipt":rust,"axum_receipt_sha256":digest(output/"axum-receipt.json"),
            "precision_receipt_sha256":digest(output/"precision-client.json")}

def check_copies(bin_dir,context,create=False):
    all_paths=[]
    for rep in (1,2):
        folder=bin_dir/f"pacer-rep-{rep}"
        if create:folder.mkdir()
        for arm in rss.ARMS:
            dest=folder/arm
            source=bin_dir/rss.system(arm)
            if create:shutil.copy2(source,dest)
            need(dest.is_file() and not dest.is_symlink() and not dest.samefile(source))
            need(pc.binary_id(dest)==context["original_images"]["identity"][rss.system(arm)])
            all_paths.append(dest)
    need(len({(p.stat().st_dev,p.stat().st_ino) for p in all_paths})==len(all_paths))
    return {f"{rep}/{arm}":image_receipt({"server":bin_dir/f"pacer-rep-{rep}"/arm}) for rep in (1,2) for arm in rss.ARMS}

def measure(bin_dir,output):
    context=bind_context(bin_dir,output)
    write(output/"pacer-context.json",context)
    copies=check_copies(bin_dir,context,True);write(output/"pacer-copies.json",copies)
    rows=schedule();write(output/"pacer-plan.json",rows)
    start_text=raw(output/"job-start.txt",128).decode("ascii")
    need(re.fullmatch(r"[1-9][0-9]*\n",start_text) is not None)
    start=int(start_text);planned=budget(start,time.monotonic_ns(),rows)
    write(output/"pacer-budget.json",planned)
    (output/"pacer-rows").mkdir()
    outcomes=[]
    for i,item in enumerate(rows):
        now=time.monotonic_ns()
        bound=sum(x["cap_s"]+POLL_ALLOWANCE+KILL_ALLOWANCE for x in rows[i:])+RESERVE
        need(now-start+bound*1_000_000_000<=JOB_LIMIT*1_000_000_000)
        folder=output/"pacer-rows"/row_name(item);folder.mkdir()
        outcome=run_row(bin_dir,folder,item,context["placement"])
        outcomes.append(outcome)
        v=outcome["validation"]["checked"]
        print("qualification",item["index"],item["rate"],item["method"],item["arm"],
              "eligible" if v and v["method_eligible"] else "refused",flush=True)
    need(bind_context(bin_dir,output)==context and check_copies(bin_dir,context)==copies)
    result={"schema":"565-generator-qualification-v1","context_sha256":digest(output/"pacer-context.json"),
            "copies_sha256":digest(output/"pacer-copies.json"),"plan_sha256":digest(output/"pacer-plan.json"),
            "budget_sha256":digest(output/"pacer-budget.json"),"finished_ns":time.monotonic_ns(),
            "rows":outcomes,"qualification":bridge_and_qualification(outcomes)}
    need(result["finished_ns"]-start+RESERVE*1_000_000_000<=JOB_LIMIT*1_000_000_000)
    write(output/"pacer-results.json",result)

def replay(bin_dir,output):
    result=read_json(output/"pacer-results.json",16*1024*1024)
    context=read_json(output/"pacer-context.json",4*1024*1024)
    need(context==bind_context(bin_dir,output))
    copies=read_json(output/"pacer-copies.json",1024*1024);need(copies==check_copies(bin_dir,context))
    plan=read_json(output/"pacer-plan.json",1024*1024);need(plan==schedule())
    b=read_json(output/"pacer-budget.json",1024*1024)
    start=int(raw(output/"job-start.txt",128).decode("ascii"));need(b==budget(start,b["check_ns"],plan))
    need(set(result)=={"schema","context_sha256","copies_sha256","plan_sha256","budget_sha256","finished_ns","rows","qualification"}
         and result["schema"]=="565-generator-qualification-v1"
         and all(result[k]==digest(output/n) for k,n in (("context_sha256","pacer-context.json"),("copies_sha256","pacer-copies.json"),
                   ("plan_sha256","pacer-plan.json"),("budget_sha256","pacer-budget.json"))))
    actual=[]
    previous=b["check_ns"]
    for i,item in enumerate(plan):
        folder=output/"pacer-rows"/row_name(item)
        rec=read_json(folder/"supervisor.json",4*1024*1024)
        need(set(rec)=={"item","images","start_ns","finish_ns","wall_ns","timed_out","exit_code","wall_ok","raw","supervisor_log_sha256","row_receipt_sha256","validation","network_before","network_after"}
             and rec["network_before"]==rec["network_after"]==context["network"]["process"]
             and rec["item"]==item and rec["images"]==image_receipt(files_for(bin_dir,item))
             and rec["raw"]==inventory(folder,item) and rec["supervisor_log_sha256"]==sha(raw(folder/"supervisor.log",MAX_LOG_BYTES,empty=True))
             and type(rec["start_ns"]) is int and type(rec["finish_ns"]) is int
             and previous<=rec["start_ns"]<rec["finish_ns"]
             and type(rec["wall_ns"]) is int and rec["wall_ns"]==rec["finish_ns"]-rec["start_ns"]
             and type(rec["timed_out"]) is bool and type(rec["exit_code"]) is int and type(rec["wall_ok"]) is bool
             and rec["wall_ok"]==(0<rec["wall_ns"]<=(item["cap_s"]+POLL_ALLOWANCE)*1_000_000_000))
        remaining=sum(x["cap_s"]+POLL_ALLOWANCE+KILL_ALLOWANCE for x in plan[i:])+RESERVE
        need(rec["start_ns"]-start+remaining*1_000_000_000<=JOB_LIMIT*1_000_000_000
             and rec["wall_ns"]<=(item["cap_s"]+POLL_ALLOWANCE+KILL_ALLOWANCE)*1_000_000_000)
        path=folder/"row.json"
        need(rec["row_receipt_sha256"]==(digest(path) if path.exists() else None))
        if not rec["timed_out"] and rec["exit_code"]==0 and rec["wall_ok"]:
            row=read_json(path,4*1024*1024)
            need(set(row)=={"item","images","row","raw","validation","network"}
                 and row["item"]==item and row["images"]==rec["images"] and row["raw"]==rec["raw"]
                 and row["validation"]==row_with_network(row["row"],folder,item,context["placement"],row["network"],context["network"]["process"])
                 and row["validation"]==rec["validation"])
        else:need(rec["validation"]=={"checked":None,"invalid":"supervisor-timeout-or-wall-cap-or-exit"})
        actual.append(rec);previous=rec["finish_ns"]
    need(set(p.name for p in (output/"pacer-rows").iterdir())=={row_name(x) for x in plan})
    need(result["rows"]==actual and result["qualification"]==bridge_and_qualification(actual)
         and type(result["finished_ns"]) is int and previous<=result["finished_ns"]
         and result["finished_ns"]-start+RESERVE*1_000_000_000<=JOB_LIMIT*1_000_000_000)
    replay_finished=time.monotonic_ns()
    need(result["finished_ns"]<=replay_finished and replay_finished-start+60*1_000_000_000<=JOB_LIMIT*1_000_000_000)
    write(output/"pacer-replay.json",{"status":"complete-exact-raw-method-replay","rows":len(actual),
         "replay_finished_ns":replay_finished,"remaining_upload_reserve_s":60,
         "results_sha256":digest(output/"pacer-results.json"),"server_ranking":False,
         "network":context["network"],"network_preparation_sha256":digest(output/"network-preparation.json"),
         "qualification":result["qualification"]})

def verify_cleanup(output):
    context=read_json(output/"pacer-context.json",4*1024*1024)
    prep=read_json(output/"network-preparation.json",1024*1024)
    cleanup=read_json(output/"network-cleanup.json",1024*1024)
    replayed=read_json(output/"pacer-replay.json",4*1024*1024)
    result=read_json(output/"pacer-results.json",16*1024*1024)
    network=context["network"]
    need(network["network_preparation_sha256"]==digest(output/"network-preparation.json")
         and prep["init_cgroup_ns"]==context["host"]["init_cgroup_ns"]
         and result["schema"]=="565-generator-qualification-v1"
         and result["context_sha256"]==digest(output/"pacer-context.json")
         and replayed["qualification"]==result["qualification"]
         and replayed["network"]==network and replayed["network_preparation_sha256"]==network["network_preparation_sha256"]
         and replayed["status"]=="complete-exact-raw-method-replay" and replayed["rows"]==EXPECTED
         and replayed["server_ranking"] is False
         and replayed["results_sha256"]==digest(output/"pacer-results.json")
         and context["research"]==os.environ["GITHUB_SHA"] and context["run_id"]==os.environ["GITHUB_RUN_ID"]
         and context["run_attempt"]==os.environ["GITHUB_RUN_ATTEMPT"])
    path=Path("/run/netns")/NETNS_NAME
    current=os.readlink("/proc/self/ns/net")
    try:path.lstat()
    except FileNotFoundError:absent=True
    else:absent=False
    clean_namespace(prep,cleanup,network,current,absent,context["research"],context["run_id"],context["run_attempt"])
    write(output/"pacer-cleanup-verified.json",{"status":"complete-exact-isolation-cleanup-replay",
         "network":network,"outside_current_namespace":current,"named_namespace_absent":absent,
         "preparation_sha256":digest(output/"network-preparation.json"),"cleanup_sha256":digest(output/"network-cleanup.json"),
         "pacer_replay_sha256":digest(output/"pacer-replay.json"),"server_ranking":False})

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command",choices=("measure","replay","row","verify-cleanup"))
    parser.add_argument("--bin-dir",type=Path,required=True);parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--index",type=int);parser.add_argument("--placement")
    a=parser.parse_args();bin_dir=a.bin_dir.resolve();output=a.output.resolve()
    if a.command=="row":
        need(a.index is not None and 0<=a.index<EXPECTED and a.placement is not None)
        need(output.name==row_name(schedule()[a.index]))
        row_main(bin_dir,output,schedule()[a.index],json.loads(a.placement));return
    need(a.index is None and a.placement is None)
    if a.command=="measure":measure(bin_dir,output)
    elif a.command=="replay":replay(bin_dir,output)
    else:verify_cleanup(output)

if __name__=="__main__":main()
