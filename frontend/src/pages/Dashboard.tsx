import React, { useState, useEffect } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import axios from 'axios';
import {
  FolderKanban,
  CheckSquare,
  ShieldCheck,
  Layers,
  ArrowRight,
  Plus,
  Loader2,
  AlertCircle,
  Building2,
  Clock,
  CheckCircle2,
  ListTodo,
} from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { useWorkspace } from '../context/WorkspaceContext';
import { ProjectCard } from '../components/ProjectCard';
import { ProjectModal } from '../components/ProjectModal';
import { CreateWorkspaceModal } from '../components/CreateWorkspaceModal';
import type { Project } from '../types/workspace';
import type { Task } from '../types/task';
import * as projectApi from '../api/projects';
import * as tasksApi from '../api/tasks';

export const Dashboard: React.FC = () => {
  const { user } = useAuth();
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
  const navigate = useNavigate();

  const [projects, setProjects] = useState<Project[]>([]);
  const [allTasks, setAllTasks] = useState<Task[]>([]);
  const [isLoadingData, setIsLoadingData] = useState<boolean>(false);
  const [dataError, setDataError] = useState<string | null>(null);

  const [isCreateWsModalOpen, setIsCreateWsModalOpen] = useState<boolean>(false);
  const [isProjectModalOpen, setIsProjectModalOpen] = useState<boolean>(false);
  const [projectToEdit, setProjectToEdit] = useState<Project | null>(null);

  useEffect(() => {
    if (!currentWorkspace) {
      Promise.resolve().then(() => {
        setProjects([]);
        setAllTasks([]);
      });
      return;
    }

    let isMounted = true;
    Promise.resolve().then(async () => {
      setIsLoadingData(true);
      setDataError(null);
      try {
        const fetchedProjects = await projectApi.getWorkspaceProjects(
          currentWorkspace.id
        );
        if (!isMounted) return;
        setProjects(fetchedProjects);

        // Fetch tasks across projects for summary
        if (fetchedProjects.length > 0) {
          const taskPromises = fetchedProjects.map((p) =>
            tasksApi.getProjectTasks(p.id).catch(() => [])
          );
          const tasksNested = await Promise.all(taskPromises);
          if (!isMounted) return;
          setAllTasks(tasksNested.flat());
        } else {
          setAllTasks([]);
        }
      } catch (err: unknown) {
        if (!isMounted) return;
        let msg = 'Failed to load dashboard overview';
        if (axios.isAxiosError(err) && err.response?.data) {
          const data = err.response.data as Record<string, unknown>;
          if (typeof data.detail === 'string') {
            msg = data.detail;
          }
        } else if (err instanceof Error) {
          msg = err.message;
        }
        setDataError(msg);
      } finally {
        if (isMounted) {
          setIsLoadingData(false);
        }
      }
    });

    return () => {
      isMounted = false;
    };
  }, [currentWorkspace]);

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
    setAllTasks((prev) => prev.filter((t) => t.project !== project.id));
  };

  // Task summary counts
  const totalTasks = allTasks.length;
  const todoTasks = allTasks.filter((t) => t.status === 'TODO').length;
  const inProgressTasks = allTasks.filter(
    (t) => t.status === 'IN_PROGRESS' || t.status === 'REVIEW'
  ).length;
  const doneTasks = allTasks.filter((t) => t.status === 'DONE').length;

  const completionPercentage =
    totalTasks > 0 ? Math.round((doneTasks / totalTasks) * 100) : 0;

  // Recent 3 projects
  const recentProjects = projects.slice(0, 3);

  return (
    <div className="space-y-6">
      {/* Global Error Banner */}
      {(workspaceError || dataError) && (
        <div className="p-4 rounded-xl bg-rose-500/10 border border-rose-500/20 flex items-center gap-3 text-xs text-rose-400">
          <AlertCircle className="w-4 h-4 shrink-0" />
          <span>{workspaceError || dataError}</span>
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
            Workspaces group your projects and team collaboration. Create
            your first workspace to begin.
          </p>
          <button
            type="button"
            id="create-first-workspace-btn"
            onClick={() => setIsCreateWsModalOpen(true)}
            className="mt-5 inline-flex items-center gap-2 px-4 py-2.5 text-xs font-medium text-white bg-indigo-600 hover:bg-indigo-500 border border-indigo-500/50 rounded-xl transition-all shadow-md shadow-indigo-600/20 cursor-pointer"
          >
            <Plus className="w-4 h-4" />
            <span>Create First Workspace</span>
          </button>
        </div>
      )}

      {/* Overview Dashboard Content */}
      {!isLoadingWorkspaces && currentWorkspace && (
        <>
          {/* Welcome Header & Workspace Summary */}
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 p-6 rounded-2xl bg-gradient-to-r from-indigo-950/40 via-[#111625] to-slate-900/50 border border-slate-800/90 shadow-sm">
            <div className="space-y-1.5">
              <div className="inline-flex items-center gap-2 px-2.5 py-0.5 rounded-md bg-indigo-500/10 border border-indigo-500/20 text-indigo-400 text-[11px] font-mono">
                <span>/{currentWorkspace.slug}</span>
              </div>
              <h1 className="text-2xl font-bold text-white tracking-tight">
                Welcome back, {user?.name || 'Developer'}
              </h1>
              <p className="text-xs text-slate-400 max-w-xl">
                Active workspace:{' '}
                <span className="text-slate-200 font-medium">{currentWorkspace.name}</span>.
                Here is a summary of your projects and task throughput.
              </p>
            </div>

            <div className="flex items-center gap-2.5">
              <Link
                to="/projects"
                className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-medium text-slate-300 hover:text-white bg-slate-800/80 hover:bg-slate-800 border border-slate-700/80 rounded-xl transition-colors cursor-pointer"
              >
                <span>View All Projects</span>
                <ArrowRight className="w-3.5 h-3.5" />
              </Link>
              {canManageProjects && <button
                type="button"
                id="new-project-btn"
                onClick={() => {
                  setProjectToEdit(null);
                  setIsProjectModalOpen(true);
                }}
                className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-medium text-white bg-indigo-600 hover:bg-indigo-500 border border-indigo-500/50 rounded-xl transition-all shadow-sm shadow-indigo-600/25 cursor-pointer"
              >
                <Plus className="w-3.5 h-3.5" />
                <span>New Project</span>
              </button>}
            </div>
          </div>

          {/* Metrics Overview Bar */}
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
            {/* Total Projects */}
            <div className="p-4 rounded-xl bg-[#111625] border border-slate-800/80 flex flex-col justify-between">
              <div className="flex items-center justify-between text-slate-400 mb-2">
                <span className="text-xs font-medium">Projects</span>
                <FolderKanban className="w-4 h-4 text-indigo-400" />
              </div>
              <div className="text-2xl font-bold text-white">
                {projects.length}
              </div>
              <div className="mt-2 pt-2 border-t border-slate-800/60 flex items-center justify-between text-[11px]">
                <span className="text-slate-500">In {currentWorkspace.name}</span>
                <Link
                  to="/projects"
                  className="text-indigo-400 hover:text-indigo-300 font-medium"
                >
                  {isViewer ? 'View →' : 'Manage →'}
                </Link>
              </div>
            </div>

            {/* Total Tasks */}
            <div className="p-4 rounded-xl bg-[#111625] border border-slate-800/80 flex flex-col justify-between">
              <div className="flex items-center justify-between text-slate-400 mb-2">
                <span className="text-xs font-medium">Total Tasks</span>
                <CheckSquare className="w-4 h-4 text-indigo-400" />
              </div>
              <div className="text-2xl font-bold text-white">{totalTasks}</div>
              <div className="mt-2 pt-2 border-t border-slate-800/60 text-[11px] text-slate-500">
                <span>{doneTasks} completed / {totalTasks - doneTasks} pending</span>
              </div>
            </div>

            {/* Completion Rate */}
            <div className="p-4 rounded-xl bg-[#111625] border border-slate-800/80 flex flex-col justify-between">
              <div className="flex items-center justify-between text-slate-400 mb-2">
                <span className="text-xs font-medium">Task Progress</span>
                <CheckCircle2 className="w-4 h-4 text-emerald-400" />
              </div>
              <div className="flex items-baseline gap-2">
                <span className="text-2xl font-bold text-white">
                  {completionPercentage}%
                </span>
                <span className="text-xs text-emerald-400">rate</span>
              </div>
              <div className="mt-2 pt-2 border-t border-slate-800/60">
                <div className="w-full h-1.5 bg-slate-800 rounded-full overflow-hidden">
                  <div
                    className="h-full bg-emerald-500 rounded-full transition-all duration-300"
                    style={{ width: `${completionPercentage}%` }}
                  />
                </div>
              </div>
            </div>

            {/* Workspace Access */}
            <div className="p-4 rounded-xl bg-[#111625] border border-slate-800/80 flex flex-col justify-between">
              <div className="flex items-center justify-between text-slate-400 mb-2">
                <span className="text-xs font-medium">Access & Scope</span>
                <ShieldCheck className="w-4 h-4 text-emerald-400" />
              </div>
              <div className="text-2xl font-bold text-white">
                {currentWorkspaceRole
                  ? currentWorkspaceRole.charAt(0) +
                    currentWorkspaceRole.slice(1).toLowerCase()
                  : 'Workspace member'}
              </div>
              <div className="mt-2 pt-2 border-t border-slate-800/60 flex items-center justify-between text-[11px] text-slate-500">
                <span>Isolated data</span>
                <span className="text-amber-400 font-mono text-[10px]">
                  {workspaces.length} workspace{workspaces.length !== 1 ? 's' : ''}
                </span>
              </div>
            </div>
          </div>

          {/* Task Status Breakdown Bar */}
          <div className="p-5 rounded-2xl bg-[#111625] border border-slate-800/80">
            <h3 className="text-xs font-semibold text-slate-300 uppercase tracking-wider mb-4 flex items-center gap-2">
              <CheckSquare className="w-4 h-4 text-indigo-400" />
              <span>Workspace Task Summary</span>
            </h3>

            <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
              <div className="p-3 rounded-xl bg-slate-900/60 border border-slate-800 flex items-center gap-3">
                <div className="w-8 h-8 rounded-lg bg-slate-800 flex items-center justify-center text-slate-400">
                  <ListTodo className="w-4 h-4" />
                </div>
                <div>
                  <div className="text-base font-bold text-white">{todoTasks}</div>
                  <div className="text-[11px] text-slate-400">To Do</div>
                </div>
              </div>

              <div className="p-3 rounded-xl bg-slate-900/60 border border-slate-800 flex items-center gap-3">
                <div className="w-8 h-8 rounded-lg bg-indigo-500/10 text-indigo-400 flex items-center justify-center">
                  <Clock className="w-4 h-4" />
                </div>
                <div>
                  <div className="text-base font-bold text-white">
                    {inProgressTasks}
                  </div>
                  <div className="text-[11px] text-slate-400">In Progress / Review</div>
                </div>
              </div>

              <div className="p-3 rounded-xl bg-slate-900/60 border border-slate-800 flex items-center gap-3">
                <div className="w-8 h-8 rounded-lg bg-emerald-500/10 text-emerald-400 flex items-center justify-center">
                  <CheckCircle2 className="w-4 h-4" />
                </div>
                <div>
                  <div className="text-base font-bold text-white">{doneTasks}</div>
                  <div className="text-[11px] text-slate-400">Done</div>
                </div>
              </div>

              <div className="p-3 rounded-xl bg-slate-900/60 border border-slate-800 flex items-center gap-3">
                <div className="w-8 h-8 rounded-lg bg-amber-500/10 text-amber-400 flex items-center justify-center">
                  <Layers className="w-4 h-4" />
                </div>
                <div>
                  <div className="text-base font-bold text-white">{totalTasks}</div>
                  <div className="text-[11px] text-slate-400">Total Assigned</div>
                </div>
              </div>
            </div>
          </div>

          {/* Recent Projects Section */}
          <div className="space-y-4 pt-2">
            <div className="flex items-center justify-between">
              <div>
                <h3 className="text-sm font-semibold text-white flex items-center gap-2">
                  <FolderKanban className="w-4 h-4 text-indigo-400" />
                  <span>Recent Projects</span>
                </h3>
                <p className="text-xs text-slate-400 mt-0.5">
                  Latest active projects in this workspace.
                </p>
              </div>

              {projects.length > 0 && (
                <Link
                  to="/projects"
                  className="text-xs text-indigo-400 hover:text-indigo-300 font-medium inline-flex items-center gap-1 transition-colors"
                >
                  <span>View all ({projects.length})</span>
                  <ArrowRight className="w-3.5 h-3.5" />
                </Link>
              )}
            </div>

            {isLoadingData && (
              <div className="p-12 text-center flex flex-col items-center justify-center gap-3 text-slate-400">
                <Loader2 className="w-6 h-6 animate-spin text-indigo-400" />
                <span className="text-xs">Loading projects & activity...</span>
              </div>
            )}

            {!isLoadingData && projects.length === 0 && (
              <div className="p-10 rounded-2xl bg-[#111625]/60 border border-dashed border-slate-800 text-center flex flex-col items-center justify-center">
                <div className="w-10 h-10 rounded-xl bg-slate-800/60 flex items-center justify-center text-slate-500 mb-3">
                  <FolderKanban className="w-5 h-5" />
                </div>
                <h4 className="text-xs font-medium text-slate-300">
                  No projects in this workspace yet
                </h4>
                <p className="text-[11px] text-slate-500 mt-1 max-w-xs">
                  Create your first project to start tracking initiatives and Kanban boards.
                </p>
                {canManageProjects && <button
                  type="button"
                  id="empty-create-project-btn"
                  onClick={() => {
                    setProjectToEdit(null);
                    setIsProjectModalOpen(true);
                  }}
                  className="mt-4 inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-indigo-400 hover:text-indigo-300 bg-indigo-600/10 hover:bg-indigo-600/20 border border-indigo-500/20 rounded-lg transition-colors cursor-pointer"
                >
                  <Plus className="w-3.5 h-3.5" />
                  <span>Create Project</span>
                </button>}
              </div>
            )}

            {!isLoadingData && projects.length > 0 && (
              <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
                {recentProjects.map((project) => (
                  <ProjectCard
                    key={project.id}
                    project={project}
                    canManage={canManageProjects}
                    onOpen={() => navigate('/projects')}
                    onEdit={(p) => {
                      setProjectToEdit(p);
                      setIsProjectModalOpen(true);
                    }}
                    onDelete={handleDeleteProject}
                  />
                ))}
              </div>
            )}
          </div>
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

export default Dashboard;
