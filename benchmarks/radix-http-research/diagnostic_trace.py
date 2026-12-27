#!/usr/bin/env python3
"""Fixed Go1.26.12 parsed-timeline model, never a physical overlap proof."""
import bisect
import contextlib
import hashlib
import math
import os
from pathlib import Path
import re
import resource
import selectors
import subprocess
import time
import decoder_preflight as prep

TRACE_CAP=128<<20
PARSED_CAP=1<<30
LINE_CAP=16<<10
EVENT_CAP=8_000_000
SELECTED_CAP=1_500_000
STDERR_CAP=1<<20
DECODE_TIMEOUT=120
QUANTUM=64
ANCHOR_CAP=100_000
CLIENTS=16
COUNT=48_000
RATE=3000
PER=3000
STATES=("Undetermined","NotExist","Runnable","Running","Waiting","Syscall")
STW_GC={"GC mark termination","GC sweep termination"}
STW_OTHER={"unknown","write heap dump","goroutine profile","goroutine profile cleanup",
           "all goroutines stack trace","read mem stats","AllThreadsSyscall","GOMAXPROCS",
           "start trace","stop trace","CountPagesInUse (test)","ReadMetricsSlow (test)",
           "ReadMemStatsSlow (test)","PageCachePagesLeaked (test)","ResetDebugLog (test)"}
METRICS=(
    ("/gc/cycles/automatic:gc-cycles","uint64"),("/gc/cycles/forced:gc-cycles","uint64"),
    ("/gc/cycles/total:gc-cycles","uint64"),("/gc/heap/allocs:bytes","uint64"),
    ("/gc/heap/allocs:objects","uint64"),("/cpu/classes/gc/mark/assist:cpu-seconds","float64"),
    ("/cpu/classes/gc/total:cpu-seconds","float64"),("/sched/latencies:seconds","histogram"),
    ("/sched/pauses/total/gc:seconds","histogram"),("/sched/pauses/total/other:seconds","histogram"),
)
HEAD=re.compile(r"M=(-?[0-9]+) P=(-?[0-9]+) G=(-?[0-9]+) ([A-Za-z]+) Time=([0-9]+)(?: (.*))?")
SYNC=re.compile(r"N=([0-9]+)(?: Trace=[0-9]+ Mono=-?[0-9]+ Wall=[^ ]+)?")
LOG=re.compile(r'Task=([0-9]+) Category="(fang-worker-ordinal|fang-phase-anchor)" Message="([0-9]+|begin|end)"')
STATE=re.compile(r'GoID=([0-9]+) ([A-Za-z]+)->([A-Za-z]+) Reason="(?:[^"\\]|\\.)*"')
RANGE=re.compile(r'Name="([^"\\]+)" Scope=(None|Goroutine\([0-9]+\)|Proc\([0-9]+\))(?: Attributes=\[.*\])?')
KINDS={"Sync","Metric","Label","StackSample","RangeBegin","RangeActive","RangeEnd",
       "TaskBegin","TaskEnd","RegionBegin","RegionEnd","Log","StateTransition","Experimental"}
CATEGORIES=("Runnable","Waiting","Running","Syscall","NotExist","GC-STW","other-STW","GC-mark","GC-assist")


def need(ok):
    if not ok: raise ValueError("fixed diagnostic parsed timeline refused")


def digest(path):
    with path.open("rb") as stream:return hashlib.file_digest(stream,"sha256").hexdigest()


def bounded_file(path,cap):
    st=path.lstat()
    need(path.is_file() and not path.is_symlink() and 0<st.st_size<=cap)
    return {"bytes":st.st_size,"sha256":digest(path)}


def limit_child():
    _,hard=resource.getrlimit(resource.RLIMIT_FSIZE)
    need(hard==resource.RLIM_INFINITY or hard>=STDERR_CAP)
    resource.setrlimit(resource.RLIMIT_FSIZE,(STDERR_CAP,STDERR_CAP))


DECODE_LIMIT_NS=DECODE_TIMEOUT*1_000_000_000
STREAM_GUARDS={"spawn","timeout","selector-expired-before-deadline","wait-expired-before-deadline",
               "read-error","output-cap","line-cap","utf8","trailing-line","abandoned"}

