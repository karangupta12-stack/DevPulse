import { useCallback, useEffect, useRef, useState } from 'react';
import axios from 'axios';
import { apiClient } from '../api/axios';
import type { WorkspaceRole } from '../types/membership';

type Task = { id: string; number: number; status: string };
type Finding = { id: string; rule_id: string; category: string; severity: string; confidence: string; cwe: string; owasp: string; line_number: number; snippet: string; explanation: string; fix: string; task: Task | null };
type Comparison = { status: string; candidates?: { previous: string; current: string }[]; new?: string[]; no_longer_detected?: string[]; ambiguous?: unknown[] };
type Scan = { id: string; language: string; created_at: string; finding_count: number; truncated: boolean; findings?: Finding[]; previous_scan_id?: string | null; comparison?: Comparison | null };
type Page = { count: number; page: number; page_size: number; results: Scan[] };
type Preview = { provider: string; model: string; instructions: string; data: unknown; preview_token: string };
type Answer = { suggestion: Record<string, string> };
const languages = { python: '.py', javascript: '.js', jsx: '.jsx', typescript: '.ts', tsx: '.tsx', java: '.java' } as const;
type Language = keyof typeof languages;
const button = 'rounded-lg border border-slate-700 px-3 py-2 text-xs text-slate-200 hover:bg-slate-800 disabled:opacity-50';
const field = 'w-full rounded-lg border border-slate-700 bg-slate-950 p-2 text-sm text-slate-100';

function message(error: unknown): string {
  if (axios.isAxiosError(error)) {
    const status = error.response?.status;
    if (status === 401 || status === 403 || status === 404) return 'Access denied or resource unavailable.';
    if (status === 429) return 'Rate limit or scanner capacity reached. Try again later.';
    if (status === 409) return 'Conflict or project capacity reached. Refresh and try again.';
    if (status === 413) return 'Source exceeds the allowed size.';
    if (status === 400 || status === 415 || status === 422) return 'Invalid or unsupported source, or analysis limit reached.';
    if (status === 503) return 'The service is currently unavailable.';
    if (status === 502 || status === 504) return 'The AI provider returned an error or timed out.';
  }
  return 'The request failed. Please try again.';
}

