#!/usr/bin/env python3
"""Decoder-only hosted preflight. No HTTP, no workload, no benchmark."""
import argparse
import contextlib
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import resource
import selectors
import shutil
import signal
import stat
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
# The owner gate pins this exact sibling before execution under python -I -B.
sys.path.insert(0,str(HERE))
import decoder_tool
ROOT = HERE.parents[1]
PARENT = "2191961da654834b7029d6d13a9cc2101ec66d7e"
PARENT_TREE = "1ddb20c538df4e1ec493cf93c4da663400e146cf"
REF = "refs/heads/bench/189-generator-late-cluster-diagnostic-prepared-v2"
GO_VERSION = "go1.26.12"
SOURCE = HERE / "decoder_preflight_main.go"
TRACE_CAP = 128 << 20
PARSED_CAP = 1 << 30
LINE_CAP = 16 << 10
EVENT_CAP = 8_000_000
STDERR_CAP = 1 << 20
DECODE_TIMEOUT = 120
DECODE_LIMIT_NS = DECODE_TIMEOUT * 1_000_000_000
BUILD_OUTPUT_CAP = 16 << 20
RECEIPT_CAP = 1 << 20
HEAD = re.compile(r"M=(-?[0-9]+) P=(-?[0-9]+) G=(-?[0-9]+) ([A-Za-z]+) Time=([0-9]+)(?: (.*))?")
SYNC = re.compile(r"N=([0-9]+)(?: Trace=[0-9]+ Mono=-?[0-9]+ Wall=[^ ]+)?")
MARK = re.compile(r'Task=0 Category="fang-decoder-preflight" Message="(begin|worker|end)"')
KINDS = {"Sync","Metric","Label","StackSample","RangeBegin","RangeActive","RangeEnd",
         "TaskBegin","TaskEnd","RegionBegin","RegionEnd","Log","StateTransition","Experimental"}
IMPORTS = {"context","errors","io","os","path/filepath","runtime/trace","sync"}
EMPTY_SHA = hashlib.sha256(b"").hexdigest()
SCHEMA = "fang-189-decoder-preflight-v6"
# Fixed categories only; no raw exception message or decoded trace text.
REASONS = {
    "identity":{"source-or-tool-identity","network-or-build-association"},
    "generator":{"generator-spawn-or-output","generator-timeout","generator-exit","generator-stderr","generator-trace"},
    "decoder":{"spawn","timeout","output-cap","line-cap","read-error","utf8","trailing-line","empty-output",
               "exit","stderr","stderr-unavailable","incomplete","guard-abort"},
    "model":{"header","kind","time","event-cap","sync","marker","incomplete-marker-roster"},
    "cleanup":{"private-artifact","owned-child","network-cleanup"},
    "prepare":{"tool-version","standard-graph","build","build-info","identity",
               "decoder-tool-identity","decoder-tool-version","decoder-tool-list","decoder-tool-graph",
               "decoder-tool-build","decoder-tool-info","decoder-tool-unavailable"},
}
class Refused(Exception):
    def __init__(self, stage, reason):
        if stage not in REASONS or reason not in REASONS[stage]:
            raise RuntimeError("invalid fixed refusal category")
        self.stage, self.reason = stage, reason
        super().__init__("fixed decoder preflight refused")

def need(ok, stage="identity", reason="source-or-tool-identity"):
    if not ok:
        raise Refused(stage, reason)

def unique(pairs):
    out = {}
    for key, value in pairs:
        need(key not in out)
        out[key] = value
    return out

def read_json(path, cap=RECEIPT_CAP):
    return json.loads(read_regular(path, cap), object_pairs_hook=unique)

def read_regular(path, cap, allow_empty=False):
    st = path.lstat()
    need(stat.S_ISREG(st.st_mode) and not path.is_symlink() and (0 if allow_empty else 1) <= st.st_size <= cap)
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC)
    with os.fdopen(fd,"rb") as stream:
        before=os.fstat(stream.fileno())
        def stamp(x):return (x.st_dev,x.st_ino,x.st_mode,x.st_size,x.st_mtime_ns,x.st_ctime_ns)
        need(stamp(before)==stamp(st))
        raw=stream.read(cap+1)
        need(stamp(os.fstat(stream.fileno()))==stamp(before))
    need(len(raw)==st.st_size and stamp(path.lstat())==stamp(st))
    return raw

def digest(raw):
    return hashlib.sha256(raw).hexdigest()

