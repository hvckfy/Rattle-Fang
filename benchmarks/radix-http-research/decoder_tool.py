"""Separate bounded standard-only cmd/trace materialization for the tiny hosted preflight."""
import hashlib
import json
import time
from pathlib import Path
import re
import subprocess

GO_COMMIT="2bab7dd73239631ce4e03c3bc847163ac9c931e9"
GO_FRONTEND={"bytes":15675106,"sha256":"1ab3b2ed59d179838467f14adbbbb9d0a852b203653aead268356465c3d4039f"}
ROOT="cmd/trace"
ROOT_PINS={
    "src/cmd/trace/doc.go":"26a96fac2f1e4d6f1a5420412697d624f3568f1d",
    "src/cmd/trace/gen.go":"9cc22df1f68f413c9975037995158e2bf519eb70",
    "src/cmd/trace/goroutinegen.go":"385ac37253bfa9fdf973ea5dcc6d30759bb1dc80",
    "src/cmd/trace/goroutines.go":"7d9d2f3950bb2c1a0aed38e2b0a602bdd145e89d",
    "src/cmd/trace/gstate.go":"46638a1cdbe7f814651a676c1f0108d874c18ef3",
    "src/cmd/trace/jsontrace.go":"bd3957ab84158328eacbf1baf97486f0963d5363",
    "src/cmd/trace/main.go":"7786e02d00b2a7280e435faa9bb62efb00b9f362",
    "src/cmd/trace/pprof.go":"b472ffa759114b6cc8b6f3da511e66a2804705b5",
    "src/cmd/trace/procgen.go":"fc0a00e7ce7f24549263c7b21cf4b3222a55b2b9",
    "src/cmd/trace/regions.go":"4073b6b07d472153a2d191cec1b0cf2a28f173a5",
    "src/cmd/trace/tasks.go":"8cb5a83a08bd11b86103790d33f701cc8734087c",
    "src/cmd/trace/threadgen.go":"7f9e7a72f0f9ea143fe8fe95347dd97aa922c088",
    "src/cmd/trace/viewer.go":"f8abcec2cb7df1796cbbe75ffefcec4a9a19ddf0",
}
POLICY_PINS={
    "src/cmd/distpack/pack.go":"09c3a331195f58ed6f275ca3ed2ca608248dfb4c",
    "src/cmd/dist/build.go":"e4250e12de8975e97c26784aebd5d2af19c094bf",
    "src/cmd/go/internal/tool/tool.go":"92e8a803105f8d1b8f6c9f6fcc530f4f65475aef",
    "src/cmd/go/internal/base/tool.go":"f2fc0ff7435f86e6c50e6a7eed49149a726bc889",
}
FIELDS=("GoFiles","SFiles","HFiles","SysoFiles","EmbedFiles")
FOREIGN=("CgoFiles","CFiles","CXXFiles","MFiles","FFiles","SwigFiles","SwigCXXFiles")
TOOLS=("asm","compile","link")
GRAPH_CAP=4<<20
SOURCE_CAP=32<<20
TOTAL_SOURCE_CAP=256<<20
FILE_CAP=128<<20
BUILD_TIMEOUT=420
BUILD_PARALLELISM=2
SOURCE_COUNT_CAP=8192
PHASES=("version","list","build","info")
PHASE_TIMEOUTS={"version":10,"list":120,"build":BUILD_TIMEOUT,"info":10}
VERSION_CAP=4096
INVOCATION="direct-prepared-cmd-trace"

def require(d,ok,reason="decoder-tool-identity"):
    d.need(ok,"prepare",reason)

def relative(value):
    return isinstance(value,str) and 0<len(value)<=512 and re.fullmatch(r"[A-Za-z0-9._+/-]+",value) is not None and all(
        part not in ("",".","..") for part in value.split("/"))

def extent(d,value,cap,allow_empty=False):
    require(d,type(value) is dict and set(value)=={"bytes","sha256"}
            and type(value["bytes"]) is int and (0 if allow_empty else 1)<=value["bytes"]<=cap
            and isinstance(value["sha256"],str) and re.fullmatch(r"[a-f0-9]{64}",value["sha256"]) is not None
            and (value["bytes"]!=0 or value["sha256"]==d.EMPTY_SHA))

def raw_id(raw):
    return {"bytes":len(raw),"sha256":hashlib.sha256(raw).hexdigest()}

