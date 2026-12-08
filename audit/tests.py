import io
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

import httpx
from cryptography.fernet import Fernet
from django.contrib.admin.sites import AdminSite
from django.core.cache import cache
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection, IntegrityError, transaction
from django.test import TestCase, TransactionTestCase, RequestFactory, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework_simplejwt.token_blacklist.models import OutstandingToken, BlacklistedToken
from rest_framework_simplejwt.tokens import RefreshToken

from users.models import User
from workspaces.models import (Workspace, Project, Task, Document, APICollection, APIRequest,
                               WorkspaceMembership, WorkspaceInvitation, ProjectFile)
from search.models import SearchOutboxEvent
from github_sync.models import GitHubConnection, HealthSnapshot
from github_sync.crypto import encrypt_token
from github_sync.sync import sync_project_github, SyncAlreadyRunningError
from github_sync.health_service import recompute
from .admin import AuditLogAdmin
from .models import AuditLog
from .services import record_audit, POLICY


class AuditFixture:
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(email='private@example.com', name='Display', password='secret-password')
        self.other = User.objects.create_user(email='other@example.com', name='Other')
        self.workspace = Workspace.objects.create(owner=self.user, name='private workspace')
        self.project = Project.objects.create(workspace=self.workspace, name='private project')
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.logs = f'/api/workspaces/{self.workspace.pk}/audit-logs/'

    def event(self, action, obj, *, actor=None, project=True, details=None):
        row = AuditLog.objects.get(action=action)
        self.assertEqual(row.actor_id, (actor or self.user).pk)
        self.assertEqual(row.object_id, obj)
        self.assertEqual(row.scope, 'WORKSPACE')
        self.assertEqual(row.workspace_id, self.workspace.pk)
        self.assertEqual(row.project_id, self.project.pk if project else None)
        self.assertEqual(row.details, details or {})
        for secret in ['private', 'secret-password', '@example.com', 'token-value']:
            self.assertNotIn(secret, str(list(AuditLog.objects.values())))
        return row

    def seed(self, **kwargs):
        return record_audit(actor=self.user, action='PROJECT_CREATED', object_id=self.project.pk,
                            workspace_id=self.workspace.pk, project_id=self.project.pk, **kwargs)


