import React, { useEffect, useState } from 'react';
import axios from 'axios';
import {
  AlertCircle,
  Clock3,
  Code2,
  FolderPlus,
  Loader2,
  Play,
  Plus,
  Save,
  Trash2,
} from 'lucide-react';
import * as api from '../api/apiWorkspace';
import type {
  APIAuthType,
  APICollection,
  APIExecutionResult,
  APIRequest,
  APIRequestInput,
  APIRequestMethod,
} from '../types/apiWorkspace';
import type { Project } from '../types/workspace';

interface ApiWorkspaceProps {
  project: Project;
  canEdit: boolean;
}

const methods: APIRequestMethod[] = [
  'GET',
  'POST',
  'PUT',
  'PATCH',
  'DELETE',
  'HEAD',
  'OPTIONS',
];

const emptyDraft = (): APIRequestInput => ({
  name: 'New request',
  method: 'GET',
  url: '',
  headers: {},
  body: null,
  auth_type: 'NONE',
});

const getErrorMessage = (error: unknown): string => {
  if (axios.isAxiosError(error)) {
    const data = error.response?.data as { detail?: unknown } | undefined;
    if (typeof data?.detail === 'string') return data.detail;
  }
  return error instanceof Error ? error.message : 'The API Workspace request failed.';
};

