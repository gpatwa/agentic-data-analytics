// The answer as a picture: a headline number, a few facts and a chart, built ONLY from the verified result rows (never from the model's wording).
// Every fact here is valid for any metric: highest, lowest, a ratio of two rows, and for a time series the peak and the change from first to latest.
// Deliberately absent: "share of total", which is wrong for non-additive metrics such as distinct counts.
import type { AnswerOutcome, AppliedFilter, MetricUnit, UnitShape } from './types';

export interface StoryPoint {
  x: string;
  value: number;
  text: string;
}

export interface Story {
  kind: 'stat' | 'bar' | 'line';
  metric: string;
  dimension: string | null;
  hero: { caption: string; value: string; exact: string; compact: string | null };
  highlights: { label: string; value: string }[];
  points: StoryPoint[];
  note: string | null;
  /** One plain sentence for the reader who has to act on this, from the rows alone. */
  takeaway: string;
  /** What the picture does not tell the reader. */
  limits: string[];
  /** Plain phrases for what the question applied ('Country is Germany or France'); empty when it applied nothing. */
  scope: string[];
  /** Plain phrases for the limits the metric itself always applies (from its certified contract); empty when none are known. */
  always: string[];
}

/** 'orders.net_revenue' -> 'Net revenue'. A readable label from a semantic id (the answer carries ids, not display names). */
export function prettyLabel(id: string | undefined): string {
  if (!id) return '';
  const last = id.split('.').pop() ?? id;
  const words = last.replaceAll('_', ' ').trim();
  return words.charAt(0).toUpperCase() + words.slice(1);
}

export function formatNumber(value: number): string {
  return new Intl.NumberFormat('en-US', { maximumFractionDigits: 2 }).format(value);
}

const SYMBOLS: Record<string, string> = { GBP: '£', USD: '$', EUR: '€' };

/** A money amount gets its currency sign ('£1,234.5', '-£5'); anything else is left as the plain number. */
export function withCurrency(text: string, unit: UnitShape | undefined): string {
  if (unit?.kind !== 'currency' || !unit.code) return text;
  const sign = SYMBOLS[unit.code] ?? `${unit.code} `;
  return text.startsWith('-') ? `-${sign}${text.slice(1)}` : `${sign}${text}`;
}

/** 20,813,918.428 -> '20.8M'. Only for large values, shown beside the full number. */
export function compactNumber(value: number): string | null {
  return Math.abs(value) >= 1_000_000 ? new Intl.NumberFormat('en-US', { notation: 'compact', maximumFractionDigits: 1 }).format(value) : null;
}

const compactWith = (value: number, unit: MetricUnit | undefined): string | null => {
  const compact = compactNumber(value);
  return compact === null ? null : withCurrency(compact, unit);
};

const ISO_DATETIME = /^(\d{4}-\d{2}-\d{2})T/;
const shortX = (value: unknown): string => {
  const text = value === null || value === undefined ? '—' : String(value);
  const match = ISO_DATETIME.exec(text);
  return match ? match[1] : text;
};

const percent = (value: number) => `${value > 0 ? '+' : ''}${new Intl.NumberFormat('en-US', { maximumFractionDigits: 1 }).format(value)}%`;

