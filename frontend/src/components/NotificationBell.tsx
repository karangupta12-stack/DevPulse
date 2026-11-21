import React, { useEffect, useRef, useState } from 'react';
import axios from 'axios';
import {
  Bell,
  CheckCheck,
  CircleCheck,
  Inbox,
  Loader2,
  RefreshCw,
  TriangleAlert,
  UserPlus,
} from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import * as projectApi from '../api/projects';
import * as taskApi from '../api/tasks';
import { useNotifications } from '../hooks/useNotifications';
import { useWorkspace } from '../context/WorkspaceContext';
import type { Notification } from '../types/notification';

const formatRelativeTime = (date: string): string => {
  const elapsedSeconds = Math.max(
    0,
    Math.floor((Date.now() - new Date(date).getTime()) / 1000)
  );
  if (!Number.isFinite(elapsedSeconds)) return '';
  if (elapsedSeconds < 60) return 'just now';
  if (elapsedSeconds < 3600) {
    const minutes = Math.floor(elapsedSeconds / 60);
    return `${minutes} min ago`;
  }
  if (elapsedSeconds < 86400) {
    const hours = Math.floor(elapsedSeconds / 3600);
    return `${hours} hr ago`;
  }
  const days = Math.floor(elapsedSeconds / 86400);
  return `${days} day ago`;
};

const notificationIcon = (type: string) => {
  if (type === 'TASK_ASSIGNED') return UserPlus;
  if (type === 'TASK_STATUS_CHANGED') return RefreshCw;
  return Bell;
};

const getErrorMessage = (error: unknown): string =>
  error instanceof Error ? error.message : 'Something went wrong. Please retry.';

