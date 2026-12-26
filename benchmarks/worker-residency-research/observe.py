"""Read-only, bounded observations of the exact owned synthetic Linux child.

Raw identities, /proc syscall words, virtual addresses and pagemap low bits
never cross the observer. No memory contents, privileged page info or stop.
"""
import math
import os
from pathlib import Path
import re
import stat
import struct
import time

PROC=Path("/proc")
PAGE=4096
MAX_TASKS=1026
OFFSETS=tuple(range(-16,1))
FLAGS=(1<<63)|(1<<62)|(1<<61)|(1<<56)
MEM=("VmSize","VmRSS","VmHWM","RssAnon","RssFile","RssShmem")
ROLL=("Rss","Pss","Pss_Anon","Pss_File","Pss_Shmem","Anonymous","Private_Dirty","Private_Clean","Swap")
MAP_METRICS=("Size","Rss","Pss","Anonymous","Private_Dirty","Private_Clean","Swap")
HUGE=("AnonHugePages","ShmemPmdMapped","FilePmdMapped","Shared_Hugetlb","Private_Hugetlb")
CLASSES=("exact-image","anonymous-private-writable","anonymous-other","file-other","special")
TCP_FIELDS=("ListenOverflows","ListenDrops","TCPSynRetrans","RetransSegs")

class Refused(ValueError):
    """Fixed diagnostic category only; never interpolate raw private data."""

def need(ok,reason):
    if not ok: raise Refused(reason)

def within(deadline):
    need(time.monotonic_ns()<=deadline,"observation-deadline")

def read(path,cap=8192,empty=False):
    with path.open("rb") as f: raw=f.read(cap+1)
    need((empty or bool(raw)) and len(raw)<=cap,"bounded-proc-read")
    return raw

def lines(path,cap=8192):
    return read(path,cap).decode("ascii","strict").splitlines()

def field_map(raw):
    result={}
    for line in raw:
        if ":" not in line: continue
        key,value=line.split(":",1)
        need(key not in result,"duplicate-proc-field")
        result[key]=value.strip()
    return result

def uint(value):
    need(re.fullmatch(r"[0-9]+",value or "") is not None,"proc-integer")
    return int(value)

def bytes_fields(values,names):
    result={}
    for key in names:
        pair=values.get(key,"").split()
        need(len(pair)==2 and pair[1]=="kB","proc-kib-field")
        result[key]=uint(pair[0])*1024
    return result

def status(root):
    return field_map(lines(root/"status",64*1024))

def start_stat(root):
    raw=read(root/"stat").decode("ascii","strict")
    left,separator,right=raw.rpartition(")")
    need(separator==")" and re.match(r"[1-9][0-9]* \(",left) is not None,"proc-stat-frame")
    fields=right.split()
    need(len(fields)>=20 and fields[0] in ("R","S","D","T","t","X","Z","I","P"),"proc-stat-fields")
    return (uint(fields[19]),fields[0],uint(fields[11])+uint(fields[12]))

def proc_identity(root,start,binary,cpus):
    current=start_stat(root)
    need(current[0]==start and start>0 and current[1] not in ("X","Z","T","t"),"child-start-identity")
    need((root/"exe").samefile(binary),"child-executable-identity")
    values=status(root)
    uid=int(os.environ["FANG_RESEARCH_UID"]); gid=int(os.environ["FANG_RESEARCH_GID"])
    need(tuple(map(uint,values.get("Uid","").split()))==(uid,)*4
         and tuple(map(uint,values.get("Gid","").split()))==(gid,)*4
         and all(values.get(key)=="0000000000000000" for key in ("CapPrm","CapEff","CapAmb"))
         and os.readlink(root/"ns/net")==os.environ["FANG_RESEARCH_EXPECT_NET_NS"],"child-namespace-credentials")
    need(parse_cpulist(values.get("Cpus_allowed_list",""))==set(cpus),"child-affinity")
    return current

