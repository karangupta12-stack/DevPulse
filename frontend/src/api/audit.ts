import { apiClient } from './axios';

export const actionLabels = {
  LOGIN_SUCCESS: 'Signed in', LOGIN_FAILED: 'Failed sign-in', LOGOUT: 'Signed out',
  WORKSPACE_RENAMED: 'Workspace renamed', WORKSPACE_DELETED: 'Workspace deleted',
  PROJECT_CREATED: 'Project created', PROJECT_DELETED: 'Project deleted', MEMBER_INVITED: 'Member invited',
  INVITATION_ACCEPTED: 'Invitation accepted', MEMBER_ROLE_CHANGED: 'Member role changed', MEMBER_REMOVED: 'Member removed',
  TASK_DELETED: 'Task deleted', DOCUMENT_DELETED: 'Document deleted', API_REQUEST_DELETED: 'API request deleted',
  FILE_UPLOADED: 'File uploaded', FILE_DELETED: 'File deleted', GITHUB_CONNECTED: 'GitHub connected',
  GITHUB_DISCONNECTED: 'GitHub disconnected', GITHUB_SYNC_STARTED: 'GitHub sync started', HEALTH_RECOMPUTED: 'Health recalculated',
  DEPLOYMENT_RECORDED: 'Deployment recorded', DEPLOYMENT_DELETED: 'Deployment deleted',
} as const;
export type AuditAction = keyof typeof actionLabels;
export function isAction(value: string): value is AuditAction { return Object.hasOwn(actionLabels, value); }
export const workspaceActions = Object.keys(actionLabels).filter(isAction).filter(a => !['LOGIN_SUCCESS', 'LOGIN_FAILED', 'LOGOUT'].includes(a));
export const authActions: AuditAction[] = ['LOGIN_SUCCESS', 'LOGOUT'];
export const objectLabels = { USER: 'User', WORKSPACE: 'Workspace', PROJECT: 'Project', INVITATION: 'Invitation', MEMBER: 'Member', TASK: 'Task', DOCUMENT: 'Document', API_REQUEST: 'API request', FILE: 'File', GITHUB: 'GitHub', HEALTH: 'Health', DEPLOYMENT: 'Deployment' } as const;
export type ObjectType = keyof typeof objectLabels;
export function isObjectType(value: string): value is ObjectType { return Object.hasOwn(objectLabels, value); }
const record = (v: unknown): v is Record<string, unknown> => typeof v === 'object' && v !== null && !Array.isArray(v);
const nullableString = (v: unknown): v is string | null => v === null || typeof v === 'string';
export interface AuditRow {
  id: string; occurred_at: string | null; scope: 'WORKSPACE' | 'AUTH'; workspace_id: string | null;
  actor_id: string | null; project_id: string | null; object_id: string | null; action: string;
  object_type: string; safe_label: string; details: Record<string, unknown>; actor_name?: string | null; target_name?: string | null;
}
export interface AuditPage { results: AuditRow[]; next_cursor: string | null }
function isRow(value: unknown, scope: 'WORKSPACE' | 'AUTH'): value is AuditRow {
  return record(value) && typeof value.id === 'string' && value.id.length > 0 && nullableString(value.occurred_at) &&
    value.scope === scope && nullableString(value.workspace_id) && nullableString(value.actor_id) && nullableString(value.project_id) &&
    nullableString(value.object_id) && typeof value.action === 'string' && typeof value.object_type === 'string' &&
    typeof value.safe_label === 'string' && record(value.details) &&
    (scope === 'AUTH' || (nullableString(value.actor_name) && nullableString(value.target_name)));
}
export interface AuditFilters { action?: AuditAction; object_type?: ObjectType; actor_id?: string; date_from?: string; date_to?: string }
export async function getAuditPage(workspaceId: string | null, filters: AuditFilters, cursor: string | null, signal: AbortSignal): Promise<AuditPage> {
  const params: Record<string, string | number> = { page_size: 50 };
  if (filters.action && isAction(filters.action)) params.action = filters.action;
  if (filters.object_type && isObjectType(filters.object_type)) params.object_type = filters.object_type;
  if (filters.actor_id) params.actor_id = filters.actor_id;
  if (filters.date_from) params.date_from = filters.date_from;
  if (filters.date_to) params.date_to = filters.date_to;
  if (cursor) params.cursor = cursor;
  const scope = workspaceId ? 'WORKSPACE' : 'AUTH';
  const url = workspaceId ? '/api/workspaces/' + workspaceId + '/audit-logs/' : '/api/users/me/audit-logs/';
  const response = await apiClient.get<unknown>(url, { params, signal });
  const data = response.data;
  if (!record(data) || !Array.isArray(data.results) || !data.results.every((row: unknown) => isRow(row, scope)) ||
      !nullableString(data.next_cursor) || data.next_cursor === '') throw new Error('Invalid activity response');
  if (data.results.some((row: AuditRow) => row.workspace_id !== workspaceId)) throw new Error('Invalid activity scope');
  return { results: data.results, next_cursor: data.next_cursor };
}
