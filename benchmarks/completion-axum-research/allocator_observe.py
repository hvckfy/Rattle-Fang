#!/usr/bin/env python3
"""#565 research-only fully joined same-image no-op vs allocator release."""
import hashlib
import os
from pathlib import Path
import re
import stat
import subprocess
import time

# Reuse the complete independently reviewed original phase/identity gates,
# without changing its original fixture or old source files.
import owner_observe as passive
from owner_observe import (prior, proc, run, PHASES, NETNS_NAME, net_need, need,
    read_json, json_write, exact_ready, stdout_lines, receive_owner,
    validate_phase, measured_result, bound_network, network_observation,
    switches, validate_maps)

CELLS = tuple(c for c in passive.CELLS if c[3] in (1000, 8000))
ARMS = ("base-U1", "owned-U1", "allocator-C", "allocator-R")
CORE_ARM = {"base-U1":"base-U1", "owned-U1":"owned-U1",
            "allocator-C":"observed-I1", "allocator-R":"observed-I1"}
IMAGE = {"base-U1":"base", "owned-U1":"owned",
         "allocator-C":"observed", "allocator-R":"observed"}
TREATMENT = {"allocator-C":"C", "allocator-R":"R"}
REPS = 2
JOINED_PHASES = ("post-outer-scope", "post-intervention", "post-intervention-1s")
JOINED_FIELDS = ("stage", "capacity", "submitted", "taken", "max_queued",
                 "completed", "checkpoint", "queued", "closed", "failed")
BARRIER_TIMEOUT_NS = 10_000_000_000
ACTION_TIMEOUT_NS = 5_000_000_000
IMMEDIATE_LIMIT_NS = 500_000_000
SNAPSHOT_LIMIT_NS = 1_000_000_000


def schedule():
    need(len(CELLS)==2 and tuple(c[3] for c in CELLS)==(1000,8000),
         "wrong exact prospective allocator cells")
    return [(rep,cell,arm) for rep in (1,2)
            for cell in (CELLS if rep==1 else CELLS[::-1])
            for arm in (ARMS if rep==1 else ARMS[::-1])]


def arm_mode(arm):
    need(arm in CORE_ARM, "wrong named allocator diagnostic arm")
    return passive.arm_mode(CORE_ARM[arm])


def validate_observations(row,cell):
    passive.validate_observations({**row,"arm":CORE_ARM[row["arm"]]},cell)


def parse_joined(line,stage,quiet,expected):
    need(type(line) is str and len(line)<=1024
         and re.fullmatch(r"RSS-POSTJOIN 1 (?:0|[1-9][0-9]{0,6})(?: (?:0|[1-9][0-9]{0,6})){9}",line)
         is not None, "malformed fixed post-scope receipt")
    value=dict(zip(JOINED_FIELDS,map(int,line.split()[2:])))
    need(stage in (1,2) and value["stage"]==stage
         and expected in (9216,25088)
         and value["submitted"]==value["taken"]==value["completed"]==expected
         and value["queued"]==value["checkpoint"]==value["failed"]==0 and value["closed"]==1
         and all(value[k]==quiet[k] for k in ("capacity","submitted","taken","max_queued",
                                               "completed","checkpoint","queued","failed")),
         "wrong closed, drained, unchanged queue receipt")
    return value


def same_control_pipe(parent_endpoint,child_endpoint):
    # Both ends of the exact owning Popen pipe are the same kernel FIFO
    # inode, not just arbitrary pipe-shaped descriptors.
    need(stat.S_ISFIFO(parent_endpoint.st_mode) and stat.S_ISFIFO(child_endpoint.st_mode)
         and parent_endpoint.st_dev==child_endpoint.st_dev
         and parent_endpoint.st_ino==child_endpoint.st_ino
         and type(parent_endpoint.st_dev) is int and parent_endpoint.st_dev>=0
         and type(parent_endpoint.st_ino) is int and parent_endpoint.st_ino>0,
         "detached exact parent-owned stdin pipe")
    return [parent_endpoint.st_dev,parent_endpoint.st_ino]


def process_identity(process,binary,start):
    root=proc.same_process(process,binary,start)
    directory=root.stat();exe=(root/"exe").stat()
    need(process.stdin is not None and not process.stdin.closed,
         "owning control pipe is unavailable")
    pipe=same_control_pipe(os.fstat(process.stdin.fileno()),(root/"fd/0").stat())
    return {"pid":process.pid,"start":start,"proc":[directory.st_dev,directory.st_ino],
            "exe":[exe.st_dev,exe.st_ino],"stdin_pipe":pipe}


