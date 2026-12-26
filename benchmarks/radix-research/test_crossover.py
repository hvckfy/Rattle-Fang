"""Finite hosted-only crossover interpretation and schedule controls."""
import copy
import unittest
import crossover as d

def raw(lines):return ("\n".join(lines)+"\n").encode()

def mock_id(n,g,c):
    if c=="first":return 1
    if c=="last":return n
    if g=="fallback":return 1
    if g=="historical":return d.check.CASES[c][1]
    return {"literal":1,"param":2,"wild":3,"404":0,"405":0,"reader":1,"reader-other":1,
            "callback-error":1,"logged":1,"logged-miss":0,"preflight":0,"preflight-miss":0}[c]

def mock_wire(scope,selected):
    lines=[]
    for n,g,c,l in d.wire_keys(scope):
        ident=mock_id(n,g,c)
        status=d.case_status(c)
        request=d.exact_request(n,g,c,ident)
        response=f"HTTP/1.1 {status} fixture\r\n".encode()
        if status==405:response+=b"Allow: GET, POST\r\n"
        if c=="preflight":response+=b"Access-Control-Allow-Origin: https://example.test\r\n"
        response+=b"\r\n"
        if status==200:response+=ident.to_bytes(2,"big")
        if status==409:response+=b"selected"
        methods=2 if scope=="main" and c in d.CORE else 1
        counts=f"{methods} 5 4" if selected=="index" else "0 0 0"
        lines.append(f"CROSS_WIRE {n} {g} {c} {l} {selected} {ident} {counts} {request.hex()} {response.hex()}")
    return lines

def mock_timing(cell,selected,wire):
    count,g,c=cell;status=d.case_status(c)
    lines=[]
    for rep in range(6):
        for l in d.LAYOUTS if rep%2==0 else tuple(reversed(d.LAYOUTS)):
            ident=wire[count,g,c,l]["id"]
            for kind in ("winner","dispatch"):
                ops,warm=(2048 if kind=="winner" else 1024,128) if g=="fallback" else (65536 if kind=="winner" else 32768,4096)
                checksum=ops*(ident if kind=="winner" else status*65536+(ident if status==200 else 0))
                lines.append(f"CROSS_SAMPLE {count} {g} {c} {l} {selected} {kind} {rep} {ops} {warm} 100 {checksum} {ident}")
    return lines

class Controls(unittest.TestCase):
    def test_exact_design_and_same_image_arms(self):
        plan=d.schedule()
        self.assertEqual(len(plan),482)
        self.assertEqual(sum(r["kind"]=="wire" for r in plan),6)
        self.assertEqual(sum(r["kind"]=="measure" and r["scope"]=="main" for r in plan),280)
        self.assertEqual(sum(r["kind"]=="measure" and r["scope"]=="small" for r in plan),28)
        self.assertEqual(sum(r["kind"]=="measure" and r["scope"]=="fallback" for r in plan),8)
        self.assertEqual(sum(r["kind"]=="setup" for r in plan),160)
        self.assertTrue(all(r["arm"].rsplit("-",1)[0]=="indexed" for r in plan))
        self.assertEqual(sum(d.LIMITS[r["kind"]]+d.physical.POLL_ALLOWANCE for r in plan)+d.physical.RESERVE,5402)
        for scope,cells in (("main",d.MAIN),("small",d.SMALL),("fallback",d.FALLBACK)):
            for cell in cells:
                r=[x for x in plan if x["kind"]=="measure" and x["scope"]==scope and x["key"]==d.cell_name(cell)]
                self.assertEqual({x["arm"] for x in r},set(d.ARMS))
                modes=[x["flags"]["FANG_CROSS_POLICY"] for x in r]
                self.assertEqual(sorted(modes),sorted(["default","default","scan","scan"] if scope=="small" else ["scan","scan","index","index"]))

    def test_exact_raw_wire_and_parity(self):
        for scope in ("main","small","fallback"):
            first=d.policy(d.ARMS[0],scope);second=d.policy(d.ARMS[1],scope)
            a=mock_wire(scope,first);b=mock_wire(scope,second)
            one=d.wire_rows(raw(a),scope,first);two=d.wire_rows(raw(b),scope,second)
            d.wire_pair(one,two)
            for bad in (a[:-1],a+[a[-1]],[a[1],a[0],*a[2:]]):
                with self.assertRaises((ValueError,AssertionError)):d.wire_rows(raw(bad),scope,first)
            fields=b[0].split();fields[5]=first
            with self.assertRaises((ValueError,AssertionError)):d.wire_rows(raw([" ".join(fields),*b[1:]]),scope,second)
            fields=a[0].split();fields[10]=b"wrong".hex()
            with self.assertRaises((ValueError,AssertionError)):d.wire_rows(raw([" ".join(fields),*a[1:]]),scope,first)
            changed=copy.deepcopy(two);next(iter(changed.values()))["response_hex"]="6162"
            with self.assertRaises((ValueError,AssertionError)):d.wire_pair(one,changed)

    def test_fixed_raw_timing_control(self):
        for cell,scope in ((d.MAIN[0],"main"),(d.SMALL[4],"small"),(d.FALLBACK[0],"fallback")):
            all_rows={}
            for arm in d.ARMS:
                selected=d.policy(arm,scope)
                wire=d.wire_rows(raw(mock_wire(scope,selected)),scope,selected)
                lines=mock_timing(cell,selected,wire)
                rows=d.timing_rows(raw(lines),cell,selected,wire)
                self.assertEqual(len(rows),24)
                all_rows[arm]=rows
                for pos,value in ((5,"wrong"),(8,"1"),(9,"0"),(10,"0"),(11,None),(12,"1000")):
                    f=lines[0].split();f[pos]=str(int(f[pos])+1) if value is None else value
                    with self.assertRaises((ValueError,AssertionError)):d.timing_rows(raw([" ".join(f),*lines[1:]]),cell,selected,wire)
                for bad in (lines[1:],lines+[lines[-1]], [lines[1],lines[0],*lines[2:]]):
                    with self.assertRaises((ValueError,AssertionError)):d.timing_rows(raw(bad),cell,selected,wire)
            result=d.compare_cell(all_rows,cell,scope)
            self.assertEqual(result["flat:winner"]["descriptive_percent_medians"]["second_over_first"],0.0)

if __name__=="__main__":unittest.main()
