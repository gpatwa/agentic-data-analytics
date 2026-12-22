import { useEffect, useMemo, useRef, useState } from 'react';
import type { VisualizationSpec } from 'vega-embed';

import type { AnswerOutcome, ClarifyOutcome, FailedOutcome, RefuseOutcome, ReviewOutcome, RunResponse, TraceEntry } from './types';
import { buildStory, type FollowUp, followUps, prettyLabel, type Story, storyLineSpec } from './story';
import { howAnswerWasMade } from './explain';
import { amount, type Comparison, type ComparisonPlan, comparisonHeadline, concentration, moverLine, periodLabel, SKIP_REASONS, waterfallLabel, waterfallSpec } from './compare';
import { CHECK_LABELS, type Certified, type CertifyNames, type CertifyPreview, draftLine } from './certify';
import { chartSpec, columnLabels, failureCopy, FEEDBACK_REASONS, groundClaim, type ReplayVerdict, viewKind } from './workflow';

export interface OutcomeActions {
  busy: boolean;
  onClarify: (ambiguityCode: string, selectedId: string) => void;
  onDecide: (decision: 'approved' | 'rejected', planFingerprint: string) => void;
  onRetry: () => void;
  onReplay: () => void;
  replay: ReplayVerdict | null;
  /** Record a verdict on this run; absent where feedback is not offered (the public demo). */
  onFeedback?: (verdict: 'correct' | 'incorrect', reasonCode: string, note: string) => Promise<void>;
  /** The comparison with the period before; absent where it is not offered (the public demo). Both reject with a plain-words message. */
  onComparePlan?: () => Promise<ComparisonPlan>;
  onCompare?: () => Promise<Comparison>;
  /** "Verify and certify" a standard answer; present only for a certifier (the server answered its certifier-only list). Both reject with plain words. */
  onCertifyPreview?: (names?: CertifyNames) => Promise<CertifyPreview>;
  onCertify?: (names: CertifyNames, fingerprint: string) => Promise<Certified>;
}

/** A certifier checks a standard answer and, if every check passes, certifies it as a new definition. The asker never sees this unless they are a certifier. */
export function CertifyBox({ onPreview, onCertify }: { onPreview: (names?: CertifyNames) => Promise<CertifyPreview>; onCertify: (names: CertifyNames, fingerprint: string) => Promise<Certified> }) {
  const [preview, setPreview] = useState<CertifyPreview | null>(null);
  const [names, setNames] = useState<CertifyNames>({ metric_id: '', display_name: '' });
  const [checked, setChecked] = useState(false); // the preview matches the names in the boxes
  const [done, setDone] = useState<Certified | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  async function check(withNames?: CertifyNames) {
    setBusy(true); setError('');
    try {
      const result = await onPreview(withNames);
      setPreview(result); setChecked(true);
      if (!withNames) setNames({ metric_id: result.metric_id, display_name: result.display_name });
    } catch (failure) { setError(failure instanceof Error ? failure.message : 'The check failed.'); } finally { setBusy(false); }
  }
  async function approve() {
    if (!preview?.fingerprint) return;
    setBusy(true); setError('');
    try { setDone(await onCertify(names, preview.fingerprint)); } catch (failure) { setError(failure instanceof Error ? failure.message : 'Certifying failed.'); } finally { setBusy(false); }
  }
  if (done) return <p className="gv-certified" role="status" data-testid="certified"><span className="gv-badge ok">Certified</span> As <strong>{done.metric_id}</strong> in definitions version {done.version}, by {done.certified_by}. Version {done.previous_version} is unchanged.</p>;
  return (
    <div className="gv-certify" data-testid="certify-box">
      {!preview && <button disabled={busy} onClick={() => void check()}>Verify and certify</button>}
      {preview && (
        <>
          <ul className="gv-certify-checks" aria-label="Checks">
            {preview.checks.map((c) => <li key={c.check} className={c.passed ? 'ok' : 'bad'}><span className={c.passed ? 'gv-badge ok' : 'gv-badge bad'}>{c.passed ? 'Passed' : 'Failed'}</span> {CHECK_LABELS[c.check] ?? c.check}: {c.detail}</li>)}
          </ul>
          {preview.why_not.length > 0 && <div className="gv-certify-why" role="alert"><strong>It cannot be certified as it stands:</strong><ul>{preview.why_not.map((w) => <li key={w}>{w}</li>)}</ul></div>}
          {preview.draft && (
            <>
              <p className="gv-certify-draft">The definition: <strong>{draftLine(preview)}</strong>. New version {preview.draft.version} (now {preview.base_version}). The query itself is not stored.</p>
              <label>Id<input value={names.metric_id} onChange={(e) => { setNames({ ...names, metric_id: e.target.value }); setChecked(false); }} /></label>
              <label>Name people use<input value={names.display_name} onChange={(e) => { setNames({ ...names, display_name: e.target.value }); setChecked(false); }} /></label>
              {checked
                ? <button disabled={busy || !preview.certifiable || !preview.fingerprint} onClick={() => void approve()}>Certify as a new definition</button>
                : <button disabled={busy} onClick={() => void check(names)}>Check again with these names</button>}
            </>
          )}
        </>
      )}
      {error && <p className="gv-error" role="alert">{error}</p>}
    </div>
  );
}

