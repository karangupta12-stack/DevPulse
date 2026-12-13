import { useCallback, useEffect, useRef, useState } from 'react';
import axios from 'axios';
import { getAlerts, getHealth, recomputeHealth } from '../api/health';
import type { AlertPage, Health } from '../api/health';
import type { Task } from '../types/task';
import type { WorkspaceRole } from '../types/membership';
import { formatTaskNumber } from '../utils/taskDisplay';
import { EngineeringTrends } from './EngineeringTrends';

const cooldowns = new Map<string, number>();
const names: Record<string, string> = { task_velocity: 'Task velocity', pr_health: 'PR health', ci_stability: 'CI stability', deploy_frequency: 'Deploy frequency', documentation_coverage: 'Documentation coverage' };
const keys = ['task_velocity', 'pr_health', 'ci_stability', 'deploy_frequency', 'documentation_coverage'];
const button = 'rounded-lg border border-slate-700 px-3 py-2 text-xs text-slate-200 hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-50';
const dateText = (value: string | null) => {
  if (!value) return null;
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? null : date.toLocaleString();
};

function retryDelay(value: unknown): number {
  if (typeof value === 'string') {
    const text = value.trim();
    if (/^\d+$/.test(text)) return Math.max(1, Number(text));
    const date = Date.parse(text);
    if (Number.isFinite(date)) return Math.max(1, Math.ceil((date - Date.now()) / 1000));
  }
  return 60; // Conservative fallback when the server does not expose Retry-After.
}

interface Props {
  projectId: string;
  role: WorkspaceRole | null;
  tasks: Task[];
  onOpenTask: (task: Task) => void;
  onAccessDenied: (projectId: string) => void;
  refreshKey: number;
}

