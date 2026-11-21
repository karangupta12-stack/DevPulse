from .models import Notification
from .services import create_notification


def notify_task_assigned(task, actor=None):
    if not task.assignee:
        return None
    if actor and task.assignee_id == actor.id:
        return None

    return create_notification(
        recipient=task.assignee,
        actor=actor,
        notification_type=Notification.NotificationType.TASK_ASSIGNED,
        title=f"Assigned to task: {task.title}",
        message=f"You were assigned to task '{task.title}'.",
        target_type="TASK",
        target_id=task.id,
        project=task.project,
        workspace=task.project.workspace,
    )


def notify_task_status_changed(task, actor=None, old_status=None):
    if not task.assignee:
        return None
    if actor and task.assignee_id == actor.id:
        return None

    status_label = task.get_status_display()
    return create_notification(
        recipient=task.assignee,
        actor=actor,
        notification_type=Notification.NotificationType.TASK_STATUS_CHANGED,
        title=f"Task status updated: {task.title}",
        message=f"Task '{task.title}' status was changed to {status_label}.",
        target_type="TASK",
        target_id=task.id,
        project=task.project,
        workspace=task.project.workspace,
    )

