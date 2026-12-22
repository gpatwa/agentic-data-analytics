import assert from 'node:assert/strict';
import { test } from 'node:test';

import { renderToStaticMarkup } from 'react-dom/server';

import type { RunResponse } from './types';
import { answerRepeatsClaims, EarlierAnswers, FollowUps, LocalSignIn, OutcomeView, StoryView, SuggestedQuestions, type OutcomeActions, TracePanel } from './views';
import { answer } from './fixtures';
import { traceEntry } from './workflow';

const actions: OutcomeActions = { busy: false, replay: null, onClarify() {}, onDecide() {}, onRetry() {}, onReplay() {} };
const base = answer();
const shell = { contract_version: 'v2' as const, query_id: 'q', tenant_id: 't', user_id: 'u', dataset: 'd', generated_at: '2026-10-03T00:00:00Z', assumptions: [] };
const render = (response: RunResponse, overrides: Partial<OutcomeActions> = {}) =>
  renderToStaticMarkup(<OutcomeView response={response} actions={{ ...actions, ...overrides }} />);

test('answer shows narrative, verified claims with cited values, evidence, table, and replay', () => {
  const html = render({ run_id: 'run-1', state: 'terminal', outcome: base });
  assert.match(html, /data-view="answer"/);
  assert.match(html, /Paid brought in 1,200.5./);
  assert.match(html, /Verified in browser/);
  assert.match(html, /orders.status = paid/);
  assert.match(html, /revenue = 1200.5/);
  assert.match(html, /Result fingerprint/);
  assert.match(html, /Replay and verify/);
  assert.match(html, /<td>refunded<\/td>/);
  assert.doesNotMatch(html, /Not verified/);
  assert.doesNotMatch(html, /SELECT/i);
});

test('a claim the browser cannot verify is flagged instead of trusted', () => {
  const forged = { ...base, claims: [{ text: 'Revenue was 9,999.', cites: ['cell:r0c1'] }] };
  const html = render({ run_id: 'run-1', state: 'terminal', outcome: forged });
  assert.match(html, /Not verified/);
  assert.match(html, /9,999 is not in a cited cell/);
});

test('an answer that stopped at its row limit says more rows may exist; one under the limit does not', () => {
  const capped = render({ run_id: 'r', state: 'terminal', outcome: { ...base, evidence: { ...base.evidence, rows_capped_at: 100 } } });
  assert.match(capped, /data-testid="rows-capped"/);
  assert.match(capped, /Only the first 100 rows are shown, and there may be more/);
  const whole = render({ run_id: 'r', state: 'terminal', outcome: base });
  assert.doesNotMatch(whole, /rows-capped/);
});

test('evidence-only answers say so and show no claims', () => {
  const html = render({ run_id: 'r', state: 'terminal', outcome: { ...base, explanation_status: 'evidence_only', claims: [], answer: 'The validated result is returned without narrative.' } });
  assert.match(html, /data-testid="evidence-only"/);
  assert.doesNotMatch(html, /Claims and their evidence/);
});

test('replay verdict is announced', () => {
  const html = render({ run_id: 'r', state: 'terminal', outcome: base }, { replay: { verified: true, message: 'Replay verified: same run.' } });
  assert.match(html, /role="status"[^>]*>Replay verified/);
});

test('clarify offers each certified choice as a button', () => {
  const html = render({ run_id: 'r', state: 'waiting_clarification', outcome: { ...shell, outcome: 'clarify', questions: [{ id: 'time', prompt: 'Select the intended certified time.', free_text_allowed: false, choices: [{ id: 'created_at', label: 'created_at' }, { id: 'status', label: 'status' }] }] } });
  assert.match(html, /data-view="clarify"/);
  assert.match(html, /Select the intended certified time/);
  assert.match(html, />created_at<\/button>/);
});