/** A total over a period can be compared with the period before it. The server decides for real; this only decides whether to offer the button. */
export const offersComparison = (story: Story | null, outcome: AnswerOutcome): boolean => {
  const filters = outcome.evidence.filters ?? [];
  return story?.kind === 'stat' && story.dimension === null
    && filters.some((f) => f.operator.startsWith('greater_than')) && filters.some((f) => f.operator.startsWith('less_than'));
};

/** "Compare with the period before": say what will run, ask, then show where the change is concentrated. Every step is an ordinary governed run. */
export function CompareBox({ onPlan, onRun }: { onPlan: () => Promise<ComparisonPlan>; onRun: () => Promise<Comparison> }) {
  const [step, setStep] = useState<'idle' | 'planning' | 'confirm' | 'running' | 'done' | 'failed'>('idle');
  const [plan, setPlan] = useState<ComparisonPlan | null>(null);
  const [result, setResult] = useState<Comparison | null>(null);
  const [problem, setProblem] = useState('');
  const fail = (failure: unknown) => { setProblem(failure instanceof Error ? failure.message : 'Something went wrong.'); setStep('failed'); };
  if (step === 'done' && result) return <ComparisonView comparison={result} />;
  return (
    <div className="gv-compare" data-testid="compare">
      {(step === 'idle' || step === 'failed' || step === 'planning') && (
        <button type="button" disabled={step === 'planning'} onClick={() => { setStep('planning'); onPlan().then((p) => { setPlan(p); setStep('confirm'); }, fail); }}>
          Compare with the period before
        </button>
      )}
      {step === 'failed' && <small className="gv-problems" role="alert">{problem}</small>}
      {(step === 'confirm' || step === 'running') && plan && (
        <div data-testid="compare-plan">
          <p>
            I will compare <strong>{plan.metric_label.toLowerCase()}</strong> in <strong>{periodLabel(plan.current)}</strong> with <strong>{periodLabel(plan.previous)}</strong>
            {plan.dimensions.length > 0 && <>, and look at it by {plan.dimensions.map((d) => d.label.toLowerCase()).join(' and ')}</>}.
            That runs {plan.steps} more governed {plan.steps === 1 ? 'question' : 'questions'}. It shows where the change is, not why it happened.
          </p>
          <div className="gv-actions">
            <button type="button" disabled={step === 'running'} onClick={() => { setStep('running'); onRun().then((r) => { setResult(r); setStep('done'); }, fail); }}>
              {step === 'running' ? 'Running' : 'Yes, run the comparison'}
            </button>
            <button type="button" disabled={step === 'running'} onClick={() => setStep('idle')}>No</button>
          </div>
        </div>
      )}
    </div>
  );
}

