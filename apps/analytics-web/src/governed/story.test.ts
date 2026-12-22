import assert from 'node:assert/strict';
import { test } from 'node:test';

import { answer } from './fixtures';
import { buildStory, compactNumber, followUps, scopePhrases, formatNumber, prettyLabel, storyLineSpec } from './story';

const bar = (rows: (string | number | null)[][], overrides = {}) =>
  answer({ result: { columns: ['dimension_0', 'metric_0'], rows, row_count: rows.length }, visualization: { kind: 'bar', x_column: 0, y_columns: [1], semantic_ids: ['country', 'sales_amount'], row_limit: 50 }, ...overrides });

test('labels come from semantic ids and numbers are grouped', () => {
  assert.equal(prettyLabel('orders.net_revenue'), 'Net revenue');
  assert.equal(prettyLabel('country'), 'Country');
  assert.equal(prettyLabel(undefined), '');
  assert.equal(formatNumber(17712301.637), '17,712,301.64');
  assert.equal(compactNumber(20813918.428), '20.8M');
  assert.equal(compactNumber(5942), null);
});

test('a single number becomes a headline with its exact value kept', () => {
  const story = buildStory(answer({ result: { columns: ['metric_0'], rows: [['20813918.428']], row_count: 1 }, visualization: { kind: 'stat', x_column: null, y_columns: [0], semantic_ids: ['sales_amount'], row_limit: 1 } }));
  assert.equal(story?.kind, 'stat');
  assert.equal(story?.hero.caption, 'Sales amount');
  assert.equal(story?.hero.value, '20,813,918.43');
  assert.equal(story?.hero.exact, '20813918.428');
  assert.equal(story?.hero.compact, '20.8M');
  assert.deepEqual(story?.highlights, []);
});

test('a grouped result is drawn highest to lowest whatever order it arrives in, leads with the true top item, and states only always-valid facts', () => {
  const story = buildStory(bar([['Germany', '431262.461'], ['France', '356944.6'], ['United Kingdom', '17712301.637']]));
  assert.equal(story?.kind, 'bar');
  assert.equal(story?.points.map((p) => p.x).join(','), 'United Kingdom,Germany,France');
  assert.equal(story?.hero.exact, '17712301.637');
  assert.equal(story?.hero.caption, 'Sales amount, top country: United Kingdom');
  assert.equal(story?.hero.value, '17,712,301.64');
  assert.deepEqual(story?.highlights.map((h) => h.label), ['Highest', 'Lowest', 'Highest vs lowest']);
  assert.equal(story?.highlights[2].value, '49.6x');
  assert.ok(!story?.highlights.some((h) => /share|%/.test(h.label + h.value)), 'no share of total: wrong for non-additive metrics');
});

test('the ratio is left out when the lowest is zero or all values are equal', () => {
  assert.ok(!buildStory(bar([['a', 5], ['b', 0]]))?.highlights.some((h) => h.label === 'Highest vs lowest'));
  assert.ok(!buildStory(bar([['a', 5], ['b', 5]]))?.highlights.some((h) => h.label === 'Highest vs lowest'));
});

test('a time series reports peak, latest and the change since the first period', () => {
  const story = buildStory(answer({
    result: { columns: ['dimension_0', 'metric_0'], rows: [['2010-12-01T00:00:00', '100'], ['2011-01-01T00:00:00', '300'], ['2011-02-01T00:00:00', '150']], row_count: 3 },
    visualization: { kind: 'line', x_column: 0, y_columns: [1], semantic_ids: ['invoice_date', 'sales_amount'], row_limit: 50 },
  }));
  assert.equal(story?.kind, 'line');
  assert.deepEqual(story?.highlights, [{ label: 'Peak', value: 'Jan 2011: 300' }, { label: 'Latest', value: 'Feb 2011: 150' }, { label: 'Change since Dec 2010', value: '+50%' }]);
  const spec = storyLineSpec(story!) as { encoding: { x: { type: string } } };
  assert.equal(spec.encoding.x.type, 'temporal');
});

test('a series that is not monthly keeps its dates in the words, and a monthly one keeps its dates for the chart', () => {
  const rows = [['2011-01-03T00:00:00', '10'], ['2011-01-04T00:00:00', '20']];
  const line = buildStory(answer({ result: { columns: ['day', 'm'], rows, row_count: 2 }, visualization: { kind: 'line', x_column: 0, y_columns: [1], semantic_ids: ['day', 'sales_amount'], row_limit: 50 } }));
  assert.match(line?.takeaway ?? '', /in 2011-01-03 to 20 in 2011-01-04/);
  const monthly = buildStory(answer({ result: { columns: ['month', 'm'], rows: [['2011-01-01T00:00:00', '10'], ['2011-02-01T00:00:00', '20']], row_count: 2 }, visualization: { kind: 'line', x_column: 0, y_columns: [1], semantic_ids: ['month', 'sales_amount'], row_limit: 50 } }));
  assert.equal(monthly?.points[0].x, '2011-01-01');
});

