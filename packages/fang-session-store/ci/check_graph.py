"""Hosted exact conditional role admission, not proof of provider code.

The pinned generic lifecycle graph primitives and logic/standard inventory are
shared read-only with the reviewed dependency. A changed helper is new review.
"""
import copy
import hashlib
import importlib.util
from pathlib import Path
import re

HERE = Path(__file__).resolve().parent
SIBLING = HERE.parent.parent / "fang-session" / "ci"
PINS = {
    "check_graph.py": "5c554180d4810b3bd971cc6b5093ebb1bbc3dd0cc90651fa6244283d7a375fe2",
    "pins.py": "b6af4fc495078ec86182aa0f172c0f8ef4f151e10c73c27e9905c5796733a679",
}
def require(ok, message):
    if not ok:
        raise AssertionError(message)

def sha(data):
    return hashlib.sha256(data).hexdigest()

def exact_module(name, file, wanted):
    require(file.is_file() and not file.is_symlink() and sha(file.read_bytes()) == wanted, "changed reviewed checker dependency")
    spec = importlib.util.spec_from_file_location(name, file)
    obj = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj

for path, wanted in PINS.items():
    require(sha((SIBLING/path).read_bytes()) == wanted and not (SIBLING/path).is_symlink(), "changed lifecycle graph helper")
base = exact_module("store_lifecycle_graph", SIBLING/"check_graph.py", PINS["check_graph.py"])
Graph, STD, RATTLE, pairs, selectors = base.Graph, base.STD, base.RATTLE, base.pairs, base.selectors
MALLOC = base.MALLOC
AXIOMS = tuple("fang_tls_openssl::ffi::"+name for name in (
    "fang_crypto_hmac_sha256", "fang_crypto_random_fill", "fang_crypto_constant_time_eq", "fang_crypto_cleanse",
    "fang_tls_open", "fang_tls_read", "fang_tls_write", "fang_tls_close", "fang_crypto_sha256", "fang_crypto_pbkdf2_sha256"))
ROOT = "fang_session_store"
NATIVE = ("session_store_test_harness", "session_store_test_io_harness")
CONSUMER = ("session_store_fixture",)
TARGETS = {"native": NATIVE, "consumer": CONSUMER}
STORE_DEPS = ("core", "fang_session", "fang_api_auth", "fang_postgres", "fang_tls_openssl", "std")
CONSUMER_DEPS = ("core", ROOT, "fang_session", "fang_api_auth", "fang_postgres", "std")
DEPENDENCIES = {
    "fang_session": (("core","std"), ("lib","policy","tests"), (), ("Lib",), False),
    "fang_tls_openssl": (("core","std"), ("crypto","ffi","lib"), (), (), False),
    "fang_crypto": (("core","fang_tls_openssl","std"), ("lib","policy"), (), ("Lib",), False),
    "fang_api_auth": (("core","fang_crypto","fang_tls_openssl","std"), ("lib","policy","tests"), ("Lib",), ("Lib",), False),
    "fang_postgres": (("core","std"), ("accounting","connection","dml","lib","pool","protocol","slots","wire"),
                      ("Lib",), ("Invariants","Lib"), True),
}
TEST_NAMES = tuple("fang_session_store::tests::"+name for name in (
    "signed_bounds_and_scope","time_and_epoch_boundaries","typed_digest_parameter_projection",
    "issue_rechecks_scoped_observations_and_v7_limits","issue_refuses_unsigned_only_expiry_and_wrong_ack",
    "exact_row_and_empty_projection","projection_refuses_wrong_shape_and_signed_values",
    "projection_refuses_cross_scope_profile_key_and_digest","eligibility_bound_scope_epoch_and_floor",
    "cleanup_is_bounded_prospective_and_requires_exact_count","commit_shape_is_not_an_authoritative_receipt"))
NEGATIVES = ("raw_cli","raw_api","cross_api","cross_cli","raw_bytes","forge_issue","borrow_escape","forge_observation")

class ImageArgumentRefusal(AssertionError):
    def __init__(self,reason,shape):
        super().__init__(reason)
        self.image_argument_shape=shape