class AuditHookTests(AuditFixture, TestCase):
    def test_workspace_rename_noop_and_delete_preserves_history(self):
        url = f'/api/workspaces/{self.workspace.pk}/'
        self.assertEqual(self.client.patch(url, {'name': 'renamed'}, format='json').status_code, 200)
        self.event('WORKSPACE_RENAMED', self.workspace.pk, project=False)
        self.client.patch(url, {'name': 'renamed'}, format='json')
        self.assertEqual(AuditLog.objects.count(), 1)
        Task.objects.create(project=self.project, title='private task')
        self.assertEqual(self.client.delete(url).status_code, 204)
        self.event('WORKSPACE_DELETED', self.workspace.pk, project=False)
        self.assertEqual(AuditLog.objects.count(), 2)

    def test_project_create_and_parent_delete_only(self):
        response = self.client.post(f'/api/workspaces/{self.workspace.pk}/projects/', {'name': 'private project2'})
        self.assertEqual(response.status_code, 201)
        pk = Project.objects.get(pk=response.data['id']).pk
        self.project = Project.objects.get(pk=pk)
        self.event('PROJECT_CREATED', pk)
        Task.objects.create(project=self.project, title='private task')
        self.assertEqual(self.client.delete(f'/api/projects/{pk}/').status_code, 204)
        self.event('PROJECT_DELETED', pk)
        self.assertEqual(AuditLog.objects.count(), 2)

    def test_content_deletions_preserve_identifiers_and_member_permissions(self):
        member = WorkspaceMembership.objects.create(workspace=self.workspace, user=self.other, role='MEMBER')
        self.client.force_authenticate(self.other)
        task = Task.objects.create(project=self.project, title='private task')
        doc = Document.objects.create(project=self.project, title='private document', content='secret-password')
        collection = APICollection.objects.create(project=self.project, name='private collection')
        request = APIRequest.objects.create(collection=collection, name='private request', url='https://private.example.com', headers={'Authorization': 'secret-password'})
        for obj, path, action, details in [(task, 'tasks', 'TASK_DELETED', {'task_number': task.number}),
                (doc, 'documents', 'DOCUMENT_DELETED', {}), (request, 'requests', 'API_REQUEST_DELETED', {})]:
            with self.subTest(action=action):
                self.assertEqual(self.client.delete(f'/api/{path}/{obj.pk}/').status_code, 204)
                row = self.event(action, obj.pk, actor=self.other, details=details)
                if obj == task:
                    self.assertEqual(row.safe_label, f'TASK-{task.number}')
        self.assertEqual(AuditLog.objects.count(), 3)
        self.assertEqual(SearchOutboxEvent.objects.count(), 3)

    def test_invitation_acceptance_role_change_and_removal(self):
        response = self.client.post(f'/api/workspaces/{self.workspace.pk}/invitations/', {'email': self.other.email, 'role': 'MEMBER'})
        self.assertEqual(response.status_code, 201)
        invitation = WorkspaceInvitation.objects.get()
        self.event('MEMBER_INVITED', invitation.pk, project=False, details={'role': 'MEMBER'})
        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.post(f'/api/invitations/{invitation.pk}/accept/').status_code, 200)
        self.event('INVITATION_ACCEPTED', invitation.pk, actor=self.other, project=False, details={'role': 'MEMBER'})
        self.assertEqual(self.client.post(f'/api/invitations/{invitation.pk}/accept/').status_code, 400)
        self.client.force_authenticate(self.user)
        member = WorkspaceMembership.objects.get(user=self.other, workspace=self.workspace)
        url = f'/api/members/{member.pk}/'
        self.assertEqual(self.client.patch(url, {'role': 'VIEWER'}).status_code, 200)
        self.event('MEMBER_ROLE_CHANGED', member.pk, project=False, details={'target_id': str(self.other.pk), 'old_role': 'MEMBER', 'new_role': 'VIEWER'})
        self.client.patch(url, {'role': 'VIEWER'})
        self.assertEqual(self.client.delete(url).status_code, 204)
        self.event('MEMBER_REMOVED', member.pk, project=False, details={'target_id': str(self.other.pk)})
        self.assertEqual(AuditLog.objects.count(), 4)

    @patch('workspaces.file_storage._configure_cloudinary')
    @patch('workspaces.file_storage.uploader.upload', return_value={'public_id': 'private-asset'})
    @patch('workspaces.file_views.delete_cloudinary_file')
    def test_file_upload_and_delete(self, delete, upload, configure):
        from django.core.files.uploadedfile import SimpleUploadedFile
        response = self.client.post('/api/files/upload/', {'project_id': str(self.project.pk), 'file': SimpleUploadedFile('private.txt', b'secret-password', content_type='text/plain')}, format='multipart')
        self.assertEqual(response.status_code, 201, response.data)
        file = ProjectFile.objects.get()
        self.event('FILE_UPLOADED', file.pk)
        self.assertEqual(self.client.delete(f'/api/files/{file.pk}/').status_code, 204)
        self.event('FILE_DELETED', file.pk)
        self.assertEqual(AuditLog.objects.count(), 2)

    @override_settings(GITHUB_TOKEN_ENCRYPTION_KEY=Fernet.generate_key().decode())
    @patch('github_sync.views.GitHubClient.validate_repo')
    def test_github_connect_disconnect_and_noop(self, validate):
        url = f'/api/projects/{self.project.pk}/github/'
        response = self.client.post(url, {'owner': 'octocat', 'repo': 'repo', 'token': 'token-value123456'})
        self.assertEqual(response.status_code, 201, response.data)
        connection = GitHubConnection.objects.get()
        self.event('GITHUB_CONNECTED', connection.pk)
        self.assertEqual(self.client.post(url, {'owner': 'octocat', 'repo': 'repo', 'token': 'token-value123456'}).status_code, 200)
        self.assertEqual(AuditLog.objects.count(), 1)
        self.assertEqual(self.client.delete(url).status_code, 204)
        self.event('GITHUB_DISCONNECTED', connection.pk)
        self.client.delete(url)
        self.assertEqual(AuditLog.objects.count(), 2)

    @override_settings(GITHUB_TOKEN_ENCRYPTION_KEY=Fernet.generate_key().decode())
    def test_sync_accepted_failed_and_busy_lease(self):
        conn = GitHubConnection.objects.create(project=self.project, owner='octocat', repo='repo', encrypted_token=encrypt_token('token-value'))
        def handler(request):
            return httpx.Response(500, json={'message': 'private error'})
        result = sync_project_github(self.project, actor=self.user, transport=httpx.MockTransport(handler))
        self.assertEqual(result.status, 'FAILED')
        self.event('GITHUB_SYNC_STARTED', conn.pk)
        conn.refresh_from_db()
        self.assertIsNone(conn.sync_lock_token)
        conn.sync_lock_until = timezone.now() + timedelta(minutes=5)
        conn.save()
        with self.assertRaises(SyncAlreadyRunningError):
            sync_project_github(self.project, actor=self.user)
        self.assertEqual(AuditLog.objects.count(), 1)

    def test_manual_health_and_automatic_recompute(self):
        recompute(self.project.pk)
        self.assertFalse(AuditLog.objects.exists())
        Project.objects.filter(pk=self.project.pk).update(health_last_attempt_at=None)
        response = self.client.post(f'/api/projects/{self.project.pk}/health/recompute/')
        self.assertEqual(response.status_code, 200, response.data)
        self.event('HEALTH_RECOMPUTED', HealthSnapshot.objects.get().pk)
        self.assertEqual(self.client.post(f'/api/projects/{self.project.pk}/health/recompute/').status_code, 429)
        self.assertEqual(AuditLog.objects.count(), 1)

    def test_denied_invalid_mutations_have_no_success_event(self):
        WorkspaceMembership.objects.create(workspace=self.workspace, user=self.other, role='VIEWER')
        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.post(f'/api/workspaces/{self.workspace.pk}/projects/', {'name': 'bad'}).status_code, 403)
        self.client.force_authenticate(self.user)
        self.assertEqual(self.client.post(f'/api/workspaces/{self.workspace.pk}/projects/', {}).status_code, 400)
        self.assertFalse(AuditLog.objects.exists())


