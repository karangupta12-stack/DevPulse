import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import {
  ArrowRight,
  BookOpen,
  CheckSquare,
  Code2,
  Files,
  Loader2,
  Search,
  TriangleAlert,
} from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { searchProjectOS } from '../api/search';
import { getTask } from '../api/tasks';
import type { SearchResult, SearchResultType } from '../api/search';
import * as projectApi from '../api/projects';
import { useWorkspace } from '../context/WorkspaceContext';
import { formatTaskNumber } from '../utils/taskDisplay';

const UUID =
  '[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}';

const URL_PATTERNS: Record<SearchResultType, RegExp> = {
  task: new RegExp(`^/workspaces/(${UUID})/projects/(${UUID})/tasks/(${UUID})/$`),
  document: new RegExp(`^/workspaces/(${UUID})/projects/(${UUID})/documents/(${UUID})/$`),
  api_request: new RegExp(`^/workspaces/(${UUID})/projects/(${UUID})/api/collections/(${UUID})/requests/(${UUID})/$`),
  file: new RegExp(`^/workspaces/(${UUID})/projects/(${UUID})/files/(${UUID})/$`),
};

const TAB_BY_TYPE: Record<SearchResultType, 'tasks' | 'docs' | 'api' | 'files'> = {
  task: 'tasks',
  document: 'docs',
  api_request: 'api',
  file: 'files',
};

const GROUPS: Array<{
  type: SearchResultType;
  label: string;
  icon: React.ElementType;
}> = [
  { type: 'task', label: 'Tasks', icon: CheckSquare },
  { type: 'document', label: 'Documentation', icon: BookOpen },
  { type: 'api_request', label: 'API Requests', icon: Code2 },
  { type: 'file', label: 'Files', icon: Files },
];

const friendlyError = (error: unknown): string => {
  if (axios.isAxiosError(error)) {
    if (error.code === 'ERR_CANCELED') return '';
    if (error.response?.status === 401) return 'Your session has expired. Please sign in again.';
    if (error.response?.status === 400) return 'Please try a more specific search.';
    if (error.response?.status === 503) return 'Search is temporarily unavailable.';
  }
  return 'Couldn’t complete the search. Please try again.';
};

