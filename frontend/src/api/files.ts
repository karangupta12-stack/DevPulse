import { apiClient } from './axios';
import type {
  ProjectFile,
  ProjectFileUploadProgress,
} from '../types/projectFile';

export const getProjectFiles = async (
  projectId: string
): Promise<ProjectFile[]> => {
  const response = await apiClient.get<ProjectFile[]>(
    `/api/projects/${projectId}/files/`
  );
  return response.data;
};

export const uploadProjectFile = async (
  projectId: string,
  file: File,
  onProgress: (progress: ProjectFileUploadProgress) => void
): Promise<ProjectFile> => {
  const formData = new FormData();
  formData.append('project_id', projectId);
  formData.append('file', file);
  const response = await apiClient.post<ProjectFile>(
    '/api/files/upload/',
    formData,
    {
      headers: { 'Content-Type': 'multipart/form-data' },
      onUploadProgress: (event) => {
        if (event.total) onProgress({ loaded: event.loaded, total: event.total });
      },
    }
  );
  return response.data;
};

export const getProjectFile = async (fileId: string): Promise<ProjectFile> => {
  const response = await apiClient.get<ProjectFile>(`/api/files/${fileId}/`);
  return response.data;
};

export const deleteProjectFile = async (fileId: string): Promise<void> => {
  await apiClient.delete(`/api/files/${fileId}/`);
};