export function ComparisonView({ comparison: c }: { comparison: Comparison }) {
  const bridges = useMemo(() => c.breakdowns.map((b) => ({ spec: waterfallSpec(b, c), label: waterfallLabel(b, c) })), [c]); // built once per comparison, so the chart is not redrawn on every render
  return (
    <div className="gv-compare-result" data-testid="comparison">
      <h2>Compared with the period before</h2>
      <p className="gv-takeaway" data-testid="comparison-headline">{comparisonHeadline(c)}</p>
      <dl className="gv-facts">
        <div><dt>{periodLabel(c.previous)}</dt><dd>{amount(c.previous.value, c.unit)}</dd></div>
        <div><dt>{periodLabel(c.current)}</dt><dd>{amount(c.current.value, c.unit)}</dd></div>
        <div><dt>Change</dt><dd>{amount(c.change, c.unit)}{c.change_percent !== null ? ` (${Number(c.change_percent) > 0 ? '+' : ''}${c.change_percent}%)` : ''}</dd></div>
      </dl>
      {c.breakdowns.map((b, i) => (
        <div key={b.dimension_id} data-testid={`breakdown-${b.dimension_id}`}>
          <h3>By {b.label.toLowerCase()}</h3>
          <p>{concentration(b, c)}</p>
          <Waterfall spec={bridges[i].spec} label={bridges[i].label} />
          <ul>
            {b.movers.map((m) => <li key={m.value}>{moverLine(m, c)}</li>)}
            {b.other.rows > 0 && <li>All {b.other.rows} other rows together: {amount(b.other.change, c.unit)}</li>}
          </ul>
        </div>
      ))}
      {c.skipped.map((s) => <p key={s.dimension_id} className="gv-note">By {s.label.toLowerCase()}: this {SKIP_REASONS[s.reason] ?? 'could not be compared, so it is left out.'}</p>)}
      <ul className="gv-limits">{c.limits.map((text) => <li key={text}>{text}</li>)}</ul>
      <details className="gv-details">
        <summary>How this was made ({c.steps.length} governed runs)</summary>
        <ol>{c.steps.map((s) => <li key={s.run_id}>{s.what}. Run <code>{s.run_id}</code></li>)}</ol>
      </details>
    </div>
  );
}

/** "Was this right?" for one answer: a yes, or a no with the reason in plain words. It records a verdict against the run; it never changes the answer or anything else. */
export function FeedbackBox({ onSubmit }: { onSubmit: (verdict: 'correct' | 'incorrect', reasonCode: string, note: string) => Promise<void> }) {
  const [step, setStep] = useState<'ask' | 'reason' | 'sending' | 'sent' | 'failed'>('ask');
  const [reason, setReason] = useState('wrong_metric');
  const [note, setNote] = useState('');
  const send = (verdict: 'correct' | 'incorrect') => {
    setStep('sending');
    onSubmit(verdict, reason, note).then(() => setStep('sent'), () => setStep('failed'));
  };
  if (step === 'sent') return <p className="gv-feedback" data-testid="feedback-sent">Thanks. Your answer is recorded against this run's evidence. It does not change anything by itself.</p>;
  return (
    <div className="gv-feedback" data-testid="feedback">
      {step === 'ask' && (
        <>
          <span>Was this answer right?</span>
          <button type="button" onClick={() => send('correct')}>Yes</button>
          <button type="button" onClick={() => setStep('reason')}>No, this is wrong</button>
        </>
      )}
      {(step === 'reason' || step === 'failed' || step === 'sending') && (
        <>
          <label>What was wrong?
            <select value={reason} onChange={(event) => setReason(event.target.value)} disabled={step === 'sending'}>
              {FEEDBACK_REASONS.map((item) => <option key={item.code} value={item.code}>{item.label}</option>)}
            </select>
          </label>
          <label>Anything to add? (optional)
            <textarea value={note} maxLength={2000} rows={2} onChange={(event) => setNote(event.target.value)} disabled={step === 'sending'} />
          </label>
          <button type="button" onClick={() => send('incorrect')} disabled={step === 'sending'}>{step === 'sending' ? 'Sending' : 'Send'}</button>
          {step === 'failed' && <small className="gv-problems" role="alert">Could not record that. Try again.</small>}
        </>
      )}
    </div>
  );
}

