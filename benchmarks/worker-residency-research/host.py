"""Fixed source-bound hosted placement/namespace/process CPU evidence."""
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import re
import resource
import subprocess
import sys
import time

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent))
import run

TCP_FIELDS=("ListenOverflows","ListenDrops","TCPSynRetrans","RetransSegs")
NETNS_NAME="fang-231-worker-residency-v1"

def need(ok,reason):
    if not ok:
        raise ValueError(reason)

def effective_quota(root, group, logical_cpus):
    need(type(logical_cpus) is int and logical_cpus > 0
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
        need(location.is_dir() and not location.is_symlink()
                and limit_path.is_file() and not limit_path.is_symlink(),
                "missing actual non-root cgroup CPU quota metadata")
        limit = limit_path.read_text(encoding="ascii").strip()
        match = re.fullmatch(r"(max|[1-9][0-9]*) ([1-9][0-9]*)", limit)
        need(match is not None, "malformed actual non-root cgroup CPU quota")
        if match[1] != "max":
            capacity = min(capacity, int(match[1]) / int(match[2]))
        chain.append({"path": str(ancestor), "cpu_max": limit, "scope": "v2-non-root"})
    need(math.isfinite(capacity) and capacity > 0, "invalid effective CPU quota")
    return capacity, chain



def parse_cpulist(text):
    need(type(text) is str and re.fullmatch(r"[0-9]+(?:-[0-9]+)?(?:,[0-9]+(?:-[0-9]+)?)*",text) is not None,
         "wrong CPU sibling list")
    result=[]
    for part in text.split(","):
        ends=list(map(int,part.split("-")))
        lo,hi=ends[0],ends[-1]
        need(0<=lo<=hi<=65535 and hi-lo<=64,"unbounded CPU sibling list")
        result.extend(range(lo,hi+1))
    need(len(result)==len(set(result)) and len(result)<=64,"duplicate or unbounded CPU siblings")
    return set(result)


def complete_whole_cores(topology,placement):
    try:
        visible={int(k) for k in topology}
        sides=[set(placement[x]) for x in ("server","client")]
        need(len(visible)==4 and len(sides[0])==len(sides[1])==2 and
             not sides[0]&sides[1] and sides[0]|sides[1]==visible,"wrong visible disjoint 2+2 placement")
        for cpu in visible:
            fields=topology[str(cpu)]
            siblings=parse_cpulist(fields["thread_siblings_list"])
            group={x for x in visible if all(topology[str(x)][k]==fields[k] for k in ("physical_package_id","core_id"))}
            need(siblings==group and cpu in siblings and any(siblings<=side for side in sides),
                 "partial, split or inconsistent visible physical core")
        return True
    except (ValueError,TypeError,KeyError):
        return False


def resource_limits(root,group):
    # No resource-limit changes. Verify capacity for the largest
    # predeclared geometry, then retain actual numeric bounds.
    limits={}
    for name in ("STACK","AS","NPROC","NOFILE"):
        soft,hard=resource.getrlimit(getattr(resource,"RLIMIT_"+name))
        need(soft==resource.RLIM_INFINITY or soft>=0,"wrong host resource limit")
        limits[name]={"soft":soft,"hard":hard}
    need(limits==strict_json(os.environ["FANG_RESEARCH_RLIMITS"]),"resource limits differ from exact ordinary hosted runner")
    need(limits["NOFILE"]["soft"]==resource.RLIM_INFINITY or limits["NOFILE"]["soft"]>=1200,"insufficient FD limit")
    need(limits["NPROC"]["soft"]==resource.RLIM_INFINITY or limits["NPROC"]["soft"]>=2048,"insufficient process limit")
    stack=limits["STACK"]["soft"]
    # Pinned runtime default8MiB or larger configured platform stack;
    # if finite address-space budget, conservatively reserve the
    # larger default/actual limit for each W1024 worker plus margin.
    need(stack==resource.RLIM_INFINITY or 64*1024<=stack<=64*1024*1024,"unsupported stack RLIMIT profile")
    reserved=max(8*1024*1024,stack if stack!=resource.RLIM_INFINITY else 8*1024*1024)*1026+1024**3
    need(limits["AS"]["soft"]==resource.RLIM_INFINITY or limits["AS"]["soft"]>=reserved,"insufficient address-space limit")
    paths=[root/str(p).lstrip("/") for p in ([*reversed(Path(group).parents[:-1]),Path(group)] if group!="/" else [])]
    pids=[]; memory=[]
    for path in paths:
        for stem,target in (("pids",pids),("memory",memory)):
            maximum=(path/(stem+".max")).read_text().strip()
            current=(path/(stem+".current")).read_text().strip()
            need(re.fullmatch(r"max|[1-9][0-9]*",maximum) is not None and current.isdecimal(),"wrong host resource slice")
            target.append({"max":None if maximum=="max" else int(maximum),"current":int(current)})
    # cgroup controllers may be absent from a root group; an explicit
    # root no-ancestor case has no v2 limit. Non-root missing is not infinity.
    need(all(row["max"] is None or row["max"]-row["current"]>=1152 for row in pids),"insufficient cgroup live tasks")
    need(all(row["max"] is None or row["max"]-row["current"]>=128*1024**2 for row in memory),"insufficient cgroup memory headroom")
    return {"rlimits":limits,"pids_ancestors":pids,"memory_ancestors":memory,
            "address_space_budget_floor":reserved,"limits_unchanged":True}


def host_identity():
    cpus=sorted(os.sched_getaffinity(0))
    need(len(cpus)==4,"wrong hosted logical CPU count")
    sysroot=Path("/sys/devices/system/cpu")
    topology={str(cpu):{key:(sysroot/f"cpu{cpu}"/"topology"/key).read_text().strip()
                       for key in ("physical_package_id","core_id","thread_siblings_list")} for cpu in cpus}
    cgroup=Path("/proc/self/cgroup").read_text()
    groups=[line[3:] for line in cgroup.splitlines() if line.startswith("0::")]
    mount=[line for line in Path("/proc/self/mountinfo").read_text().splitlines()
           if " - cgroup2 " in line and line.split()[4]=="/sys/fs/cgroup"]
    need(len(groups)==1 and len(mount)==1 and mount[0].split()[3]=="/","missing actual unified cgroup mount")
    current=os.readlink("/proc/self/ns/cgroup")
    init=os.environ["FANG_RESEARCH_INIT_CGROUP_NS"]
    need(re.fullmatch(r"cgroup:\[[1-9][0-9]*\]",init) is not None and current==init,
         "cannot observe ancestor capacity outside host cgroup namespace")
    capacity,chain=effective_quota(Path("/sys/fs/cgroup"),groups[0],len(cpus))
    models=[line.split(":",1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines() if line.startswith("model name")]
    need(models and len(set(models))==1 and capacity==4.0,"wrong homogeneous actual four-logical CPU capacity")
    return {"schema":"fang-231-worker-residency-host-v1","cpu_affinity":cpus,"cpu_model":models[0],
            "topology":topology,"effective_cpu_capacity":capacity,"quota_chain":[{"cpu_max":row["cpu_max"],"scope":row["scope"]} for row in chain],
            "actual_host_init_cgroup_namespace":True,
            "runner_image":os.environ["ImageVersion"],"kernel":platform.release(),
            "limits":resource_limits(Path("/sys/fs/cgroup"),groups[0])}


def read_bounded(path,limit):
    with path.open("rb") as stream:
        raw=stream.read(limit+1)
    need(0<len(raw)<=limit,"missing or oversized process memory observation")
    return raw


def pid_start(root):
    fields=read_bounded(root/"stat",8192).decode("ascii").rsplit(")",1)[1].split()
    need(len(fields)>19 and int(fields[19])>0,"invalid server process start identity")
    return int(fields[19])


def same_process(process,binary,start):
    root=Path("/proc")/str(process.pid)
    need(process.poll() is None and (root/"exe").stat().st_dev==binary.stat().st_dev
         and (root/"exe").stat().st_ino==binary.stat().st_ino and pid_start(root)==start,
         "wrong live diagnostic server process/image")
    return root


def tcp_delta(before,after):
    need(set(before)==set(after)==set(TCP_FIELDS),"wrong diagnostic TCP counter roster")
    out={}
    for name in TCP_FIELDS:
        old,new=before[name],after[name]
        need(old["status"]==new["status"]=="measured" and type(old["value"]) is type(new["value"]) is int
             and 0<=old["value"]<=new["value"],"missing or reset diagnostic TCP counters")
        out[name]=new["value"]-old["value"]
    return out



def strict_json(data):
    def unique(pairs):
        result={}
        for key,value in pairs:
            need(key not in result,"duplicate JSON key")
            result[key]=value
        return result
    def reject_constant(_):raise ValueError("nonfinite JSON")
    return json.loads(data,object_pairs_hook=unique,parse_constant=reject_constant)

def read_json(path,cap=64*1024*1024):
    return strict_json(read_bounded(path,cap))

def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file,"sha256").hexdigest()

NET_META=("FANG_RESEARCH_INIT_NET_NS","FANG_RESEARCH_EXPECT_NET_NS","FANG_RESEARCH_UID","FANG_RESEARCH_GID")
CAPS=("CapPrm","CapEff","CapAmb")


def net_need(ok):
    need(ok,"fixed worker residency network isolation evidence refused")


def validate_process_network(initial,expected,current,uid,gid,credentials,capabilities):
    net_need(all(type(v) is str and re.fullmatch(r"net:\[[1-9][0-9]*\]",v) is not None
             for v in (initial,expected,current)) and current==expected and current!=initial)
    net_need(type(uid) is int and uid>0 and type(gid) is int and gid>0
         and type(credentials) is tuple and len(credentials)==4
         and all(type(v) is int for v in credentials) and credentials==(uid,uid,gid,gid)
         and type(capabilities) is dict and set(capabilities)==set(CAPS)
         and all(v=="0000000000000000" for v in capabilities.values()))
    return {"network_namespace":current,"init_network_namespace":initial,
            "runner_uid":uid,"runner_gid":gid,
            "capabilities":capabilities,"no_permitted_effective_ambient_caps":True}

def validate_network(initial,expected,current,links,routes4,routes6,uid,gid,credentials,capabilities,namespace_name=NETNS_NAME):
    process=validate_process_network(initial,expected,current,uid,gid,credentials,capabilities)
    net_need(type(links) is list and len(links)==1 and type(links[0]) is dict
         and links[0].get("ifname")=="lo" and type(links[0].get("flags")) is list
         and all(type(v) is str for v in links[0]["flags"])
         and {"UP","LOOPBACK"}<=set(links[0]["flags"]) and routes4==[] and routes6==[])
    # Only the single validated loopback's flags, no addresses or unrelated host data.
    return {"process":process,"namespace_name":namespace_name,"loopback_only":True,
            "links":[{"ifname":"lo","flags":sorted(links[0]["flags"])}],
            "nonlocal_routes4":routes4,"nonlocal_routes6":routes6}

def expected_net_values():
    initial,expected,uid,gid=[os.environ[k] for k in NET_META]
    net_need(all(re.fullmatch(r"[1-9][0-9]*",v) is not None for v in (uid,gid)))
    return initial,expected,int(uid),int(gid)

def status_caps(status):
    pairs=re.findall(r"(?m)^(CapPrm|CapEff|CapAmb):[ \t]+([0-9a-f]{16})$",status)
    net_need(len(pairs)==len({k for k,_ in pairs})==3)
    return dict(pairs)

def process_witness(pid=None):
    initial,expected,uid,gid=expected_net_values()
    if pid is None:
        root=Path("/proc/self")
        credentials=(os.getuid(),os.geteuid(),os.getgid(),os.getegid())
        status=root.joinpath("status").read_text()
    else:
        net_need(type(pid) is int and pid>0)
        root=Path(f"/proc/{pid}")
        status=root.joinpath("status").read_text()
        pairs=re.findall(r"(?m)^(Uid|Gid):[ \t]+([0-9]+)[ \t]+([0-9]+)[ \t]+([0-9]+)[ \t]+([0-9]+)$",status)
        net_need(len(pairs)==len({p[0] for p in pairs})==2)
        identities={p[0]:tuple(int(x) for x in p[1:]) for p in pairs}
        net_need(identities=={"Uid":(uid,uid,uid,uid),"Gid":(gid,gid,gid,gid)})
        credentials=identities["Uid"][:2]+identities["Gid"][:2]
    current=os.readlink(root/"ns/net")
    return validate_process_network(initial,expected,current,uid,gid,credentials,status_caps(status))

def network_observation(output,init_cgroup_ns,namespace_name=NETNS_NAME):
    initial,expected,uid,gid=expected_net_values()
    process=process_witness()
    links=strict_json(subprocess.check_output(["ip","-j","link","show"],timeout=10))
    routes4=strict_json(subprocess.check_output(["ip","-4","-j","route","show"],timeout=10))
    routes6=strict_json(subprocess.check_output(["ip","-6","-j","route","show"],timeout=10))
    network=validate_network(initial,expected,process["network_namespace"],links,routes4,routes6,uid,gid,
                             (os.getuid(),os.geteuid(),os.getgid(),os.getegid()),process["capabilities"],namespace_name)
    prep_path=output/"network-preparation.json"
    prep=read_json(prep_path,1024*1024)
    net_need(prep=={"schema":"fang-231-network-preparation-v1",
                "research_commit":os.environ["GITHUB_SHA"],"run_id":os.environ["GITHUB_RUN_ID"],
                "attempt":os.environ["GITHUB_RUN_ATTEMPT"],"namespace_name":namespace_name,
                "init_cgroup_ns":init_cgroup_ns,"init_network_namespace":initial,
                "network_namespace":expected,"uid":uid,"gid":gid,
                "original_rlimits":strict_json(os.environ["FANG_RESEARCH_RLIMITS"]),"prepared":True}
         and type(prep["uid"]) is int and type(prep["gid"]) is int and prep["prepared"] is True)
    return {**network,"network_preparation_sha256":digest(prep_path)}

def bound_network(pid):
    parent=process_witness()
    server=process_witness(pid)
    net_need(parent==server)
    return {"parent":parent,"server":server}



# Both fixture sources request 4096; require the actual effective
# listener queue and a same-socket owner correlation, before any warmup.
LISTEN_BACKLOG=4096


def sanitized_queue_calibration(raw,network):
    need(type(raw) is dict and raw.get("status")=="passed" and raw.get("netns")==network
         and type(raw.get("somaxconn")) is int and raw["somaxconn"]>=LISTEN_BACKLOG
         and type(raw.get("probes")) is list and len(raw["probes"])==2,
         "effective isolated listener backlog calibration refused")
    for row,requested in zip(raw["probes"],(64,256)):
        need(type(row.get("requested")) is type(row.get("expected")) is type(row.get("send_q")) is type(row.get("recv_q")) is int
             and row["requested"]==row["expected"]==row["send_q"]==requested and row["recv_q"]==0,
             "actual calibrated Send-Q does not identify requested queue")
    return {"scope":"actual-isolated-ss-calibration-socket-inode-matched",
            "requested_backlog":LISTEN_BACKLOG,"somaxconn":raw["somaxconn"],
            "probes":[{"requested":n,"send_q":n,"receive_q":0} for n in (64,256)]}


def calibrate_queue():
    return sanitized_queue_calibration(run.calibrate_send_q(),process_witness()["network_namespace"])


def listener_receipt(row,correlated):
    need(type(row.get("send_q")) is type(row.get("recv_q")) is int
         and row["send_q"]==LISTEN_BACKLOG and row["recv_q"]==0 and correlated is True,
         "wrong actual effective listener queue or socket owner")
    return {"requested_backlog":LISTEN_BACKLOG,"effective_send_q":row["send_q"],
            "initial_receive_q":row["recv_q"],"socket_inode_matches_live_server":True}


def verify_listener_receipt(value):
    need(type(value) is dict and set(value)=={"requested_backlog","effective_send_q","initial_receive_q","socket_inode_matches_live_server"}
         and type(value["requested_backlog"]) is int and value["requested_backlog"]==LISTEN_BACKLOG
         and value==listener_receipt({"send_q":value["effective_send_q"],"recv_q":value["initial_receive_q"]},
                                    value["socket_inode_matches_live_server"]),
         "wrong retained effective listener receipt")


def observe_listener(server,binary,start,port):
    root=same_process(server,binary,start)
    process_witness(server.pid)
    row=run.read_queue(port)
    fd=run.correlate_socket(root/"fd",row["inode"])
    # Do not publish the temporary endpoint, fd or inode. Bind the real
    # matched socket twice around the same-process identity check.
    need(type(fd) is str and fd.isdecimal() and os.readlink(root/"fd"/fd)==f"socket:[{row['inode']}]",
         "listener socket is not owned by exact live image")
    same_process(server,binary,start)
    return listener_receipt(row,True)


# Linux glibc2.39 clock_getcpuclockid encodes CPUCLOCK_SCHED (2) for
# the whole process. Linux v7.0 process CPU sampling uses sum_exec_runtime.
# /proc/<pid>/stat converts adjusted user/system ns separately to USER_HZ
# ticks, truncating each. Retain the actual clock bracket around each
# jiffy observation and a predeclared two-tick rounding allowance:
# each endpoint is <2 ticks low, hence delta error <2 ticks, not 4.
# Disagreement from other accounting behavior refuses the measurement.
def verify_process_clock_id(pid,clock):
    need(type(pid) is int and 0<pid<(1<<28)
         and type(clock) is int and -(1<<31)<=clock<0
         and (clock&7)==2 and ~(clock>>3)==pid,
         "wrong Linux whole-process CPUCLOCK_SCHED identity")


def linux_process_clock_id(pid,system,machine):
    # CPython exposes clock_getres/clock_gettime_ns, not a process
    # clock_getcpuclockid wrapper. Mirror the pinned Linux/glibc ABI
    # computation, with an explicit signed32 negative clock ID, decoded
    # PID roundtrip and lowbits=2 (CPUCLOCK_SCHED, no per-thread bit).
    need(system=="Linux" and machine=="x86_64" and type(pid) is int and 0<pid<(1<<28),
         "wrong exact Linux x86_64 process CPU clock profile")
    clock=((~pid)<<3)|2
    verify_process_clock_id(pid,clock)
    return clock


def process_clock(process,binary,start):
    same_process(process,binary,start)
    clock=linux_process_clock_id(process.pid,platform.system(),platform.machine())
    need(callable(getattr(time,"clock_getres",None)) and callable(getattr(time,"clock_gettime_ns",None)),
         "unsupported exact process CPU clock API")
    # The kernel validates this encoded process clock at actual getres;
    # errors refuse the sample. No pthread/self-clock substitute.
    resolution=time.clock_getres(clock)
    hz=os.sysconf("SC_CLK_TCK")
    need(type(hz) is int and hz>0 and 1_000_000_000%hz==0
         and math.isfinite(resolution) and 0<resolution<=1e-6,
         "unsupported process CPU clock resolution or proc tick quantization")
    same_process(process,binary,start)
    return clock,math.ceil(resolution*1e9),hz

def cpu_endpoint(process,binary,start,clock,resolution_ns,hz):
    # All observation calls are outside the timed client subprocess.
    need(process_clock(process,binary,start)==(clock,resolution_ns,hz),"process CPU clock identity changed")
    wall_before=time.monotonic_ns()
    low=time.clock_gettime_ns(clock)
    ticks=run.cpu_ticks(process.pid)
    high=time.clock_gettime_ns(clock)
    wall_after=time.monotonic_ns()
    same_process(process,binary,start)
    need(type(low) is type(high) is type(ticks) is int and 0<low<=high and ticks>=0
         and 0<wall_after-wall_before<=50_000_000,"invalid/overlong CPU endpoint observation")
    return {"clock_low_ns":low,"clock_high_ns":high,"proc_ticks":ticks,
            "wall_before_ns":wall_before,"wall_after_ns":wall_after}

def cpu_delta(before,after,hz,resolution_ns,requests,server_cpus):
    need(type(hz) is int and hz>0 and 1_000_000_000%hz==0
         and type(resolution_ns) is int and 0<resolution_ns<=1000
         and type(requests) is int and requests>0 and server_cpus==2,
         "wrong exact CPU delta metadata")
    fields={"clock_low_ns","clock_high_ns","proc_ticks","wall_before_ns","wall_after_ns"}
    for x in (before,after):
        need(set(x)==fields and all(type(v) is int and v>=0 for v in x.values())
             and 0<x["clock_low_ns"]<=x["clock_high_ns"]
             and 0<x["wall_after_ns"]-x["wall_before_ns"]<=50_000_000,
             "wrong exact measured CPU endpoint")
    low=after["clock_low_ns"]-before["clock_high_ns"]
    high=after["clock_high_ns"]-before["clock_low_ns"]
    ticks=after["proc_ticks"]-before["proc_ticks"]
    wall=after["wall_before_ns"]-before["wall_after_ns"]
    wall_upper=after["wall_after_ns"]-before["wall_before_ns"]
    need(0<low<=high<=server_cpus*wall_upper+2*resolution_ns
         and ticks>=0 and 0<wall<=wall_upper and low>=1000*resolution_ns,
         "nonmonotone/implausible process CPU delta or unresolved process clock")
    tick_scaled=ticks*1_000_000_000
    need(low*hz-2*1_000_000_000<=tick_scaled<=high*hz+2*1_000_000_000,
         "process clock and independently quantized proc jiffies disagree")
    return {"primary_cpu_ns":low,"clock_bracket_upper_delta_ns":high,
            "proc_delta_ticks":ticks,"ticks_per_second":hz,"clock_nominal_resolution_ns":resolution_ns,
            "wall_inner_ns":wall,"wall_outer_ns":wall_upper,
            "rounding_tolerance_user_system_ticks":2,
            "server_cpu_us_per_request":low/1000/requests,
            "server_cpu_share":low/wall/server_cpus,
            "server_cpu_share_upper":high/wall/server_cpus,
            "endpoint_observer_wall_ns":(before["wall_after_ns"]-before["wall_before_ns"])
                                    +(after["wall_after_ns"]-after["wall_before_ns"])}

