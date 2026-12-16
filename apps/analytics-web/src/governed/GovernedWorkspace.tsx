import { useEffect, useRef, useState } from 'react';

import { type AuthOptions, devLogin, getAuthOptions } from '../connect/authApi';
import { canCertify, certify, type CertifyNames, previewCertify } from './certify';
import { buildStory } from './story';
import type { AnswerOutcome, GovernedConfig, RunResponse, TraceEntry } from './types';
import { EarlierAnswers, type EarlierAnswer } from './views';
import { LocalSignIn, OutcomeView, SuggestedQuestions, TracePanel } from './views';
import {
  analyze,
  clarify,
  comparisonFailure,
  confirmedReading,
  declinedReading,
  decideReview,
  demoAvailable,
  demoVisitorId,
  describeOutcome,
  errorMessage,
  getRun,
  isSettled,
  newIdempotencyKey,
  planComparison,
  pollUntilSettled,
  runComparison,
  sendFeedback,
  type ReplayVerdict,
  traceEntry,
  verifyReplay,
  warm,
} from './workflow';

const BASE_URL = import.meta.env.VITE_ANALYTICS_API_URL ?? '';
const API_KEY = import.meta.env.VITE_ANALYTICS_API_KEY ?? '';
const DEFAULT_PURPOSE = import.meta.env.VITE_ANALYTICS_PURPOSE ?? 'analytics';

