from datetime import date, datetime, time, timedelta, timezone as dt_timezone
from uuid import UUID

from django.core import signing
from django.db.models import Q
from django.http import Http404
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle
from rest_framework.views import APIView

from workspaces.models import WorkspaceMembership
from .models import AuditLog


class AuditReadThrottle(UserRateThrottle):
    scope = 'audit_read'
    rate = '120/min'


FIELDS = ('id', 'occurred_at', 'scope', 'workspace_id', 'actor_id', 'project_id',
          'action', 'object_type', 'object_id', 'safe_label', 'details')
PARAMS = {'actor_id', 'action', 'object_type', 'date_from', 'date_to', 'page_size', 'cursor'}


def encode_cursor(payload):
    return signing.dumps(payload, salt='audit.keyset')


def decode_cursor(value):
    return signing.loads(value, salt='audit.keyset', max_age=86400)


def filtered_page(queryset, params):
    if set(params) - PARAMS or any(len(params.getlist(key)) != 1 for key in params):
        raise ValidationError('Unsupported or duplicate query parameter.')
    if any(len(value) > 1024 for value in params.values()):
        raise ValidationError('Query parameter too long.')
    try:
        end = date.fromisoformat(params.get('date_to', timezone.now().astimezone(dt_timezone.utc).date().isoformat()))
        start = date.fromisoformat(params.get('date_from', (end - timedelta(days=179)).isoformat()))
        for key, parsed in [('date_from', start), ('date_to', end)]:
            if key in params and params[key] != parsed.isoformat():
                raise ValueError()
        if not 0 <= (end - start).days < 180:
            raise ValueError()
        size = int(params.get('page_size', 50))
        if size < 1:
            raise ValueError()
        size = min(size, 100)
        queryset = queryset.filter(
            occurred_at__gte=datetime.combine(start, time.min, dt_timezone.utc),
            occurred_at__lt=datetime.combine(end + timedelta(days=1), time.min, dt_timezone.utc))
        if 'actor_id' in params:
            queryset = queryset.filter(actor_id=UUID(params['actor_id']))
        for key, choices in [('action', AuditLog.Action.values), ('object_type', AuditLog.ObjectType.values)]:
            if key in params:
                if params[key] not in choices:
                    raise ValueError()
                queryset = queryset.filter(**{key: params[key]})
        if 'cursor' in params:
            cursor = decode_cursor(params['cursor'])
            if not isinstance(cursor, list) or len(cursor) != 2:
                raise ValueError()
            stamp, pk = datetime.fromisoformat(cursor[0]), UUID(cursor[1])
            if timezone.is_naive(stamp):
                raise ValueError()
            queryset = queryset.filter(Q(occurred_at__lt=stamp) | Q(occurred_at=stamp, id__lt=pk))
    except (ValueError, TypeError, OverflowError, signing.BadSignature):
        raise ValidationError('Invalid audit filter or cursor.')
    rows = list(queryset.order_by('-occurred_at', '-id').values(*FIELDS)[:size + 1])
    next_cursor = None
    if len(rows) > size:
        rows = rows[:size]
        last = rows[-1]
        next_cursor = encode_cursor([last['occurred_at'].isoformat(), str(last['id'])])
    return rows, next_cursor


class WorkspaceAuditView(APIView):
    permission_classes = [IsAuthenticated]
    throttle_classes = [AuditReadThrottle]

    def get(self, request, workspace_id):
        membership = WorkspaceMembership.objects.filter(workspace_id=workspace_id, user=request.user).only('role').first()
        if membership is None:
            raise Http404('Workspace not found.')
        if membership.role not in {'OWNER', 'ADMIN'}:
            raise PermissionDenied('Only Owner or Admin can read audit logs.')
        rows, cursor = filtered_page(AuditLog.objects.filter(scope='WORKSPACE', workspace_id=workspace_id), request.query_params)
        ids = {row['actor_id'] for row in rows}
        ids.update(UUID(row['details']['target_id']) for row in rows if 'target_id' in row['details'])
        # One projection query, current members only; never select email or load User objects.
        names = dict(WorkspaceMembership.objects.filter(workspace_id=workspace_id, user_id__in=ids)
                     .values_list('user_id', 'user__name'))
        for row in rows:
            row['actor_name'] = names.get(row['actor_id']) or None
            target = row['details'].get('target_id')
            row['target_name'] = names.get(UUID(target)) or None if target else None
        return Response({'results': rows, 'next_cursor': cursor})


class PersonalAuditView(APIView):
    permission_classes = [IsAuthenticated]
    throttle_classes = [AuditReadThrottle]

    def get(self, request):
        rows, cursor = filtered_page(AuditLog.objects.filter(scope='AUTH', actor_id=request.user.pk), request.query_params)
        return Response({'results': rows, 'next_cursor': cursor})
