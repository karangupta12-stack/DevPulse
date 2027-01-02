import React, { useState, useEffect } from 'react';
import axios from 'axios';
import {
  ArrowLeft,
  Plus,
  Loader2,
  AlertCircle,
  FolderKanban,
  CheckCircle2,
  Clock,
  ListTodo,
  FileCheck,
  BookOpen,
  Code2,
  Files,
  Eye,
  GitBranch,
} from 'lucide-react';
import type { Project } from '../types/workspace';
import { useWorkspace } from '../context/WorkspaceContext';
import { useAuth } from '../context/AuthContext';
import { SecurityAnalyzer } from './SecurityAnalyzer';
import type {
  Task,
  TaskStatus,
  CreateTaskPayload,
} from '../types/task';
import * as tasksApi from '../api/tasks';
import { TaskCard } from './TaskCard';
import { TaskModal } from './TaskModal';
import { ProjectDocs } from './ProjectDocs';
import { ApiWorkspace } from './ApiWorkspace';
import { ProjectFileStorage } from './ProjectFileStorage';
import { GitHubInsights } from './GitHubInsights';
import { EngineeringHealth } from './EngineeringHealth';
import { Deployments, type DeploymentHandle } from './Deployments';
import { AnalyticsPanel, type AnalyticsHandle } from './AnalyticsPanel';

interface TaskBoardProps {
  project: Project;
  initialTab?: 'tasks' | 'docs' | 'api' | 'files' | 'insights';
  onBack: () => void;
}

interface ColumnConfig {
  id: TaskStatus;
  title: string;
  icon: React.ElementType;
  badgeClass: string;
  borderClass: string;
}

const columns: ColumnConfig[] = [
  {
    id: 'TODO',
    title: 'To Do',
    icon: ListTodo,
    badgeClass: 'bg-slate-800 text-slate-300 border-slate-700',
    borderClass: 'border-slate-800',
  },
  {
    id: 'IN_PROGRESS',
    title: 'In Progress',
    icon: Clock,
    badgeClass: 'bg-indigo-500/10 text-indigo-400 border-indigo-500/20',
    borderClass: 'border-indigo-500/30',
  },
  {
    id: 'REVIEW',
    title: 'Review',
    icon: FileCheck,
    badgeClass: 'bg-amber-500/10 text-amber-400 border-amber-500/20',
    borderClass: 'border-amber-500/30',
  },
  {
    id: 'DONE',
    title: 'Done',
    icon: CheckCircle2,
    badgeClass: 'bg-emerald-500/10 text-emerald-400 border-emerald-500/20',
    borderClass: 'border-emerald-500/30',
  },
];

