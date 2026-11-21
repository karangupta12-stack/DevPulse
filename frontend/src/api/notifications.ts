import { apiClient } from './axios';
import type {
  Notification,
  NotificationPage,
  WebSocketTicketResponse,
} from '../types/notification';

export const getNotifications = async (
  page = 1
): Promise<NotificationPage> => {
  const response = await apiClient.get<NotificationPage>('/api/notifications/', {
    params: { page },
  });
  return response.data;
};

export const getUnreadNotificationCount = async (): Promise<number> => {
  const response = await apiClient.get<{ unread_count: number }>(
    '/api/notifications/unread-count/'
  );
  return response.data.unread_count;
};

export const markNotificationRead = async (
  id: string
): Promise<Notification> => {
  const response = await apiClient.patch<Notification>(
    `/api/notifications/${id}/read/`
  );
  return response.data;
};

export const markAllNotificationsRead = async (): Promise<void> => {
  await apiClient.patch('/api/notifications/read-all/');
};

export const createNotificationWebSocketTicket =
  async (): Promise<WebSocketTicketResponse> => {
    const response = await apiClient.post<WebSocketTicketResponse>(
      '/api/notifications/ws-ticket/'
    );
    return response.data;
  };
