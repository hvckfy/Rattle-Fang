#!/usr/bin/env python3
"""One predeclared 24-row closed-loop worker/slot residency diagnostic."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import resource
import selectors
import shutil
import signal
import statistics
import subprocess
import sys
import tempfile
import time

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import observe as obs
import host
import strict_build_inputs as strict
import strict_graph as graph
import exchange_proof as exchange
import verify_owner

BASE="1d9f740dca1430ea5ce5086a0c7fe2598274ce6e"
TREE="a5d1b89ca3440a4740a3581afc2e43d5f0dfd74d"
FIXTURE="worker-residency"
NATIVE_INVENTORY="604ff3ccdefad200ee2399c6c4f7c589039cf739a3321f8d87cac689cb89198d"
GEOMETRIES={"A":(64,1024),"B":(1024,64),"C":(1024,1024)}
CLIENTS=1024
REQUESTS_PER_CLIENT=64
BATCH=16
WARMUP_PER_CLIENT=4
PHASES=("P0","P1","P2","P3")
BLOCKS=(((0,"ABC"),(20,"CBA")),((20,"ABC"),(0,"CBA")),
        ((0,"BCA"),(20,"ACB")),((20,"BCA"),(0,"ACB")))
SEC=10**9
ROW_CAP=120*SEC
TOTAL_CAP=3480*SEC
CORE_CAP=5*SEC
PAGE_CAP=SEC
START_CAP=15*SEC
QUIET=6*SEC
QUIET_SLACK=SEC
RAW_CAP=4*1024*1024
NET_NAME="fang-231-worker-residency-v1"

def need(ok,reason):
    obs.need(ok,reason)

def sha(data):
    return hashlib.sha256(data).hexdigest()

def safe_failure(error):
    # Obs.Refused is raised only by fixed source literals. Do not retain
    # exception messages from procfs, Python, the child or host utilities.
    return (error.args[0] if isinstance(error,obs.Refused) and len(error.args)==1
            and type(error.args[0]) is str and re.fullmatch(r"[a-z0-9-]{1,80}",error.args[0])
            else "unclassified")

def raw(path,cap=128*1024*1024,empty=False):
    need(path.is_file() and not path.is_symlink(),"regular-retained-evidence")
    return obs.read(path,cap,empty)

def identity(path,cap=128*1024*1024):
    return strict.digest(raw(path,cap))

def json_read(path,cap=128*1024*1024):
    return strict.exact_json(raw(path,cap))

def save(path,value):
    strict.write_new(path,strict.canonical_json(value))

def context():
    return {"research_commit":os.environ["GITHUB_SHA"],"run_id":os.environ["GITHUB_RUN_ID"],
            "attempt":os.environ["GITHUB_RUN_ATTEMPT"],"base":BASE,"base_tree":TREE}

def schedule():
    result=[]
    for block,parts in enumerate(BLOCKS,1):
        for delay,order in parts:
            for geometry in order:
                workers,queue=GEOMETRIES[geometry]
                result.append({"index":len(result)+1,"block":block,"geometry":geometry,"wait_ms":delay,
                               "workers":workers,"queue_capacity":queue,"total_slots":workers+queue,
                               "clients":CLIENTS,"requests_per_client":REQUESTS_PER_CLIENT,"batch":BATCH})
    return result

def row_dir(out,entry):
    return out/f"row-{entry['index']:02d}"

def read_native(out):
    gate=json_read(out/"native-base.json")
    record=json_read(out/"native-base/receipt.json")
    names=record["names"]
    n=out/"native-base"
    need(gate["schema"]=="fang-231-native-base-v1" and gate["research_commit"]==record["research_commit"]==context()["research_commit"]
         and gate["run_id"]==record["run_id"]==context()["run_id"] and gate["attempt"]==record["attempt"]==context()["attempt"]
         and gate["base"]==identity(n/"receipt.json") and gate["base_count"]==len(names)==293
         and gate["exact_complete_configured_native_roster"] is gate["actual_proofs_no_fallback_zero_axioms"] is gate["actual_exchange_no_fallback_zero_axioms"] is True
         and record["revision"]==BASE and record["tree"]==TREE and record["arm"]=="base"
         and record["native_inventory_sha256"]==NATIVE_INVENTORY and record["actual_no_fallback"] is True and record["actual_axiom_count"]==0
         and len(set(names))==293 and names==sorted(names) and record["graph_receipt"]==identity(n/"graph-receipt.json")
         and record["test_log"]==identity(n/"test-log.txt")
         and record["publication"]=={"byte_equal":True,**identity(n/"verdict.elf")}
         and raw(n/"verdict.elf")==raw(n/"published.elf") and not (n/"verdict.elf").samefile(n/"published.elf"),
         "exact-native-receipt")
    # The strict native gate already replays the actual graph, configured
    # list, fresh terminal and runfiles; rebind its original independent
    # exchange graph/physical wrapper and source bytes here as well.
    xctx={"head":BASE,"tree":TREE,"base":BASE,"arm":"base","run_id":context()["run_id"],
          "research_commit":context()["research_commit"],"attempt":context()["attempt"]}
    need(exchange.replay(n,record["exchange"],xctx,raw(HERE.parents[1]/"tests/exchange.rt"))==record["exchange"],
         "native-exchange-replay")
    return {"gate":identity(out/"native-base.json"),"receipt":identity(n/"receipt.json"),
            "native_count":293,"inventory_sha256":NATIVE_INVENTORY,"exchange":identity(n/"exchange-proof.json")}

def images(out,root):
    native=read_native(out)
    d=out/"strict/strict-base"
    source,report,projection,image=(json_read(d/(name+".json")) for name in ("source","graph","projection","image"))
    from check_native import artifact_identity
    server=root/"bin/base"; client=root/"bin/client"
    server_bytes=raw(server)
    need(server_bytes==raw(d/"verdict.elf")==raw(d/"published.elf") and not (d/"verdict.elf").samefile(d/"published.elf"),
         "strict-server-physical-bytes")
    artifact_identity(source,report,image,raw(d/"projection.json"),raw(d/"source.json"),server_bytes)
    replayed,used=graph.verify(projection,source)
    extra={"raw_graph_sha256","raw_graph_bytes","projection_sha256","negative_controls"}
    need(replayed=={k:v for k,v in report.items() if k not in extra} and sorted(used)==report["selected_action_indices"],
         "strict-graph-independent-replay")
    receipt=json_read(out/"strict-base-native.json")
    need(receipt["schema"]=="strict-worker-residency-native-1" and receipt["role"]==FIXTURE
         and receipt["revision"]==BASE and receipt["tree"]==TREE
         and receipt["no_fallback"] is receipt["byte_equal"] is receipt["full_fang_source_proof_bound"] is receipt["fixture_root_to_verdict_bound"] is receipt["full_pinned_std_logic_compiler_bound"] is True
         and receipt["declared_axiom_ledger"] is False
         and receipt["strict_graph_controls"]==list(graph.CONTROL_NAMES)
         and receipt["native_sha256"]==receipt["verdict_sha256"]==sha(server_bytes) and receipt["native_bytes"]==len(server_bytes)
         and receipt["manifest_sha256"]==identity(d/"source.json")["sha256"]
         and receipt["projection_sha256"]==identity(d/"projection.json")["sha256"]
         and receipt["exact_graph_report_sha256"]==identity(d/"graph.json")["sha256"]
         and receipt["image_receipt_sha256"]==identity(d/"image.json")["sha256"],
         "strict-server-receipt")
    go=raw(client)
    need(go.startswith(b"\x7fELF") and go==raw(out/"client.elf") and not client.samefile(out/"client.elf"),"unchanged-client-physical")
    fixed=verify_owner.FIXED
    for name in ("benchmarks/client/main.go","benchmarks/client/main_test.go","benchmarks/gin/go.mod"):
        need(strict.git_blob(raw(HERE.parents[1]/name))==fixed[name],"unchanged-client-source")
    # Build log/test terminal bind to exact fixed source and retained image.
    need(raw(out/"client-tests.log",1024*1024).startswith(b"ok ") or raw(out/"client-tests.log",1024*1024).startswith(b"ok\t"),"fresh-go-test-terminal")
    return {"native":native,"fixture":source["fixture"],"server":strict.digest(server_bytes),"client":strict.digest(go),
            "strict_receipt":identity(out/"strict-base-native.json"),
            "strict_source":identity(d/"source.json"),"strict_projection":identity(d/"projection.json"),
            "strict_graph":identity(d/"graph.json"),"strict_image":identity(d/"image.json"),
            "client_test_log":identity(out/"client-tests.log"),"client_source_pin":fixed["benchmarks/client/main.go"],
            "client_test_source_pin":fixed["benchmarks/client/main_test.go"]}

def pinned(argv,cpus):
    return ["taskset","-c",",".join(map(str,cpus)),*map(str,argv)]

def kill_wait(process):
    if process.poll() is None:
        os.killpg(process.pid,signal.SIGKILL)
        process.wait(timeout=8)
    need(process.poll() is not None,"child-cleanup-failed")

def temp_bytes(file,cap,empty=True):
    size=os.fstat(file.fileno()).st_size
    need((empty or size>0) and size<=cap,"child-output-bounds")
    file.seek(0)
    data=file.read(cap+1)
    need(len(data)==size,"child-output-size")
    return data

def ready_port(process,deadline):
    result=b""
    with selectors.DefaultSelector() as sel:
        sel.register(process.stdout,selectors.EVENT_READ)
        while b"\n" not in result:
            remaining=(deadline-time.monotonic_ns())/SEC
            need(remaining>0 and process.poll() is None and bool(sel.select(remaining)),"server-ready-timeout")
            part=os.read(process.stdout.fileno(),128-len(result))
            need(part and len(result)+len(part)<=128,"server-ready-framing")
            result+=part
    match=re.fullmatch(rb"READY ([1-9][0-9]{0,4})\n",result)
    need(match is not None and 1<=int(match[1])<=65535,"server-ready-framing")
    return int(match[1])

def listener_identity(process,server,start,port,cpus):
    root=host.same_process(process,server,start)
    obs.proc_identity(root,start,server,cpus)
    row=host.run.read_queue(port)
    fd=host.run.correlate_socket(root/"fd",row["inode"])
    link=f"socket:[{row['inode']}]"
    need(os.readlink(root/"fd"/fd)==link and row["recv_q"]==0 and row["send_q"]==4096,"exact-listener-ownership")
    return link,host.listener_receipt(row,True)

def process_memory(root):
    # VmRSS/HWM and rollup are distinct kernel observations. Do not equate.
    s=obs.status(root)
    return {"status_bytes":obs.bytes_fields(s,obs.MEM),
            "rollup_bytes":obs.bytes_fields(obs.field_map(obs.lines(root/"smaps_rollup",64*1024)),obs.ROLL),
            "threads":obs.uint(s.get("Threads",""))}

def mapping_read(root,binary):
    st=binary.stat()
    return obs.smaps(obs.read(root/"smaps",16*1024*1024).decode("ascii","strict"),
                     (os.major(st.st_dev),os.minor(st.st_dev),st.st_ino))

def complete_park(root,process,binary,start,cpus,workers,listener,stdin_link,deadline):
    # Bounded initial startup only; this is before any HTTP request, not
    # repeated acceptance measurement until a favorable row appears.
    while True:
        obs.within(deadline)
        obs.proc_identity(root,start,binary,cpus)
        try:
            fds=obs.fd_roster(root,deadline)
            pipe=obs.pipe_identity(os.fstat(process.stdin.fileno()),(root/"fd/0").stat())
            need(fds.get(0)==stdin_link,"controller-pipe-link")
            tasks=obs.read_cohort(root,process.pid,workers,cpus,deadline)
            park=obs.parked(tasks,process.pid,workers,fds,listener,stdin_link)
            return tasks,fds,park,pipe
        except (OSError,obs.Refused):
            need(process.poll() is None and time.monotonic_ns()+50_000_000<deadline,"startup-parked-cohort-timeout")
            time.sleep(.05)

def snapshot(process,binary,start,cpus,workers,listener,stdin_link,phase,initial=None,origin=None,page0=None,sink=None):
    begin=time.monotonic_ns(); deadline=begin+CORE_CAP
    root=host.same_process(process,binary,start)
    obs.proc_identity(root,start,binary,cpus)
    mem=process_memory(root)  # First memory observation, before mapping/cohort traversal.
    result={**mem,"phase":phase,"offset_ns":begin-origin if origin is not None else 0,
            "observation_complete":False,"scope":"process RSS/PSS; excludes kernel and other processes"}
    if sink is not None:sink[phase]=result  # retain raw safe memory even if later cohort/quiet validation refuses
    need(mem["threads"]==workers+2,"phase-thread-count")
    required=phase in ("P0","P3")
    vanished=0
    if required:
        if initial is None:
            fds=obs.fd_roster(root,deadline)
            pipe=obs.pipe_identity(os.fstat(process.stdin.fileno()),(root/"fd/0").stat())
            tasks=obs.read_cohort(root,process.pid,workers,cpus,deadline)
            park=obs.parked(tasks,process.pid,workers,fds,listener,stdin_link)
        else:
            tasks,fds,park,pipe=initial
            need(obs.fd_roster(root,deadline)==fds and obs.pipe_identity(os.fstat(process.stdin.fileno()),(root/"fd/0").stat())==pipe,
                 "startup-snapshot-fd-changed")
        need(fds.get(0)==stdin_link,"controller-pipe-link")
    else:
        fds,vanished=obs.active_fd_roster(root,deadline)
        tasks=obs.read_cohort(root,process.pid,workers,cpus,deadline,roles=False)
        park=pipe=None
    maps=mapping_read(root,binary)
    result.update(fd_types=obs.fd_counts(fds,listener),
                  fd_observation={"vanished_during_active_snapshot":vanished,"stable_required":required},
                  mappings=obs.map_summary(maps),
                  stack_pointer_containing_vmas=obs.observed_stack_maps(maps,tasks))
    private={"tasks":tasks,"fd":fds,"parked":park,"pipe":pipe,"anchors":{},"flags":{}}
    if required:
        # Optional page survey at P0/P3 only. At most two reads per
        # neighborhood, one fixed page deadline; any unavailable subset
        # stays separate from otherwise valid whole-process RSS.
        anchors={}; flags={}; reason="available"
        try:
            anchors=obs.anchors_for(maps,tasks,park,workers)
            if page0 is not None:
                anchors={tid:value for tid,value in anchors.items() if page0["anchors"].get(tid)==value}
            page_deadline=min(deadline-500_000_000,time.monotonic_ns()+PAGE_CAP)
            first=obs.flag_pass(root,anchors,page_deadline)
            second=obs.flag_pass(root,anchors,page_deadline)
            flags={tid:v for tid,v in first.items() if second.get(tid)==v}
        except (OSError,ValueError,UnicodeError,OverflowError):
            anchors={}; flags={}; reason="optional-page-read-or-eligibility-refused"
        end_tasks=obs.read_cohort(root,process.pid,workers,cpus,deadline)
        end_fds=obs.fd_roster(root,deadline)
        end_park=obs.parked(end_tasks,process.pid,workers,end_fds,listener,stdin_link)
        end_pipe=obs.pipe_identity(os.fstat(process.stdin.fileno()),(root/"fd/0").stat())
        need(end_fds==fds and end_pipe==pipe,"phase-parked-fd-changed")
        result["parked"]=obs.parked_receipt(park,end_park,workers)
        stable_map_identity=False
        try:
            end_maps=mapping_read(root,binary)
            stable_map_identity=[r["identity"] for r in maps]==[r["identity"] for r in end_maps]
            end_anchors=obs.anchors_for(end_maps,end_tasks,end_park,workers)
            if not stable_map_identity:
                reason="optional-mapping-bracket-changed"; flags={}
            else:
                flags={tid:v for tid,v in flags.items() if anchors.get(tid)==end_anchors.get(tid)}
        except (OSError,ValueError,UnicodeError):
            flags={}; reason="optional-anchor-bracket-refused"
        result["map_identity_stable_in_bracket"]=stable_map_identity
        private["anchors"]={tid:anchors[tid] for tid in flags}
        private["flags"]=flags
        result["optional_page_phase"]={"status":reason if reason!="available" else ("full" if len(flags)==workers else "partial-or-unavailable"),
                                       "candidate_anchors":len(anchors),"stable_flags":len(flags),
                                       "expected_workers":workers,"no_addresses_or_low_bits_retained":True}
    obs.proc_identity(root,start,binary,cpus)
    result["duration_ns"]=time.monotonic_ns()-begin
    need(0<result["duration_ns"]<=CORE_CAP,"phase-observation-budget")
    result["observation_complete"]=True
    return result,private

def phase_shape(value,clients,count,batch,exit_code,wall_ns):
    need(type(value) is dict and set(value)=={"elapsed_ns","connections","latency_ns","errors"},"closed-loop-client-schema")
    lat=value["latency_ns"]; errors=value["errors"]
    need(type(lat) is list and type(errors) is list and len(lat)<=clients*count and len(errors)<=clients
         and all(type(v) is int and 0<v<=wall_ns for v in lat) and all(type(v) is str for v in errors),
         "closed-loop-client-array")
    elapsed=value["elapsed_ns"]; connections=value["connections"]; expected=clients*count
    need(type(elapsed) is type(connections) is int and 0<elapsed<=wall_ns and 0<=connections<=clients*math.ceil(count/batch),
         "closed-loop-client-count-or-clock")
    correct=(exit_code==0 and len(errors)==0 and len(lat)==expected and connections==clients*math.ceil(count/batch)
             and all(v<=elapsed for v in lat))
    return {"elapsed_ns":elapsed,"connections":connections,"latency_ns":lat,"error_count":len(errors),
            "expected_requests":expected,"expected_connections":clients*math.ceil(count/batch),"client_exit":exit_code,
            "outer_wall_ns":wall_ns,"wire_complete":correct}

def client_summary(value):
    need(value["wire_complete"] is True and not value["error_count"],"incomplete-wire")
    times=sorted(value["latency_ns"])
    n=len(times)
    need(n==value["expected_requests"]>0,"client-array-length")
    return {"requests":n,"connections":value["connections"],"requests_per_second":n*SEC/value["elapsed_ns"],
            "p50_ms":times[math.ceil(n*.50)-1]/1e6,"p95_ms":times[math.ceil(n*.95)-1]/1e6,
            "p99_ms":times[math.ceil(n*.99)-1]/1e6,"p99_9_ms":times[math.ceil(n*.999)-1]/1e6}

def children_cpu_ns():
    use=resource.getrusage(resource.RUSAGE_CHILDREN)
    return round((use.ru_utime+use.ru_stime)*SEC)

def phase_launch(client,port,clients,count,batch,stagger_ms):
    need(stagger_ms is None or (type(stagger_ms) is int and stagger_ms in (0,1000)
         and all(type(value) is int for value in (clients,count,batch))
         and ((stagger_ms==0 and (clients,count,batch)==(1,1,1)) or
              (stagger_ms==1000 and clients==CLIENTS and count in (WARMUP_PER_CLIENT,REQUESTS_PER_CLIENT) and batch==BATCH))),
         "fixed-active-stagger-profile")
    words=(client,"-port",port,"-workload","json","-clients",clients,"-requests",count,"-batch",batch)
    if stagger_ms==1000:words+=("-stagger","1s")
    profile=None if stagger_ms is None else {"workload":"json","clients":clients,"requests_per_client":count,
                                            "batch":batch,"stagger_ms":stagger_ms,"rate":0,"trace":False}
    return words,profile

def phase_run(client,cpus,port,clients,count,batch,seconds,server=None,binary=None,start=None,clock=None,on_end=None,stagger_ms=None):
    # No observer inside the timed client subprocess. The exact existing Go
    # client checks every body/status/content-type/close and no retries.
    env=dict(os.environ,GOMAXPROCS="2")
    words,launch_profile=phase_launch(client,port,clients,count,batch,stagger_ms)
    argv=pinned(words,cpus)
    with tempfile.TemporaryFile() as output,tempfile.TemporaryFile() as error:
        tcp_before=obs.tcp_snapshot()
        cpu_before=host.cpu_endpoint(server,binary,start,*clock) if clock is not None else None
        child_before=children_cpu_ns()
        begin=time.monotonic_ns()
        p=subprocess.Popen(argv,stdin=subprocess.DEVNULL,stdout=output,stderr=error,env=env,start_new_session=True)
        callback=None; failure=None; cpu_after=None; tcp_after=None
        timed_out=False
        try:
            try:p.wait(timeout=seconds)
            except subprocess.TimeoutExpired:
                timed_out=True
                kill_wait(p)
            end=time.monotonic_ns()
            child_after=children_cpu_ns()
            try:
                cpu_after=host.cpu_endpoint(server,binary,start,*clock) if clock is not None else None
                tcp_after=obs.tcp_snapshot()
                if on_end is not None and not timed_out:callback=on_end(end)
            except (OSError,ValueError,TypeError,KeyError,subprocess.SubprocessError) as error:
                failure={"class":type(error).__name__,"reason":safe_failure(error)}
        finally:
            kill_wait(p)
        stderr=temp_bytes(error,64*1024)
        data=temp_bytes(output,RAW_CAP)
        raw_identity=strict.digest(data)
        safe_original=None
        try:
            value=phase_shape(strict.exact_json(data),clients,count,batch,p.returncode,end-begin)
            if value["error_count"]==0: safe_original=data
        except (ValueError,TypeError,KeyError):
            # Unknown or incomplete stdout is represented only by size/hash.
            # Do not publish arbitrary program/error text or local endpoints.
            value={"expected_requests":clients*count,"expected_connections":clients*math.ceil(count/batch),
                   "client_exit":p.returncode,"outer_wall_ns":end-begin,"wire_complete":False,
                   "projection_unavailable":True}
        value.update(raw_client_stdout=raw_identity,stderr_bytes=len(stderr),stderr_sha256=sha(stderr),
                     tcp_before=tcp_before,tcp_after=tcp_after,tcp_delta=None,
                     child_cpu_ns=child_after-child_before,timed_out=timed_out,
                     post_client_observation_failure=failure)
        if launch_profile is not None:value["launch_profile"]=launch_profile
        try:
            if tcp_after is not None:value["tcp_delta"]=obs.tcp_delta(tcp_before,tcp_after)
            if clock is not None and cpu_after is not None:
                value["server_cpu"]={"before":cpu_before,"after":cpu_after,
                    "result":host.cpu_delta(cpu_before,cpu_after,clock[2],clock[1],clients*count,2)}
        except (OSError,ValueError,TypeError,KeyError) as error:
            value["post_client_observation_failure"]={"class":type(error).__name__,"reason":safe_failure(error)}
        return value,end,callback,safe_original

def validate_client(value,clients,count,batch):
    need(value["wire_complete"] is True and value["timed_out"] is False
         and value["post_client_observation_failure"] is None and value["stderr_bytes"]==0 and value["error_count"]==0
         and value["client_exit"]==0 and value["expected_requests"]==clients*count
         and value["expected_connections"]==value["connections"]==clients*math.ceil(count/batch)
         and len(value["latency_ns"])==clients*count and all(type(v) is int and 0<v<=value["elapsed_ns"] for v in value["latency_ns"])
         and 0<value["elapsed_ns"]<=value["outer_wall_ns"]
         and value["tcp_delta"]==obs.tcp_delta(value["tcp_before"],value["tcp_after"])=={k:0 for k in obs.TCP_FIELDS}
         and 0<=value["child_cpu_ns"]<=2*value["outer_wall_ns"]+2_000_000,
         "client-wire-tcp-or-cpu-refused")
    return client_summary(value)

def write_phase(out,name,value,row,original):
    path=out/(name+".json")
    save(path,value)
    row["client_phases"][name]={"file":name+".json","identity":identity(path),"summary":None,"original_stdout":None}
    if original is not None:
        exact=out/(name+"-stdout.json")
        strict.write_new(exact,original)
        need(identity(exact)==value["raw_client_stdout"],"original-wire-stdout-identity")
        row["client_phases"][name]["original_stdout"]=identity(exact)
    dims={"readiness":(1,1,1),"warmup":(CLIENTS,WARMUP_PER_CLIENT,BATCH),"measured":(CLIENTS,REQUESTS_PER_CLIENT,BATCH)}[name]
    row["client_phases"][name]["summary"]=validate_client(value,*dims)

def bounded_stdout_drain(stream,deadline_ns,cap=128):
    # The direct child was reaped. Another process could still hold the
    # pipe writer, so never rely on child exit to make a blocking read safe.
    need(type(deadline_ns) is int and type(cap) is int and cap==128,"stdout-drain-bounds")
    fd=stream.fileno()
    os.set_blocking(fd,False)
    tail=bytearray()
    status="deadline"
    with selectors.DefaultSelector() as sel:
        sel.register(fd,selectors.EVENT_READ)
        while time.monotonic_ns()<deadline_ns:
            remaining=(deadline_ns-time.monotonic_ns())/SEC
            if remaining<=0 or not sel.select(remaining):break
            if time.monotonic_ns()>deadline_ns:break
            try: part=os.read(fd,cap+1-len(tail))
            except BlockingIOError:continue
            if part==b"":
                status="eof";break
            tail.extend(part)
            if len(tail)>cap:
                status="overflow";break
    return {"stdout_drain_status":status,"stdout_eof":status=="eof",
            "stdout_tail_bytes":len(tail),"stdout_tail_sha256":sha(bytes(tail))}


def close_server(server,error):
    forced=False
    try:
        if server.stdin and not server.stdin.closed:server.stdin.close()
        if server.poll() is None:
            try:server.wait(timeout=8)
            except subprocess.TimeoutExpired:
                forced=True;kill_wait(server)
        need(server.poll() is not None,"server-cleanup-failed")
        drained=bounded_stdout_drain(server.stdout,time.monotonic_ns()+SEC)
        stderr=temp_bytes(error,65536)
        return {"reaped":True,"forced":forced,"exit":server.returncode,**drained,
                "stderr_bytes":len(stderr),"stderr_sha256":sha(stderr)}
    finally:
        if server.poll() is None:kill_wait(server)
        if server.stdout:server.stdout.close()

def perform(out,entry,root,placement,bound,total_deadline):
    row_start=time.monotonic_ns()
    d=row_dir(out,entry); d.mkdir()
    row={"schema":"fang-231-worker-residency-row-v1","context":context(),"entry":entry,"image":bound,
         "status":"refused","failure_stage":None,"phases":{},"client_phases":{},"cleanup":None}
    workers=entry["workers"]; main_binary=root/"bin/base"; client=root/"bin/client"
    sc,cc=placement["server"],placement["client"]
    process=None; stage="preflight"; cleanup_safe=True
    with tempfile.TemporaryFile() as server_err:
        try:
            need(identity(main_binary)==bound["server"] and identity(client)==bound["client"],"immutable-live-image")
            parent_witness=host.process_witness()
            tcp0=obs.tcp_snapshot()
            row["tcp_initial"]=tcp0
            stage="startup"
            argv=pinned((main_binary,f"--workers={workers}",f"--queue={entry['queue_capacity']}",f"--wait-ms={entry['wait_ms']}"),sc)
            process=subprocess.Popen(argv,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=server_err,
                                     env=dict(os.environ),start_new_session=True,bufsize=0)
            startup_deadline=row_start+START_CAP
            port=ready_port(process,startup_deadline)
            proc=Path("/proc")/str(process.pid); start=host.pid_start(proc)
            stdin_link=os.readlink(Path("/proc/self/fd")/str(process.stdin.fileno()))
            need(re.fullmatch(r"pipe:\[[0-9]+\]",stdin_link) is not None,"controller-stdin-pipe")
            listener,row["listener_before"]=listener_identity(process,main_binary,start,port,sc)
            row["network_before"]=host.bound_network(process.pid)
            need(row["network_before"]["parent"]==parent_witness,"namespace-parent-changed")
            initial=complete_park(proc,process,main_binary,start,sc,workers,listener,stdin_link,startup_deadline)
            stage="P0"
            p0,a=snapshot(process,main_binary,start,sc,workers,listener,stdin_link,"P0",initial,row_start,sink=row["phases"])
            row["phases"]["P0"]=p0
            row["tcp_before_first_request"]=obs.tcp_snapshot()
            need(obs.tcp_delta(tcp0,row["tcp_before_first_request"])=={k:0 for k in obs.TCP_FIELDS},"startup-tcp-noise")
            stage="readiness"
            v,_,_,original=phase_run(client,cc,port,1,1,1,5)
            write_phase(d,"readiness",v,row,original)
            stage="P1"
            p1,b=snapshot(process,main_binary,start,sc,workers,listener,stdin_link,"P1",origin=row_start,sink=row["phases"])
            row["phases"]["P1"]=p1
            stage="warmup"
            v,_,_,original=phase_run(client,cc,port,CLIENTS,WARMUP_PER_CLIENT,BATCH,15)
            write_phase(d,"warmup",v,row,original)
            stage="measurement"
            clock=host.process_clock(process,main_binary,start)
            before_tasks=obs.read_cohort(proc,process.pid,workers,sc,time.monotonic_ns()+CORE_CAP,roles=False)
            need(obs.task_ids(before_tasks)==a["parked"]["ids"],"before-measured-roster-changed")
            def after_measured(end):
                need(time.monotonic_ns()-end<=500_000_000,"P2-start-too-late")
                return snapshot(process,main_binary,start,sc,workers,listener,stdin_link,"P2",origin=row_start,sink=row["phases"])
            v,end,p2_pair,original=phase_run(client,cc,port,CLIENTS,REQUESTS_PER_CLIENT,BATCH,45,
                                   process,main_binary,start,clock,after_measured)
            row["measurement_end_offset_ns"]=end-row_start
            if p2_pair is not None:
                p2,c=p2_pair; row["phases"]["P2"]=p2
            write_phase(d,"measured",v,row,original)
            row["measured_cpu"]=v["server_cpu"]["result"]
            row["measured_client_cpu_ns"]=v["child_cpu_ns"]
            need(p2_pair is not None,"missing-P2-observation")
            row["activity"]=obs.task_activity(before_tasks,c["tasks"],workers,a["parked"]["controller"],process.pid)
            stage="P3"
            target=end+QUIET
            wait_ns=target-time.monotonic_ns()
            if wait_ns>0:time.sleep(wait_ns/SEC)
            p3,q=snapshot(process,main_binary,start,sc,workers,listener,stdin_link,"P3",origin=row_start,page0=a,sink=row["phases"])
            row["phases"]["P3"]=p3
            row["quiet_target_offset_ns"]=target-row_start
            row["quiet_start_lateness_ns"]=p3["offset_ns"]-row["quiet_target_offset_ns"]
            need(0<=row["quiet_start_lateness_ns"]<=QUIET_SLACK,"quiet-start-outside-window")
            row["quiet_same_cohort_fd_wait_identities"]=obs.same_quiet(a,q)
            row["page_neighborhood"]=obs.page_summary(a["flags"],q["flags"],workers)
            row["tcp_final"]=obs.tcp_snapshot()
            row["tcp_total_delta"]=obs.tcp_delta(tcp0,row["tcp_final"])
            need(row["tcp_total_delta"]=={k:0 for k in obs.TCP_FIELDS},"whole-row-tcp-noise")
            final_listener,receipt=listener_identity(process,main_binary,start,port,sc)
            row["listener_after"]=receipt
            row["network_after"]=host.bound_network(process.pid)
            need(final_listener==listener and row["network_after"]==row["network_before"],"final-listener-or-namespace-changed")
            need(identity(main_binary)==bound["server"] and identity(client)==bound["client"],"final-immutable-image")
            row["status"]="passed"
        except (OSError,ValueError,TypeError,KeyError,subprocess.SubprocessError,OverflowError) as error:
            row.update(status="refused",failure_stage=stage,failure_class=type(error).__name__,
                       failure_reason=safe_failure(error))
        finally:
            if process is not None:
                try:
                    row["cleanup"]=close_server(process,server_err)
                    need(row["cleanup"]["reaped"] is True,"server-cleanup-failed")
                    if (row["cleanup"]["forced"] or row["cleanup"]["exit"]!=0
                        or row["cleanup"]["stdout_drain_status"]!="eof" or row["cleanup"]["stdout_eof"] is not True
                        or row["cleanup"]["stdout_tail_bytes"] or row["cleanup"]["stderr_bytes"]
                        or row["cleanup"]["stdout_tail_sha256"]!=sha(b"") or row["cleanup"]["stderr_sha256"]!=sha(b"")):
                        row.update(status="refused",failure_stage=row["failure_stage"] or "shutdown")
                except (OSError,ValueError,subprocess.SubprocessError) as error:
                    cleanup_safe=process.poll() is not None
                    row.update(status="refused",failure_stage="shutdown",failure_class=type(error).__name__,
                               failure_reason=safe_failure(error))
            row["row_wall_ns"]=time.monotonic_ns()-row_start
            if row["row_wall_ns"]>ROW_CAP or time.monotonic_ns()>total_deadline:
                row.update(status="refused",failure_stage=row["failure_stage"] or "budget")
            save(d/"row.json",row)
    need(cleanup_safe,"child-cleanup-not-proven")
    return row

def validate_activity(value,workers):
    keys={"worker_positive_tick_count","worker_total_tick_delta","all_thread_context_switch_delta",
          "workers","coarse_tick_coverage_not_execution_proof"}
    need(type(value) is dict and set(value)==keys and value["workers"]==workers
         and type(value["workers"]) is int and value["coarse_tick_coverage_not_execution_proof"] is True
         and all(type(value[k]) is int and value[k]>=0 for k in keys-{"workers","coarse_tick_coverage_not_execution_proof"})
         and 0<=value["worker_positive_tick_count"]<=workers
         and value["worker_total_tick_delta"]>=value["worker_positive_tick_count"],"activity-projection-roster")


def validate_page_phase(value,workers):
    p=value["optional_page_phase"]
    need(type(value["map_identity_stable_in_bracket"]) is bool and type(p) is dict
         and set(p)=={"status","candidate_anchors","stable_flags","expected_workers","no_addresses_or_low_bits_retained"}
         and type(p["expected_workers"]) is int and p["expected_workers"]==workers
         and type(p["candidate_anchors"]) is type(p["stable_flags"]) is int
         and 0<=p["stable_flags"]<=p["candidate_anchors"]<=workers
         and p["no_addresses_or_low_bits_retained"] is True,"page-phase-coverage-roster")
    reasons={"optional-page-read-or-eligibility-refused","optional-mapping-bracket-changed","optional-anchor-bracket-refused"}
    if p["status"]=="full":need(p["stable_flags"]==workers,"page-full-coverage")
    elif p["status"]=="partial-or-unavailable":need(p["stable_flags"]<workers,"page-partial-coverage")
    else:need(p["status"] in reasons and p["stable_flags"]==0,"page-refusal-coverage")
    if not value["map_identity_stable_in_bracket"]:
        need(p["stable_flags"]==0,"page-mapping-bracket-coverage")
    if p["status"]=="optional-mapping-bracket-changed":
        need(value["map_identity_stable_in_bracket"] is False,"page-mapping-refusal-identity")
    return p


def validate_phase(value,phase,workers):
    required=phase in ("P0","P3")
    keys={"phase","offset_ns","observation_complete","scope","status_bytes","rollup_bytes","threads","duration_ns",
          "fd_types","fd_observation","mappings","stack_pointer_containing_vmas"}
    if required:keys|={"parked","map_identity_stable_in_bracket","optional_page_phase"}
    need(type(value) is dict and set(value)==keys and value["phase"]==phase
         and value["observation_complete"] is True and type(value["threads"]) is int and value["threads"]==workers+2
         and type(value["offset_ns"]) is type(value["duration_ns"]) is int and 0<=value["offset_ns"]<ROW_CAP
         and 0<value["duration_ns"]<=CORE_CAP
         and value["scope"]=="process RSS/PSS; excludes kernel and other processes"
         and set(value["status_bytes"])==set(obs.MEM) and set(value["rollup_bytes"])==set(obs.ROLL)
         and all(type(v) is int and v>=0 for values in (value["status_bytes"],value["rollup_bytes"]) for v in values.values()),
         "phase-memory-roster")
    maps=value["mappings"]
    need(type(maps) is dict and set(maps)==set(obs.CLASSES)
         and all(type(group) is dict and set(group)=={"mappings",*obs.MAP_METRICS}
                 and all(type(v) is int and v>=0 for v in group.values()) for group in maps.values()),
         "phase-mapping-roster")
    stack=value["stack_pointer_containing_vmas"]; coverage=stack["coverage"]
    category=maps["anonymous-private-writable"]
    need(type(stack) is dict and set(stack)=={"coverage","unique_mappings","overlaps_mapping_classes","metrics"}
         and stack["overlaps_mapping_classes"] is True
         and type(coverage) is dict and set(coverage)=={"threads","matched","missing_or_active","outside"}
         and all(type(v) is int and v>=0 for v in coverage.values()) and coverage["threads"]==workers+2
         and coverage["matched"]+coverage["missing_or_active"]+coverage["outside"]==coverage["threads"]
         and type(stack["unique_mappings"]) is int
         and (1 if coverage["matched"] else 0)<=stack["unique_mappings"]<=min(coverage["matched"],category["mappings"])
         and type(stack["metrics"]) is dict and set(stack["metrics"])==set(obs.MAP_METRICS)
         and all(type(v) is int and 0<=v<=category[k] for k,v in stack["metrics"].items()),
         "stack-containing-vma-projection")
    fds=value["fd_types"]; fd_observation=value["fd_observation"]
    need(type(fds) is dict and set(fds)=={"listener","other-socket","pipe","eventpoll","eventfd","other"}
         and all(type(v) is int and 0<=v<=4096 for v in fds.values())
         and type(fd_observation) is dict and set(fd_observation)=={"vanished_during_active_snapshot","stable_required"}
         and type(fd_observation["vanished_during_active_snapshot"]) is int and fd_observation["vanished_during_active_snapshot"]>=0
         and sum(fds.values())+fd_observation["vanished_during_active_snapshot"]<=4096
         and fd_observation["stable_required"] is required,"phase-fd-projection-roster")
    if required:
        p=value["parked"]
        need(p=={"threads":workers+2,"main":1,"controller":1,"futex":workers-2,"epoll":2,
                 "same_private_wait_word":True,"same_epoll_descriptor":True,"controller_fd0_same_owned_pipe":True,
                 "same_complete_roster_in_bracket":True,"same_roles_in_bracket":True}
             and all(type(p[k]) is int for k in ("threads","main","controller","futex","epoll"))
             and all(p[k] is True for k in ("same_private_wait_word","same_epoll_descriptor","controller_fd0_same_owned_pipe",
                                            "same_complete_roster_in_bracket","same_roles_in_bracket"))
             and fds["listener"]==fds["eventpoll"]==1 and fds["other-socket"]==0
             and fd_observation["vanished_during_active_snapshot"]==0,"parked-receipt")
        validate_page_phase(value,workers)


def validate_page_cross(p0,p3,neighborhood,workers):
    a=validate_page_phase(p0,workers);b=validate_page_phase(p3,workers)
    replay_pages(neighborhood,workers)
    need(b["candidate_anchors"]<=a["stable_flags"] and b["stable_flags"]<=a["stable_flags"]
         and neighborhood["coverage"]==b["stable_flags"],"page-cross-phase-coverage")


def replay_pages(value,workers):
    need(type(value) is dict,"page-neighborhood-shape")
    n=value["coverage"]
    need(type(n) is int and 0<=n<=workers and type(value["expected_workers"]) is int and value["expected_workers"]==workers,"page-coverage-roster")
    if n==0:
        need(value=={"status":"unavailable","coverage":0,"expected_workers":workers,"offsets":[]},"page-unavailable-fields")
        return
    need(set(value)=={"status","coverage","expected_workers","offsets","not_unique_physical_rss","no_low_bits_retained"}
         and value["status"]==("full" if n==workers else "partial-descriptive-only")
         and value["not_unique_physical_rss"] is value["no_low_bits_retained"] is True
         and [r["relative_page_offset"] for r in value["offsets"]]==list(obs.OFFSETS),"page-projection-shape")
    for record in value["offsets"]:
        keys={"relative_page_offset","transitions","before_file_or_shared_anon_hint","after_file_or_shared_anon_hint",
              "before_exclusive_hint","after_exclusive_hint"}
        states=("absent","present","swapped"); t=record["transitions"]
        need(set(record)==keys and set(t)=={x+"-to-"+y for x in states for y in states}
             and all(type(v) is int and 0<=v<=n for v in t.values()) and sum(t.values())==n,"page-transition-roster")
        before=sum(t["present-to-"+y] for y in states); after=sum(t[x+"-to-present"] for x in states)
        need(all(type(record[k]) is int and 0<=record[k]<=before for k in ("before_file_or_shared_anon_hint","before_exclusive_hint"))
             and all(type(record[k]) is int and 0<=record[k]<=after for k in ("after_file_or_shared_anon_hint","after_exclusive_hint")),
             "page-hint-bound")

def validate_row(out,row,entry,bound):
    need(row["context"]==context() and row["entry"]==entry and row["image"]==bound and row["status"]=="passed"
         and row["failure_stage"] is None and 0<row["row_wall_ns"]<=ROW_CAP
         and list(sorted(row["phases"]))==list(PHASES),"complete-row-identity")
    workers=entry["workers"]
    for phase in PHASES:validate_phase(row["phases"][phase],phase,workers)
    observations=[row["phases"][p] for p in PHASES]
    need(all(a["offset_ns"]+a["duration_ns"]<=b["offset_ns"] for a,b in zip(observations,observations[1:]))
         and observations[-1]["offset_ns"]+observations[-1]["duration_ns"]<=row["row_wall_ns"],"phase-observation-order")
    validate_activity(row["activity"],workers)
    need(row["quiet_same_cohort_fd_wait_identities"] is True
         and row["quiet_target_offset_ns"]==row["measurement_end_offset_ns"]+QUIET
         and row["quiet_start_lateness_ns"]==row["phases"]["P3"]["offset_ns"]-row["quiet_target_offset_ns"]
         and 0<=row["quiet_start_lateness_ns"]<=QUIET_SLACK
         and 0<=row["phases"]["P2"]["offset_ns"]-row["measurement_end_offset_ns"]<=500_000_000
         and row["phases"]["P0"]["fd_types"]==row["phases"]["P3"]["fd_types"]
         and row["tcp_total_delta"]==obs.tcp_delta(row["tcp_initial"],row["tcp_final"])=={k:0 for k in obs.TCP_FIELDS}
         and row["listener_before"]==row["listener_after"] and row["network_before"]==row["network_after"],
         "quiet-net-tcp-identity")
    host.verify_listener_receipt(row["listener_before"])
    need(row["cleanup"]["reaped"] is True and row["cleanup"]["forced"] is False
         and row["cleanup"]["stdout_drain_status"]=="eof" and row["cleanup"]["stdout_eof"] is True
         and row["cleanup"]["exit"]==row["cleanup"]["stdout_tail_bytes"]==row["cleanup"]["stderr_bytes"]==0
         and row["cleanup"]["stdout_tail_sha256"]==row["cleanup"]["stderr_sha256"]==sha(b""),"clean-server-terminal")
    need(set(row["client_phases"])=={"readiness","warmup","measured"},"complete-client-phases")
    for name,dim in (("readiness",(1,1,1)),("warmup",(CLIENTS,WARMUP_PER_CLIENT,BATCH)),("measured",(CLIENTS,REQUESTS_PER_CLIENT,BATCH))):
        record=row["client_phases"][name]; path=out/(name+".json")
        value=json_read(path)
        original=out/(name+"-stdout.json")
        wire_raw=raw(original,RAW_CAP)
        original_projection=phase_shape(strict.exact_json(wire_raw),*dim,value["client_exit"],value["outer_wall_ns"])
        need(record["file"]==path.name and record["identity"]==identity(path)
             and record["original_stdout"]==value["raw_client_stdout"]==strict.digest(wire_raw)
             and all(value[k]==v for k,v in original_projection.items())
             and record["summary"]==validate_client(value,*dim),"client-phase-raw-replay")
        if name=="measured":
            c=value["server_cpu"]; r=c["result"]
            need(r==host.cpu_delta(c["before"],c["after"],r["ticks_per_second"],r["clock_nominal_resolution_ns"],CLIENTS*REQUESTS_PER_CLIENT,2)
                 and row["measured_cpu"]==r and row["measured_client_cpu_ns"]==value["child_cpu_ns"],
                 "cpu-bracket-replay")
    validate_page_cross(row["phases"]["P0"],row["phases"]["P3"],row["page_neighborhood"],workers)

def metric(row,phase):
    val=row["phases"][phase]
    return {"rss_bytes":val["rollup_bytes"]["Rss"],"pss_bytes":val["rollup_bytes"]["Pss"],
            "anonymous_bytes":val["rollup_bytes"]["Anonymous"],"private_dirty_bytes":val["rollup_bytes"]["Private_Dirty"],
            "virtual_bytes":val["status_bytes"]["VmSize"],"hwm_bytes":val["status_bytes"]["VmHWM"]}

def contrasts(rows):
    # Absolute finite configuration differences, no confidence or gate.
    groups=[]; paired=[]; mirrored=[]
    for delay in (0,20):
        for geometry in GEOMETRIES:
            items=[r for r in rows if r["entry"]["wait_ms"]==delay and r["entry"]["geometry"]==geometry]
            need(len(items)==4,"complete-geometry-group")
            groups.append({"geometry":geometry,"delay_ms":delay,"rows":[r["entry"]["index"] for r in items],
                "phase_median_bytes":{p:{k:statistics.median(metric(r,p)[k] for r in items) for k in metric(items[0],p)} for p in PHASES},
                "within_process_P3_minus_P0_rss_bytes":[metric(r,"P3")["rss_bytes"]-metric(r,"P0")["rss_bytes"] for r in items],
                "closed_loop_measured_medians":{k:statistics.median(r["client_phases"]["measured"]["summary"][k] for r in items)
                    for k in ("requests_per_second","p50_ms","p95_ms","p99_ms","p99_9_ms")},
                "server_cpu_us_per_request_median":statistics.median(r["measured_cpu"]["server_cpu_us_per_request"] for r in items),
                "worker_positive_tick_counts":[r["activity"]["worker_positive_tick_count"] for r in items],
                "page_neighborhood_coverage":[{"status":r["page_neighborhood"]["status"],
                   "workers":r["page_neighborhood"]["coverage"]} for r in items]})
            for a,b in (items[:2],items[2:]):
                mirrored.append({"geometry":geometry,"delay_ms":delay,"rows":[a["entry"]["index"],b["entry"]["index"]],
                    "phase_rss_difference_bytes":{p:metric(b,p)["rss_bytes"]-metric(a,p)["rss_bytes"] for p in PHASES}})
        for block in (1,2,3,4):
            items={r["entry"]["geometry"]:r for r in rows if r["entry"]["wait_ms"]==delay and r["entry"]["block"]==block}
            need(set(items)==set(GEOMETRIES),"complete-block-pair")
            for left,right,meaning in (("A","B","fixed-total-slots"),("B","C","fixed-workers")):
                a,b=items[left],items[right]
                paired.append({"delay_ms":delay,"block":block,"contrast":left+"-to-"+right,"scope":meaning,
                    "phase_difference_bytes":{p:{k:metric(b,p)[k]-metric(a,p)[k] for k in metric(a,p)} for p in PHASES}})
    return {"groups":groups,"paired_configurations":paired,"mirrored_same_geometry_repeat_noise":mirrored,
            "scope":"descriptive closed-loop configuration effects; no per-stack byte or causal allocator inference; no threshold or Axum/production comparison"}

def inspect_all(out,bound):
    plan=schedule(); rows=[]
    admission=json_read(out/"admission.json")
    need(admission["context"]==context() and admission["exact_images"]==bound and admission["schedule"]==plan
         and admission["no_production_changes"] is True
         and host.complete_whole_cores(admission["host"]["topology"],admission["placement"])
         and admission["host"]["effective_cpu_capacity"]==4.0
         and admission["calibration"]["requested_backlog"]==4096 and admission["calibration"]["somaxconn"]>=4096,
         "exact-admission-replay")
    net=admission["network"]
    prep=json_read(out/"network-preparation.json")
    need(net["namespace_name"]==NET_NAME and net["loopback_only"] is True
         and net["nonlocal_routes4"]==net["nonlocal_routes6"]==[]
         and net["network_preparation_sha256"]==identity(out/"network-preparation.json")["sha256"]
         and net["process"]["network_namespace"]==prep["network_namespace"]
         and net["process"]["init_network_namespace"]==prep["init_network_namespace"]
         and admission["host"]["limits"]["rlimits"]==prep["original_rlimits"],"exact-network-admission-replay")
    for entry in plan:
        d=row_dir(out,entry)
        if not (d/"row.json").is_file():break
        row=json_read(d/"row.json")
        need(row["entry"]==entry and row["context"]==context() and row["image"]==bound,"retained-row-association")
        if row["status"]=="passed":
            validate_row(d,row,entry,bound)
            need(row["network_before"]=={"parent":net["process"],"server":net["process"]},"row-admitted-network")
        else:
            need(row["status"]=="refused","unknown-row-status")
            # Refused rows are not eligible. Bind any safely retained raw
            # client observations without pretending they are successful.
            need(set(row["client_phases"])<={"readiness","warmup","measured"},"refused-client-phase-roster")
            for name,record in row["client_phases"].items():
                path=d/(name+".json")
                value=json_read(path)
                need(record["file"]==path.name and record["identity"]==identity(path),"refused-client-projection-drift")
                if record["original_stdout"] is not None:
                    original=d/(name+"-stdout.json")
                    need(record["original_stdout"]==identity(original)==value["raw_client_stdout"],"refused-client-stdout-drift")
        rows.append(row)
    need({p.name for p in out.glob("row-*")}=={row_dir(out,r["entry"]).name for r in rows},"unexpected-row-roster")
    eligible=len(rows)==24 and all(r["status"]=="passed" for r in rows)
    return {"schema":"fang-231-worker-residency-summary-v1","context":context(),"expected_rows":24,
            "attempted_rows":len(rows),"passed_rows":sum(r["status"]=="passed" for r in rows),
            "complete_eligible_comparison":eligible,
            "complete_measured_requests":1572864 if eligible else None,
            "complete_wire_requests_including_probes_and_warmup":1671192 if eligible else None,
            "row_digests":[identity(row_dir(out,r["entry"])/"row.json") for r in rows],
            "comparison":contrasts(rows) if eligible else None}

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--replay",action="store_true")
    args=parser.parse_args()
    root=Path(os.environ["RUNNER_TEMP"])/"231"; out=root/"output"
    verify_owner.main()
    bound=images(out,root)
    if args.replay:
        network=json_read(out/"network-preparation.json")
        cleanup=json_read(out/"network-cleanup.json")
        need(cleanup=={"schema":"fang-231-network-cleanup-v2","research_commit":context()["research_commit"],
             "run_id":context()["run_id"],"attempt":context()["attempt"],"namespace_name":NET_NAME,
             "network_namespace":network["network_namespace"],"removed":True,"namespace_empty":True,
             "namespace_identity_verified":True,"namespace_roster_read_success":True,"measurement_step_exit":0}
             and os.readlink("/proc/self/ns/net")==network["init_network_namespace"]
             and not Path("/run/netns",NET_NAME).exists() and not Path("/run/netns",NET_NAME).is_symlink(),"outer-network-cleanup")
        replay=inspect_all(out,bound)
        need(replay==json_read(out/"summary.json") and replay["complete_eligible_comparison"] is True,
             "no eligible complete 24-row comparison")
        save(out/"independent-replay.json",replay)
        print("Exact whole 24-row worker residency raw replay PASS; descriptive configuration comparison only.")
        return
    begin=time.monotonic_ns(); deadline=begin+TOTAL_CAP
    need(os.sysconf("SC_PAGE_SIZE")==4096,"unsupported-host-page-size")
    host_profile=host.host_identity()
    placement=host.run.placements(host_profile["cpu_affinity"])["split"]
    need(host.complete_whole_cores(host_profile["topology"],placement),"exact-whole-core-2plus2")
    network=host.network_observation(out,os.environ["FANG_RESEARCH_INIT_CGROUP_NS"])
    calibration=host.calibrate_queue()
    save(out/"admission.json",{"context":context(),"scope":"isolated closed-loop memory diagnostic",
         "host":host_profile,"placement":placement,"network":network,"calibration":calibration,
         "exact_images":bound,"schedule":schedule(),"no_production_changes":True})
    try:
        for entry in schedule():
            need(time.monotonic_ns()+ROW_CAP<=deadline,"whole-research-budget")
            row=perform(out,entry,root,placement,bound,deadline)
            # Refused complete rows are never compared. Continue only
            # independent scheduled rows, never repeat a refused one.
            if (row["cleanup"] is None or row["cleanup"]["reaped"] is not True
                or row["cleanup"]["stdout_drain_status"]!="eof" or row["cleanup"]["stdout_eof"] is not True
                or row["cleanup"]["forced"] or row["cleanup"]["exit"]!=0):break
    finally:
        result=inspect_all(out,bound)
        save(out/"summary.json",result)
    need(result["complete_eligible_comparison"] is True,"no eligible complete 24-row comparison")
    print("All 24 predeclared rows collected; outer cleanup and replay pending.")

if __name__=="__main__":
    try:main()
    except (OSError,ValueError,TypeError,KeyError,subprocess.SubprocessError,OverflowError) as error:
        # Fixed category/class only; no raw syscall/process/path/network error.
        print("Worker residency research refused: "+type(error).__name__,file=sys.stderr)
        raise SystemExit(1) from None