test('review shows the plan fingerprint and enables decisions only when it is present', () => {
  const review = { ...shell, outcome: 'review' as const, review_id: 'rev-1', plan_fingerprint: 'b'.repeat(64), risk_reasons: ['human_approval'], expires_at: '2026-10-04T00:00:00Z', allowed_actions: ['approve' as const, 'reject' as const] };
  const html = render({ run_id: 'r', state: 'waiting_review', outcome: review });
  assert.match(html, /data-view="review"/);
  assert.match(html, new RegExp('b'.repeat(64)));
  assert.doesNotMatch(html, /disabled/);
  const missing = render({ run_id: 'r', state: 'waiting_review', outcome: { ...review, plan_fingerprint: null } });
  assert.equal((missing.match(/disabled/g) ?? []).length, 2);
  const busy = render({ run_id: 'r', state: 'waiting_review', outcome: review }, { busy: true });
  assert.equal((busy.match(/disabled/g) ?? []).length, 2);
});

test('refusal and failure states explain without leaking internals; retry only when retryable', () => {
  const refuse = render({ run_id: 'r', state: 'terminal', outcome: { ...shell, outcome: 'refuse', reason_code: 'policy_restricted', explanation: 'The request was refused by policy or review.', remediation: null } });
  assert.match(refuse, /data-view="refuse"/);
  assert.match(refuse, /policy_restricted/);
  const failed = (retryable: boolean) => render({ run_id: 'r', state: 'terminal', outcome: { ...shell, outcome: 'failed', error_code: 'query_timeout', message: 'The request exceeded its time budget.', retryable } });
  assert.match(failed(true), /Try again/);
  assert.doesNotMatch(failed(false), /Try again/);
  assert.match(failed(true), /ran out of time/);
});

test('running state is announced politely', () => {
  assert.match(render({ run_id: 'r', state: 'running', outcome: null }), /role="status" aria-live="polite" data-view="running"/);
});

test('trace lists each step in order', () => {
  const entries = [traceEntry('Submitted: running', 'run-1'), traceEntry('Checked result: answer (grounded)', 'run-1', 'detail')];
  const html = renderToStaticMarkup(<TracePanel trace={entries} />);
  assert.ok(html.indexOf('Submitted') < html.indexOf('Checked result'));
  assert.match(renderToStaticMarkup(<TracePanel trace={[]} />), /Nothing has happened yet/);
});

test('local sign-in shows a Sign in button only when the API offers one, and says when signed in or failed', () => {
  const offer = { dev_login: true, label: 'the local test administrator' };
  const html = (props: Partial<Parameters<typeof LocalSignIn>[0]> = {}) => renderToStaticMarkup(<LocalSignIn options={offer} signedIn={false} failed={false} onSignIn={() => {}} {...props} />);
  assert.equal(renderToStaticMarkup(<LocalSignIn options={null} signedIn={false} failed={false} onSignIn={() => {}} />), '');
  assert.equal(renderToStaticMarkup(<LocalSignIn options={{ dev_login: false, label: '' }} signedIn={false} failed={false} onSignIn={() => {}} />), '');
  assert.match(html(), /Sign in<\/button>/);
  assert.match(html(), /or paste a token below/);
  assert.match(html({ signedIn: true }), /Signed in<\/button>/);
  assert.match(html({ signedIn: true }), /disabled/);
  assert.match(html({ failed: true }), /Sign in failed\. Paste a token instead/);
});

test('suggested questions list each question as a button, and show nothing when there are none', () => {
  const html = renderToStaticMarkup(<SuggestedQuestions questions={['What is our total sales amount?', 'How many invoices have we had?']} onPick={() => {}} />);
  assert.match(html, /Suggested questions/);
  assert.match(html, /<button type="button">What is our total sales amount\?<\/button>/);
  assert.match(html, /How many invoices have we had\?/);
  assert.equal(renderToStaticMarkup(<SuggestedQuestions questions={[]} onPick={() => {}} />), '');
});

