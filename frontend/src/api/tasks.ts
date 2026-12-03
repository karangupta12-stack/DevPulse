import { apiClient } from './axios';
import type {
  Task,
  TaskDetail,
  CreateTaskPayload,
  UpdateTaskPayload,
} from '../types/task';

export const getProjectTasks = async (projectId: string): Promise<Task[]> => {
  const response = await apiClient.get<Task[]>(
    `/api/projects/${projectId}/tasks/`
  );
  return response.data;
};

export const createTask = async (
  projectId: string,
  payload: CreateTaskPayload
): Promise<Task> => {
  const response = await apiClient.post<Task>(
    `/api/projects/${projectId}/tasks/`,
    payload
  );
  return response.data;
};

export const getTask = async (id: string): Promise<TaskDetail> => {
  const response = await apiClient.get<TaskDetail>(`/api/tasks/${id}/`);
  return response.data;
};

export const updateTask = async (
  id: string,
  payload: UpdateTaskPayload
): Promise<Task> => {
  const response = await apiClient.patch<Task>(`/api/tasks/${id}/`, payload);
  return response.data;
};

export const deleteTask = async (id: string): Promise<void> => {
  await apiClient.delete(`/api/tasks/${id}/`);
};
