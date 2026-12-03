import React, { useState } from 'react';
import {
  Calendar,
  CheckCircle2,
  MoreVertical,
  Pencil,
  Trash2,
  Loader2,
  Clock,
  Eye,
  GitPullRequest,
} from 'lucide-react';
import type { Task, TaskPriority } from '../types/task';
import { formatCompletedDate, formatTaskNumber } from '../utils/taskDisplay';

interface TaskCardProps {
  task: Task;
  canManage: boolean;
  onEdit: (task: Task) => void;
  onView: (task: Task) => void;
  onDelete: (task: Task) => Promise<void>;
  onDragStart?: (e: React.DragEvent, task: Task) => void;
}

const priorityConfig: Record<
  TaskPriority,
  { label: string; badgeClass: string }
> = {
  URGENT: {
    label: 'Urgent',
    badgeClass: 'bg-rose-500/10 text-rose-400 border-rose-500/20',
  },
  HIGH: {
    label: 'High',
    badgeClass: 'bg-amber-500/10 text-amber-400 border-amber-500/20',
  },
  MEDIUM: {
    label: 'Medium',
    badgeClass: 'bg-indigo-500/10 text-indigo-400 border-indigo-500/20',
  },
  LOW: {
    label: 'Low',
    badgeClass: 'bg-slate-700/30 text-slate-400 border-slate-700/50',
  },
};