def image_arguments(argv,root,target):
    # rules_rust 0.74.0 rust/private/rustc.bzl d447c973..., lines
    # 1197-1200, emits the selected crate root, --crate-name= and
    # --crate-type= as consecutive Rustc arguments. It does not emit
    # the separated Rattle compiler flag spelling.
    crate="--crate-name="+target+"_image"
    kind="--crate-type=bin"
    roles={NATIVE[0]:"native-plain",NATIVE[1]:"native-io",CONSUMER[0]:"consumer"}
    require(target in roles,"wrong selected Rust image role")
    def count(value):
        return min(argv.count(value),10000)
    def other(prefix,expected):
        return min(sum(word.startswith(prefix) and word not in (prefix,expected)
            for word in argv),10000)
    shape={"target_role":roles[target],"root_count":count(root),
        "name_exact_count":count(crate),"name_separated_count":count("--crate-name"),
        "name_other_count":other("--crate-name",crate),
        "type_exact_count":count(kind),"type_separated_count":count("--crate-type"),
        "type_other_count":other("--crate-type",kind),
        "root_name_type_order":root in argv and argv[argv.index(root)+1:argv.index(root)+3]==[crate,kind]}
    if shape["root_count"]!=1:
        raise ImageArgumentRefusal("wrong selected Rust image root argument",shape)
    if (shape["name_exact_count"],shape["name_separated_count"],shape["name_other_count"])!=(1,0,0):
        raise ImageArgumentRefusal("wrong selected Rust image crate name",shape)
    if (shape["type_exact_count"],shape["type_separated_count"],shape["type_other_count"])!=(1,0,0):
        raise ImageArgumentRefusal("wrong selected Rust image crate type",shape)
    if not shape["root_name_type_order"]:
        raise ImageArgumentRefusal("wrong selected Rust image argument ordering",shape)
    return shape