def receipt(path, cap, allow_empty=False):
    raw = read_regular(path, cap, allow_empty)
    return {"bytes":len(raw),"sha256":digest(raw)}

def write(path, obj, cap=RECEIPT_CAP):
    raw = (json.dumps(obj,sort_keys=True,indent=2,allow_nan=False)+"\n").encode()
    need(0 < len(raw) <= cap)
    with path.open("xb") as stream:
        stream.write(raw)

def git(*args):
    return subprocess.check_output(["git","--no-replace-objects","-C",str(ROOT),*args],timeout=30,text=True).strip()

def identity():
    head = os.environ["GITHUB_SHA"]
    need(re.fullmatch(r"[a-f0-9]{40}",head) is not None
         and git("rev-parse","HEAD")==head
         and git("rev-list","--parents","-n1","HEAD").split()==[head,PARENT]
         and git("rev-parse",PARENT+"^{tree}")==PARENT_TREE
         and os.environ["GITHUB_REPOSITORY"]=="hvckfy/Rattle-Fang"
         and os.environ["GITHUB_REPOSITORY_ID"]=="1503609059"
         and os.environ["GITHUB_ACTOR"]=="hvckfy"
         and os.environ["GITHUB_ACTOR_ID"]=="174900658"
         and os.environ["GITHUB_REF"]==REF
         and os.environ["GITHUB_RUN_ATTEMPT"]=="1"
         and os.environ["RUNNER_ENVIRONMENT"]=="github-hosted"
         and re.fullmatch(r"[1-9][0-9]*",os.environ["GITHUB_RUN_ID"]) is not None
         and not git("status","--porcelain","--untracked-files=all","--ignored=matching"))
    return {"head":head,"tree":git("rev-parse","HEAD^{tree}"),"parent":PARENT,
            "ref":REF,"run_id":os.environ["GITHUB_RUN_ID"],"attempt":"1"}

def executable(path):
    st = path.lstat()
    need(stat.S_ISREG(st.st_mode) and not path.is_symlink() and st.st_mode & 0o111 != 0
         and st.st_mode & 0o7000 == 0 and 0 < st.st_size <= TRACE_CAP)
    try:
        cap = os.getxattr(path,"security.capability",follow_symlinks=False)
    except OSError as e:
        need(e.errno in (errno.ENODATA,errno.ENOTSUP,errno.EOPNOTSUPP))
    else:
        need(not cap)
    return receipt(path,TRACE_CAP)

def go_path():
    value = shutil.which("go")
    need(isinstance(value,str) and Path(value).is_absolute())
    path = Path(value).resolve(strict=True)
    return path, executable(path)

def decoder_env(go):
    # Identical whitelist to the original decoder, not a remedial environment.
    home = os.environ["HOME"]
    need(Path(home).is_absolute() and Path(home).is_dir())
    return {"PATH":"/usr/bin:/bin:"+str(go.parent),"HOME":home,
            "GOTOOLCHAIN":"local","LANG":"C.UTF-8","LC_ALL":"C.UTF-8"}

def file_limit(cap):
    _, hard = resource.getrlimit(resource.RLIMIT_FSIZE)
    need(hard == resource.RLIM_INFINITY or hard >= cap, "decoder", "guard-abort")
    resource.setrlimit(resource.RLIMIT_FSIZE,(cap,cap))

def stop_owned(proc):
    # Session created for this invocation; never kill arbitrary PID/namespace members.
    if proc.poll() is not None:
        return False
    need(os.getpgid(proc.pid)==proc.pid,"cleanup","owned-child")
    os.killpg(proc.pid,signal.SIGKILL)
    proc.wait(timeout=5)
    return True

def capture_files(cmd, env, cwd, folder, name, cap, timeout, limit=TRACE_CAP):
    """Fixed private bounded files; return no raw output to console."""
    out, err = folder/(name+".out"), folder/(name+".err")
    with out.open("xb") as stdout, err.open("xb") as stderr:
        proc = subprocess.Popen(cmd,stdout=stdout,stderr=stderr,cwd=cwd,env=env,
                                stdin=subprocess.DEVNULL,start_new_session=True,
                                preexec_fn=lambda:file_limit(limit))
        try:
            code = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            stop_owned(proc)
            raise Refused("generator","generator-timeout")
        finally:
            if proc.poll() is None:
                stop_owned(proc)
    return code,read_regular(out,cap,True),read_regular(err,STDERR_CAP,True)

