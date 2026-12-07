/** "Verify and certify" a standard answer (stage S3). The server decides everything: who may certify, whether the answer can become a
 * certified definition, and the checks. This module only calls it and puts its answers into plain words. */

import type { GovernedConfig } from './types';

type Fetch = typeof fetch;

export interface CertifyCheck {
  check: 'same_sql_same_rows' | 'compiler_reproduces_rows' | 'groups_add_up' | string;
  passed: boolean;
  detail: string;
}

export interface CertifyNames {
  metric_id: string;
  display_name: string;
  description?: string;
}

export interface CertifyPreview {
  run_id: string;
  question: string;
  reading: string | null;
  sql: string;
  base_version: string;
  metric_id: string;
  display_name: string;
  certifiable: boolean;
  why_not: string[];
  checks: CertifyCheck[];
  fingerprint: string | null;
  draft: null | {
    version: string;
    added: { fields: string[]; filters: string[]; dimensions: string[]; metric: string[] };
    metric: { id: string; aggregation: string; measure_field_id: string | null; required_filter_ids: string[] };
    filters: { id: string; field_id: string; operator: string; literal_value: unknown }[];
  };
}

export interface Certified {
  contract_id: string;
  version: string;
  metric_id: string;
  certified_by: string;
  previous_version: string;
}

export const CHECK_LABELS: Record<string, string> = {
  same_sql_same_rows: 'The same query gives the same rows again',
  compiler_reproduces_rows: 'The certified compiler returns exactly these rows',
  groups_add_up: 'The groups add up to the total',
};

const CODES: Record<string, string> = {
  certifier_role_required: 'Only a certifier can certify an answer.',
  human_required: 'Agents and delegated callers cannot certify.',
  own_answer: 'You asked this question, so someone else has to certify the answer.',
  no_standard_answer: 'This run has no standard answer to certify.',
  draft_changed: 'The draft changed since you checked it. Check it again.',
  checks_failed: 'The checks did not pass, so it cannot be certified.',
  metric_id_taken: 'That id is already used in the definitions. Choose another.',
  bad_metric_id: 'An id is lower-case letters, digits and underscores, starting with a letter.',
  certify_not_configured: 'Certifying from an answer is not turned on here.',
};

export class CertifyError extends Error {}

function headers(config: GovernedConfig): HeadersInit {
  return { 'Content-Type': 'application/json', Authorization: `Bearer ${config.token}`, ...(config.apiKey ? { 'X-API-Key': config.apiKey } : {}) };
}

async function failure(response: Response): Promise<never> {
  let code = '';
  try {
    const body = (await response.json()) as { detail?: unknown };
    const detail = body.detail as { code?: string; detail?: string } | string | undefined;
    code = typeof detail === 'string' ? detail : detail?.code ?? '';
    if (typeof detail === 'object' && detail?.code === 'checks_failed' && detail.detail) throw new CertifyError(`${CODES.checks_failed} ${detail.detail}`);
  } catch (error) {
    if (error instanceof CertifyError) throw error;
  }
  throw new CertifyError(CODES[code] ?? `The request failed (${code || response.status}).`);
}

const url = (config: GovernedConfig, path: string) => `${config.baseUrl}/api/v2/analytics${path}`;

/** True when the signed-in person is a certifier: the server answers its read-only list only to them. Never throws. */
export async function canCertify(config: GovernedConfig, doFetch: Fetch = fetch): Promise<boolean> {
  if (!config.token || config.demoVisitor) return false;
  try {
    return (await doFetch(url(config, '/standard-answers/worth-certifying'), { headers: headers(config) })).ok;
  } catch {
    return false;
  }
}

/** The draft this answer would become and the checks. Writes nothing. */
export const previewCertify = (config: GovernedConfig, runId: string, names?: CertifyNames, doFetch: Fetch = fetch) =>
  doFetch(url(config, `/runs/${encodeURIComponent(runId)}/certify/preview`), { method: 'POST', headers: headers(config), body: JSON.stringify(names ?? {}) })
    .then(async (response) => (response.ok ? (response.json() as Promise<CertifyPreview>) : failure(response)));

/** Certify exactly the previewed draft (its fingerprint). */
export const certify = (config: GovernedConfig, runId: string, names: CertifyNames, fingerprint: string, doFetch: Fetch = fetch) =>
  doFetch(url(config, `/runs/${encodeURIComponent(runId)}/certify`), { method: 'POST', headers: headers(config), body: JSON.stringify({ ...names, fingerprint }) })
    .then(async (response) => (response.ok ? (response.json() as Promise<Certified>) : failure(response)));

/** One plain line for the draft's measure: "sum of quantity, on lines where ...". */
export function draftLine(preview: CertifyPreview): string {
  if (!preview.draft) return '';
  const { metric, filters } = preview.draft;
  const what = metric.aggregation === 'count' ? 'number of lines' : `${metric.aggregation.replace('_', ' ')} of ${(metric.measure_field_id ?? '').split('.').pop()}`;
  const added = filters.map((f) => `${f.field_id.split('.').pop()} ${f.operator.replace(/_/g, ' ')} ${JSON.stringify(f.literal_value)}`);
  const reused = metric.required_filter_ids.filter((id) => !filters.some((f) => f.id === id));
  const conditions = [...reused.map((id) => `${id.replace(/_/g, ' ')} (already certified)`), ...added];
  return conditions.length ? `${what}, on ${conditions.join(' and ')}` : what;
}
