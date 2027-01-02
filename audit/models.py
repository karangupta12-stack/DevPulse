import uuid

from django.db import models
from django.utils import timezone


class AuditLog(models.Model):
    class Scope(models.TextChoices):
        AUTH = 'AUTH'
        WORKSPACE = 'WORKSPACE'

    class Action(models.TextChoices):
        LOGIN_SUCCESS = 'LOGIN_SUCCESS'
        LOGIN_FAILED = 'LOGIN_FAILED'
        LOGOUT = 'LOGOUT'
        WORKSPACE_RENAMED = 'WORKSPACE_RENAMED'
        WORKSPACE_DELETED = 'WORKSPACE_DELETED'
        PROJECT_CREATED = 'PROJECT_CREATED'
        PROJECT_DELETED = 'PROJECT_DELETED'
        MEMBER_INVITED = 'MEMBER_INVITED'
        INVITATION_ACCEPTED = 'INVITATION_ACCEPTED'
        MEMBER_ROLE_CHANGED = 'MEMBER_ROLE_CHANGED'
        MEMBER_REMOVED = 'MEMBER_REMOVED'
        TASK_DELETED = 'TASK_DELETED'
        DOCUMENT_DELETED = 'DOCUMENT_DELETED'
        API_REQUEST_DELETED = 'API_REQUEST_DELETED'
        FILE_UPLOADED = 'FILE_UPLOADED'
        FILE_DELETED = 'FILE_DELETED'
        GITHUB_CONNECTED = 'GITHUB_CONNECTED'
        GITHUB_DISCONNECTED = 'GITHUB_DISCONNECTED'
        GITHUB_SYNC_STARTED = 'GITHUB_SYNC_STARTED'
        HEALTH_RECOMPUTED = 'HEALTH_RECOMPUTED'
        DEPLOYMENT_RECORDED = 'DEPLOYMENT_RECORDED'
        DEPLOYMENT_DELETED = 'DEPLOYMENT_DELETED'
        SECURITY_RESCAN = 'SECURITY_RESCAN'
        SECURITY_TASK_CREATED = 'SECURITY_TASK_CREATED'
        SECURITY_LINK_CONFIRMED = 'SECURITY_LINK_CONFIRMED'
        SECURITY_SCAN_CREATED = 'SECURITY_SCAN_CREATED'
        SECURITY_SCAN_DELETED = 'SECURITY_SCAN_DELETED'
        SECURITY_AI_REQUESTED = 'SECURITY_AI_REQUESTED'

    class ObjectType(models.TextChoices):
        USER = 'USER'
        WORKSPACE = 'WORKSPACE'
        PROJECT = 'PROJECT'
        INVITATION = 'INVITATION'
        MEMBER = 'MEMBER'
        TASK = 'TASK'
        DOCUMENT = 'DOCUMENT'
        API_REQUEST = 'API_REQUEST'
        FILE = 'FILE'
        GITHUB = 'GITHUB'
        HEALTH = 'HEALTH'
        DEPLOYMENT = 'DEPLOYMENT'
        SCAN = 'SCAN'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    occurred_at = models.DateTimeField(default=timezone.now, editable=False)
    scope = models.CharField(max_length=9, choices=Scope.choices)
    workspace_id = models.UUIDField(null=True, blank=True)
    actor_id = models.UUIDField(null=True, blank=True)
    project_id = models.UUIDField(null=True, blank=True)
    action = models.CharField(max_length=24, choices=Action.choices)
    object_type = models.CharField(max_length=12, choices=ObjectType.choices)
    object_id = models.UUIDField(null=True, blank=True)
    safe_label = models.CharField(max_length=120, blank=True, default='')
    details = models.JSONField(default=dict)

    class Meta:
        ordering = ['-occurred_at', '-id']
        indexes = [
            models.Index(fields=['workspace_id', '-occurred_at', '-id'], name='audit_workspace_time'),
            models.Index(fields=['actor_id', '-occurred_at', '-id'], name='audit_actor_time'),
            models.Index(fields=['occurred_at'], name='audit_retention_time'),
        ]
        constraints = [
            models.CheckConstraint(condition=(
                models.Q(scope='AUTH', workspace_id__isnull=True, project_id__isnull=True)
                | models.Q(scope='WORKSPACE', workspace_id__isnull=False, actor_id__isnull=False)
            ), name='audit_scope_context'),
            models.CheckConstraint(condition=(
                models.Q(action='LOGIN_FAILED', scope='AUTH', actor_id__isnull=True, object_id__isnull=True)
                | (~models.Q(action='LOGIN_FAILED') & models.Q(actor_id__isnull=False, object_id__isnull=False))
            ), name='audit_actor_context'),
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding or kwargs.get('force_update') or kwargs.get('update_fields'):
            raise ValueError('Audit rows cannot be updated.')
        kwargs['force_insert'] = True
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError('Audit rows cannot be deleted through instances.')
