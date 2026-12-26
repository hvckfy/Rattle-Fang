"""Hosted finite classifier/parser/source-graph controls; not actual trace evidence."""
import copy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parent))
import decoder_preflight as d

def payload(raw):
    return {"bytes":len(raw),"sha256":hashlib.sha256(raw).hexdigest()}

def evidence():
    return {"eof":True,"natural_exit":0,"guard_reason":None,"guard_terminated_child":False,
            "observed_ns":10,"stdout":payload(b"synthetic parsed"),"stderr":payload(b""),
            "model":{"events":5,"syncs":2,"markers":3,"reason":None}}

def row(value):
    stage,reason=d.classify(value)
    return {"status":"admitted" if stage=="complete" else "refused",
            "stage":stage,"reason":reason,"decoder":value}

def event(kind,t,detail,g=-1):
    return f"M=0 P=0 G={g} {kind} Time={t} {detail}"

LINES=[
    event("Sync",1,"N=1"),
    event("Log",2,'Task=0 Category="fang-decoder-preflight" Message="begin"',1),
    event("Log",3,'Task=0 Category="fang-decoder-preflight" Message="worker"',2),
    event("Log",4,'Task=0 Category="fang-decoder-preflight" Message="end"',1),
    event("Sync",5,"N=2"),
]

def model(lines):
    m=d.SmokeModel()
    for line in lines:m.line(line)
    return m.finish()

