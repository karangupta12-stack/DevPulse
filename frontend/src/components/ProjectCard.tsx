import React, { useState } from 'react';
import {
  FolderKanban,
  Calendar,
  MoreVertical,
  Pencil,
  Trash2,
  Loader2,
} from 'lucide-react';
import type { Project } from '../types/workspace';

interface ProjectCardProps {
  project: Project;
  canManage: boolean;
  onEdit: (project: Project) => void;
  onDelete: (project: Project) => Promise<void>;
  onOpen?: (project: Project) => void;
}

export const ProjectCard: React.FC<ProjectCardProps> = ({
  project,
  canManage,
  onEdit,
  onDelete,
  onOpen,
}) => {
  const [isMenuOpen, setIsMenuOpen] = useState(false);
  const [isDeleting, setIsDeleting] = useState(false);

  const formattedDate = new Date(project.created_at).toLocaleDateString(
    undefined,
    {
      month: 'short',
      day: 'numeric',
      year: 'numeric',
    }
  );

  const handleDelete = async () => {
    setIsMenuOpen(false);
    if (!window.confirm(`Are you sure you want to delete "${project.name}"?`)) {
      return;
    }
    setIsDeleting(true);
    try {
      await onDelete(project);
    } finally {
      setIsDeleting(false);
    }
  };

  return (
    <div
      id={`project-card-${project.id}`}
      onClick={() => onOpen?.(project)}
      className="p-5 rounded-2xl bg-[#111625] border border-slate-800/80 hover:border-indigo-500/40 hover:bg-[#131929] transition-all flex flex-col justify-between group relative cursor-pointer"
    >

      <div>
        <div className="flex items-start justify-between gap-3 mb-3">
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="w-8 h-8 rounded-xl bg-indigo-600/15 border border-indigo-500/25 flex items-center justify-center text-indigo-400 shrink-0">
              <FolderKanban className="w-4 h-4" />
            </div>
            <h4 className="text-sm font-semibold text-white truncate">
              {project.name}
            </h4>
          </div>

          {/* Context Actions Menu */}
          {canManage && <div className="relative" onClick={(e) => e.stopPropagation()}>
            <button
              type="button"
              id={`project-menu-btn-${project.id}`}
              onClick={(e) => {
                e.stopPropagation();
                setIsMenuOpen(!isMenuOpen);
              }}
              disabled={isDeleting}
              className="p-1 rounded-lg text-slate-400 hover:text-white hover:bg-slate-800/60 transition-colors"
            >
              {isDeleting ? (
                <Loader2 className="w-4 h-4 animate-spin text-indigo-400" />
              ) : (
                <MoreVertical className="w-4 h-4" />
              )}
            </button>

            {isMenuOpen && (
              <div className="absolute right-0 mt-1 w-32 rounded-xl bg-[#0c101c] border border-slate-700/80 shadow-xl py-1 z-20 animate-in fade-in zoom-in-95 duration-100">
                <button
                  type="button"
                  id={`project-open-btn-${project.id}`}
                  onClick={() => {
                    setIsMenuOpen(false);
                    onOpen?.(project);
                  }}
                  className="w-full flex items-center gap-2 px-3 py-1.5 text-xs text-indigo-400 hover:text-indigo-300 hover:bg-indigo-600/10 transition-colors text-left"
                >
                  <FolderKanban className="w-3.5 h-3.5" />
                  <span>Open Board</span>
                </button>
                <button
                  type="button"
                  id={`project-edit-btn-${project.id}`}
                  onClick={() => {
                    setIsMenuOpen(false);
                    onEdit(project);
                  }}
                  className="w-full flex items-center gap-2 px-3 py-1.5 text-xs text-slate-300 hover:text-white hover:bg-slate-800/80 transition-colors text-left"
                >
                  <Pencil className="w-3.5 h-3.5" />
                  <span>Edit</span>
                </button>
                <button
                  type="button"
                  id={`project-delete-btn-${project.id}`}
                  onClick={handleDelete}
                  className="w-full flex items-center gap-2 px-3 py-1.5 text-xs text-rose-400 hover:text-rose-300 hover:bg-rose-500/10 transition-colors text-left"
                >
                  <Trash2 className="w-3.5 h-3.5" />
                  <span>Delete</span>
                </button>
              </div>
            )}
          </div>}
        </div>

        <p className="text-xs text-slate-400 line-clamp-2 min-h-[32px] leading-relaxed mb-4">
          {project.description || (
            <span className="italic text-slate-600">No description provided</span>
          )}
        </p>
      </div>

      <div className="pt-3 border-t border-slate-800/60 flex items-center justify-between text-[11px] text-slate-500">
        <div className="flex items-center gap-1.5">
          <Calendar className="w-3 h-3 text-slate-600" />
          <span>{formattedDate}</span>
        </div>
        <span className="font-mono text-[10px] text-indigo-400/80 bg-indigo-500/10 px-2 py-0.5 rounded-md border border-indigo-500/20">
          ACTIVE
        </span>
      </div>
    </div>
  );
};
