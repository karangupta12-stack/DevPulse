from datetime import datetime, timedelta, timezone as utc
from uuid import UUID

from django.core import signing
from django.db import transaction
from django.db.models import Q
from django.http import Http404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import ParseError, PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle
from rest_framework.views import APIView

from audit.services import record_audit
from audit.views import decode_cursor, encode_cursor
from .models import Deployment, Project, WorkspaceMembership


class DeploymentReadThrottle(UserRateThrottle):
    scope = 'deployment_read'
    rate = '60/min'


class DeploymentWriteThrottle(UserRateThrottle):
    scope = 'deployment_write'
    rate = '10/min'


def error(code, detail, status=400):
    return Response({'code': code, 'detail': detail}, status=status)


def project_role(project_id, user, roles):
    project = Project.objects.select_related('workspace').filter(pk=project_id).first()
    if project is None:
        raise Http404
    membership = WorkspaceMembership.objects.filter(workspace_id=project.workspace_id, user=user).only('role').first()
    role = 'OWNER' if project.workspace.owner_id == user.pk else membership.role if membership else None
    if role is None:
        raise Http404
    if role not in roles:
        raise PermissionDenied('Insufficient workspace role.')
    return project, role


class DeploymentInput(serializers.Serializer):
    environment = serializers.ChoiceField(choices=['DEVELOPMENT', 'STAGING', 'PRODUCTION'])
    status = serializers.ChoiceField(choices=['SUCCESS', 'FAILED', 'ROLLED_BACK'])
    version = serializers.RegexField(regex=r'\A[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z', trim_whitespace=False)
    commit_sha = serializers.RegexField(regex=r'\A[0-9a-fA-F]{40}\Z', required=False, allow_null=True, default=None, trim_whitespace=False)
    deployed_at = serializers.DateTimeField(required=False, default_timezone=utc.utc)
    notes = serializers.CharField(max_length=500, required=False, default='', allow_blank=True, trim_whitespace=False)

    def to_internal_value(self, data):
        if not isinstance(data, dict) or any(not isinstance(value, str) and not (key == 'commit_sha' and value is None) for key, value in data.items()):
            raise serializers.ValidationError('Invalid field types.')
        return super().to_internal_value(data)

    def validate(self, attrs):
        if set(self.initial_data) - set(self.fields):
            raise serializers.ValidationError('Unknown fields.')
        raw = self.initial_data.get('deployed_at')
        if raw is not None:
            try:
                parsed = datetime.fromisoformat(raw.replace('Z', '+00:00'))
                if timezone.is_naive(parsed):
                    raise ValueError()
            except (ValueError, TypeError, AttributeError):
                raise serializers.ValidationError('A timezone-aware deployment time is required.')
        if any(ord(c) < 32 and c not in '\n\t' or 127 <= ord(c) <= 159 for c in attrs['notes']):
            raise serializers.ValidationError('Invalid notes.')
        if attrs['commit_sha']:
            attrs['commit_sha'] = attrs['commit_sha'].lower()
        return attrs


def render_rows(project, rows):
    ids = {row.recorded_by for row in rows}
    names = dict(WorkspaceMembership.objects.filter(workspace_id=project.workspace_id, user_id__in=ids).values_list('user_id', 'user__name'))
    return [{'id': str(row.id), 'project_id': str(row.project_id), 'environment': row.environment,
             'status': row.status, 'version': row.version, 'commit_sha': row.commit_sha,
             'deployed_at': row.deployed_at.astimezone(utc.utc).isoformat().replace('+00:00', 'Z'),
             'notes': row.notes, 'recorded_by': str(row.recorded_by),
             'recorded_by_name': names.get(row.recorded_by) or 'Former member',
             'created_at': row.created_at.astimezone(utc.utc).isoformat().replace('+00:00', 'Z')} for row in rows]


