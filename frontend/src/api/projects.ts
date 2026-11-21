import { apiClient } from './axios';
import type {
  Project,
  CreateProjectPayload,
  UpdateProjectPayload,
} from '../types/workspace';

export const getWorkspaceProjects = async (
  workspaceId: string
): Promise<Project[]> => {
  const response = await apiClient.get<Project[]>(
    `/api/workspaces/${workspaceId}/projects/`
  );
  return response.data;
};

export const createProject = async (
  workspaceId: string,
  payload: CreateProjectPayload
): Promise<Project> => {
  const response = await apiClient.post<Project>(
    `/api/workspaces/${workspaceId}/projects/`,
    payload
  );
  return response.data;
};

export const getProject = async (id: string): Promise<Project> => {
  const response = await apiClient.get<Project>(`/api/projects/${id}/`);
  return response.data;
};

export const updateProject = async (
  id: string,
  payload: UpdateProjectPayload
): Promise<Project> => {
  const response = await apiClient.patch<Project>(`/api/projects/${id}/`, payload);
  return response.data;
};

export const deleteProject = async (id: string): Promise<void> => {
  await apiClient.delete(`/api/projects/${id}/`);
};
