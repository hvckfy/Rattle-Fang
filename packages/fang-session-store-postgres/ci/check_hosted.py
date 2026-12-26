"""Hosted exact A1 source, proof, native, publication and disposable PG gates."""
import argparse
import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
from types import ModuleType, SimpleNamespace

HERE=Path(__file__).resolve().parent
PACKAGE=HERE.parent
REPO=PACKAGE.parent.parent
ROOT="fang_session_store_postgres"
NAME="fang-session-store-postgres"
PKGS=("fang-postgres","fang-postgres-secure","fang-tls-openssl","fang-openssl-backend",
      "fang-session-store","fang-session","fang-api-auth")
RATTLE="3237c1496bb7566637d2bacf51c67d8c984d4e56"
HELPER_SHA="59d03f3a70096f4565069b15fbd4f21b10c1f685d54032d208987c9cde9b7e40"
LOGS_SHA="9ef209855b4e6d308a55e6ded89bc6d10fa5d5b0915ab1b3b454bb958ef5913b"
SPECIALIZED_LOGS_SHA="91775c5a130cea7a5a6c276a53603dc44015c4d6baa003bc78bc33c9b6e58071"
COMPILER="f33002fbf311d44a0c1d4df229dbcbed5bdb06e401a992fb12f615fdc35747e0"
RUNNER_SHA="cc9234934ca299099b11badacbebc1a77a7721613fcb1aeb4ab3246d301c4ec2"
POLICY="src/policy.rt"
FORGE="consumer/negative/forge_observation.rt"
POSITIVE_QUERY="deps(set(//:fang_session_store_postgres //:session_authority_test //:session_authority_fixture))"
NEGATIVE_QUERY="deps(set(//:session_authority_fixture //:negative_forge_observation))"
FLAGS=("--trim_test_configuration=false","--nocache_test_results","--test_output=all",
       "--flaky_test_attempts=1","--runs_per_test=1","--test_sharding_strategy=disabled")
ENV={"PATH":"/usr/bin:/bin","LC_ALL":"C","LANG":"C","TZ":"UTC","GITHUB_ACTIONS":"true"}
STAGES=("identity","source","snapshot","toolchain","graph","build","native","materialize",
        "forge","mutants","equivalents","restored","postgres","complete")
STAGE="identity"
EVIDENCE=None
SOURCE_ROLES={str(Path(__file__).resolve()):"hosted"}

def require(ok,reason):
    if not ok:
        raise AssertionError(reason)

def sha(data):
    return hashlib.sha256(data).hexdigest()

def blob(data):
    return hashlib.sha1(("blob "+str(len(data))+"\0").encode()+data).hexdigest()

def mark(stage):
    global STAGE
    require(stage in STAGES,"wrong internal A1 stage")
    STAGE=stage

def read(path,maximum):
    require(path.is_file() and not path.is_symlink(),"wrong exact bounded source leaf")
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as f:
        first=os.fstat(f.fileno())
        require(stat.S_ISREG(first.st_mode) and first.st_size<=maximum,"wrong bounded file size")
        data=f.read(maximum+1)
        after=os.fstat(f.fileno())
    require(len(data)==first.st_size==after.st_size and first.st_ino==after.st_ino
            and first.st_mtime_ns==after.st_mtime_ns,"bounded source changed during read")
    return data

def exact_module(name,path,wanted=None):
    if wanted is not None:
        require(sha(read(path,2*1024*1024))==wanted,"changed pinned evidence helper")
    spec=importlib.util.spec_from_file_location(name,path)
    module=importlib.util.module_from_spec(spec)
    SOURCE_ROLES[str(path)]=name
    spec.loader.exec_module(module)
    return module

def specialized_logs(path):
    # All sixteen replacements are exact target/crate-name literals only.
    # No regex grammar or diagnostic predicate is removed. Pin both byte
    # identities rather than accepting arbitrary transformed source.
    data=read(path,65536)
    require(sha(data)==LOGS_SHA and data.count(b"fang_session_store")==9
            and data.count(b"session_store_test")==7,"wrong exact reviewed log helper")
    changed=data.replace(b"fang_session_store",b"fang_session_store_postgres").replace(b"session_store_test",b"session_authority_test")
    require(sha(changed)==SPECIALIZED_LOGS_SHA,"wrong exact A1 diagnostic specialization")
    module=ModuleType("authority_logs")
    SOURCE_ROLES[str(path)]="authority_logs"
    exec(compile(changed,str(path),"exec"),module.__dict__)
    return module

def receipt(name,obj):
    require(re.fullmatch(r"[a-z0-9][a-z0-9-]{0,80}\.json",name),"wrong sanitized evidence name")
    path=EVIDENCE/name
    require(not path.exists() and not path.is_symlink(),"duplicate receipt path")
    data=(json.dumps(obj,sort_keys=True,indent=2)+"\n").encode()
    require(len(data)<=32*1024*1024,"oversized sanitized evidence receipt")
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,"wb") as stream:
        stream.write(data)

