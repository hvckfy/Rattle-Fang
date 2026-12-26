"""Single-image exact adaptive radix crossover research. Never merge."""
import argparse
import math
import os
from pathlib import Path
import re
import statistics
import sys
import time

if not sys.flags.isolated or not sys.dont_write_bytecode:
    raise SystemExit("use python3 -I -B")
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import check
import driver as physical

ARMS=("indexed-1","indexed-2","indexed-3","indexed-4")
SQUARE=((0,1,3,2),(1,2,0,3),(2,3,1,0),(3,0,2,1))
COUNTS=(8,16,32,49,50)
GEOMETRIES=("shared","wide")
CORE=("literal","param","wild","404","405","first","last")
LAYOUTS=("flat","mounted")
MAIN=tuple((n,g,c) for n in COUNTS for g in GEOMETRIES for c in CORE)
SMALL=tuple((2,"historical",c) for c in CORE)
FALLBACK=((65,"fallback","pending"),(257,"fallback","visit"))
SETUPS=tuple((n,g,l,m) for n in COUNTS for g in GEOMETRIES for l in LAYOUTS for m in ("register-only","build"))
LIMITS={"measure":10,"setup":5,"wire":60}
EXPECTED=482
def require(value):physical.require(value,"fixed exact crossover evidence refused")

def configure_physical():
    # The previously independently raw-replayed physical/graph/phase helpers
    # are unchanged byte-for-byte; only the private experiment parameters
    # bind the single indexed ELF and its prospectively shorter time caps.
    physical.PARENTS={"indexed":check.ROSTER_INDEXED}
    physical.LIMITS=LIMITS.copy()

def arm_order(i):
    return [ARMS[j] for j in SQUARE[i%4]]

def policy(arm,scope):
    require(arm in ARMS and scope in ("main","small","fallback"))
    first=arm in (ARMS[0],ARMS[2])
    return ("default" if first else "scan") if scope=="small" else ("scan" if first else "index")

def cell_name(cell):return f"{cell[0]}-{cell[1]}-{cell[2]}"

def schedule():
    rows=[]
    for scope in ("main","small","fallback"):
        for arm in ARMS[:2]:
            selected=policy(arm,scope)
            rows.append({"kind":"wire","scope":scope,"key":scope,"arm":arm,"test":check.CROSS_WIRE,
                         "flags":{"FANG_CROSS_WIRE":"1","FANG_CROSS_SCOPE":scope,"FANG_CROSS_POLICY":selected}})
    for scope,cells in (("main",MAIN),("small",SMALL),("fallback",FALLBACK)):
        for i,cell in enumerate(cells):
            n,geometry,case=cell
            for arm in arm_order(i):
                selected=policy(arm,scope)
                flags={"FANG_CROSS_POLICY":selected,"FANG_CROSS_CASE":case}
                if scope=="fallback":
                    flags["FANG_CROSS_FALLBACK"]="1"
                    test=check.CROSS_FALLBACK
                else:
                    flags.update(FANG_CROSS_BENCH="1",FANG_CROSS_COUNT=str(n),FANG_CROSS_GEOMETRY=geometry)
                    test=check.CROSS_TIMING
                rows.append({"kind":"measure","scope":scope,"key":cell_name(cell),"arm":arm,"test":test,"flags":flags})
    for i,(n,geometry,layout,stage) in enumerate(SETUPS):
        for arm in arm_order(i):
            selected=policy(arm,"main")
            rows.append({"kind":"setup","scope":"main","key":f"{n}-{geometry}-{layout}-{stage}",
                         "arm":arm,"test":check.CROSS_SETUP,
                         "flags":{"FANG_CROSS_SETUP":"1","FANG_CROSS_COUNT":str(n),"FANG_CROSS_GEOMETRY":geometry,
                                  "FANG_CROSS_LAYOUT":layout,"FANG_CROSS_POLICY":selected,"FANG_CROSS_SETUP_MODE":stage}})
    require(len(rows)==EXPECTED and len({(x["kind"],x["key"],x["arm"]) for x in rows})==EXPECTED)
    return rows

def wire_keys(scope):
    if scope=="main":return [(n,g,c,l) for n in COUNTS for g in GEOMETRIES for c in check.CASES for l in LAYOUTS]
    if scope=="small":return [(n,g,c,l) for n,g,c in SMALL for l in LAYOUTS]
    if scope=="fallback":return [(n,g,c,l) for n,g,c in FALLBACK for l in LAYOUTS]
    raise ValueError("invalid scope")