def graph_records(raw):
    dec=json.JSONDecoder(object_pairs_hook=unique)
    text=raw.decode("utf-8","strict")
    pos=0;rows={}
    while pos<len(text):
        while pos<len(text) and text[pos].isspace():pos+=1
        if pos==len(text):break
        row,pos=dec.raw_decode(text,pos)
        name=row.get("ImportPath")
        need(isinstance(name,str) and re.fullmatch(r"[A-Za-z0-9_./-]{1,256}",name) is not None
             and "//" not in name and not name.startswith("/") and not any(x in (".","..") for x in name.split("/"))
             and name not in rows and len(rows)<512
             and not row.get("Error") and not row.get("DepsErrors") and not row.get("Incomplete")
             and not row.get("CgoFiles") and not row.get("Module"),"prepare","standard-graph")
        imports=row.get("Imports",[])
        need(type(imports) is list and all(isinstance(x,str) for x in imports) and len(imports)==len(set(imports)),
             "prepare","standard-graph")
        if name=="command-line-arguments":
            need(row.get("Name")=="main" and not row.get("Standard") and set(imports)==IMPORTS,
                 "prepare","standard-graph")
        else:
            need(row.get("Standard") is True,"prepare","standard-graph")
        rows[name]={"package":name,"standard":name!="command-line-arguments","imports":sorted(imports)}
    need("command-line-arguments" in rows and len(rows)>len(IMPORTS)
         and all(set(x["imports"])<=set(rows) for x in rows.values()),"prepare","standard-graph")
    visited=set();active=set()
    def visit(name):
        need(name not in active,"prepare","standard-graph")
        if name in visited:return
        active.add(name)
        for dependency in rows[name]["imports"]:visit(dependency)
        active.remove(name);visited.add(name)
    visit("command-line-arguments")
    need(visited==set(rows),"prepare","standard-graph")
    return [rows[x] for x in sorted(rows)]

BUILD_INFO={"GOOS":"linux","GOARCH":"amd64","GOAMD64":"v1","CGO_ENABLED":"0","-trimpath":"true"}

def build_info(raw,binary,root="command-line-arguments"):
    need(root in ("command-line-arguments","cmd/trace"),"prepare","build-info")
    lines=raw.decode("utf-8","strict").splitlines()
    need(lines and lines[0]==str(binary)+": "+GO_VERSION,"prepare","build-info")
    fields={};paths=0
    for line in lines[1:]:
        if line.startswith("\tbuild\t"):
            key,sep,value=line.split("\t",2)[2].partition("=")
            need(sep and key not in fields,"prepare","build-info")
            fields[key]=value
        elif line.startswith(("\tmod\t","\tdep\t","\t=>\t")):
            raise Refused("prepare","build-info")
        else:
            need(line=="\tpath\t"+root,"prepare","build-info")
            paths+=1
    need(paths==1 and all(fields.get(k)==v for k,v in BUILD_INFO.items()),"prepare","build-info")
    return dict(BUILD_INFO)

def absent(path):
    return not path.exists() and not path.is_symlink()

def graph_snapshot(output):
    raw=read_regular(output/"standard-graph.json",RECEIPT_CAP)
    return json.loads(raw,object_pairs_hook=unique),{"bytes":len(raw),"sha256":digest(raw)}

def validate_build_binding(ident,tool,source,image,graph,graph_id,build,report=None):
    """Replay the retained normalized DAG and bind actual current source/frontend/image."""
    need(type(graph) is dict and set(graph)=={"schema","identity","root","standard_only_dependencies","packages","raw_list"}
         and graph["schema"]==SCHEMA and graph["identity"]==ident
         and graph["root"]=="command-line-arguments" and graph["standard_only_dependencies"] is True)
    raw_id=graph["raw_list"]
    need(type(raw_id) is dict and set(raw_id)=={"bytes","sha256"}
         and type(raw_id["bytes"]) is int and 0<raw_id["bytes"]<=BUILD_OUTPUT_CAP
         and isinstance(raw_id["sha256"],str) and re.fullmatch(r"[a-f0-9]{64}",raw_id["sha256"]) is not None)
    packages=graph["packages"]
    need(type(packages) is list and 0<len(packages)<=512
         and all(type(p) is dict and set(p)=={"package","standard","imports"}
                 and isinstance(p["package"],str) and type(p["standard"]) is bool
                 and type(p["imports"]) is list for p in packages))
    # These are retained normalized rows, not a reconstruction of actual raw go-list bytes.
    normalized_input=[{"ImportPath":p["package"],"Standard":p["standard"],"Imports":p["imports"],
                       "Name":"main" if p["package"]=="command-line-arguments" else ""}
                      for p in packages]
    need(graph_records("\n".join(json.dumps(p) for p in normalized_input).encode())==packages)
    need(type(build) is dict and set(build)=={"schema","identity","status","go_version","tool","source",
                                             "image","build","graph","no_http_or_benchmark"}
         and build["schema"]==SCHEMA and build["identity"]==ident and build["status"]=="prepared"
         and build["go_version"]==GO_VERSION and build["tool"]==tool and build["source"]==source
         and build["image"]==image and build["build"]==BUILD_INFO and build["graph"]==graph_id
         and build["no_http_or_benchmark"] is True)
    if report is not None:
        need(type(report) is dict and report["schema"]==SCHEMA and report["identity"]==ident
             and report["actual_tool"]==build["tool"]==tool and report["image"]==build["image"]==image)