def capture(argv,work,limit=64*1024*1024,timeout=3600,env=None,separate=False):
    # Bounded concurrent pipes, not a process-wide file-size cap on
    # Bazel's real outputs or compiler proof artifacts. On overflow/
    # timeout the run fails closed without retaining any raw stream.
    import selectors
    import time
    proc=subprocess.Popen(argv,cwd=work,stdout=subprocess.PIPE,
        stderr=subprocess.PIPE if separate else subprocess.STDOUT,
        stdin=subprocess.DEVNULL,env=env)
    data={1:bytearray(),2:bytearray()}
    deadline=time.monotonic()+timeout
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(proc.stdout,selectors.EVENT_READ,1)
            if separate:
                selector.register(proc.stderr,selectors.EVENT_READ,2)
            while selector.get_map():
                remaining=deadline-time.monotonic()
                require(remaining>0,"bounded hosted command timeout")
                for key,_ in selector.select(min(remaining,1)):
                    chunk=os.read(key.fd,65536)
                    if not chunk:
                        selector.unregister(key.fileobj)
                        continue
                    data[key.data].extend(chunk)
                    require(len(data[key.data])<=limit,"bounded hosted output exceeded")
        code=proc.wait(timeout=max(1,deadline-time.monotonic()))
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)
        proc.stdout.close()
        if separate:
            proc.stderr.close()
    return SimpleNamespace(returncode=code,stdout=bytes(data[1]),stderr=bytes(data[2]))

def git(*args):
    run=capture(["git",*args],REPO,limit=2*1024*1024,timeout=60,separate=True)
    require(run.returncode==0 and not run.stderr,"exact source-control command failed")
    return run.stdout

def identity():
    require(os.environ.get("GITHUB_ACTIONS")=="true" and os.environ.get("RUNNER_OS")=="Linux","hosted Linux only")
    labels={}
    for key in ("FANG_HEAD","FANG_BASE","GITHUB_RUN_ID","GITHUB_RUN_ATTEMPT"):
        value=os.environ.get(key,"")
        require(re.fullmatch(r"[0-9a-f]{40}" if key.startswith("FANG") else r"[1-9][0-9]*",value),
                "wrong exact run association")
        labels[key.lower()]=value
    require(git("rev-parse","HEAD").decode("ascii").strip()==labels["fang_head"],"wrong actual checkout")
    require(git("rev-parse",labels["fang_base"]+"^{commit}").decode("ascii").strip()==labels["fang_base"],
            "wrong exact base commit")
    require(git("merge-base",labels["fang_base"],labels["fang_head"]).decode("ascii").strip()==labels["fang_base"],
            "head not on exact stated base")
    labels["tree"]=git("rev-parse","HEAD^{tree}").decode("ascii").strip()
    require(re.fullmatch(r"[0-9a-f]{40}",labels["tree"]),"wrong exact source tree")
    return labels

def selected_pin(path):
    parts=path.split("/")
    pkg,name=parts[1],"/".join(parts[2:])
    common={"BUILD.bazel","MODULE.bazel","MODULE.bazel.lock",".bazelversion",".bazelrc"}
    if pkg=="fang-session-store":
        return name in {"ci/check_graph.py","ci/check_logs.py","ci/materialize.py","ci/check_hosted.py"}
    if pkg=="fang-session":
        return name in {"ci/check_graph.py","ci/pins.py","ci/materialize.py"}
    if pkg=="fang-api-auth":
        return name in {"ci/check_verdict.py","expected-axioms.txt"}
    if pkg=="fang-openssl-backend":
        return name in {"BUILD.bazel","MODULE.bazel","MODULE.bazel.lock","build-provider.sh","ci/check_graph.py"} or ("/" not in name and name.endswith(".bzl")) or name.startswith(("include/","provenance/"))
    if pkg=="fang-tls-openssl":
        common|={"shim.c","tls_policy.h","ci/install-openssl.sh"}
    return name in common or name.startswith(("src/","proofs/","specs/"))

def tracked():
    raw=git("ls-files","-s","-z","--",*("packages/"+x for x in (NAME,*PKGS)))
    require(raw.endswith(b"\0"),"wrong canonical exact tracked roster")
    rows=[]
    for item in raw[:-1].split(b"\0"):
        meta,path=item.decode("utf-8").split("\t",1);mode,digest,stage=meta.split(" ")
        require(mode in ("100644","100755") and re.fullmatch(r"[a-f0-9]{40}",digest) and stage=="0"
                and re.fullmatch(r"packages/[A-Za-z0-9_.+/-]+",path) and ".." not in path.split("/"),"wrong exact tracked source identity")
        pkg=path.split("/")[1]
        if pkg!=NAME and not selected_pin(path):
            continue
        leaf=REPO/path
        require(leaf.resolve(strict=True).is_relative_to(REPO.resolve(strict=True)) and
                bool(leaf.stat().st_mode&stat.S_IXUSR)==(mode=="100755")
                and blob(read(leaf,16*1024*1024))==digest,"working source differs from committed identity")
        rows.append({"path":path,"mode":mode,"sha":digest})
    require(len(rows)==len({r["path"] for r in rows}),"duplicate selected committed paths")
    manifest=json.loads(read(HERE/"dependency-roster.json",256*1024))
    exact=sorted((r for r in rows if r["path"].split("/")[1]!=NAME),key=lambda r:r["path"])
    require(manifest=={"schema":1,"rows":exact},"reviewed dependency source closure changed; repin required")
    require({r["path"].split("/")[1] for r in rows}=={NAME,*PKGS},"incomplete source subtree roster")
    return rows

def snapshot(location,rows):
    for row in rows:
        path=Path(row["path"])
        dst=location/path
        dst.parent.mkdir(parents=True,exist_ok=True)
        data=read(REPO/path,16*1024*1024)
        require(blob(data)==row["sha"],"source changed during private snapshot")
        dst.write_bytes(data)
        dst.chmod(0o755 if row["mode"]=="100755" else 0o644)
    return location/"packages"/NAME

