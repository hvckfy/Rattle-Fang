import assert from 'node:assert/strict';
import test from 'node:test';
import { figures } from './figures.mjs';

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
