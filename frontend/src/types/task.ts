export type TaskStatus = 'TODO' | 'IN_PROGRESS' | 'REVIEW' | 'DONE';

export type TaskPriority = 'LOW' | 'MEDIUM' | 'HIGH' | 'URGENT';

export interface TaskAssignee {
  id: string;
  name: string;
  email: string;
  avatar?: string;
}

export interface TaskLinkedPullRequest {
  number: number;
  title: string;
  state: string;
  merged_at: string | null;
  ci_conclusion: string | null;
}

export interface TaskLinkedCommit {
  short_sha: string;
  headline: string;
}

export interface Task {
  id: string;
  project: string;
  number: number;
  title: string;
  description: string;
  status: TaskStatus;
  priority: TaskPriority;
  assignee?: string | null;
  assignee_detail?: TaskAssignee | null;
  linked_pull_request_count?: number;
  linked_commit_count?: number;
  due_date?: string | null;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface TaskDetail extends Task {
  linked_pull_requests: TaskLinkedPullRequest[];
  linked_commits: TaskLinkedCommit[];
}

export interface CreateTaskPayload {
  title: string;
  description?: string;
  status?: TaskStatus;
  priority?: TaskPriority;
  assignee?: string | null;
  due_date?: string | null;
}

export interface UpdateTaskPayload {
  title?: string;
  description?: string;
  status?: TaskStatus;
  priority?: TaskPriority;
  assignee?: string | null;
  due_date?: string | null;
}