export function OutcomeView({ response, actions, question, reading, dimensions, onFollowUp, declined }: { response: RunResponse; actions: OutcomeActions; question?: string; reading?: string; dimensions?: string[]; onFollowUp?: (question: string) => void; declined?: boolean }) {
  const outcome = response.outcome;
  switch (viewKind(response)) {
    case 'running':
      return (
        <section className="gv-card" role="status" aria-live="polite" data-view="running">
          <h2>Working on it</h2>
          <p>The run is executing. This page checks for the result automatically.</p>
        </section>
      );
    case 'answer':
      return <AnswerView outcome={outcome as AnswerOutcome} runId={response.run_id} actions={actions} question={question} reading={reading} dimensions={dimensions} onFollowUp={onFollowUp} />;
    case 'clarify':
      return <ClarifyView outcome={outcome as ClarifyOutcome} actions={actions} />;
    case 'review':
      return <ReviewView outcome={outcome as ReviewOutcome} actions={actions} />;
    case 'refuse':
      return <RefuseView outcome={outcome as RefuseOutcome} declined={declined} />;
    default:
      return <FailedView outcome={outcome as FailedOutcome} actions={actions} />;
  }
}

/** True when the written answer is only the claims run together, so showing both prints the same sentence twice. */
export function answerRepeatsClaims(answer: string, claims: { text: string }[]): boolean {
  if (claims.length === 0) return false;
  const squash = (text: string) => text.replace(/\s+/g, ' ').trim();
  const target = squash(answer);
  return target === squash(claims.map((c) => c.text).join(' ')) || claims.some((c) => squash(c.text) === target);
}

/** True when the answer is a standard answer (model-written query, not certified). */
export function isStandard(outcome: AnswerOutcome): boolean {
  return outcome.certified === false;
}

/** A standard answer: labelled not certified on the number itself, with the model's reading and its SQL in plain view. No comparison,
 * follow-ups, feedback or replay: those are for certified answers. */
export function StandardAnswerView({ outcome, runId, question, actions }: { outcome: AnswerOutcome; runId: string; question?: string; actions?: OutcomeActions }) {
  const result = outcome.result;
  const single = result && result.rows.length === 1 && result.columns.length === 1 ? result.rows[0][0] : undefined;
  return (
    <section className="gv-card gv-standard" data-view="answer" data-certified="false" aria-live="polite">
      {question && <p className="gv-question-asked"><span>You asked</span> {question}</p>}
      <p className="gv-standard-label" data-testid="standard-label">
        <span className="gv-badge warn">Standard answer: not certified</span>
        No certified definition covers this question, so the model wrote the query below. Check it before you rely on the number.
      </p>
      {outcome.evidence.reading && <p className="gv-standard-reading"><strong>The model read this as:</strong> {outcome.evidence.reading}</p>}
      {single !== undefined && single !== null
        ? <div className="gv-hero"><span className="gv-hero-caption">{result!.columns[0].replace(/_/g, ' ')}</span><strong className="gv-hero-value">{String(single)}</strong><span className="gv-badge warn">Not certified</span></div>
        : <p className="gv-answer">{outcome.answer}</p>}
      {result && single === undefined && <ResultTableView result={result} />}
      {outcome.evidence.generated_sql && (
        <div className="gv-standard-sql">
          <strong>The query the model wrote</strong>
          <pre data-testid="standard-sql"><code>{outcome.evidence.generated_sql}</code></pre>
        </div>
      )}
      {actions?.onCertifyPreview && actions.onCertify && <CertifyBox key={runId} onPreview={actions.onCertifyPreview} onCertify={actions.onCertify} />}
      <details className="gv-evidence-details">
        <summary>Evidence</summary>
        <dl className="gv-evidence" aria-label="Evidence">
          <dt>Run</dt><dd><code>{runId}</code></dd>
          <dt>Answer path</dt><dd>Standard (model-written query), not certified</dd>
          <dt>Model</dt><dd>{outcome.evidence.model_version ?? 'unknown'}</dd>
          <dt>Prompt</dt><dd>{outcome.evidence.prompt_version ?? 'unknown'}</dd>
          <dt>Rows</dt><dd>{result ? result.row_count.toLocaleString('en-US') : 'none'}</dd>
        </dl>
      </details>
    </section>
  );
}