test('the answer leads with the story (headline, facts, bars), keeps the written statement, and moves the exact table into a collapsible', () => {
  const html = render({ run_id: 'run-1', state: 'terminal', outcome: base });
  assert.match(html, /data-view="story"/);
  assert.match(html, /Revenue, top status: orders\.status|Revenue, top status: paid/);
  assert.match(html, /gv-bar-fill/);
  assert.match(html, /Highest vs lowest/);
  assert.match(html, /In words/);
  assert.match(html, /Paid brought in 1,200.5./);
  assert.match(html, /<details class="gv-details">/);
  assert.match(html, /Statement checked against the result/);
});

test('without a usable visualization the answer falls back to the table and shows no story', () => {
  const html = render({ run_id: 'run-1', state: 'terminal', outcome: { ...base, visualization: null } });
  assert.doesNotMatch(html, /data-view="story"/);
  assert.doesNotMatch(html, /gv-details/);
  assert.match(html, /<table>/);
});

test('the badge appears only when the statement was checked', () => {
  const story = { kind: 'stat' as const, metric: 'M', dimension: null, hero: { caption: 'M', value: '5', exact: '5', compact: null }, highlights: [], points: [], note: null, takeaway: "M is 5.", limits: [], scope: [], always: [] };
  assert.match(renderToStaticMarkup(<StoryView story={story} verified contract="v1" />), /Statement checked against the result, contract v1/);
  assert.doesNotMatch(renderToStaticMarkup(<StoryView story={story} verified={false} contract="v1" />), /checked against/);
});

test('the answer leads with the question and a takeaway, then shows how far to trust it and what it does not tell you', () => {
  const story = { kind: 'stat' as const, metric: 'M', dimension: null, hero: { caption: 'M', value: '5', exact: '5', compact: null }, highlights: [], points: [], note: null, takeaway: 'M is 5.', limits: ['One figure only.'], scope: ['Country is Germany'], always: [] };
  const html = renderToStaticMarkup(<StoryView story={story} verified={false} contract="v1" question="What is M?" reading="M, no filter" rows={1} />);
  assert.match(html, /You asked<\/span> What is M\?/);
  assert.match(html, /data-testid="takeaway">M is 5\./);
  assert.match(html, /Certified definitions, contract v1/);
  assert.match(html, /Figures are exact; the written statement was not verified/);
  assert.match(html, /1 row from the data/);
  assert.match(html, /You confirmed this reading:<\/strong> M, no filter/);
  assert.match(html, /What this does not tell you/);
  assert.match(html, /One figure only\./);
});