def parse_cpulist(value):
    need(re.fullmatch(r"[0-9]+(?:-[0-9]+)?(?:,[0-9]+(?:-[0-9]+)?)*",value or "") is not None,"affinity-format")
    result=[]
    for field in value.split(","):
        a=field.split("-"); lo=int(a[0]); hi=int(a[-1])
        need(0<=lo<=hi<=65535 and hi-lo<=64,"affinity-bounds")
        result.extend(range(lo,hi+1))
    need(0<len(result)<=64 and len(set(result))==len(result),"affinity-duplicate")
    return set(result)

def tcp_snapshot():
    result={}
    for filename,prefix,names in (
        ("netstat","TcpExt:",TCP_FIELDS[:3]),("snmp","Tcp:",TCP_FIELDS[3:])):
        matched=[row.split()[1:] for row in lines(PROC/"net"/filename,256*1024) if row.startswith(prefix+" ")]
        need(len(matched)==2 and len(matched[0])==len(matched[1]) and len(set(matched[0]))==len(matched[0]),"tcp-counter-frame")
        values=dict(zip(*matched,strict=True))
        for name in names: result[name]=uint(values.get(name,""))
    return result

def tcp_delta(before,after):
    need(set(before)==set(after)==set(TCP_FIELDS),"tcp-counter-roster")
    need(all(type(before[k]) is type(after[k]) is int and 0<=before[k]<=after[k] for k in TCP_FIELDS),"tcp-counter-reset")
    return {k:after[k]-before[k] for k in TCP_FIELDS}

def fd_roster(root,deadline):
    result={}
    for fd in (root/"fd").iterdir():
        within(deadline)
        need(fd.name.isdecimal() and len(result)<4096,"fd-roster-bounds")
        result[int(fd.name)]=os.readlink(fd)
    return result

def active_fd_roster(root,deadline):
    # P1/P2 are observations of a possibly moving process. Preserve the
    # actual vanished count rather than claim a stable quiet FD roster.
    result={}; vanished=0
    paths=list((root/"fd").iterdir())
    need(len(paths)<=4096,"fd-roster-bounds")
    for fd in paths:
        within(deadline)
        need(fd.name.isdecimal(),"fd-roster-frame")
        try:result[int(fd.name)]=os.readlink(fd)
        except FileNotFoundError:vanished+=1
    return result,vanished


def fd_type(link,listener):
    if link==listener: return "listener"
    if re.fullmatch(r"socket:\[[0-9]+\]",link): return "other-socket"
    if re.fullmatch(r"pipe:\[[0-9]+\]",link): return "pipe"
    if link=="anon_inode:[eventpoll]": return "eventpoll"
    if link=="anon_inode:[eventfd]": return "eventfd"
    return "other"

def fd_counts(roster,listener):
    classes=("listener","other-socket","pipe","eventpoll","eventfd","other")
    return {k:sum(fd_type(v,listener)==k for v in roster.values()) for k in classes}

def pipe_identity(parent,child):
    need(stat.S_ISFIFO(parent.st_mode) and stat.S_ISFIFO(child.st_mode)
         and (parent.st_dev,parent.st_ino)==(child.st_dev,child.st_ino),"controller-pipe-identity")
    return (parent.st_dev,parent.st_ino)

def syscall(raw):
    fields=raw.strip().split()
    if fields==["running"]: return None
    if len(fields)==3 and fields[0]=="-1": return None
    need(len(fields)==9 and re.fullmatch(r"[0-9]+",fields[0]) is not None
         and all(re.fullmatch(r"0x[0-9a-fA-F]+",v) for v in fields[1:]),"syscall-frame")
    words=tuple(int(v,16) for v in fields[1:])
    need(all(0<=v<1<<64 for v in words),"syscall-word-bounds")
    return int(fields[0]),words[:6],words[6]  # IP not retained even privately.