def snapshot_digest(location,rows,mutable=False):
    found=[]
    for r in rows:
        data=read(location/r["path"],16*1024*1024)
        if not (mutable and r["path"]=="packages/"+NAME+"/"+POLICY):
            require(blob(data)==r["sha"],"snapshot changed outside selected scalar")
        found.append((r["path"],r["mode"],sha(data)))
    return sha(json.dumps(found,separators=(",",":"),sort_keys=True).encode())

def bazel_args(provider,action):
    require(provider in ("system","isolated"),"wrong fixed provider")
    return ["bazel",action,"--override_module=rattle="+os.environ["RATTLE_WORKSPACE"],
        "--@fang_openssl_backend//:mode="+provider,"--sandbox_default_allow_network=false","--strip=never",
        "--color=no","--curses=no",*FLAGS]

def bazel(work,provider,action,*args):
    run=capture([*bazel_args(provider,action),*args],work)
    return SimpleNamespace(returncode=run.returncode,stdout=run.stdout.decode("utf-8",errors="strict"))

# Fixed source/toolchain diagnostic vocabularies. No raw command values,
# paths, stderr lines/words, action argv, target names outside this exact
# roster, environment or exception text may leave the private process.
GRAPH_DIAG_FLAGS={
    "trim-test-configuration":"--trim_test_configuration",
    "cache-test-results":"--nocache_test_results",
    "test-output":"--test_output",
    "flaky-test-attempts":"--flaky_test_attempts",
    "runs-per-test":"--runs_per_test",
    "test-sharding-strategy":"--test_sharding_strategy",
    "override-module":"--override_module",
    "provider-mode":"--@fang_openssl_backend//:mode",
    "sandbox-network":"--sandbox_default_allow_network",
    "strip":"--strip","color":"--color","curses":"--curses",
    "include-artifacts":"--include_artifacts","include-commandline":"--include_commandline",
    "include-param-files":"--include_param_files","include-file-write":"--include_file_write_contents",
    "output":"--output",
}
GRAPH_DIAG_TARGETS={
    "root":"//:fang_session_store_postgres",
    "native":"//:session_authority_test",
    "consumer":"//:session_authority_fixture",
    "negative":"//:negative_forge_observation",
}
GRAPH_DIAG_PHRASES={
    "unrecognized-option":("unrecognized option","unknown option","unrecognised option"),
    "invalid-option":("invalid option","error parsing option","invalid value","not a valid option"),
    "no-such-package":("no such package","error loading package"),
    "no-such-target":("no such target","target not declared in package"),
    "analysis-failure":("analysis of target","analysis failed","analysis of targets"),
    "load-failure":("failed to load","error loading","build file not found","cannot load"),
    "missing-file":("no such file or directory","does not exist","not found"),
    "visibility":("not visible from","not a visible dependency","visibility error"),
    "module-resolution":("error computing the main repository mapping","error computing single extension","module resolution"),
    "external-repository":("error fetching repository","repository rule","repository could not be resolved"),
    "query-syntax":("error evaluating query","syntax error","error parsing query"),
    "serialization":("failed to serialize","error serializing","could not serialize"),
    "configuration":("configuration error","incompatible target","toolchain resolution","could not resolve toolchain"),
    "interrupted":("interrupted","terminated","timed out","timeout"),
}
GRAPH_GATE_REASONS={
    "configured conditional aquery failed":"exit-status",
    "bounded aquery output exceeded":"stream-size",
    "unexpected aquery diagnostic control bytes":"stderr-control-bytes",
    "aquery diagnostic failure marker":"stderr-failure-marker",
    "wrong aquery JSON graph envelope":"json-envelope",
    "duplicate aquery JSON key":"duplicate-json-key",
    "nonfinite aquery JSON number":"nonfinite-json",
    "oversized private graph diagnostics":"stderr-size",
    "missing actual configured native graph":"configuration-envelope",
}

def graph_stdio_shape(run,logs):
    # This record is computed from the actual original bytes before any
    # status/diagnostic/JSON admission. It is not a success or a graph.
    require(type(run.returncode) is int and -255<=run.returncode<=255 and
            isinstance(run.stdout,bytes) and isinstance(run.stderr,bytes) and
            len(run.stdout)<=256*1024*1024 and len(run.stderr)<=256*1024*1024,
            "wrong bounded graph stream identity")
    first=run.stdout.lstrip(b" \t\r\n")[:1]
    result={"returncode":run.returncode,"stdout_bytes":len(run.stdout),"stdout_sha256":sha(run.stdout),
        "stdout_prefix_shape":"object" if first==b"{" else "array" if first==b"[" else "empty" if not first else "other",
        "stderr_bytes":len(run.stderr),"stderr_sha256":sha(run.stderr),"stderr_lf_count":run.stderr.count(b"\n"),
        "stderr_profile_bounded":len(run.stderr)<=8*1024*1024,"stderr_utf8":None,
        "stderr_has_control_bytes":None,"stderr_failure_markers":None,"severity_counts":{},
        "known_error_categories":[],"known_option_roles":[],"known_target_roles":[]}
    if not result["stderr_profile_bounded"]:
        return result
    try:
        diagnostic=run.stderr.decode("utf-8",errors="strict")
    except UnicodeError:
        result["stderr_utf8"]=False
        return result
    result["stderr_utf8"]=True
    result["stderr_has_control_bytes"]=bool(logs.NATIVE_BAD_BYTES.search(diagnostic))
    lines=diagnostic.split("\n")
    severity={name:0 for name in ("error","fatal","warning","info")}
    concerns=[]
    for line in lines:
        for name in severity:
            if line.startswith(name.upper()+":"):
                severity[name]+=1
        if logs.BROKEN.search(line) or line.startswith(("ERROR:","FATAL:","WARNING:")):
            concerns.append(line.lower())
    result["severity_counts"]=severity
    result["stderr_failure_markers"]=sum(bool(logs.BROKEN.search(line)) for line in lines)
    # Only finite membership decisions over fixed names/phrases, never
    # copying matched substrings or arbitrary stderr/path content.
    result["known_error_categories"]=sorted(name for name,phrases in GRAPH_DIAG_PHRASES.items()
        if any(phrase in line for phrase in phrases for line in concerns))
    result["known_option_roles"]=sorted(name for name,flag in GRAPH_DIAG_FLAGS.items()
        if any(flag in line for line in concerns))
    result["known_target_roles"]=sorted(name for name,label in GRAPH_DIAG_TARGETS.items()
        if any(label in line for line in concerns))
    return result