def case_status(case):
    if case in ("pending","visit"):return 200
    return check.CASES[case][0]

def valid_id(count,geo,case,ident):
    if case in ("pending","visit"):return ident==1
    if case=="first" or case=="last":return 1<=ident<=count if geo=="historical" else ident==1 or 5<=ident<=count
    if geo=="historical":return ident==check.CASES[case][1]
    expected={"literal":1,"param":2,"wild":3,"404":0,"405":0,"reader":1,"reader-other":1,
              "callback-error":1,"logged":1,"logged-miss":0,"preflight":0,"preflight-miss":0}
    return ident==expected[case]

def exact_request(count,geo,case,ident):
    require(valid_id(count,geo,case,ident))
    method="DELETE" if case=="405" else "OPTIONS" if case in ("preflight","preflight-miss") else "GET"
    if geo=="fallback":
        path="/api/"+("branches"+"/a"*32 if case=="pending" else "visit"+"/a"*256)+"/a/end"
    elif geo=="historical":
        path=("/api/item/"+str(ident)) if case in ("first","last") else {
            "literal":"/api/focus/fixed","param":"/api/focus/raw%2Fvalue","wild":"/api/focus/raw/a",
            "404":"/api/absent","405":"/api/focus/raw"}[case]
    elif case in ("404","logged-miss","preflight-miss"):
        path="/api/absent"
    else:
        group=(0 if ident==1 else ident) if case in ("first","last") else 0
        prefix="/api/service/"+str(group) if geo=="shared" else "/api/"+str(group)+"/service"
        tail="/fixed" if case in ("literal","first","last","logged","reader-other","preflight") else (
            "/raw%2Fvalue" if case in ("param","reader","callback-error") else "/raw/a" if case=="wild" else "/raw")
        path=prefix+tail
    wire=f"{method} {path}?q=x HTTP/1.1\r\nHost:x\r\n".encode()
    if case in ("preflight","preflight-miss"):
        wire+=b"Origin: https://example.test\r\nAccess-Control-Request-Method: GET\r\n"
    return wire+b"\r\n"

def exact_response(response,case,ident):
    status=case_status(case)
    require(response.startswith(b"HTTP/1.1 "+str(status).encode()+b" ")
            and b"\r\n\r\n" in response)
    head,body=response.split(b"\r\n\r\n",1)
    if status==200:require(body==ident.to_bytes(2,"big"))
    if status==204:require(body==b"")
    if status==409:require(body==b"selected")
    if status==405:
        allow=[line.split(b":",1)[1].strip() for line in head.split(b"\r\n")[1:]
               if line.lower().startswith(b"allow:")]
        require(allow==[b"GET, POST"])
    if case=="preflight":
        require(any(line.lower().startswith(b"access-control-allow-origin:")
                    and line.split(b":",1)[1].strip()==b"https://example.test"
                    for line in head.split(b"\r\n")[1:]))

def wire_rows(raw,scope,selected):
    lines=raw.decode("ascii",errors="strict").splitlines()
    keys=wire_keys(scope)
    require(len(lines)==len(keys))
    rows={}
    for line,key in zip(lines,keys):
        fields=line.split()
        require(len(fields)==12 and fields[0]=="CROSS_WIRE"
                and (check.decimal(fields[1]),fields[2],fields[3],fields[4])==key
                and fields[5]==selected)
        count,geometry,case,layout=key
        ident,methods,nodes,edges=map(check.decimal,fields[6:10])
        # fields: CROSS_WIRE count geometry case layout policy id methods nodes edges request response
        require(valid_id(count,geometry,case,ident))
        if selected=="index":
            expected_methods=2 if scope=="main" and case in CORE else 1
            require(methods==expected_methods and 0<nodes<=65536 and 0<edges<=65536)
        else: require(methods==nodes==edges==0)
        require(all(re.fullmatch(r"(?:[0-9a-f]{2})+",word) and len(word)<=32768 for word in fields[10:]))
        request,response=map(bytes.fromhex,fields[10:])
        require(request==exact_request(count,geometry,case,ident))
        exact_response(response,case,ident)
        rows[key]={"id":ident,"request_hex":fields[10],"response_hex":fields[11],
                   "logical_index_shape":{"methods":methods,"nodes":nodes,"edges":edges}}
    return rows

