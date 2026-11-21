import React, { useState, useRef, useEffect } from 'react';
import {
  Building2,
  ChevronDown,
  Check,
  Plus,
  Layers,
} from 'lucide-react';
import { useWorkspace } from '../context/WorkspaceContext';
import { CreateWorkspaceModal } from './CreateWorkspaceModal';

export const WorkspaceSwitcher: React.FC = () => {
  const {
    workspaces,
    currentWorkspace,
    switchWorkspace,
  } = useWorkspace();
  const canCreateWorkspace = true;
  const [isOpen, setIsOpen] = useState(false);
  const [isCreateModalOpen, setIsCreateModalOpen] = useState(false);
  const dropdownRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const handleClickOutside = (event: MouseEvent) => {
      if (
        dropdownRef.current &&
        !dropdownRef.current.contains(event.target as Node)
      ) {
        setIsOpen(false);
      }
    };
    document.addEventListener('mousedown', handleClickOutside);
    return () => document.removeEventListener('mousedown', handleClickOutside);
  }, []);

  return (
    <>
      <div className="relative" ref={dropdownRef}>
        <button
          type="button"
          id="workspace-switcher-button"
          onClick={() => setIsOpen(!isOpen)}
          className="flex items-center gap-2.5 px-3 py-1.5 rounded-xl bg-slate-850 border border-slate-800 hover:border-slate-700 hover:bg-slate-800/80 transition-all text-left cursor-pointer group"
        >
          <div className="w-6 h-6 rounded-lg bg-indigo-600/20 border border-indigo-500/30 flex items-center justify-center text-indigo-400 group-hover:border-indigo-500/50">
            <Building2 className="w-3.5 h-3.5" />
          </div>
          <div className="flex flex-col min-w-0 pr-1">
            <span className="text-xs font-semibold text-white truncate max-w-[140px]">
              {currentWorkspace ? currentWorkspace.name : 'Select Workspace'}
            </span>
            {currentWorkspace && (
              <span className="text-[10px] text-slate-400 font-mono truncate max-w-[140px]">
                /{currentWorkspace.slug}
              </span>
            )}
          </div>
          <ChevronDown
            className={`w-3.5 h-3.5 text-slate-400 transition-transform ${
              isOpen ? 'rotate-180 text-white' : ''
            }`}
          />
        </button>

        {isOpen && (
          <div className="absolute left-0 mt-2 w-64 rounded-2xl bg-[#111625] border border-slate-800 shadow-2xl py-2 z-50 animate-in fade-in zoom-in-95 duration-150">
            <div className="px-3 py-1.5 text-[10px] font-semibold text-slate-400 tracking-wider uppercase flex items-center gap-1.5">
              <Layers className="w-3 h-3 text-slate-500" />
              <span>Workspaces</span>
            </div>

            <div className="max-h-56 overflow-y-auto px-1.5 py-1 space-y-0.5">
              {workspaces.length === 0 ? (
                <div className="px-3 py-3 text-xs text-slate-400 text-center">
                  No workspaces found
                </div>
              ) : (
                workspaces.map((ws) => {
                  const isSelected = currentWorkspace?.id === ws.id;
                  return (
                    <button
                      key={ws.id}
                      type="button"
                      id={`workspace-item-${ws.id}`}
                      onClick={() => {
                        switchWorkspace(ws.id);
                        setIsOpen(false);
                      }}
                      className={`w-full flex items-center justify-between px-3 py-2 rounded-xl text-xs transition-colors text-left cursor-pointer ${
                        isSelected
                          ? 'bg-indigo-600/15 text-indigo-300 font-medium border border-indigo-500/20'
                          : 'text-slate-300 hover:text-white hover:bg-slate-800/60'
                      }`}
                    >
                      <div className="flex flex-col min-w-0 pr-2">
                        <span className="truncate">{ws.name}</span>
                        <span className="text-[10px] text-slate-500 font-mono truncate">
                          /{ws.slug}
                        </span>
                      </div>
                      {isSelected && (
                        <Check className="w-3.5 h-3.5 text-indigo-400 shrink-0" />
                      )}
                    </button>
                  );
                })
              )}
            </div>

            {canCreateWorkspace && <div className="pt-1.5 mt-1.5 border-t border-slate-800/80 px-1.5">
              <button
                type="button"
                id="workspace-switcher-create-button"
                onClick={() => {
                  setIsOpen(false);
                  setIsCreateModalOpen(true);
                }}
                className="w-full flex items-center gap-2 px-3 py-2 text-xs font-medium text-indigo-400 hover:text-indigo-300 hover:bg-indigo-600/10 rounded-xl transition-colors text-left cursor-pointer"
              >
                <Plus className="w-3.5 h-3.5" />
                <span>Create New Workspace</span>
              </button>
            </div>}
          </div>
        )}
      </div>

      {canCreateWorkspace && <CreateWorkspaceModal
        isOpen={isCreateModalOpen}
        onClose={() => setIsCreateModalOpen(false)}
      />}
    </>
  );
};