export function SecurityAnalyzer({ projectId, role, onOpenTask }: { projectId: string; role: WorkspaceRole; onOpenTask: (id: string) => void }) {
  const base = `/api/projects/${projectId}/security-scans/`;
  const canWrite = role === 'OWNER' || role === 'ADMIN' || role === 'MEMBER';
  const canDelete = role === 'OWNER' || role === 'ADMIN';
  const [page, setPage] = useState(1);
  const [history, setHistory] = useState<Page | null>(null);
  const [scan, setScan] = useState<Scan | null>(null);
  const [language, setLanguage] = useState<Language>('python');
  const [code, setCode] = useState('');
  const [file, setFile] = useState<File | null>(null);
  const [filter, setFilter] = useState('ALL');
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [denied, setDenied] = useState(false);
  const [preview, setPreview] = useState<{ finding: string; value: Preview } | null>(null);
  const [answer, setAnswer] = useState<{ finding: string; value: Answer } | null>(null);
  const [consent, setConsent] = useState(false);
  const alive = useRef(true);
  const controllers = useRef(new Set<AbortController>());
  const locked = useRef(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const historyVersion = useRef(0);

  useEffect(() => {
    alive.current = true;
    const active = controllers.current;
    const version = historyVersion;
    return () => { alive.current = false; version.current++; active.forEach((controller) => controller.abort()); active.clear(); };
  }, []);
  const request = useCallback(async <T,>(method: 'get' | 'post' | 'delete', url: string, data?: unknown, blob = false): Promise<T> => {
    const controller = new AbortController();
    controllers.current.add(controller);
    try {
      const response = await apiClient.request<T>({ method, url, data, signal: controller.signal, ...(data instanceof FormData ? { headers: { 'Content-Type': undefined } } : {}), ...(blob ? { responseType: 'blob' } : {}) });
      return response.data;
    } finally { controllers.current.delete(controller); }
  }, []);
  const fail = useCallback((err: unknown) => {
    if (!alive.current || axios.isCancel(err)) return;
    if (axios.isAxiosError(err) && [401, 403, 404].includes(err.response?.status ?? 0)) {
      setHistory(null); setScan(null); setPreview(null); setAnswer(null); setCode(''); setFile(null); setDenied(true);
      controllers.current.forEach((controller) => controller.abort());
    }
    setError(message(err));
  }, []);
  const load = useCallback(async () => {
    const version = ++historyVersion.current;
    setLoading(true);
    try { const result = await request<Page>('get', base + `?page=${page}&page_size=10`); if (alive.current && version === historyVersion.current) setHistory(result); }
    catch (err) { if (version === historyVersion.current) fail(err); }
    finally { if (alive.current && version === historyVersion.current) setLoading(false); }
  }, [base, page, request, fail]);
  useEffect(() => { void Promise.resolve().then(load); }, [load]);

  async function action(fn: () => Promise<void>) {
    if (locked.current || denied) return;
    locked.current = true; setBusy(true); setError('');
    try { await fn(); } catch (err) { fail(err); }
    finally { locked.current = false; if (alive.current) setBusy(false); }
  }
  async function detail(id: string) {
    const result = await request<Scan>('get', base + id + '/');
    if (alive.current) { setScan(result); setPreview(null); setAnswer(null); setConsent(false); }
  }
  async function submit(rescan: boolean) {
    if (!canWrite) return;
    if (file && !file.name.endsWith(languages[language])) { setError('The file extension must match the selected language.'); return; }
    const size = file ? file.size : new TextEncoder().encode(code).length;
    if (!size || size > 200 * 1024) { setError('Choose source between 1 byte and 200 KiB.'); return; }
    await action(async () => {
      let body: FormData | { language: Language; code: string };
      if (file) { body = new FormData(); body.append('file', file); } else body = { language, code };
      const url = rescan && scan ? base + scan.id + '/rescan/' : base;
      const result = await request<Scan>('post', url, body);
      if (alive.current) { setScan(result); setCode(''); setFile(null); if (fileInput.current) fileInput.current.value = ''; setPreview(null); setAnswer(null); setConsent(false); }
      await load();
    });
  }
  async function download(kind: 'markdown' | 'pdf') {
    if (!scan) return;
    await action(async () => {
      const data = await request<Blob>('get', base + scan.id + '/export/' + kind + '/', undefined, true);
      if (!alive.current) return;
      const url = URL.createObjectURL(data);
      const anchor = document.createElement('a'); anchor.href = url; anchor.download = `security-report-${scan.id}.${kind === 'pdf' ? 'pdf' : 'md'}`; anchor.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    });
  }
  const findingPath = (finding: Finding) => base + scan?.id + '/findings/' + finding.id + '/';
  if (denied) return <div data-security-analyzer role="alert" className="rounded-xl border border-rose-700 p-5 text-rose-300">Access denied or project unavailable.</div>;
  return <section data-security-analyzer className="space-y-5 text-slate-200">
    <header><h2 className="text-lg font-semibold text-white">Security Analyzer</h2><p className="text-xs text-slate-400">Potential issues require review. An empty report does not establish that code is safe.</p></header>
    {error && <div role="alert" className="rounded-xl border border-rose-700 bg-rose-950/30 p-3 text-sm text-rose-200">{error}</div>}
    {canWrite && <div className="space-y-3 rounded-xl border border-slate-800 bg-[#111625] p-4">
      <h3 className="font-semibold">Analyze source</h3>
      <div className="grid gap-3 sm:grid-cols-2"><label className="text-xs">Language<select className={field} value={language} onChange={e => { setLanguage(e.target.value as Language); setFile(null); if (fileInput.current) fileInput.current.value = ''; }} disabled={busy}>{Object.keys(languages).map(l => <option key={l} value={l}>{l}</option>)}</select></label>
      <label className="text-xs">Single file<input ref={fileInput} className={field} type="file" accept={languages[language]} disabled={busy} onChange={e => { setFile(e.target.files?.[0] ?? null); setCode(''); }} /></label></div>
      <label className="block text-xs">Or paste source<textarea className={field + ' mt-1 min-h-36 font-mono'} value={code} disabled={busy || !!file} onChange={e => setCode(e.target.value)} /></label>
      <p className="text-xs text-slate-400">Maximum 200 KiB. Source is sent only to the scanner and is not saved in this browser.</p>
      <div className="flex flex-wrap gap-2"><button className={button} disabled={busy} onClick={() => void submit(false)}>{busy ? 'Working…' : 'Start scan'}</button>{scan && <button className={button} disabled={busy} onClick={() => void submit(true)}>Rescan selected report</button>}{file && <button className={button} onClick={() => { setFile(null); if (fileInput.current) fileInput.current.value = ''; }}>Clear file</button>}</div>
    </div>}
    <div className="grid gap-4 lg:grid-cols-[16rem_1fr]">
      <aside className="space-y-3 rounded-xl border border-slate-800 bg-[#111625] p-4"><h3 className="font-semibold">Scan history</h3>
        {loading ? <p>Loading scans…</p> : !history?.results.length ? <p className="text-sm text-slate-400">No scans on this page.</p> : history.results.map(item => <button key={item.id} onClick={() => void action(() => detail(item.id))} className="block w-full rounded-lg border border-slate-800 p-3 text-left text-xs hover:bg-slate-800"><strong>{item.language}</strong><span className="block text-slate-400">{new Date(item.created_at).toLocaleString()}</span><span>{item.finding_count} findings{item.truncated ? ' · truncated' : ''}</span></button>)}
        <div className="flex gap-2"><button className={button} disabled={page <= 1 || loading} onClick={() => setPage(p => p - 1)}>Previous</button><span className="text-xs">Page {page}</span><button className={button} disabled={!history || page * history.page_size >= history.count || loading} onClick={() => setPage(p => p + 1)}>Next</button></div>
      </aside>
      <div className="space-y-4">{!scan ? <div className="rounded-xl border border-dashed border-slate-700 p-8 text-sm text-slate-400">Select a scan to view its findings.</div> : <>
        <div className="space-y-3 rounded-xl border border-slate-800 bg-[#111625] p-4"><div className="flex flex-wrap items-center justify-between gap-2"><div><h3 className="font-semibold">{scan.language} report</h3><p className="text-xs text-slate-400">{new Date(scan.created_at).toLocaleString()} · {scan.finding_count} findings</p></div><div className="flex gap-2"><button className={button} disabled={busy} onClick={() => void download('markdown')}>Markdown</button><button className={button} disabled={busy} onClick={() => void download('pdf')}>PDF</button>{canDelete && <button className={button} disabled={busy} onClick={() => { if (window.confirm('Delete this scan? Linked tasks will be preserved.')) void action(async () => { await request('delete', base + scan.id + '/'); if (alive.current) setScan(null); await load(); }); }}>Delete</button>}</div></div>
          {scan.truncated && <p role="status" className="text-amber-300">Report truncated. Counts cover retained findings only.</p>}
          <div className="flex flex-wrap gap-3 text-xs">{['CRITICAL','HIGH','MEDIUM','LOW'].map(s => <span key={s}>{s} <strong>{scan.findings?.filter(f => f.severity === s).length ?? 0}</strong></span>)}</div>
          <label className="text-xs">Severity filter <select className="rounded bg-slate-900 p-1" value={filter} onChange={e => setFilter(e.target.value)}>{['ALL','CRITICAL','HIGH','MEDIUM','LOW'].map(s => <option key={s}>{s}</option>)}</select></label>
        </div>
        {scan.comparison && <div className="space-y-1 rounded-xl border border-amber-800 p-4 text-sm"><strong>Rescan comparison · {scan.comparison.status}</strong><p>Matches are unconfirmed candidates. No longer detected does not mean fixed.</p><p>New {scan.comparison.new?.length ?? 0} · Candidates {scan.comparison.candidates?.length ?? 0} · No longer detected {scan.comparison.no_longer_detected?.length ?? 0} · Ambiguous {scan.comparison.ambiguous?.length ?? 0}</p>{!!scan.comparison.no_longer_detected?.length && <p className="break-all text-xs">Previous finding IDs no longer detected: {scan.comparison.no_longer_detected.join(', ')}</p>}</div>}
        {!scan.findings?.length && <p className="text-sm text-slate-400">No findings were reported. This does not establish that the code is safe.</p>}
        {scan.findings?.filter(f => filter === 'ALL' || f.severity === filter).map(f => <article key={f.id} className="space-y-3 rounded-xl border border-slate-800 bg-[#111625] p-4">
          <div className="flex flex-wrap items-center gap-2"><strong className="text-white">{f.category}</strong><span className="rounded bg-rose-950 px-2 py-1 text-xs text-rose-300">{f.severity}</span><span className="text-xs text-slate-400">{f.confidence} confidence · {f.rule_id} · line {f.line_number}</span></div>
          <p className="text-xs text-slate-400">{f.cwe} · OWASP {f.owasp}</p><pre className="overflow-auto whitespace-pre-wrap rounded bg-slate-950 p-3 text-xs">{f.snippet}</pre>
          <p className="text-sm">{f.explanation}</p><p className="text-sm"><strong>Suggested remediation</strong> {f.fix}</p>
          <div className="flex flex-wrap gap-2">{f.task ? <button className={button} onClick={() => onOpenTask(f.task!.id)}>Task #{f.task.number} · {f.task.status}</button> : canWrite && <button className={button} disabled={busy} onClick={() => void action(async () => { try { await request('post', findingPath(f) + 'task/', {}); } catch (err) { if (axios.isAxiosError(err) && err.response?.status === 409) { await detail(scan.id); throw err; } throw err; } await detail(scan.id); })}>Create remediation task</button>}
          {canWrite && scan.comparison?.candidates?.filter(c => c.current === f.id).map(c => <button key={c.previous} className={button} disabled={busy} onClick={() => { if (window.confirm('Confirm this candidate refers to the previous finding and link its task?')) void action(async () => { await request('post', findingPath(f) + 'confirm/' + c.previous + '/', {}); await detail(scan.id); }); }}>Confirm previous remediation</button>)}
          {canWrite && <button className={button} disabled={busy} onClick={() => void action(async () => { const value = await request<Preview>('post', findingPath(f) + 'ai/preview/', {}); if (alive.current) { setPreview({ finding: f.id, value }); setAnswer(null); setConsent(false); } })}>AI assistance</button>}</div>
          {preview?.finding === f.id && <div className="space-y-3 rounded-lg border border-indigo-700 p-3"><h4>Review provider request · {preview.value.provider} / {preview.value.model}</h4><pre className="max-h-60 overflow-auto whitespace-pre-wrap text-xs">{preview.value.instructions}{'\n'}{JSON.stringify(preview.value.data, null, 2)}</pre><label className="flex gap-2 text-sm"><input type="checkbox" checked={consent} onChange={e => setConsent(e.target.checked)} /> I approve sending this preview to {preview.value.provider}.</label><button className={button} disabled={!consent || busy} onClick={() => void action(async () => { try { const value = await request<Answer>('post', findingPath(f) + 'ai/', { provider: preview.value.provider, preview_token: preview.value.preview_token, consent: true, context: {} }); if (alive.current) setAnswer({ finding: f.id, value }); } catch (err) { if (axios.isAxiosError(err) && err.response?.status === 400) { if (alive.current) setError('Consent expired or the configuration changed. Review a new preview.'); return; } throw err; } finally { if (alive.current) { setPreview(null); setConsent(false); } } })}>Generate advisory</button></div>}
          {answer?.finding === f.id && <div className="space-y-2 rounded-lg border border-amber-700 p-3"><strong>AI advisory · review before use</strong>{Object.entries(answer.value.suggestion).map(([name, text]) => <div key={name}><h4 className="text-xs font-semibold uppercase">{name}</h4><pre className="whitespace-pre-wrap break-words text-sm">{text}</pre></div>)}</div>}
        </article>)}
      </>}</div>
    </div>
  </section>;
}
