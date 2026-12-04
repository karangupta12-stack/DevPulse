import React, { useEffect, useState } from 'react';
import axios from 'axios';
import {
  AlertCircle,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Circle,
  Clock3,
  GitBranch,
  GitCommitHorizontal,
  GitPullRequest,
  Loader2,
  RefreshCw,
  Unplug,
  Workflow,
} from 'lucide-react';
import type { Project } from '../types/workspace';
import type { WorkspaceRole } from '../types/membership';
import type {
  GitHubCommit,
  GitHubConnectionResponse,
  GitHubPage,
  GitHubPullRequest,
  GitHubWorkflowRun,
} from '../types/github';
import * as githubApi from '../api/github';

interface GitHubInsightsProps {
  project: Project;
  role: WorkspaceRole | null;
  onSyncSuccess: () => void;
}

type PullRequestState = 'open' | 'closed';

const formatDate = (value: string | null): string =>
  value ? new Date(value).toLocaleString() : '—';

const getRequestStatus = (error: unknown): number | undefined =>
  axios.isAxiosError(error) ? error.response?.status : undefined;

const getConnectionError = (error: unknown): string => {
  if (getRequestStatus(error) === 429) {
    return 'GitHub rate limit reached. Try again later.';
  }
  return 'Unable to connect this GitHub repository. Check the repository details and token.';
};

const Pagination: React.FC<{
  data: GitHubPage<unknown> | null;
  page: number;
  onPageChange: (page: number) => void;
}> = ({ data, page, onPageChange }) => {
  if (!data || data.count === 0) return null;
  const pageCount = Math.max(1, Math.ceil(data.count / 20));
  return (
    <div className="flex items-center justify-between border-t border-slate-800 px-4 py-3 text-xs">
      <span className="text-slate-500">
        Page {page} of {pageCount} · {data.count} total
      </span>
      <div className="flex gap-2">
        <button
          type="button"
          onClick={() => onPageChange(page - 1)}
          disabled={!data.previous}
          className="inline-flex items-center gap-1 rounded-lg border border-slate-700 px-2.5 py-1.5 text-slate-300 transition-colors hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-40"
        >
          <ChevronLeft className="h-3.5 w-3.5" />
          Previous
        </button>
        <button
          type="button"
          onClick={() => onPageChange(page + 1)}
          disabled={!data.next}
          className="inline-flex items-center gap-1 rounded-lg border border-slate-700 px-2.5 py-1.5 text-slate-300 transition-colors hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-40"
        >
          Next
          <ChevronRight className="h-3.5 w-3.5" />
        </button>
      </div>
    </div>
  );
};

const SectionHeading: React.FC<{
  icon: React.ElementType;
  title: string;
  children?: React.ReactNode;
}> = ({ icon: Icon, title, children }) => (
  <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 px-4 py-3">
    <h3 className="flex items-center gap-2 text-sm font-semibold text-slate-100">
      <Icon className="h-4 w-4 text-indigo-400" />
      {title}
    </h3>
    {children}
  </div>
);