def comparable_wire(rows):
    return {k:{x:y for x,y in row.items() if x!="logical_index_shape"} for k,row in rows.items()}

def wire_pair(first,second):
    require(list(first)==list(second) and comparable_wire(first)==comparable_wire(second))
    for keyed in (first,second):
        for (n,g,c,l),row in keyed.items():
            same=keyed[n,g,c,"mounted" if l=="flat" else "flat"]
            require(row==same)

def timing_rows(raw,cell,selected,wire):
    count,geometry,case=cell
    expected=[(rep,layout,kind) for rep in range(6)
              for layout in (LAYOUTS if rep%2==0 else tuple(reversed(LAYOUTS)))
              for kind in ("winner","dispatch")]
    lines=raw.decode("ascii",errors="strict").splitlines()
    require(len(lines)==len(expected))
    rows={}
    status=case_status(case)
    for emission,(line,key) in enumerate(zip(lines,expected)):
        f=line.split();rep,layout,kind=key
        require(len(f)==13 and f[0]=="CROSS_SAMPLE" and check.decimal(f[1])==count
                and f[2:7]==[geometry,case,layout,selected,kind]
                and check.decimal(f[7])==rep)
        ops,warm,nanos,checksum,ident=map(check.decimal,f[8:13])
        planned=(2048 if kind=="winner" else 1024,128) if geometry=="fallback" else (65536 if kind=="winner" else 32768,4096)
        require((ops,warm)==planned and nanos>0 and ident==wire[count,geometry,case,layout]["id"])
        value=ident if kind=="winner" else status*65536+(ident if status==200 else 0)
        require(checksum==ops*value)
        rows[layout,kind,rep]={"elapsed_ns":nanos,"operations":ops,"warmup":warm,"checksum":checksum,"id":ident,"emission":emission}
    return rows

def setup_parse(raw,receipt,key,selected,host):
    n,g,l,m=key.split("-",3)
    return physical.setup_receipt(raw,receipt,int(n),f"{g}-{l}-{selected}",m,host)

def compare_cell(arms,cell,scope):
    keys=list(arms[ARMS[0]])
    require(set(arms)==set(ARMS) and all(list(v)==keys for v in arms.values()))
    results={}
    for layout in LAYOUTS:
        for mode in ("winner","dispatch"):
            absolute={arm:[] for arm in ARMS}
            effects={"second_over_first":[],"first_copies":[],"second_copies":[]}
            for rep in range(6):
                rows=[arms[arm][layout,mode,rep] for arm in ARMS]
                require(len({(r["operations"],r["warmup"],r["checksum"],r["id"]) for r in rows})==1)
                ns=[r["elapsed_ns"]/r["operations"] for r in rows]
                for arm,v in zip(ARMS,ns):absolute[arm].append(v)
                a,b,c,d=map(math.log,ns)
                for name,val in (("second_over_first",(b+d-a-c)/2),("first_copies",c-a),("second_copies",d-b)):
                    effects[name].append(100*math.expm1(val))
            results[layout+":"+mode]={"absolute_ns_per_op_medians":{arm:statistics.median(v) for arm,v in absolute.items()},
                                     "policy_by_arm":{arm:policy(arm,scope) for arm in ARMS},
                                     "descriptive_percent_medians":{k:statistics.median(v) for k,v in effects.items()},
                                     "raw_internal_repetition_percent":effects,
                                     "scope":"same candidate ELF, six internal blocks in four fresh copied processes; not independent confidence intervals"}
    return results