def graph_gate_reason(error):
    # A generic unrelated assertion can contain private text and is never
    # emitted. Only a source-reviewed exact exception string maps to one
    # predetermined field. JSON/encoding errors carry raw text internally.
    if isinstance(error,AssertionError):
        return GRAPH_GATE_REASONS.get(str(error),"other-assertion")
    if isinstance(error,json.JSONDecodeError):
        return "json-decoding"
    if isinstance(error,UnicodeError):
        return "encoding"
    if isinstance(error,(ValueError,TypeError,KeyError,IndexError)):
        return "value-shape"
    return "other"

def graph_reporter_controls(logs):
    # Hosted finite reporter checks ONLY. Existing actual graph admission,
    # 22 aquery framing controls and actual graph corruption controls
    # remain unchanged; these do not establish a successful aquery.
    from types import SimpleNamespace
    token=b"SYNTHETIC_PRIVATE_AQUERY_ERROR_PATH_CANARY"
    examples=(
        (0,b"{}",b"",True,"object",[],[],[],0,False),
        (2,b"",b"ERROR: unrecognized option: --test_output=all "+token+b"\n",True,"empty",
         ["unrecognized-option"],["test-output"],[],1,False),
        (1,b"[\n",b"ERROR: no such target //:fang_session_store_postgres "+token+b"\n",True,"array",
         ["no-such-target"],[],["root"],1,False),
        (1,b"private"+token,b"FATAL: "+token+b"\n",True,"other",[],[],[],1,False),
        (1,b"",b"\xff"+token,False,"empty",[],[],[],None,None),
        (0,b"{}\n",b"INFO: \x1b"+token+b"\n",True,"object",[],[],[],0,True),
        (1,b"",b"ERROR: unknown option --secret-"+token+b"\n",True,"empty",
         ["unrecognized-option"],[],[],1,False),
        (0,b"{}",b"INFO: Loaded //:session_authority_fixture\n",True,"object",[],[],[],0,False))
    for code,out,err,utf,prefix,categories,options,targets,markers,bad in examples:
        actual=graph_stdio_shape(SimpleNamespace(returncode=code,stdout=out,stderr=err),logs)
        require(actual["returncode"]==code and actual["stdout_sha256"]==sha(out) and actual["stderr_sha256"]==sha(err)
                and actual["stderr_utf8"]==utf and actual["stdout_prefix_shape"]==prefix
                and actual["known_error_categories"]==categories and actual["known_option_roles"]==options
                and actual["known_target_roles"]==targets and actual["stderr_failure_markers"]==markers
                and actual["stderr_has_control_bytes"]==bad and token.decode() not in json.dumps(actual),
                "unsafe or incorrect graph diagnostic reporter")
    for failure,category in GRAPH_GATE_REASONS.items():
        require(graph_gate_reason(AssertionError(failure))==category,"wrong exact fixed graph gate category")
    require(graph_gate_reason(AssertionError(token.decode()))=="other-assertion"
        and graph_gate_reason(json.JSONDecodeError(token.decode(),token.decode(),0))=="json-decoding"
        and graph_gate_reason(UnicodeError(token.decode()))=="encoding"
        and graph_gate_reason(ValueError(token.decode()))=="value-shape"
        and graph_gate_reason(RuntimeError(token.decode()))=="other","unsafe graph exception reporter")
    return len(examples)+len(GRAPH_GATE_REASONS)+5

def graph_capture(work,provider,query,helper,logs,label,labels):
    require(query in (POSITIVE_QUERY,NEGATIVE_QUERY) and label in ("baseline","equivalent-0","equivalent-1","restored","forge"),
            "wrong fixed graph capture scope")
    run=capture([*bazel_args(provider,"aquery"),"--include_artifacts","--include_commandline",
                "--include_param_files","--include_file_write_contents","--output=jsonproto",query],
               work,limit=256*1024*1024,separate=True)
    shape=graph_stdio_shape(run,logs)
    role="positive" if query==POSITIVE_QUERY else "negative"
    receipt(label+"-aquery-stdio.json",dict(labels,provider=provider,query_role=role,**shape))
    try:
        # Keep the original exact acceptance predicates and known helper
        # invocation byte-for-byte; the new record is diagnostic only.
        require(len(run.stderr)<=8*1024*1024,"oversized private graph diagnostics")
        value=helper.aquery_payload(run.returncode,run.stdout,run.stderr,logs)
        require(type(value.get("configuration")) is list and value["configuration"],"missing actual configured native graph")
    except Exception as error:
        receipt(label+"-aquery-rejected.json",dict(labels,provider=provider,query_role=role,
                gate=graph_gate_reason(error),stdout_sha256=shape["stdout_sha256"],stderr_sha256=shape["stderr_sha256"]))
        raise
    return value,{"sha256":sha(run.stdout),"bytes":len(run.stdout),"stderr_sha256":sha(run.stderr),"stderr_bytes":len(run.stderr)}

