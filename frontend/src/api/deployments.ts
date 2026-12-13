import { apiClient } from './axios';

export type Environment = 'DEVELOPMENT' | 'STAGING' | 'PRODUCTION';
export type DeploymentStatus = 'SUCCESS' | 'FAILED' | 'ROLLED_BACK';
export interface Deployment {
  id: string; project_id: string; environment: Environment; status: DeploymentStatus;
  version: string; commit_sha: string | null; deployed_at: string; notes: string;
  recorded_by: string; recorded_by_name: string | null; created_at: string;
}
export interface DeploymentInput {
  environment: Environment; status: DeploymentStatus; version: string;
  commit_sha?: string; deployed_at?: string; notes?: string;
}
export interface Filters { environment?: Environment; status?: DeploymentStatus }
const object = (v: unknown): v is Record<string, unknown> => typeof v === 'object' && v !== null && !Array.isArray(v);
const date = (v: unknown): v is string => typeof v === 'string' && Number.isFinite(Date.parse(v));
function uuid(value: unknown): value is string {
  return typeof value === 'string' && value.length === 36 &&
    /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(value);
}
function collection(project: string) {
  if (!uuid(project)) throw new Error('Invalid project identifier');
  return `/api/projects/${project}/deployments/`;
}
function row(v: unknown, project: string): v is Deployment {
  return object(v) && uuid(v.id) && v.project_id === project &&
    typeof v.environment === 'string' && ['DEVELOPMENT', 'STAGING', 'PRODUCTION'].includes(v.environment) &&
    typeof v.status === 'string' && ['SUCCESS', 'FAILED', 'ROLLED_BACK'].includes(v.status) &&
    typeof v.version === 'string' && (v.commit_sha === null || typeof v.commit_sha === 'string') &&
    date(v.deployed_at) && date(v.created_at) && typeof v.notes === 'string' &&
    uuid(v.recorded_by) && (v.recorded_by_name === null || typeof v.recorded_by_name === 'string');
}
export async function listDeployments(project: string, filters: Filters, cursor: string | null, signal: AbortSignal) {
  const { data } = await apiClient.get<unknown>(collection(project), { params: { ...filters, ...(cursor ? { cursor } : {}) }, signal });
  if (!object(data) || !Array.isArray(data.results) || !data.results.every(v => row(v, project)) || !(data.next_cursor === null || typeof data.next_cursor === 'string')) throw new Error('Invalid deployment response');
  return { results: data.results as Deployment[], next_cursor: data.next_cursor as string | null };
}
export async function createDeployment(project: string, input: DeploymentInput, signal: AbortSignal) {
  const { data } = await apiClient.post<unknown>(collection(project), input, { signal });
  if (!row(data, project)) throw new Error('Invalid deployment response');
  return data;
}
export async function deleteDeployment(project: string, id: string, signal: AbortSignal) {
  if (!uuid(id)) throw new Error('Invalid deployment identifier');
  await apiClient.delete(`${collection(project)}${id}/`, { signal });
}