class DecoderControls(unittest.TestCase):
    def test_exact_good_and_natural_failure_precedence(self):
        self.assertEqual(d.validate_decoder(row(evidence()))["status"],"admitted")
        cases=[
            ({"stderr":payload(b"fixed unrelated stderr")},("decoder","stderr")),
            ({"natural_exit":1},("decoder","exit")),
            ({"natural_exit":-9},("decoder","exit")),
            ({"stderr":None},("decoder","stderr-unavailable")),
            ({"eof":False,"natural_exit":None},("decoder","incomplete")),
            ({"stdout":payload(b"")},("decoder","empty-output")),
            ({"guard_reason":"timeout","guard_terminated_child":True,"natural_exit":None,"eof":False},("decoder","timeout")),
            ({"guard_reason":"timeout","natural_exit":0,"observed_ns":d.DECODE_LIMIT_NS},("decoder","timeout")),
            ({"guard_reason":"timeout","natural_exit":-9,"observed_ns":d.DECODE_LIMIT_NS+1},("decoder","timeout")),
            ({"guard_reason":"spawn","natural_exit":None,"eof":False},("decoder","spawn")),
            ({"guard_reason":"utf8","natural_exit":None,"eof":False,"guard_terminated_child":True},("decoder","utf8")),
            ({"guard_reason":"line-cap","natural_exit":None,"eof":False,"guard_terminated_child":True},("decoder","line-cap")),
            ({"guard_reason":"output-cap","natural_exit":None,"eof":False,"guard_terminated_child":True},("decoder","output-cap")),
            ({"guard_reason":"trailing-line","natural_exit":None},("decoder","trailing-line")),
            ({"model":{"events":3,"syncs":1,"markers":2,"reason":"marker"}},("model","marker")),
            ({"model":{"events":3,"syncs":1,"markers":2,"reason":"header"},"stderr":payload(b"bad")},("decoder","stderr")),
            ({"model":{"events":5,"syncs":2,"markers":2,"reason":None}},("model","incomplete-marker-roster")),
        ]
        for delta,expected in cases:
            altered=evidence()|delta
            with self.subTest(expected=expected):
                self.assertEqual(d.classify(altered),expected)
                self.assertEqual(d.validate_decoder(row(altered))["status"],"refused")

    def test_refused_receipt_cannot_be_forged_admitted(self):
        cases=[]
        for changes in ({"stderr":payload(b"x")},{"natural_exit":1},{"model":{"events":5,"syncs":2,"markers":2,"reason":None}}):
            cases.append(row(evidence()|changes)|{"status":"admitted","stage":"complete","reason":"decoder-smoke-admitted"})
        for changes in ({"guard_terminated_child":True},{"guard_reason":"unknown"},
                        {"guard_reason":"timeout","natural_exit":0},
                        {"guard_reason":"timeout","natural_exit":0,"eof":False,"observed_ns":d.DECODE_LIMIT_NS},
                        {"guard_reason":"timeout","natural_exit":-9,"guard_terminated_child":True,"observed_ns":d.DECODE_LIMIT_NS},
                        {"observed_ns":d.DECODE_LIMIT_NS},
                        {"observed_ns":d.DECODE_LIMIT_NS+1},
                        {"observed_ns":-1},
                        {"observed_ns":True},
                        {"observed_ns":2**63},
                        {"stdout":{"bytes":-1,"sha256":d.EMPTY_SHA}},
                        {"stdout":{"bytes":0,"sha256":"0"*64}},
                        {"model":{"events":3,"syncs":4,"markers":3,"reason":None}},
                        {"model":{"events":3,"syncs":2,"markers":3,"reason":None}},
                        {"model":{"events":5,"syncs":2,"markers":3,"reason":"raw text unexpected"}}):
            cases.append({"status":"admitted","stage":"complete","reason":"decoder-smoke-admitted","decoder":evidence()|changes})
        for altered in cases:
            with self.assertRaises((d.Refused,TypeError,KeyError)):
                d.validate_decoder(altered)

    def test_absolute_deadline_has_no_eof_or_wait_grace(self):
        class Process:
            def __init__(self,status,expires=False):
                self.status=status;self.expires=expires;self.waits=[];self.polls=0
            def poll(self):
                self.polls+=1;return self.status
            def wait(self,timeout):
                self.waits.append(timeout)
                if self.expires:raise d.subprocess.TimeoutExpired("synthetic",timeout)
                return self.status
        start=10;deadline=start+d.DECODE_LIMIT_NS
        cases=[
            (deadline-100,deadline-1,0,False,(0,d.DECODE_LIMIT_NS-1,None),1,0),
            (deadline-100,deadline,0,False,(0,d.DECODE_LIMIT_NS,"timeout"),1,0),
            (deadline-100,deadline+1,0,False,(0,d.DECODE_LIMIT_NS+1,"timeout"),1,0),
            (deadline-100,deadline+1,7,False,(7,d.DECODE_LIMIT_NS+1,"timeout"),1,0),
            (deadline,deadline,0,False,(0,d.DECODE_LIMIT_NS,"timeout"),0,1),
            (deadline+1,deadline+2,None,False,(None,d.DECODE_LIMIT_NS+2,"timeout"),0,1),
            (deadline-100,deadline,None,True,(None,d.DECODE_LIMIT_NS,"timeout"),1,0),
        ]
        for before,after,status,expires,expected,waits,polls in cases:
            with self.subTest(before=before,after=after,status=status,expires=expires):
                p=Process(status,expires);clock=iter((before,after))
                self.assertEqual(d.await_natural_exit(p,start,deadline,lambda:next(clock)),expected)
                self.assertEqual(len(p.waits),waits)
                self.assertEqual(p.polls,polls)
                if waits:self.assertEqual(p.waits,[(deadline-before)/1_000_000_000])

    def test_synthetic_trace_model_marker_chain(self):
        self.assertEqual(model(LINES),{"events":5,"syncs":2,"markers":3,"reason":None})
        alternatives=[
            (LINES[1:],"sync"),
            (LINES[:-1],"incomplete-marker-roster"),
            ([*LINES[:-1],event("Sync",5,"N=4")],"sync"),
            ([LINES[0],LINES[2],LINES[1],*LINES[3:]],"marker"),
            ([*LINES[:2],event("Log",3,'Task=0 Category="fang-decoder-preflight" Message="worker"',1),*LINES[3:]],"incomplete-marker-roster"),
            ([*LINES[:3],event("Log",4,'Task=0 Category="fang-decoder-preflight" Message="end"',2),LINES[-1]],"incomplete-marker-roster"),
            ([*LINES[:2],event("Log",3,'Task=1 Category="fang-decoder-preflight" Message="worker"',2),*LINES[3:]],"marker"),
            ([*LINES[:2],event("Unknown",3,"X"),*LINES[3:]],"kind"),
            ([*LINES[:2],event("Log",2,'Task=0 Category="fang-decoder-preflight" Message="worker"',2),*LINES[3:]],"time"),
            ([*LINES[:2],"not a legal header",*LINES[3:]],"header"),
            ([*LINES[:-1],event("Metric",5,"X"),event("Sync",6,"N=2"),event("Metric",7,"X")],"incomplete-marker-roster"),
        ]
        for altered,reason in alternatives:
            self.assertEqual(model(altered)["reason"],reason)

    def test_standard_only_graph_exact_closure(self):
        good=[{"ImportPath":name,"Standard":True,"Imports":[]} for name in sorted(d.IMPORTS)]
        good.append({"ImportPath":"command-line-arguments","Name":"main","Imports":sorted(d.IMPORTS)})
        def encoded(rows):return "\n".join(json.dumps(x) for x in rows).encode()
        self.assertEqual(len(d.graph_records(encoded(good))),len(good))
        for bad in (good[:-1],good+[good[0]],good+[{"ImportPath":"extra","Standard":True}],
                    [good[0]|{"Standard":False},*good[1:]],
                    [good[0]|{"Module":{"Path":"external"}},*good[1:]],
                    [good[0]|{"Imports":["missing"]},*good[1:]],
                    [good[0]|{"CgoFiles":["foreign.c"]},*good[1:]],
                    [*good[:-1],good[-1]|{"Imports":sorted(d.IMPORTS)[:-1]}]):
            with self.assertRaises(d.Refused):d.graph_records(encoded(bad))

    def test_exact_smoke_build_info(self):
        good=b"binary: go1.26.12\n\tpath\tcommand-line-arguments\n\tbuild\t-trimpath=true\n\tbuild\tGOOS=linux\n\tbuild\tGOARCH=amd64\n\tbuild\tGOAMD64=v1\n\tbuild\tCGO_ENABLED=0\n"
        self.assertEqual(d.build_info(good,Path("binary"))["CGO_ENABLED"],"0")
        for bad in (good.replace(b"go1.26.12",b"go1.26.11"),good.replace(b"CGO_ENABLED=0",b"CGO_ENABLED=1"),
                    good+b"\tdep\texternal\tv1.0.0\n",good+b"\tbuild\tGOOS=linux\n",
                    good.replace(b"\tpath\tcommand-line-arguments\n",b""),
                    good+b"\tpath\tcommand-line-arguments\n",
                    good.replace(b"binary: ",b"other: ")):
            with self.assertRaises(d.Refused):d.build_info(bad,Path("binary"))

    def test_final_actual_build_and_graph_binding(self):
        ident={"head":"fixed-test"};tool=payload(b"tool");source=payload(b"source");image=payload(b"image")
        graph_id=payload(b"graph-receipt")
        packages=[{"package":name,"standard":True,"imports":[]} for name in sorted(d.IMPORTS)]
        packages.append({"package":"command-line-arguments","standard":False,"imports":sorted(d.IMPORTS)})
        packages.sort(key=lambda p:p["package"])
        graph={"schema":d.SCHEMA,"identity":ident,"root":"command-line-arguments",
               "standard_only_dependencies":True,"packages":packages,"raw_list":payload(b"raw-list")}
        build={"schema":d.SCHEMA,"identity":ident,"status":"prepared","go_version":d.GO_VERSION,
               "tool":tool,"source":source,"image":image,"build":d.BUILD_INFO,"graph":graph_id,
               "no_http_or_benchmark":True}
        report={"schema":d.SCHEMA,"identity":ident,"actual_tool":tool,"image":image}
        d.validate_build_binding(ident,tool,source,image,graph,graph_id,build,report)
        cases=[
            ("tool",payload(b"other-tool")),("source",payload(b"other-source")),
            ("image",payload(b"other-image")),("graph_id",payload(b"other-graph")),
            ("graph",graph|{"schema":"wrong"}),("graph",graph|{"identity":{"head":"wrong"}}),
            ("graph",graph|{"root":"wrong"}),("graph",graph|{"standard_only_dependencies":False}),
            ("graph",graph|{"raw_list":{"bytes":0,"sha256":d.EMPTY_SHA}}),
            ("graph",graph|{"packages":[*packages,packages[0]]}),
            ("graph",graph|{"packages":list(reversed(packages))}),
            ("graph",graph|{"packages":[p for p in packages if p["package"]!="command-line-arguments"]}),
            ("build",build|{"schema":"wrong"}),("build",build|{"identity":{"head":"wrong"}}),
            ("build",build|{"status":"wrong"}),("build",build|{"go_version":"go1.26.11"}),
            ("build",build|{"tool":payload(b"wrong")}),("build",build|{"source":payload(b"wrong")}),
            ("build",build|{"image":payload(b"wrong")}),("build",build|{"graph":payload(b"wrong")}),
            ("build",build|{"build":d.BUILD_INFO|{"CGO_ENABLED":"1"}}),
            ("build",build|{"no_http_or_benchmark":False}),
            ("report",report|{"schema":"wrong"}),("report",report|{"identity":{"head":"wrong"}}),
            ("report",report|{"actual_tool":payload(b"wrong")}),("report",report|{"image":payload(b"wrong")}),
        ]
        args={"ident":ident,"tool":tool,"source":source,"image":image,
              "graph":graph,"graph_id":graph_id,"build":build,"report":report}
        for key,value in cases:
            with self.subTest(field=key):
                with self.assertRaises(d.Refused):
                    d.validate_build_binding(**(args|{key:value}))

    def test_final_private_build_absence_rejects_dangling_symlink(self):
        with tempfile.TemporaryDirectory(prefix="decoder-private-controls-") as directory:
            p=Path(directory)/"build-private"
            self.assertTrue(d.absent(p))
            p.mkdir()
            self.assertFalse(d.absent(p))
            p.rmdir()
            p.symlink_to(Path(directory)/"absent-target",target_is_directory=True)
            self.assertFalse(d.absent(p))
            p.unlink()
            self.assertTrue(d.absent(p))

if __name__=="__main__":
    unittest.main()
