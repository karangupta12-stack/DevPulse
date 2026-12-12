from datetime import datetime, timedelta, timezone as tz
from unittest.mock import patch
from uuid import uuid4

from django.core import signing
from django.core.cache import cache
from django.db import connection, IntegrityError, OperationalError
from django.test import TestCase, TransactionTestCase
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from audit.models import AuditLog
from audit.services import record_audit
from github_sync.health_service import recompute
from github_sync.models import HealthSnapshot, GitHubConnection, GitHubWorkflowRun
from github_sync.recommendations import recommendations
from github_sync.trends import weekly_trends
from search.models import SearchOutboxEvent
from search.views import ALLOWED_TYPES
from users.models import User
from .models import Deployment, Project, Task, Workspace, WorkspaceMembership

NOW = datetime(2026, 12, 12, 12, tzinfo=tz.utc)
BODY = {'environment': 'PRODUCTION', 'status': 'SUCCESS', 'version': 'v1'}


class DeploymentHistoryTests(TestCase):
    def setUp(self):
        cache.clear()
        self.owner = User.objects.create_user(email='owner@example.test', name='Owner')
        self.workspace = Workspace.objects.create(name='Space', owner=self.owner)
        self.project = Project.objects.create(workspace=self.workspace, name='Project')
        self.other_project = Project.objects.create(workspace=self.workspace, name='Other')
        self.users = {'OWNER': self.owner}
        for role in ('ADMIN', 'MEMBER', 'VIEWER'):
            user = User.objects.create_user(email=f'{role.lower()}@example.test', name=role)
            WorkspaceMembership.objects.create(workspace=self.workspace, user=user, role=role)
            self.users[role] = user
        self.outsider = User.objects.create_user(email='outsider@example.test', name='Outsider')
        self.client = APIClient()
        self.client.force_authenticate(self.owner)
        self.url = f'/api/projects/{self.project.pk}/deployments/'
        self.other_url = f'/api/projects/{self.other_project.pk}/deployments/'

    def create_row(self, **kwargs):
        return Deployment.objects.create(project=self.project, recorded_by=kwargs.pop('recorded_by', self.owner.pk),
            environment=kwargs.pop('environment', 'PRODUCTION'), status=kwargs.pop('status', 'SUCCESS'),
            version='v1', deployed_at=kwargs.pop('deployed_at', NOW), **kwargs)

    def test_roles_scope_and_create_precedence(self):
        self.client.force_authenticate(None)
        self.assertEqual(self.client.post(self.url, {}, format='json').status_code, 401)
        self.client.force_authenticate(self.outsider)
        self.assertEqual(self.client.post(self.url, {}, format='json').status_code, 404)
        for role, user in self.users.items():
            cache.clear()
            self.client.force_authenticate(user)
            self.assertEqual(self.client.get(self.url).status_code, 200)
            self.assertEqual(self.client.post(self.url, {}, format='json').status_code, 403 if role == 'VIEWER' else 400)
        self.client.force_authenticate(self.owner)
        row = self.create_row()
        self.assertEqual(self.client.delete(self.other_url + str(row.pk) + '/').status_code, 404)
        for role in ('MEMBER', 'VIEWER'):
            self.client.force_authenticate(self.users[role])
            self.assertEqual(self.client.delete(self.url + str(row.pk) + '/').status_code, 403)

    def test_body_validation_and_boundaries(self):
        invalid = [{'id': str(uuid4())}, {'project': str(self.project.pk)}, {'recorded_by': str(self.owner.pk)}, {'created_at': NOW.isoformat()}, {'unknown': 1}, {'environment': 'BAD'}, {'status': 'BAD'}, {'version': 'bad space'}, {'commit_sha': 'xyz'}, {'notes': 'x'*501}, {'notes': '\0'}, {'notes': '\x1f'}]
        for extra in invalid:
            cache.clear()
            response = self.client.post(self.url, {**BODY, **extra}, format='json')
            self.assertEqual((response.status_code, response.data['code']), (400, 'INVALID_DEPLOYMENT'))
        with patch('workspaces.deployment_views.timezone.now', return_value=NOW):
            for delta, expected in [(timedelta(minutes=5), 201), (timedelta(minutes=5, seconds=1), 400), (-timedelta(days=365), 201), (-timedelta(days=366), 400)]:
                cache.clear()
                response = self.client.post(self.url, {**BODY, 'deployed_at': (NOW+delta).isoformat(), 'notes': 'line\n\ttab', 'commit_sha': 'A'*40}, format='json')
                self.assertEqual(response.status_code, expected)
                if expected == 201:
                    self.assertEqual(response.data['commit_sha'], 'a'*40)
            self.client.force_authenticate(self.users['MEMBER'])
            for delta, expected in [(timedelta(hours=24), 201), (timedelta(hours=24, seconds=1), 403)]:
                cache.clear()
                response = self.client.post(self.url, {**BODY, 'deployed_at': (NOW-delta).isoformat()}, format='json')
                self.assertEqual(response.status_code, expected)

    def test_non_object_json_bodies_are_invalid_deployments(self):
        for body in ('[]', '"text"', 'null'):
            with self.subTest(body=body):
                response = self.client.generic('POST', self.url, body, content_type='application/json')
                self.assertEqual((response.status_code, response.data['code']), (400, 'INVALID_DEPLOYMENT'))
        self.assertFalse(Deployment.objects.exists())
        self.assertFalse(AuditLog.objects.exists())

    def test_write_throttle_precedes_lookup_and_has_no_side_effects(self):
        for _ in range(10):
            self.assertEqual(self.client.post(self.other_url, BODY, format='json').status_code, 201)
        before = (Deployment.objects.count(), AuditLog.objects.count())
        response = self.client.post(f'/api/projects/{uuid4()}/deployments/', {}, format='json')
        self.assertEqual(response.status_code, 429)
        self.assertIn('Retry-After', response)
        self.assertEqual((Deployment.objects.count(), AuditLog.objects.count()), before)
        self.assertEqual(self.client.delete(self.url + str(uuid4()) + '/').status_code, 429)

    def test_read_throttle_is_shared_across_projects(self):
        for _ in range(60):
            self.assertEqual(self.client.get(self.url).status_code, 200)
        response = self.client.get(self.other_url)
        self.assertEqual(response.status_code, 429)
        self.assertIn('Retry-After', response)

    def test_throttles_are_isolated_per_user(self):
        for _ in range(10):
            self.assertEqual(self.client.post(self.url, BODY, format='json').status_code, 201)
        self.assertEqual(self.client.post(self.url, BODY, format='json').status_code, 429)
        self.client.force_authenticate(self.users['ADMIN'])
        self.assertEqual(self.client.post(self.url, BODY, format='json').status_code, 201)
        for _ in range(60):
            self.assertEqual(self.client.get(self.url).status_code, 200)
        self.assertEqual(self.client.get(self.url).status_code, 429)
        self.client.force_authenticate(self.owner)
        self.assertEqual(self.client.get(self.url).status_code, 200)

    def test_member_backdating_exact_24_hours(self):
        self.client.force_authenticate(self.users['MEMBER'])
        with patch('workspaces.deployment_views.timezone.now', return_value=NOW):
            accepted = self.client.post(self.url, {**BODY, 'deployed_at': (NOW-timedelta(hours=24)).isoformat()}, format='json')
            rejected = self.client.post(self.url, {**BODY, 'deployed_at': (NOW-timedelta(hours=24, seconds=1)).isoformat()}, format='json')
        self.assertEqual(accepted.status_code, 201)
        self.assertEqual((rejected.status_code, rejected.data['code']), (403, 'BACKDATING_NOT_ALLOWED'))

    def test_cap_and_lock_before_count(self):
        Deployment.objects.bulk_create([Deployment(project=self.project, recorded_by=self.owner.pk, environment='STAGING', status='FAILED', version='v') for _ in range(1999)])
        with CaptureQueriesContext(connection) as captured:
            self.assertEqual(self.client.post(self.url, BODY, format='json').status_code, 201)
        sql = [q['sql'].upper() for q in captured.captured_queries]
        lock = next(i for i, q in enumerate(sql) if 'FOR UPDATE' in q and 'WORKSPACES_PROJECT' in q)
        count = next(i for i, q in enumerate(sql) if 'COUNT(' in q and 'WORKSPACES_DEPLOYMENT' in q)
        self.assertLess(lock, count)
        response = self.client.post(self.url, BODY, format='json')
        self.assertEqual((response.status_code, response.data['code']), (409, 'DEPLOYMENT_LIMIT_REACHED'))
        self.assertEqual(Deployment.objects.filter(project=self.project).count(), 2000)

    def test_audit_rollback_immutability_and_cascade(self):
        with patch('audit.services.AuditLog.objects.create', side_effect=IntegrityError('private')):
            self.assertEqual(self.client.post(self.url, BODY, format='json').status_code, 503)
        self.assertEqual(Deployment.objects.count(), 0)
        response = self.client.post(self.url, {**BODY, 'version': 'secretversion', 'notes': 'secretnotes', 'commit_sha': 'a'*40}, format='json')
        self.assertEqual(response.status_code, 201)
        row = Deployment.objects.get()
        self.assertEqual(AuditLog.objects.filter(action='DEPLOYMENT_RECORDED').count(), 1)
        self.assertNotIn('secret', str(list(AuditLog.objects.values())))
        self.assertNotIn('a'*40, str(list(AuditLog.objects.values())))
        row.version = 'changed'
        with self.assertRaises(ValueError): row.save()
        with patch('audit.services.AuditLog.objects.create', side_effect=IntegrityError('private')):
            self.assertEqual(self.client.delete(self.url + str(row.pk) + '/').status_code, 503)
        self.assertTrue(Deployment.objects.filter(pk=row.pk).exists())
        self.assertEqual(self.client.delete(self.url + str(row.pk) + '/').status_code, 204)
        self.assertEqual(self.client.delete(self.url + str(row.pk) + '/').status_code, 404)
        self.assertEqual(AuditLog.objects.filter(action='DEPLOYMENT_DELETED').count(), 1)
        self.create_row()
        self.project.delete()
        self.assertFalse(Deployment.objects.exists())
        self.assertEqual(AuditLog.objects.filter(action='DEPLOYMENT_DELETED').count(), 1)
        self.assertEqual(AuditLog.objects.filter(action='DEPLOYMENT_RECORDED').count(), 1)

    def test_strict_audit_boolean(self):
        for value in (0, 1, 'true', None):
            with self.assertRaises(ValueError):
                record_audit(actor=self.owner, action='DEPLOYMENT_RECORDED', object_id=uuid4(), workspace_id=self.workspace.pk, project_id=self.project.pk, details={'environment': 'PRODUCTION', 'status': 'SUCCESS', 'backdated': value})

    def test_business_delete_failure_rolls_back_audit(self):
        row = self.create_row()
        with patch('workspaces.models.Deployment.delete', side_effect=IntegrityError('private')):
            with self.assertRaises(IntegrityError):
                self.client.delete(self.url + str(row.pk) + '/')
        self.assertTrue(Deployment.objects.filter(pk=row.pk).exists())
        self.assertFalse(AuditLog.objects.filter(action='DEPLOYMENT_DELETED').exists())

    def test_existing_audit_cursor_compatibility(self):
        for _ in range(2):
            record_audit(actor=self.owner, action='PROJECT_CREATED', object_id=self.project.pk, workspace_id=self.workspace.pk, project_id=self.project.pk)
        url = f'/api/workspaces/{self.workspace.pk}/audit-logs/'
        first = self.client.get(url, {'page_size': 1}).data
        second = self.client.get(url, {'page_size': 1, 'cursor': first['next_cursor']}).data
        self.assertNotEqual(first['results'][0]['id'], second['results'][0]['id'])

    def test_pagination_cursor_scope_and_parameters(self):
        for _ in range(3): self.create_row()
        first = self.client.get(self.url, {'page_size': 1, 'environment': 'PRODUCTION'}).data
        cursor = first['next_cursor']
        second = self.client.get(self.url, {'page_size': 1, 'environment': 'PRODUCTION', 'cursor': cursor}).data
        self.assertNotEqual(first['results'][0]['id'], second['results'][0]['id'])
        for url, params in [(self.other_url, {'cursor': cursor, 'environment': 'PRODUCTION'}), (self.url, {'cursor': cursor, 'status': 'SUCCESS'}), (self.url, {'cursor': cursor+'x', 'environment': 'PRODUCTION'}), (self.url, {'unknown': 'x'}), (self.url+'?page_size=1&page_size=2', {})]:
            self.assertEqual(self.client.get(url, params).status_code, 400)
        with patch('audit.views.signing.loads', side_effect=signing.SignatureExpired()):
            self.assertEqual(self.client.get(self.url, {'cursor': cursor, 'environment': 'PRODUCTION'}).status_code, 400)
        self.assertEqual(len(self.client.get(self.url, {'page_size': 999}).data['results']), 3)

    def test_cursor_expiry_with_fixed_clock(self):
        self.create_row()
        self.create_row()
        with patch('django.core.signing.time.time', return_value=1_800_000_000):
            cursor = self.client.get(self.url, {'page_size': 1}).data['next_cursor']
        with patch('django.core.signing.time.time', return_value=1_800_000_000 + 86400):
            self.assertEqual(self.client.get(self.url, {'page_size': 1, 'cursor': cursor}).status_code, 200)
        with patch('django.core.signing.time.time', return_value=1_800_000_000 + 86401):
            response = self.client.get(self.url, {'page_size': 1, 'cursor': cursor})
        self.assertEqual((response.status_code, response.data['code']), (400, 'INVALID_FILTER_OR_CURSOR'))

    def test_recorder_names_bounded_and_search_exclusion(self):
        self.create_row(recorded_by=uuid4())
        with CaptureQueriesContext(connection) as captured:
            response = self.client.get(self.url)
        self.assertEqual(response.data['results'][0]['recorded_by_name'], 'Former member')
        self.assertNotIn('@example.test', str(response.data))
        self.assertLessEqual(len(captured), 4)
        self.assertNotIn('deployment', ALLOWED_TYPES)
        self.assertFalse(SearchOutboxEvent.objects.exists())
        created = self.client.post(self.url, BODY, format='json')
        self.assertEqual(created.status_code, 201)
        self.assertFalse(SearchOutboxEvent.objects.exists())
        self.assertEqual(self.client.delete(self.url + created.data['id'] + '/').status_code, 204)
        self.assertFalse(SearchOutboxEvent.objects.exists())

    def test_page_cap_and_recorder_query_count_do_not_grow(self):
        self.create_row()
        with CaptureQueriesContext(connection) as one:
            self.client.get(self.url)
        Deployment.objects.bulk_create([Deployment(project=self.project, recorded_by=self.owner.pk, environment='STAGING', status='FAILED', version='v', deployed_at=NOW) for _ in range(101)])
        with CaptureQueriesContext(connection) as many:
            response = self.client.get(self.url, {'page_size': 1000})
        self.assertEqual(len(response.data['results']), 100)
        self.assertEqual(len(one), len(many))

    def test_health_one_day_and_more_than_four_days(self):
        self.create_row(deployed_at=NOW)
        self.create_row(deployed_at=NOW, status='ROLLED_BACK')
        snap, _ = recompute(self.project.pk, now=NOW, bypass_cooldown=True)
        self.assertEqual(snap.breakdown['deploy_frequency']['score'], 25)
        for days in range(1, 5):
            self.create_row(deployed_at=NOW-timedelta(days=days))
        snap, _ = recompute(self.project.pk, now=NOW, bypass_cooldown=True)
        self.assertEqual(snap.breakdown['deploy_frequency']['score'], 100)
        self.assertEqual(snap.breakdown['deploy_frequency']['evidence']['successful_production_days'], 5)

    def test_health_query_count_does_not_grow_with_500_deployments(self):
        self.create_row()
        recompute(self.project.pk, now=NOW, bypass_cooldown=True)
        with CaptureQueriesContext(connection) as before:
            small, _ = recompute(self.project.pk, now=NOW, bypass_cooldown=True)
        Deployment.objects.bulk_create([Deployment(project=self.project, recorded_by=self.owner.pk, environment='PRODUCTION', status='SUCCESS', version='v', deployed_at=NOW-timedelta(days=i % 5)) for i in range(500)])
        with CaptureQueriesContext(connection) as after:
            snapshot, _ = recompute(self.project.pk, now=NOW, bypass_cooldown=True)
        self.assertEqual(len(before), len(after))
        self.assertLessEqual(len(after), 25)
        self.assertEqual(small.breakdown['deploy_frequency']['evidence']['successful_production_days'], 1)
        self.assertEqual(snapshot.breakdown['deploy_frequency']['evidence']['successful_production_days'], 5)

    def test_health_utc_window_availability_and_snapshot_lifecycle(self):
        offset_now = NOW.astimezone(tz(timedelta(hours=14)))
        snap, _ = recompute(self.project.pk, now=offset_now, bypass_cooldown=True)
        self.assertEqual(snap.breakdown['deploy_frequency']['reason_code'], 'DEPLOYMENT_TRACKING_NOT_STARTED')
        row = self.create_row(environment='STAGING')
        snap, _ = recompute(self.project.pk, now=offset_now, bypass_cooldown=True)
        self.assertEqual(snap.breakdown['deploy_frequency']['score'], 0)
        row.delete()
        start = datetime(2026, 11, 13, tzinfo=tz.utc)
        for stamp, status in [(start-timedelta(seconds=1), 'SUCCESS'), (start, 'SUCCESS'), (NOW, 'SUCCESS'), (NOW, 'ROLLED_BACK'), (NOW+timedelta(seconds=1), 'SUCCESS'), (NOW-timedelta(days=1), 'FAILED')]:
            self.create_row(deployed_at=stamp, status=status)
        with CaptureQueriesContext(connection) as captured:
            snap, _ = recompute(self.project.pk, now=offset_now, bypass_cooldown=True)
        signal = snap.breakdown['deploy_frequency']
        self.assertEqual(signal['score'], 50)
        self.assertEqual(signal['evidence']['successful_production_days'], 2)
        self.assertEqual(signal['evidence']['window_start'], start.isoformat())
        self.assertEqual(sum('COUNT(DISTINCT' in q['sql'].upper() and 'WORKSPACES_DEPLOYMENT' in q['sql'].upper() for q in captured), 1)
        self.create_row(deployed_at=NOW-timedelta(days=2))
        self.create_row(deployed_at=NOW-timedelta(days=3))
        snap2, _ = recompute(self.project.pk, now=offset_now, bypass_cooldown=True)
        self.assertEqual(snap.pk, snap2.pk)
        self.assertEqual(snap2.breakdown['deploy_frequency']['score'], 100)
        self.assertEqual(HealthSnapshot.objects.filter(project=self.project).count(), 1)

    def test_health_label_transitions_no_write_refresh_and_trends_contract(self):
        task = Task.objects.create(project=self.project, title='History', status='DONE')
        Task.objects.filter(pk=task.pk).update(completed_at=NOW-timedelta(days=14))
        GitHubConnection.objects.create(project=self.project, owner='x', repo='y', last_successful_synced_at=NOW, last_sync_status='SUCCESS')
        for i in range(3):
            GitHubWorkflowRun.objects.create(project=self.project, run_id=i, status='completed', conclusion='success', ended_at=NOW)
        first, _ = recompute(self.project.pk, now=NOW, bypass_cooldown=True)
        self.assertEqual(first.reasons['available_weight'], 45)
        self.assertIsNone(first.reasons['label'])
        trends_before = weekly_trends(self.project.pk, NOW)
        with patch('workspaces.deployment_views.timezone.now', return_value=NOW):
            response = self.client.post(self.url, BODY, format='json')
        self.assertEqual(response.status_code, 201)
        first.refresh_from_db()
        self.assertEqual(first.reasons['available_weight'], 45)
        next_snapshot, _ = recompute(self.project.pk, now=NOW+timedelta(hours=1), bypass_cooldown=True)
        self.assertEqual(next_snapshot.reasons['available_weight'], 60)
        self.assertIsNotNone(next_snapshot.reasons['label'])
        self.assertEqual(weekly_trends(self.project.pk, NOW), trends_before)
        self.assertIn('recommendations', recommendations(self.project.pk, NOW+timedelta(hours=1)))
        self.assertEqual(self.client.delete(self.url + response.data['id'] + '/').status_code, 204)
        next_snapshot.refresh_from_db()
        self.assertEqual(next_snapshot.reasons['available_weight'], 60)
        last, _ = recompute(self.project.pk, now=NOW+timedelta(hours=2), bypass_cooldown=True)
        self.assertEqual(last.reasons['available_weight'], 45)
        self.assertIsNone(last.reasons['label'])
        first.refresh_from_db()
        self.assertEqual(first.reasons['available_weight'], 45)