def selected_download(report,graph):
    d=report["directory"]
    selected=[d+"/"+graph.RATTLE+"/rattle"]
    for name in graph.ALL:
        selected.extend(d+"/"+name+suffix for suffix in (".verdict",".verdict.axioms","","_image","_image_root.rs",".imports.o"))
        selected.extend(report["images"][name]["shims"].values())
        selected.extend(report["images"][name]["provider_archives"])
    lib=d+"/"+ROOT
    selected.extend(lib+x for x in (".contracts",".theorem",".typing",".tests.theorem",
                                    ".tests.linked-theorem",".tests.test-list",".rti",".rtb",".rtc"))
    selected.append(d+"/"+graph.LAUNCHER)
    selected.extend(path for path in report["records"] if path.endswith((".rti",".rtc")))
    selected=sorted(set(selected))
    require(len(selected)<=4096 and all(x.startswith(d+"/") for x in selected),"wrong bounded exact download roster")
    return "--remote_download_regex=^(?:"+"|".join(re.escape(x) for x in selected)+")$"

def native_material(work,report,run,graph,logs,shared,controls):
    d=report["directory"]
    root,alias=work/d,work/"bazel-bin"
    generated,_=shared.leaf(root,alias,graph.LIST,8192)
    launcher,_=shared.leaf(root,alias,graph.LAUNCHER,4096,True)
    require(launcher==graph.WRAPPER.encode(),"wrong actual exact A1 native launcher")
    runfiles=root/(graph.LAUNCHER+".runfiles")
    runner=runfiles/"rattle+"/"bazel"/"run_tests.sh"
    pinned=Path(os.environ["RATTLE_WORKSPACE"])/"bazel"/"run_tests.sh"
    require(runner.is_file() and runner.samefile(pinned) and sha(runner.read_bytes())==RUNNER_SHA,
            "wrong exact pinned native runfiles runner")
    for filename in (*graph.NATIVE,graph.LIST,graph.LAUNCHER):
        actual=runfiles/"_main"/filename
        require(actual.is_file() and actual.samefile(root/filename),"detached exact configured runfiles output")
    shared.LIST_ROW=re.compile(rb"([0-9a-f]{16}) (fang_session_store_postgres::tests::[a-z0-9_]+)")
    rows=shared.list_rows(generated,graph.TEST_NAMES)
    actual=logs.require_native(run,graph.TEST_NAMES)
    require(sorted(actual)==sorted(x[1] for x in rows),"actual native test/list roster differs")
    loop=logs.REPORT.search(run.stdout)
    require(loop is not None,"missing actual native output frame")
    log_path=work/report["test_log"]
    alias_log=work/"bazel-testlogs/session_authority_test/test.log"
    log,_=shared.leaf(log_path.parent,alias_log.parent,"test.log",1024*1024)
    header=(b'exec '+b'$'+b'{PAGER:-/usr/bin/less} "$0" || exit 1\nExecuting tests from //:session_authority_test\n'+b"-"*77+b"\n")
    require(log==header+loop[1].encode(),"actual configured test log/body identity differs")
    status,_=shared.leaf(log_path.parent,alias_log.parent,"test.cache_status",65536)
    require(bool(status),"missing actual configured native cache status record")
    for identifier,_ in rows:
        shared.direct_plain((root/graph.NATIVE[0]).resolve(strict=True),identifier)
    result={"actual_test_names":sorted(actual),"test_list_sha256":sha(generated),"native_stdout_sha256":sha(run.stdout.encode()),
            "test_log_sha256":sha(log),"cache_status_sha256":sha(status),"launcher_sha256":sha(launcher),
            "runner_sha256":RUNNER_SHA,"direct_plain_ids":len(rows),
            "native_log_controls":logs.native_controls(run,graph.TEST_NAMES) if controls else 0,
            "native_shape_controls":logs.native_shape_controls(graph.TEST_NAMES) if controls else {},
            "test_list_controls":shared.list_controls(generated,graph.TEST_NAMES) if controls else 0}
    require(not controls or result["native_log_controls"]==53 and result["native_shape_controls"]["corrupt_shapes"]==106
            and result["test_list_controls"]==6,"wrong finite actual native controls")
    return result

def positive(work,provider,label,graph,logs,material,shared,helper,labels,source,controls):
    mark("graph")
    value,streams=graph_capture(work,provider,POSITIVE_QUERY,helper,logs,label,labels)
    report=graph.checked(value)
    results=graph.controls(value,report) if controls else []
    del value
    receipt(label+"-graph.json",dict(labels,provider=provider,source_sha256=source,
         graph_stdio=streams,corrupt_controls=results,**report))
    mark("build")
    download=selected_download(report,graph)
    targets=["//:"+x for x in (*graph.ALL,*(x+"_image" for x in graph.ALL),ROOT,"session_authority_test")]
    build=bazel(work,provider,"build",download,*targets)
    require(build.returncode==0 and re.search(r"(?m)^INFO: Build completed successfully, [1-9][0-9]* total actions?$",build.stdout),
            "actual A1 full proof/publication build refused")
    mark("native")
    native=bazel(work,provider,"test",download,"//:session_authority_test")
    marks=native_material(work,report,native,graph,logs,shared,controls)
    mark("materialize")
    pairs=copy.deepcopy(report)
    pairs["mode"]="authority-pairs"
    records=material.validate(work,pairs,provider,graph.store,controls)
    d=report["directory"]
    root,alias=work/d,work/"bazel-bin"
    proof={}
    for suffix in (".contracts",".theorem",".typing",".tests.theorem",".tests.linked-theorem"):
        path=d+"/"+ROOT+suffix
        require(path in report["records"],"materialized root proof detached")
        data,_=shared.leaf(root,alias,ROOT+suffix,64*1024*1024)
        require(bool(data),"empty actual A1 root proof data")
        proof[suffix]=sha(data)
    result={"provider":provider,"source_sha256":source,"graph_sha256":streams["sha256"],
            "build_log_sha256":sha(build.stdout.encode()),"native":marks,"materialized":records,"root_proof_sha256":proof,
            "consumer_sha256":records[graph.CONSUMER[0]]["published_sha256"]}
    receipt(label+"-materialized.json",dict(labels,**result))
    return result

