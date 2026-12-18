/* eslint-disable react-refresh/only-export-components */
import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useState,
} from 'react';
import type { Workspace } from '../types/workspace';
import type { WorkspaceRole } from '../types/membership';
import * as workspaceApi from '../api/workspaces';
import * as memberApi from '../api/members';
import { useAuth } from './AuthContext';
import { invalidateAnalyticsRequests } from '../api/analytics';

interface WorkspaceContextType {
  workspaces: Workspace[];
  currentWorkspace: Workspace | null;
  currentWorkspaceRole: WorkspaceRole | null;
  isLoadingWorkspaceRole: boolean;
  isLoadingWorkspaces: boolean;
  error: string | null;
  fetchWorkspaces: () => Promise<Workspace[]>;
  switchWorkspace: (workspaceId: string) => void;
  createWorkspace: (name: string) => Promise<Workspace>;
  updateWorkspace: (id: string, name: string) => Promise<Workspace>;
  deleteWorkspace: (id: string) => Promise<void>;
  setCurrentWorkspace: (workspace: Workspace | null) => void;
}

const WorkspaceContext = createContext<WorkspaceContextType | undefined>(
  undefined
);

const ACTIVE_WORKSPACE_STORAGE_KEY = 'projectos_active_workspace_id';

export const WorkspaceProvider: React.FC<{ children: React.ReactNode }> = ({
  children,
}) => {
  const { isAuthenticated, user } = useAuth();
  const [workspaces, setWorkspaces] = useState<Workspace[]>([]);
  const [currentWorkspace, setCurrentWorkspace] = useState<Workspace | null>(
    null
  );
  const [workspaceRoleResult, setWorkspaceRoleResult] = useState<{
    workspaceId: string;
    userId: string;
    role: WorkspaceRole | null;
  } | null>(null);
  const currentWorkspaceRole =
    currentWorkspace?.owner === user?.id
      ? 'OWNER'
      : workspaceRoleResult?.workspaceId === currentWorkspace?.id &&
          workspaceRoleResult?.userId === user?.id
        ? workspaceRoleResult?.role ?? null
        : null;
  const isLoadingWorkspaceRole =
    !!currentWorkspace &&
    !!user &&
    currentWorkspace.owner !== user.id &&
    (workspaceRoleResult?.workspaceId !== currentWorkspace.id ||
      workspaceRoleResult?.userId !== user.id);
  const [isLoadingWorkspaces, setIsLoadingWorkspaces] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const setActiveWorkspace = useCallback((workspace: Workspace | null) => {
    setCurrentWorkspace(workspace);
    if (workspace) {
      localStorage.setItem(ACTIVE_WORKSPACE_STORAGE_KEY, workspace.id);
    } else {
      localStorage.removeItem(ACTIVE_WORKSPACE_STORAGE_KEY);
    }
  }, []);

  const fetchWorkspaces = useCallback(async (): Promise<Workspace[]> => {
    setIsLoadingWorkspaces(true);
    setError(null);
    try {
      const data = await workspaceApi.getWorkspaces();
      setWorkspaces(data);

      const savedWorkspaceId = localStorage.getItem(ACTIVE_WORKSPACE_STORAGE_KEY);
      const savedExists = data.find((ws) => ws.id === savedWorkspaceId);

      if (savedExists) {
        setActiveWorkspace(savedExists);
      } else if (data.length > 0) {
        setActiveWorkspace(data[0]);
      } else {
        setActiveWorkspace(null);
      }
      return data;
    } catch (err: unknown) {
      const msg =
        err instanceof Error ? err.message : 'Failed to load workspaces';
      setError(msg);
      return [];
    } finally {
      setIsLoadingWorkspaces(false);
    }
  }, [setActiveWorkspace]);

  useEffect(() => {
    if (!isAuthenticated) {
      Promise.resolve().then(() => {
        setWorkspaces([]);
        setActiveWorkspace(null);
      });
      return;
    }

    let isMounted = true;
    Promise.resolve().then(async () => {
      setIsLoadingWorkspaces(true);
      setError(null);
      try {
        const data = await workspaceApi.getWorkspaces();
        if (!isMounted) return;
        setWorkspaces(data);

        const savedWorkspaceId = localStorage.getItem(
          ACTIVE_WORKSPACE_STORAGE_KEY
        );
        const savedExists = data.find((ws) => ws.id === savedWorkspaceId);

        if (savedExists) {
          setActiveWorkspace(savedExists);
        } else if (data.length > 0) {
          setActiveWorkspace(data[0]);
        } else {
          setActiveWorkspace(null);
        }
      } catch (err: unknown) {
        if (!isMounted) return;
        const msg =
          err instanceof Error ? err.message : 'Failed to load workspaces';
        setError(msg);
      } finally {
        if (isMounted) {
          setIsLoadingWorkspaces(false);
        }
      }
    });

    return () => {
      isMounted = false;
    };
  }, [isAuthenticated, setActiveWorkspace]);

  useEffect(() => {
    if (!currentWorkspace || !user) {
      return;
    }

    let isMounted = true;
    memberApi
      .getWorkspaceMembers(currentWorkspace.id)
      .then((members) => {
        if (!isMounted) return;
        const membership = members.find((member) => member.user.id === user.id);
        setWorkspaceRoleResult({
          workspaceId: currentWorkspace.id,
          userId: user.id,
          role:
            currentWorkspace.owner === user.id
              ? 'OWNER'
              : membership?.role ?? null,
        });
      })
      .catch((err: unknown) => {
        if (!isMounted) return;
        setWorkspaceRoleResult({
          workspaceId: currentWorkspace.id,
          userId: user.id,
          role: null,
        });
        setError(
          err instanceof Error ? err.message : 'Failed to load workspace role'
        );
      });

    return () => {
      isMounted = false;
    };
  }, [currentWorkspace, user]);

  const switchWorkspace = (workspaceId: string) => {
    const target = workspaces.find((ws) => ws.id === workspaceId);
    if (target) {
      if (target.id !== currentWorkspace?.id) invalidateAnalyticsRequests();
      setActiveWorkspace(target);
    }
  };

  const createWorkspace = async (name: string): Promise<Workspace> => {
    setError(null);
    const newWs = await workspaceApi.createWorkspace({ name });
    setWorkspaces((prev) => [newWs, ...prev]);
    setActiveWorkspace(newWs);
    return newWs;
  };

  const updateWorkspace = async (
    id: string,
    name: string
  ): Promise<Workspace> => {
    setError(null);
    const updated = await workspaceApi.updateWorkspace(id, { name });
    setWorkspaces((prev) =>
      prev.map((ws) => (ws.id === id ? updated : ws))
    );
    if (currentWorkspace?.id === id) {
      setActiveWorkspace(updated);
    }
    return updated;
  };

  const deleteWorkspace = async (id: string): Promise<void> => {
    setError(null);
    await workspaceApi.deleteWorkspace(id);
    const remaining = workspaces.filter((ws) => ws.id !== id);
    setWorkspaces(remaining);
    if (currentWorkspace?.id === id) {
      const nextWs = remaining.length > 0 ? remaining[0] : null;
      setActiveWorkspace(nextWs);
    }
  };

  return (
    <WorkspaceContext.Provider
      value={{
        workspaces,
        currentWorkspace,
        currentWorkspaceRole,
        isLoadingWorkspaceRole,
        isLoadingWorkspaces,
        error,
        fetchWorkspaces,
        switchWorkspace,
        createWorkspace,
        updateWorkspace,
        deleteWorkspace,
        setCurrentWorkspace: setActiveWorkspace,
      }}
    >
      {children}
    </WorkspaceContext.Provider>
  );
};

export const useWorkspace = (): WorkspaceContextType => {
  const context = useContext(WorkspaceContext);
  if (!context) {
    throw new Error('useWorkspace must be used within a WorkspaceProvider');
  }
  return context;
};