class Checker(base.Checker):
    def __init__(self,value,mode):
        self.graph,self.mode=Graph(value),mode
        g=self.graph
        roots=[p for p in g.paths.values() if p.endswith("/"+TARGETS[mode][0]+".verdict")
               and base.BUILD_PATH.fullmatch(p.rsplit("/",1)[0])]
        require(len(roots)==1,"missing configured conditional verdict root")
        self.directory=roots[0].rsplit("/",1)[0]
        self.compiler=self.directory+"/"+RATTLE+"/rattle"
        self.records,self.roles,self.logic,self.std_sources,self.images={},{},{},{},{}
        self.checked=set()

    def add(self,role,owner,folder,direct,names,specs=(),proofs=(),const_eval=False,tested=False,shared=False,standard=False):
        head=folder+"/" if folder else ""
        self.register(role,owner,folder,head+"src/lib.rt",direct,tuple(head+"src/"+n+".rt" for n in names),
            tuple(head+"proofs/"+n+".antt" for n in proofs),tested=tested,shared=shared,standard=standard)
        self.roles[role].update(specs=tuple(head+"specs/"+n+".antt" for n in specs),const_eval=const_eval)

    def dependencies(self,role):
        result=[]
        for name in self.roles[role]["direct"]:
            for item in (*self.dependencies(name),name):
                if item not in result:
                    result.append(item)
        return result

    def std_below(self,role):
        return [r for r in self.dependencies(role) if self.roles[r]["standard"]]

    def proof_opts(self,role,step,action,linked):
        r=self.roles[role]
        if r["standard"]:
            return super().proof_opts(role,step,action,linked)
        specs,proofs=list(r["specs"]),list(r["proofs"])
        def named(flag,paths,folder):
            return pairs(flag,[p.rsplit("/"+folder+"/",1)[-1].removeprefix(folder+"/")+"="+p for p in paths])
        paths,words=[],[]
        if step=="contracts":
            paths,words=specs,named("--antt",specs,"specs")
        elif step=="theorem":
            paths,words=proofs,named("--antt",proofs,"proofs")
            if not r["shared"] and not linked:
                if r["io"]:
                    words+=pairs("--if-io-tests",self.role_interfaces(role,False)[0])
                paths=paths+specs
                words+=named("--spec",specs,"specs")
        for path in paths:
            self.graph.source(path)
        return words,paths

    def proof_role(self,role,step,linked=False):
        g,r=self.graph,self.roles[role]
        suffix=".linked-theorem" if linked else "."+step
        sides=(".below",".records",".layouts",".cache") if step=="contracts" else (".cache",)
        a,i=self.own(role,suffix,"RattleTheorem" if linked else "Rattle"+step.title(),sides)
        output=g.paths[i]
        hashfile,checked,roots,logic_sources=self.logic[False]
        libs=self.std_below(role)
        selected=(libs if step=="contracts" else [])+([role] if r["standard"] else [])
        words=[self.compiler,step,"--crate-name",role.split(".")[0]]
        if selected:
            words+=["--library-crates",",".join(selected)]
        if r["tested"]:
            words+=["--tests"]
        words+=["--output",output,"--threads","12","--logic-hashes",hashfile,*pairs("--logic",roots),"--checked-logic",checked]
        if r["standard"] and role in base.pins.STD_DEPTH and step in ("contracts","theorem"):
            words+=["--max-type-depth",str(base.pins.STD_DEPTH[role])]
        inputs={self.compiler,hashfile,checked}|logic_sources
        if step=="typing":
            below=[self.out(x,".contracts") for x in self.dependencies(role)]
            theorem=self.out(role,".theorem")
            words+=pairs("--contracts",below)+[theorem]
            if r["standard"]:
                words.append("--sliced")
            inputs.update([theorem,*below,*(p+".layouts" for p in below)])
        else:
            sources=self.role_sources(role,a)
            rtis,rtcs=self.role_interfaces(role,r["const_eval"] or (r["standard"] and role in base.pins.STD_CONST_EVAL))
            own=step=="theorem" and (r["shared"] or linked)
            direct=list(dict.fromkeys(libs+list(r["direct"])+([role] if own else [])))
            paths=[self.out(x,".contracts") for x in direct]
            opts,antt=self.proof_opts(role,step,a,linked)
            words+=pairs("--interface",rtis)+pairs("--codegen-interface",rtcs)+pairs("--contracts",paths)+opts+["--untracked",r["root"]]
            inputs.update([*sources,*rtis,*rtcs,*paths,*antt,*(p+".below" for p in paths)])
            if own:
                inputs.add(self.out(role,".contracts.records"))
        g.exact(a,words,inputs,MALLOC)
        self.role_record(a,i)

    def register_roles(self):
        for role in STD:
            folder=RATTLE+"/library/"+role
            self.add(role,"@@rattle+//library/"+role+":"+role,folder,base.pins.STD_DIRECT[role],(),shared=True,standard=True)
        for role,(direct,sources,specs,proofs,const_eval) in DEPENDENCIES.items():
            folder="external/"+role+"+"
            for tested in (False,True):
                name=role+(".tests" if tested else "")
                self.add(name,"@@"+role+"+//:"+name,folder,direct,sources,specs,proofs,const_eval,tested=tested,shared=not tested)
        folder="" if self.mode=="native" else "external/"+ROOT+"+"
        owner="//:" if self.mode=="native" else "@@"+ROOT+"+//:"
        for tested in (False,True):
            role=ROOT+(".tests" if tested else "")
            self.add(role,owner+role,folder,STORE_DEPS,("lib","policy","postgres","tests"),proofs=("Lib",),tested=tested,shared=not tested)
        for target in TARGETS[self.mode]:
            io,target_native=target==NATIVE[1],target in NATIVE
            direct=("core",ROOT+".tests","std") if target_native else CONSUMER_DEPS
            root=RATTLE+"/bazel/harness/"+("with_io.rt" if io else "plain.rt") if target_native else "src/main.rt"
            sources=(root,RATTLE+"/bazel/harness/protocol.rt") if target_native else (root,)
            proofs=(RATTLE+"/bazel/harness/proofs/Lib.antt",) if io else ()
            for tested in (False,True):
                role=target+(".tests" if tested else ".crate")
                self.register(role,"//:"+role,"",root,direct,sources,proofs,tested=tested,shared=not tested,io=io)
                self.roles[role].update(specs=(),const_eval=False)

    def complete_roles(self):
        for role,r in self.roles.items():
            if r["tested"]:
                self.proof_role(role,"theorem")
                if role==ROOT+".tests" and self.mode=="native":
                    for part in ("interface","bodies","test-list"):
                        self.compile_role(role,part)
                    self.proof_role(role,"contracts")
                    self.proof_role(role,"theorem",linked=True)
            else:
                self.compile_role(role,"bodies")
                if not role.endswith(".crate"):
                    self.compile_role(role,"interface")
                self.proof_role(role,"contracts")
                self.proof_role(role,"theorem")
                if r["standard"]:
                    self.optional_role(role,".typing",lambda role=role:self.proof_role(role,"typing"))
                else:
                    self.proof_role(role,"typing")
        for role,r in self.roles.items():
            if r["standard"]:
                continue
            for suffix,fn in ((".rti",lambda role=role:self.compile_role(role,"interface")),
                (".rtb",lambda role=role:self.compile_role(role,"bodies")),
                (".test-list",lambda role=role:self.compile_role(role,"test-list")),
                (".contracts",lambda role=role:self.proof_role(role,"contracts")),
                (".theorem",lambda role=role:self.proof_role(role,"theorem")),
                (".linked-theorem",lambda role=role:self.proof_role(role,"theorem",linked=True)),
                (".typing",lambda role=role:self.proof_role(role,"typing"))):
                if self.out(role,suffix) not in self.checked:
                    self.optional_role(role,suffix,fn)

    def link_objects(self,target):
        g,role=self.graph,target+".crate"
        selected=self.dependencies(role)+[role]
        for name in selected:
            path=self.out(name,".rts")
            if path in self.checked:
                continue
            owner=self.roles[name]["owner"]
            if self.roles[name]["standard"]:
                rto=self.out(name,".rto")
                a,i=g.product(rto,owner,"RattleObject",[rto])
                actual=[self.out(name,".rtb"),*(self.out(x,".rtb") for x in self.dependencies(name))]
                g.exact(a,[self.compiler,"object","--crate-name",name,"--library-crates",name,"--threads","8","--output",rto,*actual,"-O3"],
                    [self.compiler,*actual],MALLOC)
                self.role_record(a,i)
                a,i=g.product(path,owner,"Symlink",[path])
                require(g.inputs(a)=={g.id(rto)} and not g.args(a) and not a.get("environmentVariables"),"wrong exact standard object alias")
                self.role_record(a,i)
            else:
                a,i=g.product(path,owner,"RattleObject",[path])
                words=[self.compiler,"object","--crate-name",name.split(".")[0]]
                if self.roles[name]["tested"]:
                    words.append("--tests")
                actual=[self.out(name,".rtb"),*(self.out(x,".rtg") for x in self.dependencies(name))]
                g.exact(a,words+["--threads","1","--output",path,*actual],[self.compiler,*actual],MALLOC)
                self.role_record(a,i)
            self.checked.add(path)
        imports=self.directory+"/"+target+".imports.o"
        a,i=g.product(imports,"//:"+target+".imports","RattleImports",[imports])
        objects=[self.out(x,".rts") for x in selected]
        g.exact(a,[self.compiler,"imports","--crate-name",target,"--threads","1","--output",imports,*objects],[self.compiler,*objects],MALLOC)
        self.role_record(a,i)
        return imports

    def image(self,target,imports):
        g=self.graph
        path=self.directory+"/"+target+"_image"
        iid=g.id(path)
        makers=g.makers.get(iid,[])
        require(len(makers)==1 and g.owner(makers[0])=="//:"+target+"_image" and makers[0]["mnemonic"]=="Rustc" and not g.kinds[iid],"wrong exact conditional image producer")
        a=makers[0]
        present=g.inputs(a)
        root=self.directory+"/"+target+"_image_root.rs"
        writer,rid=g.product(root,"//:"+target+"_image_root","FileWrite",[root])
        require(not g.inputs(writer) and {rid,g.id(imports)}<=present,"detached image root or imports")
        argv=g.args(a)
        argument_shape=image_arguments(argv,root,target)
        actual_shims={}
        for crate,owner,role,stem in ((target+"_shims_crate","//:"+target+"_shims_crate",target+".crate",target),
            ("fang_tls_openssl_shims_crate","@@fang_tls_openssl+//:fang_tls_openssl_shims_crate","fang_tls_openssl","fang_tls_openssl")):
            matches=[i for i in present if re.fullmatch(r"lib"+crate+r"[-_.A-Za-z0-9]*\.rlib",g.paths[i].rsplit("/",1)[-1])]
            require(len(matches)==1 and not g.kinds[matches[0]],"missing exact selected foreign shim archive")
            makers=g.makers.get(matches[0],[])
            require(len(makers)==1 and g.owner(makers[0])==owner and makers[0]["mnemonic"]=="Rustc","wrong selected foreign shim owner")
            prefix=self.roles[role]["folder"]
            generated=self.directory+"/"+(prefix+"/" if prefix else "")+stem+".shims.rs"
            owner_prefix="@@fang_tls_openssl+//:" if role=="fang_tls_openssl" else "//:"
            ga,gi=g.product(generated,owner_prefix+stem+".shims","RattleShims",[generated])
            rtis,rtcs=self.role_interfaces(role,self.roles[role]["const_eval"])
            sources=self.role_sources(role,ga)
            g.exact(ga,[self.compiler,"shims","--crate-name",stem,"--threads","1","--output",generated,*pairs("--interface",rtis),
                *pairs("--codegen-interface",rtcs),self.roles[role]["root"]],[self.compiler,*sources,*rtis,*rtcs],MALLOC)
            require(gi in g.inputs(makers[0]),"Rust shim detached from actual source generation")
            actual_shims[crate]=g.paths[matches[0]]
            self.role_record(ga,gi); self.role_record(makers[0],matches[0])
        require({g.paths[i] for i in present if "_shims_crate" in g.paths[i] and g.paths[i].endswith(".rlib")}==set(actual_shims.values()),"unexpected foreign shim archive")
        ancestors,stack=set(),list(present)
        while stack:
            ident=stack.pop()
            if ident in ancestors:
                continue
            ancestors.add(ident)
            makers=g.makers.get(ident,[])
            require(len(makers)<=1,"competing selected image prerequisite")
            if makers:
                stack.extend(g.inputs(makers[0]))
        archives=[]
        prefix=self.directory+"/external/fang_openssl_backend+/dist/lib/"
        for item in (prefix+"libfang_openssl35_ssl.a",prefix+"libfang_openssl35_crypto.a"):
            ids=g.ids.get(item,[])
            if not any(i in ancestors for i in ids):
                continue
            require(len(ids)==1 and ids[0] in ancestors and not g.kinds[ids[0]],"wrong selected private archive artifact")
            maker=g.makers.get(ids[0],[])
            require(len(maker)==1 and g.owner(maker[0])=="@@fang_openssl_backend+//:build_private_provider" and maker[0]["mnemonic"]=="Genrule","wrong selected private archive producer")
            self.role_record(maker[0],ids[0]); archives.append(item)
        require({g.paths[i] for i in ancestors if "libfang_openssl35_" in g.paths[i] and g.paths[i].endswith(".a")}==set(archives),"unexpected selected private-provider archive")
        self.role_record(writer,rid); self.role_record(a,iid)
        self.images[target]={"image":path,"root":root,"imports":imports,"shims":actual_shims,"provider_archives":archives,
            "rust_argument_shape":argument_shape}
        return path

    def verdict_for(self,target):
        g,role=self.graph,target+".crate"
        imports=self.link_objects(target)
        image=self.image(target,imports)
        output=self.directory+"/"+target+".verdict"
        ledger,cache=output+".axioms",output+".cache"
        a,i=g.product(output,"//:"+target,"RattleVerdict",[output,ledger,cache],trees=[cache])
        hashfile,checked,roots,sources=self.logic[True]
        selected=self.dependencies(role)+[role]
        bodies=[self.out(x,".rtb") for x in selected]
        proofs=[self.out(x,".theorem" if self.roles[x]["standard"] else ".linked-theorem" if x==ROOT+".tests" else ".typing") for x in selected]
        g.exact(a,[self.compiler,"verdict","--crate-name",target,"--output",output,"--threads","12",*pairs("--axiom",AXIOMS),
            "--logic-hashes",hashfile,*pairs("--logic",roots),"--checked-logic",checked,"--image",image,"--no-fallback","--foreign-stack","524288",
            *pairs("--bodies",bodies),*proofs],{self.compiler,hashfile,checked,*sources,image,*bodies,*proofs},MALLOC)
        self.role_record(a,i)
        publish=output.removesuffix(".verdict")
        maker,pid=g.product(publish,"//:"+target,"RattlePublish",[publish])
        require(int(maker["targetId"])==int(a["targetId"]),"wrong configured publisher owner")
        g.exact(maker,["/bin/bash","-c",'cp "$1" "$2"',"",output,publish],[output],{})
        self.role_record(maker,pid)

    def run(self):
        self.bind_tools(); self.register_roles(); self.complete_roles()
        for target in TARGETS[self.mode]:
            self.verdict_for(target)
        if self.mode=="native":
            self.graph.source(RATTLE+"/bazel/run_tests.sh")
            path=self.directory+"/session_store_test.sh"
            a,i=self.graph.product(path,"//:session_store_test","FileWrite",[path])
            require(not self.graph.inputs(a),"unexpected test launcher input")
            self.role_record(a,i)
        owners={r["owner"] for r in self.roles.values() if not r["standard"]}
        for action in self.graph.actions:
            if self.graph.owner(action) in owners and action["mnemonic"] in ("RattleInterface","RattleBodies","RattleTestList","RattleContracts","RattleTheorem","RattleTyping"):
                require(all(self.graph.paths[int(i)] in self.checked for i in action["outputIds"]),"unbound selected proof or compiler action")
        expected=sorted(self.directory+"/"+x+".verdict" for x in TARGETS[self.mode])
        observed=sorted(self.graph.paths[int(i)] for a in self.graph.actions if a["mnemonic"]=="RattleVerdict" for i in a["outputIds"] if self.graph.paths[int(i)].endswith(".verdict"))
        require(observed==expected,"wrong complete conditional verdict inventory")
        return {"mode":self.mode,"directory":self.directory,"records":self.records,"verdicts":expected,
                "images":self.images,"axioms":list(AXIOMS),"native_names":list(TEST_NAMES) if self.mode=="native" else []}

