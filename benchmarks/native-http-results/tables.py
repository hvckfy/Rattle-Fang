from pathlib import Path
import json,itertools
from statistics import median
root=Path(__file__).parent
runs=json.loads((root/'runs.json').read_text())
D={k:json.loads((root/(k+'.json')).read_text()) for k in runs if (root/(k+'.json')).exists()}
def save(name,val):(root/(name+'.md')).write_text(val.strip()+'\n')
def run(k):
    m=D[k]['metadata']
    return f"[{runs[k]}](https://github.com/hvckfy/Rattle-Fang/actions/runs/{runs[k]}/attempts/{m['run_attempt']})"
def model(k):
    return ' '.join(D[k]['metadata']['cpu_model'].replace('(R)','').replace('Platinum ','').split())
def row(*args):
    return '| '+' | '.join(map(str,args))+' |'
def table(header,rows,labels=0):
    return '\n'.join([f'| {header} |',row(*(['---']*labels+['---:']*(len(header.split('|'))-labels))),*rows])
def chart(name,header,rows,labels=0):
    return '<!-- figure: '+name+' -->\n\n'+table(header,rows,labels)
def metric(s,name):
    m=s['measurement']
    if name=='rps':return m['requests_per_second']
    if name in ('p50','p99'):return m['latency_ms'][name]
    if name=='rss':return s['server_peak_rss_bytes']['value']/1048576
    if name=='cpu':
        w=m['server_cpu_window']
        return 1e6*w['delta_ticks']/w['ticks_per_second']/m['successes']
    return m['load'][name]
def rows(k,n,f,w='plaintext',mode='keep-alive',**opts):
    ss=[s for s in D[k]['samples'] if s['framework']==f and s['clients']==n and s['workload']==w and s['mode']==mode and all(s['diagnostic'].get(key)==v for key,v in opts.items())]
    ss.sort(key=lambda s:s['repetition'])
    count=dict(routine=2,extended=2,latency=6,memory=5,waiting=4).get(k,4)
    assert [s['repetition'] for s in ss]==list(range(1,count+1)), (k,n,f,opts,len(ss))
    return ss
def med(ss,name):return median(metric(s,name)for s in ss)
def delta(aa,bb,name):
    assert [a['repetition'] for a in aa]==[b['repetition'] for b in bb]
    return [100*(metric(a,name)/metric(b,name)-1)for a,b in zip(aa,bb)]
def show(group,name,d=2):return ' / '.join(f'{med(ss,name):,.{d}f}'for ss in group)
def raw(k):return sum(s['measurement']['successes']for s in D[k]['samples'])
def link(k):
    return f"Run {run(k)} on {model(k)} ({len(D[k]['metadata']['cpu_affinity'])} logical CPUs) completed {len(D[k]['samples']):,} samples and {raw(k):,} measured requests without errors."
def cpu_range(k,f):
    ss=[s for s in D[k]['samples'] if s['framework']==f]
    cpu=[s['server_cpu_percent']['value']for s in ss]
    rss=[metric(s,'rss')for s in ss]
    assert len({s['executable_bytes']for s in ss})==1
    return row(f.capitalize(),f'{min(cpu):.2f}–{max(cpu):.2f}',f'{min(rss):.2f}–{max(rss):.2f}',f"{ss[0]['executable_bytes']:,}")
arms=['fang','axum','gin','keratine']
work={'plaintext':'Plaintext','json':'Static JSON'}
modes={'keep-alive':'Keep-alive','new-tcp':'New TCP'}
for k in D:
    print(k,model(k),D[k]['metadata']['runner_image'],raw(k),D[k]['metadata']['client_version'])
for k,levels in [('routine',[1,16]),('extended',[64,256,1024])]:
    if k not in D:continue
    values=[]
    for w,n,t in itertools.product(work,levels,modes):
        a,b=[rows(k,n,f,w,t)for f in ['fang','gin']]
        diff=lambda m:100*(med(a,m)/med(b,m)-1)
        values.append(row(work[w],modes[t],f'{n:,}',f"{med(a,'rps'):,.2f}",f"{med(b,'rps'):,.2f}",f"{diff('rps'):+.2f}%",show((a,b),'p99',3),f"{diff('p99'):+.2f}%"))
    save(k,link(k)+'\n\n'+chart(k,'Payload | Mode | Clients | Fang req/s | Gin req/s | Req/s Δ | Fang/Gin P99 ms | P99 Δ',values,2)+'\n\n'+table('Server | CPU range (%) | Peak RSS range (MiB) | Executable bytes',[cpu_range(k,f) for f in arms],1))
