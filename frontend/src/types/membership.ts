export type WorkspaceRole = 'OWNER' | 'ADMIN' | 'MEMBER' | 'VIEWER';

export type InvitationStatus = 'PENDING' | 'ACCEPTED' | 'REJECTED' | 'EXPIRED';

export interface MemberUser {
  id: string;
  name: string;
  email: string;
  avatar?: string;
}

export interface WorkspaceMember {
  id: string;
  workspace: string;
  workspace_name: string;
  user: MemberUser;
  role: WorkspaceRole;
  created_at: string;
  updated_at: string;
}

export interface WorkspaceInvitation {
  id: string;
  workspace: string;
  workspace_name: string;
  email: string;
  role: WorkspaceRole;
  status: InvitationStatus;
  invited_by: MemberUser;
  expires_at: string;
  created_at: string;
  updated_at: string;
}

export interface InviteMemberPayload {
  email: string;
  role: WorkspaceRole;
}
