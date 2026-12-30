import assert from 'node:assert/strict';
import test from 'node:test';
import { figures, nativeHttpFigures } from './figures.mjs';

const { render } = figures.get('routine');
const data = `| Payload | Mode | Clients | Fang req/s | Gin req/s | Req/s Δ | Fang/Gin P99 ms | P99 Δ |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| A & B | New TCP | 1 | 1,000.00 | 500 | +100% | 0.10 / 0.20 | -50% |`;

test('take values only from the adjacent table and scale each metric from zero', () => {
  const { svg } = render(`\n\n${data}\n\n${data.replace('500', '999')}`);
  assert.match(svg, /A &amp; B/);
  assert.match(svg, />1,000\.00</);
  assert.doesNotMatch(svg, />999</);
  const widths = Array.from(svg.matchAll(/width="([\d.]+)" height="11"/g), (m) => Number(m[1]));
  assert.equal(widths.length, 4);
  assert.ok(widths[0] > 0 && widths[3] > 0);
  assert.equal(widths[0], 2 * widths[1]);
  assert.equal(widths[3], 2 * widths[2]);
});

test('zero-only columns produce finite zero widths', () => {
  const { svg } = render(data.replace('0.10 / 0.20', '0 / 0'));
  assert.equal(svg.match(/width="0\.00"/g)?.length, 2);
});

test('reject altered units, missing series and malformed numeric cells', () => {
  assert.throws(() => render(data.replace('P99 ms', 'P99 s')), /Expected a benchmark table/);
  assert.throws(() => render(data.replace(' / 0.20', '')), /Unexpected series/);
  for (const bad of ['5,00', 'NaN', '1e5', '-1', '']) {
    assert.throws(() => render(data.replace('500', bad)), /Invalid chart value/);
  }
});

test('plaintext P99 compares the three servers on one scale across all four client counts', () => {
  const { render } = nativeHttpFigures.get('latency');
  const source = `| Clients | Fang P99 ms | Axum P99 ms | Gin P99 ms |
| ---: | ---: | ---: | ---: |
| 16 | 1 | 2 | 4 |
| 64 | 2 | 3 | 4 |
| 256 | 4 | 4 | 6 |
| 1,024 | 4 | 6 | 8 |`;
  const { svg } = render(source);
  assert.match(svg, />Fang<.*>Axum<.*>Gin</);
  assert.match(svg, />16 clients<.*>1,024 clients</);
  const widths = Array.from(svg.matchAll(/width="([\d.]+)" height="11"/g), (m) => Number(m[1]));
  assert.equal(widths.length, 12);
  assert.equal(widths[11], 8 * widths[0]);
  assert.throws(() => render(source.replace('Fang P99 ms', 'Fang P50 ms')), /Expected a benchmark table/);
  assert.throws(() => render(source.replace('| 16 |', '| 64 |')), /Expected client counts/);
});

test('split CPU charts show peak RSS and separate P99 observations from one run', () => {
  const memory = nativeHttpFigures.get('memory');
  const rss = `| Clients | Fang peak RSS MiB | Axum peak RSS MiB | Gin peak RSS MiB |
| ---: | ---: | ---: | ---: |
| 64 | 3.80 | 5 | 12 |
| 256 | 4 | 9 | 22 |
| 1,024 | 4 | 22 | 40 |`;
  const { svg } = memory.render(rss);
  assert.match(svg, /Run 1 · split CPUs · 80% rate/);
  assert.match(svg, />Peak RSS \(MiB\) ↓<.*>3\.80</);
  assert.throws(() => memory.render(rss.replace('peak RSS', 'PSS')), /Expected a benchmark table/);
  assert.throws(() => memory.render(rss.slice(0, rss.lastIndexOf('\n'))), /Expected client counts/);

  const client = nativeHttpFigures.get('client');
  const timings = `| Clients | Wire P99 ms | Receive P99 ms | End-to-end P99 ms |
| ---: | ---: | ---: | ---: |
| 64 | 0.21 | 0.04 | 0.23 |
| 256 | 0.35 | 0.09 | 0.41 |
| 1,024 | 0.55 | 0.14 | 0.64 |`;
  const chart = client.render(timings).svg;
  assert.match(chart, /Fang · Run 1 · split CPUs · 80% rate/);
  assert.match(chart, />Wire<.*>Receive<.*>End-to-end</);
  assert.match(chart, />0\.21<.*>0\.04<.*>0\.23</);
  assert.throws(() => client.render(timings.replace('0.21', '0.21 / 0.22')), /Invalid chart value/);
});

test('shared CPU series use run order without assuming a processor model', () => {
  const { render } = figures.get('rate');
  const source = `| Placement | Clients | Requests per second | Fang | Axum | Gin | Keratine |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Shared | 64 | 100 / 110 / 120 | 1 / 2 / 3 | 4 / 5 / 6 | 7 / 8 / 9 | 10 / 11 / 12 |
| Shared | 256 | 100 / 110 / 120 | 2 / 3 / 4 | 4 / 5 / 6 | 7 / 8 / 9 | 10 / 11 / 12 |
| Shared | 1,024 | 100 / 110 / 120 | 3 / 4 / 5 | 4 / 5 / 6 | 7 / 8 / 9 | 10 / 11 / 12 |`;
  const { svg } = render(source);
  assert.match(svg, />Run 1<.*>Run 2<.*>Run 3</);
  assert.throws(() => render(source.replace('1 / 2 / 3', '1 / 2')), /Unexpected series/);
});