def stream_reason(value):
    if value["guard_reason"] is not None:return value["guard_reason"]
    if not value["eof"] or value["natural_exit"] is None:return "incomplete"
    if value["natural_exit"]!=0:return "exit"
    if value["stdout"]["bytes"]>PARSED_CAP:return "output-cap"
    if value["stderr"] is None:return "stderr-unavailable"
    if value["stderr"]["bytes"]!=0:return "stderr"
    if value["stdout"]["bytes"]==0:return "empty-output"
    return None

def validate_stream(result):
    fields={"eof","natural_exit","guard_reason","guard_terminated_child","observed_ns","stdout","stderr","status","reason"}
    need(type(result) is dict and set(result)==fields
         and type(result["eof"]) is type(result["guard_terminated_child"]) is bool
         and type(result["observed_ns"]) is int and 0<=result["observed_ns"]<2**63
         and (result["natural_exit"] is None or type(result["natural_exit"]) is int and -255<=result["natural_exit"]<=255)
         and (result["guard_reason"] is None or result["guard_reason"] in STREAM_GUARDS)
         and (result["guard_reason"] is not None or not result["guard_terminated_child"] and result["observed_ns"]<DECODE_LIMIT_NS)
         and (result["guard_reason"]!="timeout" or result["observed_ns"]>=DECODE_LIMIT_NS)
         and (result["guard_reason"]!="selector-expired-before-deadline" or result["observed_ns"]<DECODE_LIMIT_NS
              and not result["eof"] and result["natural_exit"] is None)
         and (result["guard_reason"]!="wait-expired-before-deadline" or result["observed_ns"]<DECODE_LIMIT_NS
              and result["eof"] and result["natural_exit"] is None)
         and (result["natural_exit"] is None or result["eof"] and not result["guard_terminated_child"]
              and (result["guard_reason"] is None or result["guard_reason"]=="timeout" and result["observed_ns"]>=DECODE_LIMIT_NS)))
    for field,cap in (("stdout",PARSED_CAP+65536),("stderr",STDERR_CAP)):
        q=result[field]
        if q is None:
            need(field=="stderr");continue
        need(type(q) is dict and set(q)=={"bytes","sha256"} and type(q["bytes"]) is int and 0<=q["bytes"]<=cap
             and isinstance(q["sha256"],str) and re.fullmatch(r"[a-f0-9]{64}",q["sha256"]) is not None
             and (q["bytes"]!=0 or q["sha256"]==prep.EMPTY_SHA))
    reason=stream_reason(result)
    need(result["reason"]==reason and result["status"]==("admitted" if reason is None else "refused"))
    return result

def selector_expiry(observed_ns):
    need(type(observed_ns) is int and observed_ns>=0)
    return "timeout" if observed_ns>=DECODE_LIMIT_NS else "selector-expired-before-deadline"

def observed_wait(proc,started,deadline,clock=time.monotonic_ns):
    natural,observed,guard=prep.await_natural_exit(proc,started,deadline,clock)
    if guard=="timeout" and observed<deadline-started:
        need(natural is None)
        guard="wait-expired-before-deadline"
    return natural,observed,guard

