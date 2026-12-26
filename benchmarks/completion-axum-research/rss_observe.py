#!/usr/bin/env python3
"""Separate bounded memory observations of the exact disposable server processes."""
import collections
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

sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
import run

MAX_MAP_BYTES = 16 * 1024 * 1024
MAX_MAPS = 8192
MAX_FDS = 8192
MAP_FIELDS = ("Size","Rss","Pss","Anonymous","Private_Clean","Private_Dirty","Shared_Clean","Shared_Dirty","Swap")
ROLLUP_FIELDS = tuple(x for x in MAP_FIELDS if x != "Size")
STATUS_FIELDS = ("VmSize","VmRSS","VmHWM","RssAnon","RssFile","RssShmem","VmStk","Threads")
CATEGORIES = ("heap","named_stack","private_anon_writable","other_anon","file_executable",
              "file_nonexecutable","special_mapping")
TCP_FIELDS = ("ListenOverflows","ListenDrops","TCPSynRetrans","RetransSegs")
MAP_HEADER = re.compile(r"^([0-9a-f]+)-([0-9a-f]+)\s+([r-][w-][x-][ps])\s+[0-9a-f]+\s+[0-9a-f]+:[0-9a-f]+\s+[0-9]+(?:\s+(.*))?$")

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
    return {"schema":"fang-531-rss-host-v1","cpu_affinity":cpus,"cpu_model":models[0],
            "topology":topology,"effective_cpu_capacity":capacity,"cgroup":cgroup,"cgroup_mount":mount[0],
            "quota_chain":chain,"cgroup_ns":current,"init_cgroup_ns":init,
            "runner_image":os.environ["ImageVersion"],"uname":platform.uname()._asdict(),
            "open_file_limit":resource.getrlimit(resource.RLIMIT_NOFILE)[0]}


def read_bounded(path,limit):
    with path.open("rb") as stream:
        raw=stream.read(limit+1)
    need(0<len(raw)<=limit,"missing or oversized process memory observation")
    return raw


def metric_fields(text,keys,thread_field=False):
    found={}
    for line in text.splitlines():
        key,sep,tail=line.partition(":")
        if not sep or key not in keys:
            continue
        need(key not in found,"duplicate procfs metric")
        parts=tail.split()
        if thread_field and key=="Threads":
            need(len(parts)==1 and re.fullmatch(r"[0-9]+",parts[0]) is not None,"invalid thread metric")
            found[key]=int(parts[0])
        else:
            need(len(parts)==2 and re.fullmatch(r"[0-9]+",parts[0]) is not None and parts[1]=="kB",
                 "invalid procfs byte metric")
            found[key]=int(parts[0])*1024
    need(set(found)==set(keys),"incomplete procfs metric roster")
    return found


def category(perms,name):
    # Categories are mutually exclusive VMA labels, not allocation owners.
    if name=="[heap]": return "heap"
    if re.fullmatch(r"\[stack(?::[0-9]+)?\]",name): return "named_stack"
    if not name or name.startswith("[anon:") or name.startswith("[anon_shmem:"):
        return "private_anon_writable" if perms=="rw-p" and not name.startswith("[anon_shmem:") else "other_anon"
    if name.startswith("[") and name.endswith("]"): return "special_mapping"
    return "file_executable" if perms[2]=="x" else "file_nonexecutable"


def map_projection(text):
    rows=[]
    current=None
    previous_end=0
    def add(row):
        if row is None:return
        fields=metric_fields("\n".join(row["lines"]),MAP_FIELDS)
        need(fields["Size"]==row["size"] and fields["Rss"]<=fields["Size"] and
             fields["Pss"]<=fields["Rss"] and fields["Anonymous"]<=fields["Rss"],
             "invalid procfs mapping size/residency")
        rows.append({"category":row["category"],"perms":row["perms"],"fields_bytes":fields})
    for line in text.splitlines():
        match=MAP_HEADER.fullmatch(line)
        if match:
            add(current)
            start,end=int(match[1],16),int(match[2],16)
            need(0<=previous_end<=start<end and len(rows)<MAX_MAPS,"overlapping, unsorted or unbounded mapping roster")
            previous_end=end
            current={"size":end-start,"perms":match[3],"category":category(match[3],match[4] or ""), "lines":[]}
        else:
            need(current is not None,"unframed procfs mapping")
            # Header names, metric values, no raw address, path or pointer retained.
            current["lines"].append(line)
    add(current)
    need(0<len(rows)<=MAX_MAPS,"missing or unbounded process mapping roster")
    def totals(selected):
        return {"mappings":len(selected), **{k:sum(r["fields_bytes"][k] for r in selected) for k in MAP_FIELDS}}
    grouped={name:totals([r for r in rows if r["category"]==name]) for name in CATEGORIES}
    total=totals(rows)
    need(all(sum(group[k] for group in grouped.values())==value for k,value in total.items()),
         "unbalanced mapping classification")
    return {"records":rows,"categories":grouped,"total":total}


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


