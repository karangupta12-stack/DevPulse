import React, { useState, useEffect, useCallback, useRef, useLayoutEffect } from 'react';
import axios from 'axios';
import {
  Users,
  UserPlus,
  Shield,
  ShieldAlert,
  ShieldCheck,
  Eye,
  Trash2,
  Mail,
  Loader2,
  AlertCircle,
  CheckCircle2,
  Clock,
  Search,
  Building2,
  Crown,
  Inbox,
  Check,
  X,
  ChevronDown,
  Sliders,
} from 'lucide-react';
import { useWorkspace } from '../context/WorkspaceContext';
import { useAuth } from '../context/AuthContext';
import { InviteMemberModal } from '../components/InviteMemberModal';
import { CreateWorkspaceModal } from '../components/CreateWorkspaceModal';
import type {
  WorkspaceMember,
  WorkspaceInvitation,
  WorkspaceRole,
} from '../types/membership';
import * as memberApi from '../api/members';
import { AuditActivity } from '../components/AuditActivity';
import type { AuditActivityHandle } from '../components/AuditActivity';

export const Settings: React.FC = () => {
  const {
    currentWorkspace,
    currentWorkspaceRole,
    isLoadingWorkspaces,
    fetchWorkspaces,
    setCurrentWorkspace,
    updateWorkspace,
    deleteWorkspace,
  } = useWorkspace();
  const { user } = useAuth();

  const [activeTab, setActiveTab] = useState<'general' | 'members' | 'invitations' | 'activity' | 'account'>('general');
  const [auditDenied, setAuditDenied] = useState<string | null>(null);
  const [workspaceName, setWorkspaceName] = useState(currentWorkspace?.name || '');
  const [isRenaming, setIsRenaming] = useState(false);
  const [isRolesMatrixOpen, setIsRolesMatrixOpen] = useState(false);
  const [isDeleteModalOpen, setIsDeleteModalOpen] = useState(false);
  const [deleteConfirmationInput, setDeleteConfirmationInput] = useState('');
  const [isDeletingWorkspace, setIsDeletingWorkspace] = useState(false);

  const [members, setMembers] = useState<WorkspaceMember[]>([]);
  const [workspaceInvitations, setWorkspaceInvitations] = useState<WorkspaceInvitation[]>([]);
  const [userInvitations, setUserInvitations] = useState<WorkspaceInvitation[]>([]);
  
  const [isLoadingMembers, setIsLoadingMembers] = useState(false);
  const [isLoadingInvitations, setIsLoadingInvitations] = useState(false);
  const [isUpdatingRoleId, setIsUpdatingRoleId] = useState<string | null>(null);
  const [isRemovingMemberId, setIsRemovingMemberId] = useState<string | null>(null);
  const [isHandlingInviteId, setIsHandlingInviteId] = useState<string | null>(null);

  const [searchQuery, setSearchQuery] = useState('');
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [successMessage, setSuccessMessage] = useState<string | null>(null);

  const [isInviteModalOpen, setIsInviteModalOpen] = useState(false);
  const [isCreateWsModalOpen, setIsCreateWsModalOpen] = useState(false);
  const [memberToRemove, setMemberToRemove] = useState<WorkspaceMember | null>(null);

  // Determine current user's membership and role in this workspace
  const currentMembership = members.find((m) => m.user.id === user?.id);
  const isOwner =
    currentWorkspaceRole === 'OWNER' ||
    currentMembership?.role === 'OWNER' ||
    currentWorkspace?.owner === user?.id;
  const isAdmin = currentWorkspaceRole === 'ADMIN' || currentMembership?.role === 'ADMIN';
  const canManageMembers = isOwner || isAdmin;
  const auditDenialKey = user && currentWorkspace ? JSON.stringify([user.id, currentWorkspace.id]) : null;
  const canViewActivity = !!currentWorkspace && (currentWorkspaceRole === 'OWNER' || currentWorkspaceRole === 'ADMIN') && auditDenied !== auditDenialKey;
  if (activeTab === 'activity' && !canViewActivity) setActiveTab('general');
  const auditHandle = useRef<AuditActivityHandle>(null);
  const committedAuditContext = useRef<string | null>(null);
  const auditContext = user && !isLoadingWorkspaces && (!currentWorkspace || activeTab === 'account' || (activeTab === 'activity' && canViewActivity))
    ? JSON.stringify([user.id, currentWorkspace?.id ?? null, currentWorkspace ? activeTab : 'account', activeTab === 'activity' ? currentWorkspaceRole : null]) : null;
  useLayoutEffect(() => {
    committedAuditContext.current = auditContext;
    return () => { committedAuditContext.current = null; };
  }, [auditContext]);
  const auditIsCurrent = () => auditContext !== null && committedAuditContext.current === auditContext;
  const invalidateAudit = () => { committedAuditContext.current = null; auditHandle.current?.invalidate(); };
  const selectTab = (tab: typeof activeTab) => {
    if (tab !== activeTab) invalidateAudit();
    setActiveTab(tab);
  };

  // Sync workspace name input when switching to a different workspace.
  // We track the last workspace ID in a ref to avoid calling setState in an
  // effect body (which triggers the react-hooks/set-state-in-effect rule).
  const lastWorkspaceIdRef = useRef<string | undefined>(undefined);
  if (currentWorkspace?.id !== lastWorkspaceIdRef.current) {
    lastWorkspaceIdRef.current = currentWorkspace?.id;
    setWorkspaceName(currentWorkspace?.name ?? '');
  }

  const handleRenameWorkspace = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!currentWorkspace || !workspaceName.trim()) return;
    setIsRenaming(true);
    setErrorMessage(null);
    setSuccessMessage(null);
    try {
      await updateWorkspace(currentWorkspace.id, workspaceName.trim());
      setSuccessMessage('Workspace renamed successfully.');
      setTimeout(() => setSuccessMessage(null), 4000);
    } catch (err: unknown) {
      let msg = 'Failed to rename workspace.';
      if (axios.isAxiosError(err) && err.response?.data) {
        const d = err.response.data as Record<string, unknown>;
        if (typeof d.detail === 'string') msg = d.detail;
        else if (Array.isArray(d.name) && typeof d.name[0] === 'string') msg = d.name[0];
      }
      setErrorMessage(msg);
    } finally {
      setIsRenaming(false);
    }
  };

  const handleDeleteWorkspace = async () => {
    if (!currentWorkspace || deleteConfirmationInput.trim() !== currentWorkspace.name.trim()) return;
    setIsDeletingWorkspace(true);
    setErrorMessage(null);
    setSuccessMessage(null);
    try {
      await deleteWorkspace(currentWorkspace.id);
      setIsDeleteModalOpen(false);
      setSuccessMessage('Workspace deleted successfully.');
      setTimeout(() => setSuccessMessage(null), 4000);
    } catch (err: unknown) {
      let msg = 'Failed to delete workspace.';
      if (axios.isAxiosError(err) && err.response?.data) {
        const d = err.response.data as Record<string, unknown>;
        if (typeof d.detail === 'string') msg = d.detail;
      }
      setErrorMessage(msg);
    } finally {
      setIsDeletingWorkspace(false);
    }
  };

  // Fetch workspace members
  const fetchMembers = useCallback(async () => {
    if (!currentWorkspace) return;
    setIsLoadingMembers(true);
    try {
      const data = await memberApi.getWorkspaceMembers(currentWorkspace.id);
      setMembers(data);
    } catch (err: unknown) {
      if (axios.isAxiosError(err) && err.response?.status !== 404) {
        setErrorMessage('Failed to load members.');
      }
    } finally {
      setIsLoadingMembers(false);
    }
  }, [currentWorkspace]);

  // Fetch invitations
  const fetchInvitations = useCallback(async () => {
    setIsLoadingInvitations(true);
    try {
      const userInvites = await memberApi.getUserInvitations();
      setUserInvitations(userInvites);

      if (currentWorkspace && canManageMembers) {
        const wsInvites = await memberApi.getWorkspaceInvitations(currentWorkspace.id);
        setWorkspaceInvitations(wsInvites);
      }
    } catch (err: unknown) {
      if (axios.isAxiosError(err) && err.response?.status !== 403) {
        setErrorMessage('Failed to load invitations.');
      }
    } finally {
      setIsLoadingInvitations(false);
    }
  }, [currentWorkspace, canManageMembers]);

  useEffect(() => {
    Promise.resolve().then(() => {
      if (!currentWorkspace) {
        setMembers([]);
        setWorkspaceInvitations([]);
      } else {
        fetchMembers();
      }
      fetchInvitations();
    });
  }, [currentWorkspace, fetchMembers, fetchInvitations]);

  const handleRoleChange = async (member: WorkspaceMember, newRole: WorkspaceRole) => {
    if (member.role === newRole) return;
    if (member.role === 'OWNER') {
      setErrorMessage("Owner's role cannot be modified.");
      return;
    }

    setIsUpdatingRoleId(member.id);
    setErrorMessage(null);
    setSuccessMessage(null);

    try {
      await memberApi.updateMemberRole(member.id, newRole);
      setMembers((prev) =>
        prev.map((m) => (m.id === member.id ? { ...m, role: newRole } : m))
      );
      setSuccessMessage(`Updated role for ${member.user.name || member.user.email} to ${newRole}`);
      setTimeout(() => setSuccessMessage(null), 4000);
    } catch (err: unknown) {
      let msg = 'Failed to update member role.';
      if (axios.isAxiosError(err) && err.response?.data) {
        const d = err.response.data as Record<string, unknown>;
        if (typeof d.detail === 'string') msg = d.detail;
        else if (Array.isArray(d.role) && typeof d.role[0] === 'string') msg = d.role[0];
      }
      setErrorMessage(msg);
    } finally {
      setIsUpdatingRoleId(null);
    }
  };

  const handleConfirmRemoveMember = async () => {
    if (!memberToRemove) return;
    if (memberToRemove.role === 'OWNER') {
      setErrorMessage('Owner cannot be removed from the workspace.');
      setMemberToRemove(null);
      return;
    }

    setIsRemovingMemberId(memberToRemove.id);
    setErrorMessage(null);

    try {
      await memberApi.removeMember(memberToRemove.id);
      setMembers((prev) => prev.filter((m) => m.id !== memberToRemove.id));
      setSuccessMessage(`Removed ${memberToRemove.user.name || memberToRemove.user.email} from workspace.`);
      setTimeout(() => setSuccessMessage(null), 4000);
      setMemberToRemove(null);
    } catch (err: unknown) {
      let msg = 'Failed to remove member.';
      if (axios.isAxiosError(err) && err.response?.data) {
        const d = err.response.data as Record<string, unknown>;
        if (typeof d.detail === 'string') msg = d.detail;
      }
      setErrorMessage(msg);
    } finally {
      setIsRemovingMemberId(null);
    }
  };

  const handleCancelInvitation = async (invitationId: string) => {
    try {
      await memberApi.cancelInvitation(invitationId);
      setWorkspaceInvitations((prev) => prev.filter((i) => i.id !== invitationId));
      setSuccessMessage('Invitation cancelled.');
      setTimeout(() => setSuccessMessage(null), 4000);
    } catch {
      setErrorMessage('Failed to cancel invitation.');
    }
  };

  const handleAcceptUserInvitation = async (invitationId: string) => {
    setIsHandlingInviteId(invitationId);
    setErrorMessage(null);
    try {
      const invitation = userInvitations.find((inv) => inv.id === invitationId);
      await memberApi.acceptInvitation(invitationId);
      setUserInvitations((prev) => prev.filter((i) => i.id !== invitationId));
      setSuccessMessage('Invitation accepted! Refreshing workspaces...');
      invalidateAudit();
      const workspaces = await fetchWorkspaces();
      const joinedWorkspace = workspaces.find(
        (workspace) => workspace.id === invitation?.workspace
      );
      if (joinedWorkspace) {
        setCurrentWorkspace(joinedWorkspace);
      }
    } catch (err: unknown) {
      let msg = 'Failed to accept invitation.';
      if (axios.isAxiosError(err) && err.response?.data) {
        const d = err.response.data as Record<string, unknown>;
        if (typeof d.detail === 'string') msg = d.detail;
      }
      setErrorMessage(msg);
    } finally {
      setIsHandlingInviteId(null);
    }
  };

  const handleRejectUserInvitation = async (invitationId: string) => {
    setIsHandlingInviteId(invitationId);
    setErrorMessage(null);
    try {
      await memberApi.rejectInvitation(invitationId);
      setUserInvitations((prev) => prev.filter((i) => i.id !== invitationId));
      setSuccessMessage('Invitation declined.');
      setTimeout(() => setSuccessMessage(null), 4000);
    } catch {
      setErrorMessage('Failed to decline invitation.');
    } finally {
      setIsHandlingInviteId(null);
    }
  };

  const renderUserInvitations = () =>
    userInvitations.length > 0 && (
      <div className="p-4 rounded-2xl bg-indigo-950/30 border border-indigo-500/30 space-y-3">
        <div className="flex items-center gap-2 text-xs font-semibold text-indigo-300">
          <Inbox className="w-4 h-4 text-indigo-400" />
          <span>You have pending workspace invitations ({userInvitations.length})</span>
        </div>
        <div className="grid gap-2 sm:grid-cols-2">
          {userInvitations.map((inv) => (
            <div
              key={inv.id}
              className="p-3 rounded-xl bg-[#0c101c] border border-slate-800 flex items-center justify-between gap-3 text-xs"
            >
              <div className="flex flex-col min-w-0">
                <span className="font-semibold text-white truncate">{inv.workspace_name}</span>
                <span className="text-[11px] text-slate-400">
                  Role: <span className="text-indigo-300">{inv.role}</span>
                </span>
              </div>
              <div className="flex items-center gap-1.5 shrink-0">
                <button
                  type="button"
                  onClick={() => handleAcceptUserInvitation(inv.id)}
                  disabled={isHandlingInviteId === inv.id}
                  className="inline-flex items-center gap-1 px-2.5 py-1 text-[11px] font-medium text-emerald-300 bg-emerald-500/10 hover:bg-emerald-500/20 border border-emerald-500/30 rounded-lg transition-colors cursor-pointer disabled:opacity-50"
                >
                  <Check className="w-3 h-3" />
                  <span>Accept</span>
                </button>
                <button
                  type="button"
                  onClick={() => handleRejectUserInvitation(inv.id)}
                  disabled={isHandlingInviteId === inv.id}
                  className="inline-flex items-center gap-1 px-2.5 py-1 text-[11px] font-medium text-rose-300 bg-rose-500/10 hover:bg-rose-500/20 border border-rose-500/30 rounded-lg transition-colors cursor-pointer disabled:opacity-50"
                >
                  <X className="w-3 h-3" />
                  <span>Decline</span>
                </button>
              </div>
            </div>
          ))}
        </div>
      </div>
    );

  // Filter members by search query
  const filteredMembers = members.filter((m) => {
    const q = searchQuery.toLowerCase().trim();
    if (!q) return true;
    return (
      m.user.name.toLowerCase().includes(q) ||
      m.user.email.toLowerCase().includes(q) ||
      m.role.toLowerCase().includes(q)
    );
  });

  const getRoleBadge = (role: WorkspaceRole) => {
    switch (role) {
      case 'OWNER':
        return (
          <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-md text-[11px] font-semibold bg-amber-500/10 text-amber-400 border border-amber-500/20">
            <Crown className="w-3 h-3 text-amber-400" />
            Owner
          </span>
        );
      case 'ADMIN':
        return (
          <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-md text-[11px] font-semibold bg-indigo-500/10 text-indigo-400 border border-indigo-500/20">
            <ShieldCheck className="w-3 h-3 text-indigo-400" />
            Admin
          </span>
        );
      case 'MEMBER':
        return (
          <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-md text-[11px] font-medium bg-emerald-500/10 text-emerald-400 border border-emerald-500/20">
            <Shield className="w-3 h-3 text-emerald-400" />
            Member
          </span>
        );
      case 'VIEWER':
        return (
          <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-md text-[11px] font-medium bg-slate-500/10 text-slate-400 border border-slate-500/20">
            <Eye className="w-3 h-3 text-slate-400" />
            Viewer
          </span>
        );
    }
  };

  if (isLoadingWorkspaces) {
    return (
      <div className="flex flex-col items-center justify-center min-h-[400px] text-slate-400 gap-3">
        <Loader2 className="w-8 h-8 animate-spin text-indigo-500" />
        <span className="text-sm">Loading workspace settings...</span>
      </div>
    );
  }

  if (!currentWorkspace) {
    return (
      <div className="space-y-6">
        {renderUserInvitations()}
        <div className="flex flex-col items-center justify-center min-h-[400px] text-center p-8 bg-[#0c101c] border border-slate-800/80 rounded-2xl">
          <Building2 className="w-12 h-12 text-slate-600 mb-4" />
          <h3 className="text-base font-semibold text-white mb-1">No Active Workspace</h3>
          <p className="text-xs text-slate-400 max-w-sm mb-5">
            Select or create a workspace to view and manage team members and permissions.
          </p>
          <button
            type="button"
            onClick={() => setIsCreateWsModalOpen(true)}
            className="inline-flex items-center gap-2 px-4 py-2 text-xs font-medium text-white bg-indigo-600 hover:bg-indigo-500 border border-indigo-500/50 rounded-xl transition-colors cursor-pointer"
          >
            <Building2 className="w-3.5 h-3.5" />
            <span>Create Workspace</span>
          </button>
        </div>
        <CreateWorkspaceModal
          isOpen={isCreateWsModalOpen}
          onClose={() => setIsCreateWsModalOpen(false)}
        />
        {user && <AuditActivity ref={auditHandle} key={'account:' + user.id} userId={user.id} workspaceId={null} isCurrent={auditIsCurrent} />}
      </div>
    );
  }

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 pb-4 border-b border-slate-800/80">
        <div>
          <div className="flex items-center gap-2.5">
            <h1 className="text-xl font-bold text-white tracking-tight">Workspace Settings</h1>
            <span className="px-2 py-0.5 rounded-md text-[11px] font-mono bg-slate-800 text-slate-300 border border-slate-700">
              {currentWorkspace.slug}
            </span>
          </div>
          <p className="text-xs text-slate-400 mt-1">
            Manage your team, invite colleagues, and control access permissions.
          </p>
        </div>

        <div className="flex items-center gap-3">
          {canManageMembers && (
            <button
              type="button"
              id="invite-member-button"
              onClick={() => setIsInviteModalOpen(true)}
              className="inline-flex items-center gap-2 px-4 py-2 text-xs font-medium text-white bg-indigo-600 hover:bg-indigo-500 border border-indigo-500/50 rounded-xl transition-colors shadow-sm shadow-indigo-600/30 cursor-pointer"
            >
              <UserPlus className="w-3.5 h-3.5" />
              <span>Invite Member</span>
            </button>
          )}
        </div>

      </div>

      {/* Notifications / Alerts */}
      {errorMessage && (
        <div className="p-3 rounded-xl bg-rose-500/10 border border-rose-500/20 flex items-center justify-between gap-2.5 text-xs text-rose-400 animate-in fade-in duration-150">
          <div className="flex items-center gap-2">
            <AlertCircle className="w-4 h-4 shrink-0" />
            <span>{errorMessage}</span>
          </div>
          <button
            type="button"
            onClick={() => setErrorMessage(null)}
            className="p-1 hover:text-white"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {successMessage && (
        <div className="p-3 rounded-xl bg-emerald-500/10 border border-emerald-500/20 flex items-center justify-between gap-2.5 text-xs text-emerald-400 animate-in fade-in duration-150">
          <div className="flex items-center gap-2">
            <CheckCircle2 className="w-4 h-4 shrink-0" />
            <span>{successMessage}</span>
          </div>
          <button
            type="button"
            onClick={() => setSuccessMessage(null)}
            className="p-1 hover:text-white"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {/* Incoming Invitations Banner for Logged-In User */}
      {renderUserInvitations()}

      {/* Tabs */}
      <div className="flex items-center gap-2 border-b border-slate-800/80 pb-px overflow-x-auto">
        <button
          type="button"
          onClick={() => selectTab('general')}
          className={`flex items-center gap-2 px-4 py-2.5 text-xs font-medium border-b-2 transition-colors cursor-pointer ${
            activeTab === 'general'
              ? 'border-indigo-500 text-indigo-400 bg-indigo-500/5'
              : 'border-transparent text-slate-400 hover:text-slate-200 hover:border-slate-700'
          }`}
        >
          <Sliders className="w-3.5 h-3.5" />
          <span>General</span>
        </button>

        <button
          type="button"
          onClick={() => selectTab('members')}
          className={`flex items-center gap-2 px-4 py-2.5 text-xs font-medium border-b-2 transition-colors cursor-pointer ${
            activeTab === 'members'
              ? 'border-indigo-500 text-indigo-400 bg-indigo-500/5'
              : 'border-transparent text-slate-400 hover:text-slate-200 hover:border-slate-700'
          }`}
        >
          <Users className="w-3.5 h-3.5" />
          <span>Members ({members.length})</span>
        </button>

        {canManageMembers && (
          <button
            type="button"
            onClick={() => selectTab('invitations')}
            className={`flex items-center gap-2 px-4 py-2.5 text-xs font-medium border-b-2 transition-colors cursor-pointer ${
              activeTab === 'invitations'
                ? 'border-indigo-500 text-indigo-400 bg-indigo-500/5'
                : 'border-transparent text-slate-400 hover:text-slate-200 hover:border-slate-700'
            }`}
          >
            <Mail className="w-3.5 h-3.5" />
            <span>Pending Invites ({workspaceInvitations.filter(i => i.status === 'PENDING').length})</span>
          </button>
        )}
        {canViewActivity && <button type="button" onClick={() => selectTab('activity')} className={'whitespace-nowrap px-4 py-2.5 text-xs font-medium border-b-2 ' + (activeTab === 'activity' ? 'border-indigo-500 text-indigo-400' : 'border-transparent text-slate-400 hover:text-slate-200')}><Clock className="inline w-3.5 h-3.5 mr-2" />Activity</button>}
        <button type="button" onClick={() => selectTab('account')} className={'whitespace-nowrap px-4 py-2.5 text-xs font-medium border-b-2 ' + (activeTab === 'account' ? 'border-indigo-500 text-indigo-400' : 'border-transparent text-slate-400 hover:text-slate-200')}>Account activity</button>
      </div>

      {auditDenialKey && auditDenied === auditDenialKey && <p role="status" className="text-sm text-amber-300">Workspace activity is unavailable or access has changed.</p>}
      {activeTab === 'activity' && canViewActivity && user && <AuditActivity ref={auditHandle} key={'workspace:' + user.id + ':' + currentWorkspace.id + ':' + currentWorkspaceRole} userId={user.id} workspaceId={currentWorkspace.id} members={members} isCurrent={auditIsCurrent} onDenied={() => { if (auditIsCurrent()) { invalidateAudit(); setAuditDenied(auditDenialKey); setActiveTab('general'); } }} />}
      {activeTab === 'account' && user && <AuditActivity ref={auditHandle} key={'account:' + user.id + ':' + currentWorkspace.id} userId={user.id} workspaceId={null} isCurrent={auditIsCurrent} />}

      {/* Tab: General Settings */}
      {activeTab === 'general' && (
        <div className="space-y-6">
          {/* Workspace Details / Rename */}
          <div className="p-6 rounded-2xl bg-[#0c101c] border border-slate-800/80 space-y-4">
            <div>
              <h2 className="text-sm font-semibold text-white">Workspace Details</h2>
              <p className="text-xs text-slate-400 mt-0.5">
                Update your workspace name and general preferences.
              </p>
            </div>

            <form onSubmit={handleRenameWorkspace} className="space-y-4 max-w-lg">
              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1.5">
                  Workspace Name
                </label>
                <div className="flex gap-2">
                  <input
                    type="text"
                    value={workspaceName}
                    disabled={!canManageMembers || isRenaming}
                    onChange={(e) => setWorkspaceName(e.target.value)}
                    className="flex-1 px-3 py-2 text-xs rounded-xl bg-slate-900 border border-slate-700 text-white placeholder-slate-500 focus:outline-none focus:border-indigo-500 disabled:opacity-50 transition-colors"
                  />
                  {canManageMembers && (
                    <button
                      type="submit"
                      disabled={isRenaming || workspaceName.trim() === currentWorkspace.name}
                      className="inline-flex items-center gap-1.5 px-4 py-2 text-xs font-medium text-white bg-indigo-600 hover:bg-indigo-500 border border-indigo-500/50 rounded-xl transition-colors cursor-pointer disabled:opacity-50"
                    >
                      {isRenaming && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                      <span>Save Changes</span>
                    </button>
                  )}
                </div>
                {!canManageMembers && (
                  <p className="text-[11px] text-slate-500 mt-1">
                    Only workspace owners and administrators can rename this workspace.
                  </p>
                )}
              </div>

              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1.5">
                  Workspace Slug
                </label>
                <input
                  type="text"
                  value={currentWorkspace.slug}
                  disabled
                  className="w-full px-3 py-2 text-xs rounded-xl bg-slate-900/50 border border-slate-800 text-slate-400 font-mono cursor-not-allowed"
                />
              </div>
            </form>
          </div>

          {/* Roles and Permissions Matrix (Collapsible) */}
          <div className="rounded-2xl bg-[#0c101c] border border-slate-800/80 overflow-hidden">
            <button
              type="button"
              onClick={() => setIsRolesMatrixOpen(!isRolesMatrixOpen)}
              className="w-full p-6 text-left flex items-center justify-between hover:bg-slate-900/30 transition-colors cursor-pointer"
            >
              <div className="flex items-center gap-3">
                <div className="w-8 h-8 rounded-lg bg-indigo-600/10 border border-indigo-500/20 flex items-center justify-center text-indigo-400">
                  <ShieldCheck className="w-4 h-4" />
                </div>
                <div>
                  <h2 className="text-sm font-semibold text-white">Roles and permissions</h2>
                  <p className="text-xs text-slate-400 mt-0.5">
                    Matrix of actions and capabilities allowed for each workspace role.
                  </p>
                </div>
              </div>
              <ChevronDown
                className={`w-4 h-4 text-slate-400 transition-transform duration-200 ${
                  isRolesMatrixOpen ? 'rotate-180' : ''
                }`}
              />
            </button>

            {isRolesMatrixOpen && (
              <div className="px-6 pb-6 pt-2 border-t border-slate-800/60 overflow-x-auto">
                <table className="w-full text-left text-xs text-slate-300">
                  <thead>
                    <tr className="border-b border-slate-800 text-slate-400 font-semibold">
                      <th className="py-2.5 pr-4">Action / Resource</th>
                      <th className="py-2.5 px-3 text-amber-400">Owner</th>
                      <th className="py-2.5 px-3 text-indigo-400">Admin</th>
                      <th className="py-2.5 px-3 text-emerald-400">Member</th>
                      <th className="py-2.5 px-3 text-slate-400">Viewer</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/60 text-[11px]">
                    <tr>
                      <td className="py-2.5 pr-4 text-white font-medium">View all (projects, tasks, docs, APIs, files)</td>
                      <td className="py-2.5 px-3 text-emerald-400 font-medium">✓</td>
                      <td className="py-2.5 px-3 text-emerald-400 font-medium">✓</td>
                      <td className="py-2.5 px-3 text-emerald-400 font-medium">✓</td>
                      <td className="py-2.5 px-3 text-emerald-400 font-medium">✓</td>
                    </tr>
                    <tr>
                      <td className="py-2.5 pr-4 text-white font-medium">Create / Edit / Delete tasks, docs, API requests</td>
                      <td className="py-2.5 px-3 text-emerald-400 font-medium">✓</td>
                      <td className="py-2.5 px-3 text-emerald-400 font-medium">✓</td>
                      <td className="py-2.5 px-3 text-emerald-400 font-medium">✓</td>
                      <td className="py-2.5 px-3 text-slate-500">—</td>
                    </tr>
                    <tr>
                      <td className="py-2.5 pr-4 text-white font-medium">Assign tasks</td>
                      <td className="py-2.5 px-3 text-emerald-400 font-medium">✓</td>
                      <td className="py-2.5 px-3 text-emerald-400 font-medium">✓</td>
                      <td className="py-2.5 px-3 text-emerald-400 font-medium">✓</td>
                      <td className="py-2.5 px-3 text-slate-500">—</td>
                    </tr>
                    <tr>
                      <td className="py-2.5 pr-4 text-white font-medium">Upload files</td>
                      <td className="py-2.5 px-3 text-emerald-400 font-medium">✓</td>
                      <td className="py-2.5 px-3 text-emerald-400 font-medium">✓</td>
                      <td className="py-2.5 px-3 text-emerald-400 font-medium">✓</td>
                      <td className="py-2.5 px-3 text-slate-500">—</td>
                    </tr>
                    <tr>
                      <td className="py-2.5 pr-4 text-white font-medium">Delete files</td>
                      <td className="py-2.5 px-3 text-amber-300">Any file</td>
                      <td className="py-2.5 px-3 text-amber-300">Any file</td>
                      <td className="py-2.5 px-3 text-slate-300">Own uploads only</td>
                      <td className="py-2.5 px-3 text-slate-500">—</td>
                    </tr>
                    <tr>
                      <td className="py-2.5 pr-4 text-white font-medium">Project delete</td>
                      <td className="py-2.5 px-3 text-emerald-400 font-medium">✓</td>
                      <td className="py-2.5 px-3 text-emerald-400 font-medium">✓</td>
                      <td className="py-2.5 px-3 text-slate-500">—</td>
                      <td className="py-2.5 px-3 text-slate-500">—</td>
                    </tr>
                    <tr>
                      <td className="py-2.5 pr-4 text-white font-medium">Workspace rename</td>
                      <td className="py-2.5 px-3 text-emerald-400 font-medium">✓</td>
                      <td className="py-2.5 px-3 text-emerald-400 font-medium">✓</td>
                      <td className="py-2.5 px-3 text-slate-500">—</td>
                      <td className="py-2.5 px-3 text-slate-500">—</td>
                    </tr>
                    <tr>
                      <td className="py-2.5 pr-4 text-white font-medium">Workspace delete</td>
                      <td className="py-2.5 px-3 text-emerald-400 font-medium">✓</td>
                      <td className="py-2.5 px-3 text-slate-500">—</td>
                      <td className="py-2.5 px-3 text-slate-500">—</td>
                      <td className="py-2.5 px-3 text-slate-500">—</td>
                    </tr>
                    <tr>
                      <td className="py-2.5 pr-4 text-white font-medium">Invite members</td>
                      <td className="py-2.5 px-3 text-slate-300">Admin, Member, Viewer</td>
                      <td className="py-2.5 px-3 text-slate-300">Member, Viewer</td>
                      <td className="py-2.5 px-3 text-slate-500">—</td>
                      <td className="py-2.5 px-3 text-slate-500">—</td>
                    </tr>
                    <tr>
                      <td className="py-2.5 pr-4 text-white font-medium">Role changes & member removal</td>
                      <td className="py-2.5 px-3 text-slate-300">Any member</td>
                      <td className="py-2.5 px-3 text-slate-300">Member, Viewer</td>
                      <td className="py-2.5 px-3 text-slate-500">—</td>
                      <td className="py-2.5 px-3 text-slate-500">—</td>
                    </tr>
                  </tbody>
                </table>
              </div>
            )}
          </div>

          {/* Danger Zone (OWNER only) */}
          {isOwner && (
            <div className="p-6 rounded-2xl bg-rose-950/10 border border-rose-500/20 space-y-4">
              <div className="flex items-center gap-3">
                <div className="w-8 h-8 rounded-lg bg-rose-500/10 border border-rose-500/20 flex items-center justify-center text-rose-400">
                  <ShieldAlert className="w-4 h-4" />
                </div>
                <div>
                  <h2 className="text-sm font-semibold text-rose-400">Danger Zone</h2>
                  <p className="text-xs text-slate-400 mt-0.5">
                    Permanently delete this workspace and all associated projects, tasks, docs, and files.
                  </p>
                </div>
              </div>

              <div className="pt-2 flex justify-start">
                <button
                  type="button"
                  onClick={() => {
                    setDeleteConfirmationInput('');
                    setIsDeleteModalOpen(true);
                  }}
                  className="px-4 py-2 text-xs font-medium text-rose-400 hover:text-white bg-rose-500/10 hover:bg-rose-600 border border-rose-500/30 rounded-xl transition-colors cursor-pointer"
                >
                  Delete Workspace
                </button>
              </div>
            </div>
          )}
        </div>
      )}

      {/* Tab: Members List */}
      {activeTab === 'members' && (
        <div className="space-y-4">
          {/* Search bar */}
          <div className="flex items-center justify-between gap-4">
            <div className="relative flex-1 max-w-sm">
              <Search className="w-3.5 h-3.5 absolute left-3 top-1/2 -translate-y-1/2 text-slate-500" />
              <input
                type="text"
                placeholder="Search by name, email, or role..."
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                className="w-full pl-9 pr-3 py-2 text-xs rounded-xl bg-[#0c101c] border border-slate-800 text-white placeholder-slate-500 focus:outline-none focus:border-indigo-500 transition-colors"
              />
            </div>
            <div className="text-xs text-slate-400">
              Showing <span className="font-semibold text-white">{filteredMembers.length}</span> member{filteredMembers.length === 1 ? '' : 's'}
            </div>

            
            <button
              type="button"
              onClick={fetchMembers}
              className="text-xs text-indigo-400 hover:text-indigo-300 transition-colors cursor-pointer"
            >
              Refresh
            </button>
          </div>

          {/* Members Table */}
          <div className="bg-[#0c101c] border border-slate-800/80 rounded-2xl overflow-hidden shadow-xl">
            {isLoadingMembers ? (
              <div className="py-12 flex flex-col items-center justify-center text-slate-400 gap-2">
                <Loader2 className="w-6 h-6 animate-spin text-indigo-500" />
                <span className="text-xs">Loading members...</span>
              </div>
            ) : filteredMembers.length === 0 ? (
              <div className="py-12 text-center text-slate-400 text-xs">
                {searchQuery ? 'No members match your search.' : 'No members found in this workspace.'}
              </div>
            ) : (
              <div className="divide-y divide-slate-800/80">
                {filteredMembers.map((member) => {
                  const isCurrentLoggedUser = member.user.id === user?.id;
                  const isMemberOwner = member.role === 'OWNER';
                  const isMemberAdmin = member.role === 'ADMIN';

                  // Permissions to change role
                  const canEditThisRole =
                    !isMemberOwner &&
                    ((isOwner && member.user.id !== user?.id) ||
                      (isAdmin && !isMemberAdmin && !isMemberOwner && member.user.id !== user?.id));

                  // Permissions to remove
                  const canRemoveThisMember =
                    !isMemberOwner &&
                    ((isOwner && member.user.id !== user?.id) ||
                      (isAdmin && !isMemberAdmin && !isMemberOwner && member.user.id !== user?.id));

                  const userInitial = member.user.name
                    ? member.user.name.charAt(0).toUpperCase()
                    : member.user.email.charAt(0).toUpperCase();

                  return (
                    <div
                      key={member.id}
                      className="px-6 py-4 flex flex-col sm:flex-row sm:items-center justify-between gap-4 hover:bg-slate-900/30 transition-colors"
                    >
                      {/* User Info */}
                      <div className="flex items-center gap-3.5 min-w-0">
                        <div className="w-9 h-9 rounded-full bg-gradient-to-tr from-indigo-600 to-violet-500 text-white font-semibold text-xs flex items-center justify-center shrink-0 shadow-sm">
                          {userInitial}
                        </div>
                        <div className="flex flex-col min-w-0">
                          <div className="flex items-center gap-2">
                            <span className="text-xs font-semibold text-white truncate">
                              {member.user.name || 'Team Member'}
                            </span>
                            {isCurrentLoggedUser && (
                              <span className="px-1.5 py-0.5 rounded text-[10px] font-medium bg-indigo-500/20 text-indigo-300 border border-indigo-500/30">
                                You
                              </span>
                            )}
                          </div>
                          <span className="text-[11px] text-slate-400 truncate">
                            {member.user.email}
                          </span>
                        </div>
                      </div>

                      {/* Role and Actions */}
                      <div className="flex items-center gap-3 self-end sm:self-center">
                        {canEditThisRole ? (
                          <div className="relative">
                            <select
                              value={member.role}
                              disabled={isUpdatingRoleId === member.id}
                              onChange={(e) =>
                                handleRoleChange(member, e.target.value as WorkspaceRole)
                              }
                              className="px-2.5 py-1 text-xs font-medium rounded-lg bg-slate-900 border border-slate-700 text-white focus:outline-none focus:border-indigo-500 cursor-pointer disabled:opacity-60"
                            >
                              {isOwner && <option value="ADMIN">Admin</option>}
                              <option value="MEMBER">Member</option>
                              <option value="VIEWER">Viewer</option>
                            </select>
                          </div>
                        ) : (
                          <div>{getRoleBadge(member.role)}</div>
                        )}

                        {/* Remove Button */}
                        {canRemoveThisMember ? (
                          <button
                            type="button"
                            title="Remove Member"
                            onClick={() => setMemberToRemove(member)}
                            disabled={isRemovingMemberId === member.id}
                            className="p-1.5 text-slate-400 hover:text-rose-400 hover:bg-rose-500/10 rounded-lg border border-transparent hover:border-rose-500/20 transition-colors cursor-pointer disabled:opacity-50"
                          >
                            <Trash2 className="w-3.5 h-3.5" />
                          </button>
                        ) : (
                          <div className="w-7 h-7" /> // placeholder spacing
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </div>
      )}

      {/* Tab: Workspace Sent Invitations */}
      {activeTab === 'invitations' && canManageMembers && (
        <div className="space-y-4">
          <div className="flex items-center justify-between">
            <h3 className="text-xs font-semibold text-slate-300 uppercase tracking-wider">
              Pending & Past Invitations
            </h3>
            <button
              type="button"
              onClick={fetchInvitations}
              className="text-xs text-indigo-400 hover:text-indigo-300 transition-colors cursor-pointer"
            >
              Refresh
            </button>
          </div>

          <div className="bg-[#0c101c] border border-slate-800/80 rounded-2xl overflow-hidden shadow-xl">
            {isLoadingInvitations ? (
              <div className="py-12 flex flex-col items-center justify-center text-slate-400 gap-2">
                <Loader2 className="w-6 h-6 animate-spin text-indigo-500" />
                <span className="text-xs">Loading invitations...</span>
              </div>
            ) : workspaceInvitations.length === 0 ? (
              <div className="py-12 text-center text-slate-400 text-xs">
                No invitations have been sent yet. Click &quot;Invite Member&quot; to add team members.
              </div>
            ) : (
              <div className="divide-y divide-slate-800/80">
                {workspaceInvitations.map((inv) => {
                  const isPending = inv.status === 'PENDING';
                  return (
                    <div
                      key={inv.id}
                      className="px-6 py-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3 text-xs"
                    >
                      <div className="flex items-center gap-3">
                        <div className="w-8 h-8 rounded-lg bg-indigo-600/10 border border-indigo-500/20 flex items-center justify-center text-indigo-400 shrink-0">
                          <Mail className="w-3.5 h-3.5" />
                        </div>
                        <div className="flex flex-col min-w-0">
                          <span className="font-semibold text-white truncate">
                            {inv.email}
                          </span>
                          <span className="text-[11px] text-slate-400">
                            Invited as <span className="text-indigo-300 font-medium">{inv.role}</span> by{' '}
                            {inv.invited_by?.name || inv.invited_by?.email || 'Admin'}
                          </span>
                        </div>
                      </div>

                      <div className="flex items-center gap-3 self-end sm:self-center">
                        <span
                          className={`px-2 py-0.5 rounded text-[10px] font-semibold uppercase tracking-wider ${
                            inv.status === 'PENDING'
                              ? 'bg-amber-500/10 text-amber-400 border border-amber-500/20'
                              : inv.status === 'ACCEPTED'
                              ? 'bg-emerald-500/10 text-emerald-400 border border-emerald-500/20'
                              : inv.status === 'REJECTED'
                              ? 'bg-rose-500/10 text-rose-400 border border-rose-500/20'
                              : 'bg-slate-500/10 text-slate-400 border border-slate-500/20'
                          }`}
                        >
                          {inv.status}
                        </span>

                        <span className="text-[11px] text-slate-500 flex items-center gap-1">
                          <Clock className="w-3 h-3" />
                          {new Date(inv.created_at).toLocaleDateString()}
                        </span>

                        {isPending && (
                          <button
                            type="button"
                            onClick={() => handleCancelInvitation(inv.id)}
                            className="p-1.5 text-slate-400 hover:text-rose-400 hover:bg-rose-500/10 rounded-lg transition-colors cursor-pointer"
                            title="Cancel Invitation"
                          >
                            <X className="w-3.5 h-3.5" />
                          </button>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </div>
      )}

      {/* Confirmation Modal for Removing Member */}
      {memberToRemove && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/60 backdrop-blur-sm animate-in fade-in duration-150">
          <div className="w-full max-w-sm bg-[#111625] border border-slate-800 rounded-2xl p-6 space-y-4 shadow-2xl">
            <div className="flex items-center gap-3 text-rose-400">
              <div className="w-8 h-8 rounded-lg bg-rose-500/10 border border-rose-500/20 flex items-center justify-center">
                <ShieldAlert className="w-4 h-4" />
              </div>
              <h3 className="text-sm font-semibold text-white">Remove Team Member</h3>
            </div>
            <p className="text-xs text-slate-300 leading-relaxed">
              Are you sure you want to remove{' '}
              <span className="font-semibold text-white">
                {memberToRemove.user.name || memberToRemove.user.email}
              </span>{' '}
              from <span className="font-semibold text-indigo-400">{currentWorkspace.name}</span>?
              They will lose access to all projects and tasks in this workspace.
            </p>
            <div className="flex items-center justify-end gap-3 pt-2">
              <button
                type="button"
                onClick={() => setMemberToRemove(null)}
                className="px-3.5 py-1.5 text-xs font-medium text-slate-300 hover:text-white bg-slate-800/80 hover:bg-slate-800 rounded-xl transition-colors cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={handleConfirmRemoveMember}
                disabled={Boolean(isRemovingMemberId)}
                className="px-3.5 py-1.5 text-xs font-medium text-white bg-rose-600 hover:bg-rose-500 rounded-xl transition-colors cursor-pointer disabled:opacity-50"
              >
                {isRemovingMemberId ? 'Removing...' : 'Remove Member'}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Delete Workspace Confirmation Modal (OWNER only) */}
      {isDeleteModalOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/60 backdrop-blur-sm animate-in fade-in duration-150">
          <div className="w-full max-w-md bg-[#111625] border border-rose-500/30 rounded-2xl p-6 space-y-4 shadow-2xl">
            <div className="flex items-center gap-3 text-rose-400">
              <div className="w-9 h-9 rounded-lg bg-rose-500/10 border border-rose-500/20 flex items-center justify-center">
                <AlertCircle className="w-5 h-5" />
              </div>
              <div>
                <h3 className="text-sm font-semibold text-white">Delete Workspace</h3>
                <p className="text-xs text-rose-300">This action cannot be undone</p>
              </div>
            </div>

            <p className="text-xs text-slate-300 leading-relaxed">
              This will permanently delete the workspace{' '}
              <span className="font-semibold text-white">{currentWorkspace.name}</span>, including all its
              projects, tasks, docs, and files.
            </p>

            <div className="space-y-1.5">
              <label className="block text-[11px] font-medium text-slate-400">
                Type <span className="font-semibold text-white font-mono">{currentWorkspace.name}</span> to confirm:
              </label>
              <input
                type="text"
                value={deleteConfirmationInput}
                onChange={(e) => setDeleteConfirmationInput(e.target.value)}
                placeholder={currentWorkspace.name}
                className="w-full px-3 py-2 text-xs rounded-xl bg-slate-900 border border-slate-700 text-white placeholder-slate-600 focus:outline-none focus:border-rose-500 transition-colors"
              />
            </div>

            <div className="flex items-center justify-end gap-3 pt-2">
              <button
                type="button"
                onClick={() => {
                  setIsDeleteModalOpen(false);
                  setDeleteConfirmationInput('');
                }}
                disabled={isDeletingWorkspace}
                className="px-3.5 py-1.5 text-xs font-medium text-slate-300 hover:text-white bg-slate-800/80 hover:bg-slate-800 rounded-xl transition-colors cursor-pointer disabled:opacity-50"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={handleDeleteWorkspace}
                disabled={
                  isDeletingWorkspace ||
                  deleteConfirmationInput.trim() !== currentWorkspace.name.trim()
                }
                className="inline-flex items-center gap-1.5 px-3.5 py-1.5 text-xs font-medium text-white bg-rose-600 hover:bg-rose-500 rounded-xl transition-colors cursor-pointer disabled:opacity-50"
              >
                {isDeletingWorkspace && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                <span>Delete Workspace</span>
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Invite Member Modal */}
      <InviteMemberModal
        isOpen={isInviteModalOpen}
        workspaceId={currentWorkspace.id}
        isOwner={isOwner}
        onClose={() => setIsInviteModalOpen(false)}
        onSuccess={() => {
          fetchInvitations();
          setSuccessMessage('Invitation sent successfully!');
          setTimeout(() => setSuccessMessage(null), 4000);
        }}
      />
    </div>
  );
};
