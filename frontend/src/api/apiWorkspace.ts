import { apiClient } from './axios';
import type {
  APICollection,
  APIExecutionResult,
  APIRequest,
  APIRequestInput,
} from '../types/apiWorkspace';

export const getAPICollections = async (
  projectId: string
): Promise<APICollection[]> => {
  const response = await apiClient.get<APICollection[]>(
    `/api/projects/${projectId}/api/collections/`
  );
  return response.data;
};

export const createAPICollection = async (
  projectId: string,
  name: string
): Promise<APICollection> => {
  const response = await apiClient.post<APICollection>(
    `/api/projects/${projectId}/api/collections/`,
    { name }
  );
  return response.data;
};

export const updateAPICollection = async (
  collectionId: string,
  name: string
): Promise<APICollection> => {
  const response = await apiClient.patch<APICollection>(
    `/api/collections/${collectionId}/`,
    { name }
  );
  return response.data;
};

export const deleteAPICollection = async (collectionId: string): Promise<void> => {
  await apiClient.delete(`/api/collections/${collectionId}/`);
};

export const getAPIRequests = async (
  collectionId: string
): Promise<APIRequest[]> => {
  const response = await apiClient.get<APIRequest[]>(
    `/api/collections/${collectionId}/requests/`
  );
  return response.data;
};

export const createAPIRequest = async (
  collectionId: string,
  input: APIRequestInput
): Promise<APIRequest> => {
  const response = await apiClient.post<APIRequest>(
    `/api/collections/${collectionId}/requests/`,
    input
  );
  return response.data;
};

export const updateAPIRequest = async (
  requestId: string,
  input: APIRequestInput
): Promise<APIRequest> => {
  const response = await apiClient.patch<APIRequest>(
    `/api/requests/${requestId}/`,
    input
  );
  return response.data;
};

export const deleteAPIRequest = async (requestId: string): Promise<void> => {
  await apiClient.delete(`/api/requests/${requestId}/`);
};

export const runAPIRequest = async (
  requestId: string,
  credentials: Record<string, string>
): Promise<APIExecutionResult> => {
  const response = await apiClient.post<APIExecutionResult>(
    `/api/requests/${requestId}/run/`,
    { credentials }
  );
  return response.data;
};
