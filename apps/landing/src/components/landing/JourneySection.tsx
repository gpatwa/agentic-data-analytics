import { useEffect, useRef, useState, type ReactNode } from 'react';
import { AlertTriangle, Bot, Check, ChevronLeft, ChevronRight, Hand, Pause, Play } from 'lucide-react';
import { cn } from '@/lib/utils';
import { StatusBadge } from '@/components/landing/StatusBadge';

/*
 * "Follow a question": one question travelling through the governed path, as an illustration on the public Online Retail II
 * dataset. Every figure here comes from the repository: docs/design/WHY_DID_IT_MOVE_RECIPE.md and
 * apps/analytics-web/src/governed/compare.test.ts (scenario A), and the typed refusal in
 * services/analytics-api/app/runtime/analyze_service.py (scenario B). The Act stage is the proposal in
 * docs/design/INSIGHT_TO_ACTION_PROPOSAL.md: it is not built and must keep its "not available" badge.
 *
 * Without JavaScript (the prerendered page) it shows stage 1 of scenario A and the full stage list.
 */

const STEP_NAMES = ['Ask', 'Understand', 'Govern', 'Compute', 'Verify', 'Insight', 'Act'] as const;
const ADVANCE_MS = 3200;

type ScenarioId = 'why' | 'refused';

function Quote({ children }: { children: ReactNode }) {
  return (
    <p className="rounded-lg bg-surface-muted/60 ring-1 ring-border px-4 py-3 text-sm sm:text-base text-fg leading-relaxed">{children}</p>
  );
}

function Chips({ items }: { items: string[] }) {
  return (
    <ul className="flex flex-wrap gap-2" aria-label="Certified terms used">
      {items.map((c) => (
        <li key={c} className="text-xs font-medium rounded-full px-2.5 py-1 bg-accent/10 text-fg ring-1 ring-accent/30">
          {c}
        </li>
      ))}
    </ul>
  );
}

function Checks({ items }: { items: string[] }) {
  return (
    <ul className="grid gap-2 sm:grid-cols-2">
      {items.map((c) => (
        <li key={c} className="flex items-start gap-2 text-sm text-fg">
          <Check className="w-4 h-4 mt-0.5 shrink-0 text-knowledge" aria-hidden="true" />
          <span>{c}</span>
        </li>
      ))}
    </ul>
  );
}

function Note({ children, tone = 'muted' }: { children: ReactNode; tone?: 'muted' | 'warn' }) {
  return (
    <p
      className={cn(
        'text-sm leading-relaxed flex items-start gap-2',
        tone === 'warn' ? 'text-fg rounded-lg ring-1 ring-governance/40 bg-governance/10 px-3 py-2' : 'text-fg-secondary',
      )}
    >
      {tone === 'warn' && <AlertTriangle className="w-4 h-4 mt-0.5 shrink-0 text-governance" aria-hidden="true" />}
      <span>{children}</span>
    </p>
  );
}

const MOVERS = [
  { name: 'United Kingdom', share: 59 },
  { name: 'Netherlands', share: 13 },
  { name: 'Australia', share: 8 },
  { name: 'EIRE', share: 8 },
];

function Bars({ animate }: { animate: boolean }) {
  const [grown, setGrown] = useState(!animate);
  useEffect(() => {
    if (!animate) return;
    const id = requestAnimationFrame(() => setGrown(true));
    return () => cancelAnimationFrame(id);
  }, [animate]);
  return (
    <ul className="space-y-2" aria-label="Share of the drop by country">
      {MOVERS.map((m) => (
        <li key={m.name} className="grid grid-cols-[7.5rem_1fr_2.5rem] items-center gap-3 text-sm">
          <span className="text-fg truncate">{m.name}</span>
          <span className="h-2.5 rounded-full bg-surface-muted overflow-hidden" aria-hidden="true">
            <span
              className="block h-full rounded-full bg-accent transition-[width] duration-700 ease-out"
              style={{ width: grown ? `${(m.share / MOVERS[0].share) * 100}%` : '0%' }}
            />
          </span>
          <span className="text-right tabular-nums text-fg-secondary">{m.share}%</span>
        </li>
      ))}
    </ul>
  );
}

