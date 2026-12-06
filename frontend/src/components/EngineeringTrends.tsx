import { useEffect, useState } from 'react';
import { getRecommendations, getTrends } from '../api/intelligence';
import type { Limitation, Recommendation, Trends, Recommendations } from '../api/intelligence';
import type { Task } from '../types/task';
import { formatTaskNumber } from '../utils/taskDisplay';

const messages: Record<string, string> = {
  SNAPSHOT_MISSING_OR_STALE: 'Recommendations are unavailable because the health calculation is missing or outdated.',
  RECOMMENDATIONS_UNAVAILABLE: 'Recommendations are unavailable because the health calculation is missing or outdated.',
  GITHUB_DATA_STALE: 'GitHub-based recommendations are unavailable because the synced data is outdated.',
  LATEST_SYNC_FAILED: 'The latest GitHub sync failed, so some recommendations cannot be confirmed.',
  SYNC_IN_PROGRESS: 'GitHub sync is in progress. Some recommendations cannot be confirmed yet.',
  SNAPSHOT_BEFORE_LATEST_SYNC: 'The health calculation predates the latest GitHub sync. Some recommendations may be unavailable.',
  EVIDENCE_CHANGED_DURING_READ: 'GitHub observations changed while this data was being loaded. Some recommendations have been withheld.',
  DETECTOR_UNAVAILABLE: 'There is not enough reliable data to evaluate this engineering condition.',
};
const categories: Record<string, string> = { CI_FAILURE_RATE: 'CI failures', PR_REVIEW_DELAY: 'PR reviews', INACTIVITY: 'GitHub activity', TASK_DEADLINE: 'Task deadlines' };
const explanation = (item: Limitation) => `${messages[item.reason ?? ''] ?? messages[item.code] ?? 'Some recommendations could not be evaluated with the available data.'}${item.kind && categories[item.kind] ? ` (${categories[item.kind]})` : ''}`;
const unavailable = (item: Limitation) => [item.code, item.reason].some((value) => value === 'SNAPSHOT_MISSING_OR_STALE' || value === 'RECOMMENDATIONS_UNAVAILABLE');
const utcDate = (value: string) => {
  const input = /^\d{4}-\d{2}-\d{2}$/.test(value) ? `${value}T00:00:00Z` : value;
  const date = new Date(input);
  return Number.isNaN(date.getTime()) ? 'Date unavailable' : new Intl.DateTimeFormat(undefined, { timeZone: 'UTC', month: 'short', day: 'numeric', year: 'numeric' }).format(date);
};
const timestamp = (value: string | null) => {
  if (!value) return null;
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? null : date.toLocaleString();
};
const card = 'rounded-2xl border border-slate-800 bg-[#111625]/70 p-4 text-slate-200';
const scale = (values: (number | null | undefined)[]) => Math.max(1, ...values.filter((value): value is number => typeof value === 'number' && Number.isFinite(value)));

function Metric({ label, value, max }: { label: string; value: number | null; max: number }) {
  const valid = typeof value === 'number' && Number.isFinite(value);
  return <div aria-label={`${label}: ${valid ? value : 'No data'}`} className="min-w-0">
    <div className="flex justify-between gap-1 text-xs text-slate-400"><span>{label}</span><span>{valid ? value : 'No data'}</span></div>
    {valid && <div className="mt-1 h-1.5 rounded bg-slate-800" aria-hidden="true"><div className="h-full rounded bg-indigo-400" style={{ width: `${Math.min(100, Math.max(0, value / max * 100))}%` }} /></div>}
  </div>;
}