export function EngineeringHealth({ projectId, role, tasks, onOpenTask, onAccessDenied, refreshKey }: Props) {
  const [health, setHealth] = useState<Health | null>(null);
  const [alerts, setAlerts] = useState<AlertPage | null>(null);
  const [healthLoading, setHealthLoading] = useState(true);
  const [alertsLoading, setAlertsLoading] = useState(true);
  const [healthError, setHealthError] = useState('');
  const [alertsError, setAlertsError] = useState('');
  const [manualBusy, setManualBusy] = useState(false);
  const [recalculateForbidden, setRecalculateForbidden] = useState(false);
  const [page, setPage] = useState(1);
  const [remaining, setRemaining] = useState(() => Math.max(0, Math.ceil(((cooldowns.get(projectId) ?? 0) - Date.now()) / 1000)));
  const healthRequest = useRef<AbortController | null>(null);
  const alertRequest = useRef<AbortController | null>(null);
  const manualRequest = useRef<AbortController | null>(null);
  const submitting = useRef(false);
  const insightsSettled = useRef(false);
  const insightsEpoch = useRef(0);
  const accessBlocked = useRef(false);
  const [accessDenied, setAccessDenied] = useState(false);
  const [insightsGeneration, setInsightsGeneration] = useState(0);

  const denyAccess = useCallback(() => {
    accessBlocked.current = true;
    insightsEpoch.current += 1;
    healthRequest.current?.abort();
    alertRequest.current?.abort();
    manualRequest.current?.abort();
    setHealth(null);
    setAlerts(null);
    setHealthLoading(false);
    setAlertsLoading(false);
    setAccessDenied(true);
    onAccessDenied(projectId);
  }, [projectId, onAccessDenied]);

  const loadHealth = useCallback(async () => {
    healthRequest.current?.abort();
    const controller = new AbortController();
    healthRequest.current = controller;
    setHealthLoading(true);
    setHealthError('');
    try {
      const data = await getHealth(projectId, controller.signal);
      if (!controller.signal.aborted) setHealth(data);
    } catch (error: unknown) {
      if (!controller.signal.aborted) {
        if (axios.isAxiosError(error) && [401, 403, 404].includes(error.response?.status ?? 0)) denyAccess();
        else setHealthError('Health data is temporarily unavailable.');
      }
    } finally {
      if (!controller.signal.aborted) {
        setHealthLoading(false);
        insightsSettled.current = true;
        insightsEpoch.current += 1;
        setInsightsGeneration((value) => value + 1);
      }
    }
  }, [projectId, denyAccess]);

  const loadAlerts = useCallback(async (nextPage: number) => {
    alertRequest.current?.abort();
    const controller = new AbortController();
    alertRequest.current = controller;
    setAlertsLoading(true);
    setAlertsError('');
    try {
      const data = await getAlerts(projectId, nextPage, controller.signal);
      if (!controller.signal.aborted) { setAlerts(data); setPage(nextPage); }
    } catch (error: unknown) {
      if (!controller.signal.aborted) {
        if (axios.isAxiosError(error) && [401, 403, 404].includes(error.response?.status ?? 0)) denyAccess();
        else setAlertsError('Engineering alerts are temporarily unavailable.');
      }
    } finally {
      if (!controller.signal.aborted) setAlertsLoading(false);
    }
  }, [projectId, denyAccess]);

  useEffect(() => {
    let active = true;
    void Promise.resolve().then(() => {
      if (active) { void loadHealth(); void loadAlerts(1); }
    });
    return () => { active = false; healthRequest.current?.abort(); alertRequest.current?.abort(); };
  }, [loadHealth, loadAlerts, refreshKey]);

  useEffect(() => () => { manualRequest.current?.abort(); }, []);

  const cooldownActive = remaining > 0;
  useEffect(() => {
    if (!cooldownActive) return;
    const timer = window.setInterval(() => {
      setRemaining(Math.max(0, Math.ceil(((cooldowns.get(projectId) ?? 0) - Date.now()) / 1000)));
    }, 1000);
    return () => window.clearInterval(timer);
  }, [projectId, cooldownActive]);

  const recalculate = async () => {
    if (submitting.current || remaining > 0 || recalculateForbidden) return;
    submitting.current = true;
    setManualBusy(true);
    setHealthError('');
    const controller = new AbortController();
    manualRequest.current = controller;
    try {
      healthRequest.current?.abort();
      const result = await recomputeHealth(projectId, controller.signal);
      if (!controller.signal.aborted && !accessBlocked.current) {
        insightsEpoch.current += 1;
        setHealth(result); setHealthLoading(false); void loadAlerts(1); insightsSettled.current = true; setInsightsGeneration((value) => value + 1);
      }
    } catch (error: unknown) {
      if (controller.signal.aborted) return;
      const status = axios.isAxiosError(error) ? error.response?.status : undefined;
      if (status === 403) setRecalculateForbidden(true);
      else if (status === 401 || status === 404) denyAccess();
      else if (status === 429) {
        const wait = axios.isAxiosError(error) ? retryDelay(error.response?.headers?.['retry-after']) : 60;
        cooldowns.set(projectId, Date.now() + wait * 1000);
        setRemaining(wait);
        setHealthError('Recalculation is temporarily limited.');
      } else if (status === 409) setHealthError('GitHub sync is running. Try again after it finishes.');
      else setHealthError('Health data is temporarily unavailable.');
    } finally {
      if (!controller.signal.aborted) {
        submitting.current = false; setManualBusy(false); setHealthLoading(false);
        if (!insightsSettled.current && !accessBlocked.current) { insightsSettled.current = true; insightsEpoch.current += 1; setInsightsGeneration((value) => value + 1); }
      }
    }
  };

  if (accessDenied) return <p role="status" className="rounded-xl border border-slate-700 p-4 text-sm text-slate-300">Project information is unavailable or access has changed.</p>;

  const available = health ? Object.values(health.signals).filter((item) => item.available).length : 0;
  const synced = dateText(health?.data_synced_at ?? null);
  const calculated = dateText(health?.computed_at ?? null);
  const syncStatus = health?.freshness.last_sync_status;
  const uncertain = alerts && (!alerts.freshness.github_data_fresh || !alerts.freshness.snapshot_fresh || Object.values(alerts.detector_availability).some((value) => value !== 'AVAILABLE'));

  return <div className="space-y-4">
    <section className="rounded-2xl border border-slate-800 bg-[#111625]/70 p-4 text-slate-200">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div><h3 className="text-sm font-semibold text-white">Project health</h3>
          {healthLoading && !health ? <p className="mt-2 text-sm text-slate-400">Loading health…</p> : health && <>
            <p className="mt-2 text-2xl font-semibold">{health.score === null ? 'N/A' : `${health.score} / 100`}</p>
            <p className="text-sm text-slate-300">{health.score === null ? 'Not enough data to calculate a score' : health.label ?? 'Not enough data for a rating'}</p>
            <p className="mt-1 text-xs text-slate-400">Based on {available} of 5 signals{health.insufficient_data ? ' · Insufficient data' : ''}</p>
          </>}
        </div>
        {(role === 'OWNER' || role === 'ADMIN') && !recalculateForbidden && <button type="button" className={button} disabled={manualBusy || remaining > 0} onClick={() => void recalculate()}>{manualBusy ? 'Recalculating…' : 'Recalculate'}</button>}
      </div>
      {remaining > 0 && <p className="mt-2 text-xs text-amber-300">Try again in {remaining} seconds.</p>}
      {recalculateForbidden && <p role="status" className="mt-2 text-sm text-amber-300">You do not have permission to recalculate health</p>}
      {healthError && <p role="status" className="mt-2 text-sm text-amber-300">{healthError}{health && ' Showing the last available health data.'}</p>}
      {health && <>
        {health.recompute_status === 'unavailable' && <p className="mt-2 text-sm text-amber-300">Showing the last available health calculation. Recalculation is temporarily unavailable.</p>}
        {health.recompute_status === 'sync_busy' && <p className="mt-2 text-sm text-amber-300">GitHub sync is running; showing the last available calculation.</p>}
        <div className="mt-4 space-y-1 text-xs text-slate-400">
          <p>{synced ? `Based on data synced at ${synced}` : 'GitHub sync data unavailable'}</p>
          <p>{health.freshness.github_data_fresh ? 'Last successful GitHub sync is fresh' : 'GitHub data is stale or unavailable'} · {health.freshness.snapshot_fresh ? 'Calculation is fresh' : 'Calculation is stale or unavailable'}</p>
          {calculated && <p>Health calculated at {calculated}</p>}
          {(syncStatus === 'PARTIAL' || syncStatus === 'FAILED') && <p className="text-amber-300">Latest GitHub sync {syncStatus.toLowerCase()}; the last successful sync may still be fresh.</p>}
        </div>
        <div className="mt-4 grid gap-2 sm:grid-cols-2 xl:grid-cols-3">{keys.map((key) => {
          const item = health.signals[key];
          const evidence = item?.evidence && typeof item.evidence === 'object' && !Array.isArray(item.evidence) ? item.evidence : null;
          return <div key={key} className="min-w-0 rounded-xl border border-slate-800 bg-slate-900/50 p-3">
            <div className="flex justify-between gap-2 text-sm"><span>{names[key]}{item && ` · ${item.weight}%`}</span><span className="shrink-0 text-slate-300">{item?.available && item.score !== null ? `${item.score} / 100` : 'N/A'}</span></div>
            <p className="mt-1 break-words text-xs text-slate-400">{item?.reason ?? 'Signal data unavailable.'}</p>
            {key === 'deploy_frequency' && item?.reason_code === 'DEPLOYMENT_TRACKING_NOT_STARTED' && <p className="mt-1 text-xs text-slate-400">Deployment tracking has not started.</p>}
            {key === 'deploy_frequency' && evidence?.source === 'MANUAL' && <p className="mt-1 text-xs text-slate-400">Manually recorded deployment data.</p>}
            {evidence && Object.entries(evidence).filter(([, value]) => typeof value === 'number').map(([label, value]) => <p key={label} className="mt-1 text-xs text-slate-500">{label.replaceAll('_', ' ')}: {value}</p>)}
          </div>;
        })}</div>
      </>}
    </section>
    <section className="rounded-2xl border border-slate-800 bg-[#111625]/70 p-4 text-slate-200">
      <h3 className="text-sm font-semibold text-white">Engineering alerts</h3>
      {alertsLoading && <p className="mt-3 text-sm text-slate-400">Loading alerts…</p>}
      {alertsError && <p role="status" className="mt-3 text-sm text-amber-300">{alertsError}</p>}
      {uncertain && <p className="mt-3 text-xs text-amber-300">Some alerts may be unconfirmed because observations or calculations are unavailable or stale.</p>}
      {!alertsLoading && !alertsError && alerts?.count === 0 && <p className="mt-3 text-sm text-slate-400">No open engineering alerts.</p>}
      {alerts?.results.map((alert, index) => {
        const task = tasks.find((item) => item.id === alert.metadata.task_id && item.project === projectId);
        const pr = alert.metadata.pr_number;
        const severityClass = alert.severity === 'HIGH' ? 'text-rose-300' : alert.severity === 'MEDIUM' ? 'text-amber-300' : 'text-slate-300';
        return <article key={`${alert.type}-${alert.first_seen}-${index}`} className="border-b border-slate-800 py-3 last:border-0">
          <span className={`text-xs font-semibold ${severityClass}`}>{alert.severity}</span>
          <p className="mt-1 break-words text-sm">{alert.message}</p>
          {task ? <button type="button" className="mt-1 text-xs text-indigo-300 underline" onClick={() => onOpenTask(task)}>{formatTaskNumber(task.number)}</button> : alert.metadata.task_id && <p className="mt-1 text-xs text-slate-500">Related task unavailable</p>}
          {typeof pr === 'number' && Number.isSafeInteger(pr) && pr > 0 && <p className="mt-1 text-xs text-slate-400">PR #{pr}</p>}
        </article>;
      })}
      {alerts && alerts.count > alerts.page_size && <div className="mt-3 flex items-center gap-3 text-xs text-slate-400">
        <button type="button" className={button} disabled={alertsLoading || page <= 1} onClick={() => void loadAlerts(page - 1)}>Previous</button>
        <span>Page {page} of {Math.ceil(alerts.count / alerts.page_size)}</span>
        <button type="button" className={button} disabled={alertsLoading || page * alerts.page_size >= alerts.count} onClick={() => void loadAlerts(page + 1)}>Next</button>
      </div>}
    </section>
    <EngineeringTrends projectId={projectId} generation={insightsGeneration} epoch={insightsEpoch} onAccessDenied={denyAccess} tasks={tasks} onOpenTask={onOpenTask} />
  </div>;
}