test('no story when the result is not plain numbers, has negatives for bars, or there is nothing to draw', () => {
  assert.equal(buildStory(bar([['a', 'n/a']])), null);
  assert.equal(buildStory(bar([['a', null]])), null);
  assert.equal(buildStory(bar([['a', 5], ['b', -2]])), null);
  assert.equal(buildStory(bar([])), null);
  assert.equal(buildStory(answer({ result: null })), null);
  assert.equal(buildStory(answer({ visualization: { kind: 'table', x_column: null, y_columns: [0], semantic_ids: [], row_limit: 50 } })), null);
});

test('a truncated result says so', () => {
  const story = buildStory(bar([['a', 3], ['b', 2]], { result: { columns: ['d', 'm'], rows: [['a', 3], ['b', 2]], row_count: 120 } }));
  assert.equal(story?.note, 'Showing 2 of 120 rows.');
});

test('one group from a grouped question keeps its name in the headline and says there is nothing to compare', () => {
  const story = buildStory(answer({ result: { columns: ['product', 'units'], rows: [['WORLD WAR 2 GLIDERS', '110249']], row_count: 1 }, visualization: { kind: 'bar', x_column: 0, y_columns: [1], semantic_ids: ['product', 'units_sold'], row_limit: 20 } }));
  assert.equal(story?.hero.caption, 'Units sold, product: WORLD WAR 2 GLIDERS');
  assert.equal(story?.hero.value, '110,249');
  assert.match(story?.note ?? '', /nothing to compare/);
});

test('the takeaway states only what the rows prove, and the limits say what the picture cannot', () => {
  const grouped = buildStory(bar([['France', '356944.6'], ['United Kingdom', '17712301.637'], ['Germany', '431262.461']]));
  assert.equal(grouped?.takeaway, 'United Kingdom has the highest sales amount at 17,712,301.64, 49.6x France.');
  assert.match(grouped?.limits[0] ?? '', /only the 3 rows returned/);
  const close = buildStory(bar([['A', '344563.25'], ['B', '322657.48']]));
  assert.equal(close?.takeaway, 'A has the highest sales amount at 344,563.25, 7% above B.');
  const one = buildStory(bar([['Germany', '431262.461']]));
  assert.equal(one?.takeaway, 'Only Germany came back: sales amount is 431,262.46.');
  const total = buildStory(answer({ result: { columns: ['m'], rows: [['20813918.428']], row_count: 1 }, visualization: { kind: 'stat', x_column: null, y_columns: [0], semantic_ids: ['sales_amount'], row_limit: 1 } }));
  assert.equal(total?.takeaway, 'Sales amount is 20,813,918.43.');
  assert.match(total?.limits[0] ?? '', /nothing about trend or comparison/);
  const tie = buildStory(bar([['A', 5], ['B', 5]]));
  assert.equal(tie?.takeaway, 'All 2 country values have the same sales amount: 5.');
});

test('a time series takeaway says rose or fell with the first and last periods, and that it shows what changed, not why', () => {
  const rows = [['2010-12-01T00:00:00', '100'], ['2011-01-01T00:00:00', '80'], ['2011-02-01T00:00:00', '150']];
  const line = buildStory(answer({ result: { columns: ['month', 'm'], rows, row_count: 3 }, visualization: { kind: 'line', x_column: 0, y_columns: [1], semantic_ids: ['month', 'sales_amount'], row_limit: 50 } }));
  assert.equal(line?.takeaway, 'Sales amount rose from 100 in Dec 2010 to 150 in Feb 2011 (+50%); the peak was 150 in Feb 2011.');
  assert.match(line?.limits[0] ?? '', /Dec 2010 to Feb 2011.*not why/);
  assert.match(line?.limits[1] ?? '', /latest period may be only partly covered/);
});