def prepare(output,bins,private):
    ident=identity()
    private.mkdir(mode=0o700)
    prepared=False
    try:
        go,tool=go_path()
        env=decoder_env(go)|{"GOOS":"linux","GOARCH":"amd64","GOAMD64":"v1","CGO_ENABLED":"0",
                             "GO111MODULE":"off","GOENV":"off","GOFLAGS":"","GOPROXY":"off","GOSUMDB":"off",
                             "GOCACHE":str(private/"cache")}
        (private/"cache").mkdir(mode=0o700)
        source=receipt(SOURCE,1<<20)
        copy=private/"decoder_preflight_main.go"
        copy.write_bytes(read_regular(SOURCE,1<<20))
        need(receipt(copy,1<<20)==source)
        code,raw,err=capture_files([str(go),"env","GOVERSION"],env,private,private,"version",1024,10)
        need(code==0 and raw==b"go1.26.12\n" and not err,"prepare","tool-version")
        code,raw,err=capture_files([str(go),"list","-deps","-json",copy.name],env,private,private,"list",BUILD_OUTPUT_CAP,120)
        need(code==0 and not err,"prepare","standard-graph")
        graph=graph_records(raw)
        write(output/"standard-graph.json",{"schema":SCHEMA,"identity":ident,"root":"command-line-arguments",
              "standard_only_dependencies":True,"packages":graph,"raw_list": {"bytes":len(raw),"sha256":digest(raw)}})
        binary=bins/"trace-smoke"
        need(not binary.exists())
        code,raw,err=capture_files([str(go),"build","-trimpath","-o",str(binary),copy.name],
                                    env,private,private,"build",BUILD_OUTPUT_CAP,240)
        need(code==0 and not raw and not err,"prepare","build")
        os.chmod(binary,0o700)
        binary_id=executable(binary)
        code,raw,err=capture_files([str(go),"version","-m",str(binary)],env,private,private,"info",BUILD_OUTPUT_CAP,10)
        need(code==0 and not err,"prepare","build-info")
        info=build_info(raw,binary)
        need(executable(go)==tool and receipt(SOURCE,1<<20)==receipt(copy,1<<20)==source
             and executable(binary)==binary_id and identity()==ident)
        write(output/"build.json",{"schema":SCHEMA,"identity":ident,"status":"prepared",
              "go_version":GO_VERSION,"tool":tool,"source":source,"image":binary_id,
              "build":info,"graph":receipt(output/"standard-graph.json",RECEIPT_CAP),
              "no_http_or_benchmark":True})
        decoder_tool.materialize(sys.modules[__name__],output,bins,private,ident,go,tool)
        need(executable(go)==tool and executable(binary)==binary_id and identity()==ident)
        prepared=True
    finally:
        shutil.rmtree(private)
        need(absent(private),"cleanup","private-artifact")
        if not prepared:
            # Remove only our two fixed binary targets, not a foreign directory or file roster.
            for name in ("trace-smoke","trace-decoder"):
                path=bins/name
                if not absent(path):
                    need(stat.S_ISREG(path.lstat().st_mode) or path.is_symlink(),"cleanup","private-artifact")
                    path.unlink()
            need(not any(bins.iterdir()),"cleanup","private-artifact")
            bins.rmdir()
            need(absent(bins),"cleanup","private-artifact")

