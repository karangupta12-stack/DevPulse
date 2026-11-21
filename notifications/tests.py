from datetime import timedelta
from unittest.mock import patch

from asgiref.sync import sync_to_async
from channels.routing import URLRouter
from channels.testing import WebsocketCommunicator
from django.contrib.auth import get_user_model
from django.test import TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from notifications.events import notify_task_assigned, notify_task_status_changed
from notifications.models import Notification, WebSocketTicket
from notifications.routing import websocket_urlpatterns
from notifications.services import (
    create_notification,
    serialize_notification_payload,
)
from workspaces.models import Project, Task, Workspace, WorkspaceMembership

User = get_user_model()


class NotificationServiceTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            email="owner@example.com",
            name="Owner",
            password="Password123!",
        )
        self.member = User.objects.create_user(
            email="member@example.com",
            name="Member",
            password="Password123!",
        )
        self.outsider = User.objects.create_user(
            email="outsider@example.com",
            name="Outsider",
            password="Password123!",
        )
        self.workspace = Workspace.objects.create(name="Engineering", owner=self.owner)
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.member,
            role=WorkspaceMembership.RoleChoices.MEMBER,
        )
        self.project = Project.objects.create(
            workspace=self.workspace,
            name="Backend API",
        )
        self.task = Task.objects.create(
            project=self.project,
            title="Setup database",
            assignee=self.member,
        )

    def test_service_creates_notification_successfully(self):
        notification = create_notification(
            recipient=self.member,
            actor=self.owner,
            notification_type=Notification.NotificationType.TASK_ASSIGNED,
            title="Assigned to Task",
            message="You were assigned to Setup database",
            target_type="TASK",
            target_id=self.task.id,
            workspace=self.workspace,
        )
        self.assertIsNotNone(notification)
        self.assertEqual(notification.recipient, self.member)
        self.assertEqual(notification.actor, self.owner)
        self.assertEqual(
            notification.notification_type,
            Notification.NotificationType.TASK_ASSIGNED,
        )
        self.assertFalse(notification.is_read)
        self.assertEqual(Notification.objects.count(), 1)

    def test_service_self_notification_rejected(self):
        notification = create_notification(
            recipient=self.owner,
            actor=self.owner,
            notification_type=Notification.NotificationType.TASK_ASSIGNED,
            title="Self Assigned",
            message="Self assigned message",
            target_type="TASK",
            target_id=self.task.id,
            workspace=self.workspace,
        )
        self.assertIsNone(notification)
        self.assertEqual(Notification.objects.count(), 0)

    def test_service_duplicate_rejected(self):
        notification1 = create_notification(
            recipient=self.member,
            actor=self.owner,
            notification_type=Notification.NotificationType.TASK_ASSIGNED,
            title="Assigned to Task",
            message="You were assigned",
            target_type="TASK",
            target_id=self.task.id,
            workspace=self.workspace,
        )
        self.assertIsNotNone(notification1)
        self.assertEqual(Notification.objects.count(), 1)

        # Duplicate attempt
        notification2 = create_notification(
            recipient=self.member,
            actor=self.owner,
            notification_type=Notification.NotificationType.TASK_ASSIGNED,
            title="Assigned to Task",
            message="You were assigned",
            target_type="TASK",
            target_id=self.task.id,
            workspace=self.workspace,
        )
        self.assertIsNone(notification2)
        self.assertEqual(Notification.objects.count(), 1)

    def test_service_unauthorized_recipient_rejected(self):
        notification = create_notification(
            recipient=self.outsider,
            actor=self.owner,
            notification_type=Notification.NotificationType.TASK_ASSIGNED,
            title="Unauthorized Notification",
            message="You are not in this workspace",
            target_type="TASK",
            target_id=self.task.id,
            workspace=self.workspace,
        )
        self.assertIsNone(notification)
        self.assertEqual(Notification.objects.count(), 0)

    def test_service_invalid_notification_type_rejected(self):
        notification = create_notification(
            recipient=self.member,
            actor=self.owner,
            notification_type="INVALID_TYPE",
            title="Invalid",
            message="Invalid type",
            workspace=self.workspace,
        )
        self.assertIsNone(notification)
        self.assertEqual(Notification.objects.count(), 0)

    @patch("channels.layers.InMemoryChannelLayer.group_send")
    def test_channel_layer_failure_does_not_lose_notification(self, mock_group_send):
        mock_group_send.side_effect = RuntimeError("Channel layer is unavailable")

        notification = create_notification(
            recipient=self.member,
            actor=self.owner,
            notification_type=Notification.NotificationType.TASK_ASSIGNED,
            title="Important Task",
            message="Channel layer failure test",
            target_type="TASK",
            target_id=self.task.id,
            workspace=self.workspace,
        )

        self.assertIsNotNone(notification)
        self.assertTrue(Notification.objects.filter(id=notification.id).exists())


class TaskEventNotificationTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            email="owner@example.com",
            name="Owner",
            password="Password123!",
        )
        self.assignee = User.objects.create_user(
            email="assignee@example.com",
            name="Assignee",
            password="Password123!",
        )
        self.workspace = Workspace.objects.create(name="Product Dev", owner=self.owner)
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.assignee,
            role=WorkspaceMembership.RoleChoices.MEMBER,
        )
        self.project = Project.objects.create(
            workspace=self.workspace,
            name="Sprint 1",
        )
        self.task = Task.objects.create(
            project=self.project,
            title="Design landing page",
            assignee=self.assignee,
            status=Task.StatusChoices.TODO,
        )

    def test_task_assigned_event_notifies_assignee(self):
        notification = notify_task_assigned(self.task, actor=self.owner)
        self.assertIsNotNone(notification)
        self.assertEqual(notification.recipient, self.assignee)
        self.assertEqual(notification.actor, self.owner)
        self.assertEqual(
            notification.notification_type,
            Notification.NotificationType.TASK_ASSIGNED,
        )
        self.assertEqual(notification.target_id, self.task.id)

    def test_task_assigned_to_self_does_not_notify(self):
        self.task.assignee = self.owner
        self.task.save()
        notification = notify_task_assigned(self.task, actor=self.owner)
        self.assertIsNone(notification)
        self.assertEqual(Notification.objects.count(), 0)

    def test_task_status_changed_notifies_assignee(self):
        self.task.status = Task.StatusChoices.IN_PROGRESS
        self.task.save()
        notification = notify_task_status_changed(
            self.task,
            actor=self.owner,
            old_status=Task.StatusChoices.TODO,
        )
        self.assertIsNotNone(notification)
        self.assertEqual(notification.recipient, self.assignee)
        self.assertEqual(notification.actor, self.owner)
        self.assertEqual(
            notification.notification_type,
            Notification.NotificationType.TASK_STATUS_CHANGED,
        )

    def test_task_status_changed_by_assignee_does_not_notify_self(self):
        self.task.status = Task.StatusChoices.DONE
        self.task.save()
        notification = notify_task_status_changed(
            self.task,
            actor=self.assignee,
            old_status=Task.StatusChoices.IN_PROGRESS,
        )
        self.assertIsNone(notification)
        self.assertEqual(Notification.objects.count(), 0)

    def test_task_status_changed_without_assignee_does_not_notify(self):
        self.task.assignee = None
        self.task.save()
        notification = notify_task_status_changed(
            self.task,
            actor=self.owner,
            old_status=Task.StatusChoices.TODO,
        )
        self.assertIsNone(notification)
        self.assertEqual(Notification.objects.count(), 0)

    def test_task_reassignment_not_suppressed(self):
        # 1. Assign task to assignee
        notif1 = notify_task_assigned(self.task, actor=self.owner)
        self.assertIsNotNone(notif1)
        self.assertEqual(Notification.objects.filter(recipient=self.assignee).count(), 1)

        # 2. Duplicate assignment attempt without state change should be suppressed
        dup = notify_task_assigned(self.task, actor=self.owner)
        self.assertIsNone(dup)
        self.assertEqual(Notification.objects.filter(recipient=self.assignee).count(), 1)

        # 3. Unassign task
        self.task.assignee = None
        self.task.save()

        # 4. Re-assign task to assignee (assign -> unassign -> assign again)
        self.task.assignee = self.assignee
        self.task.save()
        notif2 = notify_task_assigned(self.task, actor=self.owner)
        self.assertIsNotNone(notif2)
        self.assertNotEqual(notif1.id, notif2.id)
        self.assertEqual(Notification.objects.filter(recipient=self.assignee).count(), 2)