export const TaskCard: React.FC<TaskCardProps> = ({
  task,
  canManage,
  onEdit,
  onView,
  onDelete,
  onDragStart,
}) => {
  const [isMenuOpen, setIsMenuOpen] = useState(false);
  const [isDeleting, setIsDeleting] = useState(false);

  const priorityInfo = priorityConfig[task.priority] || priorityConfig.MEDIUM;
  const pullRequestCount = task.linked_pull_request_count ?? 0;

  const handleDelete = async (e: React.MouseEvent) => {
    e.stopPropagation();
    setIsMenuOpen(false);
    if (!window.confirm(`Are you sure you want to delete "${task.title}"?`)) {
      return;
    }
    setIsDeleting(true);
    try {
      await onDelete(task);
    } finally {
      setIsDeleting(false);
    }
  };

  const handleDragStart = (e: React.DragEvent) => {
    e.dataTransfer.setData('text/plain', task.id);
    e.dataTransfer.effectAllowed = 'move';
    if (onDragStart) {
      onDragStart(e, task);
    }
  };

  const formattedDueDate = task.due_date
    ? new Date(task.due_date).toLocaleDateString(undefined, {
        month: 'short',
        day: 'numeric',
      })
    : null;
  const formattedCompletedDate =
    task.status === 'DONE'
      ? formatCompletedDate(task.completed_at)
      : null;

  return (
    <div
      id={`task-card-${task.id}`}
      draggable={canManage && !isDeleting}
      onDragStart={handleDragStart}
      className={`p-3.5 rounded-xl bg-[#131929] border border-slate-800/80 hover:border-slate-700/90 shadow-sm transition-all duration-150 ${
        canManage ? 'cursor-grab active:cursor-grabbing' : 'cursor-default'
      } select-none group relative ${
        isDeleting ? 'opacity-50 pointer-events-none' : ''
      }`}
    >
      <div className="flex items-start justify-between gap-2 mb-1.5">
        <div className="flex items-center gap-1.5">
          <span className="text-[10px] font-mono text-slate-500">
            {formatTaskNumber(task.number)}
          </span>
          <span
            className={`px-2 py-0.5 text-[10px] font-medium rounded-md border ${priorityInfo.badgeClass}`}
          >
            {priorityInfo.label}
          </span>
        </div>

        <div className="flex items-center gap-1">
          <button
            type="button"
            id={`task-view-btn-${task.id}`}
            onClick={(event) => {
              event.stopPropagation();
              onView(task);
            }}
            className="rounded-md p-1 text-slate-500 transition-colors hover:bg-slate-800/60 hover:text-slate-300"
            title="View task details"
            aria-label={`View ${formatTaskNumber(task.number)} details`}
          >
            <Eye className="h-3.5 w-3.5" />
          </button>
        {canManage && <div className="relative">
          <button
            type="button"
            id={`task-menu-btn-${task.id}`}
            onClick={(e) => {
              e.stopPropagation();
              setIsMenuOpen(!isMenuOpen);
            }}
            disabled={isDeleting}
            className="p-1 rounded-md text-slate-500 hover:text-slate-300 hover:bg-slate-800/60 transition-colors"
          >
            {isDeleting ? (
              <Loader2 className="w-3.5 h-3.5 animate-spin text-indigo-400" />
            ) : (
              <MoreVertical className="w-3.5 h-3.5" />
            )}
          </button>

          {isMenuOpen && (
            <div
              className="absolute right-0 mt-1 w-28 rounded-xl bg-[#0c101c] border border-slate-700/90 shadow-xl py-1 z-30 animate-in fade-in zoom-in-95 duration-100"
              onClick={(e) => e.stopPropagation()}
            >
              <button
                type="button"
                id={`task-edit-btn-${task.id}`}
                onClick={(e) => {
                  e.stopPropagation();
                  setIsMenuOpen(false);
                  onEdit(task);
                }}
                className="w-full flex items-center gap-2 px-3 py-1.5 text-xs text-slate-300 hover:text-white hover:bg-slate-800/80 transition-colors text-left"
              >
                <Pencil className="w-3 h-3" />
                <span>Edit</span>
              </button>
              <button
                type="button"
                id={`task-delete-btn-${task.id}`}
                onClick={handleDelete}
                className="w-full flex items-center gap-2 px-3 py-1.5 text-xs text-rose-400 hover:text-rose-300 hover:bg-rose-500/10 transition-colors text-left"
              >
                <Trash2 className="w-3 h-3" />
                <span>Delete</span>
              </button>
            </div>
          )}
        </div>}
        </div>
      </div>

      <h5 className="text-xs font-semibold text-white leading-snug mb-1">
        {task.title}
      </h5>

      {task.description && (
        <p className="text-[11px] text-slate-400 line-clamp-2 leading-relaxed mb-3">
          {task.description}
        </p>
      )}

      {formattedCompletedDate && (
        <div className="mb-2 flex items-center gap-1 text-[10px] text-emerald-400/80">
          <CheckCircle2 className="w-3 h-3" />
          <span>Completed {formattedCompletedDate}</span>
        </div>
      )}

      <div className="mb-2">
        <span
          title={
            pullRequestCount > 0
              ? `${pullRequestCount} linked pull request${pullRequestCount === 1 ? '' : 's'}`
              : 'No linked pull requests'
          }
          className={`inline-flex items-center gap-1 rounded-md border px-1.5 py-0.5 text-[10px] ${
            pullRequestCount > 0
              ? 'border-indigo-500/20 bg-indigo-500/10 text-indigo-300'
              : 'border-slate-800 bg-slate-900/50 text-slate-500'
          }`}
        >
          <GitPullRequest className="h-3 w-3" />
          <span>
            {pullRequestCount > 0
              ? `${pullRequestCount} PR${pullRequestCount === 1 ? '' : 's'} linked`
              : 'No PRs'}
          </span>
        </span>
      </div>

      <div className="pt-2 border-t border-slate-800/60 flex items-center justify-between text-[10px] text-slate-500">
        <div className="flex items-center gap-1.5">
          {formattedDueDate ? (
            <div className="flex items-center gap-1 text-slate-400">
              <Calendar className="w-3 h-3 text-slate-500" />
              <span>{formattedDueDate}</span>
            </div>
          ) : (
            <div className="flex items-center gap-1 text-slate-600">
              <Clock className="w-3 h-3" />
              <span>No due date</span>
            </div>
          )}
        </div>

        {task.assignee_detail ? (
          <div
            title={`Assigned to ${task.assignee_detail.name}`}
            className="flex min-w-0 items-center gap-1.5 text-slate-300"
          >
            <span className="w-5 h-5 shrink-0 rounded-full bg-indigo-600/30 border border-indigo-500/40 text-[9px] font-semibold text-indigo-300 flex items-center justify-center">
              {task.assignee_detail.name.charAt(0).toUpperCase()}
            </span>
            <span className="max-w-24 truncate">
              {task.assignee_detail.name}
            </span>
          </div>
        ) : (
          <span className="text-slate-600">Unassigned</span>
        )}
      </div>
    </div>
  );
};