export const NotificationBell: React.FC = () => {
  const navigate = useNavigate();
  const { currentWorkspace, switchWorkspace } = useWorkspace();
  const [isOpen, setIsOpen] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const containerRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const itemRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const {
    notifications,
    unreadCount,
    isLoading,
    isLoadingMore,
    hasMore,
    error,
    newNotificationId,
    refresh,
    loadMore,
    markAsRead,
    markAllAsRead,
  } = useNotifications(isOpen);

  useEffect(() => {
    if (!isOpen) return;
    const handleOutsidePointer = (event: PointerEvent) => {
      if (
        event.target instanceof Node &&
        !containerRef.current?.contains(event.target)
      ) {
        setIsOpen(false);
      }
    };
    document.addEventListener('pointerdown', handleOutsidePointer);
    return () => document.removeEventListener('pointerdown', handleOutsidePointer);
  }, [isOpen]);

  const openProjectForNotification = async (
    notification: Notification
  ): Promise<void> => {
    if (notification.target_type !== 'TASK' || !notification.target_id) return;
    try {
      const task = await taskApi.getTask(notification.target_id);
      const project = await projectApi.getProject(task.project);
      if (
        currentWorkspace?.id !== project.workspace
      ) {
        switchWorkspace(project.workspace);
      }
      navigate('/projects', {
        state: { notificationProjectId: project.id },
      });
    } catch (error: unknown) {
      if (axios.isAxiosError(error) && error.response?.status === 404) return;
      setActionError(getErrorMessage(error));
      setIsOpen(true);
    }
  };

  const handleNotificationClick = async (
    notification: Notification
  ): Promise<void> => {
    setActionError(null);
    try {
      await markAsRead(notification);
    } catch (error: unknown) {
      setActionError(getErrorMessage(error));
      return;
    }
    setIsOpen(false);
    await openProjectForNotification(notification);
  };

  const handleMarkAllAsRead = async (): Promise<void> => {
    setActionError(null);
    try {
      await markAllAsRead();
    } catch (error: unknown) {
      setActionError(getErrorMessage(error));
    }
  };

  const handleKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    if (event.key === 'Escape' && isOpen) {
      event.preventDefault();
      setIsOpen(false);
      triggerRef.current?.focus();
      return;
    }
    if (event.key === 'ArrowDown' && event.target === triggerRef.current) {
      event.preventDefault();
      setIsOpen(true);
      window.setTimeout(() => itemRefs.current[0]?.focus(), 0);
      return;
    }
    const itemIndex = itemRefs.current.findIndex(
      (item) => item === event.target
    );
    if (itemIndex < 0) return;
    let nextIndex: number | null = null;
    if (event.key === 'ArrowDown') nextIndex = itemIndex + 1;
    if (event.key === 'ArrowUp') nextIndex = itemIndex - 1;
    if (event.key === 'Home') nextIndex = 0;
    if (event.key === 'End') nextIndex = notifications.length - 1;
    if (nextIndex !== null) {
      event.preventDefault();
      itemRefs.current[
        Math.max(0, Math.min(notifications.length - 1, nextIndex))
      ]?.focus();
    }
  };

  return (
    <div
      ref={containerRef}
      className="relative"
      onKeyDown={handleKeyDown}
    >
      <button
        ref={triggerRef}
        type="button"
        aria-label={
          unreadCount > 0
            ? `Notifications, ${unreadCount} unread`
            : 'Notifications'
        }
        aria-expanded={isOpen}
        aria-controls="notification-panel"
        onClick={() => {
          setActionError(null);
          setIsOpen((open) => !open);
        }}
        className="relative flex h-9 w-9 items-center justify-center rounded-lg border border-slate-700/80 bg-slate-800/70 text-slate-300 transition-colors hover:bg-slate-800 hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-400 focus-visible:ring-offset-2 focus-visible:ring-offset-[#0c101c]"
      >
        <Bell className="h-4 w-4" aria-hidden="true" />
        <span
          className="absolute -right-1 -top-1 flex h-[18px] min-w-[18px] items-center justify-center rounded-full border-2 border-[#0c101c] bg-rose-500 px-1 text-[9px] font-bold leading-none text-white tabular-nums transition-transform"
          style={{
            transform: unreadCount > 0 ? 'scale(1)' : 'scale(0)',
          }}
          aria-hidden="true"
        >
          {unreadCount > 9 ? '9+' : unreadCount}
        </span>
      </button>

      <span className="sr-only" aria-live="polite" aria-atomic="true">
        {notifications.find((item) => item.id === newNotificationId)?.title
          ? `New notification: ${
              notifications.find((item) => item.id === newNotificationId)?.title
            }`
          : ''}
      </span>

      {isOpen && (
        <section
          id="notification-panel"
          aria-label="Notifications"
          className="absolute right-0 z-30 mt-2 w-[min(24rem,calc(100vw-1rem))] overflow-hidden rounded-xl border border-slate-700/80 bg-[#111625] shadow-2xl shadow-black/40 animate-in fade-in slide-in-from-top-2 duration-150"
        >
          <div className="flex items-center justify-between border-b border-slate-800/80 px-4 py-3">
            <div className="flex items-center gap-2">
              <h2 className="text-sm font-semibold text-white">Notifications</h2>
              <span className="rounded-md border border-slate-700 bg-slate-800/80 px-1.5 py-0.5 text-[10px] font-medium text-slate-400 tabular-nums">
                {unreadCount > 99 ? '99+' : unreadCount}
              </span>
            </div>
            <button
              type="button"
              onClick={() => void handleMarkAllAsRead()}
              disabled={unreadCount === 0}
              className="inline-flex items-center gap-1.5 rounded-md px-2 py-1 text-[11px] font-medium text-indigo-300 transition-colors hover:bg-indigo-500/10 hover:text-indigo-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-400 disabled:cursor-not-allowed disabled:opacity-40"
            >
              <CheckCheck className="h-3.5 w-3.5" aria-hidden="true" />
              Mark all as read
            </button>
          </div>

          {actionError && (
            <div role="alert" className="border-b border-rose-500/20 bg-rose-500/10 px-4 py-2 text-xs text-rose-300">
              {actionError}
            </div>
          )}

          {isLoading ? (
            <div className="space-y-3 p-4" aria-label="Loading notifications">
              {Array.from({ length: 4 }, (_, index) => (
                <div key={index} className="flex animate-pulse gap-3">
                  <div className="h-8 w-8 shrink-0 rounded-lg bg-slate-800" />
                  <div className="min-w-0 flex-1 space-y-2 py-1">
                    <div className="h-3 w-3/4 rounded bg-slate-800" />
                    <div className="h-2.5 w-full rounded bg-slate-800/70" />
                    <div className="h-2 w-14 rounded bg-slate-800/50" />
                  </div>
                </div>
              ))}
            </div>
          ) : error ? (
            <div className="flex flex-col items-center px-6 py-10 text-center">
              <TriangleAlert className="mb-3 h-7 w-7 text-rose-400" aria-hidden="true" />
              <p className="text-sm font-medium text-slate-200">
                Couldn&apos;t load notifications
              </p>
              <p className="mt-1 text-xs text-slate-500">{error}</p>
              <button
                type="button"
                onClick={() => void refresh()}
                className="mt-4 rounded-lg border border-slate-700 bg-slate-800/70 px-3 py-1.5 text-xs font-medium text-slate-200 transition-colors hover:bg-slate-800 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-400"
              >
                Retry
              </button>
            </div>
          ) : notifications.length === 0 ? (
            <div className="flex flex-col items-center px-6 py-10 text-center">
              <div className="mb-3 flex h-11 w-11 items-center justify-center rounded-xl border border-emerald-500/20 bg-emerald-500/10 text-emerald-400">
                <CircleCheck className="h-5 w-5" aria-hidden="true" />
              </div>
              <p className="text-sm font-medium text-slate-200">
                You&apos;re all caught up
              </p>
              <p className="mt-1 text-xs text-slate-500">
                New updates will show up here.
              </p>
            </div>
          ) : (
            <div className="max-h-[min(26rem,calc(100vh-12rem))] overflow-y-auto">
              <ul>
                {notifications.map((notification, index) => {
                  const Icon = notificationIcon(
                    notification.notification_type
                  );
                  return (
                    <li key={notification.id}>
                      <button
                        ref={(element) => {
                          itemRefs.current[index] = element;
                        }}
                        type="button"
                        onClick={() => void handleNotificationClick(notification)}
                        aria-label={`${notification.title}. ${notification.message} ${formatRelativeTime(notification.created_at)}${notification.is_read ? '' : ', unread'}`}
                        className={`flex w-full items-start gap-3 border-b border-slate-800/60 px-4 py-3 text-left transition-colors hover:bg-slate-800/40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-indigo-400 ${
                          notification.id === newNotificationId
                            ? 'animate-[notification-in_300ms_ease-out]'
                            : ''
                        }`}
                      >
                        <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-indigo-500/20 bg-indigo-500/10 text-indigo-300">
                          <Icon className="h-4 w-4" aria-hidden="true" />
                        </span>
                        <span className="min-w-0 flex-1">
                          <span className="flex items-start justify-between gap-2">
                            <span className="line-clamp-2 text-xs font-semibold leading-5 text-slate-100">
                              {notification.title}
                            </span>
                            {!notification.is_read && (
                              <span
                                className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-indigo-400"
                                aria-label="Unread"
                              />
                            )}
                          </span>
                          {notification.message && (
                            <span className="mt-0.5 block line-clamp-2 text-[11px] leading-4 text-slate-400">
                              {notification.message}
                            </span>
                          )}
                          <span className="mt-1.5 block text-[10px] text-slate-500">
                            {formatRelativeTime(notification.created_at)}
                          </span>
                        </span>
                      </button>
                    </li>
                  );
                })}
              </ul>
              {hasMore && (
                <button
                  type="button"
                  onClick={() => void loadMore()}
                  disabled={isLoadingMore}
                  className="flex w-full items-center justify-center gap-2 px-4 py-3 text-xs font-medium text-slate-400 transition-colors hover:bg-slate-800/40 hover:text-slate-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-indigo-400 disabled:opacity-60"
                >
                  {isLoadingMore ? (
                    <>
                      <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                      Loading...
                    </>
                  ) : (
                    <>
                      <Inbox className="h-3.5 w-3.5" aria-hidden="true" />
                      Load more
                    </>
                  )}
                </button>
              )}
            </div>
          )}
        </section>
      )}
    </div>
  );
};
