import { apiClient } from './axios';

export interface Signal {
  id: string;
  weight: number;
  score: number | null;
  available: boolean;
  reason_code: string;
  reason: string;
  evidence: Record<string, string | number | boolean | null>;
}

export interface Freshness {
  snapshot_fresh: boolean;
  github_data_fresh: boolean;
  snapshot_age_seconds: number | null;
  github_age_seconds: number | null;
  last_sync_status?: 'NEVER' | 'RUNNING' | 'SUCCESS' | 'PARTIAL' | 'FAILED' | null;
}

export interface Health {
  score: number | null;
  label: string | null;
  signals: Record<string, Signal>;
  available_weight: number;
  insufficient_data: boolean;
  computed_at: string | null;
  data_synced_at: string | null;
  freshness: Freshness;
  detector_availability: Record<string, string>;
  limitations: string[];
  recompute_status: string;
}

export interface EngineeringAlert {
  type: string;
  severity: string;
  message: string;
  first_seen: string;
  last_seen: string;
  metadata: { task_id?: string | null; pr_number?: number | null };
}

export interface AlertPage {
  count: number;
  page: number;
  page_size: number;
  results: EngineeringAlert[];
  freshness: Freshness;
  detector_availability: Record<string, string>;
}

export const getHealth = async (projectId: string, signal: AbortSignal): Promise<Health> =>
  (await apiClient.get<Health>(`/api/projects/${projectId}/health/`, { signal })).data;
export const getAlerts = async (projectId: string, page: number, signal: AbortSignal): Promise<AlertPage> =>
  (await apiClient.get<AlertPage>(`/api/projects/${projectId}/alerts/`, { params: { page, page_size: 20 }, signal })).data;
export const recomputeHealth = async (projectId: string, signal: AbortSignal): Promise<Health> =>
  (await apiClient.post<Health>(`/api/projects/${projectId}/health/recompute/`, {}, { signal })).data;
