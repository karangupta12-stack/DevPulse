import { apiClient } from './axios';

export type SearchResultType =
  | 'task'
  | 'document'
  | 'api_request'
  | 'file';

export interface SearchResult {
  id: string;
  type: SearchResultType;
  title: string;
  snippet: string;
  url: string;
  updated_at: string | null;
}

export interface SearchResponse {
  results: SearchResult[];
  total: number;
  page: number;
  page_size: number;
  degraded: boolean;
  notice?: string;
}

export const searchProjectOS = async (
  query: string,
  signal: AbortSignal,
  workspaceId?: string
): Promise<SearchResponse> => {
  const response = await apiClient.get<SearchResponse>('/api/search/', {
    params: {
      q: query,
      page: 1,
      page_size: 20,
      ...(workspaceId ? { workspace_id: workspaceId } : {}),
    },
    signal,
  });
  return response.data;
};