export function buildStory(answer: AnswerOutcome): Story | null {
  const { result, visualization: viz } = answer;
  if (!result || !viz || result.rows.length === 0 || viz.y_columns.length === 0) return null;
  if (viz.kind !== 'stat' && viz.kind !== 'bar' && viz.kind !== 'line') return null;
  const yIndex = viz.y_columns[0];
  const ids = viz.semantic_ids;
  const metric = prettyLabel(viz.kind === 'stat' ? ids[0] : ids[1] ?? ids[0]) || 'Value';
  const dimension = viz.x_column === null ? null : prettyLabel(ids[0]) || null;
  const unit = answer.evidence?.units?.find((u) => u.metric_id === (viz.kind === 'stat' ? ids[0] : ids[1] ?? ids[0]));
  const counted = unit?.kind === 'count' && unit.label ? ` ${unit.label}` : ''; // '431,262 units' in the headline and the sentence; bars and chart labels stay bare
  const rows = result.rows.slice(0, viz.row_limit);
  const points: StoryPoint[] = [];
  for (const row of rows) {
    const value = Number(row[yIndex]);
    if (row[yIndex] === null || Number.isNaN(value)) return null; // anything not a plain number: leave it to the table
    points.push({ x: viz.x_column === null ? metric : shortX(row[viz.x_column]), value, text: withCurrency(formatNumber(value), unit) });
  }
  if (viz.kind === 'bar' && points.some((p) => p.value < 0)) return null; // bars from zero only; negatives stay in the table
  const note = result.row_count > points.length ? `Showing ${points.length} of ${result.row_count.toLocaleString('en-US')} rows.` : null;

  if (viz.kind === 'stat' || points.length === 1) {
    const only = points[0];
    // One group came back from a grouped question ("which product sold the most?"): the headline must name it, and say there is nothing to compare.
    const grouped = viz.x_column !== null;
    return {
      kind: 'stat', metric, dimension,
      hero: { caption: grouped ? `${metric}, ${dimension?.toLowerCase() ?? 'item'}: ${only.x}` : metric, value: only.text + counted, exact: String(rows[0][yIndex]), compact: compactWith(only.value, unit) },
      highlights: [], points,
      note: note ?? (grouped ? 'Only one row came back, so there is nothing to compare it with.' : null),
      takeaway: grouped ? `Only ${only.x} came back: ${metric.toLowerCase()} is ${only.text}${counted}.` : `${metric} is ${only.text}${counted}.`,
      limits: grouped ? [] : ['This is one figure for the whole question, so it says nothing about trend or comparison.'],
      scope: scopePhrases(answer.evidence?.filters),
      always: scopePhrases(answer.evidence?.limits),
    };
  }

  // Rows come back in no promised order: a category chart is drawn highest to lowest (stable for ties), a time series keeps its period order.
  const indexed = points.map((point, index) => ({ point, row: rows[index] }));
  if (viz.kind === 'bar') indexed.sort((a, b) => b.point.value - a.point.value);
  const ordered = indexed.map((entry) => entry.point);
  const highest = ordered.reduce((a, b) => (b.value > a.value ? b : a));
  const lowest = ordered.reduce((a, b) => (b.value < a.value ? b : a));
  const first = ordered[0];
  const last = ordered[ordered.length - 1];
  // A monthly series (every point the first of a month) reads as "Dec 2009" in the words; the chart keeps the raw dates.
  const monthly = viz.kind === 'line' && ordered.length > 1 && ordered.every((p) => /^\d{4}-\d{2}-01(?:[T ]00:00:00(?:\.0+)?)?$/.test(p.x));
  const when = (x: string) => (monthly ? `${MONTHS[Number(x.slice(5, 7)) - 1]} ${x.slice(0, 4)}` : x);
  // A result that stopped at its row limit may not hold the true highest, lowest or latest row, so every such fact is scoped to the rows drawn here.
  const capped = Boolean(answer.evidence?.rows_capped_at);
  const shown = points.length.toLocaleString('en-US');
  const ofShown = capped ? ` of the first ${shown} shown` : '';
  const highlights: { label: string; value: string }[] = [];
  if (viz.kind === 'line') {
    highlights.push({ label: `Peak${ofShown}`, value: `${when(highest.x)}: ${highest.text}` });
    highlights.push({ label: capped ? 'Last shown' : 'Latest', value: `${when(last.x)}: ${last.text}` });
    if (first.value !== 0) highlights.push({ label: capped ? `Change, ${when(first.x)} to ${when(last.x)}` : `Change since ${when(first.x)}`, value: percent(((last.value - first.value) / Math.abs(first.value)) * 100) });
  } else {
    highlights.push({ label: `Highest${ofShown}`, value: `${highest.x}: ${highest.text}` });
    highlights.push({ label: `Lowest${ofShown}`, value: `${lowest.x}: ${lowest.text}` });
    if (!capped && lowest.value > 0 && highest.value !== lowest.value) highlights.push({ label: 'Highest vs lowest', value: `${new Intl.NumberFormat('en-US', { maximumFractionDigits: 1 }).format(highest.value / lowest.value)}x` });
  }
  const topRow = indexed.find((entry) => entry.point === highest)!.row;
  const ratio = lowest.value > 0 && highest.value !== lowest.value ? highest.value / lowest.value : null;
  let takeaway: string;
  if (viz.kind === 'line') {
    const move = first.value === 0 ? '' : ` (${percent(((last.value - first.value) / Math.abs(first.value)) * 100)})`;
    const verb = last.value > first.value ? 'rose' : last.value < first.value ? 'fell' : 'was unchanged';
    const course = `${verb} from ${first.text} in ${when(first.x)} to ${last.text} in ${when(last.x)}${last.value === first.value ? '' : move}`;
    takeaway = capped
      ? `Among the first ${shown} rows shown, ${metric.toLowerCase()} ${course}; the highest of these was ${highest.text} in ${when(highest.x)}.`
      : `${metric} ${course}; the peak was ${highest.text} in ${when(highest.x)}.`;
  } else if (capped) {
    takeaway = highest.value === lowest.value
      ? `The first ${shown} rows shown all have the same ${metric.toLowerCase()}: ${highest.text}. Rows not shown may differ.`
      : `Among the first ${shown} rows shown, ${highest.x} has the highest ${metric.toLowerCase()} at ${highest.text}. A row not shown could be higher.`;
  } else if (highest.value === lowest.value) {
    takeaway = `All ${points.length} ${dimension?.toLowerCase() ?? 'item'} values have the same ${metric.toLowerCase()}: ${highest.text}.`;
  } else {
    takeaway = `${highest.x} has the highest ${metric.toLowerCase()} at ${highest.text}${ratio ? (ratio < 2 ? `, ${new Intl.NumberFormat('en-US', { maximumFractionDigits: 0 }).format((ratio - 1) * 100)}% above ${lowest.x}` : `, ${new Intl.NumberFormat('en-US', { maximumFractionDigits: 1 }).format(ratio)}x ${lowest.x}`) : `, ahead of ${lowest.x} at ${lowest.text}`}.`;
  }
  const limits = viz.kind === 'line'
    ? [`Covers ${points.length} periods, ${when(first.x)} to ${when(last.x)}. It shows what changed, not why.`, 'The latest period may be only partly covered, which can make a recent drop look bigger than it is.']
    : [`Compares only the ${points.length} rows returned; anything not returned is not shown.`];
  return {
    kind: viz.kind,
    metric,
    dimension,
    hero: { caption: viz.kind === 'line' ? `${metric}, peak${ofShown} (${when(highest.x)})` : `${metric}, top ${dimension?.toLowerCase() ?? 'item'}${ofShown}: ${highest.x}`, value: highest.text, exact: String(topRow[yIndex]), compact: compactWith(highest.value, unit) },
    highlights,
    points: ordered,
    note,
    takeaway,
    limits,
    scope: scopePhrases(answer.evidence?.filters),
    always: scopePhrases(answer.evidence?.limits),
  };
}