export const GlobalSearchModal: React.FC = () => {
  const navigate = useNavigate();
  const { workspaces, currentWorkspace, switchWorkspace } = useWorkspace();
  const [isOpen, setIsOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [results, setResults] = useState<SearchResult[]>([]);
  const [taskNumbers, setTaskNumbers] = useState<Record<string, number>>({});
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState('');
  const [degraded, setDegraded] = useState(false);
  const [searchAllWorkspaces, setSearchAllWorkspaces] = useState(false);
  const [activeIndex, setActiveIndex] = useState(0);
  const [openError, setOpenError] = useState('');
  const triggerRef = useRef<HTMLButtonElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const dialogRef = useRef<HTMLDivElement>(null);
  const abortRef = useRef<AbortController | null>(null);
  const itemRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const currentWorkspaceId = currentWorkspace?.id;

  const close = useCallback(() => {
    abortRef.current?.abort();
    setIsOpen(false);
    setQuery('');
    setResults([]);
    setTaskNumbers({});
    setError('');
    setOpenError('');
    setDegraded(false);
    window.setTimeout(() => triggerRef.current?.focus(), 0);
  }, []);

  useEffect(() => {
    const handleShortcut = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault();
        setIsOpen(true);
        setOpenError('');
        window.setTimeout(() => inputRef.current?.focus(), 0);
      }
    };
    document.addEventListener('keydown', handleShortcut);
    return () => document.removeEventListener('keydown', handleShortcut);
  }, []);

  useEffect(() => {
    if (!isOpen) return;
    const handlePointer = (event: PointerEvent) => {
      if (
        event.target instanceof Node &&
        !dialogRef.current?.contains(event.target)
      ) {
        close();
      }
    };
    document.addEventListener('pointerdown', handlePointer);
    return () => document.removeEventListener('pointerdown', handlePointer);
  }, [isOpen, close]);

  useEffect(() => {
    const trimmed = query.trim();
    abortRef.current?.abort();
    if (!trimmed) {
      return;
    }
    if (trimmed.length < 2) return;

    const controller = new AbortController();
    abortRef.current = controller;
    const timer = window.setTimeout(() => {
      searchProjectOS(
        trimmed,
        controller.signal,
        searchAllWorkspaces ? undefined : currentWorkspaceId
      )
        .then((data) => {
          if (controller.signal.aborted) return;
          setResults(data.results);
          setTaskNumbers({});
          setDegraded(data.degraded);
          setError('');
          const taskResults = data.results
            .filter((result) => result.type === 'task')
            .map((result) => ({
              result,
              match: URL_PATTERNS.task.exec(result.url),
            }))
            .filter((entry) => entry.match !== null);
          void Promise.all(
            taskResults.map(async ({ result, match }) => {
              if (!match) return null;
              try {
                const task = await getTask(match[3]);
                return [result.id, task.number] as const;
              } catch {
                return null;
              }
            })
          ).then((numberEntries) => {
            if (controller.signal.aborted) return;
            setTaskNumbers(
              Object.fromEntries(
                numberEntries.filter(
                  (entry): entry is readonly [string, number] => entry !== null
                )
              )
            );
          });
        })
        .catch((requestError: unknown) => {
          if (controller.signal.aborted) return;
          setResults([]);
          setTaskNumbers({});
          setDegraded(false);
          setError(friendlyError(requestError));
        })
        .finally(() => {
          if (!controller.signal.aborted) setIsLoading(false);
        });
    }, 250);

    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [query, searchAllWorkspaces, currentWorkspaceId]);

  const groupedResults = useMemo(
    () =>
      GROUPS.map((group) => ({
        ...group,
        results: results.filter((result) => result.type === group.type),
      })).filter((group) => group.results.length > 0),
    [results]
  );
  const flatResults = useMemo(
    () => groupedResults.flatMap((group) => group.results),
    [groupedResults]
  );
  const safeActiveIndex =
    flatResults.length === 0 ? 0 : Math.min(activeIndex, flatResults.length - 1);

  useEffect(() => {
    itemRefs.current[safeActiveIndex]?.scrollIntoView({
      block: 'nearest',
    });
  }, [safeActiveIndex]);

  const openResult = async (result: SearchResult) => {
    setOpenError('');
    const pattern = URL_PATTERNS[result.type];
    if (!pattern) {
      setOpenError('Cannot open this result');
      return;
    }
    const match = pattern.exec(result.url);
    if (!match) {
      setOpenError('Cannot open this result');
      return;
    }
    const [, workspaceId, projectId] = match;
    try {
      const project = await projectApi.getProject(projectId);
      if (project.workspace !== workspaceId) {
        setOpenError('Cannot open this result');
        return;
      }
      if (
        currentWorkspace?.id !== workspaceId &&
        workspaces.some((workspace) => workspace.id === workspaceId)
      ) {
        switchWorkspace(workspaceId);
      } else if (!workspaces.some((workspace) => workspace.id === workspaceId)) {
        setOpenError('Cannot open this result');
        return;
      }
      close();
      navigate('/projects', {
        state: {
          searchProjectId: project.id,
          projectTab: TAB_BY_TYPE[result.type],
        },
      });
    } catch {
      setOpenError('Cannot open this result');
    }
  };

  const handleDialogKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    if (event.key === 'Escape') {
      event.preventDefault();
      close();
      return;
    }
    if (event.key === 'ArrowDown' && flatResults.length > 0) {
      event.preventDefault();
      setActiveIndex((index) => (index + 1) % flatResults.length);
    } else if (event.key === 'ArrowUp' && flatResults.length > 0) {
      event.preventDefault();
      setActiveIndex((index) =>
        index <= 0 ? flatResults.length - 1 : index - 1
      );
    } else if (event.key === 'Enter' && flatResults[safeActiveIndex]) {
      event.preventDefault();
      void openResult(flatResults[safeActiveIndex]);
    }
  };

  let flatIndex = 0;

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        id="global-search-trigger"
        aria-label="Search ProjectOS"
        aria-expanded={isOpen}
        onClick={() => {
          setIsOpen(true);
          setOpenError('');
          window.setTimeout(() => inputRef.current?.focus(), 0);
        }}
        className="hidden sm:inline-flex h-9 items-center gap-2 rounded-lg border border-slate-700/80 bg-slate-800/70 px-3 text-xs text-slate-400 transition-colors hover:bg-slate-800 hover:text-slate-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-400"
      >
        <Search className="h-4 w-4" aria-hidden="true" />
        <span>Search</span>
        <kbd className="ml-2 rounded border border-slate-700 bg-slate-900 px-1.5 py-0.5 text-[10px] text-slate-500">
          Ctrl K
        </kbd>
      </button>

      {isOpen && (
        <div className="fixed inset-0 z-[70] flex items-start justify-center bg-black/55 px-3 pt-[12vh] backdrop-blur-sm">
          <div
            ref={dialogRef}
            role="dialog"
            aria-modal="true"
            aria-label="Global search"
            onKeyDown={handleDialogKeyDown}
            className="flex max-h-[76vh] w-full max-w-2xl flex-col overflow-hidden rounded-xl border border-slate-700/80 bg-[#111625] shadow-2xl shadow-black/50"
          >
            <div className="flex items-center gap-3 border-b border-slate-800 px-4">
              <Search className="h-4 w-4 shrink-0 text-slate-500" aria-hidden="true" />
              <input
                ref={inputRef}
                value={query}
                onChange={(event) => {
                  const value = event.target.value;
                  setQuery(value);
                  setError('');
                  setOpenError('');
                  setActiveIndex(0);
                  if (!value.trim()) {
                    setResults([]);
                    setTaskNumbers({});
                    setDegraded(false);
                    setIsLoading(false);
                  } else if (value.trim().length < 2) {
                    setResults([]);
                    setDegraded(false);
                    setIsLoading(false);
                  } else {
                    setIsLoading(true);
                  }
                }}
                role="combobox"
                aria-expanded="true"
                aria-controls="global-search-results"
                aria-autocomplete="list"
                aria-activedescendant={
                  flatResults[safeActiveIndex]
                    ? `global-search-result-${safeActiveIndex}`
                    : undefined
                }
                placeholder="Search tasks, docs, API requests, and files..."
                className="h-14 min-w-0 flex-1 bg-transparent text-sm text-white outline-none placeholder:text-slate-500"
              />
              <kbd className="rounded border border-slate-700 bg-slate-900 px-1.5 py-0.5 text-[10px] text-slate-500">
                Esc
              </kbd>
            </div>

            <div className="flex min-h-10 items-center justify-between gap-3 border-b border-slate-800/80 px-4">
              <label
                htmlFor="search-all-workspaces"
                className={`flex items-center gap-2 text-[11px] ${
                  workspaces.length > 1
                    ? 'cursor-pointer text-slate-300'
                    : 'cursor-not-allowed text-slate-500'
                }`}
                title={
                  workspaces.length > 1
                    ? 'Search every workspace you belong to'
                    : 'Only one workspace is available'
                }
              >
                <input
                  id="search-all-workspaces"
                  type="checkbox"
                  checked={searchAllWorkspaces}
                  disabled={workspaces.length <= 1}
                  onChange={(event) => {
                    setSearchAllWorkspaces(event.target.checked);
                    setResults([]);
                    setError('');
                    setDegraded(false);
                    setIsLoading(query.trim().length >= 2);
                  }}
                  className="h-3.5 w-3.5 rounded border-slate-600 bg-slate-900 text-indigo-500 focus:ring-2 focus:ring-indigo-400 focus:ring-offset-0 disabled:opacity-50"
                />
                <span>Search all my workspaces</span>
              </label>
              <span className="truncate text-[10px] text-slate-500">
                {searchAllWorkspaces
                  ? `All ${workspaces.length} workspaces`
                  : currentWorkspace?.name || 'Current workspace'}
              </span>
            </div>

            {degraded && (
              <div className="border-b border-amber-500/20 bg-amber-500/10 px-4 py-2 text-xs text-amber-300">
                Limited search results — search service unavailable.
              </div>
            )}
            {openError && (
              <div role="alert" className="border-b border-rose-500/20 bg-rose-500/10 px-4 py-2 text-xs text-rose-300">
                {openError}
              </div>
            )}

            <div
              id="global-search-results"
              role="listbox"
              className="min-h-32 overflow-y-auto"
            >
              {isLoading ? (
                <div className="flex items-center justify-center gap-2 px-6 py-12 text-xs text-slate-400">
                  <Loader2 className="h-4 w-4 animate-spin text-indigo-400" aria-hidden="true" />
                  Searching...
                </div>
              ) : error ? (
                <div className="flex flex-col items-center px-6 py-10 text-center">
                  <TriangleAlert className="mb-3 h-7 w-7 text-rose-400" aria-hidden="true" />
                  <p className="text-sm font-medium text-slate-200">Search unavailable</p>
                  <p className="mt-1 text-xs text-slate-500">{error}</p>
                </div>
              ) : !query.trim() ? (
                <div className="px-6 py-10 text-center">
                  <p className="text-sm font-medium text-slate-300">Search ProjectOS</p>
                  <p className="mt-1 text-xs text-slate-500">
                    {searchAllWorkspaces
                      ? 'Start typing to search all your workspaces.'
                      : `Start typing to search ${currentWorkspace?.name || 'your current workspace'}. Turn on “Search all my workspaces” to expand results.`}
                  </p>
                </div>
              ) : query.trim().length < 2 ? (
                <div className="px-6 py-10 text-center text-xs text-slate-500">
                  Enter at least 2 characters.
                </div>
              ) : results.length === 0 ? (
                <div className="px-6 py-10 text-center">
                  <p className="text-sm font-medium text-slate-300">No results found</p>
                  <p className="mt-1 text-xs text-slate-500">
                    {searchAllWorkspaces
                      ? 'Try another search across your workspaces.'
                      : `No matches in ${currentWorkspace?.name || 'the current workspace'}. Try another search or search all your workspaces.`}
                  </p>
                </div>
              ) : (
                groupedResults.map((group) => {
                  const Icon = group.icon;
                  return (
                    <section key={group.type} aria-label={group.label}>
                      <div className="sticky top-0 border-b border-slate-800/60 bg-[#111625] px-4 py-2 text-[10px] font-semibold uppercase tracking-wider text-slate-500">
                        {group.label}
                      </div>
                      {group.results.map((result) => {
                        const index = flatIndex++;
                        const isActive = index === safeActiveIndex;
                        return (
                          <button
                            ref={(element) => {
                              itemRefs.current[index] = element;
                            }}
                            id={`global-search-result-${index}`}
                            key={result.id}
                            type="button"
                            role="option"
                            aria-selected={isActive}
                            onMouseEnter={() => setActiveIndex(index)}
                            onClick={() => void openResult(result)}
                            className={`flex w-full items-start gap-3 border-b border-slate-800/50 px-4 py-3 text-left transition-colors focus-visible:outline-none ${
                              isActive ? 'bg-indigo-500/10' : 'hover:bg-slate-800/40'
                            }`}
                          >
                            <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-slate-700/80 bg-slate-800/60 text-indigo-300">
                              <Icon className="h-4 w-4" aria-hidden="true" />
                            </span>
                            <span className="min-w-0 flex-1">
                              <span className="block truncate text-xs font-semibold text-slate-100">
                                {result.type === 'task' &&
                                  taskNumbers[result.id] !== undefined && (
                                    <span className="mr-1.5 font-mono text-indigo-300">
                                      {formatTaskNumber(taskNumbers[result.id])}
                                    </span>
                                  )}
                                {result.title}
                              </span>
                              {result.snippet && (
                                <span className="mt-1 block line-clamp-2 text-[11px] leading-4 text-slate-400">
                                  {result.snippet}
                                </span>
                              )}
                            </span>
                            <ArrowRight className="mt-2 h-3.5 w-3.5 shrink-0 text-slate-600" aria-hidden="true" />
                          </button>
                        );
                      })}
                    </section>
                  );
                })
              )}
            </div>
          </div>
        </div>
      )}
    </>
  );
};
