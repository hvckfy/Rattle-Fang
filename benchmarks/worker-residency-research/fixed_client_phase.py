#!/usr/bin/env python3
"""Private fixed-rate 20 ms qualification client: exact ownership and replay."""
import math
import os
from pathlib import Path
import select
import signal
import stat
import subprocess
import tempfile
import threading
import time

import measure as m
import host
import observe as obs
import idle_measure as idle
import verify_owner

RATE=1600
CLIENTS=1024
BATCH=16
SEC=m.SEC
READY=b"FANG231_FIXED_READY_V1\n"
GO=b"FANG231_FIXED_GO_V1\n"
RAW_CAP=m.RAW_CAP
ZERO={key:0 for key in obs.TCP_FIELDS}
PROFILE="fang-231-fixed-client-v1"
HERE=Path(__file__).resolve().parent
SOURCE="benchmarks/worker-residency-research/fixed_client.go"
TEST_SOURCE="benchmarks/worker-residency-research/fixed_client_test.go"
ORIGINAL_TEST="benchmarks/client/main_test.go"
SOURCE_ROSTER=(SOURCE,TEST_SOURCE,ORIGINAL_TEST)

def expected_connections(count):
    m.need(type(count) is int and count in (4,64),"fixed-request-count")
    return sum(1+(max(0,count-(BATCH-i*BATCH//CLIENTS))+BATCH-1)//BATCH for i in range(CLIENTS))

def due(i,j):
    return (j*CLIENTS+i)*SEC//RATE

def profile(count):
    m.need(type(count) is int and count in (4,64),"fixed-launch-count")
    return {"workload":"json","clients":CLIENTS,"requests_per_client":count,"batch":BATCH,
            "rate":RATE,"trace":False,"preconnect":"single-owner-paced-v1","qualification_only":True}

def run_profile():
    return {"rate":RATE,"preconnect":"single-owner-paced-v1","trace":False,"qualification_only":True}

def zero_tcp(value):
    return type(value) is dict and set(value)==set(ZERO) and all(type(x) is int and x==0 for x in value.values())

def exactly(a,b):
    return m.strict.canonical_json(a)==m.strict.canonical_json(b)

def source_identities():
    result={}
    for name in SOURCE_ROSTER:
        path=verify_owner.ROOT/name
        result[name]=m.identity(path,1_000_000)
        if name==ORIGINAL_TEST:
            m.need(m.strict.git_blob(m.raw(path,1_000_000))==verify_owner.FIXED[name],"fixed-original-test-source")
        else:
            m.need(result[name]["sha256"]==verify_owner.ADDED[name],"fixed-research-source")
    return result

def actual_build_inputs(out,root):
    binary=root/"bin/fixed-client"; retained=out/"fixed-client.elf"
    b=m.raw(binary)
    m.need(b.startswith(b"\x7fELF") and b==m.raw(retained) and not binary.samefile(retained),
           "fixed-client-physical")
    log=m.raw(out/"fixed-client-tests.log",1024*1024)
    m.need(log.startswith(b"ok ") or log.startswith(b"ok\t"),"fixed-client-test-terminal")
    sources=source_identities()
    for name in SOURCE_ROSTER:
        m.need(m.identity(root/"fixed-client-src"/Path(name).name,1_000_000)==sources[name],"fixed-exact-build-source-copy")
    return {"schema":"fang-231-fixed-client-build-v1","context":m.context(),"source":sources,
            "binary":m.strict.digest(b),"test_log":m.identity(out/"fixed-client-tests.log"),
            "toolchain":{"GOVERSION":"go1.26.12","GOTOOLCHAIN":"local","GOOS":"linux",
                         "GOARCH":"amd64","GOAMD64":"v1","CGO_ENABLED":"0"},
            "command":"go build -trimpath fixed_client.go","source_copy_verified":True}

def record_build(out,root):
    value=actual_build_inputs(out,root)
    words=("GOVERSION","GOTOOLCHAIN","GOOS","GOARCH","GOAMD64","CGO_ENABLED")
    observed=m.strict.exact_json(subprocess.check_output(["go","env","-json",*words],timeout=10))
    m.need(observed==value["toolchain"],"fixed-actual-go-toolchain")
    for name in SOURCE_ROSTER:
        p=root/"fixed-client-src"/Path(name).name
        m.need(m.identity(p,1_000_000)==value["source"][name],"fixed-exact-build-source-copy")
    m.save(out/"fixed-client-build.json",value)

def images(out,root):
    bound=idle.strict_images(out,root)
    actual=actual_build_inputs(out,root)
    m.need(m.json_read(out/"fixed-client-build.json")==actual,"fixed-client-build-replay")
    bound["fixed_client"]=actual["binary"]
    bound["fixed_client_build"]=m.identity(out/"fixed-client-build.json")
    return bound

def exact_token_read(fd,token,deadline):
    result=b""
    while True:
        remain=(deadline-time.monotonic_ns())/SEC
        m.need(remain>0 and bool(select.select([fd],[],[],remain)[0]),"fixed-control-read-timeout")
        try:part=os.read(fd,len(token)+1-len(result))
        except BlockingIOError:continue
        if not part:
            m.need(result==token,"fixed-control-token-eof")
            return
        result+=part
        m.need(len(result)<=len(token) and token.startswith(result),"fixed-control-token-extra")

def exact_token_write(fd,token,deadline):
    while True:
        remain=(deadline-time.monotonic_ns())/SEC
        m.need(remain>0 and bool(select.select([],[fd],[],remain)[1]),"fixed-control-write-timeout")
        try:n=os.write(fd,token)
        except BlockingIOError:continue
        m.need(n==len(token),"fixed-control-short-write")
        return

def same_pipe(a,b):
    return stat.S_ISFIFO(a.st_mode) and stat.S_ISFIFO(b.st_mode) and (a.st_dev,a.st_ino)==(b.st_dev,b.st_ino)

class OwnedWait:
    """One exact direct child and PID-specific wait4; no unrelated RUSAGE_CHILDREN."""
    def __init__(self,p):
        self.p=p
        m.need(callable(getattr(os,"pidfd_open",None)) and callable(getattr(signal,"pidfd_send_signal",None)),
               "fixed-pidfd-unavailable")
        self.fd=os.pidfd_open(p.pid,0)
        self.result=None;self.error=None;self.started=False
        self.done=threading.Event()
        self.thread=threading.Thread(target=self._wait,daemon=True)
        try:
            self.thread.start()
            self.started=True
        except BaseException:
            os.close(self.fd)
            raise
    def _wait(self):
        try:
            pid,status,usage=os.wait4(self.p.pid,0)
            end=time.monotonic_ns()
            if pid!=self.p.pid or not (os.WIFEXITED(status) or os.WIFSIGNALED(status)):
                raise ValueError("fixed-wait4-terminal")
            seconds=(usage.ru_utime,usage.ru_stime)
            if not all(math.isfinite(x) and x>=0 for x in seconds):
                raise ValueError("fixed-wait4-usage")
            self.result={"exit":os.waitstatus_to_exitcode(status),"reap_ns":end,
                         "user_us":round(seconds[0]*1_000_000),"system_us":round(seconds[1]*1_000_000)}
        except (OSError,ValueError,TypeError,OverflowError) as error:
            self.error=error
        finally:self.done.set()
    def live(self):
        return not self.done.is_set() and not bool(select.select([self.fd],[],[],0)[0])
    def wait(self,deadline):
        remain=max(0,(deadline-time.monotonic_ns())/SEC)
        return self.done.wait(remain)
    def finish(self):
        m.need(self.done.is_set(),"fixed-owned-client-not-reaped")
        self.thread.join(timeout=1)
        m.need(not self.thread.is_alive() and self.error is None and self.result is not None,
               "fixed-owned-client-wait4-refused")
        self.p.returncode=self.result["exit"]
        return self.result
    def terminate(self):
        if not self.done.is_set():
            for sig,seconds in ((signal.SIGTERM,1),(signal.SIGKILL,2)):
                try:signal.pidfd_send_signal(self.fd,sig)
                except ProcessLookupError:pass
                if self.done.wait(seconds):break
        return self.finish()
    def close(self):
        os.close(self.fd)

def child_identity(waiter,binary,start,cpus):
    root=Path("/proc")/str(waiter.p.pid)
    m.need(waiter.live() and host.pid_start(root)==start
           and (root/"exe").stat().st_dev==binary.stat().st_dev
           and (root/"exe").stat().st_ino==binary.stat().st_ino
           and os.sched_getaffinity(waiter.p.pid)==set(cpus)
           and host.process_witness(waiter.p.pid)==host.process_witness()
           and waiter.live(),"fixed-live-client-image-placement-network")
    return root

def initial_client_owner(waiter,binary,cpus,ready_parent,go_parent,ready_child,go_child,deadline):
    root=Path("/proc")/str(waiter.p.pid)
    start=host.pid_start(root)
    while True:
        m.need(waiter.live() and time.monotonic_ns()<deadline,"fixed-client-exec-identity-timeout")
        try:
            exe=(root/"exe").stat();source=binary.stat()
            if (exe.st_dev,exe.st_ino)==(source.st_dev,source.st_ino):break
        except FileNotFoundError:pass
        time.sleep(0.001)
    root=child_identity(waiter,binary,start,cpus)
    m.need(same_pipe(os.fstat(ready_parent),(root/"fd"/str(ready_child)).stat())
           and same_pipe(os.fstat(go_parent),(root/"fd"/str(go_child)).stat())
           and not same_pipe(os.fstat(ready_parent),os.fstat(go_parent))
           and waiter.live(),"fixed-initial-control-pipe-identity")
    return start

def bounded_capture(file,cap):
    size=os.fstat(file.fileno()).st_size
    m.need(type(size) is int and size>=0,"fixed-output-size")
    if size>cap:return None,{"bytes":size,"sha256":None}
    raw=m.temp_bytes(file,cap)
    return raw,m.strict.digest(raw)

def raw_success(raw,count,exit_code,outer):
    needed={"profile","preconnect","elapsed_ns","connections","latency_ns","errors",
            "blocked_ns","late_ns","dial_ns","cpu_ns","heartbeat_ns","heartbeat_expirations"}
    n=CLIENTS*count
    m.need(type(raw) is dict and set(raw)==needed and raw["profile"]==PROFILE and type(exit_code) is int and exit_code==0
           and raw["errors"]==[] and type(raw["elapsed_ns"]) is int and 0<raw["elapsed_ns"]<=outer
           and type(raw["connections"]) is int and raw["connections"]==expected_connections(count)
           and all(type(raw[k]) is int and raw[k]>0 for k in ("cpu_ns","heartbeat_ns","heartbeat_expirations")),
           "fixed-original-result-exact-shape")
    for key in ("latency_ns","blocked_ns","late_ns","dial_ns"):
        m.need(type(raw[key]) is list and len(raw[key])==n and all(type(x) is int and 0<=x<=raw["elapsed_ns"] for x in raw[key]),
               "fixed-original-request-array")
    pc=raw["preconnect"]
    m.need(type(pc) is dict and set(pc)=={"setup_elapsed_ns","schedule_origin_ns","attempted","acquired","transferred","records"}
           and all(type(pc[k]) is int for k in ("setup_elapsed_ns","schedule_origin_ns","attempted","acquired","transferred"))
           and pc["attempted"]==pc["acquired"]==pc["transferred"]==CLIENTS and 0<=pc["setup_elapsed_ns"]<=outer
           and pc["setup_elapsed_ns"]<=pc["schedule_origin_ns"]<=outer
           and type(pc["records"]) is list and len(pc["records"])==CLIENTS,"fixed-original-preconnect-shape")
    for i,rec in enumerate(pc["records"]):
        m.need(type(rec) is dict and set(rec)=={"ordinal","dial_start_ns","dial_end_ns","first_write_ns"}
               and all(type(v) is int and 0<=v<=outer for v in rec.values()) and rec["ordinal"]==i,
               "fixed-original-ordinal-shape")
    return {"wire_complete":True,"error_count":0,"elapsed_ns":raw["elapsed_ns"],"connections":raw["connections"],
            "latency_ns":raw["latency_ns"],"blocked_ns":raw["blocked_ns"],"late_ns":raw["late_ns"],
            "dial_ns":raw["dial_ns"],"inner_client_cpu_ns":raw["cpu_ns"],"heartbeat_ns":raw["heartbeat_ns"],
            "heartbeat_expirations":raw["heartbeat_expirations"],"preconnect":pc}
def raw_refusal(raw,count,exit_code):
    keys={"profile","status","stage","setup_elapsed_ns","attempted","acquired","closed_untransferred","close_errors","transferred",
          "workers_finished","completed_requests","connections","worker_errors","heartbeat_failed"}
    m.need(type(raw) is dict and set(raw)==keys and raw["profile"]==PROFILE and raw["status"]=="refused"
           and raw["stage"] in ("preconnect","heartbeat-start","ready","go","worker-or-heartbeat")
           and type(raw["heartbeat_failed"]) is bool and type(exit_code) is int and exit_code!=0
           and all(type(raw[k]) is int and raw[k]>=0 for k in keys-{"profile","status","stage","heartbeat_failed"})
           and 0<=raw["setup_elapsed_ns"]<=3*SEC and 0<=raw["acquired"]<=raw["attempted"]<=CLIENTS
           and raw["attempted"]-raw["acquired"]<=1 and raw["completed_requests"]<=CLIENTS*count
           and raw["connections"]<=expected_connections(count) and raw["worker_errors"]<=CLIENTS,
           "fixed-safe-refusal-shape")
    if raw["stage"]=="worker-or-heartbeat":
        m.need(raw["attempted"]==raw["acquired"]==raw["transferred"]==raw["workers_finished"]==CLIENTS
               and raw["closed_untransferred"]==raw["close_errors"]==0
               and (raw["worker_errors"]>0 or raw["heartbeat_failed"]),"fixed-transferred-refusal")
    else:
        m.need(raw["transferred"]==raw["workers_finished"]==raw["completed_requests"]==raw["connections"]==raw["worker_errors"]==0
               and raw["closed_untransferred"]+raw["close_errors"]==raw["acquired"],"fixed-untransferred-refusal")
    return {"wire_complete":False,"safe_refusal":raw}
def project(data,count,exit_code,outer):
    if data is None:return {"wire_complete":False,"projection_unavailable":True},None
    try:
        raw=m.strict.exact_json(data)
        value=raw_success(raw,count,exit_code,outer) if exit_code==0 else raw_refusal(raw,count,exit_code)
        return value,data
    except (ValueError,TypeError,KeyError,OverflowError):
        return {"wire_complete":False,"projection_unavailable":True},None

def peak_outstanding(events):
    live=peak=0
    for _,delta in sorted(events):
        live+=delta
        m.need(live>=0,"fixed-demand-negative")
        peak=max(peak,live)
    m.need(live==0,"fixed-demand-terminal")
    return peak

def timing_eligibility(v,count):
    n=CLIENTS*count
    elapsed=v["elapsed_ns"]
    m.need(type(elapsed) is int and elapsed>0 and n*SEC*100>=elapsed*RATE*99
           and type(v["heartbeat_ns"]) is int and v["heartbeat_ns"]==100_000 and type(v["heartbeat_expirations"]) is int and v["heartbeat_expirations"]>0
           and 2*v["heartbeat_ns"]*v["heartbeat_expirations"]>=elapsed
           and v["heartbeat_ns"]*v["heartbeat_expirations"]<=elapsed+500_100_000,
           "fixed-achieved-rate-heartbeat")
    arrays=(v["latency_ns"],v["blocked_ns"],v["late_ns"],v["dial_ns"])
    m.need(all(type(a) is list and len(a)==n and all(type(x) is int and 0<=x<=elapsed for x in a) for a in arrays),
           "fixed-timing-array-replay")
    pc=v["preconnect"];origin=pc["schedule_origin_ns"]
    m.need(type(pc["records"]) is list and len(pc["records"])==CLIENTS and pc["attempted"]==pc["acquired"]==pc["transferred"]==CLIENTS
           and all(type(pc[k]) is int for k in ("setup_elapsed_ns","schedule_origin_ns","attempted","acquired","transferred"))
           and 0<pc["setup_elapsed_ns"]<=2_500_000_000 and pc["setup_elapsed_ns"]<=origin<=pc["setup_elapsed_ns"]+1_000_000_000,
           "fixed-setup-budget-and-schedule-origin")
    events=[];final=0;reconnects=0;previous=None
    for i,rec in enumerate(pc["records"]):
        start,end,write=rec["dial_start_ns"],rec["dial_end_ns"],rec["first_write_ns"]
        q=i*count
        m.need(type(rec) is dict and set(rec)=={"ordinal","dial_start_ns","dial_end_ns","first_write_ns"}
               and all(type(v) is int and v>=0 for v in rec.values()) and rec["ordinal"]==i
               and start>=i*2_000_000 and start<=end<=pc["setup_elapsed_ns"] and end-start<=100_000_000
               and (previous is None or start>=max(previous["dial_end_ns"],previous["dial_start_ns"]+1_000_000))
               and end<=write and 0<=write-start<4*SEC
               and origin+due(i,0)+arrays[1][q]+arrays[2][q]<=write<=origin+due(i,0)+arrays[0][q],
               "fixed-ordinal-pace-first-write-age")
        previous=rec
        first=BATCH-i*BATCH//CLIENTS
        for j in range(count):
            idx=q+j
            latency,blocked,late,dial=(a[idx] for a in arrays)
            reconnect=j>=first and (j-first)%BATCH==0
            m.need(latency>0 and blocked==0 and latency-blocked-late-dial>=19_000_000
                   and (dial>0 if reconnect else dial==0),"fixed-demand-residual-reconnect")
            reconnects+=int(reconnect)
            u=due(i,j);finish=u+latency
            events.extend(((u,1),(finish,-1)))
            final=max(final,finish)
    m.need(previous["dial_end_ns"]==pc["setup_elapsed_ns"] and reconnects==expected_connections(count)-CLIENTS
           and final<=elapsed and elapsed-final<=250_000_000,"fixed-complete-due-connection-envelope")
    peak=peak_outstanding(events)
    m.need(peak<=48,"fixed-client-demand-upper")
    # Python's stable sort retains original worker-major order on exact ties.
    indices=sorted(range(n),key=lambda j:arrays[0][j])[-(n//100):]
    whole=sum(arrays[0][j] for j in indices);late=sum(arrays[2][j] for j in indices)
    m.need(len(indices)==(40 if count==4 else 655) and whole>0 and 2*late<whole,"fixed-late-tail-share")
    return {"requests":n,"connections":expected_connections(count),"offered_rate":RATE,
            "peak_due_to_validation_outstanding":peak,"last_validation_offset_ns":final,
            "late_tail_count":len(indices),"late_tail_ns":late,"tail_latency_ns":whole,
            "reconnects":reconnects,"all_blocked_zero":True,"residual_at_least_19ms":True}

def eligible(v,count):
    m.need(v["wire_complete"] is True and v["client_exit"]==0 and v["timed_out"] is False
           and v["post_client_observation_failure"] is None and v["stderr_bytes"]==0 and v["stderr_sha256"]==m.sha(b"")
           and type(v["client_exit"]) is int and exactly(v["launch_profile"],profile(count))
           and all(type(v[k]) is int for k in ("expected_requests","expected_connections","connections","outer_wall_ns","active_wall_ns"))
           and v["expected_requests"]==CLIENTS*count and v["expected_connections"]==v["connections"]==expected_connections(count)
           and all(zero_tcp(v[k]) for k in ("tcp_before","tcp_after_preconnect","tcp_pre_go","tcp_after","tcp_delta"))
           and v["tcp_delta"]==obs.tcp_delta(v["tcp_before"],v["tcp_after"])==ZERO,
           "fixed-wire-and-zero-tcp")
    ctrl=v["control"]
    keys={"initial_pipe_and_process","ready_exact_eof","go_reader_same_live_owner","go_exact_sent_closed",
          "ready_end_ns","tcp_pre_go_before_ns","tcp_pre_go_after_ns","go_before_ns","go_after_ns"}
    m.need(type(ctrl) is dict and set(ctrl)==keys and all(ctrl[k] is True for k in
           ("initial_pipe_and_process","ready_exact_eof","go_reader_same_live_owner","go_exact_sent_closed"))
           and all(type(ctrl[k]) is int for k in keys-{"initial_pipe_and_process","ready_exact_eof","go_reader_same_live_owner","go_exact_sent_closed"}),
           "fixed-control-receipt")
    start=v["whole_start_ns"];reap=v["reap_ns"]
    m.need(type(start) is type(reap) is int and 0<start<=ctrl["ready_end_ns"]<=ctrl["tcp_pre_go_before_ns"]
           <=ctrl["tcp_pre_go_after_ns"]<=ctrl["go_before_ns"]<=ctrl["go_after_ns"]<=reap
           and ctrl["ready_end_ns"]-start<=3*SEC
           and ctrl["go_after_ns"]-ctrl["ready_end_ns"]<=250_000_000
           and v["outer_wall_ns"]==reap-start<= (15 if count==4 else 45)*SEC
           and v["active_wall_ns"]==reap-ctrl["go_before_ns"]
           and 0<=v["active_wall_ns"]-v["elapsed_ns"]<=250_000_000,"fixed-exact-release-active-wall")
    pc=v["preconnect"]
    m.need(type(pc["setup_elapsed_ns"]) is int and pc["setup_elapsed_ns"]<=ctrl["ready_end_ns"]-start,
           "fixed-setup-before-ready-observation")
    m.need(type(pc["schedule_origin_ns"]) is int and pc["schedule_origin_ns"]+v["elapsed_ns"]<=v["outer_wall_ns"],
           "fixed-schedule-inside-whole-observation")
    usage=v["owned_wait4"]
    m.need(type(usage) is dict and set(usage)=={"exit","reap_ns","user_us","system_us"}
           and all(type(usage[k]) is int and usage[k]>=0 for k in usage)
           and usage["exit"]==0 and usage["reap_ns"]==reap
           and v["child_cpu_ns"]==(usage["user_us"]+usage["system_us"])*1000
           and type(v["inner_client_cpu_ns"]) is int and type(v["child_cpu_ns"]) is int
           and 0<v["inner_client_cpu_ns"]<=v["child_cpu_ns"]+2_000_000
           and v["child_cpu_ns"]*10<9*2*v["outer_wall_ns"]
           and v["inner_client_cpu_ns"]*10<9*2*v["elapsed_ns"],"fixed-exact-child-cpu-headroom")
    c=v["server_cpu"];r=c["result"];a=c["before"];b=c["after"]
    m.need(exactly(r,host.cpu_delta(a,b,r["ticks_per_second"],r["clock_nominal_resolution_ns"],CLIENTS*count,2))
           and ctrl["tcp_pre_go_after_ns"]<=a["wall_before_ns"]<=a["wall_after_ns"]<=ctrl["go_before_ns"]
           and reap<=b["wall_before_ns"]<=b["wall_after_ns"]
           and 0<=r["wall_inner_ns"]-v["elapsed_ns"]<=300_000_000
           and r["clock_bracket_upper_delta_ns"]*10<7*2*r["wall_inner_ns"],"fixed-server-upper-cpu-headroom")
    return timing_eligibility(v,count)

def phase_run(client,cpus,port,count,seconds,server,binary,start,clock,on_end=None):
    m.need((count,seconds) in ((4,15),(64,45)),"fixed-phase-count-budget")
    env=dict(os.environ,GOMAXPROCS="2")
    with tempfile.TemporaryFile() as output,tempfile.TemporaryFile() as error:
        before=obs.tcp_snapshot()
        ready_r,ready_w=os.pipe2(os.O_CLOEXEC|os.O_NONBLOCK)
        try:go_r,go_w=os.pipe2(os.O_CLOEXEC|os.O_NONBLOCK)
        except BaseException:
            os.close(ready_r);os.close(ready_w);raise
        owned={ready_r,ready_w,go_r,go_w}
        def close_fd(fd):
            if fd in owned:
                owned.remove(fd);os.close(fd)
        words=(client,"-port",port,"-requests",count,"-ready-fd",ready_w,"-go-fd",go_r)
        p=None;waiter=None;usage=None;failure=None;timed=False;callback=None
        ctrl={"initial_pipe_and_process":False,"ready_exact_eof":False,"go_reader_same_live_owner":False,
              "go_exact_sent_closed":False,"ready_end_ns":None,"tcp_pre_go_before_ns":None,
              "tcp_pre_go_after_ns":None,"go_before_ns":None,"go_after_ns":None}
        tcp_connected=tcp_go=after=None;cpu_before=cpu_after=None
        whole=time.monotonic_ns()
        end=whole
        try:
            m.need(zero_tcp(before),"fixed-before-preconnect-tcp")
            p=subprocess.Popen(m.pinned(words,cpus),stdin=subprocess.DEVNULL,stdout=output,stderr=error,
                               env=env,start_new_session=True,close_fds=True,pass_fds=(ready_w,go_r))
            waiter=OwnedWait(p)
            close_fd(ready_w);close_fd(go_r)
            initial=initial_client_owner(waiter,client,cpus,ready_r,go_w,ready_w,go_r,whole+SEC//2)
            ctrl["initial_pipe_and_process"]=True
            exact_token_read(ready_r,READY,whole+3*SEC)
            ctrl["ready_end_ns"]=time.monotonic_ns();ctrl["ready_exact_eof"]=True
            close_fd(ready_r)
            tcp_connected=obs.tcp_snapshot()
            root=child_identity(waiter,client,initial,cpus)
            m.need(same_pipe(os.fstat(go_w),(root/"fd"/str(go_r)).stat()),"fixed-go-reader-live-pipe")
            ctrl["go_reader_same_live_owner"]=True
            ctrl["tcp_pre_go_before_ns"]=time.monotonic_ns()
            tcp_go=obs.tcp_snapshot()
            ctrl["tcp_pre_go_after_ns"]=time.monotonic_ns()
            m.need(all(zero_tcp(t) for t in (before,tcp_connected,tcp_go)),"fixed-preconnect-tcp-noise")
            cpu_before=host.cpu_endpoint(server,binary,start,*clock)
            m.need(waiter.live(),"fixed-client-exited-before-go")
            ctrl["go_before_ns"]=time.monotonic_ns()
            exact_token_write(go_w,GO,ctrl["ready_end_ns"]+250_000_000)
            close_fd(go_w)
            ctrl["go_after_ns"]=time.monotonic_ns();ctrl["go_exact_sent_closed"]=True
            timed=not waiter.wait(whole+seconds*SEC)
            if timed:
                usage=waiter.terminate()
            else:
                usage=waiter.finish()
            end=usage["reap_ns"]
            # Exact owned process has exited. Capture server and TCP endpoints
            # immediately, before any retained raw projection or P2 work.
            cpu_after=host.cpu_endpoint(server,binary,start,*clock)
            after=obs.tcp_snapshot()
            if on_end is not None and not timed:callback=on_end(end)
        except (OSError,ValueError,TypeError,KeyError,subprocess.SubprocessError,OverflowError) as err:
            failure={"class":type(err).__name__,"reason":m.safe_failure(err)}
        finally:
            for fd in tuple(owned):close_fd(fd)
            if waiter is not None:
                try:
                    if usage is None:
                        # Closing both parent control ends first lets the
                        # child abort and close its untransferred sockets.
                        if not ctrl["go_exact_sent_closed"] and waiter.done.wait(3):usage=waiter.finish()
                        else:usage=waiter.terminate()
                finally:waiter.close()
            elif p is not None:
                # The exact direct child has not been reaped by another thread,
                # so its PID cannot be reused. No process-group kill.
                if p.poll() is None:p.kill()
                p.wait(timeout=8)
            if usage is not None:end=usage["reap_ns"]
            if after is None:
                try:after=obs.tcp_snapshot()
                except (OSError,ValueError,TypeError,KeyError) as err:
                    if failure is None:failure={"class":type(err).__name__,"reason":m.safe_failure(err)}
        data,raw_id=bounded_capture(output,RAW_CAP)
        stderr,err_id=bounded_capture(error,64*1024)
        exit_code=None if p is None else p.returncode
        whole_wall=end-whole
        v,original=project(data,count,exit_code,whole_wall)
        v.update(launch_profile=profile(count),expected_requests=CLIENTS*count,expected_connections=expected_connections(count),
                 client_exit=exit_code,whole_start_ns=whole,reap_ns=end,outer_wall_ns=whole_wall,
                 active_wall_ns=None if ctrl["go_before_ns"] is None else end-ctrl["go_before_ns"],
                 child_cpu_ns=None if usage is None else (usage["user_us"]+usage["system_us"])*1000,
                 owned_wait4=usage,control=ctrl,raw_client_stdout=raw_id,stderr_bytes=err_id["bytes"],
                 stderr_sha256=err_id["sha256"],tcp_before=before,tcp_after_preconnect=tcp_connected,
                 tcp_pre_go=tcp_go,tcp_after=after,tcp_delta=None,timed_out=timed,post_client_observation_failure=failure)
        try:
            if after is not None:v["tcp_delta"]=obs.tcp_delta(before,after)
            if cpu_before is not None and cpu_after is not None:
                v["server_cpu"]={"before":cpu_before,"after":cpu_after,
                                 "result":host.cpu_delta(cpu_before,cpu_after,clock[2],clock[1],CLIENTS*count,2)}
        except (OSError,ValueError,TypeError,KeyError) as err:
            if v["post_client_observation_failure"] is None:
                v["post_client_observation_failure"]={"class":type(err).__name__,"reason":m.safe_failure(err)}
        return v,end,callback,original
def write_phase(d,name,v,row,original,count):
    path=d/(name+".json")
    m.save(path,v)
    record={"file":path.name,"identity":m.identity(path),"summary":None,"original_stdout":None}
    row["client_phases"][name]=record
    if original is not None:
        exact=d/(name+"-stdout.json")
        m.strict.write_new(exact,original)
        m.need(m.identity(exact)==v["raw_client_stdout"],"fixed-original-wire-retention")
        record["original_stdout"]=m.identity(exact)
    if v["tcp_before"]!=ZERO or (v["tcp_after_preconnect"] is not None and v["tcp_after_preconnect"]!=ZERO) or (v["tcp_pre_go"] is not None and v["tcp_pre_go"]!=ZERO):
        m.need(False,"fixed-preconnect-tcp-refused")
    if v["tcp_after"] is not None and v["tcp_after"]!=ZERO:
        m.need(False,"fixed-schedule-tcp-refused")
    record["summary"]=eligible(v,count)