/** An area line for a time series. The x axis is temporal only when every point parses as a date; otherwise it is an ordered category axis. */
export function storyLineSpec(story: Story): Record<string, unknown> {
  const temporal = story.points.every((p) => !Number.isNaN(Date.parse(p.x)));
  return {
    $schema: 'https://vega.github.io/schema/vega-lite/v5.json',
    data: { values: story.points.map((p) => ({ x: p.x, value: p.value, label: p.text })) },
    mark: { type: 'area', line: { color: '#2f5d3a', strokeWidth: 2 }, color: '#2f5d3a', opacity: 0.12, point: { color: '#2f5d3a', size: 42 } },
    encoding: {
      x: { field: 'x', type: temporal ? 'temporal' : 'ordinal', title: story.dimension ?? '', axis: { labelColor: '#5b635c', grid: false } },
      y: { field: 'value', type: 'quantitative', title: story.metric, axis: { labelColor: '#5b635c', gridColor: '#eceee9', format: '~s' } },
      tooltip: [{ field: 'x', title: story.dimension ?? 'Period' }, { field: 'label', title: story.metric }],
    },
    height: 240,
    config: { view: { stroke: null }, axis: { domain: false, tickColor: '#dce1dc', titleColor: '#5b635c', titleFontWeight: 500 } },
  };
}

export interface FollowUp {
  label: string;
  /** A complete, self-contained question. It is asked as a new run: nothing from this answer is carried over behind the scenes. */
  question: string;
}

