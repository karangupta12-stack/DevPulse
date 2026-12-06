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

const record = (value: unknown): value is Record<string, unknown> => typeof value === 'object' && value !== null && !Array.isArray(value);
const nullableNumber = (value: unknown) => value === null || (typeof value === 'number' && Number.isFinite(value));
const nullableString = (value: unknown) => value === null || typeof value === 'string';
const optionalString = (value: unknown) => value === undefined || typeof value === 'string';
const optionalNumber = (value: unknown) => value === undefined || (typeof value === 'number' && Number.isFinite(value));
const limitation = (value: unknown): value is Limitation => record(value) && typeof value.code === 'string' && optionalString(value.reason) && optionalString(value.kind);
const related = (value: unknown) => record(value) && optionalString(value.task_id) && optionalNumber(value.task_number) && optionalString(value.pr_id) && optionalNumber(value.pr_number);
const evidenceValue = (value: unknown) => value === null || typeof value === 'string' || typeof value === 'boolean' || (typeof value === 'number' && Number.isFinite(value));

export function isTrends(value: unknown): value is Trends {
  if (!record(value) || !Array.isArray(value.buckets) || !Array.isArray(value.limitations) || !record(value.excluded_records)) return false;
  return nullableString(value.data_synced_at) && typeof value.github_data_fresh === 'boolean' && nullableString(value.last_sync_status)
    && nullableNumber(value.excluded_records.prs_opened_missing_timestamp) && nullableNumber(value.excluded_records.ci_missing_timestamp)
    && value.limitations.every((item: unknown) => typeof item === 'string' || limitation(item))
    && value.buckets.every((bucket: unknown) => record(bucket) && typeof bucket.start === 'string' && typeof bucket.end_exclusive === 'string'
      && typeof bucket.observed_through === 'string' && typeof bucket.partial === 'boolean'
      && typeof bucket.task_completions === 'number' && Number.isFinite(bucket.task_completions)
      && nullableNumber(bucket.prs_opened) && nullableNumber(bucket.prs_merged) && typeof bucket.github_reason_code === 'string'
      && record(bucket.ci) && nullableNumber(bucket.ci.eligible) && nullableNumber(bucket.ci.successful)
      && nullableNumber(bucket.ci.failed) && nullableNumber(bucket.ci.success_rate) && typeof bucket.ci.reason_code === 'string');
}

export function isRecommendations(value: unknown): value is Recommendations {
  if (!record(value) || !record(value.context) || !Array.isArray(value.recommendations) || !Array.isArray(value.limitations)) return false;
  const context = value.context;
  return typeof value.evaluated_at === 'string' && nullableString(value.as_of) && nullableString(value.data_synced_at)
    && typeof value.availability === 'string' && typeof context.snapshot_fresh === 'boolean' && typeof context.github_data_fresh === 'boolean'
    && nullableNumber(context.snapshot_age_seconds) && nullableNumber(context.github_age_seconds)
    && nullableString(context.computed_at) && nullableString(context.data_synced_at) && nullableString(context.last_sync_status) && typeof context.connected === 'boolean'
    && value.limitations.every(limitation)
    && value.recommendations.every((item: unknown) => record(item) && typeof item.rule_id === 'string' && typeof item.priority === 'string'
      && typeof item.title === 'string' && typeof item.explanation === 'string' && record(item.evidence)
      && Object.values(item.evidence).every(evidenceValue) && Array.isArray(item.related) && item.related.every(related)
      && nullableString(item.source_computed_at) && nullableString(item.data_synced_at) && typeof item.github_data_fresh === 'boolean');
}

export const getTrends = async (projectId: string, signal: AbortSignal): Promise<unknown> =>
  (await apiClient.get<unknown>(`/api/projects/${projectId}/trends/`, { signal })).data;
export const getRecommendations = async (projectId: string, signal: AbortSignal): Promise<unknown> =>
  (await apiClient.get<unknown>(`/api/projects/${projectId}/recommendations/`, { signal })).data;