def read_threads(root):
    tasks=list((root/"task").iterdir())
    need(0<len(tasks)<=128 and all(re.fullmatch(r"[1-9][0-9]*",p.name) is not None for p in tasks),
         "invalid bounded kernel thread roster")
    value=proc.metric_fields(proc.read_bounded(root/"status",64*1024).decode("utf-8"),
                             proc.STATUS_FIELDS,True)
    return sorted(int(p.name) for p in tasks),value["Threads"]


def wait_single_thread(process,binary,start,expected):
    deadline=time.monotonic_ns()+BARRIER_TIMEOUT_NS
    while time.monotonic_ns()<=deadline:
        root=proc.same_process(process,binary,start)
        need(process_identity(process,binary,start)==expected,
             "post-scope process identity changed")
        threads,count=read_threads(root)
        if threads==[process.pid] and count==1:
            return
        time.sleep(0.005)
    raise ValueError("kernel threads did not retire after both scopes")


def joined_witness(process,binary,start,logs,expected,network):
    root=proc.same_process(process,binary,start)
    before=process_identity(process,binary,start)
    threads,count=read_threads(root)
    need(before==expected and threads==[process.pid] and count==1,
         "wrong sole live kernel thread or process")
    entries=sorted(p.name for p in (root/"fd").iterdir())
    need(entries==["0","1","2"],"unexpected live descriptor after outer scope")
    need(re.fullmatch(r"pipe:\[[1-9][0-9]*\]",os.readlink(root/"fd/0")) is not None,
         "fixed control pipe lost")
    for fd,name in ((1,"server.stdout.log"),(2,"server.stderr.log")):
        path=logs/name
        need(path.is_file() and not path.is_symlink() and stat.S_ISREG((root/"fd"/str(fd)).stat().st_mode)
             and (root/"fd"/str(fd)).samefile(path),
             "wrong exact fixed output descriptor")
    pair=bound_network(process.pid)
    need(pair==network and process_identity(process,binary,start)==before
         and read_threads(root)==(threads,count)
         and sorted(p.name for p in (root/"fd").iterdir())==entries,
         "post-scope process, namespace or FD roster was unstable")
    return {"identity":before,"threads":threads,"status_threads":count,
            "fd_ids":[0,1,2],"fd_kinds":["control-pipe","stdout-file","stderr-file"],
            "stdin_same_pipe":True,"network":pair}


def joined_snapshot(process,binary,start,logs,expected,network,phase):
    capture_start=time.monotonic_ns()
    before=joined_witness(process,binary,start,logs,expected,network)
    snap=proc.snapshot(process,binary,start,phase)
    snap["actual_held_or_queued_request_ownership"]="unavailable-from-passive-procfs"
    after=joined_witness(process,binary,start,logs,expected,network)
    capture_finish=time.monotonic_ns()
    need(before==after, "post-scope snapshot identity changed")
    result={"phase":phase,"before":before,"after":after,"snapshot":snap,
            "capture_started_ns":capture_start,"capture_finished_ns":capture_finish,
            "capture_duration_ns":capture_finish-capture_start,
            "snapshot_duration_ns":snap["finished_monotonic_ns"]-snap["started_monotonic_ns"]}
    # The caller retains the actual observation before enforcing time/shape.
    return result


def validate_joined_snapshot(record,expected,network):
    need(set(record)=={"phase","before","after","snapshot","capture_started_ns","capture_finished_ns",
                       "capture_duration_ns","snapshot_duration_ns"} and record["phase"] in JOINED_PHASES,
         "wrong exact post-scope snapshot schema")
    witness={"identity":expected,"threads":[expected["pid"]],"status_threads":1,
             "fd_ids":[0,1,2],"fd_kinds":["control-pipe","stdout-file","stderr-file"],
             "stdin_same_pipe":True,"network":network}
    need(record["before"]==record["after"]==witness, "detached sole-thread/FD/network witness")
    snap=record["snapshot"]
    validate_maps(snap)
    need(snap["phase"]==record["phase"] and snap["actual_held_or_queued_request_ownership"]=="unavailable-from-passive-procfs"
         and snap["status_bytes_except_threads"]["Threads"]==1
         and snap["fd_categories"]=={"enumerated":3,"categories":{"pipe":1,"other":2},
                                     "not_owned_or_queued_requests":True}
         and all(type(record[k]) is int and record[k]>=0 for k in
                 ("capture_started_ns","capture_finished_ns","capture_duration_ns","snapshot_duration_ns"))
         and record["capture_started_ns"]<=snap["started_monotonic_ns"]<=snap["finished_monotonic_ns"]
             <=record["capture_finished_ns"]
         and record["capture_duration_ns"]==record["capture_finished_ns"]-record["capture_started_ns"]
         and record["snapshot_duration_ns"]==snap["finished_monotonic_ns"]-snap["started_monotonic_ns"]
         and 0<=record["snapshot_duration_ns"]<=record["capture_duration_ns"]<=SNAPSHOT_LIMIT_NS,
         "wrong sole-thread post-scope proc observation or bounded capture duration")


