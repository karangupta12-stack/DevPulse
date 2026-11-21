import { apiClient } from './axios';
import type {
  Document,
  CreateDocumentPayload,
  UpdateDocumentPayload,
} from '../types/document';

export const getProjectDocuments = async (
  projectId: string
): Promise<Document[]> => {
  const response = await apiClient.get<Document[]>(
    `/api/projects/${projectId}/documents/`
  );
  return response.data;
};

export const createDocument = async (
  projectId: string,
  payload: CreateDocumentPayload
): Promise<Document> => {
  const response = await apiClient.post<Document>(
    `/api/projects/${projectId}/documents/`,
    payload
  );
  return response.data;
};

export const getDocument = async (documentId: string): Promise<Document> => {
  const response = await apiClient.get<Document>(`/api/documents/${documentId}/`);
  return response.data;
};

export const updateDocument = async (
  documentId: string,
  payload: UpdateDocumentPayload
): Promise<Document> => {
  const response = await apiClient.patch<Document>(
    `/api/documents/${documentId}/`,
    payload
  );
  return response.data;
};

export const deleteDocument = async (documentId: string): Promise<void> => {
  await apiClient.delete(`/api/documents/${documentId}/`);
};
