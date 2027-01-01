import asyncio
from unittest.mock import patch

from asgiref.testing import ApplicationCommunicator
from django.core.handlers.asgi import ASGIHandler
from django.test import SimpleTestCase, override_settings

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
                 (f'/prefix/api/projects/{project}/security-scans/', '/prefix')]
        with patch.object(ASGIHandler, 'read_body', capture):
            statuses = []
            for path, root in cases:
                statuses.append(await self.request(path, root_path=root,
                                chunks=(b'a' * (MAX_BODY // 2),
                                        b'b' * (MAX_BODY // 2 + 10), b'c')))
            self.assertEqual(sizes, [MAX_BODY + 1] * 3)
            self.assertEqual(statuses, [401, 301, 401])
            self.assertEqual(await self.request('/api/no-such-route/', method='GET', chunks=(b'hello',)), 404)
            self.assertEqual(sizes[-1], 5)
