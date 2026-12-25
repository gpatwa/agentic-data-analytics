import assert from 'node:assert/strict';
import { test } from 'node:test';

import { canCertify, certify, CertifyError, type CertifyPreview, draftLine, previewCertify } from './certify';
import type { GovernedConfig } from './types';

const config: GovernedConfig = { baseUrl: 'http://api', token: 'tok', purpose: 'analytics' };
const reply = (status: number, body: unknown) => (async () => new Response(JSON.stringify(body), { status })) as unknown as typeof fetch;

test('only a certifier sees the panel: the probe is true on 200 and false otherwise, and never throws', async () => {
  assert.equal(await canCertify(config, reply(200, { candidates: [] })), true);
  assert.equal(await canCertify(config, reply(403, { detail: { code: 'certifier_role_required' } })), false);
  assert.equal(await canCertify(config, (async () => { throw new Error('down'); }) as unknown as typeof fetch), false);
  let called = false;
  assert.equal(await canCertify({ ...config, demoVisitor: 'visitor-1' }, (async () => { called = true; return new Response('{}'); }) as unknown as typeof fetch), false);
  assert.equal(called, false);
});

test('preview and certify post to the run and send the fingerprint', async () => {
  const seen: { url: string; body: string }[] = [];
  const spy = (async (url: string, init: RequestInit) => { seen.push({ url, body: String(init.body) }); return new Response(JSON.stringify({ ok: 1 }), { status: 200 }); }) as unknown as typeof fetch;
  await previewCertify(config, 'run 1', undefined, spy);
  await certify(config, 'run 1', { metric_id: 'units', display_name: 'Units' }, 'f'.repeat(64), spy);
  assert.equal(seen[0].url, 'http://api/api/v2/analytics/runs/run%201/certify/preview');
  assert.equal(seen[0].body, '{}');
  assert.equal(seen[1].url, 'http://api/api/v2/analytics/runs/run%201/certify');
  assert.deepEqual(JSON.parse(seen[1].body), { metric_id: 'units', display_name: 'Units', fingerprint: 'f'.repeat(64) });
});

test('server refusals become plain words', async () => {
  await assert.rejects(certify(config, 'r', { metric_id: 'a1', display_name: 'A' }, 'x', reply(403, { detail: { code: 'own_answer', detail: '' } })), (e: unknown) => e instanceof CertifyError && /someone else has to certify/.test(e.message));
  await assert.rejects(certify(config, 'r', { metric_id: 'a1', display_name: 'A' }, 'x', reply(409, { detail: { code: 'checks_failed', detail: 'the rows differ' } })), /did not pass.*the rows differ/);
  await assert.rejects(previewCertify(config, 'r', undefined, reply(503, { detail: 'certify_not_configured' })), /not turned on here/);
  await assert.rejects(previewCertify(config, 'r', undefined, reply(500, {})), /request failed \(500\)/);
});

test('the draft line names the measure and every condition', () => {
  const preview = {
    draft: {
      version: '2026-12-07.1', added: { fields: [], filters: ['units_where_1'], dimensions: [], metric: ['units'] },
      metric: { id: 'units', aggregation: 'sum', measure_field_id: 'online_retail.quantity', required_filter_ids: ['completed_sales', 'units_where_1'] },
      filters: [{ id: 'units_where_1', field_id: 'online_retail.quantity', operator: 'greater_than', literal_value: 0 }],
    },
  } as unknown as CertifyPreview;
  assert.equal(draftLine(preview), 'sum of quantity, on completed sales (already certified) and quantity greater than 0');
  assert.equal(draftLine({ draft: null } as unknown as CertifyPreview), '');
});
