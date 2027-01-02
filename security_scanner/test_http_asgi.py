import asyncio
from unittest.mock import patch

from asgiref.testing import ApplicationCommunicator
from django.core.handlers.asgi import ASGIHandler
from django.test import SimpleTestCase, TransactionTestCase, override_settings
from asgiref.sync import async_to_sync
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken
from users.models import User
from workspaces.models import Project, Workspace

from .limits import MAX_BODY


@override_settings(ALLOWED_HOSTS=['testserver'], DEBUG=False)
class ScannerASGIIntegrationTests(SimpleTestCase):
    async def request(self, path, *, root_path='', chunks=(b'',), method='POST'):
        from projectos.asgi import application
        scope = {'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1',
                 'method': method, 'scheme': 'http', 'path': path, 'raw_path': path.encode(),
                 'root_path': root_path, 'query_string': b'',
                 'headers': [(b'host', b'testserver'), (b'content-type', b'application/json')],
                 'client': ('127.0.0.1', 1234), 'server': ('testserver', 80)}
        communicator = ApplicationCommunicator(application, scope)
        for index, chunk in enumerate(chunks):
            await communicator.send_input({'type': 'http.request', 'body': chunk,
                                           'more_body': index < len(chunks) - 1})
        start = await communicator.receive_output(timeout=10)
        while (await communicator.receive_output(timeout=10)).get('more_body', False):
            pass
        await communicator.wait(timeout=10)
        return start['status']

    async def test_actual_asgi_caps_chunked_routes_and_leaves_ordinary_http(self):
        original = ASGIHandler.read_body
        sizes = []
        async def capture(handler, receive):
            stream = await original(handler, receive)
            stream.seek(0, 2)
            sizes.append(stream.tell())
            stream.seek(0)
            return stream
        project = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa'
        cases = [(f'/api/projects/{project}/security-scans/', ''),
                 (f'/api/projects/{project}/security-scans', ''),
                 (f'/prefix/api/projects/{project}/security-scans/', '/prefix'),
                 (f'/prefix/api/projects/{project}/security-scans/{project}/rescan/', '/prefix')]
        with patch.object(ASGIHandler, 'read_body', capture):
            statuses = []
            for path, root in cases:
                statuses.append(await self.request(path, root_path=root,
                                chunks=(b'a' * (MAX_BODY // 2),
                                        b'b' * (MAX_BODY // 2 + 10), b'c')))
            self.assertEqual(sizes, [MAX_BODY + 1] * 4)
            self.assertEqual(statuses, [401, 301, 401, 401])
            self.assertEqual(await self.request('/api/no-such-route/', method='GET', chunks=(b'hello',)), 404)
            self.assertEqual(sizes[-1], 5)

    async def test_remediation_routes_cap_actual_received_bytes(self):
        original = ASGIHandler.read_body
        sizes = []
        async def capture(handler, receive):
            stream = await original(handler, receive)
            stream.seek(0, 2)
            sizes.append(stream.tell())
            stream.seek(0)
            return stream
        ident = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa'
        base = f'/api/projects/{ident}/security-scans/{ident}/findings/{ident}/'
        cases = [(base + 'task/', ''), (base + 'task', ''),
                 (base + 'ai/', ''), ('/prefix' + base + 'ai/preview', '/prefix'),
                 ('/prefix' + base + f'confirm/{ident}/', '/prefix'),
                 ('/prefix' + base + f'confirm/{ident}', '/prefix')]
        with patch.object(ASGIHandler, 'read_body', capture):
            for path, root in cases:
                await self.request(path, root_path=root, chunks=(b'a' * 700, b'b' * 700, b'c'))
            self.assertEqual(sizes, [1025] * len(cases))


@override_settings(ALLOWED_HOSTS=['testserver'], DEBUG=False)
class AuthenticatedASGITests(TransactionTestCase):
    def test_valid_remediation_through_django_asgi(self):
        owner = User.objects.create_user(email='asgi-owner@example.test', name='Owner')
        workspace = Workspace.objects.create(name='ASGI', owner=owner)
        project = Project.objects.create(workspace=workspace, name='Project')
        client = APIClient()
        client.force_authenticate(owner)
        base = f'/api/projects/{project.pk}/security-scans/'
        report = client.post(base, {'code': 'eval(x)'}, format='json').json()
        path = base + report['id'] + '/findings/' + report['findings'][0]['id'] + '/task/'
        token = str(AccessToken.for_user(owner))

        async def request():
            from projectos.asgi import application
            scope = {'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1',
                     'method': 'POST', 'scheme': 'http', 'path': path, 'raw_path': path.encode(),
                     'root_path': '', 'query_string': b'',
                     'headers': [(b'host', b'testserver'), (b'content-type', b'application/json'),
                                 (b'authorization', ('Bearer ' + token).encode())],
                     'client': ('127.0.0.1', 1234), 'server': ('testserver', 80)}
            communicator = ApplicationCommunicator(application, scope)
            await communicator.send_input({'type': 'http.request', 'body': b'{}', 'more_body': False})
            response = await communicator.receive_output(timeout=10)
            self.assertEqual(response['status'], 201)
            await communicator.receive_output(timeout=10)
            await communicator.wait(timeout=10)
        async_to_sync(request)()