def emit(process,binary,start,stdout,previous,command,stage,quiet,expected,timeout):
    proc.same_process(process,binary,start)
    lines,raw=stdout_lines(stdout)
    need(lines==previous and raw.endswith(b"\n"),"unexpected pre-command stdout")
    sent=time.monotonic_ns()
    need(command in ("D","C","R") and process.stdin.write(command.encode("ascii"))==1,
         "wrong bounded fixed post-scope command")
    process.stdin.flush()
    deadline=sent+timeout
    while time.monotonic_ns()<=deadline:
        current,raw=stdout_lines(stdout)
        need(current[:len(previous)]==previous and len(current)<=len(previous)+1,
             "unexpected post-scope stdout roster")
        if len(current)==len(previous)+1 and raw.endswith(b"\n"):
            marker=current[-1]
            record=parse_joined(marker,stage,quiet,expected)
            proc.same_process(process,binary,start)
            seen=time.monotonic_ns()
            need(sent<=seen<=deadline,"post-scope marker deadline exceeded")
            return {"command":command,"sent_ns":sent,"seen_ns":seen,"marker":marker,"record":record}
        need(process.poll() is None,"fixture exited before exact post-scope marker")
        time.sleep(0.005)
    raise ValueError("missing exact bounded post-scope marker")


def apply_intervention(row,cell,server,binary,start,logs,port):
    need(row["arm"] in TREATMENT and row["client_exit_code"]==0 and row["server_network_witness_after"]
         ==row["server_network_witness_before"],"intervention without exact drained measured server")
    quiet=row["snapshots"][-1]["owner"]["record"]
    expected=row["unpaced_waits"]+cell[5]//2
    need(expected=={1000:9216,8000:25088}[cell[3]],"wrong fixed request cohort")
    identity=row["server_process_identity"]
    network=row["server_network_witness_after"]
    lines=[f"READY {port}",*row["owner_stdout"]]
    result={"commands":[],"snapshots":[],"timing":None}
    row["intervention"]=result
    stop=emit(server,binary,start,logs/"server.stdout.log",lines,"D",1,quiet,expected,BARRIER_TIMEOUT_NS)
    result["commands"].append(stop)
    wait_single_thread(server,binary,start,identity)
    baseline=joined_snapshot(server,binary,start,logs,identity,network,JOINED_PHASES[0])
    result["snapshots"].append(baseline)
    validate_joined_snapshot(baseline,identity,network)
    command=TREATMENT[row["arm"]]
    change=emit(server,binary,start,logs/"server.stdout.log",lines+[stop["marker"]],
                command,2,quiet,expected,ACTION_TIMEOUT_NS)
    result["commands"].append(change)
    post=joined_snapshot(server,binary,start,logs,identity,network,JOINED_PHASES[1])
    result["snapshots"].append(post)
    # Refuse the exact rate at the first missed immediate observation.
    immediate=post["snapshot"]["started_monotonic_ns"]-change["seen_ns"]
    result["timing"]={"action_marker_to_post_snapshot_start_ns":immediate,
                      "capture_durations_ns":[v["capture_duration_ns"] for v in result["snapshots"]],
                      "snapshot_durations_ns":[v["snapshot_duration_ns"] for v in result["snapshots"]]}
    validate_joined_snapshot(post,identity,network)
    need(0<=immediate<=IMMEDIATE_LIMIT_NS,"immediate post-action observation deadline missed")
    anchor=post["snapshot"]["finished_monotonic_ns"]+1_000_000_000
    time.sleep(max(0,(anchor-time.monotonic_ns())/1e9))
    later=joined_snapshot(server,binary,start,logs,identity,network,JOINED_PHASES[2])
    result["snapshots"].append(later)
    result["timing"]={"action_marker_to_post_snapshot_start_ns":immediate,
                      "capture_durations_ns":[v["capture_duration_ns"] for v in result["snapshots"]],
                      "snapshot_durations_ns":[v["snapshot_duration_ns"] for v in result["snapshots"]]}
    validate_joined_snapshot(later,identity,network)
    current,raw=stdout_lines(logs/"server.stdout.log")
    need(current==lines+[stop["marker"],change["marker"]] and raw.endswith(b"\n"),
         "unexpected stdout before final command")
    sent=time.monotonic_ns()
    need(server.stdin.write(b"X")==1,"short final fixed control byte")
    server.stdin.flush()
    result["commands"].append({"command":"X","sent_ns":sent})
    validate_intervention(row,cell)


