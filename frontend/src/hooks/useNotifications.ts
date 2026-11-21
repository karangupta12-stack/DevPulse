import { useCallback, useEffect, useRef, useState } from 'react';
import { apiClient } from '../api/axios';
import * as notificationApi from '../api/notifications';
import type {
  Notification,
  NotificationPayload,
} from '../types/notification';

const normalizeNotification = (
  payload: Notification | NotificationPayload
): Notification => {
  const socketPayload = payload as NotificationPayload;
  return {
    id: payload.id,
    notification_type:
      payload.notification_type ?? socketPayload.type ?? 'UNKNOWN',
    title: payload.title,
    message: payload.message,
    target_type: payload.target_type,
    target_id: payload.target_id,
    is_read: payload.is_read,
    created_at: payload.created_at,
  };
};

export interface UseNotificationsResult {
  notifications: Notification[];
  unreadCount: number;
  isLoading: boolean;
  isLoadingMore: boolean;
  hasMore: boolean;
  error: string | null;
  newNotificationId: string | null;
  refresh: () => Promise<void>;
  loadMore: () => Promise<void>;
  markAsRead: (notification: Notification) => Promise<void>;
  markAllAsRead: () => Promise<void>;
}

export const useNotifications = (isOpen: boolean): UseNotificationsResult => {
  const [notifications, setNotifications] = useState<Notification[]>([]);
  const [unreadCount, setUnreadCount] = useState(0);
  const [isLoading, setIsLoading] = useState(false);
  const [isLoadingMore, setIsLoadingMore] = useState(false);
  const [hasMore, setHasMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [newNotificationId, setNewNotificationId] = useState<string | null>(
    null
  );
  const currentPage = useRef(1);
  const hasLoaded = useRef(false);
  const mounted = useRef(true);
  const notificationIds = useRef(new Set<string>());

  const updateCount = useCallback(async () => {
    const count = await notificationApi.getUnreadNotificationCount();
    if (mounted.current) setUnreadCount(count);
  }, []);

  const refresh = useCallback(async () => {
    setError(null);
    setIsLoading(true);
    try {
      const [page, count] = await Promise.all([
        notificationApi.getNotifications(1),
        notificationApi.getUnreadNotificationCount(),
      ]);
      if (!mounted.current) return;
      setNotifications(page.results.map(normalizeNotification));
      notificationIds.current = new Set(page.results.map((item) => item.id));
      setUnreadCount(count);
      setHasMore(page.next !== null);
      currentPage.current = 1;
      hasLoaded.current = true;
    } catch (requestError: unknown) {
      if (!mounted.current) return;
      setError(
        requestError instanceof Error
          ? requestError.message
          : 'Unable to load notifications.'
      );
    } finally {
      if (mounted.current) setIsLoading(false);
    }
  }, []);

  const loadMore = useCallback(async () => {
    if (isLoadingMore || !hasMore) return;
    const nextPage = currentPage.current + 1;
    setIsLoadingMore(true);
    setError(null);
    try {
      const page = await notificationApi.getNotifications(nextPage);
      if (!mounted.current) return;
      const newItems = page.results
        .map(normalizeNotification)
        .filter((item) => !notificationIds.current.has(item.id));
      newItems.forEach((item) => notificationIds.current.add(item.id));
      setNotifications((current) => [...current, ...newItems]);
      currentPage.current = nextPage;
      setHasMore(page.next !== null);
    } catch (requestError: unknown) {
      if (mounted.current) {
        setError(
          requestError instanceof Error
            ? requestError.message
            : 'Unable to load more notifications.'
        );
      }
    } finally {
      if (mounted.current) setIsLoadingMore(false);
    }
  }, [hasMore, isLoadingMore]);

  const markAsRead = useCallback(
    async (notification: Notification) => {
      if (notification.is_read) return;
      await notificationApi.markNotificationRead(notification.id);
      setNotifications((current) =>
        current.map((item) =>
          item.id === notification.id ? { ...item, is_read: true } : item
        )
      );
      setUnreadCount((count) => Math.max(0, count - 1));
    },
    []
  );

  const markAllAsRead = useCallback(async () => {
    await notificationApi.markAllNotificationsRead();
    setNotifications((current) =>
      current.map((item) => ({ ...item, is_read: true }))
    );
    setUnreadCount(0);
  }, []);

  useEffect(() => {
    mounted.current = true;
    void updateCount().catch(() => {
      // The list provides a retryable error state when opened.
    });

    let active = true;
    let socket: WebSocket | null = null;
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
    let stableConnectionTimer: ReturnType<typeof setTimeout> | null = null;
    let reconnectAttempt = 0;
    let hasConnected = false;

    const scheduleReconnect = () => {
      if (!active || reconnectTimer) return;
      const delay = Math.min(1000 * 2 ** reconnectAttempt, 30000);
      reconnectAttempt += 1;
      reconnectTimer = setTimeout(() => {
        reconnectTimer = null;
        void connect();
      }, delay);
    };

    const connect = async () => {
      if (!active) return;
      try {
        const { ticket } =
          await notificationApi.createNotificationWebSocketTicket();
        if (!active) return;
        const socketUrl = new URL(
          '/ws/notifications/',
          apiClient.defaults.baseURL || window.location.origin
        );
        socketUrl.protocol = socketUrl.protocol === 'https:' ? 'wss:' : 'ws:';
        socket = new WebSocket(socketUrl, [
          'projectos.notifications',
          `projectos.ticket.${ticket}`,
        ]);
        socket.onopen = () => {
          stableConnectionTimer = setTimeout(() => {
            reconnectAttempt = 0;
            stableConnectionTimer = null;
          }, 10000);
          if (hasConnected) {
            void refresh();
          } else {
            hasConnected = true;
            void updateCount().catch(() => {
              // The next reconnect or list refresh will reconcile the count.
            });
          }
        };
        socket.onmessage = (event: MessageEvent<string>) => {
          try {
            const incoming = normalizeNotification(
              JSON.parse(event.data) as NotificationPayload
            );
            if (notificationIds.current.has(incoming.id)) return;
            notificationIds.current.add(incoming.id);
            setNotifications((current) => [incoming, ...current]);
            setNewNotificationId(incoming.id);
            if (!incoming.is_read) {
              setUnreadCount((count) => count + 1);
            }
          } catch {
            // Ignore malformed push payloads; REST remains the source of truth.
          }
        };
        socket.onclose = () => {
          if (stableConnectionTimer) clearTimeout(stableConnectionTimer);
          stableConnectionTimer = null;
          scheduleReconnect();
        };
        socket.onerror = () => socket?.close();
      } catch {
        scheduleReconnect();
      }
    };

    void connect();
    return () => {
      active = false;
      mounted.current = false;
      if (reconnectTimer) clearTimeout(reconnectTimer);
      if (stableConnectionTimer) clearTimeout(stableConnectionTimer);
      socket?.close();
    };
  }, [refresh, updateCount]);

  useEffect(() => {
    if (isOpen && !hasLoaded.current) void refresh();
  }, [isOpen, refresh]);

  return {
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
  };
};