type Step = { title: string; body: (animate: boolean) => ReactNode };

const SCENARIO_A: Step[] = [
  {
    title: 'Ask in plain words',
    body: () => (
      <>
        <Quote>&ldquo;Why did sales fall in December 2010?&rdquo;</Quote>
        <Note>
          Someone types it in the KoraIQ app, or an AI agent sends it through KoraIQ&rsquo;s MCP tools. Either way, it takes the same governed
          path.
        </Note>
      </>
    ),
  },
  {
    title: 'Understand it, and confirm',
    body: () => (
      <>
        <Quote>
          &ldquo;I read this as: Sales amount, cancellations excluded, December 2010 compared with November 2010, broken down by country, product
          and invoice date.&rdquo;
        </Quote>
        <Chips items={['Sales amount', 'Cancellations excluded', 'Country', 'Product', 'Invoice date', 'Nov 2010 → Dec 2010']} />
        <Note>Echo and coverage checks run, and the person confirms the reading before anything runs.</Note>
      </>
    ),
  },
  {
    title: 'Govern before anything runs',
    body: () => (
      <>
        <Checks
          items={[
            'Purpose allowed',
            'No restricted fields',
            'Groups smaller than 10 hidden',
            'Within the hourly question limit',
            'Estimated cost under the run limit',
          ]}
        />
        <Note>A risky query would pause here for a human reviewer.</Note>
      </>
    ),
  },
  {
    title: 'Compute from certified definitions',
    body: () => (
      <>
        <p className="text-sm sm:text-base text-fg leading-relaxed">
          A deterministic compiler builds each query from the certified definitions.{' '}
          <span className="font-semibold">8 governed runs</span>: the two totals, then country, product and invoice date for each month. Read-only.
        </p>
        <Note tone="warn">The product breakdown has more than 1,000 values, so it is left out, and the answer says so.</Note>
      </>
    ),
  },
  {
    title: 'Verify, with an evidence record',
    body: () => (
      <>
        <Checks
          items={[
            'Definitions used: the Online Retail II contract and its version',
            'Filters and the policy decision recorded',
            'A fingerprint of the result',
            'Replayable',
          ]}
        />
        <Note tone="warn">December is a partial month: the data ends on 23 December 2010. The answer says so.</Note>
      </>
    ),
  },
  {
    title: 'Insight: where the change sits',
    body: (animate) => (
      <>
        <div className="grid grid-cols-2 sm:grid-cols-3 gap-2 sm:gap-4">
          {[
            ['November 2010', '£1,470,272.48'],
            ['December 2010', '£1,262,598.79'],
            ['Change', '−14.1%'],
          ].map(([k, v]) => (
            <div key={k} className={cn('rounded-lg ring-1 ring-border bg-surface-muted/40 px-3 py-2 min-w-0', k === 'Change' && 'col-span-2 sm:col-span-1')}>
              <div className="text-xs text-fg-muted">{k}</div>
              <div className="text-sm sm:text-lg font-semibold tabular-nums text-fg">{v}</div>
            </div>
          ))}
        </div>
        <div className="text-xs uppercase tracking-widest text-fg-muted">Share of the drop, by country</div>
        <Bars animate={animate} />
        <Note>Shows where the change is concentrated, never why.</Note>
      </>
    ),
  },
  {
    title: 'Act: a proposal, not a feature',
    body: () => (
      <>
        <div className="flex flex-wrap items-center gap-2">
          <StatusBadge state="unavailable" />
          <span className="text-sm text-fg-secondary">A proposal for how insight could lead to action. It is not built.</span>
        </div>
        <div className="rounded-xl ring-1 ring-border bg-surface-muted/30 p-4 space-y-3">
          <div className="flex items-start gap-2">
            <Hand className="w-4 h-4 mt-0.5 shrink-0 text-accent" aria-hidden="true" />
            <div>
              <div className="text-xs uppercase tracking-widest text-fg-muted">Playbook</div>
              <div className="font-semibold text-fg">UK sales down more than 10% month on month</div>
            </div>
          </div>
          <dl className="grid gap-x-4 gap-y-1 text-sm sm:grid-cols-[9rem_1fr]">
            <dt className="text-fg-muted">Owner</dt>
            <dd className="text-fg">UK sales lead</dd>
            <dt className="text-fg-muted">Steps</dt>
            <dd className="text-fg">
              <ol className="list-decimal pl-5">
                <li>Check top UK wholesale accounts for missed reorders</li>
                <li>Compare against the same month last year before acting</li>
              </ol>
            </dd>
            <dt className="text-fg-muted">Evidence level</dt>
            <dd className="text-fg">Shows where, not why</dd>
            <dt className="text-fg-muted">Expected effect</dt>
            <dd className="text-fg">The owner&rsquo;s hypothesis</dd>
            <dt className="text-fg-muted">Follow-up</dt>
            <dd className="text-fg">Measured again in 30 days</dd>
          </dl>
          <div className="flex flex-wrap gap-2" aria-hidden="true">
            {['Accept', 'Decline', 'Defer'].map((b) => (
              <span key={b} className="text-xs rounded-md px-3 py-1.5 ring-1 ring-border text-fg-muted select-none">
                {b}
              </span>
            ))}
          </div>
        </div>
      </>
    ),
  },
];

