from pathlib import Path
import json,re,subprocess
root=Path(__file__).parent
sha='0493c5f69aac20e65713705246346eb6241037e2'
repo='https://github.com/hvckfy/Rattle-Fang'
rev=f"[`{sha[:8]}`]({repo}/commit/{sha})"
def tab(name):return (root/(name+'.md')).read_text().strip()
def old(name):return subprocess.check_output(['git','show','HEAD:'+name],text=True)
def sub(s,a,b,c):return s[:s.index(a)]+c.rstrip()+'\n\n'+s[s.index(b,s.index(a)):]
def put(name,value):(root/('new-'+name.replace('/','_'))).write_text(value)
doc=old('docs/benchmarks.md')
doc=doc.replace('**Fang and Axum** — [comparison on a separate machine](#comparison-with-axum-on-a-separate-machine): where Fang leads, where Axum leads and why.', '**Fang, Axum and Gin** — [throughput, P99 and server cost](#latest-verified-results) on shared CPUs and [P99 with two CPUs per side](#two-cpus-per-side).')
doc=doc.replace('[memory use](#memory-and-latency-at-the-same-rate) for Fang, Gin, Axum and Keratine.', '[client timing](#effect-on-the-measured-tail).')
historic=doc[doc.index('## Comparison with Axum on a separate machine'):doc.index('## Latest verified results')].strip()
historic=historic.replace('These are not hosted runs. Keep them apart from the hosted results on this page.\n\n','')
historic=historic.replace('**When the server is the limit, Fang serves','This historical Debian experiment uses a different load generator, CPU layout and Fang revision. Compare its rows only within the experiment.\n\n**When the server is the limit, Fang serves')
historic=re.sub(r'the \[Go client used for that comparison\]\([^)]+\)', 'the generator from the measured revision',historic)
doc=sub(doc,'## Comparison with Axum on a separate machine','## When to run benchmarks',f"""
## Latest verified results

The GitHub-hosted runs below use Fang {rev}, 64 workers and the [Linux C11 client](../benchmarks/client/main.c). Each client keeps one request in flight. All servers share the runner with the generator in the unpaced tests. See [fixed-rate results](#fixed-rate-results) for separate CPU assignments and [the historical Debian comparison](#comparison-with-axum-on-a-separate-machine) for an eight-vCPU setup.

### Fang, Axum and Gin on shared CPUs

{tab('latency').split(chr(10))[0]} Each [latency](#latency-matrix) sample measures 65,536 requests. Six repetitions rotate server order. The chart covers `GET /plaintext` with up to 16 requests per connection.

{tab('latency').split(chr(10)+chr(10))[1]}

Read each triple as **Fang / Axum / Gin**. Values are medians of the six samples. Each Δ is the median of the six paired changes `(Fang / Axum − 1) × 100%` calculated before rounding. A positive P99 change means higher latency. CPU is server time per completed request.

{tab('latency').split(chr(10)+chr(10))[2]}

### Routine matrix

The [ordinary workload](#workload) uses two samples of 4,096 requests per server and reverses the order on the second pass. These two matrices show Fang and Gin medians. Each Δ uses `(Fang median / Gin median − 1) × 100%`. Resource ranges cover all samples in the run, including Axum and Keratine. One fully occupied logical CPU counts as 100%.

{tab('routine')}

### Extended scaling matrix

The extended run repeats the 1- and 16-client cases. The chart shows the additional concurrency levels. At 1,024 clients the measured batch gives each client only four requests, so even the keep-alive case spends a larger fraction of its time opening sockets.

{tab('extended')}

#### Why the results vary

These short batches include connection setup. At high concurrency, queueing or a retransmission can affect an entire sample. Two samples give a midpoint and little information about run-to-run variance. Use the longer [latency matrix](#latency-matrix) for comparisons. Different processors, runner load and client schedules make changes across workflows hard to attribute.

#### Scope of the comparisons

Static JSON measures delivery of pre-encoded bytes. It excludes object serialization and request binding. The harness checks identical responses, while [server policies](#server-settings) differ. Keep [WebSocket sessions](../benchmarks/websocket/README.md) and the [unproved Strike build](#dedicated-strike-comparison-unproved-external) separate.

{historic}
""")
doc=doc.replace('all three servers use the same Go client','all three servers use the same historical load generator')
doc=doc.replace('a Go client with `GOMAXPROCS=4`','the same historical generator')
doc=doc.replace('Earlier Go results include','Earlier measurements include').replace('describes the previous Go implementation','predates this client')
doc=doc.replace('The servers, the client and its schedule are those of the fixed-rate matrix, but there are 16 clients.', 'The experiment used the fixed-rate setup from that revision with 16 clients. The current matrix starts at 64.')
doc=doc.replace('#### 16 clients with two CPUs each\n\n','#### 16 clients with two CPUs each\n\nThis historical experiment predates the C11 client. Its rates and concurrency differ from the [current split measurements](#two-cpus-per-side).\n\n')
doc=doc.replace('**A client that never sleeps, as a diagnostic.**','**Historical polling control.**').replace('compares it with the Go client','compares it with the baseline from that revision').replace('| Go | 0.', '| Baseline | 0.').replace('| Go | 1.', '| Baseline | 1.').replace('queue of the Go client','baseline receive queue').replace('The tables above use the historical Go generator. Two questions remain open.', 'Two questions remain open for the 16-client workload.')
doc=doc.replace('These hosted results are historical. For a newer Fang revision, see the [comparison on a separate machine](#comparison-with-axum-on-a-separate-machine).','See [the current hosted comparison](#latest-verified-results) for all 16 cells with the C11 client. The two runs below document the historical backlog control.')
runs=json.loads((root/'runs.json').read_text())
doc=doc.replace('<!-- figure: memory -->\n\n','')
doc=doc.replace('#### Memory and latency at the same rate\n\n',f"""#### Memory and latency at the same rate

[Run 1](#fixed-rate-results) measures peak resident memory for Fang {rev}, Axum and Gin. Server and client each have two logical CPUs. These are medians of four server high-water marks at 80% load. Check the rates and client limits beside the latency results.

{tab('peaks')}

**Historical memory snapshots.** The following comparison reads memory after load. The snapshot can differ from a process peak.

""")
doc=doc.replace('in a [later run](#effect-on-the-measured-tail) with the same schedule','in [run 51308382881](https://github.com/hvckfy/Rattle-Fang/actions/runs/51308382881) with the same schedule')
doc=sub(doc,'#### Fixed-rate results','#### Effect of the client timer',f"""#### Fixed-rate results

The three runs use Fang {rev} and the [same client](#client-and-sample-lifecycle). Each run includes 108 unpaced calibration samples and 432 paced samples of 131,072 requests. All requests completed successfully. The counters below cover the paced samples. A sample can finish every request and miss its target rate.

{tab('rate-info')}

The table shows 80% of the calibrated rate. Each triple follows **run 1 / run 2 / run 3**. The first triple gives the offered requests per second. Each server column gives median end-to-end P99 in milliseconds over four repetitions, including any flagged samples. Compare the same position in a triple across servers. The chart shows shared CPUs only.

{tab('rate')}

#### Two CPUs per side

The split placement gives the server and client two logical CPUs each. Each cell has up to 12 paired repetitions across three runners. Exclude a pair if either server missed the offered rate or the harness flagged a client limit. Each change uses the median of the remaining within-run P99 ratios `(Fang / Axum − 1) × 100%`. Absolute request rates vary by runner.

{tab('split')}

#### Effect on the measured tail

For Fang in run 1 at 80% load on split CPUs, the client timestamps the last response bytes in the Linux kernel. Wire includes the TCP stacks and server work. Receive includes the wait for the client and HTTP validation. End-to-end starts at the scheduled send time, including any delay behind earlier requests. The P99 requests can differ between columns, so the percentiles cannot be added.

{tab('phase')}

See [memory at the same rate](#memory-and-latency-at-the-same-rate) for the corresponding peak server RSS. An [earlier experiment](https://github.com/hvckfy/Rattle-Fang/actions/runs/51308382881) changed connection timing and client scheduling. Its P99 values belong to that configuration.
""")
doc=doc.replace('#### Effect of the client timer\n\n','#### Effect of the client timer\n\nThis experiment used the earlier generator. The current [event loops](#fixed-rate-matrix) also wake on socket readiness and send deadlines.\n\n')
doc=sub(doc,'### Explicit worker capacity evidence','The [SSE run]',f"""### Explicit worker capacity evidence

Both runs use Fang {rev}. The selected workload has 1,024 concurrent clients and a 20 ms blocking delay on the static JSON route with keep-alive. Each run has its own request count and hardware.

**Waiting handlers.** The table shows medians of four 4,096-request samples per configuration.

{tab('waiting')}

**Worker memory.** The chart shows medians of five 65,536-request samples per worker count. Each additional worker uses a native thread. These measurements vary the offered throughput with concurrency and worker availability.

{tab('memory')}

#### Historical controls

""")
doc=doc.replace('**Worker memory.** The chart shows medians of five 65,536-request samples per worker count. Each additional worker uses a native thread. These measurements vary the offered throughput with concurrency and worker availability.', '**Worker memory.** The chart shows medians of five 65,536-request samples per worker count. Each additional worker uses a native thread. Throughput varies with worker availability.')
doc=doc.replace('### Server and client on different cores\n\n', '### Server and client on different cores\n\n'+tab('apart')+'\n\n')
doc=doc.replace('The client sends `GET /plaintext` from 64, 256 or 1,024 clients.', 'The default event loop sleeps between deadlines and readiness events. The [separate-core experiment](#server-and-client-on-different-cores) explicitly enables `-spin`. This matrix leaves it off.\n\nThe client sends `GET /plaintext` from 64, 256 or 1,024 clients.')
put('docs/benchmarks.md',doc)
m=json.loads((root/'latency.json').read_text())['metadata']
readme=sub(old('README.md'),'## Performance','## Built with Fang',f"""## Performance

[GitHub Actions run {m['run_id']}]({repo}/actions/runs/{m['run_id']}/attempts/{m['run_attempt']}) measured Fang {rev}, Axum 0.8.9 and Gin 1.12.0 on Linux. All three served the same 13-byte response to `GET /plaintext` over loopback. The server and [C11 load generator](benchmarks/client/main.c) shared {len(m['cpu_affinity'])} logical CPUs. Each connection carried up to 16 requests.

Columns show **Fang / Axum / Gin**. Values are medians over six repetitions of 65,536 requests. The change in throughput is the median of the paired Fang vs Axum changes.

{tab('readme')}

The [full results](docs/benchmarks.md#latest-verified-results) cover both payloads and new TCP connections. The [fixed-rate comparison](docs/benchmarks.md#two-cpus-per-side) separates server and client CPUs. [Blocking handlers](docs/benchmarks.md#explicit-worker-capacity-evidence), [WebSockets](benchmarks/websocket/README.md) and [sync operations](benchmarks/sync/README.md) have separate workloads.
""")
put('README.md',readme)
idx=old('docs/README.md').replace('the [comparison with Axum](benchmarks.md#comparison-with-axum-on-a-separate-machine)','the [hosted comparison with Axum and Gin](benchmarks.md#latest-verified-results)')
put('docs/README.md',idx)
put('docs/STATUS.md',old('docs/STATUS.md').replace('[comparison with Axum on a separate machine](benchmarks.md#comparison-with-axum-on-a-separate-machine)','[hosted comparison against Axum and Gin](benchmarks.md#latest-verified-results)'))
plan=old('PLAN.md')
plan=re.sub('  - \\*\\*Verification:\\*\\* Routine benchmark and correctness passed on PR #31.*',f'  - **Verification:** [Run {runs["routine"]}]({repo}/actions/runs/{runs["routine"]}) at {rev} passed all 64 samples with the C11 client. The [routine report](docs/benchmarks.md#routine-matrix) gives the measured values and limits.',plan)
plan=re.sub('  - \\*\\*Verification:\\*\\* The extended matrix passed all cases with two samples.*',f'  - **Verification:** [Run {runs["extended"]}]({repo}/actions/runs/{runs["extended"]}) at {rev} completed 160 samples for four servers. See [extended scaling](docs/benchmarks.md#extended-scaling-matrix) for the measurements and limits.',plan)
plan=re.sub('  - \\*\\*Axum comparison:\\*\\* The matrix also runs.*','  - **Axum comparison:** The [hosted comparison](docs/benchmarks.md#latest-verified-results) covers all 16 cells for Fang, Axum and Gin. The [historical backlog control](docs/benchmarks.md#axum) explains why the listen queue matters.',plan)
plan=re.sub('  - \\*\\*Load generator:\\*\\* \\[Issue #396.*','  - **Load generator:** The [fixed-rate matrix](docs/benchmarks.md#fixed-rate-matrix) compares Fang, Axum, Gin and Keratine with one Linux C11 client. The client staggers reconnects, timestamps the response in the kernel and marks client-limited samples. See the [split CPU results](docs/benchmarks.md#two-cpus-per-side) for 64 to 1,024 clients. [Issue #425](https://github.com/hvckfy/Rattle-Fang/issues/425) also discusses a separate [16-client experiment](docs/benchmarks.md#16-clients-with-two-cpus-each).',plan)
put('PLAN.md',plan)
