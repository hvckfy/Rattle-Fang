"""Hosted exact current-base lower-rate isolated short and ordinary controls (not a merge gate)."""
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import re
import resource
import shutil
import statistics
import subprocess
import sys
import time
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent))
sys.path.insert(0,str(HERE))
import run
import native_gate as ng
import verify_owner as vo
import exchange_proof as ep
from strict_build_inputs import canonical_json,exact_json,digest,require,write_new

# Exact original lower-rate groups, now with actual V1.1 isolated-network observation.
GROUPS={
 "short":(
     (("empty","validate-text",2,"ascii"),("one","validate-text",3,"ascii"),("two","validate-text",4,"ascii")),
     {"empty":(4096,196608),"one":(4096,196608),"two":(4096,196608)},
     5760,23592960),
 "ordinary":(
     (("ordinary-json","json",0,"get"),("ordinary-plaintext","plaintext",0,"get")),
     {"ordinary-json":(4096,262144),"ordinary-plaintext":(4096,262144)},
     5120,20971520)}
GROUP=os.environ.get("FANG_CONTROL_GROUP")
require(GROUP in GROUPS,"unapproved exact control group")
CELLS,PLAN,TOTAL_OFFERED_SECONDS,TOTAL_TIMED_REQUESTS=GROUPS[GROUP]
PRIOR_RUN="51962474223"
PRIOR_ARTIFACT="17919810701"
PRIOR_ARTIFACT_SHA256="0685b47179acf7710f320392bbaac8420fdce92f7209f92277f9c454f2acc63e"
LOWER_RUN="51968992045"
LOWER_ARTIFACTS={
 "short":{"id":"17926240100","sha256":"b97fc451e50e526db09b1bf333a445f2855109769a75fb8d38b2d69946387e8c"},
 "ordinary":{"id":"17925992028","sha256":"f81af2c12be152bb741571d5a43e6b42d2e07e662abbc095cb6f02893033f874"}}
CLEAN_64K_RUN="51975313533"
CLEAN_64K_ARTIFACT="17926876604"
CLEAN_64K_SHA256="539e8cbdecd9293f9a3e3549254e9cb1931712629689793eb063746174e482c8"
NETNS_NAMES={"short":"fang-564-repin-short-v1","ordinary":"fang-564-repin-ordinary-v1"}
NETNS_NAME=NETNS_NAMES[GROUP]
JOB_LIMIT=180*60
PER_ROW_OVERHEAD=12
RESERVE=600
PRIOR_IMAGES={
 "base":{"bytes":553560,"sha256":"65ea06e5f49691491fa3be9940561251e66bee05572f87c344bcb5a4fa1a981e"},
 "head":{"bytes":557712,"sha256":"ccc6d91abe4ca1a559e6c74212f51e284b4685a25b09b945e80ebce189166b2f"},
 "client":{"bytes":5970715,"sha256":"ce5b63a10390efd554b169ef09afc1430472adfb6fd7d585adc60058e1f97c7a"}}

ARMS=("base-1","head-1","base-2","head-2")
SQUARE=((0,1,3,2),(1,2,0,3),(2,3,1,0),(3,0,2,1))
CLIENTS=16
BATCH=64
REPS=8
MIN_TICKS=200
MAX_COUNT=CLIENTS*16384
MAX_SECONDS=90
MAX_RATE=4096
MAX_BODY_RATE=128*1024*1024
QUAL_REPS=2
WARM_SECONDS=1
HZ=os.sysconf("SC_CLK_TCK")
def effective_quota(root, group, logical_cpus):
    require(type(logical_cpus) is int and logical_cpus > 0
            and type(group) is str and group.startswith("/")
            and (group == "/" or all(p not in ("", ".", "..") for p in group.split("/")[1:]))
            and root.is_dir() and not root.is_symlink(),
            "invalid unified CPU quota root, group or affinity")
    # Linux cgroup v2 defines cpu.max only for non-root cgroups. The
    # caller has checked that this is the actual unified mount root, in
    # the host init cgroup namespace, not a subtree projected as "/".
    root_limit = root / "cpu.max"
    try:
        root_limit.lstat()
    except FileNotFoundError:
        pass
    else:
        raise ValueError("unexpected cpu.max at actual cgroup v2 root")
    chain = [{"path": "/", "cpu_max": None, "scope": "v2-root-unlimited"}]
    capacity = float(logical_cpus)
    path = Path(group)
    ancestors = [*reversed(path.parents[:-1]), path] if path != Path("/") else []
    for ancestor in ancestors:
        location = root / str(ancestor).lstrip("/")
        limit_path = location / "cpu.max"
        require(location.is_dir() and not location.is_symlink()
                and limit_path.is_file() and not limit_path.is_symlink(),
                "missing actual non-root cgroup CPU quota metadata")
        limit = limit_path.read_text(encoding="ascii").strip()
        match = re.fullmatch(r"(max|[1-9][0-9]*) ([1-9][0-9]*)", limit)
        require(match is not None, "malformed actual non-root cgroup CPU quota")
        if match[1] != "max":
            capacity = min(capacity, int(match[1]) / int(match[2]))
        chain.append({"path": str(ancestor), "cpu_max": limit, "scope": "v2-non-root"})
    require(math.isfinite(capacity) and capacity >= 4, "invalid effective CPU quota")
    return capacity, chain


