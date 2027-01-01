import { forwardRef, useCallback, useEffect, useImperativeHandle, useLayoutEffect, useRef, useState } from 'react';
import axios from 'axios';
import { getAnalytics, registerAnalyticsInvalidation, validRange } from '../api/analytics';
import type { Analytics, AnalyticsScope, Range } from '../api/analytics';
import type { WorkspaceRole } from '../types/membership';

const cooldowns = new Map<string, number>();
const inputClass = 'rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-sm text-slate-200 disabled:opacity-50';
function defaultRange(): Range {
  const today = new Date().toISOString().slice(0, 10);
  return { date_from: new Date(Date.parse(today + 'T00:00:00Z') - 29 * 86400000).toISOString().slice(0, 10), date_to: today };
}
function retryAfter(value: unknown): number {
  const text = String(value ?? '').trim();
  if (/^\d+$/.test(text)) {
    const seconds = Number(text);
    return Math.min(86400, Math.max(1, seconds));
  }
  const legacy = /^(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday), (\d{2})-([A-Z][a-z]{2})-(\d{2}) (\d{2}:\d{2}:\d{2}) GMT$/.exec(text);
  const ascii = /^([A-Z][a-z]{2}) ([A-Z][a-z]{2}) ( [1-9]|[12]\d|3[01]|0[1-9]) (\d{2}:\d{2}:\d{2}) (\d{4})$/.exec(text);
  let canonical = text;
  if (legacy) {
    const current = new Date().getUTCFullYear();
    let year = current - current % 100 + Number(legacy[4]);
    if (year > current + 50) year -= 100;
    canonical = `${legacy[1].slice(0, 3)}, ${legacy[2]} ${legacy[3]} ${year} ${legacy[5]} GMT`;
  } else if (ascii) canonical = `${ascii[1]}, ${ascii[3].trim().padStart(2, '0')} ${ascii[2]} ${ascii[5]} ${ascii[4]} GMT`;
  const stamp = Date.parse(canonical);
  if (!Number.isFinite(stamp) || new Date(stamp).toUTCString() !== canonical) return 60;
  return Math.min(86400, Math.max(1, Math.ceil((stamp - Date.now()) / 1000)));
}
export interface AnalyticsHandle { invalidate(): void }
interface Props { scope: AnalyticsScope; id: string; userId: string; role: WorkspaceRole | null }
export const AnalyticsPanel = forwardRef<AnalyticsHandle, Props>(function AnalyticsPanel({ scope, id, userId, role }, ref) {
  const [draft, setDraft] = useState(defaultRange);
  const [active, setActive] = useState(defaultRange);
  const [data, setData] = useState<Analytics | null>(null);
  const [error, setError] = useState('');
  const [denied, setDenied] = useState(false);
  const [loading, setLoading] = useState(false);
  const [now, setNow] = useState(Date.now());
  const mounted = useRef(false);
  const epoch = useRef(0);
  const request = useRef<AbortController | null>(null);
  const reading = useRef(false);
  const privileged = role === 'OWNER' || role === 'ADMIN';
  const wait = Math.max(0, Math.ceil(((cooldowns.get(userId) ?? 0) - now) / 1000));
  const invalidate = useCallback(() => {
    mounted.current = false;
    epoch.current++;
    request.current?.abort();
    reading.current = false;
  }, []);
  useImperativeHandle(ref, () => ({ invalidate }), [invalidate]);
  useLayoutEffect(() => {
    mounted.current = true;
    const unregister = registerAnalyticsInvalidation(invalidate);
    return () => { unregister(); invalidate(); };
  }, [scope, id, userId, role, invalidate]);
  const coolingDown = wait > 0;
  useEffect(() => {
    if (!coolingDown) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [coolingDown]);
  async function load(range: Range) {
    if (!mounted.current || !userId || !role || reading.current || (cooldowns.get(userId) ?? 0) > Date.now()) return;
    const n = epoch.current;
    const current = () => mounted.current && epoch.current === n;
    const controller = new AbortController();
    request.current = controller;
    reading.current = true;
    setLoading(true);
    setError('');
    try {
      const result = await getAnalytics(scope, id, range, privileged, controller.signal);
      if (!current()) return;
      setData(result);
      setDenied(false);
    } catch (err) {
      if (!current() || axios.isCancel(err)) return;
      if (axios.isAxiosError(err)) {
        const status = err.response?.status;
        if (status === 401 || status === 403 || status === 404) {
          epoch.current++;
          request.current?.abort();
          reading.current = false;
          setData(null); setDenied(true); setLoading(false);
          return;
        }
        if (status === 429) {
          cooldowns.set(userId, Math.max(cooldowns.get(userId) ?? 0, Date.now() + retryAfter(err.response?.headers['retry-after']) * 1000));
          setNow(Date.now());
          setError('Analytics rate limit reached.');
          return;
        }
        if (status === 400 && err.response?.data?.code === 'INVALID_ANALYTICS_FILTER') {
          setError('Check the date range and try again.');
          return;
        }
      }
      setError('Analytics is temporarily unavailable.');
    } finally {
      if (current()) { reading.current = false; setLoading(false); }
    }
  }
  useEffect(() => {
    if (userId && role) void load(active);
    // The parent keys this component by identity.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scope, id, userId, role]);
  function apply(event: React.FormEvent) {
    event.preventDefault();
    if (!validRange(draft)) { setError('Choose a valid UTC date range of at most 90 days, ending no later than today.'); return; }
    if (reading.current || wait) return;
    setActive({ ...draft }); setData(null); void load(draft);
  }
  const max = data ? Math.max(0, ...data.cycle_time.daily.map(day => day.median_hours ?? 0)) : 0;
  const display = (value: number | null) => value === null ? 'Insufficient data' : `${Number(value.toFixed(2))} h`;
  if (denied) return <p role="alert" className="text-sm text-slate-300">Analytics is unavailable or your access has changed.</p>;
  return <section className="space-y-6 text-slate-200">
    <div><h2 className="text-lg font-semibold text-white">Analytics</h2><p className="text-sm text-slate-400">{scope === 'project' ? 'Project' : 'Workspace'} task activity</p></div>
    <form onSubmit={apply} className="flex flex-wrap items-end gap-3">
      <label className="text-xs text-slate-400">From (UTC)<input className={`block ${inputClass}`} type="date" value={draft.date_from} onChange={e => setDraft({ ...draft, date_from: e.target.value })} /></label>
      <label className="text-xs text-slate-400">To (UTC)<input className={`block ${inputClass}`} type="date" value={draft.date_to} onChange={e => setDraft({ ...draft, date_to: e.target.value })} /></label>
      <button className={inputClass} disabled={loading || wait > 0}>Apply</button>
    </form>
    {loading && <p role="status">Loading analytics?</p>}
    {wait > 0 && <p role="status">Requests available in {wait}s.</p>}
    {error && <div role="alert" className="space-y-2 text-sm text-amber-300"><p>{error}</p>{!wait && <button type="button" className={inputClass} disabled={loading} onClick={() => void load(active)}>Retry</button>}</div>}
    {data && <>
      {(draft.date_from !== data.date_range.date_from || draft.date_to !== data.date_range.date_to) && (
        <p role="status" className="text-sm text-amber-300">
          Showing the last applied range ({data.date_range.date_from} to {data.date_range.date_to})
        </p>
      )}
      <p className="text-xs text-slate-400">As of {new Date(data.as_of).toISOString().replace('T', ' ').replace('Z', ' UTC')}</p>
      {data.projects?.truncated && <p className="text-sm text-amber-300">Showing {data.projects.included_count} projects of this workspace. Results exclude projects beyond the {data.projects.limit}-project limit.</p>}
      <section className="space-y-3"><h3 className="font-semibold text-white">Current state</h3><p className="text-sm text-slate-400">These counts reflect the current state and are independent of the selected dates.</p>
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">{([['To do', data.open_tasks_by_status.TODO], ['In progress', data.open_tasks_by_status.IN_PROGRESS], ['Review', data.open_tasks_by_status.REVIEW], ['Overdue', data.overdue_tasks]] as const).map(([label, value]) => <div key={label} className="rounded-xl border border-slate-800 bg-slate-900/70 p-4"><p className="text-sm text-slate-400">{label}</p><p className="mt-2 text-2xl font-semibold">{value}</p></div>)}</div>
        {privileged && data.workload && <div className="rounded-xl border border-slate-800 p-4"><h4 className="font-medium">Workload by assignee</h4><p className="mt-2 text-sm text-slate-400">Unassigned open tasks: {data.workload.unassigned_count}</p>{data.workload.truncated && <p className="mt-2 text-sm text-amber-300">Showing 50 assignees. Additional assignees are excluded.</p>}{data.workload.assignees.length === 0 ? <p className="mt-2 text-sm text-slate-400">No assigned open tasks.</p> : <ul className="mt-3 space-y-2">{data.workload.assignees.map(a => <li key={a.id} className="flex justify-between gap-4 text-sm"><span>{a.name}</span><span>{a.open_tasks}</span></li>)}</ul>}</div>}
      </section>
      <section className="space-y-3"><h3 className="font-semibold text-white">Selected date range</h3><p className="text-sm text-slate-400">{data.date_range.date_from} to {data.date_range.date_to} UTC. Older tasks&apos; cycle times may be approximate.</p>
        <div className="grid gap-3 sm:grid-cols-3">{[['Median cycle time', display(data.cycle_time.median_hours)], ['P90 cycle time', display(data.cycle_time.p90_hours)], ['Completed tasks', String(data.cycle_time.sample_count)]].map(([label, value]) => <div key={label} className="rounded-xl border border-slate-800 bg-slate-900/70 p-4"><p className="text-sm text-slate-400">{label}</p><p className="mt-2 text-xl font-semibold">{value}</p></div>)}</div>
        <div className="rounded-xl border border-slate-800 p-4"><h4 className="font-medium">Daily median cycle time</h4>{data.cycle_time.sample_count === 0 ? <p className="mt-3 text-sm text-slate-400">No completed tasks in this range.</p> : <ul className="mt-3 max-h-80 space-y-2 overflow-y-auto">{data.cycle_time.daily.map(day => <li key={day.date} className="grid grid-cols-[6rem_1fr_auto] items-center gap-2 text-xs"><span>{day.date}</span><span className="h-2 rounded bg-slate-800"><span className="block h-2 rounded bg-indigo-400" style={{ width: max && day.median_hours !== null ? `${day.median_hours / max * 100}%` : '0%' }} /></span><span>{day.median_hours === null ? 'No data' : display(day.median_hours)}</span></li>)}</ul>}</div>
      </section>
    </>}
  </section>;
});