const REFUSAL_EXPLANATION =
  'The question groups by a date without saying by which period (day, week, month, quarter or year), so nothing was answered.';
const REFUSAL_REMEDIATION = 'Ask again naming the period, for example "number of orders by week".';

const SCENARIO_B: Step[] = [
  {
    title: 'Ask in plain words',
    body: () => <Quote>&ldquo;Number of orders by date&rdquo;</Quote>,
  },
  {
    title: 'Understand it',
    body: () => (
      <>
        <Quote>&ldquo;I read this as: Number of orders, grouped by invoice date.&rdquo;</Quote>
        <Note tone="warn">No period was given: day, week, month, quarter or year?</Note>
      </>
    ),
  },
  {
    title: 'Govern',
    body: () => <Checks items={['Purpose allowed', 'No restricted fields', 'Within the hourly question limit']} />,
  },
  {
    title: 'Compute: stopped',
    body: () => (
      <div role="note" className="rounded-xl ring-1 ring-destructive/50 bg-destructive/10 p-4 space-y-2">
        <div className="flex items-center gap-2 font-semibold text-fg">
          <AlertTriangle className="w-4 h-4 text-destructive" aria-hidden="true" />
          Refused, with a reason
        </div>
        <p className="text-sm text-fg leading-relaxed">{REFUSAL_EXPLANATION}</p>
        <p className="text-sm text-fg-secondary leading-relaxed">{REFUSAL_REMEDIATION}</p>
      </div>
    ),
  },
];

const SCENARIOS: Record<ScenarioId, { label: string; steps: Step[]; stopAt?: number }> = {
  why: { label: 'Why did sales fall in December 2010?', steps: SCENARIO_A },
  refused: { label: 'Number of orders by date', steps: SCENARIO_B, stopAt: 3 },
};

function usePrefersReducedMotion() {
  const [reduced, setReduced] = useState(false);
  useEffect(() => {
    const mq = window.matchMedia('(prefers-reduced-motion: reduce)');
    setReduced(mq.matches);
    const on = (e: MediaQueryListEvent) => setReduced(e.matches);
    mq.addEventListener('change', on);
    return () => mq.removeEventListener('change', on);
  }, []);
  return reduced;
}