class SmokeModel:
    """Bounded synthetic marker witness; deliberately not the workload model."""
    def __init__(self):
        self.events=0; self.sync=0; self.last=-1; self.kind=None
        self.markers=[]; self.gids=[]; self.reason=None
    def refuse(self,reason):
        if self.reason is None:self.reason=reason
    def line(self,text):
        if self.reason is not None:return
        if not text or text.startswith(("\t","Stack=","TransitionStack=")):return
        m=HEAD.fullmatch(text)
        if not m:self.refuse("header");return
        _,_,gid,kind,t,detail=m.groups()
        try:t=int(t);gid=int(gid)
        except (ValueError,TypeError):self.refuse("header");return
        detail=detail or ""
        self.events+=1
        if self.events>EVENT_CAP:self.refuse("event-cap");return
        if kind not in KINDS:self.refuse("kind");return
        if t<=self.last:self.refuse("time");return
        self.last=t;self.kind=kind
        if kind=="Sync":
            z=SYNC.fullmatch(detail)
            if not z:self.refuse("sync");return
            try:number=int(z[1])
            except (ValueError,TypeError):self.refuse("sync");return
            if number!=self.sync+1:self.refuse("sync");return
            self.sync+=1
        elif self.sync==0:self.refuse("sync")
        elif kind=="Log" and "fang-decoder-preflight" in detail:
            z=MARK.fullmatch(detail)
            expected=("begin","worker","end")
            if not z or gid<=0 or len(self.markers)==3 or z[1]!=expected[len(self.markers)]:
                self.refuse("marker");return
            self.markers.append(z[1]);self.gids.append(gid)
    def finish(self):
        if self.reason is None and (self.events<=0 or self.sync<2 or self.kind!="Sync"
                or self.markers!=["begin","worker","end"] or self.gids[0]!=self.gids[2]
                or self.gids[0]==self.gids[1]):
            self.refuse("incomplete-marker-roster")
        return {"events":self.events,"syncs":self.sync,"markers":len(self.markers),"reason":self.reason}

def classify(r):
    # Operational failure precedence; model cannot override natural exit or stderr refusal.
    if r["guard_reason"] is not None:return ("decoder",r["guard_reason"])
    if not r["eof"] or r["natural_exit"] is None:return ("decoder","incomplete")
    if r["natural_exit"]!=0:return ("decoder","exit")
    if r["stdout"]["bytes"]>PARSED_CAP:return ("decoder","output-cap")
    if r["stderr"] is None:return ("decoder","stderr-unavailable")
    if r["stderr"]["bytes"]!=0:return ("decoder","stderr")
    if r["stdout"]["bytes"]==0:return ("decoder","empty-output")
    if r["model"]["reason"] is not None:return ("model",r["model"]["reason"])
    if not 0<r["model"]["events"]<=EVENT_CAP or r["model"]["syncs"]<2 or r["model"]["markers"]!=3:
        return ("model","incomplete-marker-roster")
    return ("complete","decoder-smoke-admitted")

def await_natural_exit(proc,started,deadline,clock=time.monotonic_ns):
    """Observe natural status only before any guard signal; never grant a grace interval."""
    remaining=deadline-clock()
    if remaining<=0:
        natural=proc.poll()
        return natural,clock()-started,"timeout"
    try:
        natural=proc.wait(timeout=remaining/1_000_000_000)
    except subprocess.TimeoutExpired:
        return None,clock()-started,"timeout"
    observed=clock()-started
    return natural,observed,"timeout" if observed>=deadline-started else None