def source_record(d,goroot,rel):
    require(d,relative(rel) and (rel.startswith("src/") or rel.startswith("pkg/include/")))
    path=goroot/rel
    require(d,path.resolve(strict=True)==path)
    raw=d.read_regular(path,SOURCE_CAP,True)
    return {"path":rel,**raw_id(raw),"git_blob":hashlib.sha1(b"blob "+str(len(raw)).encode()+b"\0"+raw).hexdigest()}

def setup_identity(d,go,frontend):
    require(d,frontend==GO_FRONTEND==d.executable(go))
    goroot=go.parent.parent
    require(d,go==goroot/"bin/go" and goroot.is_dir() and goroot.resolve(strict=True)==goroot)
    tooldir=goroot/"pkg/tool/linux_amd64"
    require(d,tooldir.resolve(strict=True)==tooldir and tooldir.is_dir()
            and d.absent(tooldir/"trace"))
    tools={}
    for name in TOOLS:
        path=tooldir/name
        require(d,path.resolve(strict=True)==path)
        tools[name]=d.executable(path)
    return goroot,tooldir,tools

def headers(d,goroot):
    directory=goroot/"pkg/include"
    require(d,directory.resolve(strict=True)==directory and directory.is_dir())
    paths=sorted(p.name for p in directory.iterdir())
    require(d,0<len(paths)<=64 and all(relative(p) and "/" not in p and p.endswith(".h") for p in paths))
    return ["pkg/include/"+p for p in paths]

def validate_packages(d,packages):
    require(d,type(packages) is list and 0<len(packages)<=512,"decoder-tool-graph")
    rows={}
    seen_paths=set()
    for row in packages:
        require(d,type(row) is dict and set(row)=={"package","standard","imports","files"}
                and relative(row["package"]) and row["package"] not in rows and row["standard"] is True
                and type(row["imports"]) is list and all(relative(x) for x in row["imports"])
                and row["imports"]==sorted(set(row["imports"]))
                and type(row["files"]) is dict and set(row["files"])==set(FIELDS),"decoder-tool-graph")
        name=row["package"]
        for field in FIELDS:
            files=row["files"][field]
            require(d,type(files) is list and all(relative(x) and (field=="EmbedFiles" or "/" not in x) for x in files)
                    and files==sorted(set(files)),"decoder-tool-graph")
            for file in files:
                rel="src/"+name+"/"+file
                require(d,relative(rel) and rel not in seen_paths and len(seen_paths)<SOURCE_COUNT_CAP,"decoder-tool-graph")
                seen_paths.add(rel)
        require(d,bool(row["files"]["GoFiles"]),"decoder-tool-graph")
        rows[name]=row
    require(d,list(rows)==sorted(rows) and ROOT in rows and len(rows)>1
            and {"src/"+ROOT+"/"+x for x in rows[ROOT]["files"]["GoFiles"]}==set(ROOT_PINS)
            and all(not rows[ROOT]["files"][k] for k in FIELDS if k!="GoFiles")
            and all(set(row["imports"])<=set(rows) for row in rows.values()),"decoder-tool-graph")
    visited=set();active=set()
    def visit(name):
        require(d,name not in active,"decoder-tool-graph")
        if name in visited:return
        active.add(name)
        for dependency in rows[name]["imports"]:visit(dependency)
        active.remove(name);visited.add(name)
    visit(ROOT)
    require(d,visited==set(rows),"decoder-tool-graph")
    return sorted(seen_paths)

def list_packages(d,raw,goroot):
    dec=json.JSONDecoder(object_pairs_hook=d.unique)
    text=raw.decode("utf-8","strict")
    pos=0;rows={}
    while pos<len(text):
        while pos<len(text) and text[pos].isspace():pos+=1
        if pos==len(text):break
        row,pos=dec.raw_decode(text,pos)
        require(d,type(row) is dict and relative(row.get("ImportPath")),"decoder-tool-graph")
        name=row["ImportPath"]
        directory=goroot/"src"/name
        require(d,name not in rows and len(rows)<512
                and row.get("Standard") is True and row.get("Goroot") is True
                and row.get("Dir")==str(directory) and row.get("Root")==str(goroot)
                and directory.resolve(strict=True)==directory and directory.is_dir()
                and not row.get("Module") and not row.get("Error") and not row.get("DepsErrors")
                and not row.get("Incomplete") and not any(row.get(k) for k in FOREIGN)
                and (name!=ROOT or row.get("Name")=="main"),"decoder-tool-graph")
        imports=row.get("Imports",[])
        require(d,type(imports) is list and all(relative(x) for x in imports) and len(imports)==len(set(imports)),
                "decoder-tool-graph")
        files={}
        for field in FIELDS:
            values=row.get(field,[])
            require(d,type(values) is list and all(relative(x) for x in values) and len(values)==len(set(values)),
                    "decoder-tool-graph")
            files[field]=sorted(values)
        rows[name]={"package":name,"standard":True,"imports":sorted(imports),"files":files}
    result=[rows[x] for x in sorted(rows)]
    validate_packages(d,result)
    return result