test('follow-ups are complete questions drawn from the answer and the dimensions the person can see, never from outside it', () => {
  const a = bar([['France', '356944.6'], ['United Kingdom', '17712301.637'], ['Germany', '431262.461']], { evidence: { semantic_contract_version: 'v1', metric_ids: ['sales_amount'], dimension_ids: ['country'], result_fingerprint: null } });
  const story = buildStory(a)!;
  const items = followUps(story, a, ['Country', 'Product', 'Month', 'Customer', 'Region']);
  assert.deepEqual(items.map((i) => i.question), ['What is the sales amount for United Kingdom?', 'What is the sales amount for France?', 'Show sales amount by product', 'Show sales amount by month']);
  assert.ok(items.length <= 4);
  const total = answer({ result: { columns: ['m'], rows: [['5']], row_count: 1 }, visualization: { kind: 'stat', x_column: null, y_columns: [0], semantic_ids: ['sales_amount'], row_limit: 1 }, evidence: { semantic_contract_version: 'v1', metric_ids: ['sales_amount'], dimension_ids: [], result_fingerprint: null } });
  assert.deepEqual(followUps(buildStory(total)!, total, []), []);
  assert.deepEqual(followUps(buildStory(total)!, total, ['Country']).map((i) => i.question), ['Show sales amount by country']);
});

test('scope phrases read the evidence filters as plain words, group list values, and join a from and a to bound into a period', () => {
  assert.deepEqual(scopePhrases(undefined), []);
  assert.deepEqual(scopePhrases([]), []);
  assert.deepEqual(scopePhrases([
    { field_id: 'lines.country', operator: 'in', value: 'Germany' }, { field_id: 'lines.country', operator: 'in', value: 'France' }, { field_id: 'lines.country', operator: 'in', value: 'Spain' },
    { field_id: 'lines.qty', operator: 'greater_than', value: 5 },
    { field_id: 'invoice_date', operator: 'greater_than_or_equal', value: '2010-12-01T00:00:00' }, { field_id: 'invoice_date', operator: 'less_than', value: '2011-01-01T00:00:00' },
  ]), ['Invoice date from 2010-12-01 to before 2011-01-01', 'Country is Germany, France or Spain', 'Qty is more than 5']);
  assert.deepEqual(scopePhrases(['A', 'B', 'C', 'D', 'E', 'F', 'G'].map((value) => ({ field_id: 'lines.code', operator: 'not_in', value }))), ['Code is not A, B, C or 4 others']);
  assert.deepEqual(scopePhrases([{ field_id: 'lines.country', operator: 'not_equals', value: 'Atlantis' }]), ['Country is not Atlantis']);
  assert.deepEqual(scopePhrases([{ field_id: 'd', operator: 'greater_than_or_equal', value: '2010-01-01' }]), ['D from 2010-01-01']);
});

test('a yes or no limit reads as a yes or no, and a story carries the metric limits apart from the scope', () => {
  assert.deepEqual(scopePhrases([{ field_id: 'lines.is_cancellation', operator: 'equals', value: false }]), ['Is cancellation: no']);
  const a = bar([['A', 5], ['B', 3]], { evidence: { semantic_contract_version: 'v1', metric_ids: ['m'], dimension_ids: ['country'], limits: [{ field_id: 'lines.is_cancellation', operator: 'equals', value: false }], result_fingerprint: null } });
  assert.deepEqual(buildStory(a)?.always, ['Is cancellation: no']);
  assert.deepEqual(buildStory(a)?.scope, []);
});

test('a story carries the scope from the answer evidence', () => {
  const a = bar([['A', 5], ['B', 3]], { evidence: { semantic_contract_version: 'v1', metric_ids: ['m'], dimension_ids: ['country'], filters: [{ field_id: 'lines.country', operator: 'equals', value: 'A' }], result_fingerprint: null } });
  assert.deepEqual(buildStory(a)?.scope, ['Country is A']);
});

const withUnits = (a: ReturnType<typeof answer>, units: { metric_id: string; kind: string; code?: string; label?: string }[]) =>
  ({ ...a, evidence: { ...a.evidence, units } }) as ReturnType<typeof answer>;
const stat = (id: string, value: string) => answer({ result: { columns: ['metric_0'], rows: [[value]], row_count: 1 }, visualization: { kind: 'stat', x_column: null, y_columns: [0], semantic_ids: [id], row_limit: 1 } });

test('a currency unit puts its sign on the headline, the short form and the sentence; the exact value stays bare', () => {
  const story = buildStory(withUnits(stat('sales_amount', '20813918.428'), [{ metric_id: 'sales_amount', kind: 'currency', code: 'GBP' }]));
  assert.equal(story?.hero.value, '£20,813,918.43');
  assert.equal(story?.hero.compact, '£20.8M');
  assert.equal(story?.hero.exact, '20813918.428');
  assert.equal(story?.takeaway, 'Sales amount is £20,813,918.43.');
});

