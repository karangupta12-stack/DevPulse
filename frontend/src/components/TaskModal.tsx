import React, { useEffect, useState } from 'react';
import { X, Loader2, AlertCircle } from 'lucide-react';
import { getWorkspaceMembers } from '../api/members';
import type { WorkspaceMember } from '../types/membership';
import type {
  Task,
  TaskStatus,
  TaskPriority,
  CreateTaskPayload,
} from '../types/task';
import { formatCompletedDate } from '../utils/taskDisplay';

interface TaskModalProps {
  isOpen: boolean;
  workspaceId: string;
  initialStatus?: TaskStatus;
  taskToEdit?: Task | null;
  onClose: () => void;
  onSubmit: (data: CreateTaskPayload) => Promise<void>;
}

export const TaskModal: React.FC<TaskModalProps> = ({
  isOpen,
  workspaceId,
  initialStatus = 'TODO',
  taskToEdit,
  onClose,
  onSubmit,
}) => {
  const [title, setTitle] = useState(taskToEdit?.title || '');
  const [description, setDescription] = useState(taskToEdit?.description || '');
  const [status, setStatus] = useState<TaskStatus>(
    taskToEdit?.status || initialStatus
  );
  const [priority, setPriority] = useState<TaskPriority>(
    taskToEdit?.priority || 'MEDIUM'
  );
  const [dueDate, setDueDate] = useState(taskToEdit?.due_date || '');
  const [assignee, setAssignee] = useState(taskToEdit?.assignee || '');
  const [members, setMembers] = useState<WorkspaceMember[]>([]);
  const [isLoadingMembers, setIsLoadingMembers] = useState(true);
  const [membersError, setMembersError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);

  useEffect(() => {
    if (!isOpen) return;

    let isMounted = true;
    getWorkspaceMembers(workspaceId)
      .then((data) => {
        if (isMounted) setMembers(data);
      })
      .catch((err: unknown) => {
        if (!isMounted) return;
        setMembersError(
          err instanceof Error ? err.message : 'Failed to load workspace members.'
        );
      })
      .finally(() => {
        if (isMounted) setIsLoadingMembers(false);
      });

    return () => {
      isMounted = false;
    };
  }, [isOpen, workspaceId]);

  if (!isOpen) return null;
  const formattedCompletedDate =
    taskToEdit?.status === 'DONE'
      ? formatCompletedDate(taskToEdit.completed_at)
      : null;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const cleanTitle = title.trim();
    if (!cleanTitle) {
      setError('Task title is required.');
      return;
    }

    setError(null);
    setIsSubmitting(true);

    try {
      await onSubmit({
        title: cleanTitle,
        description: description.trim(),
        status,
        priority,
        assignee: assignee || null,
        due_date: dueDate || null,
      });
      onClose();
    } catch (err: unknown) {
      if (err instanceof Error) {
        setError(err.message);
      } else {
        setError('Failed to save task.');
      }
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/70 backdrop-blur-sm animate-in fade-in duration-150">
      <div className="w-full max-w-lg rounded-2xl bg-[#111625] border border-slate-800 shadow-2xl p-6 relative">
        <div className="flex items-center justify-between pb-4 border-b border-slate-800/80 mb-5">
          <div>
            <div className="flex items-center gap-2">
              {taskToEdit && (
                <span className="text-xs font-mono text-slate-500">
                  #{taskToEdit.number}
                </span>
              )}
              <h3 className="text-base font-semibold text-white">
                {taskToEdit ? 'Edit Task' : 'Create New Task'}
              </h3>
            </div>
            {formattedCompletedDate && (
              <p className="mt-1 text-[11px] text-emerald-400/80">
                Completed {formattedCompletedDate}
              </p>
            )}
          </div>
          <button
            type="button"
            id="close-task-modal-btn"
            onClick={onClose}
            className="p-1 rounded-lg text-slate-400 hover:text-slate-200 hover:bg-slate-800/50 transition-colors"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {error && (
          <div className="mb-4 p-3 rounded-xl bg-rose-500/10 border border-rose-500/20 flex items-center gap-2 text-xs text-rose-400">
            <AlertCircle className="w-4 h-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <label
              htmlFor="task-title-input"
              className="block text-xs font-medium text-slate-300 mb-1.5"
            >
              Task Title <span className="text-rose-400">*</span>
            </label>
            <input
              id="task-title-input"
              type="text"
              required
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="e.g., Implement JWT refresh token rotation"
              className="w-full px-3.5 py-2.5 bg-slate-900/80 border border-slate-800 rounded-xl text-white text-xs placeholder:text-slate-500 focus:outline-none focus:border-indigo-500 transition-colors"
            />
          </div>

          <div>
            <label
              htmlFor="task-desc-input"
              className="block text-xs font-medium text-slate-300 mb-1.5"
            >
              Description
            </label>
            <textarea
              id="task-desc-input"
              rows={3}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="Provide context, acceptance criteria, or technical details..."
              className="w-full px-3.5 py-2.5 bg-slate-900/80 border border-slate-800 rounded-xl text-white text-xs placeholder:text-slate-500 focus:outline-none focus:border-indigo-500 transition-colors resize-none"
            />
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            <div>
              <label
                htmlFor="task-status-select"
                className="block text-xs font-medium text-slate-300 mb-1.5"
              >
                Status
              </label>
              <select
                id="task-status-select"
                value={status}
                onChange={(e) => setStatus(e.target.value as TaskStatus)}
                className="w-full px-3 py-2 bg-slate-900/80 border border-slate-800 rounded-xl text-white text-xs focus:outline-none focus:border-indigo-500 transition-colors"
              >
                <option value="TODO">To Do</option>
                <option value="IN_PROGRESS">In Progress</option>
                <option value="REVIEW">Review</option>
                <option value="DONE">Done</option>
              </select>
            </div>

            <div>
              <label
                htmlFor="task-priority-select"
                className="block text-xs font-medium text-slate-300 mb-1.5"
              >
                Priority
              </label>
              <select
                id="task-priority-select"
                value={priority}
                onChange={(e) => setPriority(e.target.value as TaskPriority)}
                className="w-full px-3 py-2 bg-slate-900/80 border border-slate-800 rounded-xl text-white text-xs focus:outline-none focus:border-indigo-500 transition-colors"
              >
                <option value="LOW">Low</option>
                <option value="MEDIUM">Medium</option>
                <option value="HIGH">High</option>
                <option value="URGENT">Urgent</option>
              </select>
            </div>

            <div>
              <label
                htmlFor="task-due-date-input"
                className="block text-xs font-medium text-slate-300 mb-1.5"
              >
                Due Date
              </label>
              <input
                id="task-due-date-input"
                type="date"
                value={dueDate}
                onChange={(e) => setDueDate(e.target.value)}
                className="w-full px-3 py-2 bg-slate-900/80 border border-slate-800 rounded-xl text-white text-xs focus:outline-none focus:border-indigo-500 transition-colors"
              />
            </div>
          </div>

          <div>
            <label
              htmlFor="task-assignee-select"
              className="block text-xs font-medium text-slate-300 mb-1.5"
            >
              Assignee
            </label>
            <select
              id="task-assignee-select"
              value={assignee}
              onChange={(e) => setAssignee(e.target.value)}
              disabled={isLoadingMembers}
              className="w-full px-3 py-2 bg-slate-900/80 border border-slate-800 rounded-xl text-white text-xs focus:outline-none focus:border-indigo-500 transition-colors disabled:opacity-60"
            >
              <option value="">
                {isLoadingMembers ? 'Loading members...' : 'Unassigned'}
              </option>
              {members
                .filter(
                  (member) =>
                    member.role !== 'VIEWER' ||
                    member.user.id === taskToEdit?.assignee
                )
                .map((member) => (
                  <option key={member.user.id} value={member.user.id}>
                    {member.user.name || member.user.email} (
                    {member.role.charAt(0) + member.role.slice(1).toLowerCase()}
                    )
                  </option>
                ))}
            </select>
            {membersError && (
              <p className="mt-1.5 text-xs text-rose-400" role="alert">
                {membersError}
              </p>
            )}
          </div>

          <div className="flex items-center justify-end gap-2.5 pt-4 border-t border-slate-800/80 mt-5">
            <button
              type="button"
              id="cancel-task-btn"
              onClick={onClose}
              disabled={isSubmitting}
              className="px-4 py-2 text-xs font-medium text-slate-400 hover:text-white bg-slate-800/60 hover:bg-slate-800 rounded-xl transition-colors cursor-pointer"
            >
              Cancel
            </button>
            <button
              type="submit"
              id="submit-task-btn"
              disabled={isSubmitting}
              className="inline-flex items-center gap-2 px-4 py-2 text-xs font-medium text-white bg-indigo-600 hover:bg-indigo-500 rounded-xl transition-all shadow-sm shadow-indigo-600/30 cursor-pointer disabled:opacity-60 disabled:cursor-not-allowed"
            >
              {isSubmitting && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
              <span>
                {isSubmitting
                  ? 'Saving...'
                  : taskToEdit
                  ? 'Save Changes'
                  : 'Create Task'}
              </span>
            </button>
          </div>
        </form>
      </div>
    </div>
  );
};