export const GitHubInsights: React.FC<GitHubInsightsProps> = ({
  project,
  role,
  onSyncSuccess,
}) => {
  const canManage =
    role === 'OWNER' || role === 'ADMIN';
  const [connection, setConnection] = useState<GitHubConnectionResponse | null>(
    null
  );
  const [isLoadingConnection, setIsLoadingConnection] = useState(true);
  const [connectionError, setConnectionError] = useState<string | null>(null);
  const [owner, setOwner] = useState('');
  const [repo, setRepo] = useState('');
  const [token, setToken] = useState('');
  const [formError, setFormError] = useState<string | null>(null);
  const [isSubmittingConnection, setIsSubmittingConnection] = useState(false);
  const [isDisconnecting, setIsDisconnecting] = useState(false);
  const [isSyncing, setIsSyncing] = useState(false);
  const [syncMessage, setSyncMessage] = useState<string | null>(null);
  const [commits, setCommits] = useState<GitHubPage<GitHubCommit> | null>(null);
  const [pullRequests, setPullRequests] =
    useState<GitHubPage<GitHubPullRequest> | null>(null);
  const [workflowRuns, setWorkflowRuns] =
    useState<GitHubPage<GitHubWorkflowRun> | null>(null);
  const [isLoadingLists, setIsLoadingLists] = useState(false);
  const [listsError, setListsError] = useState<string | null>(null);
  const [commitPage, setCommitPage] = useState(1);
  const [pullRequestPage, setPullRequestPage] = useState(1);
  const [workflowPage, setWorkflowPage] = useState(1);
  const [pullRequestState, setPullRequestState] =
    useState<PullRequestState>('open');
  const [refreshKey, setRefreshKey] = useState(0);

  useEffect(() => {
    let isMounted = true;
    Promise.resolve()
      .then(() => {
        setIsLoadingConnection(true);
        setConnectionError(null);
        setConnection(null);
        setCommits(null);
        setPullRequests(null);
        setWorkflowRuns(null);
        setCommitPage(1);
        setPullRequestPage(1);
        setWorkflowPage(1);
        return githubApi.getGitHubConnection(project.id);
      })
      .then((result) => {
        if (!isMounted) return;
        setConnection(result);
        setOwner(result.connected ? result.owner : '');
        setRepo(result.connected ? result.repo : '');
      })
      .catch(() => {
        if (isMounted) {
          setConnectionError('Unable to load GitHub connection status.');
        }
      })
      .finally(() => {
        if (isMounted) setIsLoadingConnection(false);
      });

    return () => {
      isMounted = false;
    };
  }, [project.id]);

  useEffect(() => {
    if (!connection?.connected) {
      return;
    }

    let isMounted = true;
    Promise.resolve()
      .then(() => {
        setIsLoadingLists(true);
        setListsError(null);
        return Promise.all([
          githubApi.getGitHubCommits(project.id, commitPage),
          githubApi.getGitHubPullRequests(
            project.id,
            pullRequestState,
            pullRequestPage
          ),
          githubApi.getGitHubWorkflowRuns(project.id, workflowPage),
        ]);
      })
      .then(([commitData, pullRequestData, workflowData]) => {
        if (!isMounted) return;
        setCommits(commitData);
        setPullRequests(pullRequestData);
        setWorkflowRuns(workflowData);
      })
      .catch(() => {
        if (!isMounted) return;
        setListsError('Unable to load GitHub repository data.');
        setCommits(null);
        setPullRequests(null);
        setWorkflowRuns(null);
      })
      .finally(() => {
        if (isMounted) setIsLoadingLists(false);
      });

    return () => {
      isMounted = false;
    };
  }, [
    connection,
    project.id,
    commitPage,
    pullRequestPage,
    pullRequestState,
    workflowPage,
    refreshKey,
  ]);

  const refreshConnection = async (): Promise<void> => {
    const result = await githubApi.getGitHubConnection(project.id);
    setConnection(result);
    setOwner(result.connected ? result.owner : '');
    setRepo(result.connected ? result.repo : '');
    setRefreshKey((current) => current + 1);
  };

  const handleConnect = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const submittedToken = token;
    setToken('');
    setFormError(null);
    if (!owner.trim() || !repo.trim() || !submittedToken.trim()) {
      setFormError('Owner, repository, and personal access token are required.');
      return;
    }

    setIsSubmittingConnection(true);
    try {
      const result = await githubApi.connectGitHub(project.id, {
        owner: owner.trim(),
        repo: repo.trim(),
        token: submittedToken,
      });
      setConnection(result);
      setOwner(result.connected ? result.owner : owner.trim());
      setRepo(result.connected ? result.repo : repo.trim());
      onSyncSuccess();
      setRefreshKey((current) => current + 1);
    } catch (error: unknown) {
      setFormError(getConnectionError(error));
    } finally {
      setToken('');
      setIsSubmittingConnection(false);
    }
  };

  const handleDisconnect = async () => {
    if (!window.confirm('Disconnect this GitHub repository from the project?')) {
      return;
    }
    setIsDisconnecting(true);
    setFormError(null);
    setSyncMessage(null);
    try {
      await githubApi.disconnectGitHub(project.id);
      onSyncSuccess();
      setConnection({ connected: false });
      setOwner('');
      setRepo('');
      setCommits(null);
      setPullRequests(null);
      setWorkflowRuns(null);
      setListsError(null);
      setCommitPage(1);
      setPullRequestPage(1);
      setWorkflowPage(1);
    } catch {
      setFormError('Unable to disconnect the GitHub repository. Please try again.');
    } finally {
      setIsDisconnecting(false);
    }
  };

  const handleSync = async () => {
    setIsSyncing(true);
    setSyncMessage(null);
    try {
      const result = await githubApi.syncGitHub(project.id);
      if (result.status === 'SUCCESS') {
        setSyncMessage('Sync completed successfully.');
        onSyncSuccess();
      } else if (result.status === 'PARTIAL') {
        setSyncMessage(
          'Sync completed with some unavailable data. GitHub rate limits may apply.'
        );
      } else {
        setSyncMessage('Sync failed. Please try again.');
      }
    } catch (error: unknown) {
      const requestStatus = getRequestStatus(error);
      if (requestStatus === 409) {
        setSyncMessage('A sync is already running');
      } else if (requestStatus === 429) {
        setSyncMessage('GitHub rate limit reached. Try again later.');
      } else {
        setSyncMessage('Sync failed. Please try again.');
      }
    } finally {
      setIsSyncing(false);
      try {
        await refreshConnection();
      } catch {
        setConnectionError('Unable to refresh GitHub connection status.');
      }
    }
  };

  if (isLoadingConnection) {
    return (
      <div className="flex min-h-48 items-center justify-center gap-3 text-sm text-slate-400">
        <Loader2 className="h-5 w-5 animate-spin text-indigo-400" />
        Loading GitHub insights...
      </div>
    );
  }

  if (connectionError && !connection) {
    return (
      <div className="rounded-xl border border-rose-500/20 bg-rose-500/10 p-4 text-sm text-rose-300">
        <div className="flex items-center gap-2">
          <AlertCircle className="h-4 w-4 shrink-0" />
          {connectionError}
        </div>
        <button
          type="button"
          onClick={async () => {
            setIsLoadingConnection(true);
            setConnectionError(null);
            try {
              const result = await githubApi.getGitHubConnection(project.id);
              setConnection(result);
              setOwner(result.connected ? result.owner : '');
              setRepo(result.connected ? result.repo : '');
            } catch {
              setConnectionError('Unable to load GitHub connection status.');
            } finally {
              setIsLoadingConnection(false);
            }
          }}
          className="mt-3 text-xs text-rose-200 underline"
        >
          Retry
        </button>
      </div>
    );
  }

  const isConnected = connection?.connected === true;

  return (
    <div className="space-y-5">
      <section className="overflow-hidden rounded-2xl border border-slate-800 bg-[#111625]/70">
        <div className="flex flex-col gap-4 border-b border-slate-800 p-4 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl border border-slate-700 bg-slate-900 text-slate-200">
              <GitBranch className="h-5 w-5" />
            </div>
            <div>
              <h3 className="text-sm font-semibold text-white">GitHub connection</h3>
              {isConnected ? (
                <p className="mt-0.5 text-xs text-slate-400">
                  {connection.owner}/{connection.repo}
                  <span className="ml-2 text-slate-500">
                    Token ending in {connection.token_last4}
                  </span>
                </p>
              ) : (
                <p className="mt-0.5 text-xs text-slate-400">
                  No GitHub repository is connected.
                </p>
              )}
            </div>
          </div>
          <span
            className={`inline-flex w-fit items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs ${
              isConnected
                ? 'border-emerald-500/20 bg-emerald-500/10 text-emerald-300'
                : 'border-slate-700 bg-slate-800/70 text-slate-400'
            }`}
          >
            {isConnected ? (
              <CheckCircle2 className="h-3.5 w-3.5" />
            ) : (
              <Circle className="h-3 w-3" />
            )}
            {isConnected ? 'Connected' : 'Disconnected'}
          </span>
        </div>

        {isConnected && (
          <div className="grid gap-3 p-4 sm:grid-cols-2">
            <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-3">
              <p className="text-[11px] uppercase tracking-wide text-slate-500">
                Last sync
              </p>
              <p className="mt-1 text-xs text-slate-200">
                {formatDate(connection.last_synced_at)}
              </p>
            </div>
            <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-3">
              <p className="text-[11px] uppercase tracking-wide text-slate-500">
                Last sync status
              </p>
              <p className="mt-1 text-xs text-slate-200">
                {connection.last_sync_status}
              </p>
              {connection.last_sync_error && (
                <p className="mt-1 text-xs text-amber-300">
                  The previous sync encountered an error.
                </p>
              )}
            </div>
          </div>
        )}

        {connectionError && (
          <div className="mx-4 mb-3 rounded-lg border border-rose-500/20 bg-rose-500/10 p-3 text-xs text-rose-300">
            {connectionError}
          </div>
        )}
        {formError && (
          <div className="mx-4 mb-3 rounded-lg border border-rose-500/20 bg-rose-500/10 p-3 text-xs text-rose-300">
            {formError}
          </div>
        )}
        {syncMessage && (
          <div className="mx-4 mb-3 rounded-lg border border-indigo-500/20 bg-indigo-500/10 p-3 text-xs text-indigo-200">
            {syncMessage}
          </div>
        )}

        {canManage && (
          <div className="space-y-4 border-t border-slate-800 p-4">
            <form onSubmit={handleConnect} className="grid gap-3 sm:grid-cols-2">
              <label className="space-y-1.5 text-xs text-slate-400">
                Repository owner
                <input
                  type="text"
                  autoComplete="off"
                  value={owner}
                  onChange={(event) => setOwner(event.target.value)}
                  placeholder="Owner"
                  className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-sm text-white outline-none transition-colors placeholder:text-slate-600 focus:border-indigo-500"
                />
              </label>
              <label className="space-y-1.5 text-xs text-slate-400">
                Repository name
                <input
                  type="text"
                  autoComplete="off"
                  value={repo}
                  onChange={(event) => setRepo(event.target.value)}
                  placeholder="Repository"
                  className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-sm text-white outline-none transition-colors placeholder:text-slate-600 focus:border-indigo-500"
                />
              </label>
              <label className="space-y-1.5 text-xs text-slate-400 sm:col-span-2">
                Personal access token
                <input
                  type="password"
                  autoComplete="new-password"
                  value={token}
                  onChange={(event) => setToken(event.target.value)}
                  placeholder="Enter a token to connect or update"
                  className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-sm text-white outline-none transition-colors placeholder:text-slate-600 focus:border-indigo-500"
                />
                <span className="block text-[11px] text-slate-500">
                  The token is sent securely and is never saved in browser storage.
                </span>
              </label>
              <div className="flex flex-wrap gap-2 sm:col-span-2">
                <button
                  type="submit"
                  disabled={isSubmittingConnection || isDisconnecting}
                  className="inline-flex items-center gap-2 rounded-lg bg-indigo-600 px-3.5 py-2 text-xs font-medium text-white transition-colors hover:bg-indigo-500 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {isSubmittingConnection ? (
                    <Loader2 className="h-4 w-4 animate-spin" />
                  ) : (
                    <GitBranch className="h-4 w-4" />
                  )}
                  {isConnected ? 'Update connection' : 'Connect repository'}
                </button>
                {isConnected && (
                  <>
                    <button
                      type="button"
                      onClick={handleSync}
                      disabled={isSyncing || isDisconnecting}
                      className="inline-flex items-center gap-2 rounded-lg border border-slate-700 bg-slate-800/70 px-3.5 py-2 text-xs font-medium text-slate-200 transition-colors hover:bg-slate-700 disabled:cursor-not-allowed disabled:opacity-50"
                    >
                      {isSyncing ? (
                        <Loader2 className="h-4 w-4 animate-spin" />
                      ) : (
                        <RefreshCw className="h-4 w-4" />
                      )}
                      {isSyncing ? 'Syncing...' : 'Sync now'}
                    </button>
                    <button
                      type="button"
                      onClick={handleDisconnect}
                      disabled={isDisconnecting || isSyncing}
                      className="inline-flex items-center gap-2 rounded-lg border border-rose-500/30 px-3.5 py-2 text-xs font-medium text-rose-300 transition-colors hover:bg-rose-500/10 disabled:cursor-not-allowed disabled:opacity-50"
                    >
                      {isDisconnecting ? (
                        <Loader2 className="h-4 w-4 animate-spin" />
                      ) : (
                        <Unplug className="h-4 w-4" />
                      )}
                      Disconnect
                    </button>
                  </>
                )}
              </div>
            </form>
          </div>
        )}
      </section>

      {isConnected ? (
        <section className="space-y-4">
          {listsError && (
            <div className="flex items-center gap-2 rounded-xl border border-rose-500/20 bg-rose-500/10 p-3 text-xs text-rose-300">
              <AlertCircle className="h-4 w-4 shrink-0" />
              {listsError}
            </div>
          )}
          {isLoadingLists && (
            <div className="flex items-center justify-center gap-2 py-4 text-xs text-slate-400">
              <Loader2 className="h-4 w-4 animate-spin text-indigo-400" />
              Loading repository data...
            </div>
          )}
          <div className="grid gap-4 xl:grid-cols-2">
            <div className="overflow-hidden rounded-2xl border border-slate-800 bg-[#111625]/70">
              <SectionHeading icon={GitCommitHorizontal} title="Recent commits" />
              {!isLoadingLists && commits?.results.length === 0 && (
                <p className="p-4 text-xs text-slate-500">No commits found.</p>
              )}
              {!isLoadingLists && commits?.results.map((commit) => (
                <article key={commit.id} className="border-b border-slate-800/70 px-4 py-3 last:border-0">
                  <p className="text-sm font-medium text-slate-100">
                    {commit.message_headline}
                  </p>
                  <p className="mt-1 text-xs text-slate-400">
                    {commit.author_login || commit.author_name || 'Unknown author'}
                    <span className="mx-1.5 text-slate-600">·</span>
                    {formatDate(commit.committed_at)}
                  </p>
                  <code className="mt-1 inline-block text-[11px] text-indigo-300">
                    {commit.sha.slice(0, 7)}
                  </code>
                </article>
              ))}
              <Pagination
                data={commits}
                page={commitPage}
                onPageChange={setCommitPage}
              />
            </div>

            <div className="overflow-hidden rounded-2xl border border-slate-800 bg-[#111625]/70">
              <SectionHeading icon={GitPullRequest} title="Pull requests">
                <select
                  value={pullRequestState}
                  onChange={(event) => {
                    setPullRequestState(event.target.value as PullRequestState);
                    setPullRequestPage(1);
                  }}
                  className="rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-slate-300 outline-none focus:border-indigo-500"
                  aria-label="Pull request state"
                >
                  <option value="open">Open</option>
                  <option value="closed">Closed</option>
                </select>
              </SectionHeading>
              {!isLoadingLists && pullRequests?.results.length === 0 && (
                <p className="p-4 text-xs text-slate-500">
                  No {pullRequestState} pull requests found.
                </p>
              )}
              {!isLoadingLists && pullRequests?.results.map((pullRequest) => {
                const status = pullRequest.merged_at
                  ? 'Merged'
                  : pullRequest.state === 'closed'
                    ? 'Closed'
                    : 'Open';
                const firstReviewAt =
                  pullRequest.state === 'open'
                    ? pullRequest.first_review_at
                    : null;
                return (
                  <article key={pullRequest.id} className="border-b border-slate-800/70 px-4 py-3 last:border-0">
                    <p className="text-sm font-medium text-slate-100">
                      <span className="mr-1.5 text-slate-500">#{pullRequest.number}</span>
                      {pullRequest.title}
                    </p>
                    <p className="mt-1 text-xs text-slate-400">
                      <span className={status === 'Merged' ? 'text-violet-300' : status === 'Open' ? 'text-emerald-300' : 'text-slate-300'}>
                        {status}
                      </span>
                      <span className="mx-1.5 text-slate-600">·</span>
                      {pullRequest.head_branch || 'No branch'}
                    </p>
                    <p className="mt-1 text-[11px] text-slate-500">
                      First review: {formatDate(firstReviewAt)}
                    </p>
                  </article>
                );
              })}
              <Pagination
                data={pullRequests}
                page={pullRequestPage}
                onPageChange={setPullRequestPage}
              />
            </div>
          </div>

          <div className="overflow-hidden rounded-2xl border border-slate-800 bg-[#111625]/70">
            <SectionHeading icon={Workflow} title="Workflow runs" />
            {!isLoadingLists && workflowRuns?.results.length === 0 && (
              <p className="p-4 text-xs text-slate-500">No workflow runs found.</p>
            )}
            {!isLoadingLists && workflowRuns?.results.map((run) => (
              <article key={run.id} className="flex flex-col gap-2 border-b border-slate-800/70 px-4 py-3 last:border-0 sm:flex-row sm:items-center sm:justify-between">
                <div>
                  <p className="text-sm font-medium text-slate-100">
                    {run.workflow_name || `Workflow run #${run.run_id}`}
                  </p>
                  <p className="mt-1 text-xs text-slate-400">
                    Run #{run.run_id}
                    <span className="mx-1.5 text-slate-600">·</span>
                    {formatDate(run.started_at)}
                  </p>
                </div>
                <span className="w-fit rounded-full border border-slate-700 bg-slate-800/70 px-2.5 py-1 text-xs text-slate-300">
                  {run.conclusion || run.status}
                </span>
              </article>
            ))}
            <Pagination
              data={workflowRuns}
              page={workflowPage}
              onPageChange={setWorkflowPage}
            />
          </div>
        </section>
      ) : (
        <div className="rounded-2xl border border-dashed border-slate-800 bg-[#111625]/30 p-8 text-center">
          <Clock3 className="mx-auto h-6 w-6 text-slate-600" />
          <p className="mt-2 text-sm font-medium text-slate-300">
            GitHub repository data will appear here
          </p>
          <p className="mt-1 text-xs text-slate-500">
            {canManage
              ? 'Connect a repository above to view commits, pull requests, and workflow runs.'
              : 'A workspace Owner or Admin can connect a repository for this project.'}
          </p>
        </div>
      )}
    </div>
  );
};

export default GitHubInsights;
