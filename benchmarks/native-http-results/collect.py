import json,sys,zipfile,subprocess,concurrent.futures,hashlib,time
from pathlib import Path
root=Path(__file__).parent
repo="hvckfy/Rattle-Fang"
sha="0493c5f69aac20e65713705246346eb6241037e2"
runs=json.loads((root/'runs.json').read_text())
def req(path,*args):
    return subprocess.check_output(['gh','api',f'repos/{repo}/actions/{path}',*args],timeout=140)
def api(path):
    return json.loads(req(path))
def save(name):
    rid=runs[name]
    out=root/(name+'.json')
    if out.exists() and json.loads(out.read_bytes())['metadata']['run_id']==str(rid):
        return
    base=f'runs/{rid}'
    jobs=api(base+'/jobs?per_page=50')['jobs']
    job=next(j for j in jobs if j['name']=='Benchmark workload')
    assert job['head_sha']==sha
    state=job['conclusion'] or job['status']
    print(name,rid,state,','.join(s['name'] for s in job.get('steps',[]) if s['status']=='in_progress' or s['conclusion']=='failure'),flush=True)
    if state!='success':return
    a=next(a for a in api(base+'/artifacts')['artifacts'] if a['name']==f"fang-benchmarks-{job['run_attempt']}")
    n=a['size_in_bytes']
    print(name,a['id'],n,flush=True)
    def grab(start,stop):
        for i in range(3):
            b=req(f"artifacts/{a['id']}/zip",'-H',f'Range: bytes={start}-{stop-1}')
            if len(b)==stop-start:return b
            time.sleep(i+1)
        raise ValueError(f'bad length {len(b)}')
    matrix='rate' if name.startswith('rate') else name
    fname='results.json' if matrix in ('routine','extended') else matrix+'-results.json'
    lo=max(0,n-2**22)
    tail=grab(lo,n)
    # A sparse archive is sufficient for the central directory and summary.
    tmp=root/f'{rid}.part'
    with tmp.open('w+b') as f:
        f.seek(lo);f.write(tail)
        with zipfile.ZipFile(f) as z:
            assert z.namelist().count(fname)==1
            r=z.getinfo(fname)
            assert r.file_size < 128*2**20
            if r.header_offset<lo:
                f.seek(r.header_offset)
                end=min(lo,r.header_offset+r.compress_size+2048)
                for pos in range(r.header_offset,end,2**22):
                    f.write(grab(pos,min(pos+2**22,end)))
                f.flush()
            b=z.read(fname)
    tmp.unlink()
    d=json.loads(b);m=d['metadata']
    assert d['matrix']==matrix and d['status']=='passed' and m['fang_commit']==sha
    assert str(m['run_id'])==str(rid) and str(m['run_attempt'])==str(job['run_attempt'])
    assert m['client_version'].startswith('fang-http-client 1 linux epoll ')
    assert len(d['samples'])==dict(routine=64,extended=160,latency=288,rate=432,memory=75,waiting=400)[matrix]
    if matrix=='rate':
        assert len(d['calibration']['samples'])==108 and m['final_connection']=='close-at-limit-only'
    rows=d['samples']+d.get('calibration',{}).get('samples',[])
    for s in rows:
        assert s['status']=='passed' and s['server_exit_code']==0
        for stage in ['readiness','warmup','measurement']:
            q=s[stage]
            assert q['errors']==q['unattempted']==0 and q['successes']==q['expected_requests']
    print('Got',name,m['cpu_model'],len(rows),sum(s['measurement']['successes'] for s in rows),'measured requests',flush=True)
    (root/(name+'.source')).write_text(json.dumps(dict(id=rid,job=job['id'],archive=a['id'],name=fname,archive_digest=a.get('digest'),json_sha256=hashlib.sha256(b).hexdigest()),indent=2))
    out.write_bytes(b)
if __name__=='__main__':
    with concurrent.futures.ThreadPoolExecutor(4) as ex:
        list(ex.map(save,sys.argv[1:] or runs))