def negative_graph_controls(graph,value,selected):
    result=[]
    output=selected["outputs"][0]
    def refused(label,edit,reason):
        raw=copy.deepcopy(value)
        g=graph.Graph(raw)
        a=g.makers[g.id(output)][0]
        edit(raw,g,a)
        try:
            graph.negative_body(raw)
        except AssertionError as error:
            require(str(error)==reason,"wrong negative graph refusal")
            result.append(label)
        else:
            raise AssertionError("corrupt actual negative graph accepted")
    def remove(path):
        def edit(raw,g,a):
            have=g.inputs(a)
            require(g.id(path) in have,"missing actual negative input anchor")
            number=max(g.deps,default=0)+1
            raw["depSetOfFiles"].append({"id":str(number),"directArtifactIds":[str(x) for x in sorted(have-{g.id(path)})]})
            a["inputDepSetIds"]=[str(number)]
        return edit
    for label,path in (("source",FORGE),("compiler",selected["inputs"][0]),
                       ("root-interface",next(x for x in selected["inputs"] if x.endswith("/"+ROOT+".rti"))),
                       ("codegen",selected["inputs"][-1])):
        refused(label,remove(path),"wrong complete action input closure")
    refused("root",lambda raw,g,a:a.update(arguments=g.args(a)[:-1]+["src/main.rt"],paramFiles=[]),
            "wrong exact ordered action command")
    equivalent=copy.deepcopy(value)
    for field in ("actions","depSetOfFiles","artifacts","pathFragments","targets"):
        equivalent[field].reverse()
    require(graph.negative_body(equivalent)==selected,"equivalent actual negative graph refused")
    return result

def expected_forge(source):
    text=source.decode("utf-8")
    row="    let _ = CatalogObservation { profile_version: 1 };"
    require(text.splitlines()[6]==row and row.index("profile_version")==33,"wrong exact forge source anchor")
    # Same pinned hidden-field renderer as actual #541 forge_issue.
    # A1-specific diagnostic is source-derived until actual hosted output.
    tick=chr(96)
    return ("error: "+tick+"CatalogObservation"+tick+" has no visible field "+tick+"profile_version"+tick+
            "\n --> "+FORGE+":7:34\n  |\n7 | "+row+"\n  |"+" "*34+"^"*15+"\n\nfound 1 error\n").encode()

def forge_result(run,expected):
    require(run.returncode==1 and run.stdout==expected and not run.stderr,"wrong exact hidden A1 report field diagnostic/status")
    return {"category":"hidden-private-field-construction","line":7,"column":34,"width":15,"footer":1,"sha256":sha(expected)}

def forge_controls(run,expected):
    variants=((0,expected),(2,expected),(1,expected.replace(b"profile_version",b"other_field",1)),
        (1,expected.replace(b"CatalogObservation",b"OtherObservation",1)),
        (1,expected.replace(b":7:34",b":7:33",1)),(1,expected.replace(b":7:34",b":8:34",1)),
        (1,expected.replace(b"^"*15,b"^"*14,1)),(1,expected.replace(b" "*34+b"^",b" "*35+b"^",1)),
        (1,expected.replace(b"found 1 error",b"found 2 errors",1)),(1,expected[:-1]),
        (1,expected.replace(b"consumer/negative/",b"src/",1)),(1,expected.replace(b"\n\nfound",b"\nerror: unrelated\nfound",1)),
        (1,expected+b"warning: unrelated\n"),(1,expected.replace(b"\n",b"\r\n")),
        (1,expected.replace(b"let _",b"let x",1)))
    for code,data in variants:
        require(code!=1 or data!=expected,"unchanged forge diagnostic control")
        try:
            forge_result(SimpleNamespace(returncode=code,stdout=data,stderr=b""),expected)
        except AssertionError:
            pass
        else:
            raise AssertionError("corrupt actual forge diagnostic accepted")
    require(forge_result(run,expected)["sha256"]==sha(expected),"actual forge result changed")
    return len(variants)