class AuditAtomicTests(AuditFixture, TransactionTestCase):
    def test_failed_login_real_request_survives_atomic_requests(self):
        self.client.force_authenticate(None)
        with patch.dict(connection.settings_dict, {'ATOMIC_REQUESTS': True}):
            response = self.client.post('/api/auth/login/', {'email': self.user.email, 'password': 'wrong-secret'}, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {'non_field_errors': ['Invalid email or password.']})
        row = AuditLog.objects.get()
        self.assertEqual((row.scope, row.action), ('AUTH', 'LOGIN_FAILED'))
        self.assertIsNone(row.actor_id)
        self.assertIsNone(row.object_id)
        self.assertIsNone(row.workspace_id)
        self.assertIsNone(row.project_id)
        self.assertEqual(row.details, {})
        self.assertNotIn(self.user.email, str(list(AuditLog.objects.values())))
        self.assertNotIn('wrong-secret', str(list(AuditLog.objects.values())))

    def test_audit_failure_rolls_back_deletion_and_outbox(self):
        task = Task.objects.create(project=self.project, title='private')
        with patch('audit.services.AuditLog.objects.create', side_effect=IntegrityError('private')):
            response = self.client.delete(f'/api/tasks/{task.pk}/')
        self.assertEqual(response.status_code, 503)
        self.assertTrue(Task.objects.filter(pk=task.pk).exists())
        self.assertFalse(SearchOutboxEvent.objects.exists())
        self.assertFalse(AuditLog.objects.exists())

    def test_business_failure_rolls_back_insert_and_delete(self):
        task = Task.objects.create(project=self.project, title='private')
        with patch('workspaces.views.enqueue_task_delete', side_effect=RuntimeError('business failure')):
            with self.assertRaises(RuntimeError):
                self.client.delete(f'/api/tasks/{task.pk}/')
        self.assertTrue(Task.objects.filter(pk=task.pk).exists())
        self.assertFalse(AuditLog.objects.exists())
        self.assertFalse(SearchOutboxEvent.objects.exists())

    def test_success_login_logout_and_audit_outage_token_rollback(self):
        self.client.force_authenticate(None)
        payload = {'email': self.user.email, 'password': 'secret-password'}
        with patch('audit.services.AuditLog.objects.create', side_effect=IntegrityError('secret')):
            self.assertEqual(self.client.post('/api/auth/login/', payload).status_code, 503)
        self.assertFalse(OutstandingToken.objects.exists())
        response = self.client.post('/api/auth/login/', payload)
        self.assertEqual(response.status_code, 200)
        row = AuditLog.objects.get(action='LOGIN_SUCCESS')
        self.assertEqual((row.actor_id, row.object_id, row.scope), (self.user.pk, self.user.pk, 'AUTH'))
        self.assertEqual(row.details, {})
        self.client.credentials(HTTP_AUTHORIZATION='Bearer ' + response.data['tokens']['access'])
        payload = {'refresh': response.data['tokens']['refresh']}
        with patch('audit.services.AuditLog.objects.create', side_effect=IntegrityError('secret')):
            self.assertEqual(self.client.post('/api/auth/logout/', payload).status_code, 503)
        self.assertFalse(BlacklistedToken.objects.exists())
        self.assertEqual(self.client.post('/api/auth/logout/', payload).status_code, 200)
        row = AuditLog.objects.get(action='LOGOUT')
        self.assertEqual((row.actor_id, row.object_id, row.scope), (self.user.pk, self.user.pk, 'AUTH'))
        self.assertEqual(self.client.post('/api/auth/logout/', payload).status_code, 400)
        self.assertEqual(AuditLog.objects.count(), 2)
        self.assertNotIn(payload['refresh'], str(list(AuditLog.objects.values())))

    @override_settings(GITHUB_TOKEN_ENCRYPTION_KEY=Fernet.generate_key().decode())
    def test_sync_audit_failure_rolls_back_lease_before_network(self):
        conn = GitHubConnection.objects.create(project=self.project, owner='octocat', repo='repo', encrypted_token=encrypt_token('token-value'))
        with patch('audit.services.AuditLog.objects.create', side_effect=IntegrityError()), patch('github_sync.sync.GitHubClient') as network:
            self.assertEqual(self.client.post(f'/api/projects/{self.project.pk}/github/sync/').status_code, 503)
        network.assert_not_called()
        conn.refresh_from_db()
        self.assertIsNone(conn.sync_lock_until)
        self.assertEqual(conn.last_sync_status, 'NEVER')

    def test_invitation_audit_failure_rolls_back_membership_and_acceptance(self):
        invitation = WorkspaceInvitation.objects.create(workspace=self.workspace, invited_by=self.user,
            email=self.other.email, role='MEMBER', expires_at=timezone.now()+timedelta(days=1))
        self.client.force_authenticate(self.other)
        with patch('audit.services.AuditLog.objects.create', side_effect=IntegrityError()):
            self.assertEqual(self.client.post(f'/api/invitations/{invitation.pk}/accept/').status_code, 503)
        invitation.refresh_from_db()
        self.assertEqual(invitation.status, 'PENDING')
        self.assertFalse(WorkspaceMembership.objects.filter(workspace=self.workspace, user=self.other).exists())
        self.assertFalse(AuditLog.objects.exists())

    @patch('workspaces.file_storage._configure_cloudinary')
    @patch('workspaces.file_storage.uploader.upload', return_value={'public_id': 'private-asset'})
    @patch('workspaces.file_storage.delete_cloudinary_file')
    def test_upload_audit_failure_compensates_remote_and_rolls_back_outbox(self, cleanup, upload, configure):
        from django.core.files.uploadedfile import SimpleUploadedFile
        with patch('audit.services.AuditLog.objects.create', side_effect=IntegrityError()):
            response = self.client.post('/api/files/upload/', {'project_id': str(self.project.pk),
                'file': SimpleUploadedFile('private.txt', b'secret', content_type='text/plain')}, format='multipart')
        self.assertEqual(response.status_code, 500)
        self.assertFalse(ProjectFile.objects.exists())
        self.assertFalse(SearchOutboxEvent.objects.exists())
        self.assertFalse(AuditLog.objects.exists())
        cleanup.assert_called_once_with('private-asset', 'raw')

    def test_health_audit_failure_rolls_back_snapshot(self):
        with patch('audit.services.AuditLog.objects.create', side_effect=IntegrityError()):
            self.assertEqual(self.client.post(f'/api/projects/{self.project.pk}/health/recompute/').status_code, 503)
        self.assertFalse(HealthSnapshot.objects.exists())
        self.assertFalse(AuditLog.objects.exists())