def lines_from_trace(go,binary,raw,stderr,result):
    # Direct exact prepared cmd/trace. Keep original caps/environment, no raw
    # parsed stream or stderr uploaded. The model consumes exactly these lines.
    started=time.monotonic_ns();deadline=started+DECODE_LIMIT_NS
    total=0;hasher=hashlib.sha256();pending=b"";proc=None;sel=None
    natural=None;eof=False;guard=None;killed=False;observed=None
    try:
        try:
            with stderr.open("xb") as err:
                proc=subprocess.Popen([str(binary),"-d=parsed",str(raw)],stdout=subprocess.PIPE,
                                      stderr=err,env=prep.decoder_env(go),stdin=subprocess.DEVNULL,
                                      start_new_session=True,preexec_fn=limit_child)
        except (OSError,ValueError,subprocess.SubprocessError):
            guard="spawn"
        if proc is not None and guard is None:
            try:
                sel=selectors.DefaultSelector()
                sel.register(proc.stdout,selectors.EVENT_READ)
                fd=proc.stdout.fileno();os.set_blocking(fd,False)
                while guard is None:
                    now=time.monotonic_ns();left=deadline-now
                    if left<=0:
                        observed=now-started;guard=selector_expiry(observed);break
                    if not sel.select(left/1_000_000_000):
                        observed=time.monotonic_ns()-started
                        guard=selector_expiry(observed);break
                    try:chunk=os.read(fd,65536)
                    except BlockingIOError:continue
                    except OSError:guard="read-error";break
                    if not chunk:
                        eof=True
                        if time.monotonic_ns()>=deadline:
                            natural,observed,guard=observed_wait(proc,started,deadline)
                        break
                    total+=len(chunk);hasher.update(chunk)
                    if total>PARSED_CAP:guard="output-cap";break
                    pending+=chunk
                    while b"\n" in pending:
                        line,pending=pending.split(b"\n",1)
                        if len(line)>LINE_CAP:guard="line-cap";break
                        try:text=line.decode("utf-8","strict")
                        except UnicodeError:guard="utf8";break
                        yield text
                    if len(pending)>LINE_CAP:guard="line-cap"
                if guard is None and pending:guard="trailing-line"
                if guard is None:
                    natural,observed,guard=observed_wait(proc,started,deadline)
            except (OSError,ValueError,subprocess.SubprocessError):
                if guard is None:guard="read-error"
    finally:
        if observed is None:observed=time.monotonic_ns()-started
        if guard is None and not eof:guard="abandoned"
        if sel is not None:sel.close()
        if proc is not None:
            proc.stdout.close()
            if proc.poll() is None:killed=prep.stop_owned(proc) or killed
        try:stderr_id=prep.receipt(stderr,STDERR_CAP,True)
        except (OSError,prep.Refused):stderr_id=None
        value={"eof":eof,"natural_exit":natural,"guard_reason":guard,"guard_terminated_child":killed,
               "observed_ns":observed,"stdout":{"bytes":total,"sha256":hasher.hexdigest()},"stderr":stderr_id}
        reason=stream_reason(value)
        result.update(value|{"status":"admitted" if reason is None else "refused","reason":reason})

def decode_model(go,binary,raw,stderr,attempt):
    # A model failure is not a decoder failure. Drain the same bounded stream
    # after its first model refusal solely to observe natural decoder status;
    # never resume or relax the full original consume() model.
    receipt={};model=None;parse_status="refused"
    with contextlib.closing(lines_from_trace(go,binary,raw,stderr,receipt)) as stream:
        try:
            model=consume(stream)
            parse_status="accepted"
        except (ValueError,TypeError,KeyError,IndexError,RuntimeError,OverflowError):
            for _ in stream:pass
    validate_stream(receipt)
    attempt.update({"decoder":receipt,"parse_status":parse_status,"selected_model_status":"not-reached"})
    need(receipt["status"]=="admitted" and parse_status=="accepted")
    return model


def classify_range(name,scope,workers):
    if name.startswith("stop-the-world (") and name.endswith(")"):
        reason=name[len("stop-the-world ("):-1]
        need(reason in STW_GC|STW_OTHER and scope.startswith("Goroutine("))
        return "GC-STW" if reason in STW_GC else "other-STW"
    if name=="GC concurrent mark phase":
        need(scope=="None");return "GC-mark"
    if name=="GC incremental sweep":
        need(scope.startswith("Proc("));return None
    if name=="GC mark assist":
        need(scope.startswith("Goroutine("))
        gid=int(scope[10:-1])
        return "GC-assist" if gid in workers else None
    need(False)


