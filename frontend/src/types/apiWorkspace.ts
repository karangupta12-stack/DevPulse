export type APIAuthType = 'NONE' | 'BEARER' | 'BASIC';
export type APIRequestMethod =
  | 'GET'
  | 'POST'
  | 'PUT'
  | 'PATCH'
  | 'DELETE'
  | 'HEAD'
  | 'OPTIONS';

export interface APICollection {
  id: string;
  name: string;
  created_at: string;
  updated_at: string;
}

export interface APIResponseSnapshot {
  headers: Record<string, string>;
  body: string;
  truncated: boolean;
}

export interface APIRequest {
  id: string;
  collection: string;
  name: string;
  method: APIRequestMethod;
  url: string;
  headers: Record<string, string>;
  body: unknown | null;
  auth_type: APIAuthType;
  response_snapshot: APIResponseSnapshot | null;
  response_status_code: number | null;
  response_duration_ms: number | null;
  executed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface APIRequestInput {
  name: string;
  method: APIRequestMethod;
  url: string;
  headers: Record<string, string>;
  body: unknown | null;
  auth_type: APIAuthType;
}

export interface APIExecutionResult {
  status_code: number;
  duration_ms: number;
  executed_at: string;
  response_snapshot: APIResponseSnapshot;
}
