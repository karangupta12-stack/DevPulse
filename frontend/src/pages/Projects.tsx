import React, { useState, useEffect } from 'react';
import axios from 'axios';
import { useLocation } from 'react-router-dom';
import {
  FolderKanban,
  Plus,
  Loader2,
  AlertCircle,
  Building2,
  Search,
} from 'lucide-react';
import { useWorkspace } from '../context/WorkspaceContext';
import { useAuth } from '../context/AuthContext';
import { AnalyticsPanel, type AnalyticsHandle } from '../components/AnalyticsPanel';
import { ProjectCard } from '../components/ProjectCard';
import { ProjectModal } from '../components/ProjectModal';
import { CreateWorkspaceModal } from '../components/CreateWorkspaceModal';
import { TaskBoard } from '../components/TaskBoard';
import type { Project } from '../types/workspace';
import * as projectApi from '../api/projects';

export const Projects: React.FC = () => {
  const location = useLocation();
  const { user } = useAuth();
  const analytics = React.useRef<AnalyticsHandle>(null);
  const [showAnalytics, setShowAnalytics] = useState(false);
  const locationState = location.state as {
    notificationProjectId?: string;
    searchProjectId?: string;
    projectTab?: 'tasks' | 'docs' | 'api' | 'files' | 'insights';
  } | null;
  const notificationProjectId = locationState?.notificationProjectId;
  const searchProjectId = locationState?.searchProjectId;
  const targetProjectId = searchProjectId ?? notificationProjectId;
  const projectTab = locationState?.projectTab;
  const {
    workspaces,
    currentWorkspace,
    currentWorkspaceRole,
    isLoadingWorkspaces,
    error: workspaceError,
  } = useWorkspace();
  const canManageProjects =
    currentWorkspaceRole !== null && currentWorkspaceRole !== 'VIEWER';
  const isViewer = currentWorkspaceRole === 'VIEWER';

  const [projects, setProjects] = useState<Project[]>([]);
  const [selectedProject, setSelectedProject] = useState<Project | null>(null);
  const [isLoadingProjects, setIsLoadingProjects] = useState<boolean>(false);
  const [projectError, setProjectError] = useState<string | null>(null);
  const [searchQuery, setSearchQuery] = useState<string>('');

  const [isCreateWsModalOpen, setIsCreateWsModalOpen] = useState<boolean>(false);
  const [isProjectModalOpen, setIsProjectModalOpen] = useState<boolean>(false);
  const [projectToEdit, setProjectToEdit] = useState<Project | null>(null);

  useEffect(() => {
    Promise.resolve().then(() => setSelectedProject(null));
    if (!currentWorkspace) {
      Promise.resolve().then(() => setProjects([]));
      return;
    }

    let isMounted = true;
    Promise.resolve().then(async () => {
      setIsLoadingProjects(true);
      setProjectError(null);
      try {
        const data = await projectApi.getWorkspaceProjects(currentWorkspace.id);
        if (!isMounted) return;
        setProjects(data);
        if (targetProjectId) {
          setSelectedProject(
            data.find((project) => project.id === targetProjectId) ?? null
          );
        }
      } catch (err: unknown) {
        if (!isMounted) return;
        let msg = 'Failed to load projects';
        if (axios.isAxiosError(err) && err.response?.data) {
          const data = err.response.data as Record<string, unknown>;
          if (typeof data.detail === 'string') {
            msg = data.detail;
          }
        } else if (err instanceof Error) {
          msg = err.message;
        }
        setProjectError(msg);
        setProjects([]);
      } finally {
        if (isMounted) {
          setIsLoadingProjects(false);
        }
      }
    });

    return () => {
      isMounted = false;
    };
  }, [currentWorkspace, targetProjectId]);

  const handleSaveProject = async (data: {
    name: string;
    description: string;
  }) => {
    if (!currentWorkspace) return;

    if (projectToEdit) {
      const updated = await projectApi.updateProject(projectToEdit.id, data);
      setProjects((prev) =>
        prev.map((p) => (p.id === updated.id ? updated : p))
      );
      if (selectedProject?.id === updated.id) {
        setSelectedProject(updated);
      }
    } else {
      const created = await projectApi.createProject(
        currentWorkspace.id,
        data
      );
      setProjects((prev) => [created, ...prev]);
    }
  };

  const handleDeleteProject = async (project: Project) => {
    await projectApi.deleteProject(project.id);
    setProjects((prev) => prev.filter((p) => p.id !== project.id));
    if (selectedProject?.id === project.id) {
      setSelectedProject(null);
    }
  };

  const filteredProjects = projects.filter((p) => {
    if (!searchQuery.trim()) return true;
    const query = searchQuery.toLowerCase();
    return (
      p.name.toLowerCase().includes(query) ||
      p.description.toLowerCase().includes(query)
    );
  });

  if (showAnalytics && currentWorkspace && !selectedProject) {
    return <div className="space-y-6"><button type="button" className="text-sm text-indigo-300" onClick={() => { analytics.current?.invalidate(); setShowAnalytics(false); }}>Back to projects</button><AnalyticsPanel ref={analytics} key={`workspace:${currentWorkspace.id}:${user?.id ?? ''}:${currentWorkspaceRole ?? ''}`} scope="workspace" id={currentWorkspace.id} userId={user?.id ?? ''} role={currentWorkspaceRole} /></div>;
  }

  // If viewing a project's task board
  if (selectedProject && selectedProject.workspace === currentWorkspace?.id) {
    return (
      <TaskBoard
        key={`${selectedProject.id}:${user?.id ?? ''}:${currentWorkspaceRole ?? ''}`}
        project={selectedProject}
        initialTab={projectTab}
        onBack={() => setSelectedProject(null)}
      />
    );
  }

  return (
    <div className="space-y-6">
      {currentWorkspace && <button type="button" className="rounded-xl border border-slate-700 px-4 py-2 text-sm text-indigo-300 hover:bg-slate-800" onClick={() => setShowAnalytics(true)}>Workspace analytics</button>}
      {/* Global Error Banner */}
      {(workspaceError || projectError) && (
        <div className="p-4 rounded-xl bg-rose-500/10 border border-rose-500/20 flex items-center gap-3 text-xs text-rose-400">
          <AlertCircle className="w-4 h-4 shrink-0" />
          <span>{workspaceError || projectError}</span>
        </div>
      )}

      {/* Loading Workspaces */}
      {isLoadingWorkspaces && (
        <div className="p-16 text-center flex flex-col items-center justify-center gap-3 text-slate-400">
          <Loader2 className="w-6 h-6 animate-spin text-indigo-400" />
          <span className="text-xs">Loading workspace...</span>
        </div>
      )}

      {/* Empty State: No Workspaces */}
      {!isLoadingWorkspaces && workspaces.length === 0 && (
        <div className="p-12 rounded-2xl bg-[#111625] border border-slate-800 text-center flex flex-col items-center justify-center max-w-lg mx-auto mt-8">
          <div className="w-12 h-12 rounded-2xl bg-indigo-600/15 border border-indigo-500/30 flex items-center justify-center text-indigo-400 mb-4">
            <Building2 className="w-6 h-6" />
          </div>
          <h3 className="text-base font-semibold text-white">
            No Workspace Found
          </h3>
          <p className="text-xs text-slate-400 mt-1.5 max-w-xs leading-relaxed">
            Create a workspace first to organize your projects and tasks.
          </p>
          <button
            type="button"
            id="create-first-workspace-btn"
            onClick={() => setIsCreateWsModalOpen(true)}
            className="mt-5 inline-flex items-center gap-2 px-4 py-2.5 text-xs font-medium text-white bg-indigo-600 hover:bg-indigo-500 border border-indigo-500/50 rounded-xl transition-all shadow-md shadow-indigo-600/20 cursor-pointer"
          >
            <Plus className="w-4 h-4" />
            <span>Create Workspace</span>
          </button>
        </div>
      )}

      {/* Projects Page Content */}
      {!isLoadingWorkspaces && currentWorkspace && (
        <>
          {/* Page Header */}
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 pb-4 border-b border-slate-800/80">
            <div>
              <div className="flex items-center gap-2 mb-1">
                <div className="w-7 h-7 rounded-lg bg-indigo-600/20 border border-indigo-500/30 flex items-center justify-center text-indigo-400">
                  <FolderKanban className="w-4 h-4" />
                </div>
                <h1 className="text-xl font-bold text-white tracking-tight">
                  Projects
                </h1>
                <span className="ml-2 px-2 py-0.5 text-xs font-mono font-medium rounded-md bg-slate-800 text-slate-300 border border-slate-700">
                  {projects.length}
                </span>
              </div>
              <p className="text-xs text-slate-400">
                {isViewer ? 'View software initiatives in ' : 'Manage and track software initiatives in '}
                <span className="text-slate-200 font-medium">{currentWorkspace.name}</span>.
              </p>
            </div>

            <div className="flex items-center gap-3">
              {canManageProjects && <button
                type="button"
                id="new-project-btn"
                onClick={() => {
                  setProjectToEdit(null);
                  setIsProjectModalOpen(true);
                }}
                className="inline-flex items-center gap-2 px-4 py-2 text-xs font-medium text-white bg-indigo-600 hover:bg-indigo-500 border border-indigo-500/50 rounded-xl transition-all shadow-sm shadow-indigo-600/25 cursor-pointer"
              >
                <Plus className="w-4 h-4" />
                <span>New Project</span>
              </button>}
            </div>
          </div>

          {/* Search Bar (if projects exist) */}
          {projects.length > 0 && (
            <div className="flex items-center justify-between gap-4">
              <div className="relative w-full max-w-sm">
                <Search className="w-3.5 h-3.5 text-slate-500 absolute left-3 top-1/2 -translate-y-1/2" />
                <input
                  type="text"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder="Search projects..."
                  className="w-full pl-9 pr-3.5 py-2 bg-slate-900/60 border border-slate-800 rounded-xl text-xs text-white placeholder:text-slate-500 focus:outline-none focus:border-indigo-500 transition-colors"
                />
              </div>
            </div>
          )}

          {/* Loading Projects */}
          {isLoadingProjects && (
            <div className="p-16 text-center flex flex-col items-center justify-center gap-3 text-slate-400">
              <Loader2 className="w-6 h-6 animate-spin text-indigo-400" />
              <span className="text-xs">Loading projects...</span>
            </div>
          )}

          {/* Empty State: No Projects */}
          {!isLoadingProjects && projects.length === 0 && (
            <div className="p-12 rounded-2xl bg-[#111625]/60 border border-dashed border-slate-800 text-center flex flex-col items-center justify-center">
              <div className="w-12 h-12 rounded-2xl bg-slate-800/60 flex items-center justify-center text-slate-500 mb-4">
                <FolderKanban className="w-6 h-6" />
              </div>
              <h3 className="text-sm font-semibold text-slate-200">
                No projects in this workspace yet
              </h3>
              <p className="text-xs text-slate-400 mt-1 max-w-xs leading-relaxed">
                {canManageProjects
                  ? 'Create your first project to start organizing tasks, managing sprints, and collaborating.'
                  : 'Projects created in this workspace will appear here.'}
              </p>
              {canManageProjects && <button
                type="button"
                id="empty-create-project-btn"
                onClick={() => {
                  setProjectToEdit(null);
                  setIsProjectModalOpen(true);
                }}
                className="mt-5 inline-flex items-center gap-2 px-4 py-2 text-xs font-medium text-white bg-indigo-600 hover:bg-indigo-500 rounded-xl transition-all shadow-sm shadow-indigo-600/25 cursor-pointer"
              >
                <Plus className="w-4 h-4" />
                <span>Create Project</span>
              </button>}
            </div>
          )}

          {/* No search results */}
          {!isLoadingProjects && projects.length > 0 && filteredProjects.length === 0 && (
            <div className="p-10 rounded-2xl bg-[#111625]/40 border border-slate-800 text-center flex flex-col items-center justify-center">
              <p className="text-xs text-slate-400">
                No projects matched <span className="text-white font-medium">"{searchQuery}"</span>
              </p>
              <button
                type="button"
                onClick={() => setSearchQuery('')}
                className="mt-2 text-xs text-indigo-400 hover:text-indigo-300 underline cursor-pointer"
              >
                Clear search
              </button>
            </div>
          )}

          {/* Projects Grid */}
          {!isLoadingProjects && filteredProjects.length > 0 && (
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
              {filteredProjects.map((project) => (
                <ProjectCard
                  key={project.id}
                  project={project}
                  canManage={canManageProjects}
                  onOpen={(p) => setSelectedProject(p)}
                  onEdit={(p) => {
                    setProjectToEdit(p);
                    setIsProjectModalOpen(true);
                  }}
                  onDelete={handleDeleteProject}
                />
              ))}
            </div>
          )}
        </>
      )}

      {/* Project Create/Edit Modal */}
      {canManageProjects && <ProjectModal
        isOpen={isProjectModalOpen}
        projectToEdit={projectToEdit}
        onClose={() => {
          setIsProjectModalOpen(false);
          setProjectToEdit(null);
        }}
        onSubmit={handleSaveProject}
      />}

      {/* Workspace Creation Modal */}
      <CreateWorkspaceModal
        isOpen={isCreateWsModalOpen}
        onClose={() => setIsCreateWsModalOpen(false)}
      />
    </div>
  );
};

export default Projects;