if 'latency' in D:
    ks='latency'
    lines=[]; graph=[]; lead=[]
    for w,t,n in itertools.product(work,modes,[16,64,256,1024]):
        group=[rows(ks,n,f,w,t) for f in arms[:3]]
        def change(m):
            d=delta(*group[:2],m)
            return f'{median(d):+.1f}%'
        lines.append(row(work[w],modes[t],f'{n:,}',show(group,'rps',0),change('rps'),show(group,'p99',3),change('p99'),show(group,'cpu'),show(group,'rss')))
        if w=='plaintext' and t=='keep-alive':
            graph.append(row(f'{n:,}',*[f"{med(ss,'p99'):.3f}"for ss in group]))
            lead.append(row(f'{n:,}',show(group,'rps',0),change('rps'),show(group,'p99',3),show(group,'cpu'),show(group,'rss')))
    save('latency',link(ks)+'\n\n'+chart('latency','Clients | Fang P99 ms | Axum P99 ms | Gin P99 ms',graph)+'\n\n'+table('Payload | Mode | Clients | Req/s | Req/s Δ | P99 ms | P99 Δ | CPU µs/req | Peak RSS MiB',lines,2))
    save('readme',table('Clients | Req/s | Req/s Δ vs Axum | P99 ms | Server CPU µs/req | Peak RSS MiB',lead))
if 'waiting' in D:
    groups=[rows('waiting',1024,'fang' if num else 'gin','json',workers=num,wait_ms=20) for num in (64,256,1024,None)]
    save('waiting',link('waiting')+'\n\n'+table('Server | Workers | Req/s | P99 ms | Peak RSS MiB',[row(s[0]['framework'].capitalize(),f"{s[0]['diagnostic']['workers']:,}" if 'workers' in s[0]['diagnostic'] else 'Runtime',f"{med(s,'rps'):,.0f}",f"{med(s,'p99'):.2f}",f"{med(s,'rss'):.2f}")for s in groups],1))
if 'memory' in D:
    lines=[]
    for num in (64,256,512,768,1024):
        ss=rows('memory',1024,'fang','json',workers=num,wait_ms=20)
        lines.append(row(f'{num:,}',f"{med(ss,'rps'):,.0f}",f"{med(ss,'p99'):.2f}",f"{med(ss,'rss'):.2f}"))
    save('memory',link('memory')+'\n\n'+chart('workers','Workers | Req/s | P99 ms | Peak RSS MiB',lines))
rk=['rate1','rate2','rate3']
if all(k in D for k in rk):
    info=[]; summary=[]; phases=[]; peaks=[]; flags=[]; splits=[]
    def flagged(s):
        load=s['measurement']['load']
        return len(load['client_limits'])>0 or not load['rate_met']
    for i,k in enumerate(rk,1):
        m=D[k]['metadata']
        print('placements',m['placements'])
        assert len(m['placements']['split']['server'])==2 and len(m['placements']['split']['client'])==2
        loads=[s['measurement']['load'] for s in D[k]['samples']]
        info.append(row(i,run(k),model(k),sum(not l['rate_met']for l in loads),sum(bool(l['client_limits'])for l in loads),max(l['clock_drift_ns']for l in loads)))
        for s in D[k]['samples']:
            if flagged(s):flags.append(row(i,s['diagnostic']['placement'],s['clients'],s['diagnostic']['offered_share'],s['framework'],s['repetition'],s['measurement']['load']['achieved_ratio'],s['measurement']['load']['client_limits']))
    save('rate-info',table('Run | Workflow | CPU | Missed rate | Client-limited | Max drift (ns)',info,3))
    save('flags','\n'.join(flags))
    def take(k,n,f,p='split',share=80):
        return rows(k,n,f,placement=p,offered_share=share)
    for p,n in itertools.product(['shared','split','single'],[64,256,1024]):
        rates=[]
        for k in rk:
            offered={s['measurement']['load']['offered_rps'] for f in arms for s in take(k,n,f,p)}
            assert len(offered)==1
            rates.append(f'{offered.pop():,}')
        summary.append(row(p.capitalize(),f'{n:,}',' / '.join(rates),*[show([take(k,n,f,p)for k in rk],'p99',3)for f in arms]))
        for share in [50,65,80]:
            changes=[]
            for k in rk:
                a,b=(take(k,n,f,p,share) for f in arms[:2])
                changes.extend(d for d,x,y in zip(delta(a,b,'p99'),a,b) if not flagged(x)and not flagged(y))
            print(p,n,share,len(changes),sum(d<0 for d in changes),round(median(changes),2) if changes else None)
            if p=='split':splits.append(row(f'{n:,}',str(share)+'%',len(changes),sum(d<0 for d in changes),f'{median(changes):+.1f}%' if changes else '—'))
        if p!='split':continue
        ss=take(rk[0],n,'fang')
        phases.append(row(f'{n:,}',*[f'{med(ss,name):.3f}'for name in ['wire_p99_ms','receive_p99_ms','p99']]))
        peaks.append(row(f'{n:,}',*[f"{med(take(rk[0],n,f),'rss'):.2f}"for f in arms[:3]]))
    save('rate',chart('rate','Placement | Clients | Requests per second | Fang | Axum | Gin | Keratine',summary,1))
    save('split',table('Clients | Load | Usable pairs of 12 | Lower Fang P99 | Median P99 Δ vs Axum',splits))
    save('phase',chart('client','Clients | Wire P99 ms | Receive P99 ms | End-to-end P99 ms',phases))
    save('peaks',chart('memory','Clients | Fang peak RSS MiB | Axum peak RSS MiB | Gin peak RSS MiB',peaks))