class AuditPrivacyTests(AuditFixture, TestCase):
    @override_settings(AUDIT_FAILED_LOGIN_LIMIT=2)
    @patch('audit.services.time.time', return_value=1800000000)
    def test_failure_budget_privacy_and_success_not_suppressed(self, clock):
        self.client.force_authenticate(None)
        bodies = []
        for email in [self.user.email, 'unknown@example.com', self.user.email]:
            response = self.client.post('/api/auth/login/', {'email': email, 'password': 'wrong-secret'})
            self.assertEqual(response.status_code, 400)
            bodies.append(response.json())
        self.assertEqual(bodies[0], bodies[1])
        self.assertEqual(AuditLog.objects.filter(action='LOGIN_FAILED', actor_id=None).count(), 2)
        self.assertNotIn('@', str(list(AuditLog.objects.values())))
        self.assertEqual(self.client.post('/api/auth/login/', {'email': self.user.email, 'password': 'secret-password'}).status_code, 200)
        self.assertEqual(AuditLog.objects.filter(action='LOGIN_SUCCESS').count(), 1)

    def test_failed_login_storage_and_cache_failure_remain_rejected(self):
        self.client.force_authenticate(None)
        for target in ['audit.services.cache.add', 'audit.services.AuditLog.objects.create']:
            with self.subTest(target=target), patch(target, side_effect=RuntimeError('secret')):
                response = self.client.post('/api/auth/login/', {'email': self.user.email, 'password': 'wrong'})
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json(), {'non_field_errors': ['Invalid email or password.']})
        self.assertFalse(AuditLog.objects.exists())
        self.assertEqual(self.client.post('/api/auth/login/', {'email': 'malformed'}).status_code, 400)
        self.assertFalse(AuditLog.objects.exists())

    def test_allowlist_scope_identifiers_and_immutability(self):
        for kwargs in [{'details': {'password': 'secret'}}, {'details': {'arbitrary': 'x' * 1025}}]:
            with self.assertRaises(ValueError):
                self.seed(**kwargs)
        with self.assertRaises(ValueError):
            record_audit(actor=self.user, action='LOGIN_SUCCESS', object_id=self.user.pk, workspace_id=self.workspace.pk)
        with self.assertRaises(ValueError):
            record_audit(actor=self.user, action='LOGIN_FAILED')
        with self.assertRaises(ValueError):
            record_audit(actor=self.user, action='PROJECT_CREATED', object_id='invalid', workspace_id=self.workspace.pk)
        with self.assertRaises(KeyError):
            record_audit(actor=self.user, action='UNTRUSTED')
        row = self.seed()
        with self.assertRaises(ValueError):
            row.save()
        with self.assertRaises(ValueError):
            row.delete()
        with self.assertRaises(IntegrityError), transaction.atomic():
            AuditLog.objects.create(scope='AUTH', action='LOGIN_FAILED', workspace_id=self.workspace.pk, object_type='USER')
        self.assertEqual(set(POLICY), set(AuditLog.Action.values))


