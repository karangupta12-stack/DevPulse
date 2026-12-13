import { forwardRef, useCallback, useEffect, useImperativeHandle, useLayoutEffect, useRef, useState } from 'react';
import axios from 'axios';
import { actionLabels, authActions, getAuditPage, isAction, isObjectType, objectLabels, workspaceActions } from '../api/audit';
import type { AuditFilters, AuditRow } from '../api/audit';
import type { WorkspaceMember } from '../types/membership';

// Client-side compliance with the server-enforced user throttle, not a security boundary.
const cooldowns = new Map<string, number>();
const input = 'rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-sm text-slate-100 disabled:opacity-50';
const roles = ['OWNER', 'ADMIN', 'MEMBER', 'VIEWER'];
function retrySeconds(value: unknown): number {
  if (typeof value === 'string' || typeof value === 'number') {
    const text = String(value).trim();
    if (/^\d+$/.test(text)) return Math.max(1, Number(text));
    const date = Date.parse(text);
    if (Number.isFinite(date)) return Math.max(1, Math.ceil((date - Date.now()) / 1000));
  }
  return 60; // Conservative fallback when Retry-After is absent or unreadable.
}
function dateValue(value: string): number | null {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return null;
  const n = Date.parse(value + 'T00:00:00Z');
  return Number.isFinite(n) && new Date(n).toISOString().slice(0, 10) === value ? n : null;
}
function dateError(from: string, to: string): string | null {
  const end = to ? dateValue(to) : dateValue(new Date().toISOString().slice(0, 10));
  const start = from ? dateValue(from) : end === null ? null : end - 179 * 86400000;
  if (start === null || end === null) return 'Enter valid dates.';
  if (start > end) return 'The start date must be on or before the end date.';
  if (end - start >= 180 * 86400000) return 'Choose a range of at most 180 days.';
  return null;
}
function details(row: AuditRow): string {
  const d = row.details;
  const role = (v: unknown): v is string => typeof v === 'string' && roles.includes(v);
  if (row.action === 'DEPLOYMENT_RECORDED' || row.action === 'DEPLOYMENT_DELETED') {
    const environment = typeof d.environment === 'string' && ['DEVELOPMENT', 'STAGING', 'PRODUCTION'].includes(d.environment) ? d.environment : null;
    const status = typeof d.status === 'string' && ['SUCCESS', 'FAILED', 'ROLLED_BACK'].includes(d.status) ? d.status : null;
    const backdated = typeof d.backdated === 'boolean' ? (d.backdated ? 'Backdated' : 'Not backdated') : null;
    return [environment, status, backdated].filter(Boolean).join(' · ') || '—';
  }
  if ((row.action === 'MEMBER_INVITED' || row.action === 'INVITATION_ACCEPTED') && role(d.role)) return 'Invited as ' + d.role + '.';
  if (row.action === 'MEMBER_ROLE_CHANGED' && role(d.old_role) && role(d.new_role)) return 'Role changed from ' + d.old_role + ' to ' + d.new_role + ': ' + (row.target_name || 'Former member') + '.';
  if (row.action === 'MEMBER_REMOVED' && typeof d.target_id === 'string') return 'Member removed: ' + (row.target_name || 'Former member') + '.';
  if (row.action === 'TASK_DELETED' && typeof d.task_number === 'number' && Number.isInteger(d.task_number) && d.task_number > 0 && d.task_number <= 2147483647) return 'Deleted TASK-' + d.task_number + '.';
  return '—';
}
function timestamp(value: string | null): string {
  if (!value || !Number.isFinite(Date.parse(value))) return 'Unavailable';
  return new Intl.DateTimeFormat('en-GB', { dateStyle: 'medium', timeStyle: 'short', timeZone: 'UTC' }).format(new Date(value)) + ' UTC';
}
export interface AuditActivityHandle { invalidate: () => void }
interface Props { userId: string; workspaceId: string | null; members?: WorkspaceMember[]; isCurrent: () => boolean; onDenied?: () => void }
export const AuditActivity = forwardRef<AuditActivityHandle, Props>(function AuditActivity({ userId, workspaceId, members = [], isCurrent, onDenied }, ref) {
  const [filters, setFilters] = useState<AuditFilters>({});
  const [from, setFrom] = useState('');
  const [to, setTo] = useState('');
  const [rows, setRows] = useState<AuditRow[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState('');
  const [note, setNote] = useState('');
  const [now, setNow] = useState(Date.now());
  const epoch = useRef(0);
  const controller = useRef<AbortController | null>(null);
  const busy = useRef(false);
  const activeContext = useRef(false);
  const denied = useRef(onDenied);
  denied.current = onDenied;
  const remaining = Math.max(0, Math.ceil(((cooldowns.get(userId) || 0) - now) / 1000));

  const invalidate = useCallback(() => { epoch.current += 1; controller.current?.abort(); controller.current = null; busy.current = false; }, []);
  const deactivate = useCallback(() => { activeContext.current = false; invalidate(); }, [invalidate]);
  function isActive(generation: number) { return activeContext.current && isCurrent() && generation === epoch.current; }
  useImperativeHandle(ref, () => ({ invalidate: deactivate }), [deactivate]);
  useLayoutEffect(() => {
    activeContext.current = true;
    return () => deactivate();
  }, [deactivate]);
  async function fetchPage(active: AuditFilters, next: string | null, generation: number, recovering = false) {
    if (!isActive(generation) || busy.current || (cooldowns.get(userId) || 0) > Date.now()) return;
    busy.current = true;
    const request = new AbortController();
    controller.current = request;
    setLoading(true); setError('');
    try {
      const page = await getAuditPage(workspaceId, active, next, request.signal);
      if (!isActive(generation) || request.signal.aborted) return;
      setRows(previous => {
        if (!next) return page.results;
        const seen = new Set(previous.map(row => row.id));
        return [...previous, ...page.results.filter(row => { if (seen.has(row.id)) return false; seen.add(row.id); return true; })];
      });
      setCursor(page.next_cursor); setLoaded(true);
    } catch (err: unknown) {
      if (!isActive(generation) || request.signal.aborted) return;
      const status = axios.isAxiosError(err) ? err.response?.status : undefined;
      if (status === 401 || status === 403 || status === 404) {
        invalidate(); setRows([]); setCursor(null); setLoaded(false); setLoading(false);
        if (workspaceId) denied.current?.();
        else setError('Account activity is unavailable.');
      } else if (status === 429) {
        const wait = axios.isAxiosError(err) ? retrySeconds(err.response?.headers?.['retry-after']) : 60;
        cooldowns.set(userId, Math.max(cooldowns.get(userId) || 0, Date.now() + wait * 1000)); setNow(Date.now()); setError('Too many requests. Please wait before trying again.');
      } else if (status === 400 && next && !recovering) {
        invalidate(); setRows([]); setCursor(null); setLoaded(false);
        setNote('The activity list needs to be refreshed. Showing the first page again.');
        void fetchPage(active, null, epoch.current, true);
      } else setError(status === 400 ? 'These filters could not be applied. Check the date range and try again.' : 'Activity is temporarily unavailable. Please try again.');
    } finally {
      if (isActive(generation) && !request.signal.aborted) { busy.current = false; controller.current = null; setLoading(false); }
    }
  }
  function reset(active: AuditFilters) {
    invalidate(); setFilters(active); setRows([]); setCursor(null); setLoaded(false); setNote(''); setError(''); setLoading(false);
    void fetchPage(active, null, epoch.current);
  }
  useEffect(() => {
    const generation = epoch.current;
    Promise.resolve().then(() => { if (isActive(generation)) void fetchPage({}, null, generation); });
    // Component is keyed by scope; requests are reset on unmount.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  useEffect(() => {
    if (remaining <= 0) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [remaining]);
  const actions = workspaceId ? workspaceActions : authActions;
  return <section className="rounded-2xl border border-slate-800/80 bg-[#0c101c] p-6 space-y-4">
    <div><h2 className="text-sm font-semibold text-white">{workspaceId ? 'Workspace activity' : 'Account Sign-In Activity'}</h2><p className="mt-1 text-xs text-slate-400">{filters.date_from || filters.date_to ? 'Applied UTC range: ' + (filters.date_from || '179 days before end') + ' to ' + (filters.date_to || 'today') : 'Showing the last 180 days (UTC)'}</p></div>
    <div className="flex flex-wrap items-end gap-3">
      {workspaceId && <label className="text-xs text-slate-400">Actor<br/><select className={input} value={filters.actor_id || ''} onChange={e => reset({ ...filters, actor_id: e.target.value || undefined })}><option value="">All actors</option>{members.filter(m => m.workspace === workspaceId).map(m => <option key={m.user.id} value={m.user.id}>{m.user.name || 'Member'}</option>)}</select></label>}
      <label className="text-xs text-slate-400">Action<br/><select className={input} value={filters.action || ''} onChange={e => reset({ ...filters, action: isAction(e.target.value) && actions.includes(e.target.value) ? e.target.value : undefined })}><option value="">All actions</option>{actions.map(action => <option key={action} value={action}>{actionLabels[action]}</option>)}</select></label>
      {workspaceId && <label className="text-xs text-slate-400">Object type<br/><select className={input} value={filters.object_type || ''} onChange={e => reset({ ...filters, object_type: isObjectType(e.target.value) ? e.target.value : undefined })}><option value="">All objects</option>{Object.entries(objectLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>}
      <label className="text-xs text-slate-400">From (UTC)<br/><input className={input} type="date" value={from} onChange={e => setFrom(e.target.value)} /></label>
      <label className="text-xs text-slate-400">To (UTC)<br/><input className={input} type="date" value={to} onChange={e => setTo(e.target.value)} /></label>
      <button className={input} type="button" onClick={() => { const validation = dateError(from, to); if (validation) setError(validation); else reset({ ...filters, date_from: from || undefined, date_to: to || undefined }); }}>Apply dates</button>
      <button className={input} type="button" onClick={() => { setFrom(''); setTo(''); reset({}); }}>Clear filters</button>
    </div>
    {note && <p role="status" className="text-sm text-slate-300">{note}</p>}
    {error && <p role="alert" className="text-sm text-amber-300">{error}{rows.length > 0 && ' Showing available activity.'}</p>}
    {remaining > 0 && <p role="status" className="text-sm text-amber-300">Please wait {remaining} seconds before requesting activity.</p>}
    {loading && !loaded && <p role="status" className="text-sm text-slate-400">Loading activity...</p>}
    {loaded && rows.length === 0 && <p className="text-sm text-slate-400">No activity in this range.</p>}
    {rows.length > 0 && <div className="overflow-x-auto"><table className="w-full text-left text-sm text-slate-300"><thead className="text-xs text-slate-400"><tr><th className="p-2">Time</th>{workspaceId && <th className="p-2">Actor</th>}<th className="p-2">Action</th>{workspaceId && <><th className="p-2">Object</th><th className="p-2">Details</th></>}</tr></thead><tbody>{rows.map(row => <tr key={row.id} className="border-t border-slate-800"><td className="p-2 whitespace-nowrap">{timestamp(row.occurred_at)}</td>{workspaceId && <td className="p-2 break-words">{row.actor_name || 'Former member'}</td>}<td className="p-2">{isAction(row.action) ? actionLabels[row.action] : 'Recorded activity'}</td>{workspaceId && <><td className="p-2 break-words">{isObjectType(row.object_type) ? objectLabels[row.object_type] : 'Object'}{row.safe_label && row.safe_label !== row.object_type ? ': ' + row.safe_label : ''}</td><td className="p-2 break-words">{details(row)}</td></>}</tr>)}</tbody></table></div>}
    {cursor && <button type="button" className={input} disabled={loading || remaining > 0} onClick={() => void fetchPage(filters, cursor, epoch.current)}>{loading ? 'Loading...' : 'Load more'}</button>}
    {!loaded && !loading && <button type="button" className={input} disabled={remaining > 0} onClick={() => void fetchPage(filters, null, epoch.current)}>Try again</button>}
  </section>;
});