def source_snapshot(d,goroot,packages,include):
    paths=validate_packages(d,packages)
    require(d,include==headers(d,goroot),"decoder-tool-graph")
    names=sorted(set(paths)|set(include)|set(POLICY_PINS))
    require(d,0<len(names)<=SOURCE_COUNT_CAP,"decoder-tool-graph")
    rows=[];total=0
    for name in names:
        row=source_record(d,goroot,name)
        total+=row["bytes"]
        require(d,total<=TOTAL_SOURCE_CAP,"decoder-tool-graph")
        if name in ROOT_PINS or name in POLICY_PINS:
            require(d,row["git_blob"]==(ROOT_PINS|POLICY_PINS)[name],"decoder-tool-graph")
        rows.append(row)
    return rows

def stdout_cap(d,phase):
    require(d,phase in PHASES)
    return VERSION_CAP if phase=="version" else d.BUILD_OUTPUT_CAP

def version_bytes(goroot,version,tooldir):
    # Canonical private expectation is compared and hashed, never persisted as raw paths.
    return (str(goroot)+"\n"+version+"\n"+str(tooldir)+"\n").encode()

def capture_preparation(d,name,cmd,env,cwd,private):
    """Absolute per-phase wall observation, including spawn; output stays private."""
    cap=stdout_cap(d,name);seconds=PHASE_TIMEOUTS[name]
    out,err=private/(name+".out"),private/(name+".err")
    started=time.monotonic_ns();deadline=started+seconds*1_000_000_000
    proc=None;natural=None;observed=None;guard=None;killed=False
    try:
        with out.open("xb") as stdout,err.open("xb") as stderr:
            try:
                proc=subprocess.Popen(cmd,stdout=stdout,stderr=stderr,cwd=cwd,env=env,
                     stdin=subprocess.DEVNULL,start_new_session=True,preexec_fn=lambda:d.file_limit(FILE_CAP))
            except (OSError,ValueError,subprocess.SubprocessError):
                guard="spawn"
            if proc is not None:
                try:
                    natural,observed,guard=d.await_natural_exit(proc,started,deadline)
                except (OSError,ValueError,subprocess.SubprocessError):
                    guard="wait-error"
    finally:
        if observed is None:observed=time.monotonic_ns()-started
        if proc is not None and proc.poll() is None:
            killed=d.stop_owned(proc) or killed
    # Fixed receipt fields also cover refused natural/guard/output observations.
    def bounded(path,limit):
        try:return d.read_regular(path,limit,True)
        except (OSError,d.Refused):return None
    stdout=bounded(out,cap);stderr=bounded(err,d.STDERR_CAP)
    record={"natural_exit":natural,"guard_reason":guard,"guard_terminated_child":killed,
            "observed_ns":observed,"timeout_seconds":seconds,
            "stdout":None if stdout is None else raw_id(stdout),
            "stderr":None if stderr is None else raw_id(stderr)}
    return record,stdout

def validate_step(d,name,item,prepared):
    cap=stdout_cap(d,name);seconds=PHASE_TIMEOUTS[name];limit=seconds*1_000_000_000
    require(d,type(prepared) is bool and type(item) is dict
            and set(item)=={"natural_exit","guard_reason","guard_terminated_child","observed_ns","timeout_seconds","stdout","stderr"}
            and type(item["timeout_seconds"]) is int and item["timeout_seconds"]==seconds
            and type(item["observed_ns"]) is int and 0<=item["observed_ns"]<2**63
            and type(item["guard_terminated_child"]) is bool
            and item["guard_reason"] in (None,"spawn","timeout","wait-error")
            and (item["natural_exit"] is None or type(item["natural_exit"]) is int and -255<=item["natural_exit"]<=255)
            and (item["guard_reason"] is not None or not item["guard_terminated_child"] and item["observed_ns"]<limit
                 and item["natural_exit"] is not None)
            and (item["natural_exit"] is None or not item["guard_terminated_child"]
                 and (item["guard_reason"] is None or item["guard_reason"]=="timeout" and item["observed_ns"]>=limit))
            and (item["guard_reason"]!="spawn" or not item["guard_terminated_child"] and item["natural_exit"] is None),
            "decoder-tool-"+name)
    for field,bound in (("stdout",cap),("stderr",d.STDERR_CAP)):
        if item[field] is not None:extent(d,item[field],bound,True)
    if prepared:
        require(d,item["guard_reason"] is None and not item["guard_terminated_child"]
                and item["natural_exit"]==0 and item["observed_ns"]<limit
                and item["stderr"]==raw_id(b"") and item["stdout"] is not None
                and (item["stdout"]==raw_id(b"") if name=="build" else item["stdout"]["bytes"]>0),
                "decoder-tool-"+name)