def checked(value,mode):
    return Checker(value,mode).run()

def negative_body(value,name):
    require(name in NEGATIVES,"unknown exact negative fixture")
    c=Checker(value,"consumer")
    report=c.run()
    role,root="negative_"+name,"negative/"+name+".rt"
    c.register(role,"//:"+role,"",root,CONSUMER_DEPS,(root,))
    c.roles[role].update(specs=(),const_eval=False)
    c.compile_role(role,"bodies")
    output=c.out(role,".rtb")
    artifact=c.graph.id(output)
    a=c.graph.makers[artifact][0]
    rtis,rtcs=c.role_interfaces(role,True)
    return {"graph":report,"body":c.graph.record(a,artifact),"words":c.graph.args(a),
            "inputs":[c.compiler,root,*rtis,*rtcs],"outputs":[output,c.out(role,".rtg")]}


def controls(value,mode,baseline):
    d=baseline["directory"]; lib=d+"/"+(ROOT if mode=="native" else "external/"+ROOT+"+/"+ROOT)
    source="" if mode=="native" else "external/"+ROOT+"+/"
    target=TARGETS[mode][0]; verdict=d+"/"+target+".verdict"; pub=verdict.removesuffix(".verdict")
    pg=d+"/external/fang_postgres+/fang_postgres"; api=d+"/external/fang_api_auth+/fang_api_auth"
    tls=d+"/external/fang_tls_openssl+/fang_tls_openssl"; compiler=d+"/"+RATTLE+"/rattle"; result=[]
    CMD="wrong exact ordered action command"; IN="wrong complete action input closure"
    FAMILY="wrong complete output family"; KIND="wrong selected product artifact kind"
    def check(name,path,edit,reason):
        raw=copy.deepcopy(value); g=Graph(raw); a=g.makers[g.id(path)][0]
        edit(raw,g,a); require(raw!=value,"graph control made no change")
        try:
            checked(raw,mode)
        except AssertionError as error:
            require(str(error)==reason,"wrong graph control category: "+name)
            result.append(name)
        else:
            raise AssertionError("corrupt actual graph accepted: "+name)
    def inputs(remove=(),add=()):
        def edit(raw,g,a):
            got=g.inputs(a); removed={g.id(x) for x in remove}; added={g.id(x) for x in add}
            require(removed<=got and not added.intersection(got),"wrong input corruption anchor")
            number=max(g.deps,default=0)+1
            raw["depSetOfFiles"].append({"id":str(number),"directArtifactIds":[str(x) for x in sorted((got-removed)|added)]})
            a["inputDepSetIds"]=[str(number)]
        return edit
    def argv(transform,remove=()):
        def edit(raw,g,a):
            old=g.args(a); changed=transform(list(old))
            require(old!=changed,"wrong command corruption anchor")
            a["arguments"],a["paramFiles"]=changed,[]
            if remove:
                inputs(remove=remove)(raw,g,a)
        return edit
    def drop(flag,word,remove=()):
        def change(words):
            found=[i for i in range(len(words)-1) if words[i:i+2]==[flag,word]]
            require(len(found)==1,"wrong selected flag corruption anchor")
            i=found[0]; return words[:i]+words[i+2:]
        return argv(change,remove)
    def kind(path,v):
        def edit(raw,g,a):
            i=g.id(path); require(g.kinds[i]!=v,"wrong artifact kind corruption anchor")
            rows=[row for row in raw["artifacts"] if int(row["id"])==i]
            require(len(rows)==1,"wrong kind row"); rows[0]["isTreeArtifact"]=v
        return edit
    def output(path):
        def edit(raw,g,a):
            i=g.id(path); require([int(x) for x in a["outputIds"]].count(i)==1,"wrong output corruption anchor")
            a["outputIds"]=[x for x in a["outputIds"] if int(x)!=i]
        return edit
    for suffix in (".rti",".rtb",".contracts",".theorem"):
        for leaf in ("src/lib.rt","src/policy.rt","src/postgres.rt","src/tests.rt"):
            check("source-"+suffix+"-"+leaf,lib+suffix,inputs(remove=(source+leaf,)),IN)
    for side in (".below",".records",".layouts",".cache"):
        check("contract-output"+side,lib+".contracts",output(lib+".contracts"+side),FAMILY)
    check("contract-cache-kind",lib+".contracts",kind(lib+".contracts.cache",False),KIND)
    check("source-kind",lib+".rti",kind(source+"src/policy.rt",True),"wrong selected source artifact kind")
    check("typing-theorem",lib+".typing",inputs(remove=(lib+".theorem",)),IN)
    check("typing-transitive-layout",lib+".typing",inputs(remove=(tls+".contracts.layouts",)),IN)
    check("store-proof",lib+".theorem",drop("--antt","Lib.antt="+source+"proofs/Lib.antt",(source+"proofs/Lib.antt",)),CMD)
    rtc=d+"/"+RATTLE+"/library/std/std.rtc"
    check("pg-consteval",pg+".contracts",drop("--codegen-interface",rtc,(rtc,)),CMD)
    for name,role,flag,word,path in (
        ("pg-spec",pg+".contracts","--antt","Lib.antt","external/fang_postgres+/specs/Lib.antt"),
        ("pg-invariant",pg+".theorem","--antt","Invariants.antt","external/fang_postgres+/proofs/Invariants.antt"),
        ("api-spec",api+".contracts","--antt","Lib.antt","external/fang_api_auth+/specs/Lib.antt"),
        ("api-test-spec",api+".tests.theorem","--spec","Lib.antt","external/fang_api_auth+/specs/Lib.antt")):
        check(name,role,drop(flag,word+"="+path,(path,)),CMD)
    check("pg-typing",pg+".typing",inputs(remove=(pg+".theorem",)),IN)
    check("compiler-extra-input",compiler,inputs(add=(source+"src/lib.rt",)),IN)
    check("compiler-early-exit",compiler,argv(lambda w:w[:2]+["exit 0; "+w[2]]),CMD)
    for label in ("checked_logic","checked_linux_logic"):
        check("logic-extra-tail-"+label,d+"/"+RATTLE+"/bazel/"+label,argv(lambda w:w[:2]+[w[2]+"\ntrue"]+w[3:]),CMD)
    check("verdict-no-fallback",verdict,argv(lambda w:[x for x in w if x!="--no-fallback"]),CMD)
    check("verdict-missing-axiom",verdict,drop("--axiom",AXIOMS[0]),CMD)
    check("verdict-extra-axiom",verdict,argv(lambda w:w+["--axiom","synthetic"]),CMD)
    check("verdict-foreign-stack",verdict,argv(lambda w:["524289" if x=="524288" else x for x in w]),CMD)
    check("verdict-image",verdict,inputs(remove=(baseline["images"][target]["image"],)),IN)
    check("verdict-pg-typing",verdict,inputs(remove=(pg+".typing",)),IN)
    check("verdict-pg-bodies",verdict,inputs(remove=(pg+".rtb",)),IN)
    check("verdict-ledger",verdict,output(verdict+".axioms"),FAMILY)
    check("verdict-ledger-kind",verdict,kind(verdict+".axioms",True),KIND)
    check("verdict-cache-kind",verdict,kind(verdict+".cache",False),KIND)
    check("publisher-detached",pub,inputs(remove=(verdict,)),IN)
    check("publisher-extra-input",pub,inputs(add=(pg+".rtb",)),IN)
    check("publisher-early-exit",pub,argv(lambda w:w[:2]+["exit 0; "+w[2]]+w[3:]),CMD)
    image=baseline["images"][target]
    check("image-root",image["image"],inputs(remove=(image["root"],)),"detached image root or imports")
    check("image-imports",image["image"],inputs(remove=(image["imports"],)),"detached image root or imports")
    check("image-tls-archive",image["image"],inputs(remove=(image["shims"]["fang_tls_openssl_shims_crate"],)),"missing exact selected foreign shim archive")
    check("imports-root-object",image["imports"],inputs(remove=(d+"/"+target+".crate.rts",)),IN)
    def replace_one(words,old,new):
        require(words.count(old)==1,"wrong selected image argument corruption anchor")
        slot=words.index(old)
        return words[:slot]+new+words[slot+1:]
    # Corrupt each actual selected Rustc image, not a synthetic command.
    # Retain exact root/import/shim input controls above.
    for image_target in TARGETS[mode]:
        selected=baseline["images"][image_target]
        image_path,image_root=selected["image"],selected["root"]
        crate_name="--crate-name="+image_target+"_image"
        crate_type="--crate-type=bin"
        ROOT_ARG="wrong selected Rust image root argument"
        NAME_ARG="wrong selected Rust image crate name"
        TYPE_ARG="wrong selected Rust image crate type"
        ORDER_ARG="wrong selected Rust image argument ordering"
        prefix="rust-image-"+image_target+"-"
        check(prefix+"root-missing",image_path,argv(lambda w:replace_one(w,image_root,[])),ROOT_ARG)
        check(prefix+"root-wrong",image_path,argv(lambda w:replace_one(w,image_root,["decoy.rs"])),ROOT_ARG)
        check(prefix+"root-duplicate",image_path,argv(lambda w:replace_one(w,image_root,[image_root,image_root])),ROOT_ARG)
        check(prefix+"name-missing",image_path,argv(lambda w:replace_one(w,crate_name,[])),NAME_ARG)
        check(prefix+"name-wrong",image_path,argv(lambda w:replace_one(w,crate_name,["--crate-name=decoy"])),NAME_ARG)
        check(prefix+"name-duplicate",image_path,argv(lambda w:replace_one(w,crate_name,[crate_name,crate_name])),NAME_ARG)
        check(prefix+"name-separated",image_path,argv(lambda w:replace_one(w,crate_name,["--crate-name",image_target+"_image"])),NAME_ARG)
        check(prefix+"name-mixed",image_path,argv(lambda w:replace_one(w,crate_name,[crate_name,"--crate-name",image_target+"_image"])),NAME_ARG)
        check(prefix+"type-missing",image_path,argv(lambda w:replace_one(w,crate_type,[])),TYPE_ARG)
        check(prefix+"type-wrong",image_path,argv(lambda w:replace_one(w,crate_type,["--crate-type=rlib"])),TYPE_ARG)
        check(prefix+"type-duplicate",image_path,argv(lambda w:replace_one(w,crate_type,[crate_type,crate_type])),TYPE_ARG)
        check(prefix+"type-separated",image_path,argv(lambda w:replace_one(w,crate_type,["--crate-type","bin"])),TYPE_ARG)
        check(prefix+"wrong-order",image_path,argv(lambda w:replace_one(replace_one(w,crate_name,[]),image_root,[crate_name,image_root])),ORDER_ARG)
    if mode=="native":
        tested=lib+".tests"
        check("native-list-source",tested+".test-list",inputs(remove=("src/tests.rt",)),IN)
        check("native-list-kind",tested+".test-list",kind(tested+".test-list",True),KIND)
        check("native-linked-records",tested+".linked-theorem",inputs(remove=(tested+".contracts.records",)),IN)
        check("native-verdict-linked",verdict,inputs(remove=(tested+".linked-theorem",)),IN)
        second=d+"/"+NATIVE[1]+".verdict"
        check("native-io-publisher",second.removesuffix(".verdict"),inputs(remove=(second,)),IN)
        check("native-io-ledger",second,output(second+".axioms"),FAMILY)
    else:
        check("consumer-store-typing",verdict,inputs(remove=(lib+".typing",)),IN)
        check("consumer-test-theorem-source",lib+".tests.theorem",inputs(remove=(source+"src/tests.rt",)),IN)
    equivalent=copy.deepcopy(value)
    for field in ("actions","depSetOfFiles","artifacts","pathFragments","targets"):
        equivalent[field].reverse()
    require(checked(equivalent,mode)==baseline,"equivalent graph record order changed admission")
    require(len(result)==len(set(result))==(84 if mode=="native" else 67),"wrong actual graph control inventory")
    return result