def validate_intervention(row,cell):
    if row["arm"] not in TREATMENT:
        need(row["intervention"] is None and row["server_process_identity"] is None,
             "original U image received allocator intervention")
        return
    need(row["client_exit_code"]==0 and row["server_process_identity"] is not None,
         "intervention missing client/process evidence")
    i=row["intervention"]
    need(type(i) is dict and set(i)=={"commands","snapshots","timing"}
         and len(i["commands"])==3 and len(i["snapshots"])==3,
         "incomplete exact post-scope intervention")
    d,t,x=i["commands"]
    need([v["command"] for v in (d,t,x)]==["D",TREATMENT[row["arm"]],"X"]
         and set(x)=={"command","sent_ns"} and all(set(v)=={"command","sent_ns","seen_ns","marker","record"}
                                                    for v in (d,t)),
         "wrong exact command roster or multiplicity")
    expected=row["unpaced_waits"]+cell[5]//2
    quiet=row["snapshots"][-1]["owner"]["record"]
    need(expected=={1000:9216,8000:25088}[cell[3]]
         and d["record"]==parse_joined(d["marker"],1,quiet,expected)
         and t["record"]==parse_joined(t["marker"],2,quiet,expected),
         "detached identical closed and drained queue")
    identity=row["server_process_identity"]
    need(set(identity)=={"pid","start","proc","exe","stdin_pipe"} and type(identity["pid"]) is int and identity["pid"]>0
         and type(identity["start"]) is int and identity["start"]>0
         and all(type(v) is list and len(v)==2 and all(type(k) is int and k>0 for k in v)
                 for v in (identity["proc"],identity["exe"]))
         and type(identity["stdin_pipe"]) is list and len(identity["stdin_pipe"])==2
         and type(identity["stdin_pipe"][0]) is int and identity["stdin_pipe"][0]>=0
         and type(identity["stdin_pipe"][1]) is int and identity["stdin_pipe"][1]>0
         and identity["exe"]==row["physical_files"]["server"],
         "wrong exact post-scope process identity")
    need([v["phase"] for v in i["snapshots"]]==list(JOINED_PHASES),"wrong post-scope snapshot order")
    for v in i["snapshots"]:
        validate_joined_snapshot(v,identity,row["server_network_witness_after"])
    b,p,l=i["snapshots"]
    base,post,later=[v["snapshot"] for v in (b,p,l)]
    immediate=post["started_monotonic_ns"]-t["seen_ns"]
    need(i["timing"]=={"action_marker_to_post_snapshot_start_ns":immediate,
                       "capture_durations_ns":[v["capture_duration_ns"] for v in i["snapshots"]],
                       "snapshot_durations_ns":[v["snapshot_duration_ns"] for v in i["snapshots"]]}
         and 0<=immediate<=IMMEDIATE_LIMIT_NS
         and row["client_finished_ns"]<=row["snapshots"][-1]["finished_monotonic_ns"]<=d["sent_ns"]<=d["seen_ns"]
         <=b["capture_started_ns"]<=base["started_monotonic_ns"]<=base["finished_monotonic_ns"]
         <=b["capture_finished_ns"]<=t["sent_ns"]<=t["seen_ns"]
         <=p["capture_started_ns"]<=post["started_monotonic_ns"]<=post["finished_monotonic_ns"]
         <=p["capture_finished_ns"]<=l["capture_started_ns"]<=later["started_monotonic_ns"]
         <=later["finished_monotonic_ns"]<=l["capture_finished_ns"]<=x["sent_ns"]
         and post["finished_monotonic_ns"]+1_000_000_000<=later["started_monotonic_ns"]
         and d["seen_ns"]-d["sent_ns"]<=BARRIER_TIMEOUT_NS
         and t["seen_ns"]-t["sent_ns"]<=ACTION_TIMEOUT_NS
         and 0<=later["started_monotonic_ns"]-post["finished_monotonic_ns"]-1_000_000_000<=500_000_000,
         "post-scope command/snapshot ordering or time budget refused")


