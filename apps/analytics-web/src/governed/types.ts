// Mirrors packages/platform_contracts/analytics_v2.py and analytics_v2_api.py (ADS-045).

export interface OutcomeBase {
  contract_version: 'v2';
  query_id: string;
  tenant_id: string;
  user_id: string;
  dataset: string;
  generated_at: string;
  assumptions: string[];
}

export interface Claim {
  text: string;
  cites: string[];
}

export interface ResultTable {
  columns: string[];
  rows: (string | number | boolean | null)[][];
  row_count: number;
}

export interface Visualization {
  kind: 'stat' | 'line' | 'bar' | 'table';
  x_column: number | null;
  y_columns: number[];
  semantic_ids: string[];
  row_limit: number;
}

export interface AppliedFilter {
  field_id: string;
  operator: string;
  value?: string | number | boolean | null;
}

export interface MetricUnit {
  metric_id: string;
  kind: 'currency' | 'count' | string;
  code?: string | null;
  label?: string | null;
}

/** The unit alone, without the metric it belongs to. */
export type UnitShape = Pick<MetricUnit, 'kind' | 'code' | 'label'>;

export interface AnswerEvidence {
  semantic_contract_version: string | null;
  metric_ids: string[];
  dimension_ids: string[];
  /** The conditions the question applied (its filters and time period). */
  filters?: AppliedFilter[];
  /** The limits the metric itself always applies, from its certified contract. */
  limits?: AppliedFilter[];
  /** What each metric's number is measured in, when its certified contract says: a currency code or a counted thing. */
  units?: MetricUnit[];
  /** Set when the answer has exactly the request's row limit of rows, so more may exist; absent otherwise. */
  rows_capped_at?: number | null;
  result_fingerprint: string | null;
  /** A standard answer: the query the model wrote, its one-sentence reading, and the model and prompt versions. */
  generated_sql?: string | null;
  reading?: string | null;
  model_version?: string | null;
  prompt_version?: string | null;
}

export interface AnswerOutcome extends OutcomeBase {
  outcome: 'answer';
  /** False for a standard answer: the model wrote the query and no certified definition covers the question. Absent means certified. */
  certified?: boolean;
  answer: string;
  explanation_status: 'grounded' | 'evidence_only' | null;
  claims: Claim[];
  result: ResultTable | null;
  visualization: Visualization | null;
  evidence: AnswerEvidence;
}

export interface ClarifyOutcome extends OutcomeBase {
  outcome: 'clarify';
  questions: { id: string; prompt: string; choices: { id: string; label: string }[]; free_text_allowed: boolean }[];
}

export interface ReviewOutcome extends OutcomeBase {
  outcome: 'review';
  review_id: string;
  plan_fingerprint: string | null;
  risk_reasons: string[];
  expires_at: string;
  allowed_actions: ('approve' | 'edit' | 'reject')[];
}

export interface RefuseOutcome extends OutcomeBase {
  outcome: 'refuse';
  reason_code: string;
  explanation: string;
  remediation: string | null;
}

export interface FailedOutcome extends OutcomeBase {
  outcome: 'failed';
  error_code: string;
  message: string;
  retryable: boolean;
  /** A failed run is terminal: retry under a NEW idempotency key (the client's Try again already does). */
  retry_guidance?: 'resubmit_with_new_idempotency_key' | null;
}

export type Outcome = AnswerOutcome | ClarifyOutcome | ReviewOutcome | RefuseOutcome | FailedOutcome;

export type RunState = 'running' | 'waiting_clarification' | 'waiting_review' | 'terminal';

export interface RunResponse {
  run_id: string;
  state: RunState;
  outcome: Outcome | null;
}

export interface GovernedConfig {
  baseUrl: string;
  token: string;
  purpose: string;
  apiKey?: string;
  /** Public demo mode: no token; the server builds a sample-only identity from this anonymous visitor id. */
  demoVisitor?: string;
}

export interface TraceEntry {
  at: string;
  label: string;
  runId?: string;
  detail?: string;
}
