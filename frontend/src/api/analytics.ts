import { apiClient } from './axios';

const invalidators = new Set<() => void>();
export function registerAnalyticsInvalidation(invalidate: () => void) {
  invalidators.add(invalidate);
  return () => { invalidators.delete(invalidate); };
}
export function invalidateAnalyticsRequests() {
  invalidators.forEach(invalidate => invalidate());
}

export type AnalyticsScope = 'project' | 'workspace';
export interface Range { date_from: string; date_to: string }
interface Statistics { median_hours: number | null; p90_hours: number | null; sample_count: number }
interface Day extends Statistics { date: string }
interface Workload { assignees: { id: string; name: string; open_tasks: number }[]; unassigned_count: number; truncated: boolean }
export interface Analytics {
  as_of: string;
  date_range: Range;
  open_tasks_by_status: { TODO: number; IN_PROGRESS: number; REVIEW: number };
  overdue_tasks: number;
  cycle_time: Statistics & { daily: Day[] };
  projects?: { included_count: number; limit: number; truncated: boolean };
  workload?: Workload;
}
const object = (v: unknown): v is Record<string, unknown> => typeof v === 'object' && v !== null && !Array.isArray(v);
const count = (v: unknown): v is number => typeof v === 'number' && Number.isSafeInteger(v) && v >= 0;
const metric = (v: unknown): v is number | null => v === null || (typeof v === 'number' && Number.isFinite(v) && v >= 0);
const uuid = (v: unknown): v is string => typeof v === 'string' && /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(v);
export function dayValue(v: unknown): number {
  if (typeof v !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(v)) return NaN;
  const time = Date.parse(v + 'T00:00:00Z');
  return Number.isFinite(time) && new Date(time).toISOString().slice(0, 10) === v ? time : NaN;
}
function validTimestamp(value: unknown): value is string {
  if (typeof value !== 'string') return false;
  const match = /^(\d{4}-\d{2}-\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,6}))?(Z|([+-])(\d{2}):(\d{2}))$/.exec(value);
  if (!match || match[1].startsWith('0000') || !Number.isFinite(dayValue(match[1]))) return false;
  const hour = Number(match[2]), minute = Number(match[3]), second = Number(match[4]);
  const offsetHours = Number(match[8] ?? 0), offsetMinutes = Number(match[9] ?? 0);
  if (hour > 23 || minute > 59 || second > 59 || offsetHours > 23 || offsetMinutes > 59) return false;
  const timestamp = Date.parse(value);
  if (!Number.isFinite(timestamp)) return false;
  const offset = (offsetHours * 60 + offsetMinutes) * (match[7] === '-' ? -1 : 1);
  const local = new Date(timestamp + offset * 60000).toISOString();
  const milliseconds = (match[5] ?? '').padEnd(3, '0').slice(0, 3);
  return local === `${match[1]}T${match[2]}:${match[3]}:${match[4]}.${milliseconds}Z`;
}
export function validRange(range: Range): boolean {
  const start = dayValue(range.date_from), end = dayValue(range.date_to);
  const today = dayValue(new Date().toISOString().slice(0, 10));
  return Number.isFinite(start) && Number.isFinite(end) && start <= end && end <= today && end - start < 90 * 86400000;
}
const stats = (v: unknown): v is Statistics => object(v) && metric(v.median_hours) && metric(v.p90_hours) && count(v.sample_count) &&
  (v.sample_count === 0 ? v.median_hours === null && v.p90_hours === null : v.median_hours !== null && v.p90_hours !== null);
export async function getAnalytics(scope: AnalyticsScope, id: string, range: Range, privileged: boolean, signal: AbortSignal): Promise<Analytics> {
  if (!uuid(id)) throw new Error('Invalid identifier');
  const { data } = await apiClient.get<unknown>(`/api/${scope === 'project' ? 'projects' : 'workspaces'}/${id}/analytics/`, { params: range, signal });
  if (!object(data) || !validTimestamp(data.as_of) ||
      !object(data.date_range) || data.date_range.date_from !== range.date_from || data.date_range.date_to !== range.date_to ||
      !object(data.open_tasks_by_status) || !count(data.open_tasks_by_status.TODO) || !count(data.open_tasks_by_status.IN_PROGRESS) || !count(data.open_tasks_by_status.REVIEW) ||
      !count(data.overdue_tasks) || !object(data.cycle_time) || !stats(data.cycle_time) || !Array.isArray(data.cycle_time.daily) ||
      data.cycle_time.daily.length !== (dayValue(range.date_to) - dayValue(range.date_from)) / 86400000 + 1 ||
      !data.cycle_time.daily.every((day: unknown, i: number) => object(day) && stats(day) && day.date === new Date(dayValue(range.date_from) + i * 86400000).toISOString().slice(0, 10))) throw new Error('Invalid analytics response');
  const result: Analytics = {
    as_of: data.as_of, date_range: { ...range },
    open_tasks_by_status: { TODO: data.open_tasks_by_status.TODO, IN_PROGRESS: data.open_tasks_by_status.IN_PROGRESS, REVIEW: data.open_tasks_by_status.REVIEW },
    overdue_tasks: data.overdue_tasks, cycle_time: { median_hours: data.cycle_time.median_hours, p90_hours: data.cycle_time.p90_hours, sample_count: data.cycle_time.sample_count, daily: (data.cycle_time.daily as Day[]).map(day => ({ date: day.date, median_hours: day.median_hours, p90_hours: day.p90_hours, sample_count: day.sample_count })) },
  };
  if (scope === 'workspace') {
    const p = data.projects;
    if (!object(p) || !count(p.included_count) || p.limit !== 200 || p.included_count > 200 || typeof p.truncated !== 'boolean') throw new Error('Invalid analytics response');
    result.projects = { included_count: p.included_count, limit: p.limit, truncated: p.truncated };
  }
  if (privileged && data.workload !== undefined) {
    const w = data.workload;
    if (!object(w) || !Array.isArray(w.assignees) || w.assignees.length > 50 || !count(w.unassigned_count) || typeof w.truncated !== 'boolean' ||
        !w.assignees.every((a: unknown) => object(a) && uuid(a.id) && typeof a.name === 'string' && count(a.open_tasks))) throw new Error('Invalid analytics response');
    result.workload = { assignees: w.assignees.map(a => ({ id: a.id, name: a.name, open_tasks: a.open_tasks })), unassigned_count: w.unassigned_count, truncated: w.truncated };
  }
  return result;
}