EARLY_CONTROLS=(("eof",b"",0),("early-d",b"D",0),("early-c",b"C",0),
                ("early-r",b"R",0),("early-x",b"X",0),("unknown",b"?",0),
                ("seventh-s",b"SSSSSSS",6))


def verify_early_controls(output,records,binary_identity,network):
    need(type(records) is list and len(records)==len(EARLY_CONTROLS)
         and output.is_dir() and not output.is_symlink()
         and {p.name for p in output.iterdir()}=={v[0] for v in EARLY_CONTROLS},
         "incomplete actual early command refusal controls")
    for record,(name,payload,snapshots) in zip(records,EARLY_CONTROLS):
        d=output/name
        need(set(record)=={"name","input_hex","binary_identity","network","exit_code",
                            "port","stdout","stderr"}
             and record["name"]==name and record["input_hex"]==payload.hex()
             and record["binary_identity"]==binary_identity and record["network"]==network
             and type(record["exit_code"]) is int and 0<record["exit_code"]<=255,
             "wrong exact real early-command control outcome")
        need(d.is_dir() and not d.is_symlink() and {p.name for p in d.iterdir()}
             =={"stdout.log","stderr.log"} and all(p.is_file() and not p.is_symlink() for p in d.iterdir()),
             "wrong retained early-command diagnostic file roster")
        stdout,raw=stdout_lines(d/"stdout.log")
        err=proc.read_bounded(d/"stderr.log",8192)
        need(raw.endswith(b"\n") and record["stdout"]=={"bytes":len(raw),"sha256":hashlib.sha256(raw).hexdigest()}
             and record["stderr"]=={"bytes":len(err),"sha256":hashlib.sha256(err).hexdigest()}
             and len(stdout)==snapshots+2 and exact_ready(stdout[0])==record["port"]
             and stdout[-1]==f"RSS-CONTROL-REFUSED 1 {snapshots}",
             "missing exact source-produced early refusal marker")
        for seq,line in enumerate(stdout[1:-1],1):
            owner=passive.parse_owner(line,seq,0)
            need(all(owner[k]==0 for k in ("queued","capacity","submitted","taken","completed",
                                           "max_queued","checkpoint","failed","closed")),
                 "unexpected request or allocation in empty control fixture")


def actual_early_controls(binary,output,env,placement,network):
    output.mkdir()
    records=[]
    identity=run.binary_identity({"server":binary})["server"]
    cell=CELLS[0]
    opts=prior.diagnostic_for(cell,placement,"owned-1")
    for name,payload,_ in EARLY_CONTROLS:
        d=output/name
        d.mkdir()
        process=None
        try:
            with (d/"stdout.log").open("x") as out,(d/"stderr.log").open("x") as err:
                command=run.server_command(binary,opts)+["--allocator-rate=1000"]
                command,child_env=run.pinned(command,env,placement["server"])
                process=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=out,stderr=err,env=child_env)
                port=run.await_port(process,d/"stdout.log")
                lines,raw=stdout_lines(d/"stdout.log")
                need(lines==[f"READY {port}"] and raw.endswith(b"\n"),"early control not independently ready")
                start=proc.pid_start(Path("/proc")/str(process.pid))
                proc.same_process(process,binary,start)
                need(bound_network(process.pid)==network,"early control outside exact private namespace")
                if payload:
                    need(process.stdin.write(payload)==len(payload),"short finite control input")
                    process.stdin.flush()
                process.stdin.close()
                code=process.wait(timeout=run.SERVER_TIMEOUT)
            stdout=proc.read_bounded(d/"stdout.log",8192)
            stderr=proc.read_bounded(d/"stderr.log",8192)
            records.append({"name":name,"input_hex":payload.hex(),"binary_identity":identity,"network":network,
                            "exit_code":code,"port":port,
                            "stdout":{"bytes":len(stdout),"sha256":hashlib.sha256(stdout).hexdigest()},
                            "stderr":{"bytes":len(stderr),"sha256":hashlib.sha256(stderr).hexdigest()}})
            json_write(output.parent/"early-controls.json",records)
        finally:
            if process is not None and process.poll() is None:
                try:
                    if process.stdin is not None and not process.stdin.closed:
                        process.stdin.close()
                finally:
                    if process.poll() is None:
                        process.kill()
                    process.wait(timeout=10)
        need(run.binary_identity({"server":binary})["server"]==identity,"control binary changed")
    verify_early_controls(output,records,identity,network)
    return records


