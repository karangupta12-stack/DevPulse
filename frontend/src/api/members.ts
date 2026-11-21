import { apiClient } from './axios';
import type {
  InviteMemberPayload,
  WorkspaceInvitation,
  WorkspaceMember,
  WorkspaceRole,
} from '../types/membership';

export const getWorkspaceMembers = async (
  workspaceId: string
): Promise<WorkspaceMember[]> => {
  const response = await apiClient.get<WorkspaceMember[]>(
    `/api/workspaces/${workspaceId}/members/`
  );
  return response.data;
};

export const inviteMember = async (
  workspaceId: string,
  payload: InviteMemberPayload
): Promise<WorkspaceInvitation> => {
  const response = await apiClient.post<WorkspaceInvitation>(
    `/api/workspaces/${workspaceId}/invitations/`,
    payload
  );
  return response.data;
};

export const updateMemberRole = async (
  memberId: string,
  role: WorkspaceRole
): Promise<WorkspaceMember> => {
  const response = await apiClient.patch<WorkspaceMember>(
    `/api/members/${memberId}/`,
    { role }
  );
  return response.data;
};

export const removeMember = async (memberId: string): Promise<void> => {
  await apiClient.delete(`/api/members/${memberId}/`);
};

export const getWorkspaceInvitations = async (
  workspaceId: string
): Promise<WorkspaceInvitation[]> => {
  const response = await apiClient.get<WorkspaceInvitation[]>(
    `/api/workspaces/${workspaceId}/invitations/`
  );
  return response.data;
};

export const getUserInvitations = async (): Promise<WorkspaceInvitation[]> => {
  const response = await apiClient.get<WorkspaceInvitation[]>('/api/invitations/');
  return response.data;
};

export const acceptInvitation = async (
  invitationId: string
): Promise<{ detail: string; membership: WorkspaceMember }> => {
  const response = await apiClient.post<{
    detail: string;
    membership: WorkspaceMember;
  }>(`/api/invitations/${invitationId}/accept/`);
  return response.data;
};

export const rejectInvitation = async (
  invitationId: string
): Promise<{ detail: string }> => {
  const response = await apiClient.post<{ detail: string }>(
    `/api/invitations/${invitationId}/reject/`
  );
  return response.data;
};

export const cancelInvitation = async (invitationId: string): Promise<void> => {
  await apiClient.delete(`/api/invitations/${invitationId}/`);
};
