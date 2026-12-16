import type { HealthResponse, LocalDataset } from './types';

const API_BASE = import.meta.env.VITE_ANALYTICS_API_URL ?? '';

export async function getHealth(): Promise<HealthResponse> {
  const response = await fetch(`${API_BASE}/health`);
  if (!response.ok) throw new Error(`Health check failed (${response.status})`);
  return response.json() as Promise<HealthResponse>;
}

export async function getLocalDataset(): Promise<LocalDataset> {
  const response = await fetch(`${API_BASE}/api/v2/local/dataset`);
  if (!response.ok) throw new Error(`Dataset request failed (${response.status})`);
  return response.json() as Promise<LocalDataset>;
}