export const ApiWorkspace: React.FC<ApiWorkspaceProps> = ({
  project,
  canEdit,
}) => {
  const [collections, setCollections] = useState<APICollection[]>([]);
  const [selectedCollectionId, setSelectedCollectionId] = useState<string | null>(
    null
  );
  const [requests, setRequests] = useState<APIRequest[]>([]);
  const [selectedRequestId, setSelectedRequestId] = useState<string | null>(null);
  const [draft, setDraft] = useState<APIRequestInput>(emptyDraft);
  const [headersText, setHeadersText] = useState('{}');
  const [bodyText, setBodyText] = useState('');
  const [bearerToken, setBearerToken] = useState('');
  const [basicUsername, setBasicUsername] = useState('');
  const [basicPassword, setBasicPassword] = useState('');
  const [collectionName, setCollectionName] = useState('');
  const [newCollectionName, setNewCollectionName] = useState('');
  const [isCreatingRequest, setIsCreatingRequest] = useState(false);
  const [isLoadingCollections, setIsLoadingCollections] = useState(true);
  const [isLoadingRequests, setIsLoadingRequests] = useState(false);
  const [isSaving, setIsSaving] = useState(false);
  const [isRunning, setIsRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [lastExecution, setLastExecution] = useState<APIExecutionResult | null>(
    null
  );

  const loadRequestIntoEditor = (item: APIRequest | null) => {
    if (!item) {
      setDraft(emptyDraft());
      setHeadersText('{}');
      setBodyText('');
      setBearerToken('');
      setBasicUsername('');
      setBasicPassword('');
      setLastExecution(null);
      return;
    }
    setDraft({
      name: item.name,
      method: item.method,
      url: item.url,
      headers: item.headers,
      body: item.body,
      auth_type: item.auth_type,
    });
    setHeadersText(JSON.stringify(item.headers, null, 2));
    setBodyText(item.body === null ? '' : JSON.stringify(item.body, null, 2));
    setBearerToken('');
    setBasicUsername('');
    setBasicPassword('');
    setLastExecution(null);
  };

  useEffect(() => {
    let active = true;
    api
      .getAPICollections(project.id)
      .then((items) => {
        if (!active) return;
        setCollections(items);
        setSelectedCollectionId(items[0]?.id ?? null);
        setCollectionName(items[0]?.name ?? '');
        setIsLoadingRequests(items.length > 0);
      })
      .catch((reason: unknown) => {
        if (active) setError(getErrorMessage(reason));
      })
      .finally(() => {
        if (active) setIsLoadingCollections(false);
      });
    return () => {
      active = false;
    };
  }, [project.id]);

  useEffect(() => {
    if (!selectedCollectionId) return;
    let active = true;
    api
      .getAPIRequests(selectedCollectionId)
      .then((items) => {
        if (!active) return;
        setRequests(items);
        setSelectedRequestId(items[0]?.id ?? null);
        setIsCreatingRequest(false);
        loadRequestIntoEditor(items[0] ?? null);
      })
      .catch((reason: unknown) => {
        if (active) setError(getErrorMessage(reason));
      })
      .finally(() => {
        if (active) setIsLoadingRequests(false);
      });
    return () => {
      active = false;
    };
  }, [selectedCollectionId]);

  const selectedRequest = requests.find(
    (item) => item.id === selectedRequestId
  ) ?? null;

  const handleCreateCollection = async () => {
    setError(null);
    try {
      const created = await api.createAPICollection(
        project.id,
        newCollectionName
      );
      setCollections((current) => [...current, created]);
      setNewCollectionName('');
      setCollectionName(created.name);
      setRequests([]);
      setSelectedRequestId(null);
      setIsCreatingRequest(false);
      setIsLoadingRequests(true);
      loadRequestIntoEditor(null);
      setSelectedCollectionId(created.id);
    } catch (reason: unknown) {
      setError(getErrorMessage(reason));
    }
  };

  const handleRenameCollection = async () => {
    if (!selectedCollectionId) return;
    setError(null);
    try {
      const updated = await api.updateAPICollection(
        selectedCollectionId,
        collectionName
      );
      setCollections((current) =>
        current.map((item) => (item.id === updated.id ? updated : item))
      );
    } catch (reason: unknown) {
      setError(getErrorMessage(reason));
    }
  };

  const handleDeleteCollection = async () => {
    if (!selectedCollectionId) return;
    setError(null);
    try {
      await api.deleteAPICollection(selectedCollectionId);
      const remaining = collections.filter(
        (item) => item.id !== selectedCollectionId
      );
      setCollections(remaining);
      setRequests([]);
      setSelectedRequestId(null);
      setCollectionName(remaining[0]?.name ?? '');
      setIsLoadingRequests(remaining.length > 0);
      loadRequestIntoEditor(null);
      setSelectedCollectionId(remaining[0]?.id ?? null);
    } catch (reason: unknown) {
      setError(getErrorMessage(reason));
    }
  };

  const beginNewRequest = () => {
    setSelectedRequestId(null);
    setIsCreatingRequest(true);
    loadRequestIntoEditor(null);
    setError(null);
  };

  const saveRequest = async (): Promise<APIRequest> => {
    if (!selectedCollectionId) throw new Error('Create or select a collection first.');
    let parsedHeaders: unknown;
    let parsedBody: unknown = null;
    try {
      parsedHeaders = JSON.parse(headersText);
      if (bodyText.trim()) parsedBody = JSON.parse(bodyText);
    } catch {
      throw new Error('Headers and body must contain valid JSON.');
    }
    if (
      !parsedHeaders ||
      typeof parsedHeaders !== 'object' ||
      Array.isArray(parsedHeaders) ||
      Object.values(parsedHeaders).some((value) => typeof value !== 'string')
    ) {
      throw new Error('Headers must be a JSON object containing string values.');
    }
    const input: APIRequestInput = {
      ...draft,
      headers: parsedHeaders as Record<string, string>,
      body: parsedBody,
    };
    setIsSaving(true);
    try {
      const saved = isCreatingRequest || !selectedRequestId
        ? await api.createAPIRequest(selectedCollectionId, input)
        : await api.updateAPIRequest(selectedRequestId, input);
      setRequests((current) =>
        current.some((item) => item.id === saved.id)
          ? current.map((item) => (item.id === saved.id ? saved : item))
          : [...current, saved]
      );
      setSelectedRequestId(saved.id);
      setIsCreatingRequest(false);
      return saved;
    } finally {
      setIsSaving(false);
    }
  };

  const handleSaveRequest = async () => {
    setError(null);
    try {
      await saveRequest();
    } catch (reason: unknown) {
      setError(getErrorMessage(reason));
    }
  };

  const handleDeleteRequest = async () => {
    if (!selectedRequestId) return;
    setError(null);
    try {
      await api.deleteAPIRequest(selectedRequestId);
      const remaining = requests.filter((item) => item.id !== selectedRequestId);
      setRequests(remaining);
      setSelectedRequestId(remaining[0]?.id ?? null);
      loadRequestIntoEditor(remaining[0] ?? null);
    } catch (reason: unknown) {
      setError(getErrorMessage(reason));
    }
  };

  const handleRunRequest = async () => {
    setError(null);
    setIsRunning(true);
    try {
      const saved = await saveRequest();
      const credentials: Record<string, string> =
        draft.auth_type === 'BEARER'
          ? { token: bearerToken }
          : draft.auth_type === 'BASIC'
            ? { username: basicUsername, password: basicPassword }
            : {};
      const result = await api.runAPIRequest(saved.id, credentials);
      setRequests((current) =>
        current.map((item) =>
          item.id === saved.id
            ? {
                ...item,
                response_snapshot: result.response_snapshot,
                response_status_code: result.status_code,
                response_duration_ms: result.duration_ms,
                executed_at: result.executed_at,
              }
            : item
        )
      );
      setLastExecution(result);
    } catch (reason: unknown) {
      setError(getErrorMessage(reason));
    } finally {
      setBearerToken('');
      setBasicUsername('');
      setBasicPassword('');
      setIsRunning(false);
    }
  };

  const response = lastExecution?.response_snapshot ?? selectedRequest?.response_snapshot;
  const statusCode = lastExecution?.status_code ?? selectedRequest?.response_status_code;
  const duration = lastExecution?.duration_ms ?? selectedRequest?.response_duration_ms;
  const hasStatusCode = statusCode !== null && statusCode !== undefined;

  return (
    <section className="overflow-hidden rounded-2xl border border-slate-800 bg-[#0f1422]">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 px-4 py-3">
        <div className="flex items-center gap-2">
          <Code2 className="h-4 w-4 text-indigo-400" />
          <h3 className="text-sm font-semibold text-white">API Workspace</h3>
          <span className="text-xs text-slate-500">{project.name}</span>
        </div>
        <div className="flex items-center gap-2">
          <input
            aria-label="New collection name"
            value={newCollectionName}
            onChange={(event) => setNewCollectionName(event.target.value)}
            placeholder="Collection name"
            disabled={!canEdit}
            className="w-40 rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-white outline-none focus:border-indigo-500 disabled:opacity-50"
          />
          <button
            type="button"
            onClick={handleCreateCollection}
            disabled={!canEdit || !newCollectionName.trim()}
            className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-2.5 py-1.5 text-xs font-medium text-white disabled:cursor-not-allowed disabled:opacity-50"
          >
            <FolderPlus className="h-3.5 w-3.5" />
            Collection
          </button>
        </div>
      </div>

      {error && (
        <div role="alert" className="m-3 flex items-center gap-2 rounded-lg border border-rose-500/20 bg-rose-500/10 px-3 py-2 text-xs text-rose-300">
          <AlertCircle className="h-4 w-4 shrink-0" />
          <span>{error}</span>
          <button type="button" className="ml-auto underline" onClick={() => setError(null)}>
            Dismiss
          </button>
        </div>
      )}

      {isLoadingCollections || isLoadingRequests ? (
        <div className="flex min-h-48 items-center justify-center gap-2 text-xs text-slate-400">
          <Loader2 className="h-4 w-4 animate-spin" /> Loading API workspace...
        </div>
      ) : (
        <div className="grid min-h-[460px] grid-cols-1 lg:grid-cols-[230px_minmax(0,1fr)]">
          <aside className="border-b border-slate-800 p-3 lg:border-b-0 lg:border-r">
            <p className="mb-2 px-2 text-[10px] font-semibold uppercase tracking-wider text-slate-500">
              Collections
            </p>
            {collections.map((collection) => (
              <button
                type="button"
                key={collection.id}
                onClick={() => {
                  if (collection.id === selectedCollectionId) return;
                  setSelectedCollectionId(collection.id);
                  setCollectionName(collection.name);
                  setRequests([]);
                  setSelectedRequestId(null);
                  setIsCreatingRequest(false);
                  setIsLoadingRequests(true);
                  loadRequestIntoEditor(null);
                }}
                className={`mb-1 w-full truncate rounded-lg px-2.5 py-2 text-left text-xs ${
                  collection.id === selectedCollectionId
                    ? 'bg-indigo-600/15 text-indigo-300'
                    : 'text-slate-400 hover:bg-slate-800/70 hover:text-slate-200'
                }`}
              >
                {collection.name}
              </button>
            ))}
            {collections.length === 0 && (
              <p className="px-2 py-3 text-xs text-slate-500">No collections yet.</p>
            )}
            {selectedCollectionId && (
              <>
                <div className="my-3 border-t border-slate-800" />
                <p className="mb-2 px-2 text-[10px] font-semibold uppercase tracking-wider text-slate-500">
                  Requests
                </p>
                {requests.map((item) => (
                  <button
                    type="button"
                    key={item.id}
                    onClick={() => {
                      setSelectedRequestId(item.id);
                      setIsCreatingRequest(false);
                      loadRequestIntoEditor(item);
                    }}
                    className={`mb-1 flex w-full items-center gap-2 rounded-lg px-2 py-2 text-left text-xs ${
                      item.id === selectedRequestId
                        ? 'bg-slate-800 text-white'
                        : 'text-slate-400 hover:bg-slate-800/60'
                    }`}
                  >
                    <span className="w-12 shrink-0 font-mono text-[9px] text-emerald-400">
                      {item.method}
                    </span>
                    <span className="truncate">{item.name}</span>
                  </button>
                ))}
                {canEdit && (
                  <button
                    type="button"
                    onClick={beginNewRequest}
                    className="mt-1 inline-flex items-center gap-1.5 px-2 py-2 text-xs text-indigo-300 hover:text-indigo-200"
                  >
                    <Plus className="h-3.5 w-3.5" /> New request
                  </button>
                )}
              </>
            )}
          </aside>

          <div className="min-w-0 p-4">
            {selectedCollectionId ? (
              <>
                <div className="mb-4 flex flex-wrap items-end gap-2">
                  <label className="min-w-0 flex-1 text-[10px] text-slate-500">
                    Collection name
                    <input
                      value={collectionName}
                      onChange={(event) => setCollectionName(event.target.value)}
                      disabled={!canEdit}
                      className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-2 text-xs text-white disabled:opacity-50"
                    />
                  </label>
                  {canEdit && (
                    <>
                      <button type="button" onClick={handleRenameCollection} className="rounded-lg border border-slate-700 px-2.5 py-2 text-xs text-slate-300 hover:bg-slate-800">
                        Rename
                      </button>
                      <button type="button" onClick={handleDeleteCollection} aria-label="Delete collection" className="rounded-lg border border-rose-900/60 p-2 text-rose-300 hover:bg-rose-950/40">
                        <Trash2 className="h-4 w-4" />
                      </button>
                    </>
                  )}
                </div>
                {selectedRequest || isCreatingRequest ? (
                  <div className="space-y-3">
                    <div className="flex flex-wrap gap-2">
                      <label className="w-28 text-[10px] text-slate-500">
                        Method
                        <select
                          value={draft.method}
                          disabled={!canEdit}
                          onChange={(event) =>
                            setDraft({ ...draft, method: event.target.value as APIRequestMethod })
                          }
                          className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-900 px-2 py-2 text-xs text-white"
                        >
                          {methods.map((method) => <option key={method}>{method}</option>)}
                        </select>
                      </label>
                      <label className="min-w-0 flex-1 text-[10px] text-slate-500">
                        Request name
                        <input
                          value={draft.name}
                          disabled={!canEdit}
                          onChange={(event) => setDraft({ ...draft, name: event.target.value })}
                          className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-2 text-xs text-white"
                        />
                      </label>
                    </div>
                    <label className="block text-[10px] text-slate-500">
                      URL
                      <input
                        type="url"
                        value={draft.url}
                        disabled={!canEdit}
                        onChange={(event) => setDraft({ ...draft, url: event.target.value })}
                        placeholder="https://api.example.com/v1/resource"
                        className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-2 text-xs text-white placeholder:text-slate-600"
                      />
                    </label>

                    <div className="grid gap-3 md:grid-cols-2">
                      <label className="text-[10px] text-slate-500">
                        Authentication
                        <select
                          value={draft.auth_type}
                          disabled={!canEdit}
                          onChange={(event) =>
                            setDraft({ ...draft, auth_type: event.target.value as APIAuthType })
                          }
                          className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-2 text-xs text-white"
                        >
                          <option value="NONE">No authentication</option>
                          <option value="BEARER">Bearer token</option>
                          <option value="BASIC">Basic authentication</option>
                        </select>
                      </label>
                      {draft.auth_type === 'BEARER' && (
                        <label className="text-[10px] text-slate-500">
                          Bearer token (sent for this run only)
                          <input
                            type="password"
                            autoComplete="off"
                            value={bearerToken}
                            disabled={!canEdit}
                            onChange={(event) => setBearerToken(event.target.value)}
                            className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-2 text-xs text-white"
                          />
                        </label>
                      )}
                      {draft.auth_type === 'BASIC' && (
                        <div className="grid gap-2 sm:grid-cols-2">
                          <label className="text-[10px] text-slate-500">
                            Username (run only)
                            <input
                              autoComplete="off"
                              value={basicUsername}
                              disabled={!canEdit}
                              onChange={(event) => setBasicUsername(event.target.value)}
                              className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-2 text-xs text-white"
                            />
                          </label>
                          <label className="text-[10px] text-slate-500">
                            Password (run only)
                            <input
                              type="password"
                              autoComplete="new-password"
                              value={basicPassword}
                              disabled={!canEdit}
                              onChange={(event) => setBasicPassword(event.target.value)}
                              className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-2 text-xs text-white"
                            />
                          </label>
                        </div>
                      )}
                    </div>

                    <div className="grid gap-3 md:grid-cols-2">
                      <label className="text-[10px] text-slate-500">
                        Headers (JSON)
                        <textarea
                          rows={6}
                          spellCheck={false}
                          value={headersText}
                          disabled={!canEdit}
                          onChange={(event) => setHeadersText(event.target.value)}
                          className="mt-1 w-full resize-y rounded-lg border border-slate-700 bg-slate-950 p-2.5 font-mono text-[11px] text-slate-200"
                        />
                      </label>
                      <label className="text-[10px] text-slate-500">
                        Body (JSON, optional)
                        <textarea
                          rows={6}
                          spellCheck={false}
                          value={bodyText}
                          disabled={!canEdit}
                          onChange={(event) => setBodyText(event.target.value)}
                          placeholder={'{\n  "example": true\n}'}
                          className="mt-1 w-full resize-y rounded-lg border border-slate-700 bg-slate-950 p-2.5 font-mono text-[11px] text-slate-200"
                        />
                      </label>
                    </div>

                    <div className="flex flex-wrap items-center gap-2 border-t border-slate-800 pt-3">
                      {canEdit && (
                        <>
                          <button
                            type="button"
                            onClick={handleSaveRequest}
                            disabled={isSaving || isRunning}
                            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 px-3 py-2 text-xs text-slate-200 hover:bg-slate-800 disabled:opacity-50"
                          >
                            {isSaving ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Save className="h-3.5 w-3.5" />}
                            Save
                          </button>
                          <button
                            type="button"
                            onClick={handleRunRequest}
                            disabled={isRunning || isSaving}
                            className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-2 text-xs font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
                          >
                            {isRunning ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
                            {isRunning ? 'Sending...' : 'Send'}
                          </button>
                        </>
                      )}
                      {canEdit && selectedRequestId && (
                        <button type="button" onClick={handleDeleteRequest} aria-label="Delete request" className="ml-auto rounded-lg p-2 text-rose-300 hover:bg-rose-950/40">
                          <Trash2 className="h-4 w-4" />
                        </button>
                      )}
                      {!canEdit && <span className="text-xs text-slate-500">Read-only access</span>}
                    </div>

                    {(response || hasStatusCode) && (
                      <section aria-label="Response" className="overflow-hidden rounded-xl border border-slate-800">
                        <div className="flex flex-wrap items-center gap-3 bg-slate-900/80 px-3 py-2.5">
                          <span className="text-xs font-semibold text-slate-200">Response</span>
                          {hasStatusCode && (
                            <span className={`rounded-md px-2 py-0.5 font-mono text-[11px] ${statusCode < 400 ? 'bg-emerald-500/10 text-emerald-300' : 'bg-rose-500/10 text-rose-300'}`}>
                              {statusCode}
                            </span>
                          )}
                          {duration !== null && duration !== undefined && (
                            <span className="inline-flex items-center gap-1 text-[10px] text-slate-500">
                              <Clock3 className="h-3 w-3" /> {duration} ms
                            </span>
                          )}
                          {response?.truncated && (
                            <span className="text-[10px] text-amber-300">Response truncated at 1 MB</span>
                          )}
                        </div>
                        {response && (
                          <div className="grid gap-3 p-3 xl:grid-cols-[minmax(0,1fr)_minmax(0,2fr)]">
                            <pre className="max-h-64 overflow-auto whitespace-pre-wrap break-all rounded-lg bg-slate-950 p-2.5 font-mono text-[10px] text-slate-400">
                              {JSON.stringify(response.headers, null, 2)}
                            </pre>
                            <pre className="max-h-96 overflow-auto whitespace-pre-wrap break-all rounded-lg bg-slate-950 p-3 font-mono text-[11px] text-slate-200">
                              {response.body || '(empty response body)'}
                            </pre>
                          </div>
                        )}
                      </section>
                    )}
                  </div>
                ) : (
                  <div className="flex min-h-56 flex-col items-center justify-center text-center">
                    <Code2 className="mb-3 h-7 w-7 text-slate-600" />
                    <p className="text-sm text-slate-300">Select a request or create one</p>
                    {canEdit && requests.length === 0 && (
                      <button type="button" onClick={beginNewRequest} className="mt-3 inline-flex items-center gap-1.5 text-xs text-indigo-300">
                        <Plus className="h-3.5 w-3.5" /> Create request
                      </button>
                    )}
                  </div>
                )}
              </>
            ) : (
              <div className="flex min-h-64 flex-col items-center justify-center text-center text-slate-500">
                <Code2 className="mb-3 h-7 w-7" />
                <p className="text-sm text-slate-300">Create a collection to get started</p>
              </div>
            )}
          </div>
        </div>
      )}
    </section>
  );
};