test('sync comparison keeps throughput and tail latency in separate columns', () => {
  const { render } = figures.get('sync-traffic');
  const source = `| Workload | Clients | Base req/s | PR req/s | Axum req/s | Base P99 ms | PR P99 ms | Axum P99 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Static JSON | 256 | 80,000 | 100,000 | 70,000 | 6.00 | 3.00 | 4.00 |`;
  const { svg } = render(source);
  assert.match(svg, />256 clients</);
  const widths = Array.from(svg.matchAll(/width="([\d.]+)" height="11"/g), (m) => Number(m[1]));
  assert.equal(widths.length, 6);
  assert.equal(widths[0], 0.8 * widths[1]);
  assert.equal(widths[3], 2 * widths[4]);
  const diagnostic = source.replace('Static JSON | 256', 'Diagnostic JSON KA | 1024')
    .replace('100,000', '900,000').replace('4.00', '800.00');
  const withDiagnostic = `${source}\n\n#### Diagnostic only\n\n${diagnostic}`;
  assert.equal(render(withDiagnostic).svg, svg);
  assert.throws(() => render(source.replace('Base P99 ms', 'Base P99 µs')), /Expected a benchmark table/);
});

const showcaseData = `| Metric | Unit | RattleForge | Forgejo |
| --- | --- | ---: | ---: |
| Operations/s | ops/s | 8 | 1 |
| P99 latency | ms | 1.00 | 8.00 |
| CPU time per operation | µs/op | 2 | 4 |
| Idle process-tree RSS | MiB | 1 | 8 |
| Peak process-tree RSS | MiB | 5 | 10 |
| Executable size | MiB | 9 | 8 |`;

test('showcase metrics preserve units, exact labels and separate zero-based row scales', () => {
  const { render } = figures.get('rattleforge-showcase');
  const { svg } = render(showcaseData);
  assert.match(svg, />Operations\/s</);
  assert.match(svg, />P99 latency</);
  assert.match(svg, />1\.00</);
  assert.match(svg, />8\.00</);
  const widths = Array.from(svg.matchAll(/width="([\d.]+)" height="11"/g), (m) => Number(m[1]));
  assert.equal(widths.length, 12);
  assert.equal(widths[0], widths[3]);
  assert.equal(widths[3], 8 * widths[2]);
  assert.ok(widths[10] > widths[11]); // preserve a larger compared value
  assert.equal(render(`${showcaseData}\n\n${showcaseData.replace(' | 9 | 8 |', ' | 100 | 8 |')}`).svg, svg);
  assert.throws(() => render(showcaseData.replace('P99 latency | ms', 'P99 latency | s')), /Unexpected metric rows/);
  assert.throws(() => render(showcaseData.replace(' | 9 | 8 |', ' | 0 | 8 |')), /Unexpected metric values/);
  assert.throws(() => render(showcaseData.replace(' | 9 | 8 |', ' | unavailable | 8 |')), /Invalid chart value/);
  assert.throws(() => render(showcaseData.replace(/\n\| Peak process-tree RSS[^\n]+/, '')), /Unexpected metric rows/);
});

test('record-sync showcase preserves all workloads and uses separate metric scales', () => {
  const { render } = figures.get('atuin-showcase-traffic');
  const source = `| Workload | Fang-Atuin ops/s | Atuin ops/s | Fang-Atuin P99 ms | Atuin P99 ms |
| --- | ---: | ---: | ---: | ---: |
| Upload | 100 | 100 | 8 | 8 |
| Download | 400 | 200 | 2 | 4 |
| Mixed | 200 | 100 | 4 | 8 |`;
  const { svg } = render(source);
  for (const name of ['Upload', 'Download', 'Mixed']) assert.ok(svg.includes(`>${name}<`));
  const widths = Array.from(svg.matchAll(/width="([\d.]+)" height="11"/g), (m) => Number(m[1]));
  assert.equal(widths.length, 12);
  assert.equal(widths[4], 2 * widths[5]);
  assert.equal(widths[7], 2 * widths[6]);
  assert.throws(() => render(source.replace('P99 ms', 'P99 s')), /Expected a benchmark table/);
  assert.throws(() => render(source.replace('Download', 'Upload')), /Unexpected workload rows/);
  const resource = figures.get('atuin-showcase-resource').render(`| Workload | Fang-Atuin CPU µs/op | Atuin CPU µs/op | Fang-Atuin peak RSS MiB | Atuin peak RSS MiB |
| --- | ---: | ---: | ---: | ---: |
| Upload | 10 | 20 | 2 | 4 |
| Download | 20 | 40 | 3 | 6 |
| Mixed | 12 | 24 | 4 | 8 |`);
  assert.match(resource.svg, /CPU \(µs\/op\)/);
  assert.match(resource.svg, /Peak RSS \(MiB\)/);
});