def consume(lines):
    last=-1;sync=0;headers=0;last_kind=None;counts={x:0 for x in KINDS}
    markers={};anchors={};workers={};states={};confirm={};transitions={}
    ranges={};range_confirm={};range_rows=[];selected=0
    for line in lines:
        if not line:continue
        if line.startswith(("\t","Stack=","TransitionStack=")):
            continue
        m=HEAD.fullmatch(line)
        need(m is not None)
        mid,pid,gid,kind,t,detail=m.groups()
        gid=int(gid);t=int(t);detail=detail or ""
        headers+=1;need(headers<=EVENT_CAP and kind in KINDS and t>last)
        last=t;last_kind=kind;counts[kind]+=1
        if kind=="Sync":
            z=SYNC.fullmatch(detail)
            need(z is not None and int(z[1])==sync+1)
            sync+=1
            continue
        need(sync>0)
        if kind=="Log" and ("fang-worker-ordinal" in detail or "fang-phase-anchor" in detail):
            z=LOG.fullmatch(detail)
            need(z is not None and z[1]=="0" and gid>0)
            if z[2]=="fang-worker-ordinal":
                need(z[3].isdigit())
                ordinal=int(z[3])
                need(0<=ordinal<CLIENTS and str(ordinal)==z[3] and ordinal not in markers and gid not in workers
                     and "begin" not in anchors)
                markers[ordinal]=t;workers[gid]=ordinal;states[gid]="Running"
                transitions[ordinal]=[(t,"Running")]
            else:
                key=z[3]
                need(key in ("begin","end") and key not in anchors and len(markers)==CLIENTS
                     and (key=="begin" or "begin" in anchors) and gid not in workers)
                if key=="begin":anchors[key]=(t,gid)
                else:
                    need(anchors["begin"][1]==gid)
                    anchors[key]=(t,gid)
        elif kind=="StateTransition":
            # Event context G is a different role than the target GoID.
            # Ignore ProcID state rows; the pinned reader itself validates them.
            if detail.startswith("ProcID="):continue
            z=STATE.fullmatch(detail);need(z is not None)
            target=int(z[1]);old,new=z[2],z[3]
            need(old in STATES and new in STATES)
            if target not in workers:continue
            need(old==states[target] and new!="Undetermined")
            if old==new:
                # The exact pinned GoStatus/GoStatusStack witnesses existing
                # state at later generations; never count a transition.
                need(sync>1 and new not in ("Undetermined","NotExist")
                     and detail.endswith('Reason=""') and confirm.get(target)!=sync)
                confirm[target]=sync
            else:
                selected+=1;need(selected<=SELECTED_CAP)
                states[target]=new;transitions[workers[target]].append((t,new))
        elif kind in ("RangeBegin","RangeActive","RangeEnd"):
            z=RANGE.fullmatch(detail);need(z is not None)
            name,scope=z[1],z[2]
            category=classify_range(name,scope,workers)
            key=(name,scope)
            if kind=="RangeBegin":
                need(key not in ranges)
                ranges[key]=(t,False)
            elif kind=="RangeActive":
                if sync==1:
                    need(key not in ranges)
                    ranges[key]=(t,True)
                else:
                    need(key in ranges and range_confirm.get(key)!=sync)
                range_confirm[key]=sync
            else:
                need(key in ranges)
                start,left=ranges.pop(key)
                if category is not None:
                    ordinal=None
                    if category=="GC-assist":ordinal=workers[int(scope[10:-1])]
                    selected+=1;need(selected<=SELECTED_CAP)
                    range_rows.append((category,ordinal,start,t,left,False))
            need(len(ranges)<=4096)
    need(headers>0 and sync>=2 and last_kind=="Sync" and set(markers)==set(range(CLIENTS))
         and set(anchors)=={"begin","end"} and anchors["begin"][0]<anchors["end"][0]<last
         and all(t<anchors["begin"][0] for t in markers.values()))
    for (name,scope),(start,left) in ranges.items():
        category=classify_range(name,scope,workers)
        if category is not None:
            ordinal=workers[int(scope[10:-1])] if category=="GC-assist" else None
            range_rows.append((category,ordinal,start,last,left,True))
    return {"parsed_events":headers,"sync_count":sync,"kind_counts":counts,"final":last,
            "anchor_times":{k:x[0] for k,x in anchors.items()},"transitions":transitions,"ranges":range_rows}


def anchor_model(anchors,marker_times,elapsed,outer):
    need(type(anchors) is list and len(anchors)==2
         and set(marker_times)=={"begin","end"})
    model=[]
    for row,key in zip(anchors,("begin","end")):
        need(set(row)=={"name","before_ns","after_ns"} and row["name"]==key
             and type(row["before_ns"]) is type(row["after_ns"]) is int
             and 0<=row["before_ns"]<=row["after_ns"]<=outer
             and row["after_ns"]-row["before_ns"]<=50_000_000)
        t=marker_times[key]
        model.append((t-row["after_ns"]-QUANTUM,t-row["before_ns"]+QUANTUM))
    need(anchors[0]["after_ns"]<elapsed<=anchors[1]["before_ns"])
    lo=max(x[0] for x in model);hi=min(x[1] for x in model)
    need(0<=hi-lo<=ANCHOR_CAP)
    return lo,hi


def offsets(t,lo,hi):
    return [t-hi-QUANTUM,t-lo+QUANTUM]