def task_role(record,main_tid,listener,fd,stdin_link):
    if record["tid"]==main_tid: return ("main",None)
    view=record["syscall"]
    if view is None or record["state"]!="S": return ("other",None)
    call,args,_=view
    # Pinned Rattle runtime futex.rt: FUTEX_WAIT_PRIVATE=128,
    # no_timeout sets r10=0; shared condvar notices address must agree.
    if call==202 and args[0]>0 and args[0]%4==0 and args[1]==128 and args[3]==0:
        return ("futex",args[0])
    # Fang Readiness::wait uses epoll_wait(..., 1, 0xffffffff).
    if call==232 and args[2]==1 and args[3]&0xffffffff==0xffffffff and fd.get(args[0])=="anon_inode:[eventpoll]":
        return ("epoll",args[0])
    # Stdin uses the pinned BufReader default 8192; the fixture's
    # one-byte caller read therefore blocks in read(0, buffer, 8192).
    if call==0 and args[0]==0 and args[2]==8192 and fd.get(0)==stdin_link:
        return ("controller",None)
    return ("other",None)

def read_cohort(root,main_tid,workers,cpus,deadline,roles=True):
    tasks={}
    paths=list((root/"task").iterdir())
    need(len(paths)==workers+2<=MAX_TASKS,"thread-count")
    for path in paths:
        within(deadline)
        need(path.name.isdecimal(),"task-identity-frame")
        tid=int(path.name)
        before=start_stat(path); values=status(path)
        try:
            view=syscall(read(path/"syscall").decode("ascii","strict"))
        except (OSError,ValueError,UnicodeError):
            if roles:raise
            view=None
        after=start_stat(path)
        need(before[0]==after[0]>0 and after[2]>=before[2] and
             parse_cpulist(values.get("Cpus_allowed_list",""))==set(cpus)
             and uint(values.get("Tgid",""))==main_tid and uint(values.get("Pid",""))==tid,
             "task-identity-or-affinity")
        # No claimed stable sleeping role if either state differs.
        state=before[1] if before[1]==after[1] else "changed"
        tasks[tid]={"tid":tid,"start":after[0],"state":state,"syscall":view,"ticks":after[2],
                    "switches":uint(values.get("voluntary_ctxt_switches",""))+uint(values.get("nonvoluntary_ctxt_switches",""))}
    need(set(tasks)=={int(x.name) for x in (root/"task").iterdir()} and main_tid in tasks,"task-roster-change")
    within(deadline)
    return tasks

def task_ids(tasks):
    return {tid:r["start"] for tid,r in tasks.items()}

def parked(tasks,main_tid,workers,fd,listener,stdin_link):
    classes={tid:task_role(row,main_tid,listener,fd,stdin_link) for tid,row in tasks.items()}
    roster={kind:[tid for tid,role in classes.items() if role[0]==kind] for kind in ("main","controller","futex","epoll","other")}
    need({k:len(v) for k,v in roster.items()}=={"main":1,"controller":1,"futex":workers-2,"epoll":2,"other":0},"parked-role-count")
    futex={classes[tid][1] for tid in roster["futex"]}
    epoll={classes[tid][1] for tid in roster["epoll"]}
    need(len(futex)==len(epoll)==1,"shared-wait-identity")
    need(roster["main"]==[main_tid] and fd_counts(fd,listener)["other-socket"]==0
         and fd_counts(fd,listener)["listener"]==fd_counts(fd,listener)["eventpoll"]==1,
         "parked-listener-only")
    return {"classes":classes,"ids":task_ids(tasks),"controller":roster["controller"][0],
            "futex":next(iter(futex)),"epoll":next(iter(epoll))}

def parked_receipt(left,right,workers):
    # Within each observation bracket, exact same roles/TIDs and wait identity.
    need(left==right,"parked-observation-changed")
    return {"threads":workers+2,"main":1,"controller":1,"futex":workers-2,"epoll":2,
            "same_private_wait_word":True,"same_epoll_descriptor":True,"controller_fd0_same_owned_pipe":True,
            "same_complete_roster_in_bracket":True,"same_roles_in_bracket":True}

def same_quiet(before,after):
    # Workers may legitimately swap readiness roles during the workload.
    # Require the population, controller, pool wait word and descriptor,
    # and exact private FD roster to survive, but not the same two watchers.
    need(before["parked"]["ids"]==after["parked"]["ids"] and before["parked"]["controller"]==after["parked"]["controller"]
         and before["parked"]["futex"]==after["parked"]["futex"] and before["parked"]["epoll"]==after["parked"]["epoll"]
         and before["fd"]==after["fd"] and before["pipe"]==after["pipe"],"quiet-cohort-or-fd-changed")
    return True

