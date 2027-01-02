"""Trusted internal inserts. No caller-provided request data or names belong here."""
import json
import time
from uuid import UUID

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from rest_framework.exceptions import APIException

from .models import AuditLog


# action -> (scope, object type, exact detail keys)
POLICY = {
    'LOGIN_SUCCESS': ('AUTH', 'USER', set()),
    'LOGIN_FAILED': ('AUTH', 'USER', set()),
    'LOGOUT': ('AUTH', 'USER', set()),
    'WORKSPACE_RENAMED': ('WORKSPACE', 'WORKSPACE', set()),
    'WORKSPACE_DELETED': ('WORKSPACE', 'WORKSPACE', set()),
    'PROJECT_CREATED': ('WORKSPACE', 'PROJECT', set()),
    'PROJECT_DELETED': ('WORKSPACE', 'PROJECT', set()),
    'MEMBER_INVITED': ('WORKSPACE', 'INVITATION', {'role'}),
    'INVITATION_ACCEPTED': ('WORKSPACE', 'INVITATION', {'role'}),
    'MEMBER_ROLE_CHANGED': ('WORKSPACE', 'MEMBER', {'target_id', 'old_role', 'new_role'}),
    'MEMBER_REMOVED': ('WORKSPACE', 'MEMBER', {'target_id'}),
    'TASK_DELETED': ('WORKSPACE', 'TASK', {'task_number'}),
    'DOCUMENT_DELETED': ('WORKSPACE', 'DOCUMENT', set()),
    'API_REQUEST_DELETED': ('WORKSPACE', 'API_REQUEST', set()),
    'FILE_UPLOADED': ('WORKSPACE', 'FILE', set()),
    'FILE_DELETED': ('WORKSPACE', 'FILE', set()),
    'GITHUB_CONNECTED': ('WORKSPACE', 'GITHUB', set()),
    'GITHUB_DISCONNECTED': ('WORKSPACE', 'GITHUB', set()),
    'GITHUB_SYNC_STARTED': ('WORKSPACE', 'GITHUB', set()),
    'HEALTH_RECOMPUTED': ('WORKSPACE', 'HEALTH', set()),
    'DEPLOYMENT_RECORDED': ('WORKSPACE', 'DEPLOYMENT', {'environment', 'status', 'backdated'}),
    'DEPLOYMENT_DELETED': ('WORKSPACE', 'DEPLOYMENT', {'environment', 'status'}),
    'SECURITY_RESCAN': ('WORKSPACE', 'SCAN', {'target_id'}),
    'SECURITY_TASK_CREATED': ('WORKSPACE', 'TASK', {'target_id', 'task_number'}),
    'SECURITY_LINK_CONFIRMED': ('WORKSPACE', 'TASK', {'target_id', 'task_number'}),
    'SECURITY_SCAN_CREATED': ('WORKSPACE', 'SCAN', set()),
    'SECURITY_SCAN_DELETED': ('WORKSPACE', 'SCAN', set()),
    'SECURITY_AI_REQUESTED': ('WORKSPACE', 'SCAN', {'target_id', 'provider'}),
}
ROLES = {'OWNER', 'ADMIN', 'MEMBER', 'VIEWER'}


class AuditUnavailable(APIException):
    status_code = 503
    default_detail = 'Required audit storage is unavailable.'


def identifier(value):
    return None if value is None else UUID(str(value))


def record_audit(*, actor, action, object_id=None, workspace_id=None, project_id=None, details=None):
    scope, object_type, keys = POLICY[action]
    actor_id = identifier(actor.pk) if actor is not None and actor.is_authenticated else None
    object_id, workspace_id, project_id = map(identifier, (object_id, workspace_id, project_id))
    if scope == 'AUTH' and (workspace_id or project_id):
        raise ValueError('Auth events cannot have workspace context.')
    if scope == 'WORKSPACE' and (not workspace_id or not actor_id):
        raise ValueError('Workspace events require workspace and actor.')
    if action == 'LOGIN_FAILED':
        if actor is not None or object_id is not None:
            raise ValueError('Failed authentication must be anonymous.')
    elif not actor_id or not object_id:
        raise ValueError('Attributed events require actor and object.')
    if scope == 'AUTH' and action != 'LOGIN_FAILED' and object_id != actor_id:
        raise ValueError('Auth object must be the authenticated actor.')
    if details is not None and not isinstance(details, dict):
        raise ValueError("Invalid audit details.")
    details = {} if details is None else details.copy()
    if set(details) != keys:
        raise ValueError('Invalid audit details.')
    for key, value in details.items():
        if key == 'provider' and value not in ('groq', 'gemini'):
            raise ValueError('Invalid provider.')
        if key == 'environment' and value not in ('DEVELOPMENT', 'STAGING', 'PRODUCTION'):
            raise ValueError('Invalid deployment environment.')
        if key == 'status' and value not in ('SUCCESS', 'FAILED', 'ROLLED_BACK'):
            raise ValueError('Invalid deployment status.')
        if key == 'backdated' and type(value) is not bool:
            raise ValueError('Invalid backdated flag.')
        if key.endswith('role') and value not in ROLES:
            raise ValueError('Invalid role.')
        if key == 'target_id':
            details[key] = str(UUID(str(value)))
        if key == 'task_number' and (type(value) is not int or not 1 <= value <= 2147483647):
            raise ValueError('Invalid task number.')
        if isinstance(value, str) and len(value) > 120:
            raise ValueError('Audit string too long.')
    if len(json.dumps(details).encode('utf-8')) > 1024:
        raise ValueError('Audit details too large.')
    label = f"TASK-{details['task_number']}" if action == 'TASK_DELETED' else object_type
    try:
        return AuditLog.objects.create(scope=scope, actor_id=actor_id, action=action,
            workspace_id=workspace_id, project_id=project_id, object_type=object_type,
            object_id=object_id, safe_label=label, details=details)
    except Exception as exc:
        raise AuditUnavailable() from exc


def record_failed_login():
    """Fixed-window shared-cache budget; cache errors suppress writes, never fail open."""
    try:
        limit = getattr(settings, 'AUDIT_FAILED_LOGIN_LIMIT', 120)
        key = f'audit:failed-login:{int(time.time()) // 60}'
        admitted = 1 if cache.add(key, 1, timeout=120) else cache.incr(key)
        if admitted > limit:
            return
        # Savepoint recovers a failed insert, including under ATOMIC_REQUESTS.
        with transaction.atomic():
            record_audit(actor=None, action='LOGIN_FAILED')
    except Exception:
        # No credential-dependent diagnostics or one-message-per-attempt logging.
        return