function RecommendationCard({ item, projectId, tasks, onOpenTask }: { item: Recommendation; projectId: string; tasks: Task[]; onOpenTask: (task: Task) => void }) {
  const color = item.priority === 'HIGH' ? 'text-rose-300' : item.priority === 'MEDIUM' ? 'text-amber-300' : 'text-slate-300';
  const source = timestamp(item.source_computed_at);
  const synced = timestamp(item.data_synced_at);
  return <article className="border-t border-slate-800 py-3 first:border-0">
    <span className={`text-xs font-semibold ${color}`}>{item.priority}</span>
    <h4 className="mt-1 break-words text-sm font-medium text-white">{item.title}</h4>
    <p className="mt-1 break-words text-sm text-slate-300">{item.explanation}</p>
    <div className="mt-1 text-xs text-slate-400">{Object.entries(item.evidence ?? {}).map(([key, value]) => value !== null && <p key={key} className="break-words">{key.replaceAll('_', ' ')}: {String(value)}</p>)}</div>
    <div className="mt-1 flex flex-wrap gap-3 text-xs">{(item.related ?? []).map((ref, index) => {
      const task = tasks.find((candidate) => candidate.project === projectId && candidate.id === ref.task_id && candidate.number === ref.task_number);
      if (task) return <button key={task.id} type="button" onClick={() => onOpenTask(task)} className="text-indigo-300 underline">{formatTaskNumber(task.number)}</button>;
      if (ref.task_id) return <span key={`task-${index}`} className="text-slate-500">Related task unavailable</span>;
      if (typeof ref.pr_number === 'number' && Number.isSafeInteger(ref.pr_number) && ref.pr_number > 0) return <span key={`pr-${index}`} className="text-slate-400">PR #{ref.pr_number}</span>;
      return null;
    })}</div>
    {source && <p className="mt-1 text-xs text-slate-500">Health calculated at {source}</p>}
    {synced && <p className="mt-1 text-xs text-slate-500">GitHub data synced at {synced} · {item.github_data_fresh ? 'fresh' : 'stale or unavailable'}</p>}
  </article>;
}