export const TaskBoard: React.FC<TaskBoardProps> = ({ project, initialTab, onBack }) => {
  const { currentWorkspaceRole } = useWorkspace();
  const { user } = useAuth();
  const canManageTasks =
    currentWorkspaceRole !== null && currentWorkspaceRole !== 'VIEWER';
  const [activeTab, setActiveTab] = useState<
    'tasks' | 'docs' | 'api' | 'files' | 'insights' | 'deployments' | 'analytics' | 'security'
  >(initialTab ?? 'tasks');
  const deployments = React.useRef<DeploymentHandle>(null);
  const analytics = React.useRef<AnalyticsHandle>(null);
  function selectTab(tab: typeof activeTab) {
    if (tab !== activeTab) { deployments.current?.invalidate(); analytics.current?.invalidate(); }
    setActiveTab(tab);
  }
  const [tasks, setTasks] = useState<Task[]>([]);
  const [healthRefresh, setHealthRefresh] = useState(0);
  const [restrictedInsightsProject, setRestrictedInsightsProject] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);

  const [isModalOpen, setIsModalOpen] = useState<boolean>(false);
  const [isTaskModalReadOnly, setIsTaskModalReadOnly] = useState(false);
  const [taskToEdit, setTaskToEdit] = useState<Task | null>(null);
  const [modalInitialStatus, setModalInitialStatus] = useState<TaskStatus>('TODO');
  const [draggedTaskId, setDraggedTaskId] = useState<string | null>(null);
  const [dropTargetColumn, setDropTargetColumn] = useState<TaskStatus | null>(null);

  useEffect(() => {
    let isMounted = true;

    Promise.resolve().then(async () => {
      setIsLoading(true);
      setError(null);
      try {
        const data = await tasksApi.getProjectTasks(project.id);
        if (!isMounted) return;
        setTasks(data);
      } catch (err: unknown) {
        if (!isMounted) return;
        let msg = 'Failed to load project tasks.';
        if (axios.isAxiosError(err) && err.response?.data) {
          const data = err.response.data as Record<string, unknown>;
          if (typeof data.detail === 'string') {
            msg = data.detail;
          }
        } else if (err instanceof Error) {
          msg = err.message;
        }
        setError(msg);
      } finally {
        if (isMounted) {
          setIsLoading(false);
        }
      }
    });

    return () => {
      isMounted = false;
    };
  }, [project.id]);


  const handleCreateOrUpdateTask = async (payload: CreateTaskPayload) => {
    if (taskToEdit) {
      const updated = await tasksApi.updateTask(taskToEdit.id, payload);
      setTasks((prev) =>
        prev.map((t) => (t.id === updated.id ? updated : t))
      );
    } else {
      const created = await tasksApi.createTask(project.id, payload);
      setTasks((prev) => [...prev, created]);
    }
  };

  const handleDeleteTask = async (task: Task) => {
    await tasksApi.deleteTask(task.id);
    setTasks((prev) => prev.filter((t) => t.id !== task.id));
  };

  const handleDrop = async (targetStatus: TaskStatus) => {
    setDropTargetColumn(null);
    if (!draggedTaskId) return;

    const task = tasks.find((t) => t.id === draggedTaskId);
    if (!task || task.status === targetStatus) {
      setDraggedTaskId(null);
      return;
    }

    const previousTasks = [...tasks];

    // Optimistic update
    setTasks((prev) =>
      prev.map((t) =>
        t.id === draggedTaskId ? { ...t, status: targetStatus } : t
      )
    );
    setDraggedTaskId(null);

    try {
      const updated = await tasksApi.updateTask(task.id, { status: targetStatus });
      setTasks((prev) =>
        prev.map((item) => (item.id === updated.id ? updated : item))
      );
    } catch (err: unknown) {
      // Revert on error
      setTasks(previousTasks);
      let msg = 'Failed to update task status.';
      if (err instanceof Error) msg = err.message;
      setError(msg);
    }
  };

  const openCreateModal = (status: TaskStatus = 'TODO') => {
    setIsTaskModalReadOnly(false);
    setTaskToEdit(null);
    setModalInitialStatus(status);
    setIsModalOpen(true);
  };

  const openEditModal = (task: Task) => {
    setIsTaskModalReadOnly(false);
    setTaskToEdit(task);
    setModalInitialStatus(task.status);
    setIsModalOpen(true);
  };

  const openTaskDetails = (task: Task) => {
    setIsTaskModalReadOnly(true);
    setTaskToEdit(task);
    setIsModalOpen(true);
  };

  return (
    <div className="space-y-6">
      {/* Board Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 pb-4 border-b border-slate-800/80">
        <div className="flex items-center gap-3">
          <button
            type="button"
            id="back-to-projects-btn"
            onClick={() => { deployments.current?.invalidate(); analytics.current?.invalidate(); onBack(); }}
            className="p-2 rounded-xl bg-slate-800/80 hover:bg-slate-800 text-slate-400 hover:text-white border border-slate-700/80 transition-colors cursor-pointer"
            title="Back to Projects"
          >
            <ArrowLeft className="w-4 h-4" />
          </button>

          <div>
            <div className="flex items-center gap-2">
              <div className="w-6 h-6 rounded-lg bg-indigo-600/20 text-indigo-400 flex items-center justify-center">
                <FolderKanban className="w-3.5 h-3.5" />
              </div>
              <h2 className="text-lg font-bold text-white tracking-tight">
                {project.name}
              </h2>
              {currentWorkspaceRole === 'VIEWER' && (
                <span
                  id="board-viewer-note"
                  className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-[10px] font-medium bg-slate-800 text-slate-400 border border-slate-700/80"
                >
                  <Eye className="w-3 h-3 text-slate-400" />
                  <span>View-only access</span>
                </span>
              )}
            </div>
            <p className="text-xs text-slate-400 mt-0.5 max-w-xl truncate">
              {project.description || 'Task Kanban Board'}
            </p>
          </div>
        </div>

        <div className="flex items-center gap-3 self-end sm:self-auto">
          {/* Tabs for Tasks vs Documentation */}
          <div className="flex flex-wrap items-center p-0.5 rounded-xl bg-[#0c101c] border border-slate-800">
            <button
              type="button"
              id="project-tab-tasks"
              onClick={() => selectTab('tasks')}
              className={`flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium transition-colors cursor-pointer ${
                activeTab === 'tasks'
                  ? 'bg-indigo-600/20 text-indigo-300 border border-indigo-500/30'
                  : 'text-slate-400 hover:text-slate-200'
              }`}
            >
              <ListTodo className="w-3.5 h-3.5" />
              <span>Tasks</span>
            </button>
            <button
              type="button"
              id="project-tab-docs"
              onClick={() => selectTab('docs')}
              className={`flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium transition-colors cursor-pointer ${
                activeTab === 'docs'
                  ? 'bg-indigo-600/20 text-indigo-300 border border-indigo-500/30'
                  : 'text-slate-400 hover:text-slate-200'
              }`}
            >
              <BookOpen className="w-3.5 h-3.5" />
              <span>Documentation</span>
            </button>
            <button
              type="button"
              id="project-tab-api"
              onClick={() => selectTab('api')}
              className={`flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium transition-colors cursor-pointer ${
                activeTab === 'api'
                  ? 'bg-indigo-600/20 text-indigo-300 border border-indigo-500/30'
                  : 'text-slate-400 hover:text-slate-200'
              }`}
            >
              <Code2 className="w-3.5 h-3.5" />
              <span>API Workspace</span>
            </button>
            <button
              type="button"
              id="project-tab-files"
              onClick={() => selectTab('files')}
              className={`flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium transition-colors cursor-pointer ${
                activeTab === 'files'
                  ? 'bg-indigo-600/20 text-indigo-300 border border-indigo-500/30'
                  : 'text-slate-400 hover:text-slate-200'
              }`}
            >
              <Files className="w-3.5 h-3.5" />
              <span>File Storage</span>
            </button>
            <button
              type="button"
              id="project-tab-insights"
              onClick={() => selectTab('insights')}
              className={`flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium transition-colors cursor-pointer ${
                activeTab === 'insights'
                  ? 'bg-indigo-600/20 text-indigo-300 border border-indigo-500/30'
                  : 'text-slate-400 hover:text-slate-200'
              }`}
            >
              <GitBranch className="w-3.5 h-3.5" />
              <span>Insights</span>
            </button>
            <button type="button" id="project-tab-analytics" onClick={() => selectTab('analytics')} className={`px-3 py-1.5 rounded-lg text-xs ${activeTab === 'analytics' ? 'bg-indigo-600/20 text-indigo-300' : 'text-slate-400'}`}>Analytics</button>
            <button type="button" id="project-tab-deployments" onClick={() => selectTab('deployments')} className={`px-3 py-1.5 rounded-lg text-xs ${activeTab === 'deployments' ? 'bg-indigo-600/20 text-indigo-300' : 'text-slate-400'}`}>Deployments</button>
            <button type="button" id="project-tab-security" onClick={() => selectTab('security')} className={`px-3 py-1.5 rounded-lg text-xs ${activeTab === 'security' ? 'bg-indigo-600/20 text-indigo-300' : 'text-slate-400'}`}>Security</button>
          </div>

          {activeTab === 'tasks' && canManageTasks && (
            <button
              type="button"
              id="board-new-task-btn"
              onClick={() => openCreateModal('TODO')}
              className="inline-flex items-center gap-2 px-3.5 py-2 text-xs font-medium text-white bg-indigo-600 hover:bg-indigo-500 border border-indigo-500/50 rounded-xl transition-all shadow-sm shadow-indigo-600/30 cursor-pointer"
            >
              <Plus className="w-4 h-4" />
              <span>New Task</span>
            </button>
          )}
        </div>
      </div>

      {activeTab === 'security' && user && currentWorkspaceRole ? (
        <SecurityAnalyzer key={`${project.id}:${user.id}:${currentWorkspaceRole}`} projectId={project.id} role={currentWorkspaceRole} onOpenTask={(id) => { selectTab('tasks'); void tasksApi.getProjectTasks(project.id).then((list) => { setTasks(list); const task = list.find((item) => item.id === id); if (task) openTaskDetails(task); }).catch(() => setError('Could not load the linked task.')); }} />
      ) : activeTab === 'analytics' ? (
        <AnalyticsPanel ref={analytics} key={`project:${project.id}:${user?.id ?? ''}:${currentWorkspaceRole ?? ''}`} scope="project" id={project.id} userId={user?.id ?? ''} role={currentWorkspaceRole} />
      ) : activeTab === 'deployments' ? (
        <Deployments ref={deployments} key={`${project.id}:${user?.id ?? ''}:${currentWorkspaceRole ?? ''}`} projectId={project.id} role={currentWorkspaceRole} />
      ) : activeTab === 'docs' ? (
        <ProjectDocs project={project} canEdit={canManageTasks} />
      ) : activeTab === 'api' ? (
        <ApiWorkspace project={project} canEdit={canManageTasks} />
      ) : activeTab === 'files' ? (
        <ProjectFileStorage project={project} role={currentWorkspaceRole} />
      ) : activeTab === 'insights' ? (
        <>
          <EngineeringHealth key={`${project.id}:${healthRefresh}`} projectId={project.id} role={currentWorkspaceRole} tasks={tasks.filter((task) => task.project === project.id)} onOpenTask={openTaskDetails} onAccessDenied={setRestrictedInsightsProject} refreshKey={healthRefresh} />
          {restrictedInsightsProject !== project.id && <GitHubInsights key={project.id} project={project} role={currentWorkspaceRole} onSyncSuccess={() => setHealthRefresh((value) => value + 1)} />}
        </>
      ) : (
        <>
          {/* Global Board Error */}
          {error && (
            <div className="p-3.5 rounded-xl bg-rose-500/10 border border-rose-500/20 flex items-center justify-between text-xs text-rose-400">
              <div className="flex items-center gap-2.5">
                <AlertCircle className="w-4 h-4 shrink-0" />
                <span>{error}</span>
              </div>
              <button
                type="button"
                onClick={() => setError(null)}
                className="text-xs text-rose-400 hover:text-rose-200 underline cursor-pointer"
              >
                Dismiss
              </button>
            </div>
          )}

          {/* Loading State */}
      {isLoading ? (
        <div className="p-16 text-center flex flex-col items-center justify-center gap-3 text-slate-400">
          <Loader2 className="w-6 h-6 animate-spin text-indigo-400" />
          <span className="text-xs">Loading task board...</span>
        </div>
      ) : (
        /* Kanban Columns Grid */
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4">
          {columns.map((col) => {
            const columnTasks = tasks.filter((t) => t.status === col.id);
            const isDropTarget = dropTargetColumn === col.id;
            const Icon = col.icon;

            return (
              <div
                key={col.id}
                id={`kanban-column-${col.id.toLowerCase()}`}
                onDragOver={canManageTasks ? (e) => {
                  e.preventDefault();
                  e.dataTransfer.dropEffect = 'move';
                  if (dropTargetColumn !== col.id) {
                    setDropTargetColumn(col.id);
                  }
                } : undefined}
                onDragLeave={canManageTasks ? () => {
                  if (dropTargetColumn === col.id) {
                    setDropTargetColumn(null);
                  }
                } : undefined}
                onDrop={canManageTasks ? (e) => {
                  e.preventDefault();
                  handleDrop(col.id);
                } : undefined}
                className={`flex flex-col rounded-2xl bg-[#0f1422] border transition-all duration-150 min-h-[460px] p-3.5 ${
                  isDropTarget
                    ? 'border-indigo-500/80 bg-indigo-950/20 ring-2 ring-indigo-500/30'
                    : 'border-slate-800/80 hover:border-slate-800'
                }`}
              >
                {/* Column Header */}
                <div className="flex items-center justify-between pb-3 mb-3 border-b border-slate-800/80">
                  <div className="flex items-center gap-2">
                    <Icon className="w-4 h-4 text-slate-400" />
                    <h3 className="text-xs font-semibold text-white tracking-wide">
                      {col.title}
                    </h3>
                    <span
                      className={`px-1.5 py-0.2 text-[10px] font-mono rounded-md border ${col.badgeClass}`}
                    >
                      {columnTasks.length}
                    </span>
                  </div>

                  {canManageTasks && <button
                    type="button"
                    id={`add-task-col-${col.id.toLowerCase()}-btn`}
                    onClick={() => openCreateModal(col.id)}
                    className="p-1 rounded-md text-slate-500 hover:text-slate-200 hover:bg-slate-800/60 transition-colors"
                    title={`Add task to ${col.title}`}
                  >
                    <Plus className="w-3.5 h-3.5" />
                  </button>}
                </div>

                {/* Task Cards Container */}
                <div className="flex-1 space-y-2.5 overflow-y-auto min-h-[120px]">
                  {columnTasks.length === 0 ? (
                    <div className="h-full min-h-[160px] flex flex-col items-center justify-center p-4 border border-dashed border-slate-800/60 rounded-xl text-center">
                      <p className="text-[11px] text-slate-600">No tasks in {col.title.toLowerCase()}</p>
                      {canManageTasks && <button
                        type="button"
                        onClick={() => openCreateModal(col.id)}
                        className="mt-2 text-[11px] text-indigo-400 hover:text-indigo-300 transition-colors"
                      >
                        + Add a task
                      </button>}
                    </div>
                  ) : (
                    columnTasks.map((task) => (
                      <TaskCard
                        key={task.id}
                        task={task}
                        canManage={canManageTasks}
                        onEdit={openEditModal}
                        onView={openTaskDetails}
                        onDelete={handleDeleteTask}
                        onDragStart={() => setDraggedTaskId(task.id)}
                      />
                    ))
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}
        </>
      )}

      {/* Task Create/Edit Modal */}
      {isModalOpen && (canManageTasks || isTaskModalReadOnly) && (
        <TaskModal
          isOpen={isModalOpen}
          workspaceId={project.workspace}
          initialStatus={modalInitialStatus}
          taskToEdit={taskToEdit}
          readOnly={isTaskModalReadOnly}
          onClose={() => {
            setIsModalOpen(false);
            setTaskToEdit(null);
            setIsTaskModalReadOnly(false);
          }}
          onSubmit={handleCreateOrUpdateTask}
        />
      )}
    </div>
  );
};