def smaps(raw,elf_identity):
    maps=[]; current=None
    header=re.compile(r"^([0-9a-f]+)-([0-9a-f]+) ([-rwxps]{4}) ([0-9a-f]+) ([0-9a-f]+):([0-9a-f]+) ([0-9]+)(?: +(.*))?$")
    def finish(row):
        if row is None:return
        metrics=bytes_fields(row["fields"],MAP_METRICS)
        need(metrics["Size"]==row["end"]-row["start"],"smaps-size")
        row["metrics"]=metrics
        row["identity"]=tuple(row[k] for k in ("start","end","perms","offset","major","minor","inode","name"))
        if row["inode"] and (row["major"],row["minor"],row["inode"])==elf_identity: kind="exact-image"
        elif row["inode"]:kind="file-other"
        elif row["name"] and not row["name"].startswith(("[anon:","[stack]")):kind="special"
        elif row["perms"]=="rw-p":kind="anonymous-private-writable"
        else:kind="anonymous-other"
        row["class"]=kind
        maps.append(row)
    for line in raw.splitlines():
        m=header.fullmatch(line)
        if m:
            finish(current)
            a,b,p,o,major,minor,inode,name=m.groups()
            current=dict(start=int(a,16),end=int(b,16),perms=p,offset=int(o,16),major=int(major,16),
                         minor=int(minor,16),inode=int(inode),name=name or "",fields={})
            need(current["start"]<current["end"] and len(maps)<8192,"smaps-map-bounds")
        else:
            need(current is not None and ":" in line,"smaps-frame")
            key,value=line.split(":",1)
            need(key not in current["fields"],"smaps-duplicate-field")
            current["fields"][key]=value.strip()
    finish(current)
    need(maps and all(a["end"]<=b["start"] for a,b in zip(maps,maps[1:])),"smaps-overlap-or-order")
    return maps

def map_summary(maps):
    return {kind:{"mappings":sum(row["class"]==kind for row in maps),
                  **{k:sum(row["metrics"][k] for row in maps if row["class"]==kind) for k in MAP_METRICS}}
            for kind in CLASSES}

def containing(maps,address):
    # Binary search without exporting any endpoint or raw mapping label.
    lo,hi=0,len(maps)
    while lo<hi:
        mid=(lo+hi)//2
        if maps[mid]["start"]<=address:lo=mid+1
        else:hi=mid
    if lo and address<maps[lo-1]["end"]:return maps[lo-1]
    return None

def observed_stack_maps(maps,tasks):
    chosen=set(); coverage={"threads":len(tasks),"matched":0,"missing_or_active":0,"outside":0}
    for task in tasks.values():
        view=task["syscall"]
        if view is None:
            coverage["missing_or_active"]+=1; continue
        row=containing(maps,view[2])
        if row is None or row["class"]!="anonymous-private-writable":
            coverage["outside"]+=1; continue
        coverage["matched"]+=1; chosen.add(row["identity"])
    return {"coverage":coverage,"unique_mappings":len(chosen),
            "overlaps_mapping_classes":True,"metrics":{k:sum(r["metrics"][k] for r in maps if r["identity"] in chosen) for k in MAP_METRICS}}

def huge_safe(row):
    # A mapped private writable anonymous page, with no current huge
    # mapping or hugetlb/advice flag and no THP eligibility ambiguity.
    f=row["fields"]
    return (row["class"]=="anonymous-private-writable" and row["inode"]==row["major"]==row["minor"]==0
        and bytes_fields(f,("KernelPageSize","MMUPageSize"))=={"KernelPageSize":PAGE,"MMUPageSize":PAGE}
        and all(value==0 for value in bytes_fields(f,HUGE).values())
        and f.get("THPeligible")=="0" and "VmFlags" in f
        and {"rd","wr"}<=set(f["VmFlags"].split()) and not {"ht","hg","sh"}&set(f["VmFlags"].split()))