function AnswerView({ outcome, runId, actions, question, reading, dimensions, onFollowUp }: { outcome: AnswerOutcome; runId: string; actions: OutcomeActions; question?: string; reading?: string; dimensions?: string[]; onFollowUp?: (question: string) => void }) {
  if (isStandard(outcome)) return <StandardAnswerView outcome={outcome} runId={runId} question={question} actions={actions} />;
  const story = buildStory(outcome);
  const spec = story ? null : chartSpec(outcome); // the story carries its own picture; the plain chart is only the fallback
  const allVerified = outcome.explanation_status === 'grounded';
  const next = story && onFollowUp ? followUps(story, outcome, dimensions) : [];
  const grounded = outcome.claims.map((claim) => groundClaim(claim, outcome.result, columnLabels(outcome)));
  return (
    <section className="gv-card" data-view="answer" aria-live="polite">
      {story && <StoryView story={story} verified={allVerified} contract={outcome.evidence.semantic_contract_version} question={question} reading={reading} rows={outcome.result?.row_count} />}
      {next.length > 0 && <FollowUps items={next} onPick={onFollowUp!} />}
      {actions.onComparePlan && actions.onCompare && offersComparison(story, outcome) && <CompareBox key={runId} onPlan={actions.onComparePlan} onRun={actions.onCompare} />}
      {actions.onFeedback && <FeedbackBox key={runId} onSubmit={actions.onFeedback} />}
      <h2>{story ? 'In words' : 'Answer'}</h2>
      {!answerRepeatsClaims(outcome.answer, outcome.claims) && <p className="gv-answer">{outcome.answer}</p>}
      {outcome.evidence.rows_capped_at && <RowsCappedNote limit={outcome.evidence.rows_capped_at} />}
      {outcome.explanation_status === 'evidence_only' && (
        <p className="gv-note" data-testid="evidence-only">
          No narrative could be verified against the result, so only the evidence is shown.
        </p>
      )}
      {grounded.length > 0 && (
        <ul className="gv-claims" aria-label="Claims and their evidence">
          {grounded.map(({ claim, cites, grounded: ok, problems }, index) => (
            <li key={index} data-grounded={ok}>
              <span>{claim.text}</span>
              <span className={ok ? 'gv-badge ok' : 'gv-badge bad'}>{ok ? 'Verified in browser' : 'Not verified'}</span>
              <span className="gv-cites">
                {cites.map((cite) => (
                  <code key={cite.cite} title={cite.cite}>
                    {cite.label}
                    {cite.value !== undefined ? ` = ${cite.value}` : ''}
                  </code>
                ))}
              </span>
              {problems.length > 0 && <small className="gv-problems">{problems.join('; ')}</small>}
            </li>
          ))}
        </ul>
      )}
      {spec && <Chart spec={spec} />}
      {outcome.result && (story
        ? <details className="gv-details"><summary>Data ({outcome.result.row_count.toLocaleString('en-US')} {outcome.result.row_count === 1 ? 'row' : 'rows'}, exact values)</summary><ResultTableView result={outcome.result} labels={columnLabels(outcome)} /></details>
        : <ResultTableView result={outcome.result} labels={columnLabels(outcome)} />)}
      <details className="gv-evidence-details" open={!story}>
        <summary>Evidence and replay</summary>
        <dl className="gv-evidence" aria-label="Evidence">
          <dt>Run</dt><dd><code>{runId}</code></dd>
          <dt>Contract</dt><dd>{outcome.evidence.semantic_contract_version ?? 'unknown'}</dd>
          <dt>Metrics</dt><dd>{outcome.evidence.metric_ids.join(', ') || 'none'}</dd>
          <dt>Dimensions</dt><dd>{outcome.evidence.dimension_ids.join(', ') || 'none'}</dd>
          <dt>Result fingerprint</dt><dd><code>{outcome.evidence.result_fingerprint ?? 'none'}</code></dd>
        </dl>
        <div className="gv-actions">
          <button onClick={actions.onReplay} disabled={actions.busy}>Replay and verify</button>
          {actions.replay && (
            <span role="status" className={actions.replay.verified ? 'gv-badge ok' : 'gv-badge bad'}>{actions.replay.message}</span>
          )}
        </div>
      </details>
    </section>
  );
}