def decode(go,binary,raw,folder):
    err=folder/"decoder.err"; total=0; hasher=hashlib.sha256(); pending=b""
    natural=None; eof=False; guard=None; killed=False; model=SmokeModel(); proc=None
    started=time.monotonic_ns();deadline=started+DECODE_LIMIT_NS;observed_ns=None
    try:
        with err.open("xb") as stderr:
            try:
                proc=subprocess.Popen([str(binary),"-d=parsed",str(raw)],
                      stdout=subprocess.PIPE,stderr=stderr,env=decoder_env(go),
                      stdin=subprocess.DEVNULL,start_new_session=True,
                      preexec_fn=lambda:file_limit(STDERR_CAP))
            except (OSError,ValueError,subprocess.SubprocessError):
                guard="spawn"
            if proc is not None:
                with selectors.DefaultSelector() as sel:
                    sel.register(proc.stdout,selectors.EVENT_READ)
                    fd=proc.stdout.fileno();os.set_blocking(fd,False)
                    try:
                        while guard is None:
                            left=deadline-time.monotonic_ns()
                            if left<=0 or not sel.select(left/1_000_000_000):
                                guard="timeout";break
                            try:chunk=os.read(fd,65536)
                            except BlockingIOError:continue
                            except OSError:guard="read-error";break
                            if not chunk:
                                eof=True
                                if time.monotonic_ns()>=deadline:
                                    natural,observed_ns,guard=await_natural_exit(proc,started,deadline)
                                break
                            total+=len(chunk);hasher.update(chunk)
                            if total>PARSED_CAP:guard="output-cap";break
                            pending+=chunk
                            while b"\n" in pending:
                                line,pending=pending.split(b"\n",1)
                                if len(line)>LINE_CAP:
                                    guard="line-cap";break
                                try:text=line.decode("utf-8","strict")
                                except UnicodeError:guard="utf8";break
                                model.line(text)
                            if len(pending)>LINE_CAP:guard="line-cap"
                        if guard is None and pending:guard="trailing-line"
                        if guard is None:
                            natural,observed_ns,guard=await_natural_exit(proc,started,deadline)
                    finally:
                        if observed_ns is None:observed_ns=time.monotonic_ns()-started
                        proc.stdout.close()
                        if proc.poll() is None:
                            killed=stop_owned(proc) or killed
    finally:
        if observed_ns is None:observed_ns=time.monotonic_ns()-started
        if proc is not None and proc.poll() is None:
            killed=stop_owned(proc) or killed
    try:stderr_id=receipt(err,STDERR_CAP,True)
    except (OSError,Refused):stderr_id=None
    result={"eof":eof,"natural_exit":natural,"guard_reason":guard,"guard_terminated_child":killed,
            "observed_ns":observed_ns,"stdout":{"bytes":total,"sha256":hasher.hexdigest()},"stderr":stderr_id,"model":model.finish()}
    stage,reason=classify(result)
    return {"status":"admitted" if stage=="complete" else "refused","stage":stage,"reason":reason,
            "decoder":result}

def validate_decoder(row):
    need(type(row) is dict and set(row)=={"status","stage","reason","decoder"})
    d=row["decoder"]
    need(type(d) is dict and set(d)=={"eof","natural_exit","guard_reason","guard_terminated_child","observed_ns","stdout","stderr","model"}
         and type(d["eof"]) is type(d["guard_terminated_child"]) is bool
         and type(d["observed_ns"]) is int and 0<=d["observed_ns"]<2**63
         and (d["natural_exit"] is None or type(d["natural_exit"]) is int and -255<=d["natural_exit"]<=255)
         and (d["guard_reason"] is None or d["guard_reason"] in {"spawn","timeout","output-cap","line-cap","read-error","utf8","trailing-line","guard-abort"}))
    for k,cap in (("stdout",PARSED_CAP+65536),("stderr",STDERR_CAP)):
        q=d[k]
        if q is None:
            need(k=="stderr");continue
        need(set(q)=={"bytes","sha256"} and type(q["bytes"]) is int and 0<=q["bytes"]<=cap
             and re.fullmatch(r"[0-9a-f]{64}",q["sha256"]) is not None
             and (q["bytes"]!=0 or q["sha256"]==EMPTY_SHA))
    m=d["model"]
    need(set(m)=={"events","syncs","markers","reason"}
         and all(type(m[k]) is int and 0<=m[k] for k in ("events","syncs","markers"))
         and m["events"]<=EVENT_CAP+1 and m["syncs"]+m["markers"]<=m["events"] and m["markers"]<=3
         and (m["reason"] is None or m["reason"] in REASONS["model"])
         and (d["guard_reason"] is not None or not d["guard_terminated_child"] and d["observed_ns"]<DECODE_LIMIT_NS)
         and (d["natural_exit"] is None or d["eof"] and not d["guard_terminated_child"]
              and (d["guard_reason"] is None or d["guard_reason"]=="timeout" and d["observed_ns"]>=DECODE_LIMIT_NS)))
    stage,reason=classify(d)
    need(row["stage"]==stage and row["reason"]==reason
         and row["status"]==("admitted" if stage=="complete" else "refused"))
    return row

