import threading
import time
import subprocess
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from uuid import uuid4

from django.core.cache import cache
from django.db import close_old_connections
from django.test import TransactionTestCase, override_settings
from rest_framework.test import APIClient

from users.models import User
from workspaces.models import Project, Workspace, WorkspaceMembership
from .admission import acquire, release
from .models import Scan, ScanPermit
from .limits import MAX_SCANS


class AdmissionConcurrencyTests(TransactionTestCase):
    def parallel_admission(self, users):
        barrier = threading.Barrier(len(users))
        def attempt(user):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                return acquire(user)
            finally:
                close_old_connections()
        with ThreadPoolExecutor(max_workers=len(users)) as pool:
            return list(pool.map(attempt, users))

    def test_simultaneous_global_and_per_user_limits(self):
        users = [uuid4() for _ in range(4)]
        results = self.parallel_admission(users)
        self.assertEqual(sum(token is not None for token in results), 2)
        self.assertEqual(ScanPermit.objects.count(), 2)
        for token in results:
            if token:
                release(token)
                release(token)
        results = self.parallel_admission([users[0]] * 4)
        self.assertEqual(sum(token is not None for token in results), 1)
        self.assertEqual(ScanPermit.objects.count(), 1)

    def test_release_is_owner_token_scoped(self):
        token = acquire(uuid4())
        release(uuid4())
        self.assertTrue(ScanPermit.objects.filter(pk=token).exists())
        release(token)
        self.assertFalse(ScanPermit.objects.exists())

    @override_settings(SECURITY_SCAN_GLOBAL_LIMIT=2, SECURITY_SCAN_USER_LIMIT=1)
    def test_concurrent_project_quota(self):
        cache.clear()
        owner = User.objects.create_user(email='owner-quota@example.test', name='Owner')
        member = User.objects.create_user(email='member-quota@example.test', name='Member')
        workspace = Workspace.objects.create(name='Quota', owner=owner)
        WorkspaceMembership.objects.create(workspace=workspace, user=member, role='MEMBER')
        project = Project.objects.create(workspace=workspace, name='Project')
        Scan.objects.bulk_create([Scan(project=project, created_by=owner.pk, language='python',
                                       source_bytes=4, finding_count=0)
                                  for _ in range(MAX_SCANS - 1)])
        barrier = threading.Barrier(2)
        def analysis(source):
            barrier.wait(timeout=10)
            return [], False
        def request(user):
            close_old_connections()
            try:
                client = APIClient()
                client.force_authenticate(user)
                return client.post(f'/api/projects/{project.pk}/security-scans/',
                                   {'code': 'pass'}, format='json').status_code
            finally:
                close_old_connections()
        with patch('security_scanner.views.analyze', side_effect=analysis):
            with ThreadPoolExecutor(max_workers=2) as pool:
                statuses = list(pool.map(request, (owner, member)))
        self.assertEqual(sorted(statuses), [201, 409])
        self.assertEqual(Scan.objects.filter(project=project).count(), MAX_SCANS)
        self.assertFalse(ScanPermit.objects.exists())

    def test_delayed_cleanup_keeps_permit(self):
        cache.clear()
        owner = User.objects.create_user(email='owner-delay@example.test', name='Owner')
        workspace = Workspace.objects.create(name='Delayed', owner=owner)
        project = Project.objects.create(workspace=workspace, name='Project')
        from .analyzer import worker_reaped
        completed = threading.Event()
        def delayed(source):
            event = worker_reaped.get()
            event.clear()
            completed.event = event
            return [], False
        client = APIClient()
        client.force_authenticate(owner)
        with patch('security_scanner.views.analyze', side_effect=delayed):
            self.assertEqual(client.post(f'/api/projects/{project.pk}/security-scans/',
                                         {'code': 'pass'}, format='json').status_code, 201)
        self.assertEqual(ScanPermit.objects.count(), 1)
        self.assertIsNone(acquire(owner.pk))
        completed.event.set()
        for _ in range(100):
            if not ScanPermit.objects.exists():
                break
            time.sleep(0.05)
        self.assertFalse(ScanPermit.objects.exists())

    def test_http_429_and_retry_after_at_capacity(self):
        owner = User.objects.create_user(email='owner-capacity@example.test', name='Owner')
        workspace = Workspace.objects.create(name='Capacity', owner=owner)
        project = Project.objects.create(workspace=workspace, name='Project')
        token = acquire(owner.pk)
        client = APIClient()
        client.force_authenticate(owner)
        response = client.post(f'/api/projects/{project.pk}/security-scans/',
                               {'code': 'pass'}, format='json')
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response['Retry-After'], '5')
        release(token)

    def test_late_worker_start_retains_permit_until_reaped(self):
        owner = User.objects.create_user(email='owner-late@example.test', name='Owner')
        workspace = Workspace.objects.create(name='Late', owner=owner)
        project = Project.objects.create(workspace=workspace, name='Project')
        original = subprocess.Popen
        allow_start = threading.Event()
        created = []
        def delayed(*args, **kwargs):
            if not allow_start.wait(10):
                raise OSError('test startup timeout')
            child = original(*args, **kwargs)
            created.append(child)
            return child
        client = APIClient()
        client.force_authenticate(owner)
        try:
            with patch('security_scanner.analyzer.subprocess.Popen', side_effect=delayed), \
                 patch('security_scanner.analyzer.WALL_SECONDS', 0.1):
                response = client.post(f'/api/projects/{project.pk}/security-scans/',
                                       {'code': 'pass'}, format='json')
                self.assertEqual(response.status_code, 422)
                self.assertEqual(ScanPermit.objects.count(), 1)
                self.assertIsNone(acquire(owner.pk))
                allow_start.set()
                for _ in range(200):
                    if not ScanPermit.objects.exists():
                        break
                    time.sleep(0.05)
                self.assertTrue(created)
                self.assertIsNotNone(created[0].returncode)
                self.assertFalse(ScanPermit.objects.exists())
        finally:
            allow_start.set()
