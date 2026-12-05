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