def modeled_timeline(parsed,anchors,elapsed,outer):
    lo,hi=anchor_model(anchors,parsed["anchor_times"],elapsed,outer)
    output={"schema":"fang-radix-conditional-parsed-timeline-v1","parsed_events":parsed["parsed_events"],
            "sync_count":parsed["sync_count"],"kind_counts":parsed["kind_counts"],
            "nominal_trace_quantum_ns":QUANTUM,"anchor_model_width_ns":hi-lo,
            "causal_reader_fixup_unbounded_by_quantum":True,"physical_overlap_or_cause_claim":False,
            "anchors":anchors,"worker_states":{},"ranges":[]}
    end=offsets(parsed["final"],lo,hi)
    need(end[0]>=elapsed)
    for ordinal,records in sorted(parsed["transitions"].items()):
        need(records and records[0][1]=="Running" and offsets(records[0][0],lo,hi)[1]<0)
        result=[]
        for i,(start,state) in enumerate(records):
            stop=records[i+1][0] if i+1<len(records) else parsed["final"]
            need(start<stop)
            result.append({"state":state,"start":offsets(start,lo,hi),"end":offsets(stop,lo,hi)})
        output["worker_states"][str(ordinal)]=result
    for category,ordinal,start,stop,left,right in sorted(parsed["ranges"],key=lambda x:(x[2],x[3],x[0])):
        need(start<stop)
        a,b=offsets(start,lo,hi),offsets(stop,lo,hi)
        # Active at trace start or still open after stop may only censor
        # outside the measured window; otherwise reject timeline ambiguity.
        need(not left or a[1]<0)
        need(not right or b[0]>=elapsed)
        output["ranges"].append({"category":category,"ordinal":ordinal,"start":a,"end":b,
                                 "left_censored":left,"right_censored":right})
    validate_timeline(output,anchors,elapsed,outer)
    return output


def validate_timeline(timeline,anchors,elapsed,outer):
    fields={"schema","parsed_events","sync_count","kind_counts","nominal_trace_quantum_ns",
            "anchor_model_width_ns","causal_reader_fixup_unbounded_by_quantum","physical_overlap_or_cause_claim",
            "anchors","worker_states","ranges"}
    need(type(timeline) is dict and set(timeline)==fields
         and timeline["schema"]=="fang-radix-conditional-parsed-timeline-v1"
         and timeline["nominal_trace_quantum_ns"]==QUANTUM
         and timeline["causal_reader_fixup_unbounded_by_quantum"] is True
         and timeline["physical_overlap_or_cause_claim"] is False
         and type(timeline["anchor_model_width_ns"]) is int and 0<=timeline["anchor_model_width_ns"]<=ANCHOR_CAP
         and type(timeline["parsed_events"]) is int and 0<timeline["parsed_events"]<=EVENT_CAP
         and type(timeline["sync_count"]) is int and timeline["sync_count"]>=2
         and set(timeline["kind_counts"])==KINDS and all(type(v) is int and v>=0 for v in timeline["kind_counts"].values())
         and sum(timeline["kind_counts"].values())==timeline["parsed_events"]
         and timeline["kind_counts"]["Sync"]==timeline["sync_count"]
         and timeline["anchors"]==anchors and len(anchors)==2
         and anchors[0]["name"]=="begin" and anchors[1]["name"]=="end"
         and 0<=anchors[0]["before_ns"]<=anchors[0]["after_ns"]<elapsed<=anchors[1]["before_ns"]<=anchors[1]["after_ns"]<=outer
         and set(timeline["worker_states"])==set(map(str,range(CLIENTS))) and type(timeline["ranges"]) is list)
    width=timeline["anchor_model_width_ns"]+2*QUANTUM
    def bound(x):
        return type(x) is list and len(x)==2 and all(type(v) is int for v in x) and x[1]-x[0]==width
    selected=0
    for rows in timeline["worker_states"].values():
        need(type(rows) is list and rows)
        need(rows[0]["state"]=="Running" and rows[0]["start"][1]<0 and rows[-1]["end"][0]>=elapsed)
        for i,r in enumerate(rows):
            selected+=1
            need(set(r)=={"state","start","end"} and r["state"] in STATES and r["state"]!="Undetermined"
                 and bound(r["start"]) and bound(r["end"]) and r["start"][0]<r["end"][0]
                 and (i==0 or rows[i-1]["end"]==r["start"] and rows[i-1]["state"]!=r["state"]))
    for r in timeline["ranges"]:
        selected+=1
        need(set(r)=={"category","ordinal","start","end","left_censored","right_censored"}
             and r["category"] in ("GC-STW","other-STW","GC-mark","GC-assist")
             and (type(r["ordinal"]) is int and 0<=r["ordinal"]<CLIENTS if r["category"]=="GC-assist" else r["ordinal"] is None)
             and bound(r["start"]) and bound(r["end"]) and r["start"][0]<r["end"][0]
             and type(r["left_censored"]) is type(r["right_censored"]) is bool
             and (not r["left_censored"] or r["start"][1]<0)
             and (not r["right_censored"] or r["end"][0]>=elapsed))
    need(selected<=SELECTED_CAP+CLIENTS)
    return True