class DeploymentListCreateView(APIView):
    permission_classes = [IsAuthenticated]

    def handle_exception(self, exc):
        if isinstance(exc, ParseError) and self.request.method == 'POST':
            return error('INVALID_DEPLOYMENT', 'Invalid deployment body.')
        return super().handle_exception(exc)

    def get_throttles(self):
        return [DeploymentReadThrottle() if self.request.method == 'GET' else DeploymentWriteThrottle()]

    def get(self, request, project_id):
        project, _ = project_role(project_id, request.user, {'OWNER', 'ADMIN', 'MEMBER', 'VIEWER'})
        params = request.query_params
        try:
            if set(params) - {'environment', 'status', 'page_size', 'cursor'} or any(len(params.getlist(k)) != 1 for k in params) or any(len(v) > 1024 for v in params.values()):
                raise ValueError()
            size = int(params.get('page_size', 50))
            if size < 1:
                raise ValueError()
            size = min(size, 100)
            filters = {k: params[k] for k in ('environment', 'status') if k in params}
            if 'environment' in filters and filters['environment'] not in ('DEVELOPMENT', 'STAGING', 'PRODUCTION') or 'status' in filters and filters['status'] not in ('SUCCESS', 'FAILED', 'ROLLED_BACK'):
                raise ValueError()
            qs = Deployment.objects.filter(project=project, **filters)
            if 'cursor' in params:
                payload = decode_cursor(params['cursor'])
                if not isinstance(payload, dict) or set(payload) != {'project', 'filters', 'stamp', 'id'} or payload['project'] != str(project.pk) or payload['filters'] != filters:
                    raise ValueError()
                stamp, pk = datetime.fromisoformat(payload['stamp']), UUID(payload['id'])
                if timezone.is_naive(stamp):
                    raise ValueError()
                qs = qs.filter(Q(deployed_at__lt=stamp) | Q(deployed_at=stamp, id__lt=pk))
        except (ValueError, TypeError, OverflowError, signing.BadSignature):
            return error('INVALID_FILTER_OR_CURSOR', 'Invalid filter or cursor.')
        rows = list(qs.order_by('-deployed_at', '-id')[:size + 1])
        cursor = None
        if len(rows) > size:
            rows = rows[:size]
            last = rows[-1]
            cursor = encode_cursor({'project': str(project.pk), 'filters': filters, 'stamp': last.deployed_at.isoformat(), 'id': str(last.pk)})
        return Response({'results': render_rows(project, rows), 'next_cursor': cursor})

    def post(self, request, project_id):
        project, role = project_role(project_id, request.user, {'OWNER', 'ADMIN', 'MEMBER'})
        now = timezone.now()
        body = request.data
        if not isinstance(body, dict):
            return error('INVALID_DEPLOYMENT', 'Deployment body must be a JSON object.')
        serializer = DeploymentInput(data=body)
        if not serializer.is_valid():
            return error('INVALID_DEPLOYMENT', 'Invalid deployment body.')
        data = serializer.validated_data
        deployed_at = data.get('deployed_at', now)
        if not now - timedelta(days=365) <= deployed_at <= now + timedelta(minutes=5):
            return error('INVALID_DEPLOYMENT', 'Deployment time is outside the allowed range.')
        if role == 'MEMBER' and deployed_at < now - timedelta(hours=24):
            return error('BACKDATING_NOT_ALLOWED', 'Deployment is too far in the past.', 403)
        data['deployed_at'] = deployed_at
        with transaction.atomic():
            project = Project.objects.select_for_update().get(pk=project.pk)
            if Deployment.objects.filter(project=project).count() >= 2000:
                return error('DEPLOYMENT_LIMIT_REACHED', 'Deployment limit reached.', 409)
            row = Deployment.objects.create(project=project, recorded_by=request.user.pk, **data)
            record_audit(actor=request.user, action='DEPLOYMENT_RECORDED', object_id=row.pk, workspace_id=project.workspace_id, project_id=project.pk, details={'environment': row.environment, 'status': row.status, 'backdated': deployed_at < now - timedelta(hours=24)})
        return Response(render_rows(project, [row])[0], status=201)


class DeploymentDetailView(APIView):
    permission_classes = [IsAuthenticated]
    throttle_classes = [DeploymentWriteThrottle]

    def delete(self, request, project_id, deployment_id):
        project, _ = project_role(project_id, request.user, {'OWNER', 'ADMIN'})
        with transaction.atomic():
            project = Project.objects.select_for_update().get(pk=project.pk)
            row = Deployment.objects.filter(project=project, pk=deployment_id).first()
            if row is None:
                raise Http404
            record_audit(actor=request.user, action='DEPLOYMENT_DELETED', object_id=row.pk, workspace_id=project.workspace_id, project_id=project.pk, details={'environment': row.environment, 'status': row.status})
            row.delete()
        return Response(status=204)