def fd_roster(root):
    entries=list((root/"fd").iterdir())
    need(len(entries)<=MAX_FDS,"too many observed server descriptors")
    counts=collections.Counter()
    for entry in entries:
        try:
            target=os.readlink(entry)
        except FileNotFoundError:
            counts["vanished_during_snapshot"]+=1
            continue
        except PermissionError:
            counts["permission_refused"]+=1
            continue
        if target.startswith("socket:["): kind="socket"
        elif target=="anon_inode:[timerfd]": kind="timerfd"
        elif target=="anon_inode:[eventfd]": kind="eventfd"
        elif target=="anon_inode:[eventpoll]": kind="epoll"
        elif target.startswith("pipe:["): kind="pipe"
        else:kind="other"
        counts[kind]+=1
    return {"enumerated":len(entries),"categories":dict(counts),"not_owned_or_queued_requests":True}


def snapshot(process,binary,start,phase,client_alive=None,offset=None):
    root=same_process(process,binary,start)
    opened=time.monotonic_ns()
    status=metric_fields(read_bounded(root/"status",64*1024).decode("utf-8"),STATUS_FIELDS,True)
    rollup=metric_fields(read_bounded(root/"smaps_rollup",64*1024).decode("utf-8"),ROLLUP_FIELDS)
    raw=read_bounded(root/"smaps",MAX_MAP_BYTES)
    maps=raw.decode("utf-8",errors="strict")
    projection=map_projection(maps)
    stack=run.stack_mapping_residency(process.pid,maps)
    fds=fd_roster(root)
    ticks=run.cpu_ticks(process.pid)
    same_process(process,binary,start)
    need(status["Threads"]>0 and status["VmHWM"]>=status["VmRSS"] and ticks>=0,"wrong process status counters")
    return {"phase":phase,"scope":"sequential process observations, not atomic and not measured time",
            "started_monotonic_ns":opened,"finished_monotonic_ns":time.monotonic_ns(),
            "client_alive_at_snapshot_start":client_alive,"nominal_offset_after_client_spawn_seconds":offset,
            "status_bytes_except_threads":status,"smaps_rollup_bytes":rollup,"smaps_sha256":hashlib.sha256(raw).hexdigest(),
            "map_projection":projection,"rollup_minus_vma_bytes":{k:rollup[k]-projection["total"][k] for k in ROLLUP_FIELDS},
            "sampled_stack_vmas_nonexclusive":stack,"fd_categories":fds,"server_cpu_ticks":ticks,
            "actual_held_or_queued_request_ownership":"unavailable-uninstrumented-original-binaries"}


def tcp_delta(before,after):
    need(set(before)==set(after)==set(TCP_FIELDS),"wrong diagnostic TCP counter roster")
    out={}
    for name in TCP_FIELDS:
        old,new=before[name],after[name]
        need(old["status"]==new["status"]=="measured" and type(old["value"]) is type(new["value"]) is int
             and 0<=old["value"]<=new["value"],"missing or reset diagnostic TCP counters")
        out[name]=new["value"]-old["value"]
    return out


def publish(path,record):
    # Keep a partial receipt as well as all raw synthetic client files.
    path.write_text(json.dumps(record,indent=2,sort_keys=True,allow_nan=False)+"\n",encoding="utf-8")