def validate_network(initial, expected, current, links, routes4, routes6, uid, gid, credentials, capabilities):
    # All observations are from the same inherited private loopback-only
    # network namespace, not host-wide TCP accounting.
    require(all(type(v) is str and re.fullmatch(r"net:\[[1-9][0-9]*\]",v) is not None
                for v in (initial,expected,current))
            and current==expected and current!=initial,
            "wrong exact isolated network namespace identity")
    require(type(links) is list and len(links)==1 and type(links[0]) is dict
            and links[0].get("ifname")=="lo" and type(links[0].get("flags")) is list
            and all(type(v) is str for v in links[0]["flags"])
            and {"UP","LOOPBACK"}<=set(links[0]["flags"])
            and routes4==[] and routes6==[],
            "unexpected interface or nonlocal route in research network namespace")
    require(type(uid) is int and uid>0 and type(gid) is int and gid>0
            and type(credentials) is tuple and len(credentials)==4
            and all(type(v) is int for v in credentials) and credentials==(uid,uid,gid,gid)
            and type(capabilities) is dict and set(capabilities)=={"CapPrm","CapEff","CapAmb"}
            and all(v=="0000000000000000" for v in capabilities.values()),
            "research network process is not the expected unprivileged runner")
    return {"network_namespace":current,"init_network_namespace":initial,
            "loopback_only":True,"network_namespace_name":NETNS_NAME,
            "runner_uid":uid,"runner_gid":gid,"no_permitted_effective_ambient_caps":True}


def network_observation(output, init_cgroup_ns):
    initial=os.environ["FANG_RESEARCH_INIT_NET_NS"]
    expected=os.environ["FANG_RESEARCH_EXPECT_NET_NS"]
    uid_text=os.environ["FANG_RESEARCH_UID"];gid_text=os.environ["FANG_RESEARCH_GID"]
    require(all(re.fullmatch(r"[1-9][0-9]*",v) is not None for v in (uid_text,gid_text)),
            "wrong exact runner identity")
    uid,gid=int(uid_text),int(gid_text)
    pairs=re.findall(r"(?m)^(CapPrm|CapEff|CapAmb):[ \t]+([0-9a-f]{16})$",Path("/proc/self/status").read_text())
    require(len(pairs)==len({k for k,_ in pairs})==3,"missing exact process capability metadata")
    current=os.readlink("/proc/self/ns/net")
    links=exact_json(subprocess.check_output(["ip","-j","link","show"],timeout=10))
    routes4=exact_json(subprocess.check_output(["ip","-4","-j","route","show"],timeout=10))
    routes6=exact_json(subprocess.check_output(["ip","-6","-j","route","show"],timeout=10))
    network=validate_network(initial,expected,current,links,routes4,routes6,uid,gid,
                             (os.getuid(),os.geteuid(),os.getgid(),os.getegid()),dict(pairs))
    prep_path=output.parent/"network-preparation.json"
    preparation=read_raw(prep_path)
    require(preparation=={"schema":"fang-564-network-preparation-v1.1",
                  "research_commit":os.environ["GITHUB_SHA"],"run_id":os.environ["GITHUB_RUN_ID"],
                  "attempt":os.environ["GITHUB_RUN_ATTEMPT"],"namespace_name":NETNS_NAME,
                  "init_cgroup_ns":init_cgroup_ns,"init_network_namespace":initial,
                  "network_namespace":expected,"uid":uid,"gid":gid,"prepared":True}
            and type(preparation["uid"]) is int and type(preparation["gid"]) is int
            and preparation["prepared"] is True,
            "detached exact isolated network preparation receipt")
    return {**network,"network_preparation_sha256":digest(prep_path.read_bytes())["sha256"]}