def forge(work,provider,graph,logs,helper,labels):
    mark("forge")
    value,stdio=graph_capture(work,provider,NEGATIVE_QUERY,helper,logs,"forge",labels)
    selected=graph.negative_body(value)
    controls=negative_graph_controls(graph,value,selected)
    del value
    info=capture(["bazel","info","execution_root","--color=no","--curses=no"],work,limit=65536,timeout=60,separate=True)
    require(info.returncode==0 and len(info.stdout.splitlines())==1 and not any(logs.BROKEN.search(x) for x in info.stderr.decode("utf-8").splitlines()),
            "wrong actual negative execution root")
    execution=Path(info.stdout.decode("utf-8").strip()).resolve(strict=True)
    require(execution.is_dir(),"missing exact actual execution root")
    source=work/FORGE
    original=read(source,65536)
    require((execution/FORGE).samefile(source),"wrong actual negative compiler source")
    hashes={}
    for path in selected["inputs"]:
        require(not Path(path).is_absolute() and ".." not in Path(path).parts,"wrong selected relative compiler input")
        hashes[path]=sha(read((execution/path).resolve(strict=True),256*1024*1024))
    require(hashes[selected["inputs"][0]]==COMPILER,"wrong exact actual negative compiler")
    outputs=[execution/x for x in selected["outputs"]]
    require(not any(x.exists() or x.is_symlink() for x in outputs),"stale negative compiler output")
    repaired=b"#![dialect(Rust)]\nuse fang_session_store_postgres::CatalogObservation;\npub fn fixed(given: CatalogObservation) -> CatalogObservation { given }\nfn main() {}\n"
    try:
        run=capture(selected["words"],execution,limit=65536,timeout=300,env=ENV|graph.MALLOC)
        expected=expected_forge(original)
        mark_result=forge_result(run,expected)
        count=forge_controls(run,expected)
        require(not any(x.exists() or x.is_symlink() for x in outputs),"negative compiler left output")
        source.write_bytes(repaired)
        fixed=capture(selected["words"],execution,limit=65536,timeout=300,env=ENV|graph.MALLOC)
        require(fixed.returncode==0 and fixed.stdout==b"" and fixed.stderr==b"","positive exact forge counterpart refused")
        repair_hashes=[sha(read(path.resolve(strict=True),64*1024*1024)) for path in outputs]
        require(all(path.stat().st_size>0 for path in outputs),"empty actual positive forge outputs")
    finally:
        source.write_bytes(original)
        for path in outputs:
            if path.exists() or path.is_symlink():
                require(path.is_file() and not path.is_symlink(),"wrong temporary negative output")
                path.unlink()
    require(all(sha(read((execution/path).resolve(strict=True),256*1024*1024))==digest for path,digest in hashes.items()),
            "negative compiler inputs not restored")
    receipt("forge.json",dict(labels,provider=provider,graph_stdio=stdio,body=selected["body"],input_hashes=hashes,
          actual=mark_result,graph_controls=controls,diagnostic_controls=count,repaired_source_sha256=sha(repaired),
          repaired_output_sha256=repair_hashes,source_restored_sha256=sha(original)))

def changed_policy(pristine,row):
    text=pristine.decode("utf-8")
    anchors=list(re.finditer(r"(?m)^pub\(super\) fn "+re.escape(row["function"])+r"\b",text))
    require(len(anchors)==1,"wrong exact scalar function anchor")
    start=anchors[0].start()
    next_decl=re.search(r"(?m)^pub\(super\) fn ",text[anchors[0].end():])
    end=anchors[0].end()+next_decl.start() if next_decl else len(text)
    section=text[start:end]
    require(row["old"]!=row["replacement"] and section.count(row["old"])==1,"wrong exact one scalar body mutation")
    changed=(text[:start]+section.replace(row["old"],row["replacement"],1)+text[end:]).encode()
    require(sha(changed)==row["sha256"],"wrong sealed exact mutation identity")
    return changed

def mutation_checks(work,location,rows,provider,graph,logs,material,shared,helper,labels,baseline):
    mark("mutants")
    manifest=json.loads(read(work/"ci/proof-mutations.json",32768))
    policy=work/POLICY
    pristine=read(policy,65536)
    require(manifest["schema"]==1 and sha(pristine)==manifest["source_sha256"] and manifest["source"]==POLICY
            and manifest["owners"]==["//:"+ROOT,"//:"+ROOT+".tests"] and
            [r["index"] for r in manifest["mutants"]]==list(range(10)) and
            [r["index"] for r in manifest["equivalent"]]==[0,1],"wrong exact finite A1 scalar manifest")
    mutations=[]
    for row in manifest["mutants"]:
        mark("mutants")
        changed=changed_policy(pristine,row)
        policy.write_bytes(changed)
        try:
            digest=snapshot_digest(location,rows,True)
            run=bazel(work,provider,"build","--keep_going","//:"+ROOT)
            owners=logs.require_mutation(run,row["function"],changed.decode("utf-8"))
            count=logs.mutation_controls(run,row["function"],changed.decode("utf-8"))
            require(count==14 and set(owners)==set(manifest["owners"]),"wrong exact actual dual-owner mutation receipt")
            mutations.append({"index":row["index"],"function":row["function"],"source_sha256":sha(changed),
                "snapshot_sha256":digest,"owners":owners,"log_sha256":sha(run.stdout.encode()),"controls":count})
        finally:
            policy.write_bytes(pristine)
        print("Exact dual-owner scalar refusal",row["index"],flush=True)
    receipt("mutations.json",dict(labels,provider=provider,mutations=mutations,restored_source_sha256=sha(pristine)))
    for row in manifest["equivalent"]:
        mark("equivalents")
        changed=changed_policy(pristine,row)
        policy.write_bytes(changed)
        try:
            result=positive(work,provider,"equivalent-"+str(row["index"]),graph,logs,material,shared,helper,labels,
                            snapshot_digest(location,rows,True),False)
            require(result["native"]["actual_test_names"]==baseline["native"]["actual_test_names"],"equivalent exact native roster differs")
        finally:
            policy.write_bytes(pristine)
    mark("restored")
    clean=snapshot_digest(location,rows)
    require(clean==baseline["source_sha256"],"restored committed source differs")
    restored=positive(work,provider,"restored",graph,logs,material,shared,helper,labels,clean,False)
    require(restored["native"]["actual_test_names"]==baseline["native"]["actual_test_names"]
            and restored["root_proof_sha256"]==baseline["root_proof_sha256"]
            and restored["consumer_sha256"]==baseline["consumer_sha256"],"restored exact proof/publication differs")
    for name in graph.ALL:
        require(restored["materialized"][name]["published_sha256"]==baseline["materialized"][name]["published_sha256"] and
                restored["materialized"][name]["ledger_sha256"]==baseline["materialized"][name]["ledger_sha256"],
                "restored materialized selected publication/ledger differs")
    receipt("restoration.json",dict(labels,provider=provider,exact_source_sha256=clean,all_three_publications=True,
                                   exact_root_proofs=True,exact_ledgers=True,actual_native=True))

