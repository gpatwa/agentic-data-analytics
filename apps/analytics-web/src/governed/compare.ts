// The "compare two periods" recipe, as words. The server does the governed runs and the arithmetic over verified rows; this only formats what it returned.
// It says where a change is concentrated, never why it happened.
import { formatNumber, withCurrency } from './story';
import type { UnitShape } from './types';

export interface ComparisonMover { value: string; previous: string; current: string; change: string; share_of_change: string | null }
export interface ComparisonBreakdown {
  dimension_id: string;
  label: string;
  movers: ComparisonMover[];
  other: { rows: number; change: string; share_of_change: string | null };
  rows_compared: number;
}
export interface Comparison {
  recipe: 'compare_periods';
  metric_id: string;
  metric_label: string;
  unit: UnitShape | null;
  current: { start: string; end: string; value: string; run_id: string };
  previous: { start: string; end: string; value: string; run_id: string };
  change: string;
  change_percent: string | null;
  breakdowns: ComparisonBreakdown[];
  skipped: { dimension_id: string; label: string; reason: string }[];
  limits: string[];
  steps: { run_id: string; what: string; fingerprint: string | null }[];
}
export interface ComparisonPlan {
  recipe: 'compare_periods';
  metric_label: string;
  current: { start: string; end: string };
  previous: { start: string; end: string };
  dimensions: { dimension_id: string; label: string }[];
  steps: number;
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const day = (iso: string) => iso.slice(0, 10);

/** 'Dec 2010' for one whole calendar month, else '2010-12-05 to before 2010-12-15'. Periods come back as [start, end) at midnight. */
export function periodLabel(period: { start: string; end: string }): string {
  const [sy, sm, sd] = day(period.start).split('-').map(Number);
  const [ey, em, ed] = day(period.end).split('-').map(Number);
  if (sd === 1 && ed === 1 && (ey - sy) * 12 + em - sm === 1) return `${MONTHS[sm - 1]} ${sy}`;
  return `${day(period.start)} to before ${day(period.end)}`;
}

/** A number with the metric's unit: '£1,262,598.79', or '431,262 units' for a counted thing. Digits are rounded for reading only. */
export function amount(value: string, unit: UnitShape | null | undefined): string {
  const text = formatNumber(Number(value));
  if (unit?.kind === 'count' && unit.label) return `${text} ${unit.label}`;
  return withCurrency(text, unit ?? undefined);
}

const percent = (value: string) => `${Number(value) > 0 ? '+' : ''}${formatNumber(Number(value))}%`;

export function comparisonHeadline(c: Comparison): string {
  const change = Number(c.change);
  const verb = change > 0 ? 'rose' : change < 0 ? 'fell' : 'did not change';
  const move = c.change_percent === null || change === 0 ? '' : ` ${verb === 'fell' ? formatNumber(Math.abs(Number(c.change_percent))) : formatNumber(Number(c.change_percent))}%`;
  const from = `${amount(c.previous.value, c.unit)} in ${periodLabel(c.previous)}`;
  const to = `${amount(c.current.value, c.unit)} in ${periodLabel(c.current)}`;
  return change === 0 ? `${c.metric_label} did not change: ${to}, the same as ${from}.` : `${c.metric_label} ${verb}${move}, from ${from} to ${to}.`;
}

/** One plain sentence per breakdown on where the change sits. A share is of the total change; a share over 100% or below 0% means other rows moved the other way. */
export function concentration(b: ComparisonBreakdown, c: Comparison): string {
  const top = b.movers[0];
  if (!top || Number(c.change) === 0) return `${b.label}: the total did not change, so there is no share to give.`;
  const share = top.share_of_change === null ? null : Number(top.share_of_change);
  if (share !== null && share >= 50) return `${b.label}: mostly ${top.value}, ${formatNumber(share)}% of the change.`;
  return `${b.label}: spread out. The biggest mover, ${top.value}, is ${share === null ? 'part' : `${formatNumber(share)}%`} of the change.`;
}

export const SKIP_REASONS: Record<string, string> = {
  too_many_values: 'has too many values to compare completely, so it is left out.',
  does_not_add_up: 'does not add up to the verified total, so it is left out.',
  not_a_plain_breakdown: 'could not be compared as a plain breakdown, so it is left out.',
};

export function moverLine(m: ComparisonMover, c: Comparison): string {
  const share = m.share_of_change === null ? '' : ` (${percent(m.share_of_change).replace('+', '')} of the change)`;
  return `${m.value}: ${amount(m.change, c.unit)}${share}`;
}

export interface WaterfallStep { label: string; start: number; end: number; kind: 'total' | 'up' | 'down'; text: string }

/** The bridge from the earlier total to the later one: the earlier period, each mover, all other rows together, the later period.
 * Built only from the numbers the server returned. If they do not add up to the later total (to the penny), there is no picture: the words stay. */
export function waterfallSteps(b: ComparisonBreakdown, c: Comparison): WaterfallStep[] | null {
  const previous = Number(c.previous.value);
  const current = Number(c.current.value);
  const changes = [...b.movers.map((m) => ({ label: m.value, change: Number(m.change) }))];
  if (b.other.rows > 0) changes.push({ label: `All ${b.other.rows} other${b.other.rows === 1 ? '' : 's'}`, change: Number(b.other.change) });
  if (![previous, current, ...changes.map((s) => s.change)].every(Number.isFinite) || changes.length === 0) return null;
  const steps: WaterfallStep[] = [{ label: periodLabel(c.previous), start: 0, end: previous, kind: 'total', text: amount(c.previous.value, c.unit) }];
  let running = previous;
  for (const s of changes) {
    steps.push({ label: s.label, start: running, end: running + s.change, kind: s.change >= 0 ? 'up' : 'down', text: amount(String(s.change), c.unit) });
    running += s.change;
  }
  if (Math.abs(running - current) > Math.max(0.005, Math.abs(current) * 1e-9)) return null;
  steps.push({ label: periodLabel(c.current), start: 0, end: current, kind: 'total', text: amount(c.current.value, c.unit) });
  return steps;
}

const WATERFALL_COLORS = { total: '#8a948b', up: '#2f5d3a', down: '#a8473a' };

/** A Vega-Lite waterfall for one breakdown; null when the numbers do not add up. Bars float from where the last one ended; totals start at zero. */
export function waterfallSpec(b: ComparisonBreakdown, c: Comparison): Record<string, unknown> | null {
  const steps = waterfallSteps(b, c);
  if (!steps) return null;
  const order = steps.map((s) => s.label);
  const x = { field: 'label', type: 'nominal', sort: order, title: null, axis: { labelAngle: -30, labelLimit: 140, labelColor: '#5b635c' } };
  return {
    $schema: 'https://vega.github.io/schema/vega-lite/v5.json',
    data: { values: steps.map((s, i) => ({ ...s, i, low: Math.min(s.start, s.end), high: Math.max(s.start, s.end) })) },
    height: 260,
    layer: [
      {
        mark: { type: 'bar', cornerRadius: 2 },
        encoding: {
          x,
          y: { field: 'low', type: 'quantitative', title: c.metric_label, scale: { zero: true }, axis: { labelColor: '#5b635c', gridColor: '#eceee9', format: '~s' } },
          y2: { field: 'high' },
          color: { field: 'kind', type: 'nominal', scale: { domain: Object.keys(WATERFALL_COLORS), range: Object.values(WATERFALL_COLORS) }, legend: null },
          tooltip: [{ field: 'label', title: b.label }, { field: 'text', title: 'Amount' }],
        },
      },
      {
        mark: { type: 'text', dy: -6, fontSize: 11, color: '#3b423c' },
        encoding: { x, y: { field: 'high', type: 'quantitative' }, text: { field: 'text' } },
      },
    ],
    config: { view: { stroke: null }, axis: { domain: false, tickColor: '#dce1dc', titleColor: '#5b635c', titleFontWeight: 500 } },
  };
}

/** What the picture shows, in words, for screen readers. */
export function waterfallLabel(b: ComparisonBreakdown, c: Comparison): string {
  return `Bridge from ${periodLabel(c.previous)} to ${periodLabel(c.current)} by ${b.label.toLowerCase()}: ${b.movers.map((m) => moverLine(m, c)).join('; ')}${b.other.rows > 0 ? `; all ${b.other.rows} other rows together ${amount(b.other.change, c.unit)}` : ''}.`;
}
