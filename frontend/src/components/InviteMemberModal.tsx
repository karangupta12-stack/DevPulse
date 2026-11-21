import React, { useState } from 'react';
import axios from 'axios';
import { X, UserPlus, AlertCircle, Loader2, Shield } from 'lucide-react';
import type { WorkspaceRole } from '../types/membership';
import * as memberApi from '../api/members';

interface InviteMemberModalProps {
  isOpen: boolean;
  workspaceId: string;
  isOwner?: boolean;
  onClose: () => void;
  onSuccess?: () => void;
}

export const InviteMemberModal: React.FC<InviteMemberModalProps> = ({
  isOpen,
  workspaceId,
  isOwner = false,
  onClose,
  onSuccess,
}) => {
  const [email, setEmail] = useState('');
  const [role, setRole] = useState<WorkspaceRole>('MEMBER');
  const [error, setError] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);

  if (!isOpen) return null;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const cleanEmail = email.trim().toLowerCase();
    if (!cleanEmail) {
      setError('Email address is required');
      return;
    }

    setIsSubmitting(true);
    setError(null);

    try {
      await memberApi.inviteMember(workspaceId, {
        email: cleanEmail,
        role,
      });
      setEmail('');
      setRole('MEMBER');
      onClose();
      onSuccess?.();
    } catch (err: unknown) {
      let apiMsg = 'Failed to send invitation';
      if (axios.isAxiosError(err) && err.response?.data) {
        const data = err.response.data as Record<string, unknown>;
        if (Array.isArray(data.email) && typeof data.email[0] === 'string') {
          apiMsg = data.email[0];
        } else if (Array.isArray(data.role) && typeof data.role[0] === 'string') {
          apiMsg = data.role[0];
        } else if (typeof data.detail === 'string') {
          apiMsg = data.detail;
        } else if (typeof data.email === 'string') {
          apiMsg = data.email;
        }
      } else if (err instanceof Error) {
        apiMsg = err.message;
      }
      setError(apiMsg);
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/60 backdrop-blur-sm animate-in fade-in duration-200">
      <div className="w-full max-w-md bg-[#111625] border border-slate-800 rounded-2xl shadow-2xl overflow-hidden">
        {/* Modal Header */}
        <div className="px-6 py-4 border-b border-slate-800/80 flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <div className="w-8 h-8 rounded-lg bg-indigo-600/20 border border-indigo-500/30 flex items-center justify-center text-indigo-400">
              <UserPlus className="w-4 h-4" />
            </div>
            <div>
              <h3 className="text-sm font-semibold text-white">Invite Team Member</h3>
              <p className="text-[11px] text-slate-400">Send an invitation to join this workspace</p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            disabled={isSubmitting}
            className="p-1.5 text-slate-400 hover:text-white rounded-lg hover:bg-slate-800/60 transition-colors"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Modal Form */}
        <form onSubmit={handleSubmit} className="p-6 space-y-4">
          {error && (
            <div className="p-3 rounded-xl bg-rose-500/10 border border-rose-500/20 flex items-start gap-2.5 text-xs text-rose-400">
              <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
              <span>{error}</span>
            </div>
          )}

          <div className="space-y-1.5">
            <label htmlFor="invite-email-input" className="block text-xs font-medium text-slate-300">
              Email Address
            </label>
            <input
              id="invite-email-input"
              type="email"
              placeholder="colleague@example.com"
              value={email}
              onChange={(e) => {
                setEmail(e.target.value);
                if (error) setError(null);
              }}
              disabled={isSubmitting}
              autoFocus
              className="w-full px-3.5 py-2.5 rounded-xl bg-[#0c101c] border border-slate-700/80 focus:border-indigo-500 focus:ring-1 focus:ring-indigo-500 text-sm text-white placeholder-slate-500 transition-colors outline-none disabled:opacity-60"
            />
          </div>

          <div className="space-y-1.5">
            <label htmlFor="invite-role-select" className="block text-xs font-medium text-slate-300">
              Role
            </label>
            <div className="relative">
              <select
                id="invite-role-select"
                value={role}
                onChange={(e) => setRole(e.target.value as WorkspaceRole)}
                disabled={isSubmitting}
                className="w-full px-3.5 py-2.5 rounded-xl bg-[#0c101c] border border-slate-700/80 focus:border-indigo-500 focus:ring-1 focus:ring-indigo-500 text-sm text-white transition-colors outline-none disabled:opacity-60 cursor-pointer"
              >
                <option value="MEMBER">Member (Create and manage assigned tasks)</option>
                {isOwner && (
                  <option value="ADMIN">Admin (Manage members, projects, and settings)</option>
                )}
                <option value="VIEWER">Viewer (Read-only access to projects and tasks)</option>
              </select>
            </div>
          </div>

          <div className="p-3 rounded-xl bg-slate-900/50 border border-slate-800 text-[11px] text-slate-400 flex items-start gap-2">
            <Shield className="w-4 h-4 text-indigo-400 shrink-0 mt-0.5" />
            <span>
              Invitations expire automatically in 7 days. Only Owners and Admins can invite team members.
            </span>
          </div>

          <div className="pt-2 flex items-center justify-end gap-3">
            <button
              type="button"
              onClick={onClose}
              disabled={isSubmitting}
              className="px-4 py-2 text-xs font-medium text-slate-300 hover:text-white bg-slate-800/80 hover:bg-slate-800 border border-slate-700/80 rounded-xl transition-colors cursor-pointer disabled:opacity-50"
            >
              Cancel
            </button>
            <button
              type="submit"
              id="invite-member-submit-button"
              disabled={isSubmitting || !email.trim()}
              className="inline-flex items-center gap-2 px-4 py-2 text-xs font-medium text-white bg-indigo-600 hover:bg-indigo-500 border border-indigo-500/50 rounded-xl transition-colors shadow-sm shadow-indigo-600/30 cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
            >
              {isSubmitting ? (
                <>
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  <span>Sending...</span>
                </>
              ) : (
                <span>Send Invitation</span>
              )}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
};