/** The answer for the person who has to act on it: the question, one plain takeaway, the picture, how far to trust it, and what it does not say. Rows only (see story.ts). */
export function StoryView({ story, verified, contract, question, reading, rows }: { story: Story; verified: boolean; contract: string | null; question?: string; reading?: string; rows?: number }) {
  const max = Math.max(...story.points.map((p) => p.value), 0);
  return (
    <div className="gv-story" data-view="story" data-kind={story.kind}>
      {question && <p className="gv-question-asked"><span>You asked</span> {question}</p>}
      <p className="gv-takeaway" data-testid="takeaway">{story.takeaway}</p>
      <div className="gv-hero">
        <span className="gv-hero-caption">{story.hero.caption}</span>
        <strong className="gv-hero-value" title={`Exact: ${story.hero.exact}`}>{story.hero.value}</strong>
        {story.hero.compact && <span className="gv-hero-meta"><span>about {story.hero.compact}</span></span>}
      </div>
      {story.highlights.length > 0 && (
        <ul className="gv-facts" aria-label="Highlights">
          {story.highlights.map((h) => <li key={h.label}><span>{h.label}</span><strong>{h.value}</strong></li>)}
        </ul>
      )}
      {story.kind === 'bar' && (
        <ol className="gv-bars" aria-label={`${story.metric} by ${story.dimension ?? 'item'}`}>
          {story.points.map((p, i) => (
            <li key={`${p.x}-${i}`} className={i === 0 ? 'top' : undefined}>
              <span className="gv-bar-label" title={p.x}>{p.x}</span>
              <span className="gv-bar-track"><span className="gv-bar-fill" style={{ width: `${max > 0 ? Math.max((p.value / max) * 100, 0.5) : 0}%` }} /></span>
              <span className="gv-bar-value">{p.text}</span>
            </li>
          ))}
        </ol>
      )}
      {story.kind === 'line' && <Chart spec={storyLineSpec(story)} />}
      <div className="gv-trust" aria-label="How far to trust this">
        {contract && <span className="gv-badge ok">Certified definitions, contract {contract}</span>}
        {verified
          ? <span className="gv-badge ok">Statement checked against the result, contract {contract ?? 'unknown'}</span>
          : <span className="gv-badge warn">Figures are exact; the written statement was not verified</span>}
        {rows !== undefined && <span className="gv-badge">{rows.toLocaleString('en-US')} {rows === 1 ? 'row' : 'rows'} from the data</span>}
      </div>
      <p className="gv-scope" data-testid="scope"><strong>Applied from your question:</strong> {story.scope.length > 0 ? story.scope.join('; ') : 'no filter or time period'}</p>
      {story.always.length > 0 && <p className="gv-scope" data-testid="always"><strong>Always applied by this metric:</strong> {story.always.join('; ')}</p>}
      {(story.note || story.limits.length > 0 || reading) && (
        <div className="gv-limits">
          {reading && <p><strong>You confirmed this reading:</strong> {reading}</p>}
          {(story.note || story.limits.length > 0) && <p><strong>What this does not tell you:</strong></p>}
          {(story.note || story.limits.length > 0) && (
            <ul>
              {story.note && <li>{story.note}</li>}
              {story.limits.map((l) => <li key={l}>{l}</li>)}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}

function ClarifyView({ outcome, actions }: { outcome: ClarifyOutcome; actions: OutcomeActions }) {
  return (
    <section className="gv-card" data-view="clarify">
      <h2>One thing to confirm</h2>
      {outcome.questions.map((question) => (
        <div key={question.id} className="gv-question">
          <p>{question.prompt}</p>
          <div className="gv-actions">
            {question.choices.map((choice) => (
              <button key={choice.id} disabled={actions.busy} onClick={() => actions.onClarify(question.id, choice.id)}>
                {choice.label}
              </button>
            ))}
            {question.choices.length === 0 && <small>No options are available; rephrase your question.</small>}
          </div>
        </div>
      ))}
    </section>
  );
}

function ReviewView({ outcome, actions }: { outcome: ReviewOutcome; actions: OutcomeActions }) {
  const fingerprint = outcome.plan_fingerprint;
  return (
    <section className="gv-card" data-view="review">
      <h2>Waiting for review</h2>
      <p>A person other than the requester must approve this plan before it runs.</p>
      <dl className="gv-evidence">
        <dt>Review</dt><dd><code>{outcome.review_id}</code></dd>
        <dt>Reason</dt><dd>{outcome.risk_reasons.join(', ')}</dd>
        <dt>Expires</dt><dd>{new Date(outcome.expires_at).toLocaleString()}</dd>
        <dt>Plan fingerprint</dt><dd><code>{fingerprint ?? 'unavailable'}</code></dd>
      </dl>
      <div className="gv-actions">
        <button disabled={actions.busy || !fingerprint || !outcome.allowed_actions.includes('approve')}
          onClick={() => fingerprint && actions.onDecide('approved', fingerprint)}>Approve</button>
        <button disabled={actions.busy || !fingerprint || !outcome.allowed_actions.includes('reject')}
          onClick={() => fingerprint && actions.onDecide('rejected', fingerprint)}>Reject</button>
      </div>
    </section>
  );
}

/** The answer stopped at its row limit: say so where the answer is read, not only in the evidence. */
function RowsCappedNote({ limit }: { limit: number }) {
  const n = limit.toLocaleString('en-US');
  return (
    <p className="gv-note" role="note" data-testid="rows-capped">
      Only the first {n} rows are shown, and there may be more. Anything past row {n} is missing from this answer, so ask a narrower question to see the rest.
    </p>
  );
}

function RefuseView({ outcome, declined }: { outcome: RefuseOutcome; declined?: boolean }) {
  if (declined) {
    // The person said "no" to the reading: say plainly that nothing ran, and keep the server's wording below as the detail.
    return (
      <section className="gv-card gv-refuse" data-view="refuse" data-declined="true" role="alert">
        <h2>Nothing was run</h2>
        <p>You said that was not what you meant, so I did not run it. Try asking again in other words, for example by naming the measure and the grouping you want.</p>
        <small>Detail: {outcome.explanation} (reason: {outcome.reason_code})</small>
      </section>
    );
  }
  return (
    <section className="gv-card gv-refuse" data-view="refuse" role="alert">
      <h2>Not answered</h2>
      <p>{outcome.explanation}</p>
      <small>Reason: {outcome.reason_code}</small>
      {outcome.remediation && <p>{outcome.remediation}</p>}
      {(outcome.assumptions ?? []).filter((a) => a.startsWith('A standard answer was tried')).map((a) => <p key={a} className="gv-note" data-testid="standard-tried">{a}</p>)}
    </section>
  );
}

function FailedView({ outcome, actions }: { outcome: FailedOutcome; actions: OutcomeActions }) {
  return (
    <section className="gv-card gv-failed" data-view="failed" role="alert">
      <h2>{failureCopy(outcome.error_code)}</h2>
      <p>{outcome.message}</p>
      <small>Code: {outcome.error_code}</small>
      {outcome.retryable && <div className="gv-actions"><button onClick={actions.onRetry} disabled={actions.busy}>Try again</button></div>}
    </section>
  );
}

function ResultTableView({ result, labels = {} }: { result: NonNullable<AnswerOutcome['result']>; labels?: Record<number, string> }) {
  return (
    <div className="table-scroll">
      <table>
        <thead><tr>{result.columns.map((column, index) => <th key={`${column}-${index}`} title={column}>{labels[index] ? prettyLabel(labels[index]) : column}</th>)}</tr></thead>
        <tbody>
          {result.rows.slice(0, 50).map((row, rowIndex) => (
            <tr key={rowIndex}>{row.map((cell, cellIndex) => <td key={cellIndex}>{cell === null ? '—' : String(cell)}</td>)}</tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** The bridge chart for one breakdown; nothing at all when the numbers did not add up (the words below it still say everything). */
function Waterfall({ spec, label }: { spec: Record<string, unknown> | null; label: string }) {
  if (!spec) return null;
  return <div data-testid="waterfall"><Chart spec={spec} label={label} /></div>;
}

function Chart({ spec, label = 'Result chart' }: { spec: Record<string, unknown>; label?: string }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    let done = false;
    let view: { finalize: () => void } | undefined;
    import('vega-embed').then(({ default: embed }) => {
      if (!ref.current || done) return;
      const width = Math.max(280, ref.current.clientWidth - 36);
      void embed(ref.current, { ...spec, width } as VisualizationSpec, { actions: false, renderer: 'svg' }).then((r) => {
        view = r.view;
      });
    });
    return () => { done = true; view?.finalize(); };
  }, [spec]);
  return <div ref={ref} className="chart" role="img" aria-label={label} />;
}

export function TracePanel({ trace, answer, question, reading }: { trace: TraceEntry[]; answer?: AnswerOutcome; question?: string; reading?: string }) {
  const steps = answer ? howAnswerWasMade(answer, { question, reading }) : [];
  return (
    <section className="gv-card" aria-label="Run trace" data-view="trace">
      <h2>Trace</h2>
      {steps.length > 0 && (
        <>
          <h3>How this answer was made</h3>
          <ol className="gv-made" data-testid="how-made">
            {steps.map((step, index) => (
              <li key={index}><strong>{step.title}</strong><span>{step.text}</span></li>
            ))}
          </ol>
          <h3>Events</h3>
        </>
      )}
      {trace.length === 0 ? (
        <p>Nothing has happened yet.</p>
      ) : (
        <ol className="gv-trace">
          {trace.map((entry, index) => (
            <li key={index}>
              <time dateTime={entry.at}>{new Date(entry.at).toLocaleTimeString()}</time>
              <span>{entry.label}</span>
              {entry.detail && <small>{entry.detail}</small>}
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}

/** The local stack's own sign-in, offered only when the API says it has one (a deployed instance does not): a person signs in with one click instead of pasting a token. */
export function LocalSignIn({ options, signedIn, failed, onSignIn }: { options: { dev_login: boolean; label: string } | null; signedIn: boolean; failed: boolean; onSignIn: () => void }) {
  if (!options?.dev_login) return null;
  return (
    <div className="gv-signin" data-view="local-sign-in">
      <button type="button" onClick={onSignIn} disabled={signedIn}>{signedIn ? 'Signed in' : 'Sign in'}</button>
      <span>{signedIn ? `as ${options.label}` : `as ${options.label}, or paste a token below`}</span>
      {failed && <span role="alert"> Sign in failed. Paste a token instead.</span>}
    </div>
  );
}

/** Questions the local click-through has a recorded reply for: one click fills the question box (the person still presses Ask). Nothing is shown when there are none. */
export function SuggestedQuestions({ questions, onPick }: { questions: string[]; onPick: (question: string) => void }) {
  if (questions.length === 0) return null;
  return (
    <div className="gv-suggest" data-view="suggested-questions">
      <span>Suggested questions</span>
      <div>{questions.map((q) => <button type="button" key={q} onClick={() => onPick(q)}>{q}</button>)}</div>
    </div>
  );
}

/** Follow-ups: one click puts a complete question in the box for the person to read, edit and ask. It is a new run; nothing carries over unseen. */
export function FollowUps({ items, onPick }: { items: FollowUp[]; onPick: (question: string) => void }) {
  if (items.length === 0) return null;
  return (
    <div className="gv-suggest gv-followups" data-view="follow-ups">
      <span>Ask next <small>(asked as a new question; nothing is carried over)</small></span>
      <div>{items.map((f) => <button type="button" key={f.question} title={f.question} onClick={() => onPick(f.question)}>{f.label}</button>)}</div>
    </div>
  );
}

export interface EarlierAnswer { runId: string; question: string; summary: string }

/** Answers asked earlier in this visit, newest first. Clicking one brings it back as it was (the run is not asked again). */
export function EarlierAnswers({ items, onOpen }: { items: EarlierAnswer[]; onOpen: (runId: string) => void }) {
  if (items.length === 0) return null;
  return (
    <section className="gv-card gv-earlier" data-view="earlier-answers" aria-label="Earlier answers">
      <h2>Earlier in this visit</h2>
      <ul>{items.map((item) => (
        <li key={item.runId}><button type="button" onClick={() => onOpen(item.runId)}><strong>{item.question}</strong><span>{item.summary}</span></button></li>
      ))}</ul>
    </section>
  );
}
