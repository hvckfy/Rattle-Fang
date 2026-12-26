"""Hosted exact paired first-slice JSON validation experiment (not a merge gate)."""
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import re
import resource
import statistics
import subprocess
import sys
import time
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent))
sys.path.insert(0,str(HERE))
import run
import native_gate as ng
from strict_build_inputs import canonical_json,exact_json,digest,require,write_new

CELLS=(
 ("empty","validate-text",2,"ascii"),("one","validate-text",3,"ascii"),("two","validate-text",4,"ascii"),
 ("ascii-8k","validate-text",8192,"ascii"),("utf8-8k","validate-text",8192,"utf8"),
 ("escaped-8k","validate-text",8192,"escaped"),("ascii-64k","validate-text",65536,"ascii"),
 ("noop-64k","noop-body",65536,"ascii"),("ordinary-json","json",0,"get"),("ordinary-plaintext","plaintext",0,"get"))
ARMS=("base-1","head-1","base-2","head-2")
SQUARE=((0,1,3,2),(1,2,0,3),(2,3,1,0),(3,0,2,1))
CLIENTS=16
BATCH=64
REPS=8
MIN_TICKS=200
MAX_COUNT=CLIENTS*16384
MAX_SECONDS=45
MAX_RATE=12000
MAX_BODY_RATE=128*1024*1024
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
    write_new(output, canonical_json({
        "schema": "fang-564-host-v1", "cpu_model": models[0], "cpu_affinity": cpus,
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

def calibrate_count(cell):
    return 32768 if cell[2]<512 else 8192 if cell[2]<65536 else 4096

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

def phase(port,cell,request,response,count,rate,path,pid,client,placement,environment):
    label,route,_,pattern=cell
    command=["taskset","-c",",".join(map(str,placement["client"])),str(client),
             "-port",str(port),"-clients",str(CLIENTS),"-requests",str(count//CLIENTS),"-batch",str(BATCH),"-rate",str(rate)]
    if pattern=="get":
        command+=["-workload",route]
    else:
        command+=["-workload","json-profile","-profile-path","/"+route,
                  "-profile-request",str(request),"-profile-response",str(response)]
    before=run.cpu_snapshot(pid);tcp_before=run.tcp_snapshot()
    with (path.with_suffix(".json")).open("xb") as out,(path.with_suffix(".stderr.log")).open("xb") as err:
        proc=subprocess.run(command,stdout=out,stderr=err,env=environment,timeout=MAX_SECONDS+30)
    after=run.cpu_snapshot(pid);tcp_after=run.tcp_snapshot()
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
    flags=(list(result["load"]["client_limits"]) if rate else [])+(["tcp-noise"] if any(delta.values()) else [])
    if rate and ticks<MIN_TICKS: flags.append("cpu-below-resolution")
    return {**result,"rate":rate,"flags":flags,"server_cpu_ticks":ticks,"tick_hz":HZ,
            "cpu_before":before,"cpu_after":after,"tcp_before":tcp_before,"tcp_after":tcp_after,"tcp_delta":delta,
            "server_cpu_us_per_request":ticks/HZ*1e6/count,"raw_sha256":digest(path.with_suffix(".json").read_bytes())["sha256"],
            "eligible":not flags and (not rate or result["load"]["rate_met"] is True)}

def sample(cell,part,rep,arm,count,rate,root,placement,environment):
    label,route,_,pattern=cell
    logs=root/"output"/"samples"/label/f"{part}-{rep}-{arm}"
    logs.mkdir(parents=True)
    data,response=payload(cell)
    request=logs/"request.bin";response_path=logs/"response.bin"
    write_new(request,data);write_new(response_path,response)
    binary=root/"bin"/arm.split("-")[0]
    client=root/"bin"/"client"
    row={"cell":label,"part":part,"rep":rep,"arm":arm,"count":count,"offered_rate":rate,
         "request":digest(data),"response":digest(response),"binary":digest(binary.read_bytes()),
         "client":digest(client.read_bytes()),"logs":str(logs.relative_to(root/"output"))}
    with (logs/"server.stdout.log").open("xb") as stdout,(logs/"server.stderr.log").open("xb") as stderr:
        server=subprocess.Popen(["taskset","-c",",".join(map(str,placement["server"])),str(binary)],
                                stdin=subprocess.PIPE,stdout=stdout,stderr=stderr,env=environment)
        try:
            port=run.await_port(server,logs/"server.stdout.log")
            require(sorted(os.sched_getaffinity(server.pid))==placement["server"],"server affinity detached")
            # Warmup is an unpaced workload with exact response validation;
            # CPU counters are retained, but do not enter measured deltas.
            row["warmup"]=phase(port,cell,request,response_path,1024,0,logs/"warmup",server.pid,client,placement,environment)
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
    write_new(logs/"row.json",canonical_json(row))
    print(label,part,rep,arm,"eligible" if eligible(row) else "not-eligible",flush=True)
    return row

def eligible(row):
    return "refused" not in row and row.get("server_exit")==0 and row.get("measured",{}).get("eligible") is True

def choose(cell,rows):
    require(len(rows)==6 and all(eligible(r) for r in rows),"calibration invalid")
    body=cell[2]
    rate=max(1,min(math.floor(.5*min(r["measured"]["rps"] for r in rows)),MAX_RATE,MAX_BODY_RATE//max(body,1)))
    # Exact predeclared count from the most conservative measured CPU
    # tick rate (subtract one tick for resolution), plus >=4 offered seconds.
    lower=min(max(1,r["measured"]["server_cpu_ticks"]-1)/r["count"] for r in rows)
    need_count=CLIENTS*math.ceil(max(4*rate,220/lower)/CLIENTS)
    require(need_count<=MAX_COUNT and need_count/rate<=MAX_SECONDS,"CPU budget cannot qualify within fixed bound")
    return rate,need_count

def interval(values):
    require(len(values)==REPS and all(math.isfinite(v) for v in values),"incomplete paired repetitions")
    avg=statistics.mean(values)
    d=2.365*statistics.stdev(values)/math.sqrt(REPS)
    return {"n":REPS,"percent":100*math.expm1(avg),"low":100*math.expm1(avg-d),"high":100*math.expm1(avg+d)}

def analyze(rows):
    by={(r["rep"],r["arm"]):r for r in rows}
    if len(rows)!=REPS*4 or set(by)!={(rep,arm) for rep in range(1,REPS+1) for arm in ARMS}:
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
            and pair["head_count"]==pair["base_count"]+2,"missing actual paired native gate")
    for arm in ("base","head"):
        raw=(output/("native-"+arm)/"receipt.json").read_bytes()
        require(pair[arm]==digest(raw),"detached actual native receipt")
        receipt=read_raw(output/("strict-"+arm+"-native.json"))
        require(receipt["revision"]==ng.REVISIONS[arm] and receipt["tree"]==ng.TREES[arm]
                and receipt["role"]=="json-validation" and receipt["no_fallback"] is True
                and receipt["full_fang_source_proof_bound"] is True
                and receipt["native_sha256"]==digest((root/"bin"/arm).read_bytes())["sha256"],
                "detached strict proof-bound benchmark image")
    (output/"samples").mkdir()
    environment=dict(os.environ,GOMAXPROCS="2")
    results={}
    for cell in CELLS:
        calibration=[]
        for rep in range(1,4):
            for arm in (("base-1","head-1") if rep%2 else ("head-1","base-1")):
                calibration.append(sample(cell,"calibration",rep,arm,calibrate_count(cell),0,root,placement,environment))
        try: rate,count=choose(cell,calibration)
        except ValueError:
            results[cell[0]]={"status":"calibration-or-cpu-budget-refused","calibration":calibration};continue
        qualification=[sample(cell,"qualification",rep,arm,count,rate,root,placement,environment)
                       for rep in range(1,3) for arm in (("base-1","base-2") if rep%2 else ("base-2","base-1"))]
        if all(eligible(r) for r in qualification):
            rows=[sample(cell,"matched",rep,ARMS[i],count,rate,root,placement,environment)
                  for rep in range(1,REPS+1) for i in SQUARE[(rep-1)%4]]
            contrast=analyze(rows)
        else:
            rows=[];contrast={"status":"qualification-refused","samples":0}
        results[cell[0]]={"offered_rate":rate,"count":count,"calibration":calibration,
                           "qualification":qualification,"matched":rows,**contrast}
    report={"schema":"fang-564-first-slice-v1","run_id":os.environ["GITHUB_RUN_ID"],"research_commit":os.environ["GITHUB_SHA"],
            "base":ng.BASE,"head":ng.HEAD,"placement":placement,"cells":results,
            "scope":"first-slice fixed-rate validation, no capacity/large-input or full merge claim",
            "expected_cells":len(CELLS),"all_cells_clean":len(results)==len(CELLS) and all(v["status"]=="measured-review-required" for v in results.values())}
    write_new(output/"report.json",canonical_json(report))
    require(report["all_cells_clean"],"some cells not qualified or nonclean; all collected raw retained")

if __name__=="__main__":
    main()