def metrics_row(row,name,kind):
    need(type(row) is dict and row.get("name")==name)
    if row=={"name":name,"kind":"unavailable"}:return None
    need(row.get("kind")==kind)
    if kind=="uint64":
        need(set(row)=={"name","kind","uint"} and type(row["uint"]) is int and 0<=row["uint"]<1<<63)
        return row["uint"]
    if kind=="float64":
        v=row.get("float")
        need(set(row)=={"name","kind","float"} and type(v) in (float,int) and math.isfinite(v) and 0<=v<1e12)
        return v
    need(set(row)=={"name","kind","buckets","counts"} and type(row["buckets"]) is type(row["counts"]) is list
         and 0<len(row["counts"])<=512 and len(row["buckets"])==len(row["counts"])+1
         and all(type(v) is str and len(v)<=40 and re.fullmatch(r"(?:[+-]Inf|[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)",v) for v in row["buckets"])
         and all(type(v) is int and 0<=v<1<<63 for v in row["counts"]))
    values=[float(v) for v in row["buckets"]]
    need(all(a<b for a,b in zip(values,values[1:]))
         and all(math.isfinite(v) for v in values[1:-1]))
    return row["buckets"],row["counts"]


def metric_replay(data,elapsed,outer,trace_size):
    need(set(data)=={"schema","trace_bytes","anchors","before","after","before_start_ns","before_end_ns",
                     "after_start_ns","after_end_ns"} and data["schema"]=="fang-radix-go-trace-anchors-v1"
         and data["trace_bytes"]==trace_size
         and all(type(data[k]) is int for k in ("before_start_ns","before_end_ns","after_start_ns","after_end_ns"))
         and -outer<=data["before_start_ns"]<=data["before_end_ns"]<=0
         and elapsed<=data["after_start_ns"]<=data["after_end_ns"]<=outer
         and len(data["before"])==len(data["after"])==len(METRICS))
    result={}
    for (name,kind),old,new in zip(METRICS,data["before"],data["after"]):
        a,b=metrics_row(old,name,kind),metrics_row(new,name,kind)
        if a is None or b is None:
            need(a is b is None)
            result[name]={"status":"unavailable","reason":"pinned runtime metric absent"}
        elif kind=="histogram":
            need(a[0]==b[0] and len(a[1])==len(b[1]) and all(x<=y for x,y in zip(a[1],b[1])))
            result[name]={"status":"measured","buckets":a[0],"delta_counts":[y-x for x,y in zip(a[1],b[1])]}
        else:
            need(b>=a)
            result[name]={"status":"measured","delta":b-a}
    return result