def sample(rep, cell, arm, binary, client_binary, output, env, placement):
    label, workload, delay, rate, clients, requests = cell
    need(cell in CELLS and workload == "mixed" and delay == 20 and clients == 512 and requests % 1024 == 0,
         "wrong exact prospective diagnostic cell")
    watch, instrumented = arm_mode(arm)
    logs = output / f"{rep}-{label}-{arm}"
    logs.mkdir()
    receipt = logs / "owner-memory.json"
    files = {"server":binary, "client":client_binary}
    identity = run.binary_identity(files)
    physical = {k:[p.stat().st_dev,p.stat().st_ino] for k,p in files.items()}
    row = {"schema":"fang-565-postjoin-allocator-v1", "status":"incomplete", "rep":rep, "cell":label,
           "arm":arm, "binary_identity":identity, "physical_files":physical, "placement":placement,
           "offered_rate":rate, "clients":clients, "requests":requests, "batch":prior.BATCH,
           "snapshots":[], "owner_stdout":[], "sample_errors":[], "server_exit_code":None,
           "client_exit_code":None, "not_production_timing":True,
           "server_process_identity":None,"intervention":None}
    opts = prior.diagnostic_for(cell, placement, "base-1" if IMAGE[arm]=="base" else "owned-1")
    server = client = None
    max_waits = (clients * max(4,1024//clients) + requests) // 2
    def capture(phase, start, port, client_process=None, offset=None):
        opened = time.monotonic_ns()
        try:
            alive = None if client_process is None else client_process.poll() is None
            need(client_process is None or alive, "client completed before observation")
            owner = receive_owner(server,binary,start,logs/"server.stdout.log",port,
                                  len(row["snapshots"])+1,max_waits,row["owner_stdout"]) if instrumented else None
            snap = proc.snapshot(server,binary,start,phase,alive,offset)
            snap["actual_held_or_queued_request_ownership"] = "unavailable-from-passive-procfs"
            snap.update(capture_started_ns=opened, owner=owner,
                        client_alive_at_snapshot_end=None if client_process is None else client_process.poll() is None)
            if offset is not None:
                scheduled = row["client_spawned_ns"] + int(offset * 1e9)
                snap["offset_lateness_ns"] = opened - scheduled
            row["snapshots"].append(snap)
        except (OSError,ValueError,TypeError,KeyError,IndexError) as error:
            row["sample_errors"].append({"phase":phase,"reason":type(error).__name__})
        json_write(receipt,row)

    try:
        with (logs/"server.stdout.log").open("x") as out,(logs/"server.stderr.log").open("x") as err:
            command=run.server_command(binary,opts)
            if arm in TREATMENT:
                command.append({1000:"--allocator-rate=1000",8000:"--allocator-rate=8000"}[rate])
            server_cmd,server_env = run.pinned(command,env,placement["server"])
            server = subprocess.Popen(server_cmd,stdin=subprocess.PIPE,stdout=out,stderr=err,env=server_env)
            try:
                port = run.await_port(server,logs/"server.stdout.log")
                rows,raw = stdout_lines(logs/"server.stdout.log")
                need(rows == [f"READY {port}"] and raw.endswith(b"\n") and exact_ready(rows[0]) == port,
                     "wrong actual initial ready record")
                start = proc.pid_start(Path("/proc")/str(server.pid))
                proc.same_process(server,binary,start)
                if arm in TREATMENT:
                    row["server_process_identity"]=process_identity(server,binary,start)
                row["server_network_witness_before"] = bound_network(server.pid)
                time.sleep(0.25)
                if watch:
                    capture("idle-listener-ready",start,port)
                warm_scope = bound_network(server.pid)
                row["warmup_tcp"] = {"before":run.tcp_snapshot(),"network_before":warm_scope}
                waits = 0
                for phase,count,workers,batch in (("readiness",1,1,1),
                         ("warmup",max(4,1024//clients),clients,opts["batch"])):
                    result,_ = run.request_phase(client_binary,port,workload,workers,count,batch,logs,phase,env,
                                                 cpus=placement["client"])
                    row[phase] = result
                    waits += validate_phase(result,read_json(logs/(phase+".json")),workers,count,batch,delay)
                    json_write(receipt,row)
                need(waits + requests//2 == max_waits, "unexpected exact unpaced model wait count")
                row["unpaced_waits"] = waits
                row["warmup_tcp"]["after"] = run.tcp_snapshot()
                row["warmup_tcp"]["network_after"] = bound_network(server.pid)
                need(row["warmup_tcp"]["network_after"]==warm_scope,"detached warmup TCP network namespace")
                if watch:
                    capture("post-warm",start,port)
                command = [client_binary,"-port",str(port),"-workload",workload,"-clients",str(clients),
                           "-requests",str(requests//clients),"-batch",str(opts["batch"]),
                           "-stagger","0ms","-rate",str(rate)]
                command,client_env = run.pinned(command,env,placement["client"])
                tcp_scope = bound_network(server.pid)
                row["tcp"] = {"before":run.tcp_snapshot(),"network_before":tcp_scope}
                row["context_switches"] = {"before":switches(server.pid)}
                row["cpu_window"] = {"before":run.cpu_snapshot(server.pid),
                                     "ticks_per_second":os.sysconf("SC_CLK_TCK")}
                with (logs/"measurement.json").open("x") as co,(logs/"measurement.stderr.log").open("x") as ce:
                    spawned = time.monotonic()
                    row["client_spawned_ns"] = int(spawned*1e9)
                    client = subprocess.Popen(command,stdout=co,stderr=ce,env=client_env)
                    try:
                        if watch:
                            for fraction,phase in ((1/3,PHASES[2]),(2/3,PHASES[3])):
                                offset = requests/rate*fraction
                                time.sleep(max(0,spawned+offset-time.monotonic()))
                                capture(phase,start,port,client,offset)
                        row["client_exit_code"] = client.wait(timeout=max(1,run.CLIENT_TIMEOUT-(time.monotonic()-spawned)))
                        row["client_finished_ns"] = time.monotonic_ns()
                    finally:
                        if client.poll() is None:
                            client.kill()
                            row["client_exit_code"] = client.wait(timeout=10)
                row["cpu_window"]["after"] = run.cpu_snapshot(server.pid)
                row["tcp"]["after"] = run.tcp_snapshot()
                row["context_switches"]["after"] = switches(server.pid)
                row["peak_rss"] = run.peak_rss(server.pid)
                proc.same_process(server,binary,start)
                row["tcp"]["network_after"] = bound_network(server.pid)
                need(row["tcp"]["network_after"]==tcp_scope,"detached measured TCP network namespace")
                if watch:
                    capture("post-drain",start,port)
                time.sleep(1.0)
                if watch:
                    capture("quiescent-1s",start,port)
                row["server_network_witness_after"] = bound_network(server.pid)
                row["validated"] = measured_result(row,read_json(logs/"measurement.json"),cell)
                need(not row["sample_errors"], "one or more exact observations failed")
                validate_observations(row,cell)
                if arm in TREATMENT:
                    apply_intervention(row,cell,server,binary,start,logs,port)
                validate_intervention(row,cell)
            finally:
                server.stdin.close()
                try:
                    row["server_exit_code"] = server.wait(timeout=run.SERVER_TIMEOUT)
                except subprocess.TimeoutExpired:
                    server.kill()
                    row["server_exit_code"] = server.wait(timeout=10)
                    row["sample_errors"].append({"phase":"shutdown","reason":"forced-kill"})
        need(row["server_exit_code"] == 0 and all((logs/name).is_file() and not (logs/name).is_symlink()
             and (logs/name).stat().st_size==0 for name in
             ("server.stderr.log","readiness.stderr.log","warmup.stderr.log","measurement.stderr.log")),
             "fixture shutdown or stderr refused")
        lines,raw = stdout_lines(logs/"server.stdout.log")
        markers=[] if row["intervention"] is None else [x["marker"] for x in row["intervention"]["commands"][:2]]
        need(raw.endswith(b"\n") and lines == [f"READY {port}", *row["owner_stdout"], *markers]
             and len(row["owner_stdout"]) == (6 if watch and instrumented else 0),
             "wrong final exact stdout/owner protocol roster")
        row["stdout_sha256"] = hashlib.sha256(raw).hexdigest()
        row["status"] = "observed-load-refused" if row["validated"]["flags"] else "observed-diagnostic"
    except (OSError,ValueError,KeyError,TypeError,RuntimeError,IndexError,subprocess.TimeoutExpired) as error:
        row["status"] = "refused-diagnostic"
        row["sample_errors"].append({"phase":"diagnostic","reason":type(error).__name__})
    finally:
        if client is not None and client.poll() is None:
            client.kill()
            row["client_exit_code"] = client.wait(timeout=10)
        if server is not None and server.poll() is None:
            server.kill()
            row["server_exit_code"] = server.wait(timeout=10)
            row["status"] = "refused-diagnostic"
    need(run.binary_identity(files)==identity and physical=={k:[p.stat().st_dev,p.stat().st_ino] for k,p in files.items()},
         "sample source binary identity changed")
    row["raw_files"] = {name:{"bytes":(logs/name).stat().st_size,"sha256":prior.digest(logs/name)}
                        for name in ("server.stdout.log","server.stderr.log","readiness.json","readiness.stderr.log",
                                     "warmup.json","warmup.stderr.log","measurement.json","measurement.stderr.log")
                        if (logs/name).is_file() and not (logs/name).is_symlink()}
    json_write(receipt,row)
    return {"rep":rep,"cell":label,"arm":arm,"status":row["status"],"receipt":str(receipt.relative_to(output)),
            "receipt_sha256":prior.digest(receipt),"binary_identity":identity,"flags":row.get("validated",{}).get("flags"),
            "sample_errors":row["sample_errors"]}


def replay_sample(output, descriptor, rep, cell, arm, identity):
    label=cell[0]
    directory=output/f"{rep}-{label}-{arm}"
    path=directory/"owner-memory.json"
    need(descriptor["receipt"] == str(path.relative_to(output)) and descriptor["receipt_sha256"] == prior.digest(path)
         and descriptor["rep"] == rep and descriptor["cell"] == label and descriptor["arm"] == arm,
         "detached exact sample receipt")
    row=read_json(path)
    need(row["schema"]=="fang-565-postjoin-allocator-v1" and row["rep"]==rep and row["cell"]==label
         and row["arm"]==arm and row["binary_identity"]==identity==descriptor["binary_identity"]
         and row["offered_rate"]==cell[3] and row["clients"]==cell[4] and row["requests"]==cell[5]
         and row["batch"]==prior.BATCH and row["not_production_timing"] is True
         and row["status"]==descriptor["status"] and row["sample_errors"]==descriptor["sample_errors"],
         "wrong exact row identity")
    paths=list(directory.iterdir())
    need(all(p.is_file() and not p.is_symlink() for p in paths), "nonregular retained sample member")
    need(row["raw_files"] == {p.name:{"bytes":p.stat().st_size,"sha256":prior.digest(p)}
         for p in paths if p.name!="owner-memory.json"}, "wrong retained raw sample file inventory")
    if row["status"] == "refused-diagnostic":
        need(row["sample_errors"], "silent refused diagnostic")
        return row
    need(row["status"] in ("observed-diagnostic","observed-load-refused") and not row["sample_errors"]
         and row["server_exit_code"]==row["client_exit_code"]==0 and set(row["raw_files"])=={
            "server.stdout.log","server.stderr.log","readiness.json","readiness.stderr.log","warmup.json",
            "warmup.stderr.log","measurement.json","measurement.stderr.log"},
         "incomplete positive diagnostic sample")
    lines,raw=stdout_lines(directory/"server.stdout.log")
    markers=[] if row["intervention"] is None else [x["marker"] for x in row["intervention"]["commands"][:2]]
    need(exact_ready(lines[0]) > 0 and raw.endswith(b"\n")
         and lines[1:]==row["owner_stdout"]+markers and hashlib.sha256(raw).hexdigest()==row["stdout_sha256"]
         and all((directory/name).stat().st_size==0 for name in row["raw_files"] if name.endswith("stderr.log")),
         "detached exact fixture stdout or unexpected stderr")
    waits=validate_phase(row["readiness"],read_json(directory/"readiness.json"),1,1,1,cell[2])
    waits+=validate_phase(row["warmup"],read_json(directory/"warmup.json"),cell[4],max(4,1024//cell[4]),prior.BATCH,cell[2])
    need(waits==row["unpaced_waits"], "wrong raw unpaced wait count")
    result=measured_result(row,read_json(directory/"measurement.json"),cell)
    need(row["validated"]==result and descriptor["flags"]==result["flags"]
         and (row["status"]=="observed-load-refused")==bool(result["flags"]),
         "wrong raw diagnostic load replay")
    validate_observations(row,cell)
    validate_intervention(row,cell)
    return row

