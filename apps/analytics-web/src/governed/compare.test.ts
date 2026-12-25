import assert from 'node:assert/strict';
import { test } from 'node:test';

import { amount, type Comparison, comparisonHeadline, concentration, moverLine, periodLabel, waterfallLabel, waterfallSpec, waterfallSteps } from './compare';

const GBP = { kind: 'currency', code: 'GBP' };
const c: Comparison = {
  recipe: 'compare_periods', metric_id: 'sales_amount', metric_label: 'Sales amount', unit: GBP,
  current: { start: '2010-12-01T00:00:00+00:00', end: '2011-01-01T00:00:00+00:00', value: '1262598.79', run_id: 'a' },
  previous: { start: '2010-11-01T00:00:00+00:00', end: '2010-12-01T00:00:00+00:00', value: '1470272.48', run_id: 'b' },
  change: '-207673.69', change_percent: '-14.1',
  breakdowns: [{
    dimension_id: 'country', label: 'Country', rows_compared: 30,
    movers: [
      { value: 'United Kingdom', previous: '1275581.14', current: '1153350.42', change: '-122230.72', share_of_change: '58.9' },
      { value: 'Netherlands', previous: '36058.74', current: '8977.08', change: '-27081.66', share_of_change: '13.0' },
    ],
    other: { rows: 28, change: '-58361.31', share_of_change: '28.1' },
  }],
  skipped: [], limits: [], steps: [],
};

test('periods read as a month when they are one whole calendar month, else as dates', () => {
  assert.equal(periodLabel(c.current), 'Dec 2010');
  assert.equal(periodLabel({ start: '2010-12-31T00:00:00+00:00', end: '2011-01-10T00:00:00+00:00' }), '2010-12-31 to before 2011-01-10');
  assert.equal(periodLabel({ start: '2010-10-01T00:00:00+00:00', end: '2011-01-01T00:00:00+00:00' }), '2010-10-01 to before 2011-01-01');
});

test('amounts carry the unit: a currency sign, or the counted thing after the number', () => {
  assert.equal(amount('1262598.79', GBP), '£1,262,598.79');
  assert.equal(amount('-207673.69', GBP), '-£207,673.69');
  assert.equal(amount('431262', { kind: 'count', label: 'units' }), '431,262 units');
  assert.equal(amount('5', null), '5');
});

test('the headline says fell or rose with the percent, and names both periods', () => {
  assert.equal(comparisonHeadline(c), 'Sales amount fell 14.1%, from £1,470,272.48 in Nov 2010 to £1,262,598.79 in Dec 2010.');
  const up = { ...c, change: '10', change_percent: '5', current: { ...c.current, value: '210' }, previous: { ...c.previous, value: '200' }, unit: null };
  assert.equal(comparisonHeadline(up), 'Sales amount rose 5%, from 200 in Nov 2010 to 210 in Dec 2010.');
  const same = { ...c, change: '0', change_percent: '0.0' };
  assert.match(comparisonHeadline(same), /did not change/);
});

test('concentration says where the change sits and never why', () => {
  assert.equal(concentration(c.breakdowns[0], c), 'Country: mostly United Kingdom, 58.9% of the change.');
  const spread = { ...c.breakdowns[0], movers: [{ ...c.breakdowns[0].movers[0], share_of_change: '30.0' }] };
  assert.match(concentration(spread, c), /spread out/);
  assert.doesNotMatch(concentration(c.breakdowns[0], c), /because|due to|caused/i);
  assert.match(concentration(c.breakdowns[0], { ...c, change: '0' }), /no share to give/);
});

test('a mover line gives its change and its share of the total change', () => {
  assert.equal(moverLine(c.breakdowns[0].movers[1], c), 'Netherlands: -£27,081.66 (13% of the change)');
  assert.equal(moverLine({ ...c.breakdowns[0].movers[1], share_of_change: null }, c), 'Netherlands: -£27,081.66');
});

test('the waterfall bridges the earlier total to the later one through each mover and all other rows', () => {
  const steps = waterfallSteps(c.breakdowns[0], c);
  assert.ok(steps);
  assert.deepEqual(steps.map((s) => s.label), ['Nov 2010', 'United Kingdom', 'Netherlands', 'All 28 others', 'Dec 2010']);
  assert.deepEqual(steps.map((s) => s.kind), ['total', 'down', 'down', 'down', 'total']);
  assert.equal(steps[0].start, 0);
  assert.equal(steps[1].start, 1470272.48); // each change floats from where the last one ended
  assert.ok(Math.abs(steps[3].end - 1262598.79) < 0.005);
  assert.equal(steps[4].text, '£1,262,598.79');
  assert.equal(steps[1].text, '-£122,230.72');
});

test('no waterfall when the returned numbers do not add up to the later total, or there is nothing to bridge', () => {
  const off = { ...c, breakdowns: [{ ...c.breakdowns[0], other: { ...c.breakdowns[0].other, change: '-58000.00' } }] };
  assert.equal(waterfallSteps(off.breakdowns[0], off), null);
  assert.equal(waterfallSpec(off.breakdowns[0], off), null);
  const empty = { ...c.breakdowns[0], movers: [], other: { rows: 0, change: '0', share_of_change: null } };
  assert.equal(waterfallSteps(empty, c), null);
  const bad = { ...c, current: { ...c.current, value: 'not a number' } };
  assert.equal(waterfallSteps(c.breakdowns[0], bad), null);
});

test('a rise is drawn up, the spec keeps the bridge order, and the label says it in words without why', () => {
  const up = { ...c, current: { ...c.current, value: '1470282.48' }, change: '10',
    breakdowns: [{ ...c.breakdowns[0], movers: [{ ...c.breakdowns[0].movers[0], change: '15' }], other: { rows: 1, change: '-5', share_of_change: null } }] };
  const steps = waterfallSteps(up.breakdowns[0], up);
  assert.deepEqual(steps?.map((s) => s.kind), ['total', 'up', 'down', 'total']);
  assert.equal(steps?.[2].label, 'All 1 other');
  const spec = waterfallSpec(c.breakdowns[0], c) as { layer: { encoding: { x: { sort: string[] } } }[] };
  assert.deepEqual(spec.layer[0].encoding.x.sort, ['Nov 2010', 'United Kingdom', 'Netherlands', 'All 28 others', 'Dec 2010']);
  const label = waterfallLabel(c.breakdowns[0], c);
  assert.match(label, /^Bridge from Nov 2010 to Dec 2010 by country: United Kingdom: -£122,230.72/);
  assert.doesNotMatch(label, /because|due to|caused/i);
});
