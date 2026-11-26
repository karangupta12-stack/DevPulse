import { apiClient } from './axios';
import type {
  GitHubCommit,
  GitHubConnectionResponse,
  GitHubPage,
  GitHubPullRequest,
  GitHubSyncResponse,
  GitHubWorkflowRun,
} from '../types/github';

const projectGitHubPath = (projectId: string): string =>
  `/api/projects/${projectId}/github/`;

export const getGitHubConnection = async (
  projectId: string
): Promise<GitHubConnectionResponse> => {
  const response = await apiClient.get<GitHubConnectionResponse>(
    projectGitHubPath(projectId)
  );
  return response.data;
};

export const connectGitHub = async (
  projectId: string,
  payload: { owner: string; repo: string; token: string }
): Promise<GitHubConnectionResponse> => {
  const response = await apiClient.post<GitHubConnectionResponse>(
    projectGitHubPath(projectId),
    payload
  );
  return response.data;
};

export const disconnectGitHub = async (projectId: string): Promise<void> => {
  await apiClient.delete(projectGitHubPath(projectId));
};

export const syncGitHub = async (
  projectId: string
): Promise<GitHubSyncResponse> => {
  const response = await apiClient.post<GitHubSyncResponse>(
    `${projectGitHubPath(projectId)}sync/`
  );
  return response.data;
};

export const getGitHubCommits = async (
  projectId: string,
  page: number
): Promise<GitHubPage<GitHubCommit>> => {
  const response = await apiClient.get<GitHubPage<GitHubCommit>>(
    `${projectGitHubPath(projectId)}commits/`,
    { params: { page } }
  );
  return response.data;
};

export const getGitHubPullRequests = async (
  projectId: string,
  state: 'open' | 'closed',
  page: number
): Promise<GitHubPage<GitHubPullRequest>> => {
  const response = await apiClient.get<GitHubPage<GitHubPullRequest>>(
    `${projectGitHubPath(projectId)}pull-requests/`,
    { params: { state, page } }
  );
  return response.data;
};

export const getGitHubWorkflowRuns = async (
  projectId: string,
  page: number
): Promise<GitHubPage<GitHubWorkflowRun>> => {
  const response = await apiClient.get<GitHubPage<GitHubWorkflowRun>>(
    `${projectGitHubPath(projectId)}workflow-runs/`,
    { params: { page } }
  );
  return response.data;
};
