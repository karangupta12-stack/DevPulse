import { apiClient } from './axios';
import type {
  Workspace,
  CreateWorkspacePayload,
  UpdateWorkspacePayload,
} from '../types/workspace';

export const getWorkspaces = async (): Promise<Workspace[]> => {
  const response = await apiClient.get<Workspace[]>('/api/workspaces/');
  return response.data;
};

export const createWorkspace = async (
  payload: CreateWorkspacePayload
): Promise<Workspace> => {
  const response = await apiClient.post<Workspace>('/api/workspaces/', payload);
  return response.data;
};

export const getWorkspace = async (id: string): Promise<Workspace> => {
  const response = await apiClient.get<Workspace>(`/api/workspaces/${id}/`);
  return response.data;
};

export const updateWorkspace = async (
  id: string,
  payload: UpdateWorkspacePayload
): Promise<Workspace> => {
  const response = await apiClient.patch<Workspace>(`/api/workspaces/${id}/`, payload);
  return response.data;
};

export const deleteWorkspace = async (id: string): Promise<void> => {
  await apiClient.delete(`/api/workspaces/${id}/`);
};