class DeploymentLockTests(TransactionTestCase):
    def test_cap_project_lock_is_held_through_audit_and_commit(self):
        cache.clear()
        owner = User.objects.create_user(email='lock@example.test', name='Owner')
        workspace = Workspace.objects.create(name='Lock workspace', owner=owner)
        project = Project.objects.create(workspace=workspace, name='Lock project')
        Deployment.objects.bulk_create([Deployment(project=project, recorded_by=owner.pk,
            environment='STAGING', status='FAILED', version='v') for _ in range(1999)])
        client = APIClient()
        client.force_authenticate(owner)
        url = f'/api/projects/{project.pk}/deployments/'
        # Two live PostgreSQL transactions contend deterministically: NOWAIT avoids
        # threads, sleeps and scheduling assumptions while exercising a real lock.
        probe = connection.copy(alias='deployment_lock_probe')
        stages = []
        original_commit = connection.commit

        def assert_locked(stage):
            try:
                with self.assertRaises(OperationalError) as caught:
                    with probe.cursor() as cursor:
                        cursor.execute('SELECT id FROM workspaces_project WHERE id = %s FOR UPDATE NOWAIT', [project.pk])
                cause = caught.exception.__cause__
                self.assertEqual(getattr(cause, 'sqlstate', None) or getattr(cause, 'pgcode', None), '55P03')
                stages.append(stage)
            finally:
                probe.rollback()

        def audited(**kwargs):
            event = record_audit(**kwargs)
            assert_locked('after audit insert')
            return event

        def commit():
            assert_locked('before commit')
            original_commit()

        try:
            probe.set_autocommit(False)
            with CaptureQueriesContext(connection) as captured:
                with patch('workspaces.deployment_views.record_audit', side_effect=audited), patch.object(connection, 'commit', side_effect=commit):
                    response = client.post(url, BODY, format='json')
            self.assertEqual(response.status_code, 201)
            self.assertEqual(stages, ['after audit insert', 'before commit'])
            sql = [q['sql'].upper() for q in captured]
            lock = next(i for i, q in enumerate(sql) if 'FOR UPDATE' in q and 'WORKSPACES_PROJECT' in q)
            count = next(i for i, q in enumerate(sql) if 'COUNT(' in q and 'WORKSPACES_DEPLOYMENT' in q)
            insert = next(i for i, q in enumerate(sql) if 'INSERT INTO "WORKSPACES_DEPLOYMENT"' in q)
            audit = next(i for i, q in enumerate(sql) if 'INSERT INTO "AUDIT_AUDITLOG"' in q)
            committed = sql.index('COMMIT')
            self.assertLess(lock, count)
            self.assertLess(count, insert)
            self.assertLess(insert, audit)
            self.assertLess(audit, committed)
            with probe.cursor() as cursor:
                cursor.execute('SELECT id FROM workspaces_project WHERE id = %s FOR UPDATE NOWAIT', [project.pk])
                self.assertEqual(str(cursor.fetchone()[0]), str(project.pk))
            probe.rollback()
            rejected = client.post(url, BODY, format='json')
            self.assertEqual((rejected.status_code, rejected.data['code']), (409, 'DEPLOYMENT_LIMIT_REACHED'))
            self.assertEqual(Deployment.objects.filter(project=project).count(), 2000)
        finally:
            probe.close()
