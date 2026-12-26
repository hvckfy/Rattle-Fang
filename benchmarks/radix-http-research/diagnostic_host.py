"""Read-only coarse host counters outside original measurement endpoints."""
import os
from pathlib import Path
import re
import sys
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import host_guard as host

FIELDS=("usage_usec","user_usec","system_usec","nr_periods","nr_throttled","throttled_usec")

def need(ok):
    if not ok:raise ValueError("fixed diagnostic host counters refused")

def measured(v):
    need(type(v) is int and 0<=v<1<<63)
    return {"status":"measured","value":v}

def missing():
    return {"status":"unavailable","reason":"counter not exposed"}

def cpu_stat(raw):
    matches=[line.split() for line in raw.splitlines()]
    need(all(len(x)==2 and re.fullmatch(r"[a-z0-9_.]+",x[0]) and x[1].isascii() and x[1].isdigit() for x in matches)
         and len({x[0] for x in matches})==len(matches))
    values={k:int(v) for k,v in matches}
    return {k:measured(values[k]) if k in values else missing() for k in FIELDS}

def pressure(raw):
    values={}
    for line in raw.splitlines():
        m=re.fullmatch(r"(some|full) avg10=[0-9]+\.[0-9]+ avg60=[0-9]+\.[0-9]+ avg300=[0-9]+\.[0-9]+ total=([0-9]+)",line)
        need(m is not None and m[1] not in values)
        values[m[1]]=int(m[2])
    return {k:measured(values[k]) if k in values else missing() for k in ("some","full")}

def cpu_ticks(raw,cpus):
    rows={}
    for line in raw.splitlines():
        m=re.fullmatch(r"cpu([0-9]+)\s+([0-9]+(?:\s+[0-9]+){7,9})\s*",line)
        if m is None:continue
        n=int(m[1])
        if n not in cpus:continue
        need(n not in rows)
        values=list(map(int,m[2].split()))
        rows[n]={"steal_ticks":measured(values[7]),"total_first_eight_ticks":measured(sum(values[:8]))}
    need(set(rows)==set(cpus))
    return {str(k):rows[k] for k in sorted(rows)}

def optional(path,parse,roster):
    try:
        raw=host.read_bounded(path,8192).decode("ascii")
    except FileNotFoundError:
        return {k:missing() for k in roster}
    except PermissionError:
        return {k:{"status":"unavailable","reason":"counter permission refused"} for k in roster}
    return parse(raw)

def snapshot(host_data,cpus):
    current=host.host_identity()
    need(current==host_data and len(cpus)==2 and sorted(cpus)==list(cpus))
    root=Path("/sys/fs/cgroup")
    output=[];identities=[]
    for depth,row in enumerate(host_data["quota_chain"]):
        path=root/row["path"].lstrip("/")
        need(path.is_dir() and not path.is_symlink())
        before=path.stat()
        values=optional(path/"cpu.stat",cpu_stat,FIELDS)
        pressures=optional(path/"cpu.pressure",pressure,("some","full"))
        after=path.stat()
        need((before.st_dev,before.st_ino)==(after.st_dev,after.st_ino))
        identities.append((after.st_dev,after.st_ino))
        output.append({"depth":depth,"scope":row["scope"],"cpu_max":row["cpu_max"],
                       "cpu_stat":values,"pressure_total_usec":pressures})
    raw=host.read_bounded(Path("/proc/stat"),1024*1024).decode("ascii")
    ticks=cpu_ticks(raw,cpus);hz=os.sysconf("SC_CLK_TCK")
    need(type(hz) is int and hz>0 and host.host_identity()==host_data)
    return tuple(identities),{"scope":"coarse-host-cgroup-shared-server-client-not-causal",
                              "chain":output,"client_cpu_proc_ticks":ticks,"ticks_per_second":hz}

def counter_delta(a,b):
    if a.get("status")=="unavailable" or b.get("status")=="unavailable":
        need(a==b and set(a)=={"status","reason"})
        return a
    need(set(a)==set(b)=={"status","value"} and a["status"]==b["status"]=="measured"
         and type(a["value"]) is type(b["value"]) is int and 0<=a["value"]<=b["value"]<1<<63)
    return measured(b["value"]-a["value"])

def replay(before,after):
    need(set(before)==set(after)=={"scope","chain","client_cpu_proc_ticks","ticks_per_second"}
         and before["scope"]==after["scope"]=="coarse-host-cgroup-shared-server-client-not-causal"
         and type(before["ticks_per_second"]) is int and before["ticks_per_second"]==after["ticks_per_second"]
         and before["ticks_per_second"]>0 and len(before["chain"])==len(after["chain"])>0)
    out=[]
    for i,(a,b) in enumerate(zip(before["chain"],after["chain"])):
        need(set(a)==set(b)=={"depth","scope","cpu_max","cpu_stat","pressure_total_usec"}
             and a["depth"]==b["depth"]==i and a["scope"]==b["scope"] and a["cpu_max"]==b["cpu_max"]
             and set(a["cpu_stat"])==set(b["cpu_stat"])==set(FIELDS)
             and set(a["pressure_total_usec"])==set(b["pressure_total_usec"])=={"some","full"})
        out.append({"depth":i,"cpu_stat":{k:counter_delta(a["cpu_stat"][k],b["cpu_stat"][k]) for k in FIELDS},
                    "pressure_total_usec":{k:counter_delta(a["pressure_total_usec"][k],b["pressure_total_usec"][k]) for k in ("some","full")}})
    need(set(before["client_cpu_proc_ticks"])==set(after["client_cpu_proc_ticks"]) and len(before["client_cpu_proc_ticks"])==2)
    cpus={}
    for k,a in before["client_cpu_proc_ticks"].items():
        b=after["client_cpu_proc_ticks"][k]
        need(set(a)==set(b)=={"steal_ticks","total_first_eight_ticks"})
        cpus[k]={m:counter_delta(a[m],b[m]) for m in a}
        need(cpus[k]["steal_ticks"]["value"]<=cpus[k]["total_first_eight_ticks"]["value"])
    return {"scope":before["scope"],"chain":out,"client_cpu_proc_ticks":cpus,"ticks_per_second":before["ticks_per_second"],
            "not_client_specific_or_host_causal_proof":True}
