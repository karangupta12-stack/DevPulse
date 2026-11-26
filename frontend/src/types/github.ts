export interface GitHubConnectionFields {
  id: string;
  owner: string;
  repo: string;
  token_last4: string;
  last_synced_at: string | null;
  last_sync_status: 'NEVER' | 'RUNNING' | 'SUCCESS' | 'PARTIAL' | 'FAILED';
  last_sync_error: string;
  created_at: string;
  updated_at: string;
}

export type GitHubConnectionResponse =
  | { connected: false }
  | ({ connected: true } & GitHubConnectionFields);

export interface GitHubPage<T> {
  count: number;
  next: string | null;
  previous: string | null;
  results: T[];
}

export interface GitHubCommit {
  id: string;
  sha: string;
  author_login: string | null;
  author_name: string | null;
  message_headline: string;
  message_body: string;
  committed_at: string;
  created_at: string;
  updated_at: string;
}

export interface GitHubPullRequest {
  id: string;
  number: number;
  title: string;
  head_branch: string;
  state: string;
  created_at: string;
  merged_at: string | null;
  closed_at: string | null;
  first_review_at: string | null;
  updated_at: string;
}

export interface GitHubWorkflowRun {
  id: string;
  run_id: number;
  workflow_name: string;
  status: string;
  conclusion: string | null;
  started_at: string | null;
  ended_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface GitHubSyncResponse {
  status: 'SUCCESS' | 'PARTIAL' | 'FAILED';
  error: string;
  last_synced_at: string | null;
  commits: { added: number; updated: number };
  pull_requests: { added: number; updated: number };
  workflow_runs: { added: number; updated: number };
  resource_errors: Record<string, string>;
}
