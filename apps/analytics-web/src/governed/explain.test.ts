import assert from 'node:assert/strict';
import { test } from 'node:test';

import { howAnswerWasMade } from './explain';
import { answer } from './fixtures';

const titles = (steps: { title: string }[]) => steps.map((s) => s.title);

test('the steps read from the answer: question, reading, contract, limits, run, result and checks, in order', () => {
  const a = answer({ evidence: { semantic_contract_version: 'v1', metric_ids: ['orders.revenue'], dimension_ids: ['orders.status'], filters: [{ field_id: 'lines.country', operator: 'equals', value: 'Germany' }], limits: [{ field_id: 'lines.is_cancellation', operator: 'equals', value: false }], result_fingerprint: 'abcdef0123456789'.repeat(4) } });
  const steps = howAnswerWasMade(a, { question: 'Revenue by status in Germany?' });
  assert.deepEqual(titles(steps), ['You asked', 'Read as', 'Defined by', 'Limited to', 'Checked and run', 'Came back', 'Explained']);
  assert.equal(steps[1].text, 'Revenue, grouped by status.');
  assert.match(steps[3].text, /From your question: Country is Germany\. Always, for this metric: Is cancellation: no\./);
  assert.match(steps[5].text, /^2 rows\. Result fingerprint abcdef012345,/);
  assert.equal(steps[6].text, '1 of 1 statement checked against the result in your browser.');
});

test('a confirmed reading replaces the derived one, and with nothing known the steps still say so plainly', () => {
  const steps = howAnswerWasMade(answer(), { reading: 'Goods sales (the sum of line amount)' });
  assert.match(steps.find((s) => s.title === 'Read as')!.text, /^Goods sales \(the sum of line amount\)\. You confirmed this before anything ran\.$/);
  assert.equal(titles(steps)[0], 'Read as');
  assert.match(howAnswerWasMade(answer(), { reading: 'Sales amount; limited to invoice date from 2010-12-01.' })[0].text, /2010-12-01\. You confirmed/);  // no doubled full stop
  const none = howAnswerWasMade(answer({ evidence: { semantic_contract_version: null, metric_ids: [], dimension_ids: [], result_fingerprint: null } }));
  assert.equal(titles(none).includes('Defined by'), false);
  assert.match(none.find((s) => s.title === 'Limited to')!.text, /^Nothing from your question/);
  assert.equal(none.find((s) => s.title === 'Came back')!.text, '2 rows.');
});

test('an answer with no verified narrative says so, and each assumption is listed', () => {
  const steps = howAnswerWasMade(answer({ explanation_status: 'evidence_only', claims: [], assumptions: ['Treated blank as zero.'] }));
  assert.match(steps.find((s) => s.title === 'Explained')!.text, /only the evidence is shown/);
  assert.deepEqual(steps.filter((s) => s.title === 'Assumed').map((s) => s.text), ['Treated blank as zero.']);
});