def step(d,records,name,cmd,env,cwd,private):
    require(d,name in PHASES and name not in records)
    record,raw=capture_preparation(d,name,cmd,env,cwd,private)
    records[name]=record
    validate_step(d,name,record,True)
    require(d,raw is not None and raw_id(raw)==record["stdout"],"decoder-tool-"+name)
    return raw

def validate_receipt(d,ident,frontend,compiler_tools,image,graph,graph_id,source_rows,tool,version_id):
    require(d,type(graph) is dict and set(graph)=={"schema","identity","go_commit","root","standard_only_dependencies",
                "packages","headers","sources","raw_list","compiler_tools","shipped_trace_absent"}
            and graph["schema"]==d.SCHEMA and graph["identity"]==ident and graph["go_commit"]==GO_COMMIT
            and graph["root"]==ROOT and graph["standard_only_dependencies"] is True
            and graph["shipped_trace_absent"] is True and graph["compiler_tools"]==compiler_tools
            and type(compiler_tools) is dict and set(compiler_tools)==set(TOOLS))
    for value in compiler_tools.values():extent(d,value,d.TRACE_CAP)
    validate_packages(d,graph["packages"])
    require(d,graph["sources"]==source_rows)
    extent(d,graph["raw_list"],d.BUILD_OUTPUT_CAP)
    require(d,type(tool) is dict and set(tool)=={"schema","identity","status","go_version","frontend","image","build",
           "graph","steps","build_file_cap","build_timeout_seconds","build_parallelism","image_exceeds_original_file_cap",
           "invocation","private_build_removed_required","no_http_or_benchmark"}
           and tool["schema"]==d.SCHEMA and tool["identity"]==ident and tool["status"]=="prepared"
           and tool["go_version"]==d.GO_VERSION and tool["frontend"]==frontend==GO_FRONTEND
           and tool["image"]==image and tool["build"]==d.BUILD_INFO and tool["graph"]==graph_id
           and type(tool["build_file_cap"]) is int and tool["build_file_cap"]==FILE_CAP
           and type(tool["build_timeout_seconds"]) is int and tool["build_timeout_seconds"]==BUILD_TIMEOUT
           and type(tool["build_parallelism"]) is int and tool["build_parallelism"]==BUILD_PARALLELISM
           and tool["image_exceeds_original_file_cap"] is (image["bytes"]>d.STDERR_CAP)
           and tool["invocation"]==INVOCATION and tool["private_build_removed_required"] is True
           and tool["no_http_or_benchmark"] is True)
    extent(d,image,d.TRACE_CAP)
    require(d,type(tool["steps"]) is dict and set(tool["steps"])==set(PHASES))
    for phase in PHASES:validate_step(d,phase,tool["steps"][phase],True)
    extent(d,version_id,VERSION_CAP)
    require(d,tool["steps"]["version"]["stdout"]==version_id
            and tool["steps"]["list"]["stdout"]==graph["raw_list"])