def bound_network(pid):
    current=os.readlink("/proc/self/ns/net")
    require(current==os.environ["FANG_RESEARCH_EXPECT_NET_NS"]
            and current!=os.environ["FANG_RESEARCH_INIT_NET_NS"]
            and os.readlink(f"/proc/{pid}/ns/net")==current,
            "actual server or measuring parent left the isolated network namespace")
    return current


def host(output):
    cpus = sorted(os.sched_getaffinity(0))
    require(len(cpus)==4, "invalid actual shared affinity")
    sysroot = Path("/sys/devices/system/cpu")
    topology = {str(cpu): {name: (sysroot / f"cpu{cpu}/topology" / name).read_text().strip()
                           for name in ("physical_package_id", "core_id", "thread_siblings_list")}
                for cpu in cpus}
    group = Path("/proc/self/cgroup").read_text()
    groups = [line[3:] for line in group.splitlines() if line.startswith("0::")]
    require(len(groups) == 1 and groups[0].startswith("/") and
            all(p not in ("", ".", "..") for p in groups[0].split("/")[1:] if groups[0] != "/"),
            "missing actual canonical unified control group")
    mount = [line for line in Path("/proc/self/mountinfo").read_text().splitlines()
             if " - cgroup2 " in line and line.split()[4] == "/sys/fs/cgroup"]
    require(len(mount) == 1 and mount[0].split()[3] == "/", "unknown cgroup2 mount root")
    init = os.environ["FANG_RESEARCH_INIT_CGROUP_NS"]
    current = os.readlink("/proc/self/ns/cgroup")
    require(re.fullmatch(r"cgroup:\[[1-9][0-9]*\]", init) is not None
            and init == current, "cannot observe ancestor capacity outside host cgroup namespace")
    capacity, quota = effective_quota(Path("/sys/fs/cgroup"), groups[0], len(cpus))
    models = [line.split(":", 1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
              if line.startswith("model name")]
    require(models and len(set(models)) == 1 and capacity > 0, "missing homogeneous processor/capacity identity")
    network=network_observation(output,init)
    write_new(output, canonical_json({
        **network,
        "schema": "fang-564-host-v1.1", "cpu_model": models[0], "cpu_affinity": cpus,
        "topology": topology, "effective_cpu_capacity": capacity, "cgroup": group,
        "cgroup_mount": mount[0], "quota_chain": quota, "cgroup_ns": current, "init_cgroup_ns": init,
        "runner_image": os.environ.get("ImageVersion"), "uname": platform.uname()._asdict(),
        "open_file_limit": resource.getrlimit(resource.RLIMIT_NOFILE)[0],
        "shared_unpaced": False, "fixed_rate_flags_applicable": True}))



def payload(cell):
    label,route,size,pattern=cell
    if pattern=="get":
        require(size==0 and route in ("json","plaintext"),"wrong stock GET cell")
        return b"", b'{"message":"Hello, World!"}' if route=="json" else b"Hello, World!"
    block={"ascii":b"x","utf8":"é€/😃".encode(),"escaped":b'\\u0001\\"\\\\x'}[pattern]
    n,remainder=divmod(size-2,len(block))
    raw=b'"'+block*n+b"x"*remainder+b'"'
    value=json.loads(raw)
    require(type(value) is str and json.dumps(value,ensure_ascii=False,separators=(",",":")).encode()==raw
            and len(raw)==size,"wrong exact independent JSON payload")
    return raw,b"ok"

def exact_plan(group):
    require(group in GROUPS,"unapproved exact control group")
    cells,plan,total_seconds,total_requests=GROUPS[group]
    require(set(plan)=={cell[0] for cell in cells},"wrong fixed cell roster")
    for cell in cells:
        rate,count=plan[cell[0]]
        require(type(rate) is int and type(count) is int and rate==MAX_RATE
                and 0<count<=MAX_COUNT and count%CLIENTS==0
                and 4<=count/rate<=MAX_SECONDS and rate*cell[2]<=MAX_BODY_RATE
                and rate*WARM_SECONDS%CLIENTS==0,"wrong fixed count/rate budget")
    arms=(QUAL_REPS+REPS)*len(ARMS)
    offered=sum(arms*count/rate for rate,count in plan.values())
    requests=sum(arms*count for _,count in plan.values())
    require(offered==total_seconds and requests==total_requests,
            "wrong exact complete preregistered work budget")
    return offered,requests

def budget_values(group,start,checked,stage):
    require(group in GROUPS and type(start) is int and type(checked) is int and 0<start<=checked
            and stage in ("qualification","comparison"),"wrong exact prospective budget inputs")
    exact_plan(group)
    cells,plan,_,_=GROUPS[group]
    # Prospective complete clean-schedule allowance, not a worst-case timeout
    # promise. Retain the existing per-process timeouts and 180m job cap.
    # An eligible paced phase achieves at least 99% of its offered rate.
    reps=(QUAL_REPS+REPS) if stage=="qualification" else REPS
    rows_per_cell=reps*len(ARMS)
    warm_allowance=(WARM_SECONDS*100+98)//99
    seconds=sum(rows_per_cell*((count*100+rate*99-1)//(rate*99)+warm_allowance+PER_ROW_OVERHEAD)
                for rate,count in plan.values())+RESERVE
    elapsed=checked-start
    return {"schema":"fang-564-current-base-budget-v1","group":group,"stage":stage,
            "elapsed_ns":elapsed,"job_start_ns":start,"check_ns":checked,
            "expected_remaining_rows":rows_per_cell*len(cells),"remaining_clean_allowance_s":seconds,
            "per_row_overhead_s":PER_ROW_OVERHEAD,"reserve_s":RESERVE,"job_limit_s":JOB_LIMIT,
            "fits":0<=elapsed<JOB_LIMIT*1_000_000_000 and elapsed+seconds*1_000_000_000<=JOB_LIMIT*1_000_000_000}

def check_budget(output,stage):
    raw=(output/"job-start.txt").read_bytes()
    require(re.fullmatch(rb"[1-9][0-9]*\n",raw) is not None,"missing exact monotonic job start")
    row=budget_values(GROUP,int(raw),time.monotonic_ns(),stage)
    write_new(output/("budget-before-"+stage+".json"),canonical_json(row))
    require(row["fits"],"insufficient remaining bounded hosted budget for complete fixed group")


def image_identity(path):
    require(path.is_file() and not path.is_symlink(),"missing/aliased measured image")
    return digest(path.read_bytes())

def physical_identity(path):
    stat=path.stat()
    return [stat.st_dev,stat.st_ino]

def read_raw(path):
    require(path.is_file() and not path.is_symlink() and 0<path.stat().st_size<=64*1024*1024,"unbounded client raw output")
    return exact_json(path.read_bytes())

def raw_metrics(raw,code,rate,count):
    lat=raw["latency_ns"]
    require(raw["errors"] is None or type(raw["errors"]) is list,"malformed raw error roster")
    err=raw["errors"] or []
    connections=run.rated_connections(CLIENTS,count//CLIENTS,BATCH) if rate else CLIENTS*math.ceil(count/CLIENTS/BATCH)
    require(code==0 and not err and not raw.get("heartbeat_error") and len(lat)==count
            and all(type(t) is int and t>0 for t in lat) and raw["connections"]==connections
            and type(raw["elapsed_ns"]) is int and raw["elapsed_ns"]>0
            and type(raw["cpu_ns"]) is int and raw["cpu_ns"]>0,"invalid request accounting or missing CPU")
    require(not raw.get("workers") and not raw.get("fast_latency_ns") and not raw.get("wait_latency_ns"),
            "unexpected diagnostic trace/classes")
    if rate:
        parts=[raw[name] for name in ("blocked_ns","late_ns","dial_ns")]
        require(all(len(l)==count and all(type(v) is int and v>=0 for v in l) for l in parts)
                and all(a>=b+c+d for a,b,c,d in zip(lat,*parts))
                and sum(v>0 for v in parts[2])==connections-CLIENTS,"wrong actual fixed-rate time partition")
        load=run.rate_metrics(raw,rate,2)
    else:
        require(not any(k in raw for k in ("blocked_ns","late_ns","dial_ns","heartbeat_ns","heartbeat_expirations","heartbeat_error")),
                "unexpected fixed-rate counters for calibration/warmup")
        load=None
    ordered=sorted(lat)
    return {"rps":count*1e9/raw["elapsed_ns"],"client_cpu_us_per_request":raw["cpu_ns"]/1000/count,
            "metrics_count":count,"connections":connections,"load":load,
            **{f"p{q}_ms":ordered[math.ceil(q*count/100)-1]/1e6 for q in (50,95,99,99.9)}}

def phase_flags(load,ticks,delta,phase_name):
    require(phase_name in ("warmup","measured") and type(ticks) is int and ticks>=0,
            "wrong exact phase CPU role")
    flags=list(load["client_limits"])+(["tcp-noise"] if any(delta.values()) else [])
    if phase_name=="measured" and ticks<MIN_TICKS: flags.append("cpu-below-resolution")
    return flags

def phase(port,cell,request,response,count,rate,path,pid,client,placement,environment):
    require(type(rate) is int and rate>0 and path.name in ("warmup","measured"),
            "wrong exact paced phase")
    label,route,_,pattern=cell
    command=["taskset","-c",",".join(map(str,placement["client"])),str(client),
             "-port",str(port),"-clients",str(CLIENTS),"-requests",str(count//CLIENTS),"-batch",str(BATCH),"-rate",str(rate)]
    if pattern=="get":
        command+=["-workload",route]
    else:
        command+=["-workload","json-profile","-profile-path","/"+route,
                  "-profile-request",str(request),"-profile-response",str(response)]
    tcp_scope=bound_network(pid)
    before=run.cpu_snapshot(pid);tcp_before=run.tcp_snapshot()
    with (path.with_suffix(".json")).open("xb") as out,(path.with_suffix(".stderr.log")).open("xb") as err:
        proc=subprocess.run(command,stdout=out,stderr=err,env=environment,timeout=math.ceil(count/rate)+30)
    after=run.cpu_snapshot(pid);tcp_after=run.tcp_snapshot()
    require(bound_network(pid)==tcp_scope,"detached exact whole-phase TCP namespace")
    raw=read_raw(path.with_suffix(".json"))
    result=raw_metrics(raw,proc.returncode,rate,count)
    require(not path.with_suffix(".stderr.log").read_bytes() and before and after and (after[0]>=before[0] if path.name=="warmup" else after[0]>before[0])
            and after[1]>before[1],"missing CPU observation or unexpected client stderr")
    ticks=after[0]-before[0]
    counters=("ListenOverflows","ListenDrops","TCPSynRetrans","RetransSegs")
    require(set(tcp_before)==set(tcp_after)==set(counters)
            and all(obj[k]["status"]=="measured" and type(obj[k]["value"]) is int for obj in (tcp_before,tcp_after) for k in counters),
            "missing actual TCP diagnostics")
    delta={k:tcp_after[k]["value"]-tcp_before[k]["value"] for k in counters}
    require(all(v>=0 for v in delta.values()),"TCP counters reset")
    flags=phase_flags(result["load"],ticks,delta,path.name)
    return {**result,"rate":rate,"flags":flags,"server_cpu_ticks":ticks,"tick_hz":HZ,
             "cpu_resolution_required":path.name!="warmup",
            "cpu_before":before,"cpu_after":after,"tcp_before":tcp_before,"tcp_after":tcp_after,"tcp_delta":delta,
             "tcp_network_namespace":tcp_scope,
            "server_cpu_us_per_request":ticks/HZ*1e6/count,"raw_sha256":digest(path.with_suffix(".json").read_bytes())["sha256"],
            "eligible":not flags and (not rate or result["load"]["rate_met"] is True)}

def sample(cell,part,rep,arm,count,rate,root,placement,environment):
    label,route,_,pattern=cell
    logs=root/"output"/"samples"/label/f"{part}-{rep}-{arm}"
    logs.mkdir(parents=True)
    data,response=payload(cell)
    request=logs/"request.bin";response_path=logs/"response.bin"
    write_new(request,data);write_new(response_path,response)
    require(arm in ARMS and part in ("qualification","matched") and PLAN[label]==(rate,count),
            "unplanned sample arm/count/rate")
    binary=root/"bin"/arm
    client=root/"bin"/"client"
    identity={"server":image_identity(binary),"client":image_identity(client)}
    physical={"server":physical_identity(binary),"client":physical_identity(client)}
    require(identity=={"server":PRIOR_IMAGES[arm.split("-")[0]],"client":PRIOR_IMAGES["client"]},
            "sample detached from original exact image")
    row={"cell":label,"part":part,"rep":rep,"arm":arm,"count":count,"offered_rate":rate,
         "request":digest(data),"response":digest(response),"binary":identity["server"],
         "client":identity["client"],"physical_files":physical,"logs":str(logs.relative_to(root/"output"))}
    with (logs/"server.stdout.log").open("xb") as stdout,(logs/"server.stderr.log").open("xb") as stderr:
        server=subprocess.Popen(["taskset","-c",",".join(map(str,placement["server"])),str(binary)],
                                stdin=subprocess.PIPE,stdout=stdout,stderr=stderr,env=environment)
        try:
            port=run.await_port(server,logs/"server.stdout.log")
            require(sorted(os.sched_getaffinity(server.pid))==placement["server"]
                    and physical_identity(Path(f"/proc/{server.pid}/exe"))==physical["server"],
                    "server affinity or actual executable detached")
            row["server_network_namespace"]=bound_network(server.pid)
            # Paced one-second warmup at the same fixed rate. Wire, rate,
            # generator headroom, TCP and CPU observations still required.
            # Only the untimed warmup is exempt from the 200 tick floor.
            row["warmup"]=phase(port,cell,request,response_path,rate*WARM_SECONDS,rate,logs/"warmup",server.pid,client,placement,environment)
            require(row["warmup"]["eligible"],"warmup TCP or request validation failure")
            warmed=run.peak_rss(server.pid)
            row["measured"]=phase(port,cell,request,response_path,count,rate,logs/"measured",server.pid,client,placement,environment)
            peak=run.peak_rss(server.pid)
            require(warmed["status"]==peak["status"]=="measured" and peak["value"]>=warmed["value"]>0,
                    "invalid actual process VmHWM")
            row["warmed_rss_bytes"]=warmed["value"];row["peak_rss_bytes"]=peak["value"]
            row["measured"]["peak_rss_mib"]=peak["value"]/(1<<20)
        except (OSError,ValueError,RuntimeError,KeyError,TypeError,subprocess.SubprocessError) as error:
            row["refused"]=type(error).__name__
        finally:
            server.stdin.close()
            try: status=server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill();status=server.wait(timeout=10);row["refused"]="ShutdownTimeout"
            row["server_exit"]=status
    if status or (logs/"server.stderr.log").read_bytes(): row["refused"]="ServerExitOrStderr"
    require(identity=={"server":image_identity(binary),"client":image_identity(client)}
            and physical=={"server":physical_identity(binary),"client":physical_identity(client)},
            "sample executable changed")
    write_new(logs/"row.json",canonical_json(row))
    print(label,part,rep,arm,"eligible" if eligible(row) else "not-eligible",flush=True)
    return row

def eligible(row):
    return "refused" not in row and row.get("server_exit")==0 and row.get("measured",{}).get("eligible") is True

def qualification_order():
    return [(rep,arm) for rep in range(1,QUAL_REPS+1)
            for arm in (("base-1","base-2","head-1","head-2") if rep%2
                        else ("head-2","head-1","base-2","base-1"))]

def matched_order():
    return [(rep,ARMS[i]) for rep in range(1,REPS+1) for i in SQUARE[(rep-1)%4]]

def qualification_pass(rows,cell):
    rate,count=PLAN[cell[0]]
    require([(r["rep"],r["arm"]) for r in rows]==qualification_order()
            and all(r["part"]=="qualification" and r["cell"]==cell[0]
                    and r["count"]==count and r["offered_rate"]==rate for r in rows),
            "wrong complete qualification identity or order")
    return all(eligible(r) for r in rows)

def interval(values):
    require(len(values)==REPS and all(math.isfinite(v) for v in values),"incomplete paired repetitions")
    avg=statistics.mean(values)
    d=2.365*statistics.stdev(values)/math.sqrt(REPS)
    return {"n":REPS,"percent":100*math.expm1(avg),"low":100*math.expm1(avg-d),"high":100*math.expm1(avg+d)}

def analyze(rows):
    by={(r["rep"],r["arm"]):r for r in rows}
    if (len(rows)!=REPS*4 or [(r["rep"],r["arm"]) for r in rows]!=matched_order()
        or set(by)!={(rep,arm) for rep in range(1,REPS+1) for arm in ARMS}):
        return {"status":"incomplete","samples":len(rows)}
    keys=("rps","server_cpu_us_per_request","client_cpu_us_per_request","p99_ms","p99.9_ms","peak_rss_mib")
    if not all(eligible(r) for r in rows):
        return {"status":"nonclean-no-paired-inference","samples":len(rows)}
    result={"status":"measured-review-required","samples":len(rows),"absolute_medians":{},"contrasts":{}}
    for key in keys:
        result["absolute_medians"][key]={arm:statistics.median(by[rep,arm]["measured"][key] for rep in range(1,REPS+1)) for arm in ARMS}
        contrasts={"head_base":[],"base_copies":[],"head_copies":[]}
        for rep in range(1,REPS+1):
            a,b,c,d=(math.log(by[rep,arm]["measured"][key]) for arm in ARMS)
            contrasts["head_base"].append((b+d-a-c)/2);contrasts["base_copies"].append(c-a);contrasts["head_copies"].append(d-b)
        result["contrasts"][key]={name:interval(v) for name,v in contrasts.items()}
    return result

def main():
    vo.main()
    offered,requests=exact_plan(GROUP)
    root=Path(os.environ["RUNNER_TEMP"])/"564"
    output=root/"output"; host(output/"host.json")
    host_data=read_raw(output/"host.json")
    placement=run.placements(host_data["cpu_affinity"])["split"]
    require(len(placement["server"])==len(placement["client"])==2 and not placement["core_shared_by_sides"],
            "wrong disjoint 2+2 physical placement")
    placement={k:placement[k] for k in ("server","client")}
    # Same-job source/test/binary evidence; no arbitrary binary path.
    test_log=(output/"client-tests.log").read_bytes()
    require(re.fullmatch(rb"ok[ \t]+command-line-arguments[ \t]+[0-9]+(?:\.[0-9]+)?s\n",test_log) is not None,
            "missing exact successful actual Go test receipt")
    raw_hashes=(output/"client.sha256").read_text().splitlines()
    expected_hashes=[digest((HERE/name).read_bytes())["sha256"]+"  "+name
                     for name in ("client.go","client_test.go","profile_test.go")]
    expected_hashes.append(digest((root/"bin"/"client").read_bytes())["sha256"]+"  "+str(root/"bin"/"client"))
    require(raw_hashes==expected_hashes and (root/"bin"/"client").is_file() and not (root/"bin"/"client").is_symlink(),
            "detached exact actual generator source/binary receipt")
    require((output/"native-binaries.sha256").read_text().splitlines()==[
        digest((root/"bin"/name).read_bytes())["sha256"]+"  "+name for name in ("base","head","client")],
        "detached exact actual proof-bound benchmark binary set")
    pair=read_raw(output/"native-pair.json")
    require(pair["research_commit"]==os.environ["GITHUB_SHA"] and pair["run_id"]==os.environ["GITHUB_RUN_ID"]
            and pair["attempt"]=="1" and pair["actual_proofs_no_fallback_zero_axioms"] is True
            and pair["base_count"]==293 and pair["head_count"]==295
            and pair["actual_exchange_both_no_fallback_zero_axioms"] is True,
            "missing actual paired native and exchange gate")
    for arm in ("base","head"):
        raw=(output/("native-"+arm)/"receipt.json").read_bytes()
        require(pair[arm]==digest(raw),"detached actual native receipt")
        n=exact_json(raw)
        count,inventory=ng.NATIVE_ROSTERS[arm]
        require(n["arm"]==arm and n["revision"]==ng.REVISIONS[arm] and n["tree"]==ng.TREES[arm]
                and n["native_inventory_sha256"]==inventory and len(n["names"])==count
                and n["actual_no_fallback"] is True and n["actual_axiom_count"]==0,
                "detached exact current-base native roster and proof receipt")
        ctx={"head":ng.REVISIONS[arm],"tree":ng.TREES[arm],"base":ng.BASE,"arm":arm,
             "run_id":os.environ["GITHUB_RUN_ID"],"research_commit":os.environ["GITHUB_SHA"],
             "attempt":os.environ["GITHUB_RUN_ATTEMPT"]}
        require(ep.replay(output/("native-"+arm),n["exchange"],ctx,
                          (HERE.parent.parent/"tests/exchange.rt").read_bytes())==n["exchange"],
                "detached exact fresh exchange evidence")
        receipt=read_raw(output/("strict-"+arm+"-native.json"))
        require(receipt["revision"]==ng.REVISIONS[arm] and receipt["tree"]==ng.TREES[arm]
                and receipt["role"]=="json-validation" and receipt["no_fallback"] is True
                and receipt["full_fang_source_proof_bound"] is True
                and receipt["native_sha256"]==digest((root/"bin"/arm).read_bytes())["sha256"],
                "detached strict proof-bound benchmark image")
    original={name:image_identity(root/"bin"/name) for name in PRIOR_IMAGES}
    require(original==PRIOR_IMAGES,"fresh strict/native generator differs from prior exact images")
    for arm in ARMS:
        source=root/"bin"/arm.split("-")[0]
        dest=root/"bin"/arm
        require(not dest.exists() and not dest.is_symlink(),"unexpected pre-existing image copy")
        shutil.copy2(source,dest)
        require(not dest.samefile(source) and image_identity(dest)==original[arm.split("-")[0]],
                "physical image copy aliases or differs")
    image_paths={name:root/"bin"/name for name in (*PRIOR_IMAGES,*ARMS)}
    physical={name:physical_identity(path) for name,path in image_paths.items()}
    require(len({tuple(value) for value in physical.values()})==len(physical),
            "recognizable physical image copies alias")
    (output/"samples").mkdir()
    environment={"PATH":"/usr/bin:/bin","GOMAXPROCS":"2","LANG":"C.UTF-8","LC_ALL":"C.UTF-8","TZ":"UTC"}
    results={}
    check_budget(output,"qualification")
    # Predeclare every whole cell of this group. Both images and both physical copies
    # must qualify at the fixed rate before ANY matched samples.
    for cell in CELLS:
        rate,count=PLAN[cell[0]]
        qualification=[sample(cell,"qualification",rep,arm,count,rate,root,placement,environment)
                       for rep,arm in qualification_order()]
        ok=qualification_pass(qualification,cell)
        results[cell[0]]={"offered_rate":rate,"count":count,
                          "qualification":qualification,"matched":[],
                          "status":"qualification-only" if ok else "qualification-refused"}
    qualified=all(v["status"]=="qualification-only" for v in results.values())
    if qualified:
        check_budget(output,"comparison")
        for cell in CELLS:
            rate,count=PLAN[cell[0]]
            rows=[sample(cell,"matched",rep,arm,count,rate,root,placement,environment)
                  for rep,arm in matched_order()]
            require(all(r["cell"]==cell[0] and r["part"]=="matched"
                        and r["count"]==count and r["offered_rate"]==rate for r in rows),
                    "wrong exact matched cell roster")
            results[cell[0]].update(analyze(rows))
            results[cell[0]]["matched"]=rows
    host(output/"host-after.json")
    require(read_raw(output/"host-after.json")==host_data and
            {name:physical_identity(path) for name,path in image_paths.items()}==physical
            and all(image_identity(path)==original[name.split("-")[0]]
                    for name,path in image_paths.items()),"host topology or exact images changed")
    vo.main()
    report={"schema":"fang-564-current-base-isolated-controls-v1","group":GROUP,"run_id":os.environ["GITHUB_RUN_ID"],
            "research_commit":os.environ["GITHUB_SHA"],"base":ng.BASE,"head":ng.HEAD,
            "placement":placement,"cells":results,"planned_offered_seconds":offered,
            "planned_timed_requests":requests,"all_cells_qualification_pass":qualified,
            "prior":{"run":PRIOR_RUN,"artifact":PRIOR_ARTIFACT,"sha256":PRIOR_ARTIFACT_SHA256,
                     "scope":"original refused 10-cell experiment; not pooled or used as measured rows"},
            "lower_refused_prior":{"run":LOWER_RUN,**LOWER_ARTIFACTS[GROUP],
                                    "scope":"original full lower-rate group refused; no complete group inference, never pooled"},
            "clean_64k_prior":{"run":CLEAN_64K_RUN,"artifact":CLEAN_64K_ARTIFACT,
                               "sha256":CLEAN_64K_SHA256,
                               "scope":"exact qualified historical 64KiB ASCII parse/noop only; never pooled"},
            "network_isolation":{k:host_data[k] for k in ("network_namespace","init_network_namespace",
                    "network_namespace_name","loopback_only","runner_uid","runner_gid",
                    "no_permitted_effective_ambient_caps","network_preparation_sha256")},
            "images":original,"physical_files":physical,
            "scope":"current-base whole short-input or two-cell ordinary GET control group only; no capacity, other patterns, canonical ordinary 1% gate or merge claim",
            "expected_cells":len(CELLS),"all_cells_clean":len(results)==len(CELLS)
            and all(v["status"]=="measured-review-required" for v in results.values())}
    write_new(output/"report.json",canonical_json(report))
    require(report["all_cells_clean"],"whole prospective isolated control group refused; all collected raw retained")

if __name__=="__main__":
    main()