interface Props { projectId: string; generation: number; tasks: Task[]; onOpenTask: (task: Task) => void }
export function EngineeringTrends({ projectId, generation, tasks, onOpenTask }: Props) {
  const [trends, setTrends] = useState<Trends | null>(null);
  const [recs, setRecs] = useState<Recommendations | null>(null);
  const [loading, setLoading] = useState({ trends: true, recs: true });
  const [errors, setErrors] = useState({ trends: false, recs: false });
  useEffect(() => {
    if (!generation) return;
    const controller = new AbortController();
    void Promise.resolve().then(() => {
      if (controller.signal.aborted) return;
      setLoading({ trends: true, recs: true });
      setErrors({ trends: false, recs: false });
      void getTrends(projectId, controller.signal).then((data) => {
        if (!controller.signal.aborted) {
          if (Array.isArray(data?.buckets) && data.buckets.every((bucket) => bucket && typeof bucket.start === 'string' && bucket.ci && typeof bucket.ci === 'object')) setTrends(data);
          else setErrors((state) => ({ ...state, trends: true }));
        }
      }).catch(() => { if (!controller.signal.aborted) setErrors((state) => ({ ...state, trends: true })); })
        .finally(() => { if (!controller.signal.aborted) setLoading((state) => ({ ...state, trends: false })); });
      void getRecommendations(projectId, controller.signal).then((data) => {
        if (!controller.signal.aborted) {
          if (Array.isArray(data?.recommendations) && data.recommendations.every((item) => item && typeof item.rule_id === 'string' && typeof item.title === 'string' && typeof item.explanation === 'string' && (!item.related || Array.isArray(item.related))) && Array.isArray(data?.limitations) && data.limitations.every((item) => item && typeof item.code === 'string')) setRecs(data);
          else setErrors((state) => ({ ...state, recs: true }));
        }
      }).catch(() => { if (!controller.signal.aborted) setErrors((state) => ({ ...state, recs: true })); })
        .finally(() => { if (!controller.signal.aborted) setLoading((state) => ({ ...state, recs: false })); });
    });
    return () => controller.abort();
  }, [projectId, generation]);

  const buckets = trends?.buckets ?? [];
  const maxTask = scale(buckets.map((b) => b.task_completions));
  const maxPr = scale(buckets.flatMap((b) => [b.prs_opened, b.prs_merged]));
  const maxCi = scale(buckets.map((b) => b.ci?.eligible));
  const syncDate = timestamp(trends?.data_synced_at ?? null);
  const limits = recs?.limitations ?? [];
  const uniqueLimits = limits.filter((item, index) => limits.findIndex((other) => other.code === item.code && other.reason === item.reason && other.kind === item.kind) === index);
  const isUnavailable = limits.some(unavailable) || recs?.availability === 'RECOMMENDATIONS_UNAVAILABLE';
  return <div className="space-y-4">
    <section className={card}>
      <h3 className="text-sm font-semibold text-white">Engineering trends</h3>
      {loading.trends && <p className="mt-3 text-sm text-slate-400">Loading trends...</p>}
      {errors.trends && <p role="status" className="mt-3 text-sm text-amber-300">Trends are temporarily unavailable.{trends ? ' Showing the last available data.' : ''}</p>}
      {trends && <>
        <p className="mt-3 text-xs text-slate-400">{syncDate ? `Last successful GitHub sync: ${syncDate}` : 'GitHub sync data unavailable'} · {trends.github_data_fresh ? 'Fresh' : 'Stale or unavailable'}</p>
        {(trends.last_sync_status === 'PARTIAL' || trends.last_sync_status === 'FAILED') && <p className="mt-1 text-xs text-amber-300">Latest sync {trends.last_sync_status.toLowerCase()}; the last successful sync may still be fresh.</p>}
        {trends.limitations?.map((note, index) => <p key={index} className="mt-1 text-xs text-slate-400">{typeof note === 'string' ? note : explanation(note)}</p>)}
        {trends.excluded_records && <p className="mt-1 text-xs text-slate-500">Records excluded for missing required timestamps: PR creation {trends.excluded_records.prs_opened_missing_timestamp ?? 'No data'}, CI completion {trends.excluded_records.ci_missing_timestamp ?? 'No data'}.</p>}
        <div className="mt-4 grid gap-3 sm:grid-cols-2 xl:grid-cols-4">{buckets.map((bucket) => <article key={bucket.start} className="space-y-2 rounded-xl border border-slate-800 bg-slate-900/50 p-3">
          <h4 className="text-xs font-medium text-slate-200">Week of {utcDate(bucket.start)} UTC {bucket.partial && <span className="text-amber-300">· Partial week</span>}</h4>
          <Metric label="Task completions" value={bucket.task_completions} max={maxTask} />
          <Metric label="PRs opened" value={bucket.prs_opened} max={maxPr} />
          <Metric label="PRs merged" value={bucket.prs_merged} max={maxPr} />
          <Metric label="Eligible CI runs" value={bucket.ci?.eligible ?? null} max={maxCi} />
          <Metric label="CI success rate (%)" value={bucket.ci?.success_rate ?? null} max={100} />
        </article>)}</div>
      </>}
    </section>
    <section className={card}>
      <h3 className="text-sm font-semibold text-white">Recommended next steps</h3>
      {loading.recs && <p className="mt-3 text-sm text-slate-400">Loading recommendations...</p>}
      {errors.recs && <p role="status" className="mt-3 text-sm text-amber-300">Recommendations are temporarily unavailable.{recs ? ' Showing the last available data.' : ''}</p>}
      {recs && <>
        {isUnavailable && <p className="mt-3 text-sm text-slate-300">Recommendations unavailable.</p>}
        {uniqueLimits.map((item, index) => <p key={`${item.code}-${item.reason}-${item.kind}-${index}`} className="mt-2 text-xs text-amber-300">{explanation(item)}</p>)}
        {!loading.recs && !errors.recs && !isUnavailable && recs.recommendations.length === 0 && <p className="mt-3 text-sm text-slate-400">{limits.length ? 'Recommendations could not be fully evaluated using the available evidence.' : 'No recommendations from the currently evaluated evidence.'}</p>}
        <div className="mt-2">{recs.recommendations.map((item) => <RecommendationCard key={item.rule_id} item={item} projectId={projectId} tasks={tasks} onOpenTask={onOpenTask} />)}</div>
      </>}
    </section>
  </div>;
}
