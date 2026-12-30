import io,json,zipfile,subprocess,hashlib
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
root=Path(__file__).parent
runs=[int(url.rsplit('/',1)[1]) for url in (root/'apart.urls').read_text().splitlines()]
sha="4d66fbbd91c2432525e75173d8f07b8dca652f25"
def get(path):
    return subprocess.check_output(['gh','api','repos/hvckfy/Rattle-Fang/actions/'+path],timeout=90)
def one(run):
    dst=root/f'apart-{run}.json'
    if dst.exists():return
    base=f'runs/{run}'
    jobs=json.loads(get(base+'/jobs'))['jobs']
    job=next(j for j in jobs if j['name']=='Benchmark workload')
    assert job['head_sha']==sha
    state=job['conclusion'] or job['status']
    print(run,state,','.join(s['name'] for s in job.get('steps',[]) if s['status']=='in_progress' or s['conclusion']=='failure'),flush=True)
    if state!='success':return
    a=next(a for a in json.loads(get(base+'/artifacts'))['artifacts'] if a['name']==f"fang-apart-results-{job['run_attempt']}")
    assert a['size_in_bytes']<64*2**20
    b=get(f"artifacts/{a['id']}/zip")
    assert len(b)==a['size_in_bytes']
    if a.get('digest'):assert 'sha256:'+hashlib.sha256(b).hexdigest()==a['digest']
    with zipfile.ZipFile(io.BytesIO(b)) as z:
        data=z.read('apart-results.json')
        summary=z.read('summary.md')
    d=json.loads(data);m=d['metadata']
    assert d['matrix']=='apart' and d['schema_version']==3 and d['status']=='passed' and m['fang_commit']==sha
    assert str(m['run_id'])==str(run) and str(m['run_attempt'])==str(job['run_attempt'])
    assert m['client_version'].startswith('fang-http-client 1 linux epoll ')
    assert m['binaries']['fang']['sha256']==m['binaries']['fang-copy']['sha256']
    assert all(s['status']=='passed' for s in d['samples'])
    dst.write_bytes(data)
    dst.with_suffix('.md').write_bytes(summary)
    print('Got',run,m['cpu_model'],len(d['samples']),flush=True)
with ThreadPoolExecutor(4) as ex:
    list(ex.map(one,runs))