def main():
    global EVIDENCE
    parser=argparse.ArgumentParser()
    parser.add_argument("part",choices=("verify","positive","mutations"))
    parser.add_argument("provider",nargs="?",choices=("isolated","system"))
    args=parser.parse_args()
    mark("identity")
    labels=identity()
    mark("source")
    rows=tracked()
    if args.part=="verify":
        print("Exact committed A1 source and pinned dependency roster verified",flush=True)
        return
    require(args.provider is not None,"missing exact provider")
    parent=Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    EVIDENCE=parent/(NAME+"-"+args.provider+"-"+args.part)
    require(not EVIDENCE.exists() and not EVIDENCE.is_symlink(),"wrong fresh evidence directory")
    EVIDENCE.mkdir(mode=0o700)
    receipt("source.json",dict(labels,provider=args.provider,part=args.part,source_rows=rows,
                              runner_profile="github-ubuntu-24.04",flags=list(FLAGS),rattle=RATTLE))
    with tempfile.TemporaryDirectory(prefix="fang-authority-source-") as raw:
        mark("snapshot")
        location=Path(raw)
        work=snapshot(location,rows)
        clean=snapshot_digest(location,rows)
        siblings=work.parent
        graph=exact_module("authority_graph",work/"ci/check_authority_graph.py")
        logs=specialized_logs(siblings/"fang-session-store/ci/check_logs.py")
        helper=exact_module("reviewed_hosted",siblings/"fang-session-store/ci/check_hosted.py",HELPER_SHA)
        material=exact_module("reviewed_material",siblings/"fang-session-store/ci/materialize.py",graph.PINS["fang-session-store/ci/materialize.py"])
        shared=exact_module("reviewed_native_material",siblings/"fang-session/ci/materialize.py",graph.PINS["fang-session/ci/materialize.py"])
        mark("toolchain")
        require(os.environ.get("RATTLE_COMMIT")==RATTLE and read(work/".bazelversion",32)==b"9.3.1\n","wrong actual pinned Rattle/Bazel setup")
        version=helper.prepare(work)
        compiler=Path(os.environ["RATTLE_WORKSPACE"])/"build"/"rattle"
        require(sha(read(compiler.resolve(strict=True),256*1024*1024))==COMPILER,"wrong actual pinned compiler")
        receipt("toolchain.json",dict(labels,provider=args.provider,compiler_sha256=COMPILER,
              bazel_release="9.3.1",version_shape=version,version_controls=helper.version_controls(),
              aquery_framing_controls=helper.aquery_controls(logs),graph_reporter_controls=graph_reporter_controls(logs),rattle=RATTLE))
        baseline=positive(work,args.provider,"baseline",graph,logs,material,shared,helper,labels,clean,True)
        forge(work,args.provider,graph,logs,helper,labels)
        require(snapshot_digest(location,rows)==clean,"actual forge changed committed source")
        if args.part=="mutations":
            mutation_checks(work,location,rows,args.provider,graph,logs,material,shared,helper,labels,baseline)
        else:
            mark("postgres")
            pg=exact_module("authority_pg",work/"fixtures/hosted-pg.py")
            pg.hosted(args.provider,baseline,EVIDENCE/"postgres.json",labels)
            require(snapshot_digest(location,rows)==clean,"actual PG controls modified source")
        mark("complete")
        receipt("complete.json",dict(labels,provider=args.provider,part=args.part,source_sha256=clean,
                 actual_proof_and_native=True,actual_forge=True,
                 actual_postgres=args.part=="positive",actual_mutations=args.part=="mutations"))
        print("Exact hosted A1 scope complete",flush=True)

if __name__=="__main__":
    try:
        main()
    except Exception as error:
        # Fixed source role/line and exception class only. No raw database,
        # compiler, credential, command, path or traceback from exceptions.
        role,line="unknown",0
        frame=error.__traceback__
        while frame:
            filename=frame.tb_frame.f_code.co_filename
            if filename in SOURCE_ROLES and frame.tb_frame.f_code.co_name!="require" and 1<=frame.tb_lineno<=10000:
                role,line=SOURCE_ROLES[filename],frame.tb_lineno
            frame=frame.tb_next
        kind=("assertion" if isinstance(error,AssertionError) else "timeout" if isinstance(error,subprocess.TimeoutExpired)
              else "os" if isinstance(error,OSError) else "encoding" if isinstance(error,UnicodeError)
              else "shape" if isinstance(error,(ValueError,TypeError,KeyError,IndexError)) else "other")
        if EVIDENCE is not None and EVIDENCE.is_dir() and not EVIDENCE.is_symlink():
            receipt("failure.json",{"stage":STAGE,"kind":kind,"source_role":role,"source_line":line})
        print("A1 exact hosted evidence refused at fixed stage",STAGE,flush=True)
        raise SystemExit(1) from None