export function GovernedWorkspace({ suggestions = [], checkForDemo = true, followUpDimensions, suggestFollowUps = true }: { suggestions?: string[]; checkForDemo?: boolean; followUpDimensions?: string[]; suggestFollowUps?: boolean }) {
  const [token, setToken] = useState('');
  const [demo, setDemo] = useState(false); // public sample-data mode: no sign-in
  const [demoOffered, setDemoOffered] = useState(false);
  const [signIn, setSignIn] = useState<AuthOptions | null>(null); // the local stack's own sign-in, when the API offers one
  const [signInFailed, setSignInFailed] = useState(false);
  const [purpose, setPurpose] = useState(DEFAULT_PURPOSE);
  const [question, setQuestion] = useState('');
  const [runId, setRunId] = useState('');
  const [response, setResponse] = useState<RunResponse | null>(null);
  const [trace, setTrace] = useState<TraceEntry[]>([]);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [replay, setReplay] = useState<ReplayVerdict | null>(null);
  const request = useRef<{ text: string; key: string } | null>(null);
  const [asked, setAsked] = useState(''); // the question as it was submitted (the box may be edited afterwards)
  const [reading, setReading] = useState('');
  const [declined, setDeclined] = useState(false);
  const [certifier, setCertifier] = useState(false); // the server answers its certifier-only list: show "Verify and certify"
  const [earlier, setEarlier] = useState<(EarlierAnswer & { response: RunResponse; reading: string })[]>([]); // answers from this visit, so a new question does not lose the last one // the reading the person confirmed, if they were asked

  useEffect(() => {
    if (!checkForDemo) return; // the local click-through has no public demo, so there is nothing to ask the server
    void demoAvailable(BASE_URL, API_KEY || undefined).then((offered) => {
      setDemoOffered(offered);
      if (offered) setDemo(true);
    });
  }, [checkForDemo]);

  useEffect(() => {
    void getAuthOptions(BASE_URL).then(setSignIn); // never throws: any failure means no button, paste a token
  }, []);

  async function localSignIn() {
    setSignInFailed(false);
    try {
      setToken(await devLogin(BASE_URL));
    } catch {
      setSignInFailed(true);
    }
  }

  // A signed-in person is here: ask the server to warm their warehouse (it decides; a fire-and-forget call that never blocks or shows anything). Again when the tab comes back to the front.
  useEffect(() => {
    if (demo || !token) return;
    const ask = () => void warm({ baseUrl: BASE_URL, token, purpose, apiKey: API_KEY || undefined });
    ask();
    const onVisible = () => document.visibilityState === 'visible' && ask();
    document.addEventListener('visibilitychange', onVisible);
    return () => document.removeEventListener('visibilitychange', onVisible);
  }, [demo, token, purpose]);

  useEffect(() => {
    setCertifier(false);
    if (demo || !token) return;
    void canCertify({ baseUrl: BASE_URL, token, purpose, apiKey: API_KEY || undefined }).then(setCertifier);
  }, [demo, token, purpose]);

  const config = (): GovernedConfig => ({
    baseUrl: BASE_URL,
    token,
    purpose,
    apiKey: API_KEY || undefined,
    demoVisitor: demo ? demoVisitorId() : undefined,
  });
  const note = (label: string, id?: string, detail?: string) =>
    setTrace((current) => [...current, traceEntry(label, id, detail)]);

  async function run(label: string, call: () => Promise<RunResponse>) {
    setBusy(true);
    setError('');
    setReplay(null);
    try {
      let latest = await call();
      setResponse(latest);
      note(`${label}: ${describeOutcome(latest.outcome)}`, latest.run_id);
      if (!isSettled(latest)) {
        latest = await pollUntilSettled(() => getRun(config(), latest.run_id));
        setResponse(latest);
        note(`Checked result: ${describeOutcome(latest.outcome)}`, latest.run_id);
      }
    } catch (failure) {
      setError(errorMessage(failure));
      note(`${label} failed`, undefined, failure instanceof Error ? failure.message : undefined);
    } finally {
      setBusy(false);
    }
  }

  function keepCurrentAnswer() {
    const outcome = response?.outcome;
    if (!response || !outcome || outcome.outcome !== 'answer') return;
    const summary = (outcome as AnswerOutcome).certified === false ? `Standard answer (not certified): ${(outcome as AnswerOutcome).answer}` : buildStory(outcome as AnswerOutcome)?.takeaway ?? (outcome as AnswerOutcome).answer;
    setEarlier((list) => [{ runId: response.run_id, question: asked || 'Question', summary, response, reading }, ...list.filter((item) => item.runId !== response.run_id)].slice(0, 10));
  }

  function openEarlier(runId: string) {
    const item = earlier.find((entry) => entry.runId === runId);
    if (!item) return;
    keepCurrentAnswer();
    setResponse(item.response);
    setAsked(item.question);
    setReading(item.reading);
    setDeclined(false);
    setReplay(null);
  }

  function submit() {
    const text = question.trim();
    if (text.length < 3 || busy) return;
    request.current = { text, key: newIdempotencyKey() };
    keepCurrentAnswer();
    setAsked(text);
    setReading('');
    setDeclined(false);
    setTrace([]);
    void run('Submitted', () => analyze(config(), text, request.current!.key));
  }

  const current = response?.run_id;
  const actions = {
    busy,
    replay,
    onClarify: (code: string, id: string) => {
      if (!current) return;
      const confirmed = confirmedReading(response, id);
      if (confirmed) setReading(confirmed);
      setDeclined(declinedReading(response, id));
      void run(`Clarified ${code}`, () => clarify(config(), current, code, id));
    },
    onDecide: (decision: 'approved' | 'rejected', fingerprint: string) => {
      if (demo) return setError('Reviews are not available in the public demo.');
      if (current) void run(`Review ${decision}`, () => decideReview(config(), current, decision, fingerprint));
    },
    onFeedback: demo || !current ? undefined : (verdict: 'correct' | 'incorrect', reasonCode: string, note: string) => sendFeedback(config(), current, verdict, reasonCode, note, newIdempotencyKey()).then(() => undefined),
    onComparePlan: !current ? undefined : () => planComparison(config(), current).catch(comparisonFailure),
    onCompare: !current ? undefined : () => runComparison(config(), current, newIdempotencyKey()).catch(comparisonFailure),
    onCertifyPreview: demo || !current || !certifier ? undefined : (names?: CertifyNames) => previewCertify(config(), current, names),
    onCertify: demo || !current || !certifier ? undefined : (names: CertifyNames, fingerprint: string) => certify(config(), current, names, fingerprint),
    onRetry: submit,
    onReplay: async () => {
      if (!response) return;
      setBusy(true);
      try {
        // Read-only: re-fetch the same run (never starts a new one, whoever is signed in).
        const again = await getRun(config(), response.run_id);
        const verdict = verifyReplay(response, again);
        setReplay(verdict);
        note(`Replay: ${verdict.verified ? 'verified' : 'mismatch'}`, again.run_id);
      } catch (failure) {
        setError(errorMessage(failure));
      } finally {
        setBusy(false);
      }
    },
  };

  return (
    <div className="gv">
      <section className="gv-card" aria-label="Connection">
        <h2>Governed analysis</h2>
        <p>Answers come with their evidence: the data used, the claims made, and a trace of each step.</p>
        {demo ? (
          <p className="gv-demo" role="note">
            <strong>Public demo.</strong> Sample data only, no sign-in. Questions are limited, and the demo has no review or
            reporting features. Try: &ldquo;What was total revenue by status?&rdquo;, &ldquo;Revenue by month&rdquo;, or &ldquo;Revenue in
            March 2024&rdquo; and then compare it with the month before.{' '}
            <button type="button" onClick={() => setDemo(false)}>Use my own access token</button>
          </p>
        ) : (
          <div className="gv-form">
            <LocalSignIn options={signIn} signedIn={!!token} failed={signInFailed} onSignIn={() => void localSignIn()} />
            <label>Access token<input type="password" autoComplete="off" value={token} onChange={(e) => setToken(e.target.value)} /></label>
            <label>Purpose<input value={purpose} onChange={(e) => setPurpose(e.target.value)} /></label>
            {demoOffered && <button type="button" onClick={() => setDemo(true)}>Back to the public demo</button>}
          </div>
        )}
        <label className="gv-ask">Question
          <textarea rows={2} value={question} onChange={(e) => setQuestion(e.target.value)} />
        </label>
        <SuggestedQuestions questions={suggestions} onPick={setQuestion} />
        <div className="gv-actions">
          <button onClick={submit} disabled={busy || (!demo && !token) || question.trim().length < 3}>Ask</button>
        </div>
        {!demo && (
          <div className="gv-form">
            <label>Open a run (reviewers)<input value={runId} onChange={(e) => setRunId(e.target.value)} placeholder="run ID" /></label>
            <button disabled={busy || !token || !runId.trim()} onClick={() => void run('Opened run', () => getRun(config(), runId.trim()))}>Open</button>
          </div>
        )}
      </section>
      {error && <div className="error-banner" role="alert">{error}</div>}
      {response && <OutcomeView response={response} actions={actions} question={asked || undefined} reading={reading || undefined} declined={declined} dimensions={followUpDimensions} onFollowUp={suggestFollowUps ? setQuestion : undefined} />}
      <EarlierAnswers items={earlier.filter((item) => item.runId !== response?.run_id)} onOpen={openEarlier} />
      <TracePanel trace={trace} answer={response?.outcome?.outcome === 'answer' && (response.outcome as AnswerOutcome).certified !== false ? (response.outcome as AnswerOutcome) : undefined} question={asked || undefined} reading={reading || undefined} />
    </div>
  );
}