class AuditReadTests(AuditFixture, TestCase):
    def test_roles_isolation_and_immediate_revocation(self):
        self.seed()
        other_workspace = Workspace.objects.create(owner=self.other, name='foreign')
        record_audit(actor=self.other, action='WORKSPACE_DELETED', object_id=other_workspace.pk, workspace_id=other_workspace.pk)
        self.assertEqual(len(self.client.get(self.logs).data['results']), 1)
        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.get(self.logs).status_code, 404)
        member = WorkspaceMembership.objects.create(workspace=self.workspace, user=self.other, role='ADMIN')
        self.assertEqual(len(self.client.get(self.logs).data['results']), 1)
        for role in ['MEMBER', 'VIEWER']:
            member.role = role
            member.save()
            self.assertEqual(self.client.get(self.logs).status_code, 403)
        member.delete()
        self.assertEqual(self.client.get(self.logs).status_code, 404)
        self.client.force_authenticate(None)
        self.assertEqual(self.client.get(self.logs).status_code, 401)

    def test_personal_history_never_exposes_other_or_anonymous_auth(self):
        record_audit(actor=self.user, action='LOGIN_SUCCESS', object_id=self.user.pk)
        record_audit(actor=self.other, action='LOGOUT', object_id=self.other.pk)
        record_audit(actor=None, action='LOGIN_FAILED')
        self.seed()
        url = '/api/users/me/audit-logs/'
        rows = self.client.get(url).data['results']
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['actor_id'], self.user.pk)
        self.assertEqual(self.client.get(url, {'actor_id': str(self.other.pk)}).data['results'], [])
        self.assertTrue(all(row['scope'] == 'WORKSPACE' for row in self.client.get(self.logs).data['results']))

    def test_equal_timestamp_keyset_and_page_size_cap(self):
        for _ in range(105):
            self.seed()
        AuditLog.objects.update(occurred_at=timezone.now())
        first = self.client.get(self.logs, {'page_size': 1000}).data
        self.assertEqual(len(first['results']), 100)
        second = self.client.get(self.logs, {'page_size': 1000, 'cursor': first['next_cursor']}).data
        ids = [r['id'] for r in first['results'] + second['results']]
        self.assertEqual(len(ids), 105)
        self.assertEqual(len(set(ids)), 105)
        self.assertEqual(ids, sorted(ids, reverse=True))
        self.assertIsNone(second['next_cursor'])

    def test_current_names_one_batched_query_independent_of_page_size(self):
        WorkspaceMembership.objects.create(workspace=self.workspace, user=self.other, role='MEMBER')
        for _ in range(15):
            record_audit(actor=self.user, action='MEMBER_REMOVED', object_id=uuid4(), workspace_id=self.workspace.pk, details={'target_id': str(self.other.pk)})
        counts = []
        for size in [1, 15]:
            with CaptureQueriesContext(connection) as queries:
                response = self.client.get(self.logs, {'page_size': size})
            counts.append(len(queries))
            name_queries = [q['sql'] for q in queries if '"users_user"."name"' in q['sql']]
            self.assertEqual(len(name_queries), 1)
            self.assertNotIn('email', name_queries[0])
            self.assertEqual(response.data['results'][0]['target_name'], 'Other')
        self.assertEqual(counts[0], counts[1])
        User.objects.filter(pk=self.user.pk).update(name='New display')
        WorkspaceMembership.objects.filter(user=self.other, workspace=self.workspace).delete()
        row = self.client.get(self.logs).data['results'][0]
        self.assertEqual(row['actor_name'], 'New display')
        self.assertIsNone(row['target_name'])
        self.assertNotIn('Display', str(list(AuditLog.objects.values())))

    def test_former_actor_name_is_null_and_deleted_user_history_survives(self):
        member = WorkspaceMembership.objects.create(workspace=self.workspace, user=self.other, role='MEMBER')
        record_audit(actor=self.other, action='PROJECT_CREATED', object_id=self.project.pk,
            workspace_id=self.workspace.pk, project_id=self.project.pk)
        member.delete()
        row = self.client.get(self.logs).data['results'][0]
        self.assertIsNone(row['actor_name'])
        self.other.delete()
        self.assertEqual(AuditLog.objects.count(), 1)

    def test_invalid_filters_cursors_duplicates_and_scope(self):
        self.seed()
        for query in ['page=2', 'action=INVALID', 'object_type=INVALID', 'actor_id=bad', 'cursor=bad',
                      'page_size=0', 'page_size=no', 'date_from=2026-12-09&date_to=2026-12-08',
                      'date_from=2025-01-01&date_to=2026-12-08', 'date_to=20261208', 'action=PROJECT_CREATED&action=LOGOUT']:
            with self.subTest(query=query):
                self.assertEqual(self.client.get(self.logs + '?' + query).status_code, 400)
        self.assertEqual(self.client.get(self.logs, {'actor_id': str(self.other.pk)}).data['results'], [])
        self.assertEqual(self.client.get(self.logs, {'action': 'LOGIN_FAILED'}).data['results'], [])
        self.assertEqual(len(self.client.get(self.logs, {'object_type': 'PROJECT', 'action': 'PROJECT_CREATED'}).data['results']), 1)

    def test_utc_inclusive_dates_and_default_window(self):
        row = self.seed()
        now = timezone.now()
        AuditLog.objects.filter(pk=row.pk).update(occurred_at=now-timedelta(days=180))
        self.assertEqual(self.client.get(self.logs).data['results'], [])
        day = (now-timedelta(days=180)).date().isoformat()
        self.assertEqual(len(self.client.get(self.logs, {'date_from': day, 'date_to': day}).data['results']), 1)

    def test_read_only_api_admin_and_throttle(self):
        for url in [self.logs, '/api/users/me/audit-logs/']:
            for method in ['post', 'put', 'patch', 'delete']:
                self.assertEqual(getattr(self.client, method)(url, {}).status_code, 405)
        admin = AuditLogAdmin(AuditLog, AdminSite())
        request = RequestFactory().get('/')
        request.user = self.user
        self.assertFalse(admin.has_module_permission(request))
        self.user.is_superuser = True
        self.assertTrue(admin.has_view_permission(request))
        self.assertFalse(admin.has_add_permission(request))
        self.assertFalse(admin.has_change_permission(request))
        self.assertFalse(admin.has_delete_permission(request))
        self.assertEqual(admin.get_actions(request), {})
        self.assertEqual(set(admin.readonly_fields), {f.name for f in AuditLog._meta.fields})
        cache.clear()
        with patch('audit.views.AuditReadThrottle.rate', '1/min'):
            self.assertEqual(self.client.get(self.logs).status_code, 200)
            self.assertEqual(self.client.get(self.logs).status_code, 429)


