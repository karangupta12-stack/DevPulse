import { apiClient } from './axios';

export interface Limitation { code: string; reason?: string; kind?: string }
export interface TrendBucket {
  start: string; end_exclusive: string; observed_through: string; partial: boolean;
  task_completions: number; prs_opened: number | null; prs_merged: number | null;
  ci: { eligible: number | null; successful: number | null; failed: number | null; success_rate: number | null; reason_code: string };
  github_reason_code: string;
}
export interface Trends {
  buckets: TrendBucket[];
  data_synced_at: string | null;
  github_data_fresh: boolean;
  last_sync_status: string | null;
  excluded_records: { prs_opened_missing_timestamp: number | null; ci_missing_timestamp: number | null };
  limitations: (string | Limitation)[];
}
export interface Recommendation {
  rule_id: string; priority: string; title: string; explanation: string;
  evidence: Record<string, string | number | boolean | null>;
  related: { task_id?: string; task_number?: number; pr_id?: string; pr_number?: number }[];
  source_computed_at: string | null; data_synced_at: string | null; github_data_fresh: boolean;
}
export interface Recommendations {
  evaluated_at: string; as_of: string | null; data_synced_at: string | null;
  context: { snapshot_fresh: boolean; github_data_fresh: boolean; snapshot_age_seconds: number | null; github_age_seconds: number | null; computed_at: string | null; data_synced_at: string | null; last_sync_status: string | null; connected: boolean };
  recommendations: Recommendation[]; limitations: Limitation[]; availability: string;
}
export const getTrends = async (projectId: string, signal: AbortSignal): Promise<Trends> =>
  (await apiClient.get<Trends>(`/api/projects/${projectId}/trends/`, { signal })).data;
export const getRecommendations = async (projectId: string, signal: AbortSignal): Promise<Recommendations> =>
  (await apiClient.get<Recommendations>(`/api/projects/${projectId}/recommendations/`, { signal })).data;
