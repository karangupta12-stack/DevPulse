import logging
from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.db import transaction

from workspaces.models import Task, Workspace, WorkspaceMembership
from .models import Notification

logger = logging.getLogger(__name__)


def serialize_notification_payload(notification):
    return {
        "id": str(notification.id),
        "type": notification.notification_type,
        "title": notification.title,
        "message": notification.message,
        "target_type": notification.target_type,
        "target_id": str(notification.target_id) if notification.target_id else None,
        "is_read": notification.is_read,
        "created_at": notification.created_at.isoformat(),
    }


def dispatch_notification(notification):
    try:
        channel_layer = get_channel_layer()
        if not channel_layer:
            return
        group_name = f"user_{notification.recipient_id}"
        payload = serialize_notification_payload(notification)
        async_to_sync(channel_layer.group_send)(
            group_name,
            {
                "type": "notification.message",
                "notification": payload,
            },
        )
    except Exception as exc:
        logger.exception("Failed to dispatch notification to channel layer: %s", exc)


def is_user_authorized_member(user, workspace=None, project=None):
    if not user:
        return False
    if project and not workspace:
        workspace = project.workspace
    if not workspace:
        return True
    if workspace.owner_id == user.id:
        return True
    return WorkspaceMembership.objects.filter(workspace=workspace, user=user).exists()


def create_notification(
    *,
    recipient,
    actor=None,
    notification_type,
    title,
    message="",
    target_type="",
    target_id=None,
    workspace=None,
    project=None,
):
    if not recipient:
        return None

    # Validate notification_type against whitelisted choices
    valid_types = {choice[0] for choice in Notification.NotificationType.choices}
    if notification_type not in valid_types:
        return None

    # No self-notifications
    if actor and actor.id == recipient.id:
        return None

    # Determine workspace/project context if not provided
    if not workspace:
        if project:
            workspace = project.workspace
        elif target_type == "TASK" and target_id:
            task = Task.objects.select_related("project__workspace").filter(id=target_id).first()
            if task:
                workspace = task.project.workspace

    # Only notify users who are authorized members of the project/workspace
    if workspace and not is_user_authorized_member(recipient, workspace=workspace):
        return None

    # Prevent duplicates
    duplicate_qs = Notification.objects.filter(
        recipient=recipient,
        notification_type=notification_type,
        target_type=target_type,
        target_id=target_id,
        is_read=False,
    )
    if notification_type == Notification.NotificationType.TASK_ASSIGNED:
        if duplicate_qs.exists():
            return None
    else:
        if duplicate_qs.filter(title=title, message=message).exists():
            return None

    with transaction.atomic():
        notification = Notification.objects.create(
            recipient=recipient,
            actor=actor,
            notification_type=notification_type,
            title=title,
            message=message,
            target_type=target_type,
            target_id=target_id,
        )
        transaction.on_commit(lambda: dispatch_notification(notification))

    return notification