def diagnostic(cell,arm,binaries,output,env,placement,options,class_partition,measured_class_load):
    label,workload,delay,rate,clients,requests=cell
    need(workload=="mixed" and delay==20 and clients==512 and requests%1024==0 and rate>0 and
         options["rate"]==rate and options["requests"]==requests and options["trace"] is False,
         "wrong exact separate memory diagnostic profile")
    logs=output/(label+"-"+arm)
    logs.mkdir()
    receipt=logs/"memory.json"
    files={"server":binaries[arm],"client":binaries["client"]}
    identity=run.binary_identity(files)
    physical={k:[p.stat().st_dev,p.stat().st_ino] for k,p in files.items()}
    row={"schema":"fang-531-rss-diagnostic-v1","status":"incomplete","cell":label,"arm":arm,
         "binary_identity":identity,"physical_files":physical,"snapshots":[],
         "sample_errors":[],"placement":placement,"offered_rate":rate,"clients":clients,
         "requests":requests,"nominal_wait_count_not_observed_ownership":rate*0.5*delay/1000,
         "not_timing_evidence":True,"server_exit_code":None,"client_exit_code":None}
    def capture(process,start,phase,client=None,offset=None):
        try:
            alive=None if client is None else client.poll() is None
            if client is not None:
                need(alive,"diagnostic client completed before scheduled observation")
            recorded=snapshot(process,files["server"],start,phase,alive,offset)
            recorded["client_alive_at_snapshot_end"]=None if client is None else client.poll() is None
            row["snapshots"].append(recorded)
            if offset is not None:
                scheduled=row["client_spawned_monotonic_ns"]+int(offset*1e9)
                late=recorded["started_monotonic_ns"]-scheduled
                recorded["actual_diagnostic_offset_lateness_ns"]=late
                if not 0<=late<=500_000_000:
                    row["sample_errors"].append({"phase":phase,"reason":"fixed-observation-offset-missed"})
            if client is not None and not recorded["client_alive_at_snapshot_end"]:
                row["sample_errors"].append({"phase":phase,"reason":"client-completed-during-observation"})
        except (OSError,ValueError,TypeError,KeyError,IndexError) as error:
            row["sample_errors"].append({"phase":phase,"reason":type(error).__name__})
        publish(receipt,row)
    server=client=None
    try:
        with (logs/"server.stdout.log").open("x") as out,(logs/"server.stderr.log").open("x") as err:
            server_cmd,server_env=run.pinned(run.server_command(files["server"],options),env,placement["server"])
            server=subprocess.Popen(server_cmd,stdin=subprocess.PIPE,stdout=out,stderr=err,env=server_env)
            try:
                port=run.await_port(server,logs/"server.stdout.log")
                start=pid_start(Path("/proc")/str(server.pid))
                same_process(server,files["server"],start)
                time.sleep(0.25)
                capture(server,start,"idle-listener-ready")
                for phase,count in (("readiness",1),("warmup",max(4,1024//clients))):
                    result,_=run.request_phase(files["client"],port,workload,1 if phase=="readiness" else clients,
                      count,1 if phase=="readiness" else options["batch"],logs,phase,env,cpus=placement["client"])
                    row[phase]=result
                    publish(receipt,row)
                    need(result["status"]=="passed" and result["errors"]==0 and result["unattempted"]==0,
                         "separate diagnostic readiness/warmup refused")
                capture(server,start,"post-warm")
                command=[files["client"],"-port",str(port),"-workload",workload,"-clients",str(clients),
                         "-requests",str(requests//clients),"-batch",str(options["batch"]),
                         "-stagger","0ms","-rate",str(rate)]
                command,client_env=run.pinned(command,env,placement["client"])
                tcp_before=run.tcp_snapshot()
                cpu_before=run.cpu_snapshot(server.pid)
                with (logs/"measurement.json").open("x") as out_client,(logs/"measurement.stderr.log").open("x") as err_client:
                    spawned=time.monotonic()
                    row["client_spawned_monotonic_ns"]=int(spawned*1e9)
                    client=subprocess.Popen(command,stdout=out_client,stderr=err_client,env=client_env)
                    try:
                        nominal_seconds=requests/rate
                        for fraction,phase in ((1/3,"active-client-window-1"),(2/3,"active-client-window-2")):
                            offset=nominal_seconds*fraction
                            time.sleep(max(0,spawned+offset-time.monotonic()))
                            capture(server,start,phase,client,offset)
                        row["client_exit_code"]=client.wait(timeout=max(1,run.CLIENT_TIMEOUT-(time.monotonic()-spawned)))
                        row["client_finished_monotonic_ns"]=time.monotonic_ns()
                    finally:
                        if client.poll() is None:
                            client.kill()
                            row["client_exit_code"]=client.wait(timeout=10)
                cpu_after=run.cpu_snapshot(server.pid)
                tcp_after=run.tcp_snapshot()
                capture(server,start,"post-drain")
                time.sleep(1.0)
                capture(server,start,"quiescent-1s")
                raw=json.loads(read_bounded(logs/"measurement.json",64*1024*1024))
                need(row["client_exit_code"]==0 and raw["errors"]==[] and len(raw["latency_ns"])==requests
                     and raw["connections"]==run.rated_connections(clients,requests//clients,options["batch"])
                     and not any(k in raw for k in ("heartbeat_error","workers"))
                     and type(raw["elapsed_ns"]) is int and raw["elapsed_ns"]>0,
                     "separate diagnostic workload refused")
                indices=class_partition(raw,clients,requests//clients)
                classes=measured_class_load(raw,indices,delay)
                load=run.rate_metrics(raw,rate,len(placement["client"]))
                delta=tcp_delta(tcp_before,tcp_after)
                need(cpu_before is not None and cpu_after is not None and cpu_after[0]>cpu_before[0]
                     and cpu_after[1]>cpu_before[1],"missing diagnostic process CPU window")
                server_share=(cpu_after[0]-cpu_before[0])/os.sysconf("SC_CLK_TCK")/(cpu_after[1]-cpu_before[1])/len(placement["server"])
                active=[x for x in row["snapshots"] if x["phase"].startswith("active-client-window-")]
                need(len(active)==2 and active[1]["server_cpu_ticks"]>active[0]["server_cpu_ticks"]
                     and row["client_spawned_monotonic_ns"]<=active[0]["started_monotonic_ns"]<
                         active[0]["finished_monotonic_ns"]<=active[1]["started_monotonic_ns"]<
                         active[1]["finished_monotonic_ns"]<=row["client_finished_monotonic_ns"],
                     "no observed CPU progression or exact ordered active client window")
                flags=list(load["client_limits"])
                flags += [name+"-late-sends" for name,x in classes.items() if x["late_limit"]]
                flags += [name+"-worker-blocked-tail" for name,x in classes.items()
                          if x["slowest_percent_share"]["blocked"]>=0.50]
                if not load["rate_met"]:flags.append("offered-rate-missed")
                if server_share>=0.90:flags.append("server-no-headroom")
                if any(delta.values()):flags.append("tcp-noise")
                row["diagnostic_load"]={"successful_requests":requests,"elapsed_ns":raw["elapsed_ns"],
                    "achieved_ratio":load["achieved_ratio"],"client_cpu_share":load["client_cpu_share"],
                    "server_cpu_share":server_share,"flags":flags,"tcp_deltas":delta,
                    "class_counts":{name:len(rs) for name,rs in indices.items()},
                    "active_client_windows_not_exact_schedule_start":True}
                need([r["phase"] for r in row["snapshots"]]==["idle-listener-ready","post-warm","active-client-window-1",
                    "active-client-window-2","post-drain","quiescent-1s"] and not row["sample_errors"],
                    "incomplete diagnostic observations")
                row["status"]="observed-with-load-refusal" if flags else "observed-not-timing"
            finally:
                server.stdin.close()
                try:
                    row["server_exit_code"]=server.wait(timeout=run.SERVER_TIMEOUT)
                except subprocess.TimeoutExpired:
                    server.kill()
                    row["server_exit_code"]=server.wait(timeout=10)
                    row["sample_errors"].append({"phase":"shutdown","reason":"forced-kill"})
        need(row["server_exit_code"]==0 and not any((logs/name).read_bytes() for name in
             ("server.stderr.log","readiness.stderr.log","warmup.stderr.log","measurement.stderr.log")),
             "separate diagnostic shutdown or stderr refused")
    except (OSError,ValueError,KeyError,TypeError,RuntimeError,IndexError,subprocess.TimeoutExpired) as error:
        row["status"]="refused-memory-diagnostic"
        row["sample_errors"].append({"phase":"diagnostic","reason":type(error).__name__})
    finally:
        if client is not None and client.poll() is None:
            client.kill()
            row["client_exit_code"]=client.wait(timeout=10)
        if server is not None and server.poll() is None:
            server.kill()
            row["server_exit_code"]=server.wait(timeout=10)
            row["status"]="refused-memory-diagnostic"
    need(run.binary_identity(files)==identity and {k:[p.stat().st_dev,p.stat().st_ino] for k,p in files.items()}==physical,
         "separate diagnostic image changed")
    publish(receipt,row)
    # The complete evidence stays in per-arm diagnostic memory.json;
    # summary merely links exact bytes, without combining with timed data.
    return {"cell":label,"arm":arm,"status":row["status"],"binary_identity":identity,
            "receipt":logs.name+"/memory.json","receipt_sha256":hashlib.sha256(receipt.read_bytes()).hexdigest(),
            "snapshot_count":len(row["snapshots"]),"diagnostic_load":row.get("diagnostic_load"),
            "sample_errors":row["sample_errors"],"not_timing_evidence":True}
