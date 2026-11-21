export type NotificationType = 'TASK_ASSIGNED' | 'TASK_STATUS_CHANGED' | string;

export interface Notification {
  id: string;
  notification_type: NotificationType;
  title: string;
  message: string;
  target_type: string;
  target_id: string | null;
  is_read: boolean;
  created_at: string;
}

export interface NotificationPayload {
  id: string;
  notification_type?: NotificationType;
  type?: NotificationType;
  title: string;
  message: string;
  target_type: string;
  target_id: string | null;
  is_read: boolean;
  created_at: string;
}

export interface NotificationPage {
  count: number;
  next: string | null;
  previous: string | null;
  results: Notification[];
}

export interface WebSocketTicketResponse {
  ticket: string;
  expires_at: string;
}