class AuditRetentionTests(AuditFixture, TestCase):
    def test_retention_strict_cutoff_batches_dry_run_and_validation(self):
        now = timezone.now()
        cutoff = now - timedelta(days=180)
        old, exact, new = self.seed(), self.seed(), self.seed()
        AuditLog.objects.filter(pk=old.pk).update(occurred_at=cutoff-timedelta(microseconds=1))
        AuditLog.objects.filter(pk=exact.pk).update(occurred_at=cutoff)
        output = io.StringIO()
        with patch('audit.management.commands.prune_audit_logs.timezone.now', return_value=now):
            call_command('prune_audit_logs', dry_run=True, stdout=output)
            self.assertEqual(AuditLog.objects.count(), 3)
            call_command('prune_audit_logs', stdout=output)
        self.assertEqual(set(AuditLog.objects.values_list('id', flat=True)), {exact.pk, new.pk})
        self.assertIn('Deleted 1;', output.getvalue())
        self.assertIn(cutoff.isoformat(), output.getvalue())
        for days in [0, -1, 36501]:
            with self.assertRaises(CommandError):
                call_command('prune_audit_logs', days=days)

    def test_retention_uses_multiple_bounded_batches(self):
        old = timezone.now()-timedelta(days=181)
        AuditLog.objects.bulk_create([AuditLog(scope='AUTH', action='LOGIN_FAILED', object_type='USER', occurred_at=old) for _ in range(1001)])
        output = io.StringIO()
        with CaptureQueriesContext(connection) as queries:
            call_command('prune_audit_logs', stdout=output)
        deletes = [q['sql'] for q in queries if q['sql'].startswith('DELETE')]
        self.assertEqual(len(deletes), 2)
        self.assertIn('Deleted 1001;', output.getvalue())
        self.assertFalse(AuditLog.objects.exists())