def collect(root):
    output=root/"output"
    host=physical.observed_host()
    data=physical.bind_arms(root,host,False)
    require(set(data)=={"indexed"})
    plan=schedule()
    physical.write_new(output/"host-before.json",host)
    physical.write_new(output/"schedule.json",plan)
    physical.write_new(output/"budget.json",physical.budget(root,plan))
    previous=host["allowed"]
    wires={}
    os.sched_setaffinity(0,set(host["control_cpus"]))
    try:
        for i,item in enumerate(plan):
            # The original cap and reserve are prospective; refuse before
            # any additional process if the complete remaining roster can no longer fit.
            physical.budget(root,plan[i:])
            arm=item["arm"];scope=item["scope"];selected=policy(arm,scope)
            direct=output/"observations"/item["kind"]/item["key"]/arm
            receipt=physical.sample_process(root,data,arm,data["indexed"]["names"][item["test"]],item["flags"],
                direct,host,LIMITS[item["kind"]],setup=item["kind"]=="setup")
            raw=check.read_limited(direct/"stdout.log",4*1024*1024)
            if item["kind"]=="wire":
                rows=wire_rows(raw,scope,selected)
                wires[scope,selected]=rows
                if arm==ARMS[1]:
                    first=policy(ARMS[0],scope)
                    wire_pair(wires[scope,first],rows)
            elif item["kind"]=="measure":
                n,g,c=item["key"].split("-",2)
                timing_rows(raw,(int(n),g,c),selected,wires[scope,selected])
            else:setup_parse(raw,receipt,item["key"],selected,host)
            print(item["kind"],scope,item["key"],selected,arm,"complete",flush=True)
    finally:
        os.sched_setaffinity(0,set(previous))
    physical.write_new(output/"host-after.json",physical.observed_host())

def replay(root):
    output=root/"output"
    before=physical.raw_json(output/"host-before.json");after=physical.raw_json(output/"host-after.json")
    require(before==after==physical.observed_host())
    data=physical.bind_arms(root,before,True)
    require(set(data)=={"indexed"})
    plan=schedule()
    require(physical.raw_json(output/"schedule.json")==plan)
    physical.replay_budget(root,plan)
    intended={(item["kind"],item["key"],item["arm"]) for item in plan}
    found={(p.parent.parent.name,p.parent.name,p.name) for p in (output/"observations").glob("*/*/*") if p.is_dir()}
    require(intended==found and len(intended)==EXPECTED)
    measurements={cell_name(cell):{} for cell in (*MAIN,*SMALL,*FALLBACK)}
    setups={};wires={}
    for item in plan:
        arm=item["arm"];scope=item["scope"];selected=policy(arm,scope)
        direct=output/"observations"/item["kind"]/item["key"]/arm
        receipt,raw=physical.verify_process(direct,data,arm,item["test"],item["flags"],before,LIMITS[item["kind"]])
        if item["kind"]=="wire":
            rows=wire_rows(raw,scope,selected)
            wires[scope,selected]=rows
            if arm==ARMS[1]:wire_pair(wires[scope,policy(ARMS[0],scope)],rows)
        elif item["kind"]=="measure":
            n,g,c=item["key"].split("-",2)
            measurements[item["key"]][arm]=timing_rows(raw,(int(n),g,c),selected,wires[scope,selected])
        else:setups.setdefault(item["key"],{})[arm]=setup_parse(raw,receipt,item["key"],selected,before)
    require(len(wires)==6)
    results={}
    for scope,cells in (("main",MAIN),("small",SMALL),("fallback",FALLBACK)):
        results[scope]={cell_name(c):compare_cell(measurements[cell_name(c)],c,scope) for c in cells}
    setup_results={}
    for key,by_arm in setups.items():
        require(set(by_arm)==set(ARMS))
        setup_results[key]={"raw_by_arm":by_arm,
            "scan_medians":{k:statistics.median(by_arm[a][k] for a in (ARMS[0],ARMS[2])) for k in by_arm[ARMS[0]]},
            "index_medians":{k:statistics.median(by_arm[a][k] for a in (ARMS[1],ARMS[3])) for k in by_arm[ARMS[1]]}}
    logical={}
    for (n,g,c,l),r in wires["main","index"].items():
        if c=="literal":logical[f"{n}-{g}-{l}"]=r["logical_index_shape"]
    physical.write_new(output/"results.json",{"status":"descriptive-crossover-measured-review-required",
        "cells":results,"setup":setup_results,"logical_index_cardinalities_not_bytes":logical,
        "wire_rows_by_scope":{scope:len(wires[scope,policy(ARMS[0],scope)]) for scope in ("main","small","fallback")},
        "wire_equal_by_scope":True,"host":before,"scheduled_processes":len(plan),
        "scope":"same exact private candidate image, forced construction only; default2 vs forced scan in same image, not old-v-new 1% gate; fallback separate; no HTTP performance or production threshold/merge decision"})

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command",choices=("measure","replay"))
    parser.add_argument("--root",type=Path,required=True)
    args=parser.parse_args()
    require(args.root.is_absolute() and args.root.is_dir() and not args.root.is_symlink())
    configure_physical()
    if args.command=="measure":collect(args.root)
    else:replay(args.root)

if __name__=="__main__":main()
