export interface AnalyticsQueryResponse {
  contract_version: 'v1';
  query_id: string;
  query: string;
  dataset: string;
  status: 'succeeded' | 'failed';
  sql: string;
  columns: string[];
  rows: Record<string, unknown>[];
  row_count: number;
  execution_time_ms: number;
  truncated: boolean;
  chart_spec: Record<string, unknown> | null;
  error: string;
  generated_at: string;
}

export interface HealthResponse {
  service: 'analytics-api';
  status: 'ready' | 'degraded' | 'ok';
  /** Present only on the local click-through ("local DuckDB click-through"). */
  mode?: string;
  database_configured: boolean;
  llm_configured: boolean;
  degraded_reasons?: string[];
  contract_version: 'v1';
}

/** What the local click-through's Data sources screen lists (GET /api/v2/local/dataset). Names only. */
export interface LocalDataset {
  name: string;
  engine: string;
  note: string;
  tables: string[];
  metrics: { id: string; name: string; certification: string }[];
  dimensions: { id: string; name: string }[];
  questions: string[];
  live_model: boolean;
  /** The customer setting "Certified answers only"; false (the default) lets an uncovered question get a standard answer. */
  certified_only?: boolean;
  /** Questions no certified definition covers that have a recorded standard-answer reply. */
  standard_questions?: string[];
}