def raw_diagnostics(raw):
    need(len(raw["latency_ns"])==len(raw["late_ns"])==len(raw["blocked_ns"])==COUNT)
    late=raw["late_ns"];blocked=raw["blocked_ns"]
    need(all(type(v) is int and v>=0 for values in (late,blocked) for v in values))
    by_due=[];bins={}
    for sequence in range(COUNT):
        request,worker=divmod(sequence,CLIENTS)
        idx=worker*PER+request
        due=sequence*1_000_000_000//RATE
        sample=due+blocked[idx]+late[idx]
        q={"sequence":sequence,"worker":worker,"request":request,"index":idx,"due_ns":due,
           "blocked_ns":blocked[idx],"late_ns":late[idx],"sampled_await_timestamp_ns":sample}
        by_due.append(q)
        b=bins.setdefault(due//1_000_000,{"due_count":0,"late_ge_1ms":0,"late_sum_ns":0,"late_max_ns":0})
        b["due_count"]+=1;b["late_ge_1ms"]+=int(late[idx]>=1_000_000)
        b["late_sum_ns"]+=late[idx];b["late_max_ns"]=max(b["late_max_ns"],late[idx])
    clusters=[];group=[]
    def finish(g):
        if len(g)>=2 and len({r["worker"] for r in g})>=2:
            clusters.append({"rows":g,"sampled_timestamp_span_ns":max(r["sampled_await_timestamp_ns"] for r in g)
                                  -min(r["sampled_await_timestamp_ns"] for r in g)})
    for q in by_due:
        if q["late_ns"]<1_000_000:
            finish(group);group=[];continue
        if group and (q["sequence"]!=group[-1]["sequence"]+1 or
                      abs(q["sampled_await_timestamp_ns"]-group[-1]["sampled_await_timestamp_ns"])>100_000):
            finish(group);group=[]
        group.append(q)
    finish(group)
    top=set(sorted(range(COUNT),key=lambda i:raw["latency_ns"][i])[-max(1,COUNT//100):])
    selected=[q for q in by_due if q["late_ns"]>=1_000_000 or q["index"] in top]
    return {"clusters":clusters,"uniform_due_1ms_bins":[{"bin":k,**v} for k,v in sorted(bins.items())],
            "selected":selected,"top_one_pct_count":len(top),"not_wire_send_timestamps":True}


def union_ns(items):
    total=0;last=None
    for a,b in sorted(items):
        if a>=b:continue
        if last is None:last=[a,b]
        elif a>last[1]:total+=last[1]-last[0];last=[a,b]
        else:last[1]=max(last[1],b)
    return total+(last[1]-last[0] if last is not None else 0)


def conditional_overlap(q,timeline,prepared):
    start=q["due_ns"]+q["blocked_ns"];stop=q["sampled_await_timestamp_ns"]
    need(start<=stop)
    if start==stop:return {"index":q["index"],"window_ns":0,"overlap":{},"boundary_sensitive":False}
    worker=q["worker"]
    lower={k:[] for k in CATEGORIES};upper={k:[] for k in CATEGORIES}
    sensitive=False
    for cat,(rows,ends) in prepared[worker].items():
        for i in range(bisect.bisect_right(ends,start),len(rows)):
            a,b=rows[i]
            if a[0]>=stop:break
            if b[1]<=start:continue
            upper[cat].append((max(start,a[0]),min(stop,b[1])))
            lower[cat].append((max(start,a[1]),min(stop,b[0])))
            if a[0]<=start<=a[1] or a[0]<=stop<=a[1] or b[0]<=start<=b[1] or b[0]<=stop<=b[1]:
                sensitive=True
    result={}
    for cat in CATEGORIES:
        a,b=union_ns(lower[cat]),union_ns(upper[cat])
        need(0<=a<=b<=stop-start)
        if a!=b:sensitive=True
        if b:result[cat]={"parsed_model_overlap_lower_ns":a,"parsed_model_overlap_upper_ns":b}
    return {"index":q["index"],"window_ns":stop-start,"overlap":result,"boundary_sensitive":sensitive}


def associations(raw_report,timeline):
    need(timeline["physical_overlap_or_cause_claim"] is False
         and set(timeline["worker_states"])==set(map(str,range(CLIENTS))))
    prepared={}
    for worker in range(CLIENTS):
        rows=[(r["state"],r["start"],r["end"]) for r in timeline["worker_states"][str(worker)]]
        rows.extend((r["category"],r["start"],r["end"]) for r in timeline["ranges"] if r["ordinal"] in (None,worker))
        need(all(c in CATEGORIES and type(a) is type(b) is list and len(a)==len(b)==2
                 and all(type(v) is int for v in (*a,*b)) and a[0]<=a[1] and b[0]<=b[1] and a[0]<b[1]
                 for c,a,b in rows))
        categories={}
        for cat in CATEGORIES:
            seq=sorted([(a,b) for c,a,b in rows if c==cat],key=lambda r:r[1][1])
            need(all(a[0][0]<=b[0][0] and a[1][1]<=b[1][1] for a,b in zip(seq,seq[1:])))
            categories[cat]=(seq,[b[1] for _,b in seq])
        prepared[worker]=categories
    return {"physical_overlap_or_cause_claim":False,
            "selected":[conditional_overlap(q,timeline,prepared) for q in raw_report["selected"]]}