def negative_controls(value,name,accepted):
    output=accepted["outputs"][0]
    result=[]
    def refused(label,edit,reason):
        raw=copy.deepcopy(value); g=Graph(raw); a=g.makers[g.id(output)][0]
        edit(raw,g,a); require(raw!=value,"negative graph control no-op")
        try:
            negative_body(raw,name)
        except AssertionError as error:
            require(str(error)==reason,"wrong negative graph refusal"); result.append(label)
        else:
            raise AssertionError("corrupt negative graph accepted")
    def remove(path):
        def edit(raw,g,a):
            have=g.inputs(a); require(g.id(path) in have,"missing negative input anchor")
            n=max(g.deps,default=0)+1
            raw["depSetOfFiles"].append({"id":str(n),"directArtifactIds":[str(x) for x in sorted(have-{g.id(path)})]})
            a["inputDepSetIds"]=[str(n)]
        return edit
    for label,path in (("source","negative/"+name+".rt"),("compiler",accepted["inputs"][0]),("codegen",accepted["inputs"][-1])):
        refused(label,remove(path),"wrong complete action input closure")
    refused("root",lambda raw,g,a:a.update(arguments=g.args(a)[:-1]+["src/main.rt"],paramFiles=[]),"wrong exact ordered action command")
    equivalent=copy.deepcopy(value)
    for field in ("actions","depSetOfFiles","artifacts","pathFragments","targets"):
        equivalent[field].reverse()
    require(negative_body(equivalent,name)==accepted,"equivalent negative compiler graph turned invalid")
    return result