class NotificationRESTAPITests(APITestCase):
    def setUp(self):
        self.user_a = User.objects.create_user(
            email="usera@example.com",
            name="User A",
            password="Password123!",
        )
        self.user_b = User.objects.create_user(
            email="userb@example.com",
            name="User B",
            password="Password123!",
        )
        self.list_url = reverse("notification-list")
        self.unread_count_url = reverse("notification-unread-count")
        self.read_all_url = reverse("notification-read-all")
        self.ws_ticket_url = reverse("notification-ws-ticket")

    def test_notification_list_user_isolation(self):
        notif_a = Notification.objects.create(
            recipient=self.user_a,
            actor=self.user_b,
            notification_type=Notification.NotificationType.TASK_ASSIGNED,
            title="Task for A",
            message="Content for A",
        )
        Notification.objects.create(
            recipient=self.user_b,
            actor=self.user_a,
            notification_type=Notification.NotificationType.TASK_ASSIGNED,
            title="Task for B",
            message="Content for B",
        )

        self.client.force_authenticate(user=self.user_a)
        response = self.client.get(self.list_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        results = response.data["results"]
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["id"], str(notif_a.id))
        self.assertEqual(results[0]["title"], "Task for A")

    def test_notification_list_pagination_and_ordering(self):
        self.client.force_authenticate(user=self.user_a)
        now = timezone.now()
        for i in range(25):
            notif = Notification.objects.create(
                recipient=self.user_a,
                actor=self.user_b,
                notification_type=Notification.NotificationType.TASK_ASSIGNED,
                title=f"Notification {i}",
                message=f"Message {i}",
            )
            Notification.objects.filter(id=notif.id).update(
                created_at=now + timedelta(seconds=i)
            )

        response = self.client.get(self.list_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 25)
        self.assertEqual(len(response.data["results"]), 20)
        self.assertIsNotNone(response.data["next"])
        # Newest first
        self.assertEqual(response.data["results"][0]["title"], "Notification 24")

    def test_unread_count(self):
        self.client.force_authenticate(user=self.user_a)
        Notification.objects.create(
            recipient=self.user_a,
            actor=self.user_b,
            notification_type=Notification.NotificationType.TASK_ASSIGNED,
            title="Unread 1",
            is_read=False,
        )
        Notification.objects.create(
            recipient=self.user_a,
            actor=self.user_b,
            notification_type=Notification.NotificationType.TASK_ASSIGNED,
            title="Unread 2",
            is_read=False,
        )
        Notification.objects.create(
            recipient=self.user_a,
            actor=self.user_b,
            notification_type=Notification.NotificationType.TASK_ASSIGNED,
            title="Read 1",
            is_read=True,
        )

        response = self.client.get(self.unread_count_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["unread_count"], 2)

    def test_mark_notification_read(self):
        self.client.force_authenticate(user=self.user_a)
        notif = Notification.objects.create(
            recipient=self.user_a,
            actor=self.user_b,
            notification_type=Notification.NotificationType.TASK_ASSIGNED,
            title="To be read",
            is_read=False,
        )

        read_url = reverse("notification-mark-read", kwargs={"pk": notif.id})
        response = self.client.patch(read_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data["is_read"])
        notif.refresh_from_db()
        self.assertTrue(notif.is_read)

    def test_mark_other_users_notification_read_returns_404(self):
        self.client.force_authenticate(user=self.user_a)
        notif_b = Notification.objects.create(
            recipient=self.user_b,
            actor=self.user_a,
            notification_type=Notification.NotificationType.TASK_ASSIGNED,
            title="User B notification",
            is_read=False,
        )

        read_url = reverse("notification-mark-read", kwargs={"pk": notif_b.id})
        response = self.client.patch(read_url)
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        notif_b.refresh_from_db()
        self.assertFalse(notif_b.is_read)

    def test_mark_all_notifications_read(self):
        self.client.force_authenticate(user=self.user_a)
        Notification.objects.create(
            recipient=self.user_a,
            notification_type=Notification.NotificationType.TASK_ASSIGNED,
            title="Unread A1",
            is_read=False,
        )
        Notification.objects.create(
            recipient=self.user_a,
            notification_type=Notification.NotificationType.TASK_ASSIGNED,
            title="Unread A2",
            is_read=False,
        )
        notif_b = Notification.objects.create(
            recipient=self.user_b,
            notification_type=Notification.NotificationType.TASK_ASSIGNED,
            title="Unread B1",
            is_read=False,
        )

        response = self.client.patch(self.read_all_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["marked_read"], 2)
        self.assertEqual(
            Notification.objects.filter(recipient=self.user_a, is_read=False).count(),
            0,
        )
        notif_b.refresh_from_db()
        self.assertFalse(notif_b.is_read)

    def test_ws_ticket_endpoint(self):
        self.client.force_authenticate(user=self.user_a)
        response = self.client.post(self.ws_ticket_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("ticket", response.data)
        self.assertIn("expires_at", response.data)
        raw_ticket = response.data["ticket"]
        import hashlib
        ticket_hash = hashlib.sha256(raw_ticket.encode("utf-8")).hexdigest()
        ticket = WebSocketTicket.objects.get(ticket=ticket_hash)
        self.assertEqual(ticket.user, self.user_a)
        self.assertFalse(ticket.is_used)
        # Ensure raw ticket is NOT stored in plain text
        self.assertFalse(WebSocketTicket.objects.filter(ticket=raw_ticket).exists())

    def test_ws_ticket_cleanup_on_create(self):
        now = timezone.now()
        WebSocketTicket.objects.create(
            user=self.user_a,
            ticket="expired_hash_1",
            expires_at=now - timedelta(seconds=10),
            is_used=False,
        )
        WebSocketTicket.objects.create(
            user=self.user_a,
            ticket="used_hash_1",
            expires_at=now + timedelta(seconds=60),
            is_used=True,
        )
        self.client.force_authenticate(user=self.user_a)
        response = self.client.post(self.ws_ticket_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(WebSocketTicket.objects.filter(ticket="expired_hash_1").exists())
        self.assertFalse(WebSocketTicket.objects.filter(ticket="used_hash_1").exists())
        self.assertEqual(WebSocketTicket.objects.count(), 1)


class WebSocketConsumerTests(TransactionTestCase):
    def setUp(self):
        self.user_a = User.objects.create_user(
            email="wsa@example.com",
            name="WS User A",
            password="Password123!",
        )
        self.user_b = User.objects.create_user(
            email="wsb@example.com",
            name="WS User B",
            password="Password123!",
        )
        self.application = URLRouter(websocket_urlpatterns)

    async def _create_ticket(self, user, expired=False, used=False):
        now = timezone.now()
        expires_at = (
            now - timedelta(seconds=10)
            if expired
            else now + timedelta(seconds=60)
        )
        import hashlib
        import secrets

        raw_ticket = secrets.token_urlsafe(32)
        ticket_hash = hashlib.sha256(raw_ticket.encode("utf-8")).hexdigest()
        ticket = await sync_to_async(WebSocketTicket.objects.create)(
            user=user,
            ticket=ticket_hash,
            expires_at=expires_at,
            is_used=used,
        )
        ticket.raw_ticket = raw_ticket
        return ticket

    def _websocket(self, ticket, application=None, headers=None):
        return WebsocketCommunicator(
            application or self.application,
            "/ws/notifications/",
            subprotocols=[
                "projectos.notifications",
                f"projectos.ticket.{ticket}",
            ],
            headers=headers,
        )

    async def test_anonymous_websocket_rejected(self):
        communicator = WebsocketCommunicator(self.application, "/ws/notifications/")
        connected, _ = await communicator.connect()
        self.assertFalse(connected)
        await communicator.disconnect()

    async def test_invalid_ticket_rejected(self):
        communicator = self._websocket("non-existent-ticket-value")
        connected, _ = await communicator.connect()
        self.assertFalse(connected)
        await communicator.disconnect()

    async def test_query_ticket_rejected(self):
        ticket = await self._create_ticket(self.user_a)
        communicator = WebsocketCommunicator(
            self.application,
            f"/ws/notifications/?ticket={ticket.raw_ticket}",
        )
        connected, _ = await communicator.connect()
        self.assertFalse(connected)
        await communicator.disconnect()

    async def test_ticket_subprotocol_accepted_without_url_ticket(self):
        ticket = await self._create_ticket(self.user_a)
        communicator = self._websocket(ticket.raw_ticket)
        connected, protocol = await communicator.connect()
        self.assertTrue(connected)
        self.assertEqual(protocol, "projectos.notifications")
        await communicator.disconnect()

    async def test_expired_ticket_rejected(self):
        ticket = await self._create_ticket(self.user_a, expired=True)
        communicator = self._websocket(ticket.raw_ticket)
        connected, _ = await communicator.connect()
        self.assertFalse(connected)
        await communicator.disconnect()

    async def test_reused_ticket_rejected(self):
        ticket = await self._create_ticket(self.user_a)

        comm1 = self._websocket(ticket.raw_ticket)
        connected1, _ = await comm1.connect()
        self.assertTrue(connected1)
        await comm1.disconnect()

        # Reusing the ticket must fail
        comm2 = self._websocket(ticket.raw_ticket)
        connected2, _ = await comm2.connect()
        self.assertFalse(connected2)
        await comm2.disconnect()

    async def test_authenticated_delivery_and_payload(self):
        ticket = await self._create_ticket(self.user_a)
        communicator = self._websocket(ticket.raw_ticket)
        connected, _ = await communicator.connect()
        self.assertTrue(connected)

        notification = await sync_to_async(Notification.objects.create)(
            recipient=self.user_a,
            actor=self.user_b,
            notification_type=Notification.NotificationType.TASK_ASSIGNED,
            title="Live Notification",
            message="Live delivery payload test",
            target_type="TASK",
        )

        from channels.layers import get_channel_layer

        channel_layer = get_channel_layer()
        await channel_layer.group_send(
            f"user_{self.user_a.id}",
            {
                "type": "notification.message",
                "notification": serialize_notification_payload(notification),
            },
        )

        response = await communicator.receive_json_from(timeout=2)
        self.assertEqual(response["id"], str(notification.id))
        self.assertEqual(
            response["type"], Notification.NotificationType.TASK_ASSIGNED
        )
        self.assertEqual(response["title"], "Live Notification")
        self.assertEqual(response["message"], "Live delivery payload test")
        self.assertFalse(response["is_read"])
        await communicator.disconnect()

    async def test_group_isolation(self):
        ticket_a = await self._create_ticket(self.user_a)
        ticket_b = await self._create_ticket(self.user_b)

        comm_a = self._websocket(ticket_a.raw_ticket)
        comm_b = self._websocket(ticket_b.raw_ticket)

        connected_a, _ = await comm_a.connect()
        connected_b, _ = await comm_b.connect()
        self.assertTrue(connected_a)
        self.assertTrue(connected_b)

        notification_a = await sync_to_async(Notification.objects.create)(
            recipient=self.user_a,
            actor=self.user_b,
            notification_type=Notification.NotificationType.TASK_ASSIGNED,
            title="Private to A",
            message="Secret message for A",
        )

        from channels.layers import get_channel_layer

        channel_layer = get_channel_layer()
        await channel_layer.group_send(
            f"user_{self.user_a.id}",
            {
                "type": "notification.message",
                "notification": serialize_notification_payload(notification_a),
            },
        )

        # Comm A receives it
        msg_a = await comm_a.receive_json_from(timeout=2)
        self.assertEqual(msg_a["title"], "Private to A")

        # Comm B must NOT receive it
        nothing_received = await comm_b.receive_nothing(timeout=0.5)
        self.assertTrue(nothing_received)

        await comm_a.disconnect()
        await comm_b.disconnect()

    async def test_allowed_hosts_origin_validator(self):
        from projectos.asgi import application as asgi_app

        ticket = await self._create_ticket(self.user_a)
        # Valid origin (localhost)
        comm_valid = self._websocket(
            ticket.raw_ticket,
            application=asgi_app,
            headers=[
                (b"host", b"localhost"),
                (b"origin", b"http://localhost"),
            ],
        )
        connected, _ = await comm_valid.connect()
        self.assertTrue(connected)
        await comm_valid.disconnect()

        # Invalid origin
        ticket2 = await self._create_ticket(self.user_a)
        comm_invalid = self._websocket(
            ticket2.raw_ticket,
            application=asgi_app,
            headers=[
                (b"host", b"localhost"),
                (b"origin", b"http://malicious-site.com"),
            ],
        )
        connected2, _ = await comm_invalid.connect()
        self.assertFalse(connected2)
        await comm_invalid.disconnect()