def run_smoke(output,bins,private):
    ident=identity()
    build=read_json(output/"build.json")
    go,tool=go_path();binary=bins/"trace-smoke"
    graph,graph_id=graph_snapshot(output)
    validate_build_binding(ident,tool,receipt(SOURCE,1<<20),executable(binary),graph,graph_id,build)
    need(absent(private.parent/"build-private"),"cleanup","private-artifact")
    tool_record,decoder_image=decoder_tool.verified(sys.modules[__name__],output,bins,ident,go,tool)
    decoder=bins/"trace-decoder"
    # Reuse exact already-reviewed unprivileged network witness, not workload code.
    sys.path.insert(0,str(HERE))
    import host_guard as host
    init_cgroup=os.environ["FANG_RESEARCH_INIT_CGROUP_NS"]
    need(os.readlink("/proc/self/ns/cgroup")==init_cgroup,"identity","network-or-build-association")
    before=host.network_observation(output,init_cgroup)
    private.mkdir(mode=0o700)
    result={"status":"refused","stage":"identity","reason":"network-or-build-association"}
    trace_id=None;generator=None;actual_version=None
    try:
        env=decoder_env(go)
        code,raw,err=capture_files([str(go),"env","GOVERSION"],env,ROOT,private,"inside-version",1024,10)
        if code!=0 or raw!=b"go1.26.12\n" or err:
            raise Refused("identity","source-or-tool-identity")
        actual_version=GO_VERSION
        code,raw,err=capture_files([str(binary)],env|{"FANG_DECODER_TRACE_DIR":str(private)},ROOT,private,"generator",1<<20,15)
        generator={"exit":code,"stdout":{"bytes":len(raw),"sha256":digest(raw)},
                   "stderr":{"bytes":len(err),"sha256":digest(err)}}
        need(code==0,"generator","generator-exit")
        need(not raw and not err,"generator","generator-stderr")
        trace=private/"trace.bin"
        try:trace_id=receipt(trace,TRACE_CAP)
        except (OSError,Refused):raise Refused("generator","generator-trace")
        need(executable(decoder)==decoder_image,"identity","source-or-tool-identity")
        result=validate_decoder(decode(go,decoder,trace,private))
        need(receipt(trace,TRACE_CAP)==trace_id,"identity","source-or-tool-identity")
    except Refused as e:
        result={"status":"refused","stage":e.stage,"reason":e.reason}
    except (OSError,ValueError,TypeError,KeyError,IndexError,RuntimeError,subprocess.SubprocessError):
        result={"status":"refused","stage":"generator","reason":"generator-spawn-or-output"}
    finally:
        shutil.rmtree(private)
        need(absent(private),"cleanup","private-artifact")
    after=host.network_observation(output,init_cgroup)
    need(before==after and executable(go)==tool and executable(binary)==build["image"]
         and executable(decoder)==decoder_image and tool_record==receipt(output/"decoder-tool.json",RECEIPT_CAP)
         and receipt(SOURCE,1<<20)==build["source"] and identity()==ident,
         "identity","network-or-build-association")
    write(output/"preflight.json",{"schema":SCHEMA,"identity":ident,"go_version":actual_version,
          "actual_tool":tool,"image":build["image"],"build":receipt(output/"build.json",RECEIPT_CAP),
          "decoder_tool":tool_record,"actual_decoder_image":decoder_image,
          "decoder_invocation":decoder_tool.INVOCATION,
          "preparation":receipt(output/"network-preparation.json",RECEIPT_CAP),
          "network_before":before,"network_after":after,"generator":generator,
          "private_trace":trace_id,"outcome":result,"private_raw_removed":True,
          "no_http_or_benchmark":True,"no_workload_trace_model_claim":True})

