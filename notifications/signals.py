from django.db.models.signals import pre_save
from django.dispatch import receiver

from workspaces.models import Task
from .models import Notification


@receiver(pre_save, sender=Task)
def on_task_pre_save_assignee_change(sender, instance, **kwargs):
    if not instance.pk:
        return
    try:
        old_assignee_id = (
            Task.objects.filter(pk=instance.pk)
            .values_list("assignee_id", flat=True)
            .first()
        )
        if old_assignee_id and old_assignee_id != instance.assignee_id:
            Notification.objects.filter(
                recipient_id=old_assignee_id,
                notification_type=Notification.NotificationType.TASK_ASSIGNED,
                target_type="TASK",
                target_id=instance.pk,
                is_read=False,
            ).update(is_read=True)
    except Exception:
        pass

