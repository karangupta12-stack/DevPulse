import React, { useState } from 'react';
import { Outlet, useNavigate, useLocation, Link } from 'react-router-dom';
import {
  Command,
  LayoutDashboard,
  FolderKanban,
  Settings,
  LogOut,
  ShieldCheck,
  ChevronRight,
} from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { useWorkspace } from '../context/WorkspaceContext';
import { invalidateAnalyticsRequests } from '../api/analytics';
import { WorkspaceSwitcher } from './WorkspaceSwitcher';
import { CreateWorkspaceModal } from './CreateWorkspaceModal';
import { NotificationBell } from './NotificationBell';
import { GlobalSearchModal } from './GlobalSearchModal';

function invalidateForNavigation(event: React.MouseEvent<HTMLAnchorElement>, destination: string, currentPath: string) {
  if (destination !== currentPath && !event.defaultPrevented && event.button === 0 &&
      !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey &&
      (!event.currentTarget.target || event.currentTarget.target.toLowerCase() === '_self')) {
    invalidateAnalyticsRequests();
  }
}

export const AppLayout: React.FC = () => {
  const { user, logout } = useAuth();
  const { currentWorkspace, currentWorkspaceRole } = useWorkspace();
  const navigate = useNavigate();
  const location = useLocation();

  const [isLoggingOut, setIsLoggingOut] = useState<boolean>(false);
  const [isCreateWsModalOpen, setIsCreateWsModalOpen] = useState<boolean>(false);

  const handleLogout = async () => {
    invalidateAnalyticsRequests();
    setIsLoggingOut(true);
    try {
      await logout();
      navigate('/login', { replace: true });
    } catch {
      navigate('/login', { replace: true });
    }
  };

  const navItems = [
    {
      id: 'dashboard',
      label: 'Dashboard',
      icon: LayoutDashboard,
      path: '/dashboard',
      active: location.pathname === '/dashboard',
    },
    {
      id: 'projects',
      label: 'Projects',
      icon: FolderKanban,
      path: '/projects',
      active: location.pathname.startsWith('/projects'),
    },
    {
      id: 'settings',
      label: 'Settings',
      icon: Settings,
      path: '/settings',
      active: location.pathname === '/settings',
    },
  ];

  const userInitial = user?.name
    ? user.name.charAt(0).toUpperCase()
    : user?.email
    ? user.email.charAt(0).toUpperCase()
    : 'U';

  const getPageTitle = () => {
    if (location.pathname === '/dashboard') return 'Dashboard';
    if (location.pathname.startsWith('/projects')) return 'Projects';
    if (location.pathname === '/settings') return 'Settings';
    return 'Overview';
  };

  return (
    <div className="min-h-screen w-full flex bg-[#090d16] text-slate-100 antialiased">
      {/* Sidebar */}
      <aside className="w-64 border-r border-slate-800/80 bg-[#0c101c] flex flex-col shrink-0 select-none">
        {/* Workspace Brand */}
        <div className="h-16 px-5 border-b border-slate-800/80 flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <div className="w-8 h-8 rounded-lg bg-indigo-600/20 border border-indigo-500/40 flex items-center justify-center text-indigo-400">
              <Command className="w-4 h-4" />
            </div>
            <div className="flex flex-col">
              <span className="text-sm font-semibold text-white tracking-tight">
                DevPulse
              </span>
              <span className="text-[10px] text-slate-400 font-mono truncate max-w-[140px]">
                {currentWorkspace ? currentWorkspace.slug : 'WORKSPACE'}
              </span>
            </div>
          </div>
        </div>

        {/* Navigation Items */}
        <nav className="flex-1 px-3 py-4 space-y-1">
          <div className="px-2 pb-2 text-[11px] font-semibold text-slate-500 tracking-wider uppercase">
            Overview
          </div>
          {navItems.map((item) => {
            const Icon = item.icon;
            return (
              <Link
                key={item.id}
                to={item.path}
                onClick={(event) => invalidateForNavigation(event, item.path, location.pathname)}
                id={`sidebar-nav-${item.id}`}
                className={`w-full flex items-center gap-3 px-3 py-2 text-xs font-medium rounded-lg transition-colors text-left cursor-pointer ${
                  item.active
                    ? 'bg-indigo-600/15 text-indigo-400 border border-indigo-500/20'
                    : 'text-slate-400 hover:text-slate-200 hover:bg-slate-800/50'
                }`}
              >
                <Icon
                  className={`w-4 h-4 ${
                    item.active ? 'text-indigo-400' : 'text-slate-500'
                  }`}
                />
                <span>{item.label}</span>
                {item.active && (
                  <span className="ml-auto w-1.5 h-1.5 rounded-full bg-indigo-400" />
                )}
              </Link>
            );
          })}
        </nav>

        {/* Footer info in sidebar */}
        <div className="p-3 border-t border-slate-800/80">
          <div className="p-2.5 rounded-xl bg-slate-900/60 border border-slate-800 flex items-center gap-2.5 text-xs text-slate-400">
            <ShieldCheck className="w-4 h-4 text-emerald-400 shrink-0" />
            <div className="flex flex-col min-w-0">
              <span className="text-[11px] font-medium text-slate-300 truncate">
                Phase 2 Engine
              </span>
              <span className="text-[10px] text-slate-500">
                Workspace & Task Active
              </span>
            </div>
          </div>
        </div>
      </aside>

      {/* Main Layout Area */}
      <div className="flex-1 flex flex-col min-w-0">
        {/* Topbar */}
        <header className="h-16 px-6 border-b border-slate-800/80 bg-[#0c101c]/60 backdrop-blur-md flex items-center justify-between sticky top-0 z-10">
          <div className="flex items-center gap-4">
            <div className="flex items-center gap-2 text-xs text-slate-400">
              <Link
                to="/dashboard"
                onClick={(event) => invalidateForNavigation(event, '/dashboard', location.pathname)}
                className="hover:text-slate-200 transition-colors"
              >
                DevPulse
              </Link>
              <ChevronRight className="w-3.5 h-3.5 text-slate-600" />
              <span className="text-slate-300 font-medium">
                {currentWorkspace?.name || 'Workspace'}
              </span>
              <ChevronRight className="w-3.5 h-3.5 text-slate-600" />
              <span className="text-indigo-400 font-medium">
                {getPageTitle()}
              </span>
            </div>

            {/* Workspace Switcher in Topbar */}
            <div className="flex items-center gap-2">
              <WorkspaceSwitcher />
              {currentWorkspace && currentWorkspaceRole && (
                <span
                  id="topbar-current-role-badge"
                  className={`px-2 py-0.5 rounded-md text-[10px] font-semibold tracking-wide uppercase border ${
                    currentWorkspaceRole === 'OWNER'
                      ? 'bg-amber-500/10 text-amber-400 border-amber-500/20'
                      : currentWorkspaceRole === 'ADMIN'
                      ? 'bg-indigo-500/10 text-indigo-400 border-indigo-500/20'
                      : currentWorkspaceRole === 'MEMBER'
                      ? 'bg-emerald-500/10 text-emerald-400 border-emerald-500/20'
                      : 'bg-slate-500/10 text-slate-400 border-slate-500/20'
                  }`}
                >
                  {currentWorkspaceRole}
                </span>
              )}
            </div>
          </div>

          <div className="flex items-center gap-4">
            <GlobalSearchModal />
            <NotificationBell />

            {/* User Profile Info */}
            <div className="flex items-center gap-2.5 pr-2">
              <div className="w-8 h-8 rounded-full bg-gradient-to-tr from-indigo-600 to-violet-500 text-white font-semibold text-xs flex items-center justify-center shadow-sm">
                {userInitial}
              </div>
              <div className="flex flex-col text-right hidden sm:flex">
                <span className="text-xs font-medium text-white truncate max-w-[160px]">
                  {user?.name || 'Developer'}
                </span>
                <span className="text-[11px] text-slate-400 truncate max-w-[160px]">
                  {user?.email}
                </span>
              </div>
            </div>

            {/* Logout Action */}
            <button
              type="button"
              id="dashboard-logout-button"
              onClick={handleLogout}
              disabled={isLoggingOut}
              className="inline-flex items-center gap-2 px-3 py-1.5 text-xs font-medium text-slate-300 hover:text-white bg-slate-800/80 hover:bg-slate-800 border border-slate-700/80 rounded-lg transition-colors cursor-pointer disabled:opacity-60 disabled:cursor-not-allowed"
            >
              <LogOut className="w-3.5 h-3.5" />
              <span>{isLoggingOut ? 'Signing out...' : 'Sign out'}</span>
            </button>
          </div>
        </header>

        {/* Main Content Area */}
        <main className="flex-1 p-6 md:p-8 overflow-y-auto">
          <div className="max-w-6xl mx-auto space-y-6">
            <Outlet />
          </div>
        </main>
      </div>

      {/* Workspace Creation Modal */}
      <CreateWorkspaceModal
        isOpen={isCreateWsModalOpen}
        onClose={() => setIsCreateWsModalOpen(false)}
      />
    </div>
  );
};