test('the written statement is shown once: its claim carries it, and a different statement is still shown', () => {
  const same = render({ run_id: 'run-1', state: 'terminal', outcome: base });
  assert.equal((same.match(/Paid brought in 1,200\.5\./g) ?? []).length, 1);
  const different = render({ run_id: 'run-1', state: 'terminal', outcome: { ...base, answer: 'Paid led the month.' } });
  assert.match(different, /gv-answer">Paid led the month\./);
  assert.equal(answerRepeatsClaims('A.  B.', [{ text: 'A.' }, { text: 'B.' }]), true);
  assert.equal(answerRepeatsClaims('Anything', []), false);
});

test('the exact table is headed with readable names, and the evidence sits in a collapsible behind the story', () => {
  const html = render({ run_id: 'run-1', state: 'terminal', outcome: { ...base, result: { columns: ['dimension_0', 'metric_0'], rows: [['paid', '1200.5'], ['refunded', '300']], row_count: 2 } } });
  assert.match(html, /<th title="dimension_0">Status<\/th><th title="metric_0">Revenue<\/th>/);
  assert.match(html, /<details class="gv-evidence-details"><summary>Evidence and replay<\/summary>/);
  const plain = render({ run_id: 'run-1', state: 'terminal', outcome: { ...base, visualization: null } });
  assert.match(plain, /<details class="gv-evidence-details" open="">/);
});

test('follow-ups appear under a story only when the screen can act on them, as plain buttons that fill the box', () => {
  const run = { run_id: 'run-1', state: 'terminal' as const, outcome: base };
  assert.doesNotMatch(render(run), /data-view="follow-ups"/);
  const withFollowUps = renderToStaticMarkup(<OutcomeView response={run} actions={actions} dimensions={['Month']} onFollowUp={() => undefined} />);
  assert.match(withFollowUps, /data-view="follow-ups"/);
  assert.match(withFollowUps, /asked as a new question; nothing is carried over/);
  assert.match(withFollowUps, /title="Show revenue by month"/);
  assert.equal(renderToStaticMarkup(<FollowUps items={[]} onPick={() => undefined} />), '');
});

test('earlier answers list the question and its takeaway, and nothing when there are none', () => {
  assert.equal(renderToStaticMarkup(<EarlierAnswers items={[]} onOpen={() => undefined} />), '');
  const html = renderToStaticMarkup(<EarlierAnswers items={[{ runId: 'r1', question: 'What is X?', summary: 'X is 5.' }]} onOpen={() => undefined} />);
  assert.match(html, /Earlier in this visit/);
  assert.match(html, /<strong>What is X\?<\/strong><span>X is 5\.<\/span>/);
});

test('the answer states what the question applied, or that nothing was applied', () => {
  const story = { kind: 'stat' as const, metric: 'M', dimension: null, hero: { caption: 'M', value: '5', exact: '5', compact: null }, highlights: [], points: [], note: null, takeaway: 'M is 5.', limits: [], scope: ['Country is Germany', 'Invoice date from 2010-12-01 to 2010-12-31'], always: [] };
  assert.match(renderToStaticMarkup(<StoryView story={story} verified contract="v1" />), /Applied from your question:<\/strong> Country is Germany; Invoice date from 2010-12-01 to 2010-12-31/);
  assert.match(renderToStaticMarkup(<StoryView story={{ ...story, scope: [] }} verified contract="v1" />), /no filter or time period/);
  assert.doesNotMatch(renderToStaticMarkup(<StoryView story={story} verified contract="v1" />), /Always applied/);
  assert.match(renderToStaticMarkup(<StoryView story={{ ...story, always: ['Is cancellation: no'] }} verified contract="v1" />), /Always applied by this metric:<\/strong> Is cancellation: no/);
});

test('the feedback box is offered on an answer only when feedback is wired, and shows the question first', () => {
  const run = { run_id: 'run-1', state: 'terminal' as const, outcome: base };
  assert.doesNotMatch(render(run), /Was this answer right/);
  const html = render(run, { onFeedback: async () => undefined });
  assert.match(html, /data-testid="feedback"/);
  assert.match(html, /Was this answer right\?/);
  assert.match(html, /No, this is wrong/);
});

test('the trace shows how an answer was made above the events, and only for an answer', () => {
  const entries = [{ at: '2026-10-03T10:00:00.000Z', label: 'Submitted' }];
  const html = renderToStaticMarkup(<TracePanel trace={entries} answer={base} question="Revenue by status?" />);
  assert.match(html, /data-testid="how-made"/);
  assert.match(html, /How this answer was made/);
  assert.ok(html.indexOf('How this answer was made') < html.indexOf('Submitted'));
  assert.match(html, /Revenue by status\?/);
  assert.doesNotMatch(renderToStaticMarkup(<TracePanel trace={entries} />), /How this answer was made/);
});

test('a refusal after a no to the reading says nothing was run and keeps the server detail below; otherwise it reads as before', () => {
  const refused = { run_id: 'r', state: 'terminal' as const, outcome: { ...shell, outcome: 'refuse' as const, reason_code: 'unsupported_request', explanation: 'metric not in question:sales amount.', remediation: 'Rephrase the question.' } };
  const declined = renderToStaticMarkup(<OutcomeView response={refused} actions={actions} declined />);
  assert.match(declined, /data-declined="true"/);
  assert.match(declined, /Nothing was run/);
  assert.match(declined, /You said that was not what you meant, so I did not run it/);
  assert.match(declined, /Detail: metric not in question:sales amount\. \(reason: unsupported_request\)/);
  const plain = renderToStaticMarkup(<OutcomeView response={refused} actions={actions} />);
  assert.match(plain, /Not answered/);
  assert.doesNotMatch(plain, /Nothing was run/);
});

test('a total over a period offers the comparison, and the comparison view shows the change, where it sits and how it was made', async () => {
  const { CompareBox, ComparisonView, offersComparison } = await import('./views');
  const { buildStory } = await import('./story');
  const stat = answer({
    result: { columns: ['metric_0'], rows: [['1262598.79']], row_count: 1 },
    visualization: { kind: 'stat', x_column: null, y_columns: [0], semantic_ids: ['sales_amount'], row_limit: 1 },
    evidence: { ...base.evidence, filters: [{ field_id: 'invoice_date', operator: 'greater_than_or_equal', value: '2010-12-01' }, { field_id: 'invoice_date', operator: 'less_than', value: '2011-01-01' }] },
  });
  assert.equal(offersComparison(buildStory(stat), stat), true);
  assert.equal(offersComparison(buildStory(answer()), answer()), false); // a grouped answer is not a single total
  const noPeriod = { ...stat, evidence: { ...stat.evidence, filters: [] } };
  assert.equal(offersComparison(buildStory(noPeriod), noPeriod), false);

  const html = render({ run_id: 'r', state: 'terminal', outcome: stat }, { onComparePlan: async () => { throw new Error('x'); }, onCompare: async () => { throw new Error('x'); } });
  assert.match(html, /Compare with the period before/);
  assert.doesNotMatch(render({ run_id: 'r', state: 'terminal', outcome: stat }), /Compare with the period before/); // not offered without the actions (the demo)

  const result = {
    recipe: 'compare_periods' as const, metric_id: 'sales_amount', metric_label: 'Sales amount', unit: { kind: 'currency', code: 'GBP' },
    current: { start: '2010-12-01T00:00:00+00:00', end: '2011-01-01T00:00:00+00:00', value: '1262598.79', run_id: 'a' },
    previous: { start: '2010-11-01T00:00:00+00:00', end: '2010-12-01T00:00:00+00:00', value: '1470272.48', run_id: 'b' },
    change: '-207673.69', change_percent: '-14.1',
    breakdowns: [{ dimension_id: 'country', label: 'Country', rows_compared: 3, movers: [{ value: 'United Kingdom', previous: '10', current: '5', change: '-5', share_of_change: '60.0' }], other: { rows: 2, change: '-3', share_of_change: '40.0' } }],
    skipped: [{ dimension_id: 'product', label: 'Product', reason: 'too_many_values' }],
    limits: ['This says where the change is concentrated, not why it happened.'], steps: [{ run_id: 'b', what: 'Sales amount for the earlier period', fingerprint: 'f' }],
  };
  const view = renderToStaticMarkup(<ComparisonView comparison={result} />);
  assert.match(view, /Sales amount fell 14.1%/);
  assert.match(view, /Country: mostly United Kingdom/);
  assert.match(view, /All 2 other rows together/);
  assert.match(view, /By product: this has too many values to compare completely/);
  assert.match(view, /not why it happened/);
  assert.match(view, /How this was made/);
  assert.doesNotMatch(view, /data-testid="waterfall"/); // this fixture's movers do not add up to the totals, so there is no picture
  const addsUp = { ...result, breakdowns: [{ ...result.breakdowns[0], movers: [{ ...result.breakdowns[0].movers[0], change: '-150000.00' }], other: { rows: 2, change: '-57673.69', share_of_change: '27.8' } }] };
  const drawn = renderToStaticMarkup(<ComparisonView comparison={addsUp} />);
  assert.match(drawn, /data-testid="waterfall"/);
  assert.match(drawn, /role="img" aria-label="Bridge from Nov 2010 to Dec 2010 by country: United Kingdom: -£150,000/);
  assert.match(drawn, /All 2 other rows together/); // the words stay under the picture
  assert.ok(CompareBox);
});

const standard = answer({
  certified: false, answer: 'The result is 3.91.', explanation_status: 'evidence_only', claims: [],
  result: { columns: ['average_unit_price'], rows: [['3.91']], row_count: 1 },
  visualization: { kind: 'stat', x_column: null, y_columns: [], semantic_ids: [], row_limit: 1 },
  evidence: { semantic_contract_version: null, metric_ids: [], dimension_ids: [], result_fingerprint: null,
    generated_sql: 'SELECT ROUND(AVG(unit_price), 2) AS average_unit_price FROM online_retail_ii', reading: 'The average unit price over sold lines.',
    model_version: 'recorded replies', prompt_version: 'standard-sql-v1' },
  assumptions: ['Standard answer: the model wrote this query and no certified definition covers the question.'],
});

test('a standard answer is labelled not certified on the number and shows the reading and the query', () => {
  const html = render({ run_id: 'r', state: 'terminal', outcome: standard }, { onFeedback: async () => {}, onComparePlan: async () => ({}) as never, onCompare: async () => ({}) as never });
  assert.match(html, /data-certified="false"/);
  assert.match(html, /Standard answer: not certified/);
  assert.match(html, /<strong class="gv-hero-value">3.91<\/strong><span class="gv-badge warn">Not certified<\/span>/);
  assert.match(html, /The model read this as:.*The average unit price over sold lines\./);
  assert.match(html, /data-testid="standard-sql"><code>SELECT ROUND\(AVG\(unit_price\), 2\)/);
  assert.doesNotMatch(html, /Certified definitions, contract/);
  assert.doesNotMatch(html, /Compare with the period before|Was this answer right|Replay and verify/);
});

test('"Verify and certify" shows on a standard answer only for a certifier, never on a certified answer', () => {
  const certifier = { onCertifyPreview: async () => ({}) as never, onCertify: async () => ({}) as never };
  assert.match(render({ run_id: 'r', state: 'terminal', outcome: standard }, certifier), /data-testid="certify-box".*Verify and certify/);
  assert.doesNotMatch(render({ run_id: 'r', state: 'terminal', outcome: standard }), /certify-box|Verify and certify/);
  assert.doesNotMatch(render({ run_id: 'r', state: 'terminal', outcome: base }, certifier), /certify-box|Verify and certify/);
});

test('a standard answer with several rows shows the table', () => {
  const html = render({ run_id: 'r', state: 'terminal', outcome: { ...standard, answer: 'The query returned 2 rows.', result: { columns: ['stock_code', 'units_sold'], rows: [['23843', 80995], ['23166', 78033]], row_count: 2 } } });
  assert.match(html, /The query returned 2 rows\./);
  assert.match(html, /<td>23843<\/td><td>80995<\/td>/);
});

test('a refusal says when a standard answer was tried and why it is not shown', () => {
  const html = render({ run_id: 'r', state: 'terminal', outcome: { ...shell, outcome: 'refuse', reason_code: 'unsupported_request', explanation: 'This question is not one the certified analytics can answer.', remediation: null,
    assumptions: ['A standard answer was tried and is not shown: the safety check rejected the query: column is restricted: customer_id.'] } });
  assert.match(html, /data-testid="standard-tried">A standard answer was tried and is not shown: the safety check rejected the query: column is restricted: customer_id\./);
});

test('a certified answer is unchanged', () => {
  const html = render({ run_id: 'r', state: 'terminal', outcome: base });
  assert.doesNotMatch(html, /Standard answer|data-certified="false"/);
});