test('a counted unit is named after the number in the headline and the sentence', () => {
  const story = buildStory(withUnits(stat('units_sold', '431262'), [{ metric_id: 'units_sold', kind: 'count', label: 'units' }]));
  assert.equal(story?.hero.value, '431,262 units');
  assert.equal(story?.takeaway, 'Units sold is 431,262 units.');
});

test('bars and their facts carry the currency sign, and a metric with no stated unit stays a bare number', () => {
  const sterling = buildStory(withUnits(bar([['Germany', '431262.461'], ['United Kingdom', '17712301.637']]), [{ metric_id: 'sales_amount', kind: 'currency', code: 'GBP' }]));
  assert.equal(sterling?.hero.value, '£17,712,301.64');
  assert.equal(sterling?.highlights[0].value, 'United Kingdom: £17,712,301.64');
  assert.equal(sterling?.points[0].text, '£17,712,301.64');
  assert.equal(buildStory(stat('sales_amount', '5'))?.hero.value, '5');
  assert.equal(buildStory(withUnits(stat('sales_amount', '5'), [{ metric_id: 'other', kind: 'currency', code: 'GBP' }]))?.hero.value, '5');
});

const cappedAt = (a: ReturnType<typeof answer>, limit: number) => ({ ...a, evidence: { ...a.evidence, rows_capped_at: limit } }) as ReturnType<typeof answer>;

test('a capped bar answer scopes its highest and lowest to the rows shown and drops the ratio; an uncapped one is unchanged', () => {
  const rows = [['France', '356944.6'], ['United Kingdom', '17712301.637'], ['Germany', '431262.461']];
  const story = buildStory(cappedAt(bar(rows), 3))!;
  assert.deepEqual(story.highlights.map((h) => h.label), ['Highest of the first 3 shown', 'Lowest of the first 3 shown']);
  assert.equal(story.hero.caption, 'Sales amount, top country of the first 3 shown: United Kingdom');
  assert.equal(story.takeaway, 'Among the first 3 rows shown, United Kingdom has the highest sales amount at 17,712,301.64. A row not shown could be higher.');
  const whole = buildStory(bar(rows))!;
  assert.deepEqual(whole.highlights.map((h) => h.label), ['Highest', 'Lowest', 'Highest vs lowest']);
  assert.equal(whole.hero.caption, 'Sales amount, top country: United Kingdom');
  assert.equal(whole.takeaway, 'United Kingdom has the highest sales amount at 17,712,301.64, 49.6x France.');
});

test('a capped answer counts the rows actually drawn, and equal values do not speak for the rows left out', () => {
  const drawn = cappedAt(bar([['a', 5], ['b', 5], ['c', 9]], { visualization: { kind: 'bar', x_column: 0, y_columns: [1], semantic_ids: ['country', 'sales_amount'], row_limit: 2 } }), 3);
  const story = buildStory(drawn)!;
  assert.equal(story.highlights[0].label, 'Highest of the first 2 shown');
  assert.equal(story.takeaway, 'The first 2 rows shown all have the same sales amount: 5. Rows not shown may differ.');
});

test('a capped time series scopes its peak, last period and change to the rows shown; an uncapped one is unchanged', () => {
  const series = answer({
    result: { columns: ['month', 'm'], rows: [['2010-12-01T00:00:00', '100'], ['2011-01-01T00:00:00', '300'], ['2011-02-01T00:00:00', '150']], row_count: 3 },
    visualization: { kind: 'line', x_column: 0, y_columns: [1], semantic_ids: ['month', 'sales_amount'], row_limit: 50 },
  });
  const story = buildStory(cappedAt(series, 3))!;
  assert.deepEqual(story.highlights.map((h) => h.label), ['Peak of the first 3 shown', 'Last shown', 'Change, Dec 2010 to Feb 2011']);
  assert.equal(story.hero.caption, 'Sales amount, peak of the first 3 shown (Jan 2011)');
  assert.equal(story.takeaway, 'Among the first 3 rows shown, sales amount rose from 100 in Dec 2010 to 150 in Feb 2011 (+50%); the highest of these was 300 in Jan 2011.');
  const whole = buildStory(series)!;
  assert.deepEqual(whole.highlights.map((h) => h.label), ['Peak', 'Latest', 'Change since Dec 2010']);
  assert.equal(whole.hero.caption, 'Sales amount, peak (Jan 2011)');
  assert.equal(whole.takeaway, 'Sales amount rose from 100 in Dec 2010 to 150 in Feb 2011 (+50%); the peak was 300 in Jan 2011.');
});