def anchors_for(maps,tasks,park,workers):
    all_windows=[]; result={}
    for tid,role in park["classes"].items():
        task=tasks[tid]; view=task["syscall"]
        if view is None:continue
        anchor=(view[2]//PAGE)*PAGE; low=anchor-16*PAGE; high=anchor+PAGE
        all_windows.append((low,high,tid))
        if role[0] not in ("futex","epoll"):continue
        row=containing(maps,anchor)
        if row is not None and row["start"]<=low<high<=row["end"] and huge_safe(row):
            result[tid]=(anchor,row["identity"])
    # Disallow overlaps with another worker/controller/main window;
    # if main/controller SP unavailable, no full page cohort.
    need(len(all_windows)<=workers+2,"page-window-roster")
    all_windows.sort()
    conflict=set()
    for i,(l,h,tid) in enumerate(all_windows):
        for l2,h2,tid2 in all_windows[i+1:]:
            if l2>=h: break
            if l<h2: conflict.update((tid,tid2))
    if len(all_windows)!=workers+2:return {}
    return {tid:value for tid,value in result.items() if tid not in conflict}

def page_flags(word):
    flags=word&FLAGS  # The low PFN/swap-offset bits are discarded immediately.
    need(not(flags&(1<<63) and flags&(1<<62)),"page-present-swapped-conflict")
    return flags

def flag_pass(root,anchors,deadline):
    need(os.sysconf("SC_PAGE_SIZE")==PAGE,"page-size")
    result={}
    fd=os.open(root/"pagemap",os.O_RDONLY|os.O_CLOEXEC|os.O_NOFOLLOW)
    try:
        for tid,(anchor,_) in anchors.items():
            within(deadline)
            position=(anchor//PAGE-16)*8
            need(0<=position<1<<63,"page-seek-bound")
            raw=os.pread(fd,17*8,position)
            need(len(raw)==17*8,"page-short-read")
            # No PFN value, low bits or raw record is logged or retained.
            result[tid]=tuple(page_flags(v[0]) for v in struct.iter_unpack("<Q",raw))
            del raw
        within(deadline)
    finally:os.close(fd)
    return result

def status_name(flag):
    return "present" if flag&(1<<63) else "swapped" if flag&(1<<62) else "absent"

def page_summary(before,after,workers):
    # Individual identity and exact address comparison happened privately.
    tids=set(before)&set(after)
    if not tids:return {"status":"unavailable","coverage":0,"expected_workers":workers,"offsets":[]}
    rows=[]
    for i,offset in enumerate(OFFSETS):
        b=[before[t][i] for t in tids]; a=[after[t][i] for t in tids]
        states=("absent","present","swapped")
        rows.append({"relative_page_offset":offset,
            "transitions":{x+"-to-"+y:sum(status_name(old)==x and status_name(now)==y for old,now in zip(b,a,strict=True))
                           for x in states for y in states},
            "before_file_or_shared_anon_hint":sum(status_name(v)=="present" and bool(v&(1<<61)) for v in b),
            "after_file_or_shared_anon_hint":sum(status_name(v)=="present" and bool(v&(1<<61)) for v in a),
            "before_exclusive_hint":sum(status_name(v)=="present" and bool(v&(1<<56)) for v in b),
            "after_exclusive_hint":sum(status_name(v)=="present" and bool(v&(1<<56)) for v in a)})
    return {"status":"full" if len(tids)==workers else "partial-descriptive-only","coverage":len(tids),"expected_workers":workers,
            "offsets":rows,"not_unique_physical_rss":True,"no_low_bits_retained":True}

def task_activity(before,after,workers,controller,main_tid):
    need(task_ids(before)==task_ids(after),"workload-cohort-changed")
    ids=set(before)-{controller,main_tid}
    need(len(ids)==workers and all(after[t]["ticks"]>=before[t]["ticks"] and after[t]["switches"]>=before[t]["switches"] for t in before),
         "task-counter-reset")
    return {"worker_positive_tick_count":sum(after[t]["ticks"]>before[t]["ticks"] for t in ids),
            "worker_total_tick_delta":sum(after[t]["ticks"]-before[t]["ticks"] for t in ids),
            "all_thread_context_switch_delta":sum(after[t]["switches"]-before[t]["switches"] for t in before),
            "workers":workers,"coarse_tick_coverage_not_execution_proof":True}