export function JourneySection() {
  const [scenario, setScenario] = useState<ScenarioId>('why');
  const [index, setIndex] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [started, setStarted] = useState(false);
  const reduced = usePrefersReducedMotion();
  const sectionRef = useRef<HTMLElement>(null);

  const sc = SCENARIOS[scenario];
  const last = sc.steps.length - 1;

  // Start playing once, the first time the section scrolls into view (never with reduced motion).
  useEffect(() => {
    if (reduced || started || !sectionRef.current || typeof IntersectionObserver === 'undefined') return;
    const io = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) {
          setStarted(true);
          setPlaying(true);
          io.disconnect();
        }
      },
      { threshold: 0.4 },
    );
    io.observe(sectionRef.current);
    return () => io.disconnect();
  }, [reduced, started]);

  useEffect(() => {
    if (reduced) setPlaying(false);
  }, [reduced]);

  useEffect(() => {
    if (!playing) return;
    if (index >= last) {
      setPlaying(false);
      return;
    }
    const t = window.setTimeout(() => setIndex((i) => Math.min(i + 1, last)), ADVANCE_MS);
    return () => window.clearTimeout(t);
  }, [playing, index, last]);

  const go = (i: number) => {
    setPlaying(false);
    setStarted(true);
    setIndex(Math.max(0, Math.min(i, last)));
  };
  const pick = (id: ScenarioId) => {
    setPlaying(false);
    setStarted(true);
    setScenario(id);
    setIndex(0);
  };
  const togglePlay = () => {
    setStarted(true);
    if (!playing && index >= last) setIndex(0);
    setPlaying((p) => !p);
  };

  const step = sc.steps[index];
  const stopped = sc.stopAt !== undefined && index === sc.stopAt;
  // The dot sits on the current stage: 7 equal columns, centred in each.
  const dotLeft = `${((index + 0.5) / STEP_NAMES.length) * 100}%`;

  return (
    <section
      ref={sectionRef}
      id="journey"
      aria-labelledby="journey-heading"
      className="py-16 sm:py-20 border-t border-border/40 scroll-mt-16"
    >
      <div className="max-w-6xl mx-auto px-4 sm:px-6 lg:px-8">
        <div className="text-xs uppercase tracking-widest text-fg-muted mb-3">Follow a question</div>
        <h2 id="journey-heading" className="text-3xl sm:text-4xl font-semibold tracking-tight leading-[1.1] max-w-3xl">
          From a question in plain words to a governed answer.
        </h2>
        <p className="text-fg-secondary text-base sm:text-lg leading-relaxed mt-4 max-w-2xl">
          Ask, understand, govern, compute, verify, then the insight. Pick a question and step through what KoraIQ does at each stage.
        </p>

        <div className="mt-8 flex flex-wrap gap-2" role="group" aria-label="Choose a question">
          {(Object.keys(SCENARIOS) as ScenarioId[]).map((id) => (
            <button
              key={id}
              type="button"
              aria-pressed={scenario === id}
              onClick={() => pick(id)}
              className={cn(
                'text-sm rounded-full px-3.5 py-1.5 ring-1 transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring',
                scenario === id ? 'bg-accent/15 ring-accent/50 text-fg' : 'ring-border text-fg-secondary hover:text-fg hover:bg-surface-muted',
              )}
            >
              &ldquo;{SCENARIOS[id].label}&rdquo;
            </button>
          ))}
        </div>

        <div className="mt-6 glass-strong rounded-2xl p-4 sm:p-6">
          {/* Stage strip */}
          <div className="relative">
            <div aria-hidden="true" className="absolute left-[7%] right-[7%] top-4 h-px bg-border" />
            <div
              aria-hidden="true"
              className={cn(
                'absolute top-4 -mt-1.5 -ml-1.5 w-3 h-3 rounded-full ring-4 ring-bg',
                stopped ? 'bg-destructive' : 'bg-accent',
                !reduced && 'transition-[left] duration-500 ease-out',
              )}
              style={{ left: dotLeft }}
            />
            <ol className="relative grid grid-cols-7" aria-label="Stages">
              {STEP_NAMES.map((name, i) => {
                const unreachable = i >= sc.steps.length;
                const current = i === index;
                const done = i < index;
                return (
                  <li key={name} className="flex justify-center">
                    <button
                      type="button"
                      onClick={() => go(i)}
                      disabled={unreachable}
                      aria-current={current ? 'step' : undefined}
                      aria-label={`Stage ${i + 1}: ${name}${unreachable ? ' (not reached)' : ''}`}
                      className={cn(
                        'group flex flex-col items-center gap-2 pt-8 pb-1 px-1 rounded-md text-xs focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring',
                        unreachable ? 'opacity-35 cursor-not-allowed' : 'cursor-pointer',
                      )}
                    >
                      <span
                        className={cn(
                          'font-mono tabular-nums',
                          current ? 'text-fg' : done ? 'text-fg-secondary' : 'text-fg-muted',
                        )}
                      >
                        0{i + 1}
                      </span>
                      <span
                        className={cn(
                          'hidden sm:block font-medium',
                          current ? 'text-fg' : 'text-fg-secondary group-hover:text-fg',
                          stopped && current && 'text-destructive',
                        )}
                      >
                        {name}
                      </span>
                    </button>
                  </li>
                );
              })}
            </ol>
          </div>

          {/* Panel */}
          <div
            aria-live={playing ? 'off' : 'polite'}
            aria-atomic="true"
            className="mt-4 min-h-[18rem] rounded-xl bg-bg/40 ring-1 ring-border p-4 sm:p-6"
          >
            <div key={`${scenario}-${index}`} className="space-y-4">
              <div className="text-xs uppercase tracking-widest text-accent font-medium">
                Stage {index + 1} of 7 · {STEP_NAMES[index]}
              </div>
              <h3 className="text-lg sm:text-xl font-semibold text-fg">{step.title}</h3>
              {step.body(!reduced)}
              {stopped && (
                <p className="text-sm text-fg-muted">Verify, Insight and Act are not reached: KoraIQ refuses instead of guessing.</p>
              )}
            </div>
          </div>

          {/* Controls */}
          <div className="mt-4 flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => go(index - 1)}
              disabled={index === 0}
              className="inline-flex items-center gap-1 text-sm rounded-md px-3 py-1.5 ring-1 ring-border text-fg hover:bg-surface-muted disabled:opacity-40 disabled:cursor-not-allowed focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            >
              <ChevronLeft className="w-4 h-4" aria-hidden="true" />
              Back
            </button>
            {!reduced && (
              <button
                type="button"
                onClick={togglePlay}
                aria-pressed={playing}
                className="inline-flex items-center gap-1 text-sm rounded-md px-3 py-1.5 ring-1 ring-border text-fg hover:bg-surface-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                {playing ? <Pause className="w-4 h-4" aria-hidden="true" /> : <Play className="w-4 h-4" aria-hidden="true" />}
                {playing ? 'Pause' : 'Play'}
              </button>
            )}
            <button
              type="button"
              onClick={() => go(index + 1)}
              disabled={index === last}
              className="inline-flex items-center gap-1 text-sm rounded-md px-3 py-1.5 ring-1 ring-border text-fg hover:bg-surface-muted disabled:opacity-40 disabled:cursor-not-allowed focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            >
              Next
              <ChevronRight className="w-4 h-4" aria-hidden="true" />
            </button>
            <span className="ml-auto hidden sm:inline-flex items-center gap-1.5 text-xs text-fg-muted">
              <Bot className="w-3.5 h-3.5" aria-hidden="true" />
              The same path for people and AI agents
            </span>
          </div>
        </div>

        <p className="text-sm text-fg-secondary mt-4 max-w-3xl">
          An illustration of the governed path on the public Online Retail II dataset, run on DuckDB in our own testing. Not a customer result. The
          action step is a proposal and is not available.
        </p>
      </div>
    </section>
  );
}