/** Follow-up questions drawn only from this answer and the vocabulary the person is already allowed to see (dimension names, when the screen has them). At most four. */
export function followUps(story: Story, answer: AnswerOutcome, dimensions: string[] = []): FollowUp[] {
  const metric = story.metric.toLowerCase();
  const out: FollowUp[] = [];
  if (story.kind === 'bar' && story.dimension && story.points.length >= 2) {
    const top = story.points[0];
    const bottom = story.points[story.points.length - 1];
    out.push({ label: `Only ${top.x}`, question: `What is the ${metric} for ${top.x}?` });
    if (bottom.x !== top.x) out.push({ label: `Only ${bottom.x}`, question: `What is the ${metric} for ${bottom.x}?` });
  }
  const used = new Set(answer.evidence.dimension_ids.map((id) => prettyLabel(id).toLowerCase()));
  for (const name of dimensions) {
    if (out.length >= 4) break;
    if (!used.has(name.toLowerCase())) out.push({ label: `By ${name.toLowerCase()}`, question: `Show ${metric} by ${name.toLowerCase()}` });
  }
  return out.slice(0, 4);
}

const OPERATOR_WORDS: Record<string, string> = {
  equals: 'is', not_equals: 'is not', in: 'is', not_in: 'is not',
  greater_than: 'is more than', greater_than_or_equal: 'is at least', less_than: 'is less than', less_than_or_equal: 'is at most',
};
const dateOnly = (value: unknown): string => String(value).replace(/T.*$/, '');
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

const joinOr = (values: string[]) => {
  if (values.length > 5) return `${values.slice(0, 3).join(', ')} or ${values.length - 3} others`;  // a long list (a metric excludes many codes) stays one readable phrase
  return values.length <= 1 ? values.join('') : `${values.slice(0, -1).join(', ')} or ${values[values.length - 1]}`;
};

/** What the question applied, in words, from the evidence's filter list. A from and a to bound on one field read as a period. */
export function scopePhrases(filters: AppliedFilter[] | undefined): string[] {
  const groups = new Map<string, { field: string; operator: string; values: string[] }>();
  for (const f of filters ?? []) {
    const key = `${f.field_id}|${f.operator}`;
    const group = groups.get(key) ?? { field: prettyLabel(f.field_id), operator: f.operator, values: [] };
    group.values.push(f.value === null || f.value === undefined ? '' : String(f.value));
    groups.set(key, group);
  }
  const phrases: string[] = [];
  const periods = new Map<string, { from?: string; to?: string; before?: boolean }>();
  for (const f of filters ?? []) {
    if (!['greater_than_or_equal', 'less_than_or_equal', 'less_than'].includes(f.operator) || typeof f.value !== 'string' || !/^\d{4}-\d{2}-\d{2}/.test(f.value)) continue;
    const period = periods.get(f.field_id) ?? {};
    if (f.operator === 'greater_than_or_equal') period.from = dateOnly(f.value);
    else { period.to = dateOnly(f.value); period.before = f.operator === 'less_than'; }
    periods.set(f.field_id, period);
  }
  const inPeriod = new Set<string>();
  for (const [field, p] of periods) {
    inPeriod.add(field);
    phrases.push(`${prettyLabel(field)} ${p.from && p.to ? `from ${p.from} ${p.before ? 'to before' : 'to'} ${p.to}` : p.from ? `from ${p.from}` : `${p.before ? 'before' : 'up to'} ${p.to}`}`);
  }
  for (const [key, g] of groups) {
    if (g.operator === 'equals' && g.values.length === 1 && (g.values[0] === 'true' || g.values[0] === 'false')) { phrases.push(`${g.field}: ${g.values[0] === 'true' ? 'yes' : 'no'}`); continue; }  // a yes/no field reads better than "is false"
    if (inPeriod.has(key.split('|')[0]) && ['greater_than_or_equal', 'less_than_or_equal', 'less_than'].includes(g.operator)) continue;
    phrases.push(`${g.field} ${OPERATOR_WORDS[g.operator] ?? g.operator.replace(/_/g, ' ')} ${joinOr(g.values)}`);
  }
  return phrases;
}