def verify_cleanup(output,bins,private):
    ident=identity()
    build=read_json(output/"build.json");report=read_json(output/"preflight.json")
    go,tool=go_path()
    graph,graph_id=graph_snapshot(output)
    validate_build_binding(ident,tool,receipt(SOURCE,1<<20),executable(bins/"trace-smoke"),graph,graph_id,build,report)
    need(absent(private.parent/"build-private"),"cleanup","private-artifact")
    tool_record,decoder_image=decoder_tool.verified(sys.modules[__name__],output,bins,ident,go,tool)
    need(report["decoder_tool"]==tool_record and report["actual_decoder_image"]==decoder_image
         and report["decoder_invocation"]==decoder_tool.INVOCATION)
    prep=read_json(output/"network-preparation.json");clean=read_json(output/"network-cleanup.json")
    supervisor=read_json(output/"supervisor-status.json")
    need(set(supervisor)=={"exit","bytes","sha256","raw_not_uploaded"} and supervisor["exit"]==0
         and type(supervisor["bytes"]) is int and 0<=supervisor["bytes"]<=STDERR_CAP
         and re.fullmatch(r"[a-f0-9]{64}",supervisor["sha256"]) is not None
         and supervisor["raw_not_uploaded"] is True)
    need(build["identity"]==report["identity"]==ident
         and build["graph"]==receipt(output/"standard-graph.json",RECEIPT_CAP)
         and report["build"]==receipt(output/"build.json",RECEIPT_CAP)
         and report["preparation"]==receipt(output/"network-preparation.json",RECEIPT_CAP)
         and report["private_raw_removed"] is True and absent(private)
         and report["no_http_or_benchmark"] is True and report["no_workload_trace_model_claim"] is True
         and report["network_before"]==report["network_after"]
         and report["network_before"]["process"]["network_namespace"]==prep["network_namespace"]
         and os.readlink("/proc/self/ns/net")==prep["init_network_namespace"]
         and clean=={"schema":SCHEMA,"head":ident["head"],"run_id":ident["run_id"],"attempt":"1",
                     "namespace":prep["network_namespace"],"identity_checked":True,"pids_empty":True,
                     "removed":True,"run_exit":0}
         and not Path("/run/netns/fang-radix-http-v1").exists()
         and not Path("/run/netns/fang-radix-http-v1").is_symlink()
         and executable(bins/"trace-smoke")==build["image"],"cleanup","network-cleanup")
    out=report["outcome"]
    if "decoder" in out:
        validate_decoder(out)
    else:
        need(set(out)=={"status","stage","reason"} and out["status"]=="refused"
             and out["stage"] in REASONS and out["reason"] in REASONS[out["stage"]])
    if out["status"]=="admitted":
        need(report["go_version"]==GO_VERSION and report["generator"]["exit"]==0
             and report["generator"]["stdout"]==report["generator"]["stderr"]=={"bytes":0,"sha256":EMPTY_SHA}
             and type(report["private_trace"]["bytes"]) is int and 0<report["private_trace"]["bytes"]<=TRACE_CAP
             and re.fullmatch(r"[0-9a-f]{64}",report["private_trace"]["sha256"]) is not None)
    need({p.name for p in bins.iterdir()}=={"trace-smoke","trace-decoder"}
         and {p.name for p in output.iterdir()}=={"standard-graph.json","build.json","network-preparation.json",
                                                 "preflight.json","network-cleanup.json","supervisor-status.json",
                                                 "decoder-tool.json","decoder-tool-graph.json"},
         "cleanup","private-artifact")
    (bins/"trace-smoke").unlink();(bins/"trace-decoder").unlink();bins.rmdir()
    need(absent(bins),"cleanup","private-artifact")
    write(output/"verified.json",{"schema":SCHEMA,"identity":ident,"outcome":{k:out[k] for k in ("status","stage","reason")},
          "build":receipt(output/"build.json",RECEIPT_CAP),"report":receipt(output/"preflight.json",RECEIPT_CAP),
          "decoder_tool":tool_record,"actual_decoder_image":decoder_image,
          "decoder_invocation":decoder_tool.INVOCATION,"cleanup":receipt(output/"network-cleanup.json",RECEIPT_CAP),
          "supervisor":receipt(output/"supervisor-status.json",RECEIPT_CAP),"private_removed":True,
          "no_workload_or_comparison_clearance":True})

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("phase",choices=("prepare","run","verify"))
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--bins",type=Path,required=True)
    parser.add_argument("--private",type=Path,required=True)
    args=parser.parse_args()
    # Caller pins all four directories beneath one fresh hosted runner temp.
    need(args.output.is_absolute() and args.bins.is_absolute() and args.private.is_absolute()
         and args.output.parent==args.bins.parent==args.private.parent
         and args.output.name=="trace-preflight-out" and args.bins.name=="trace-preflight-bin"
         and args.private.name==("build-private" if args.phase=="prepare" else "smoke-private")
         and args.output.is_dir() and not args.output.is_symlink()
         and args.bins.is_dir() and not args.bins.is_symlink()
         and not args.private.exists() and not args.private.is_symlink())
    if args.phase=="prepare":prepare(args.output,args.bins,args.private)
    elif args.phase=="run":run_smoke(args.output,args.bins,args.private)
    else:verify_cleanup(args.output,args.bins,args.private)

if __name__=="__main__":
    try:main()
    except Refused as exc:
        # Only fixed labels; no traceback or raw paths/command/decoder output.
        print("decoder preflight refused: "+exc.stage+"/"+exc.reason,file=sys.stderr)
        sys.exit(1)
    except (OSError,ValueError,TypeError,KeyError,IndexError,RuntimeError,subprocess.SubprocessError):
        print("decoder preflight refused: fixed-unavailable",file=sys.stderr)
        sys.exit(1)
