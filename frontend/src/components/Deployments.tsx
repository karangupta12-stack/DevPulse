import { forwardRef, useImperativeHandle, useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import axios from 'axios';
import { useAuth } from '../context/AuthContext';
import { createDeployment, deleteDeployment, listDeployments } from '../api/deployments';
import type { Deployment, DeploymentInput, DeploymentStatus, Environment, Filters } from '../api/deployments';
import type { WorkspaceRole } from '../types/membership';

const initialForm = { environment: 'PRODUCTION' as Environment, status: 'SUCCESS' as DeploymentStatus, version: '', commit_sha: '', deployed_at: '', notes: '' };
const cooldowns = new Map<string, number>();
const control = 'rounded border border-slate-600 bg-slate-900 p-2 text-sm text-slate-100 disabled:opacity-50';
function retryAfter(value: unknown) {
  const text = String(value ?? '').trim();
  if (/^\d+$/.test(text)) {
    const seconds = Number(text);
    return Number.isSafeInteger(seconds * 1000) ? Math.min(900, Math.max(1, seconds)) : 60;
  }
  // Normalize the three HTTP-date forms to IMF-fixdate and round-trip to
  // reject invalid calendar dates, weekday mismatches and permissive JS parses.
  const legacy = /^(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday), (\d{2})-([A-Z][a-z]{2})-(\d{2}) (\d{2}:\d{2}:\d{2}) GMT$/.exec(text);
  const ascii = /^([A-Z][a-z]{2}) ([A-Z][a-z]{2}) ( [1-9]|[12]\d|3[01]|0[1-9]) (\d{2}:\d{2}:\d{2}) (\d{4})$/.exec(text);
  let canonical = text;
  if (legacy) {
    const currentYear = new Date().getUTCFullYear();
    let year = currentYear - currentYear % 100 + Number(legacy[4]);
    if (year > currentYear + 50) year -= 100;
    canonical = `${legacy[1].slice(0, 3)}, ${legacy[2]} ${legacy[3]} ${year} ${legacy[5]} GMT`;
  } else if (ascii) {
    canonical = `${ascii[1]}, ${ascii[3].trim().padStart(2, '0')} ${ascii[2]} ${ascii[5]} ${ascii[4]} GMT`;
  }
  const stamp = Date.parse(canonical);
  if (!Number.isFinite(stamp) || new Date(stamp).toUTCString() !== canonical) return 60;
  return Math.min(900, Math.max(1, Math.ceil((stamp - Date.now()) / 1000)));
}
export interface DeploymentHandle { invalidate(): void }
interface Props { projectId: string; role: WorkspaceRole | null }
export const Deployments = forwardRef<DeploymentHandle, Props>(function Deployments({ projectId, role }, ref) {
  const { user } = useAuth();
  const userId = user?.id ?? '';
  const [filters, setFilters] = useState<Filters>({});
  const [rows, setRows] = useState<Deployment[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState('');
  const [note, setNote] = useState('');
  const [denied, setDenied] = useState(false);
  const [now, setNow] = useState(Date.now());
  const [form, setForm] = useState(initialForm);
  const epoch = useRef(0);
  const read = useRef<AbortController | null>(null);
  const mutation = useRef<AbortController | null>(null);
  const reading = useRef(false);
  const writing = useRef(false);
  const mounted = useRef(false);
  const latestFilters = useRef<Filters>({});
  const readGeneration = useRef(0);
  const readKey = `${userId}:read`, writeKey = `${userId}:write`;
  const readWait = Math.max(0, Math.ceil(((cooldowns.get(readKey) ?? 0) - now) / 1000));
  const writeWait = Math.max(0, Math.ceil(((cooldowns.get(writeKey) ?? 0) - now) / 1000));
  const canWrite = role === 'OWNER' || role === 'ADMIN' || role === 'MEMBER';
  const canDelete = role === 'OWNER' || role === 'ADMIN';
  const invalidateRead = useCallback(() => {
    readGeneration.current++;
    read.current?.abort();
    reading.current = false;
  }, []);
  const deactivate = useCallback(() => {
    mounted.current = false;
    epoch.current++;
    invalidateRead();
    mutation.current?.abort();
  }, [invalidateRead]);
  useImperativeHandle(ref, () => ({ invalidate: deactivate }), [deactivate]);
  const current = (n: number) => mounted.current && epoch.current === n;
  useLayoutEffect(() => {
    mounted.current = true;
    return deactivate;
  }, [projectId, userId, role, deactivate]);
  const coolingDown = readWait > 0 || writeWait > 0;
  useEffect(() => {
    if (!coolingDown) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [coolingDown]);
  function limit(key: string, value: unknown) { cooldowns.set(key, Math.max(cooldowns.get(key) ?? 0, Date.now() + retryAfter(value) * 1000)); setNow(Date.now()); }
  function hidePrivateRows() {
    invalidateRead();
    setDenied(true);
    setRows([]);
    setCursor(null);
    setLoaded(false);
    setLoading(false);
  }
  async function fetchPage(active: Filters, next: string | null, n: number, recovering = false) {
    if (!current(n) || reading.current || (cooldowns.get(readKey) ?? 0) > Date.now()) return;
    const generation = readGeneration.current;
    const activeRead = () => current(n) && generation === readGeneration.current;
    reading.current = true; const request = new AbortController(); read.current = request; setLoading(true); setError('');
    try {
      const result = await listDeployments(projectId, active, next, request.signal);
      if (!activeRead()) return;
      setRows(previous => {
        const combined = next ? [...previous, ...result.results] : result.results;
        const seen = new Set<string>();
        return combined.filter(item => { if (seen.has(item.id)) return false; seen.add(item.id); return true; });
      });
      setCursor(result.next_cursor); setLoaded(true); setDenied(false);
    } catch (err) {
      if (!activeRead() || axios.isCancel(err)) return;
      if (axios.isAxiosError(err)) {
        const status = err.response?.status, code = err.response?.data?.code;
        if (status === 401 || status === 403 || status === 404) { hidePrivateRows(); return; }
        if (status === 429) { limit(readKey, err.response?.headers['retry-after']); setError('Read rate limit reached.'); return; }
        if (status === 400 && code === 'INVALID_FILTER_OR_CURSOR' && next && !recovering) {
          reading.current = false; setRows([]); setCursor(null); setNote('The list changed; refreshing from the beginning.');
          await fetchPage(active, null, n, true); return;
        }
      }
      setError('Deployments are temporarily unavailable.');
    } finally { if (activeRead()) { reading.current = false; setLoading(false); } }
  }
  useEffect(() => { if (!userId) return; const n = epoch.current; void fetchPage({}, null, n); /* lifecycle is keyed by identity */
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectId, userId, role]);
  function reset(next: Filters) {
    if (!mounted.current) return;
    invalidateRead();
    latestFilters.current = next;
    setFilters(next);
    setRows([]);
    setCursor(null);
    setLoaded(false);
    setNote('');
    setLoading(false);
    void fetchPage(next, null, epoch.current);
  }
  async function submit(event: React.FormEvent) {
    event.preventDefault();
    if (!canWrite || !userId || writing.current || (cooldowns.get(writeKey) ?? 0) > Date.now()) return;
    if (!/^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/.test(form.version) || (form.commit_sha && !/^[a-fA-F0-9]{40}$/.test(form.commit_sha)) || Array.from(form.notes).length > 500 || Array.from(form.notes).some(c => { const n = c.charCodeAt(0); return (n < 32 && n !== 9 && n !== 10) || (n >= 127 && n <= 159); })) { setError('Check the version, SHA and notes.'); return; }
    const date = form.deployed_at ? new Date(form.deployed_at) : null;
    const stamp = date?.getTime();
    if (date && (!Number.isFinite(stamp) || stamp! > Date.now() + 300000 || stamp! < Date.now() - (role === 'MEMBER' ? 1 : 365) * 86400000)) { setError('Deployment time is outside the allowed range.'); return; }
    const input: DeploymentInput = { environment: form.environment, status: form.status, version: form.version, ...(form.commit_sha ? { commit_sha: form.commit_sha } : {}), ...(date ? { deployed_at: date.toISOString() } : {}), ...(form.notes ? { notes: form.notes } : {}) };
    const n = epoch.current;
    const created = await mutate(() => createDeployment(projectId, input, mutation.current!.signal));
    if (created && current(n)) setForm(initialForm);
  }
  async function mutate(action: () => Promise<unknown>): Promise<boolean> {
    if (!mounted.current || denied || writing.current || !canWrite || (cooldowns.get(writeKey) ?? 0) > Date.now()) return false;
    const n = epoch.current; writing.current = true; mutation.current = new AbortController(); setBusy(true); setError('');
    try {
      await action();
      if (!current(n)) return false;
      reset(latestFilters.current);
      return true;
    } catch (err) {
      if (!current(n) || axios.isCancel(err)) return false;
      if (axios.isAxiosError(err)) {
        const status = err.response?.status, code = err.response?.data?.code;
        if (status === 401) { hidePrivateRows(); return false; }
        if (status === 429) { limit(writeKey, err.response?.headers['retry-after']); setError('Write rate limit reached.'); return false; }
        if (status === 403 && code === 'BACKDATING_NOT_ALLOWED') { setError('Members can backdate by at most 24 hours.'); return false; }
        if (code === 'DEPLOYMENT_LIMIT_REACHED') { setError('This project has reached the 2000-record limit.'); return false; }
        if (code === 'INVALID_DEPLOYMENT') { setError('Check the deployment details and try again.'); return false; }
        if (status === 503) { setError('Audit storage is unavailable. No change was made.'); return false; }
        if (status === 403 || status === 404) {
          hidePrivateRows();
          setNote('This action is no longer available.');
          await fetchPage(latestFilters.current, null, n);
          return false;
        }
      }
      setError('The request could not be completed.');
      return false;
    } finally {
      writing.current = false;
      if (mounted.current) setBusy(false);
    }
  }
  if (denied || !userId) return <section className="space-y-2 text-slate-300">
    <p>Deployment information is unavailable or access has changed.</p>
    {userId && <button className={control} disabled={loading || readWait > 0}
      onClick={() => void fetchPage(latestFilters.current, null, epoch.current)}>
      {readWait > 0 ? `Check access in ${readWait}s` : loading ? 'Checking access…' : 'Check access'}
    </button>}
  </section>;
  return <section className="space-y-4 text-slate-200"><p>Manually recorded, self-reported deployments.</p><p>Health scores update after the next health refresh.</p>
    {canWrite && <form onSubmit={event => void submit(event)} className="flex flex-wrap gap-2">
      <select aria-label="Environment" className={control} value={form.environment} onChange={e => setForm({ ...form, environment: e.target.value as Environment })}>{['DEVELOPMENT','STAGING','PRODUCTION'].map(v => <option key={v}>{v}</option>)}</select>
      <select aria-label="Status" className={control} value={form.status} onChange={e => setForm({ ...form, status: e.target.value as DeploymentStatus })}>{['SUCCESS','FAILED','ROLLED_BACK'].map(v => <option key={v}>{v}</option>)}</select>
      <input aria-label="Version" placeholder="Version" className={control} value={form.version} onChange={e => setForm({ ...form, version: e.target.value })} />
      <input aria-label="Commit SHA" placeholder="Commit SHA (optional)" className={control} value={form.commit_sha} onChange={e => setForm({ ...form, commit_sha: e.target.value })} />
      <input aria-label="Deployment time" type="datetime-local" className={control} value={form.deployed_at} onChange={e => setForm({ ...form, deployed_at: e.target.value })} />
      <textarea aria-label="Notes" placeholder="Notes (optional)" className={control} value={form.notes} onChange={e => setForm({ ...form, notes: e.target.value })} />
      <button className={control} disabled={busy || writeWait > 0}>Record deployment</button>{role === 'MEMBER' && <p>Members can backdate up to 24 hours.</p>}
    </form>}
    <div className="flex gap-2"><select aria-label="Filter environment" className={control} value={filters.environment ?? ''} onChange={e => reset({ ...filters, environment: (e.target.value || undefined) as Environment | undefined })}><option value="">All environments</option>{['DEVELOPMENT','STAGING','PRODUCTION'].map(v => <option key={v}>{v}</option>)}</select>
    <select aria-label="Filter status" className={control} value={filters.status ?? ''} onChange={e => reset({ ...filters, status: (e.target.value || undefined) as DeploymentStatus | undefined })}><option value="">All statuses</option>{['SUCCESS','FAILED','ROLLED_BACK'].map(v => <option key={v}>{v}</option>)}</select></div>
    {readWait > 0 && <p>Read available in {readWait}s.</p>}{writeWait > 0 && <p>Write available in {writeWait}s.</p>}{error && <p role="alert">{error}</p>}{note && <p>{note}</p>}{loading && <p>Loading deployments…</p>}{loaded && !loading && rows.length === 0 && <p>No deployments found.</p>}
    <div className="overflow-x-auto"><table className="w-full text-left text-sm"><thead><tr>{['Version','Environment','Status','SHA','Notes','Recorded by','Deployed','Created',''].map(v => <th key={v} className="p-2">{v}</th>)}</tr></thead><tbody>{rows.map(item => <tr key={item.id} className="border-t border-slate-700"><td>{item.version}</td><td>{item.environment}</td><td>{item.status}</td><td>{item.commit_sha ?? '—'}</td><td className="whitespace-pre-wrap">{item.notes}</td><td>{item.recorded_by_name || 'Former member'}</td><td>{new Date(item.deployed_at).toLocaleString()}</td><td>{new Date(item.created_at).toLocaleString()}</td><td>{canDelete && <button className={control} disabled={busy || writeWait > 0} onClick={() => { if (mounted.current && canDelete) if (window.confirm('Delete this deployment record?')) void mutate(() => deleteDeployment(projectId, item.id, mutation.current!.signal)); }}>Delete</button>}</td></tr>)}</tbody></table></div>
    {cursor && <button className={control} disabled={loading || readWait > 0} onClick={() => void fetchPage(filters, cursor, epoch.current)}>Load more</button>}
    {!loading && (!loaded || !!error) && <button className={control} disabled={readWait > 0} onClick={() => void fetchPage(filters, null, epoch.current)}>Refresh list</button>}
  </section>;
});
