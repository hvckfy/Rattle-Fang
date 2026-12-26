"""Bounded same-host paired exact #131 winner-index research; not a merge gate."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import statistics
import subprocess
import sys
import time

if not sys.flags.isolated or not sys.dont_write_bytecode:
    raise SystemExit("use python3 -I -B")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import check

ARMS=("base-1","indexed-1","base-2","indexed-2")
SQUARE=((0,1,3,2),(1,2,0,3),(2,3,1,0),(3,0,2,1))
CORE=("literal","param","wild","404","405","first","last")
POLICY=("reader","reader-other","callback-error","logged","logged-miss","preflight","preflight-miss")
CELLS=tuple((count,0,case) for count in check.COUNTS for case in CORE)+tuple((200,4,case) for case in POLICY)
SETUPS=tuple((count,layout,mode) for count in check.COUNTS for layout in ("flat","mounted") for mode in ("register-only","build"))
PARENTS={"base":check.ROSTER_BASE,"indexed":check.ROSTER_INDEXED}
PREFIX=check.PREFIX
RUN_LIMIT=30
SETUP_LIMIT=20
WIRE_LIMIT=180
POLL_ALLOWANCE=1
LIMITS={"measure":RUN_LIMIT,"wire":WIRE_LIMIT,"setup":SETUP_LIMIT}
RESERVE=600
JOB_LIMIT=180*60
def require(value, message):
    if not value: raise ValueError(message)


def raw_json(path, limit=128*1024*1024):
    def pairs(items):
        result={}
        for k,v in items:
            require(k not in result,"duplicate JSON key")
            result[k]=v
        return result
    def finite(word):
        val=float(word)
        require(math.isfinite(val),"nonfinite JSON value")
        return val
    def constant(_): raise ValueError("nonfinite JSON constant")
    return json.loads(check.read_limited(path,limit),object_pairs_hook=pairs,parse_float=finite,parse_constant=constant)


def write_new(path, value):
    with path.open("xb") as stream: stream.write(check.json_bytes(value))


def identity(path, limit=256*1024*1024):
    raw=check.read_limited(path,limit)
    return {"bytes":len(raw),"sha256":check.sha(raw)}


def cpu_list(raw):
    return check.cpu_set(raw)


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


def observed_host():
    allowed=sorted(os.sched_getaffinity(0))
    require(len(allowed)==4,"expected four logical CPU runner affinity")
    sysroot=Path("/sys/devices/system/cpu")
    topology={cpu:{key:(sysroot/f"cpu{cpu}"/"topology"/key).read_text().strip()
                   for key in ("physical_package_id","core_id","thread_siblings_list")} for cpu in allowed}
    groups={}
    for cpu,desc in topology.items():
        key=(desc["physical_package_id"],desc["core_id"])
        groups.setdefault(key,set()).add(cpu)
    for group in groups.values():
        require(all(set(cpu_list(topology[c]["thread_siblings_list"]))==group for c in group),
                "incomplete physical sibling allocation")
    selected=allowed[0]
    siblings=set(cpu_list(topology[selected]["thread_siblings_list"]))
    controls=sorted(set(allowed)-siblings)
    require(controls and selected not in controls,"cannot separate host observer from selected physical core")
    group_raw=Path("/proc/self/cgroup").read_text()
    groups=[line[3:] for line in group_raw.splitlines() if line.startswith("0::")]
    mounts=[line for line in Path("/proc/self/mountinfo").read_text().splitlines()
            if " - cgroup2 " in line and line.split()[4]=="/sys/fs/cgroup"]
    require(len(groups)==1 and len(mounts)==1 and mounts[0].split()[3]=="/","missing actual unified host cgroup")
    init=os.environ["FANG_RADIX_INIT_CGROUP_NS"]
    current=os.readlink("/proc/self/ns/cgroup")
    require(re.fullmatch(r"cgroup:\[[1-9][0-9]*\]",init) and init==current,"wrong actual host cgroup namespace")
    capacity,chain=effective_quota(Path("/sys/fs/cgroup"),groups[0],len(allowed))
    require(capacity>=4,"host CPU quota under four logical CPUs")
    models=[line.split(":",1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines() if line.startswith("model name")]
    require(models and len(set(models))==1,"missing homogeneous CPU model")
    return {"allowed":allowed,"topology":{str(k):v for k,v in topology.items()},"selected":selected,
            "control_cpus":controls,"cgroup":group_raw,"quota_chain":chain,"effective_capacity":capacity,
            "cgroup_ns":current,"cpu_model":models[0],"runner_image":os.environ.get("ImageVersion")}


def bind_arms(root, host, replay):
    output=root/"output"
    prepared=raw_json(output/"prepared.json")
    require(prepared["research_commit"]==os.environ["GITHUB_SHA"] and prepared["run_id"]==os.environ["GITHUB_RUN_ID"]
            and prepared["attempt"]==os.environ["GITHUB_RUN_ATTEMPT"],"detached actual research event")
    arms={}
    for label,parent in PARENTS.items():
        arm=output/label
        rec=raw_json(arm/"receipt.json")
        source=raw_json(arm/"source-inventory.json")
        expected=prepared["arms"][label]
        require(rec["head"]==expected["head"] and rec["base"]==parent and rec["compiled_overlay_tree"]==expected["tree"]
                and rec["comparison_arm"]==label and rec["native_only"] is True
                and rec["source_inventory_sha256"]==identity(arm/"source-inventory.json")["sha256"]
                and rec["graph_projection_sha256"]==identity(arm/"selected-graph.json")["sha256"],
                "detached exact proved overlay/source graph")
        native=rec["native"]
        require(native["native_inventory_sha256"]==check.ROSTERS[parent]["full_sha"]
                and native["base_roster_sha256"]==check.ROSTERS[parent]["sha"]
                and native["count"]==check.ROSTERS[parent]["full_count"]
                and native["pinned_cpu"]==host["selected"] and native["host_cpus"]==host["allowed"]
                and native["compiler_materialized"]["configured"]["sha256"]==check.COMPILER_SHA
                and native["compiler_materialized"]["configured"]==native["compiler_materialized"]["setup_bootstrapped"]
                and native["io_executed"] is False,
                "detached actual native roster, pinned compiler or CPU")
        for key in ("primary","verdict","listing","runner","original_wrapper","primary_wrapper","io","io_verdict"):
            file=arm/(key+".bin")
            raw=check.read_limited(file,256*1024*1024,allow_empty=key in ("io","io_verdict"))
            require(native["files"][key]=={"bytes":len(raw),"sha256":check.sha(raw)},"retained physical native file changed")
        primary=check.read_limited(arm/"primary.bin",256*1024*1024)
        require(primary==check.read_limited(arm/"verdict.bin",256*1024*1024),"detached retained proved ELF")
        check.elf64_amd64(primary)
        names=check.pinned_roster(check.read_limited(arm/"listing.bin",1024*1024),parent)
        expected_hashes=[native["files"][k]["sha256"] for k in ("primary","listing","runner")]
        normalized=check.read_limited(arm/"native-normalized.log",4*1024*1024)
        require(check.sha(normalized)==native["normalized_sha256"]
                and check.exact_native_only(normalized,names,expected_hashes,host["allowed"])["native_order"]==native["native_order"],
                "retained fresh native log differs")
        for stage in ("ordinary","exchange"):
            log=check.read_limited(arm/(stage+"-normalized.log"),4*1024*1024)
            require(rec[stage]["uncached"] is True and check.sha(log)==rec[stage]["normalized_sha256"],
                    "detached ordinary or exchange command receipt")
            if stage=="ordinary":
                lines=log.decode("utf-8",errors="strict").splitlines()
                require(rec[stage]["target"]=="//:protocol_test" and rec[stage]["count"]==len(names)
                        and len(lines)==len(names)+1 and lines[-1]==f"{len(names)} passed, 0 failed",
                        "detached retained ordinary native count")
                ran=[]
                for line in lines[:-1]:
                    match=re.fullmatch(r"ok[ \t]+(fang::[A-Za-z0-9_:]+)",line)
                    require(match is not None,"invalid retained ordinary native result")
                    ran.append(match[1])
                require(ran==list(names),"detached retained ordinary ordered manifest")
            else:
                require(rec[stage]["target"]=="//tests:exchange_loopback_test" and rec[stage]["count"]==1
                        and log==b"exited with 0\n","detached retained exchange command output")
        if replay:
            wanted=check.wanted_chains(check.source_roles(source))
            found,_,bindings,_=check.graph_bindings(raw_json(arm/"selected-graph.json"),wanted,check.source_roles(source))
            require(check.gate.scrubbed(found)["chains"]==rec["chains"] and all(native[k]==v for k,v in bindings.items()),
                    "independent retained strict graph replay differs")
        else:
            require(rec["samples"]==[],"native proof run contains timed measurements")
        arms[label]={"head":expected["head"],"tree":expected["tree"],"binary":native["files"]["primary"],"names":names}
    return arms


def setup_release(marker, stage):
    fields=marker.split()
    require(len(fields)==5 and fields[0]=="RADIX_SETUP_"+stage,
            "malformed physical setup stage marker")
    return "RADIX_SETUP_"+stage+"_RELEASE "+" ".join(fields[1:4])


def read_setup_stdout(path):
    require(path.is_file() and not path.is_symlink(),"missing regular setup stdout")
    # A writer may advance the file during this read. Bound the bytes
    # read, rather than relying on an earlier size check.
    with path.open("rb") as stream:
        raw=stream.read(65537)
    require(len(raw)<=65536,"unbounded setup marker output")
    return raw


def setup_phase(raw, observations):
    # A registered witness is admissible only while stdout consists of
    # one exact complete registered marker, with no release byte. The
    # actual source flushes REGISTERED_RELEASE before starting build.
    if "registered" not in observations:
        if b"\n" not in raw: return None
        lines=raw.decode("ascii",errors="strict").splitlines()
        require(len(lines)==1 and raw==((lines[0]+"\n").encode("ascii"))
                and lines[0].startswith("RADIX_SETUP_REGISTERED "),
                "missed exclusive live registered setup stage")
        setup_release(lines[0],"REGISTERED")
        return "registered",lines[0]
    registered=observations["registered"]["marker"]
    prefix=(registered+"\n").encode("ascii")
    require(raw.startswith(prefix),"registered setup marker changed")
    if "done" in observations: return None
    suffix=raw[len(prefix):]
    release=(setup_release(registered,"REGISTERED")+"\n").encode("ascii")
    if len(suffix)<len(release):
        require(release.startswith(suffix),"wrong partial registered release marker")
        return None
    require(suffix.startswith(release),"wrong complete registered release marker")
    suffix=suffix[len(release):]
    if b"\n" not in suffix: return None
    lines=suffix.decode("ascii",errors="strict").splitlines()
    require(len(lines)==1 and suffix==((lines[0]+"\n").encode("ascii"))
            and lines[0].startswith("RADIX_SETUP_DONE "),
            "malformed or missed exclusive live done setup stage")
    require(lines[0].split()[1:4]==registered.split()[1:4],"detached actual done stage")
    setup_release(lines[0],"DONE")
    return "done",lines[0]


def live_primary_identity(pid, executable, selected):
    proc=Path("/proc")/str(pid)
    path=proc/"exe"
    expected=executable.stat()
    actual=path.stat()
    status=(proc/"stat").read_text().rsplit(")",1)[1].split()
    require(len(status)>19 and status[0] not in ("Z","X","x")
            and re.fullmatch(r"[1-9][0-9]*",status[19]) is not None
            and (expected.st_dev,expected.st_ino)==(actual.st_dev,actual.st_ino)
            and sorted(os.sched_getaffinity(pid))==[selected],
            "setup stage not on actual live pinned primary identity")
    return {"pid":pid,"start_ticks":int(status[19]),"executable_device":actual.st_dev,
            "executable_inode":actual.st_ino,"affinity":[selected]}


def capture_setup_phase(proc, executable, rawpath, host, observations, launch_ns):
    raw_before=read_setup_stdout(rawpath)
    target=setup_phase(raw_before,observations)
    if target is None: return
    phase,marker=target
    begin=time.monotonic_ns()-launch_ns
    live_before=live_primary_identity(proc.pid,executable,host["selected"])
    status_text=(Path("/proc")/str(proc.pid)/"status").read_text()
    # Read the exact stdout prefix IMMEDIATELY after /proc/status. The
    # stage prefix must be exact throughout this witness; a newly
    # emitted release byte is a hard refusal, not a later or substituted
    # observation during build or after dropping the retained builder.
    raw_after=read_setup_stdout(rawpath)
    require(raw_after==raw_before,"setup phase advanced during physical memory observation")
    live_after=live_primary_identity(proc.pid,executable,host["selected"])
    end=time.monotonic_ns()-launch_ns
    require(live_before==live_after and 0<begin<end,"changed live primary during setup witness")
    if phase=="done":
        earlier=observations["registered"]
        require(earlier["observation_end_ns"]<begin and earlier["process_identity"]==live_before,
                "done setup observation lacks a genuine earlier live registered witness")
    rss=re.findall(r"^VmRSS:[ \t]+([1-9][0-9]*) kB$",status_text,re.M)
    hwm=re.findall(r"^VmHWM:[ \t]+([1-9][0-9]*) kB$",status_text,re.M)
    require(len(rss)==len(hwm)==1 and int(hwm[0])>=int(rss[0]),"unavailable physical live setup memory")
    observations[phase]={"phase":phase,"marker":marker,"rss_kib":int(rss[0]),"hwm_kib":int(hwm[0]),
                         "affinity":[host["selected"]],"process_identity":live_before,
                         "observation_begin_ns":begin,"observation_end_ns":end,
                         "stdout_before":{"bytes":len(raw_before),"sha256":check.sha(raw_before)},
                         "stdout_after":{"bytes":len(raw_after),"sha256":check.sha(raw_after)}}


def sample_process(root, armdata, arm, ident, env_flags, log, host, limit, setup=False):
    label=arm.rsplit("-",1)[0]
    original=root/"output"/label/"primary.bin"
    raw=check.read_limited(original,256*1024*1024)
    require(identity(original)==armdata[label]["binary"],"actual retained proved primary changed")
    copies=root/"copies"
    copies.mkdir(exist_ok=True,mode=0o700)
    copy=copies/arm
    require(not copy.exists() and not copy.is_symlink(),"stale executable copy")
    with copy.open("xb") as stream: stream.write(raw)
    copy.chmod(0o500)
    require(not copy.samefile(original) and identity(copy)==armdata[label]["binary"],"detached copied proved image")
    log.mkdir(parents=True,mode=0o700)
    rawpath=log/"stdout.log"
    errpath=log/"stderr.log"
    argv=["taskset","-c",str(host["selected"]),str(copy),ident]
    env={"PATH":os.environ["PATH"],"HOME":os.environ["HOME"],"LANG":"C.UTF-8",**env_flags}
    start=time.monotonic_ns()
    phase_observations={}
    exact_exec=False
    timedout=False
    status=None
    usage=None
    try:
        with rawpath.open("xb") as out,errpath.open("xb") as err:
            proc=subprocess.Popen(argv,stdin=subprocess.DEVNULL,stdout=out,stderr=err,env=env)
            while True:
                child,status,usage=os.wait4(proc.pid,os.WNOHANG)
                if child: break
                if time.monotonic_ns()-start>limit*1_000_000_000:
                    timedout=True
                    proc.kill()
                    _,status,usage=os.wait4(proc.pid,0)
                    break
                try:
                    actual=(not exact_exec or setup) and (Path("/proc")/str(proc.pid)/"exe").samefile(copy)
                except (FileNotFoundError,ProcessLookupError):
                    actual=False
                if actual:
                    require(sorted(os.sched_getaffinity(proc.pid))==[host["selected"]],
                            "actual measured primary CPU affinity differs")
                    exact_exec=True
                    if setup:
                        # Once a phase starts being witnessed, disappearance
                        # or marker progression is a hard failure. Never
                        # quietly substitute a later physical observation.
                        capture_setup_phase(proc,copy,rawpath,host,phase_observations,start)
                time.sleep(.005)
            proc.returncode=os.waitstatus_to_exitcode(status)
        require(usage is not None,"missing actual process wait4 usage")
        wall_ns=time.monotonic_ns()-start
        receipt={"arm":arm,"test_id":ident,"flags":env_flags,"binary":armdata[label]["binary"],
                 "cpu":host["selected"],"exact_exec_observed":exact_exec,"exit":proc.returncode,"timeout":timedout,
                 "wall_ns":wall_ns,"limit_s":limit,"poll_allowance_s":POLL_ALLOWANCE,"max_rss_kib":usage.ru_maxrss,
                 "user_cpu_s":usage.ru_utime,"system_cpu_s":usage.ru_stime,"setup_memory":phase_observations,
                 "stdout_sha256":identity(rawpath,4*1024*1024)["sha256"] if rawpath.stat().st_size else None,
                 "stderr_bytes":errpath.stat().st_size}
        write_new(log/"receipt.json",receipt)
        require(exact_exec and not timedout and proc.returncode==50 and receipt["stderr_bytes"]==0
                and receipt["max_rss_kib"]>0 and bounded_wall(receipt,limit),
                "actual bounded primary execution failed; no retry")
        return receipt
    finally:
        if 'proc' in locals() and proc.returncode is None:
            try: proc.kill()
            except ProcessLookupError: pass
            try: _,status,_=os.wait4(proc.pid,0);proc.returncode=os.waitstatus_to_exitcode(status)
            except ChildProcessError: pass
        copy.unlink()


def bounded_wall(receipt,limit):
    return (type(limit) is int and limit in LIMITS.values()
            and type(receipt.get("limit_s")) is int and receipt["limit_s"]==limit
            and type(receipt.get("poll_allowance_s")) is int and receipt["poll_allowance_s"]==POLL_ALLOWANCE
            and type(receipt.get("wall_ns")) is int and
            0<receipt["wall_ns"]<=(limit+POLL_ALLOWANCE)*1_000_000_000)


def verify_process(log,armdata,arm,test,flags,host,limit):
    label=arm.rsplit("-",1)[0]
    receipt=raw_json(log/"receipt.json")
    require(receipt["arm"]==arm and receipt["test_id"]==armdata[label]["names"][test]
            and receipt["flags"]==flags and receipt["binary"]==armdata[label]["binary"]
            and receipt["cpu"]==host["selected"] and receipt["exact_exec_observed"] is True
            and receipt["exit"]==50 and receipt["timeout"] is False and receipt["stderr_bytes"]==0
            and (log/"stderr.log").read_bytes()==b"" and receipt["stdout_sha256"]==identity(log/"stdout.log",4*1024*1024)["sha256"]
            and bounded_wall(receipt,limit)
            and type(receipt["max_rss_kib"]) is int and receipt["max_rss_kib"]>0,
            "detached actual measured process receipt/ELF/affinity")
    return receipt,check.read_limited(log/"stdout.log",4*1024*1024)


def sample_rows(raw,count,depth,case):
    expected=[k for k in check.expected_rows(count) if k[1:3]==(depth,case)]
    lines=raw.decode("ascii",errors="strict").splitlines()
    require(len(lines)==len(expected),"incomplete/extra representative native sample roles")
    rows={}
    for emission,(line,key) in enumerate(zip(lines,expected)):
        words=line.split()
        require(len(words)==11 and words[0]=="ROUTER_SAMPLE","invalid direct timing row")
        n,d,r,ops,warm,nanos,checksum=map(check.decimal,(words[1],words[2],words[6],words[7],words[8],words[9],words[10]))
        actual=n,d,words[3],words[4],words[5],r
        require(actual==key and (ops,warm)==check.budget(count,case,key[4]) and nanos>0,
                "changed actual direct sample order, budget or count")
        rows[key]={"elapsed_ns":nanos,"operations":ops,"warmup":warm,"checksum":checksum,"emission_index":emission}
    selected={}
    for key,row in rows.items():
        _,_,_,layout,mode,rep=key
        status,ident=check.CASES[case]
        if ident is None:
            winner=rows[count,depth,case,layout,"winner",rep]
            require(winner["checksum"]%winner["operations"]==0,"invalid exact winner checksum")
            ident=winner["checksum"]//winner["operations"]
            require(1<=ident<=count and selected.setdefault(layout,ident)==ident,
                    "changed actual first/last identity")
        value={"winner":ident,"body-limits":64 if case=="reader" else 0,
               "dispatch":status*65536+(ident if status==200 else 0),"entry-run":200*65536+ident,
               "route-policy":int(layout=="mounted"),"log-label":1}[mode]
        require(row["checksum"]==value*row["operations"],"actual winner/response checksum differs")
    return rows


def wire_rows(raw):
    expected=[(n,c,layout) for n in check.COUNTS for c in check.CASES for layout in ("flat","mounted")]
    lines=raw.decode("ascii",errors="strict").splitlines()
    require(len(lines)==len(expected),"incomplete exact wire-differential roster")
    result=[]
    for line,key in zip(lines,expected):
        fields=line.split()
        require(len(fields)==7 and fields[0]=="RADIX_WIRE"
                and (check.decimal(fields[1]),fields[2],fields[3])==key,"wrong wire-differential identity/order")
        count,case,layout=key
        ident=check.decimal(fields[4])
        status,want=check.CASES[case]
        require((want is None and 1<=ident<=count) or ident==want,"wrong wire selected fixture ID")
        require(all(re.fullmatch(r"(?:[0-9a-f]{2})+",word) and len(word)<=32768 for word in fields[5:]),
                "invalid raw exact HTTP/1 wire bytes")
        request,response=map(bytes.fromhex,fields[5:])
        require(request.endswith(b"\r\n\r\n") and b"?q=x HTTP/1.1\r\n" in request
                and response.startswith(b"HTTP/1.1 "+str(status).encode()+b" ")
                and b"\r\n\r\n" in response,"wrong actual HTTP/1 wire behavior")
        result.append({"count":count,"case":case,"layout":layout,"id":ident,"request_hex":fields[5],"response_hex":fields[6]})
    return result


def setup_receipt(raw,receipt,count,layout,mode,host):
    lines=raw.decode("ascii",errors="strict").splitlines()
    require(len(lines)==4,"incomplete setup stage/release markers")
    reg,done=lines[0].split(),lines[2].split()
    require(len(reg)==len(done)==5 and reg[:4]==["RADIX_SETUP_REGISTERED",str(count),layout,mode]
            and done[:4]==["RADIX_SETUP_DONE",str(count),layout,mode]
            and lines[1]==setup_release(lines[0],"REGISTERED")
            and lines[3]==setup_release(lines[2],"DONE"),"wrong setup marker or release identity/order")
    registration_ns,build_ns=map(check.decimal,(reg[4],done[4]))
    require(registration_ns>0 and (build_ns>0 if mode=="build" else build_ns==0),"wrong separate setup duration")
    memory=receipt["setup_memory"]
    require(set(memory)=={"registered","done"},"missing actual live setup physical memory")
    registered_raw=(lines[0]+"\n").encode("ascii")
    done_raw=("\n".join(lines[:3])+"\n").encode("ascii")
    require(raw==done_raw+(lines[3]+"\n").encode("ascii"),"inexact physical setup stdout prefix framing")
    for stage,line,prefix in zip(("registered","done"),(lines[0],lines[2]),(registered_raw,done_raw)):
        sample=memory[stage]
        prefix_identity={"bytes":len(prefix),"sha256":check.sha(prefix)}
        witness=sample["process_identity"]
        require(sample["phase"]==stage and sample["marker"]==line and sample["affinity"]==[host["selected"]]
                and sample["stdout_before"]==sample["stdout_after"]==prefix_identity
                and type(sample["observation_begin_ns"]) is int and type(sample["observation_end_ns"]) is int
                and 0<sample["observation_begin_ns"]<sample["observation_end_ns"]<=receipt["wall_ns"]
                and type(witness) is dict and set(witness)=={"pid","start_ticks","executable_device","executable_inode","affinity"}
                and witness["affinity"]==[host["selected"]]
                and all(type(witness[k]) is int and witness[k]>0 for k in ("pid","start_ticks","executable_inode"))
                and type(witness["executable_device"]) is int and witness["executable_device"]>=0
                and type(sample["rss_kib"]) is int and type(sample["hwm_kib"]) is int
                and 0<sample["rss_kib"]<=sample["hwm_kib"]<=receipt["max_rss_kib"],
                "invalid actual live setup stage identity, ordered marker or physical RSS/HWM")
    require(memory["registered"]["process_identity"]==memory["done"]["process_identity"]
            and memory["registered"]["observation_end_ns"]<memory["done"]["observation_begin_ns"]
            and memory["registered"]["hwm_kib"]<=memory["done"]["hwm_kib"],
            "setup physical observations are not two ordered stages of the same process")
    return {"registration_ns":registration_ns,"build_ns":build_ns,
            "registered_rss_kib":memory["registered"]["rss_kib"],"registered_hwm_kib":memory["registered"]["hwm_kib"],
            "done_rss_kib":memory["done"]["rss_kib"],"done_hwm_kib":memory["done"]["hwm_kib"],
            "process_peak_rss_kib":receipt["max_rss_kib"]}


def cell_name(cell):
    return f"{cell[0]}-{cell[1]}-{cell[2]}"


def arm_order(i):
    return [ARMS[j] for j in SQUARE[i%4]]


def schedule():
    rows=[]
    for arm in ("base-1","indexed-1"):
        rows.append({"kind":"wire","arm":arm,"key":"wire","test":check.WIRE,"flags":{"FANG_RADIX_WIRE":"1"}})
    for i,cell in enumerate(CELLS):
        count,depth,case=cell
        for arm in arm_order(i):
            rows.append({"kind":"measure","arm":arm,"key":cell_name(cell),"test":PREFIX+f"router_dispatch_bench_{count}",
                         "flags":{"FANG_ROUTER_BENCH":"1","FANG_ROUTER_DEPTH":str(depth),"FANG_ROUTER_CASE":case}})
    for i,(count,layout,mode) in enumerate(SETUPS):
        for arm in arm_order(i):
            rows.append({"kind":"setup","arm":arm,"key":f"{count}-{layout}-{mode}","test":check.SETUP,
                         "flags":{"FANG_RADIX_SETUP":"1","FANG_RADIX_COUNT":str(count),"FANG_RADIX_LAYOUT":layout,"FANG_RADIX_SETUP_MODE":mode}})
    return rows


def budget_values(start,checked,plan):
    require(type(start) is int and type(checked) is int and 0<start<=checked,"invalid actual job-start/check timing")
    elapsed=checked-start
    remaining=sum(LIMITS[row["kind"]]+POLL_ALLOWANCE for row in plan)+RESERVE
    require(0<=elapsed<JOB_LIMIT*1_000_000_000
            and elapsed+remaining*1_000_000_000<=JOB_LIMIT*1_000_000_000,
            "not enough bounded hosted job budget")
    return {"job_start_ns":start,"check_ns":checked,"elapsed_ns":elapsed,
            "maximum_remaining_seconds":remaining,"scheduled_processes":len(plan),
            "limits_seconds":LIMITS,"poll_allowance_s":POLL_ALLOWANCE,"reserve_seconds":RESERVE}


def budget(root,plan):
    start=int((root/"output"/"job-start.txt").read_text())
    return budget_values(start,time.monotonic_ns(),plan)


def replay_budget(root,plan):
    receipt=raw_json(root/"output"/"budget.json")
    start=int((root/"output"/"job-start.txt").read_text())
    require(receipt==budget_values(start,receipt["check_ns"],plan),
            "detached actual prospective setup/measurement process budget")


def collect(root):
    output=root/"output"
    host=observed_host()
    data=bind_arms(root,host,False)
    plan=schedule()
    write_new(output/"host-before.json",host)
    write_new(output/"schedule.json",plan)
    write_new(output/"budget.json",budget(root,plan))
    previous=host["allowed"]
    os.sched_setaffinity(0,set(host["control_cpus"]))
    try:
        for item in plan:
            arm=item["arm"];label=arm.rsplit("-",1)[0]
            direct=output/"observations"/item["kind"]/item["key"]/arm
            receipt=sample_process(root,data,arm,data[label]["names"][item["test"]],item["flags"],direct,host,
                                   LIMITS[item["kind"]],
                                   setup=item["kind"]=="setup")
            raw=check.read_limited(direct/"stdout.log",4*1024*1024)
            if item["kind"]=="wire":
                rows=wire_rows(raw)
                if arm=="indexed-1":
                    first=output/"observations"/"wire"/"wire"/"base-1"/"stdout.log"
                    require(rows==wire_rows(check.read_limited(first,4*1024*1024)),
                            "actual serialized base and indexed HTTP wire differential mismatch; no timing launched")
            elif item["kind"]=="measure":
                n,d,c=item["key"].split("-",2);sample_rows(raw,int(n),int(d),c)
            else:
                n,l,m=item["key"].split("-",2);setup_receipt(raw,receipt,int(n),l,m,host)
            print(item["kind"],item["key"],arm,"complete",flush=True)
    finally:
        os.sched_setaffinity(0,set(previous))
    write_new(output/"host-after.json",observed_host())


def compare_cell(arms,count,depth,case):
    keys=list(arms["base-1"])
    require(all(list(v)==keys for v in arms.values()),"detached paired exact row order")
    results={}
    for layout in ("flat","mounted"):
        for mode in check.modes(case):
            absolute={arm:[] for arm in ARMS}
            effects={"indexed_base":[],"base_copies":[],"indexed_copies":[]}
            for rep in range(6):
                key=count,depth,case,layout,mode,rep
                rows=[arms[arm][key] for arm in ARMS]
                require(len({(r["operations"],r["checksum"],r["warmup"]) for r in rows})==1,
                        "paired exact work/selected response changed")
                ns=[r["elapsed_ns"]/r["operations"] for r in rows]
                for arm,v in zip(ARMS,ns): absolute[arm].append(v)
                a,b,c,d=map(math.log,ns)
                for name,val in (("indexed_base",(b+d-a-c)/2),("base_copies",c-a),("indexed_copies",d-b)):
                    effects[name].append(100*math.expm1(val))
            results[layout+":"+mode]={"absolute_ns_per_op_medians":{arm:statistics.median(v) for arm,v in absolute.items()},
                                     "descriptive_percent_medians":{k:statistics.median(v) for k,v in effects.items()},
                                     "raw_internal_repetition_percent":effects,
                                     "scope":"six internal blocks in four fresh processes; not independent confidence intervals"}
    return results


def replay(root):
    output=root/"output"
    before=raw_json(output/"host-before.json"); after=raw_json(output/"host-after.json")
    require(before==after==observed_host(),"changed actual same-host CPU/quota/topology")
    arms=bind_arms(root,before,True)
    plan=schedule()
    require(raw_json(output/"schedule.json")==plan,"changed prospective schedule")
    replay_budget(root,plan)
    intended={(item["kind"],item["key"],item["arm"]) for item in plan}
    found={(p.parent.parent.name,p.parent.name,p.name) for p in (output/"observations").glob("*/*/*") if p.is_dir()}
    require(intended==found and len(intended)==len(plan),"extra or missing exact observations")
    measurements={cell_name(cell):{} for cell in CELLS}
    setups={}
    wires=[]
    for item in plan:
        arm=item["arm"];direct=output/"observations"/item["kind"]/item["key"]/arm
        receipt,raw=verify_process(direct,arms,arm,item["test"],item["flags"],before,LIMITS[item["kind"]])
        if item["kind"]=="wire": wires.append(wire_rows(raw))
        elif item["kind"]=="measure":
            n,d,c=item["key"].split("-",2);measurements[item["key"]][arm]=sample_rows(raw,int(n),int(d),c)
        else:
            n,l,m=item["key"].split("-",2);setups.setdefault(item["key"],{})[arm]=setup_receipt(raw,receipt,int(n),l,m,before)
    require(len(wires)==2 and wires[0]==wires[1],"actual exact serialized wire differential failed")
    results={cell_name(c):compare_cell(measurements[cell_name(c)],*c) for c in CELLS}
    setup_results={}
    for key,by_arm in setups.items():
        require(set(by_arm)==set(ARMS),"missing exact setup process arm")
        setup_results[key]={"raw_by_arm":by_arm,
            "base_medians":{k:statistics.median(by_arm[a][k] for a in ("base-1","base-2")) for k in by_arm["base-1"]},
            "indexed_medians":{k:statistics.median(by_arm[a][k] for a in ("indexed-1","indexed-2")) for k in by_arm["indexed-1"]}}
    write_new(output/"results.json",{"status":"descriptive-measured-review-required","cells":results,"setup":setup_results,
            "wire_rows":len(wires[0]),"wire_equal":True,"host":before,
            "scheduled_processes":len(plan),"scope":"in-process #131 lookup and dispatch only; physical whole-process RSS/HWM, separate registration/build durations; no index byte or causal allocation claim; no full HTTP latency or merge acceptance"})


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command",choices=("measure","replay"))
    parser.add_argument("--root",type=Path,required=True)
    args=parser.parse_args()
    require(args.root.is_absolute() and args.root.is_dir() and not args.root.is_symlink(),"wrong scratch directory")
    if args.command=="measure": collect(args.root)
    else: replay(args.root)


if __name__=="__main__":
    main()