def materialize(d,output,bins,private,ident,go,frontend):
    folder=private/"trace-tool"
    folder.mkdir(mode=0o700)
    steps={};phase="identity"
    try:
        goroot,tooldir,compiler_tools=setup_identity(d,go,frontend)
        for name in ("home","cache","tmp","gopath","modcache"):
            (folder/name).mkdir(mode=0o700)
        env=d.decoder_env(go)|{"HOME":str(folder/"home"),"GOOS":"linux","GOARCH":"amd64","GOAMD64":"v1",
             "CGO_ENABLED":"0","GO111MODULE":"off","GOENV":"off","GOFLAGS":"","GOPROXY":"off",
             "GOSUMDB":"off","GOWORK":"off","GOROOT":str(goroot),"GOCACHE":str(folder/"cache"),
             "TMPDIR":str(folder/"tmp"),"GOTMPDIR":str(folder/"tmp"),"GOPATH":str(folder/"gopath"),
             "GOMODCACHE":str(folder/"modcache")}
        phase="version"
        raw=step(d,steps,phase,[str(go),"env","GOROOT","GOVERSION","GOTOOLDIR"],env,folder,folder)
        expected_version=version_bytes(goroot,d.GO_VERSION,tooldir)
        require(d,raw==expected_version,"decoder-tool-version")
        version_id=raw_id(expected_version)
        phase="list"
        raw=step(d,steps,phase,[str(go),"list","-deps","-json",ROOT],env,folder,folder)
        packages=list_packages(d,raw,goroot)
        include=headers(d,goroot);sources=source_snapshot(d,goroot,packages,include)
        graph={"schema":d.SCHEMA,"identity":ident,"go_commit":GO_COMMIT,"root":ROOT,
               "standard_only_dependencies":True,"packages":packages,"headers":include,"sources":sources,
               "raw_list":raw_id(raw),"compiler_tools":compiler_tools,"shipped_trace_absent":True}
        d.write(output/"decoder-tool-graph.json",graph,GRAPH_CAP)
        binary=bins/"trace-decoder"
        require(d,d.absent(binary))
        phase="build"
        raw=step(d,steps,phase,[str(go),"build","-trimpath","-buildvcs=false","-p="+str(BUILD_PARALLELISM),"-o",str(binary),ROOT],
                 env,folder,folder)
        require(d,not raw,"decoder-tool-build")
        binary.chmod(0o700)
        image=d.executable(binary)
        phase="info"
        raw=step(d,steps,phase,[str(go),"version","-m",str(binary)],env,folder,folder)
        try:info=d.build_info(raw,binary,ROOT)
        except d.Refused:raise d.Refused("prepare","decoder-tool-info")
        phase="identity"
        require(d,setup_identity(d,go,frontend)==(goroot,tooldir,compiler_tools)
                and source_snapshot(d,goroot,packages,include)==sources and d.executable(binary)==image
                and d.identity()==ident)
        graph_id=d.receipt(output/"decoder-tool-graph.json",GRAPH_CAP)
        tool={"schema":d.SCHEMA,"identity":ident,"status":"prepared","go_version":d.GO_VERSION,
              "frontend":frontend,"image":image,"build":info,"graph":graph_id,"steps":steps,
              "build_file_cap":FILE_CAP,"build_timeout_seconds":BUILD_TIMEOUT,"build_parallelism":BUILD_PARALLELISM,
              "image_exceeds_original_file_cap":image["bytes"]>d.STDERR_CAP,"invocation":INVOCATION,
              "private_build_removed_required":True,"no_http_or_benchmark":True}
        validate_receipt(d,ident,frontend,compiler_tools,image,graph,graph_id,sources,tool,version_id)
        d.write(output/"decoder-tool.json",tool)
    except (d.Refused,OSError,ValueError,TypeError,KeyError,IndexError,RuntimeError,subprocess.SubprocessError) as error:
        # Fixed stage and extent/digests only. Never copy a tool error or an absolute path.
        allowed={"decoder-tool-identity","decoder-tool-version","decoder-tool-list","decoder-tool-graph",
                 "decoder-tool-build","decoder-tool-info","decoder-tool-unavailable"}
        reason=error.reason if isinstance(error,d.Refused) and error.reason in allowed else "decoder-tool-unavailable"
        d.write(output/"decoder-tool.json",{"schema":d.SCHEMA,"identity":ident,"status":"refused",
                "phase":phase,"reason":reason,"steps":steps,"no_http_or_benchmark":True})
        raise d.Refused("prepare",reason)

def verified(d,output,bins,ident,go,frontend):
    goroot,tooldir,compiler_tools=setup_identity(d,go,frontend)
    raw=d.read_regular(output/"decoder-tool-graph.json",GRAPH_CAP)
    graph=json.loads(raw,object_pairs_hook=d.unique)
    sources=source_snapshot(d,goroot,graph["packages"],graph["headers"])
    raw_tool=d.read_regular(output/"decoder-tool.json",d.RECEIPT_CAP)
    tool=json.loads(raw_tool,object_pairs_hook=d.unique)
    image=d.executable(bins/"trace-decoder")
    version_id=raw_id(version_bytes(goroot,d.GO_VERSION,tooldir))
    validate_receipt(d,ident,frontend,compiler_tools,image,graph,raw_id(raw),sources,tool,version_id)
    return raw_id(raw_tool),image
