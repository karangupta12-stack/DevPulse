import io
import time
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from .api_execution import (
    MAX_RESPONSE_BODY_BYTES,
    ExecutionConnectionError,
    ExecutionTimeoutError,
    ExecutionValidationError,
    _public_address_records,
    _BoundedHTTPResponse,
    _ResponseHeadersTooLarge,
    execute_request,
    validate_url,
)
from .models import APICollection, APIRequest, Project, Workspace, WorkspaceMembership

User = get_user_model()


class APIWorkspaceEndpointTests(APITestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            email="api-owner@example.test", name="Owner", password="test-password"
        )
        self.admin = User.objects.create_user(
            email="api-admin@example.test", name="Admin", password="test-password"
        )
        self.member = User.objects.create_user(
            email="api-member@example.test", name="Member", password="test-password"
        )
        self.viewer = User.objects.create_user(
            email="api-viewer@example.test", name="Viewer", password="test-password"
        )
        self.outsider = User.objects.create_user(
            email="api-outsider@example.test", name="Outsider", password="test-password"
        )
        self.workspace = Workspace.objects.create(name="API Test", owner=self.owner)
        self.project = Project.objects.create(workspace=self.workspace, name="Client")
        for user, role in (
            (self.admin, WorkspaceMembership.RoleChoices.ADMIN),
            (self.member, WorkspaceMembership.RoleChoices.MEMBER),
            (self.viewer, WorkspaceMembership.RoleChoices.VIEWER),
        ):
            WorkspaceMembership.objects.create(
                workspace=self.workspace, user=user, role=role
            )
        self.collection = APICollection.objects.create(
            project=self.project, name="Default"
        )
        self.api_request = APIRequest.objects.create(
            collection=self.collection,
            name="Health check",
            method="GET",
            url="https://example.com/health",
        )
        self.collections_url = reverse(
            "api-collection-list", kwargs={"project_id": self.project.id}
        )
        self.collection_url = reverse(
            "api-collection-detail", kwargs={"pk": self.collection.id}
        )
        self.requests_url = reverse(
            "api-request-list", kwargs={"collection_id": self.collection.id}
        )
        self.request_url = reverse(
            "api-request-detail", kwargs={"pk": self.api_request.id}
        )
        self.run_url = reverse(
            "api-request-run", kwargs={"pk": self.api_request.id}
        )

    def test_collection_and_request_crud_and_validation(self):
        self.client.force_authenticate(user=self.owner)
        created_collection = self.client.post(
            self.collections_url, {"name": "  Integrations  "}, format="json"
        )
        self.assertEqual(created_collection.status_code, status.HTTP_201_CREATED)
        self.assertEqual(created_collection.data["name"], "Integrations")
        duplicate = self.client.post(
            self.collections_url, {"name": "Default"}, format="json"
        )
        self.assertEqual(duplicate.status_code, status.HTTP_400_BAD_REQUEST)

        created_request = self.client.post(
            self.requests_url,
            {
                "name": "  Create item ",
                "method": "POST",
                "url": "https://example.com/items",
                "headers": {"Content-Type": "application/json"},
                "body": {"item": "one"},
                "auth_type": "BEARER",
            },
            format="json",
        )
        self.assertEqual(created_request.status_code, status.HTTP_201_CREATED)
        self.assertEqual(created_request.data["name"], "Create item")
        self.assertNotIn("credentials", created_request.data)
        invalid_header = self.client.post(
            self.requests_url,
            {
                "name": "Invalid header",
                "method": "GET",
                "url": "https://example.com",
                "headers": {"Authorization": "secret"},
            },
            format="json",
        )
        self.assertEqual(invalid_header.status_code, status.HTTP_400_BAD_REQUEST)
        invalid_url = self.client.post(
            self.requests_url,
            {
                "name": "Invalid URL",
                "method": "GET",
                "url": "http://127.0.0.1/",
            },
            format="json",
        )
        self.assertEqual(invalid_url.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(self.client.get(self.request_url).status_code, status.HTTP_200_OK)
        updated_request = self.client.patch(
            self.request_url, {"name": "Updated check"}, format="json"
        )
        self.assertEqual(updated_request.status_code, status.HTTP_200_OK)
        self.assertEqual(updated_request.data["name"], "Updated check")
        self.assertEqual(
            self.client.patch(
                self.collection_url, {"name": "Renamed"}, format="json"
            ).status_code,
            status.HTTP_200_OK,
        )
        self.assertEqual(
            self.client.delete(self.request_url).status_code,
            status.HTTP_204_NO_CONTENT,
        )
        self.assertEqual(
            self.client.delete(self.collection_url).status_code,
            status.HTTP_204_NO_CONTENT,
        )

    @patch(
        "search.models.SearchOutboxEvent.objects.create",
        side_effect=RuntimeError("outbox insert failed"),
    )
    def test_api_request_creation_rolls_back_when_outbox_fails(self, outbox_create):
        self.client.force_authenticate(user=self.owner)
        with self.assertRaises(RuntimeError):
            self.client.post(
                self.requests_url,
                {
                    "name": "Atomic request",
                    "method": "GET",
                    "url": "https://example.com/atomic",
                },
                format="json",
            )
        self.assertFalse(
            APIRequest.objects.filter(
                collection=self.collection,
                name="Atomic request",
            ).exists()
        )

    @patch(
        "search.models.SearchOutboxEvent.objects.create",
        side_effect=RuntimeError("outbox insert failed"),
    )
    def test_api_request_update_and_delete_roll_back_when_outbox_fails(
        self, outbox_create
    ):
        self.client.force_authenticate(user=self.owner)
        with self.assertRaises(RuntimeError):
            self.client.patch(
                self.request_url,
                {"name": "Changed request"},
                format="json",
            )
        self.api_request.refresh_from_db()
        self.assertEqual(self.api_request.name, "Health check")

        with self.assertRaises(RuntimeError):
            self.client.delete(self.request_url)
        self.assertTrue(APIRequest.objects.filter(pk=self.api_request.id).exists())

    def test_collection_update_reindexes_child_api_requests(self):
        from search.models import SearchOutboxEvent

        self.client.force_authenticate(user=self.owner)
        response = self.client.patch(
            self.collection_url,
            {"name": "Renamed collection"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(
            SearchOutboxEvent.objects.filter(
                document_id=f"api_request__{self.api_request.id}",
                event_type=SearchOutboxEvent.EventType.UPSERT,
            ).exists()
        )

    def test_request_serializer_never_returns_sensitive_saved_headers(self):
        api_request = APIRequest.objects.create(
            collection=self.collection,
            name="Legacy request",
            url="https://example.com/",
            headers={
                "Authorization": "bearer-never-return",
                "Cookie": "session=never-return",
                "X-Api-Key": "never-return",
                "Accept": "application/json",
            },
        )
        self.client.force_authenticate(user=self.owner)
        response = self.client.get(
            reverse("api-request-detail", kwargs={"pk": api_request.id})
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["headers"], {"Accept": "application/json"})
        self.assertNotIn("never-return", str(response.data))

    def test_cross_project_and_nonexistent_resources_are_hidden(self):
        self.client.force_authenticate(user=self.outsider)
        self.assertEqual(
            self.client.get(self.collections_url).status_code,
            status.HTTP_404_NOT_FOUND,
        )
        self.assertEqual(
            self.client.get(self.collection_url).status_code,
            status.HTTP_404_NOT_FOUND,
        )
        self.assertEqual(
            self.client.get(self.request_url).status_code,
            status.HTTP_404_NOT_FOUND,
        )
        self.assertEqual(
            self.client.post(self.run_url, {}, format="json").status_code,
            status.HTTP_404_NOT_FOUND,
        )

    @patch("workspaces.api_views.execute_request")
    def test_all_four_roles_have_expected_read_write_and_execute_access(
        self, mocked_execute
    ):
        mocked_execute.return_value = {
            "status_code": 200,
            "duration_ms": 12,
            "response_snapshot": {
                "headers": {"content-type": "text/plain"},
                "body": "ok",
                "truncated": False,
            },
        }
        for user in (self.owner, self.admin, self.member):
            with self.subTest(role=user.email):
                self.client.force_authenticate(user=user)
                self.assertEqual(
                    self.client.get(self.requests_url).status_code,
                    status.HTTP_200_OK,
                )
                self.assertEqual(
                    self.client.patch(
                        self.request_url, {"name": "Editable"}, format="json"
                    ).status_code,
                    status.HTTP_200_OK,
                )
                response = self.client.post(self.run_url, {}, format="json")
                self.assertEqual(response.status_code, status.HTTP_200_OK)
                self.assertEqual(response.data["status_code"], 200)

        self.client.force_authenticate(user=self.viewer)
        self.assertEqual(
            self.client.get(self.requests_url).status_code, status.HTTP_200_OK
        )
        self.assertEqual(
            self.client.post(
                self.requests_url,
                {"name": "Blocked", "url": "https://example.com"},
                format="json",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self.client.patch(
                self.request_url, {"name": "Blocked"}, format="json"
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self.client.post(self.run_url, {}, format="json").status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_run_authentication_credentials_are_not_in_response_or_database(self):
        self.api_request.auth_type = APIRequest.AuthChoices.BEARER
        self.api_request.save(update_fields=["auth_type"])
        token = "runtime-secret-value"
        with patch(
            "workspaces.api_views.execute_request",
            return_value={
                "status_code": 500,
                "duration_ms": 8,
                "response_snapshot": {
                    "headers": {},
                    "body": "upstream failed",
                    "truncated": False,
                },
            },
        ):
            self.client.force_authenticate(user=self.owner)
            response = self.client.post(
                self.run_url, {"credentials": {"token": token}}, format="json"
            )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["status_code"], 500)
        self.assertNotIn(token, str(response.data))
        self.api_request.refresh_from_db()
        self.assertNotIn(token, str(self.api_request.response_snapshot))
        self.assertFalse(hasattr(self.api_request, "credentials"))

    @patch("workspaces.api_views.execute_request")
    def test_upstream_4xx_and_5xx_statuses_remain_successful_execution_results(
        self, mocked_execute
    ):
        self.client.force_authenticate(user=self.owner)
        for upstream_status in (404, 503):
            mocked_execute.return_value = {
                "status_code": upstream_status,
                "duration_ms": 4,
                "response_snapshot": {
                    "headers": {},
                    "body": "upstream response",
                    "truncated": False,
                },
            }
            response = self.client.post(self.run_url, {}, format="json")
            self.assertEqual(response.status_code, status.HTTP_200_OK)
            self.assertEqual(response.data["status_code"], upstream_status)
            self.api_request.refresh_from_db()
            self.assertEqual(self.api_request.response_status_code, upstream_status)

    @patch("workspaces.api_views.execute_request")
    def test_run_maps_upstream_failures_without_exposing_exception_details(
        self, mocked_execute
    ):
        self.client.force_authenticate(user=self.owner)
        for exception, expected_status in (
            (ExecutionTimeoutError("private timeout detail"), status.HTTP_504_GATEWAY_TIMEOUT),
            (ExecutionConnectionError("private connection detail"), status.HTTP_502_BAD_GATEWAY),
        ):
            with self.subTest(expected_status=expected_status):
                mocked_execute.side_effect = exception
                response = self.client.post(self.run_url, {}, format="json")
                self.assertEqual(response.status_code, expected_status)
                self.assertNotIn("private", str(response.data))
        self.api_request.auth_type = APIRequest.AuthChoices.BEARER
        self.api_request.save(update_fields=["auth_type"])
        invalid_auth = self.client.post(self.run_url, {}, format="json")
        self.assertEqual(invalid_auth.status_code, status.HTTP_400_BAD_REQUEST)

    def test_unauthenticated_requests_are_rejected(self):
        response = self.client.get(self.collections_url)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)


class APIExecutionSecurityTests(APITestCase):
    def test_only_http_s_and_safe_ports_are_accepted(self):
        for url in (
            "ftp://example.com/file",
            "http://user:password@example.com/",
            "https://example.com:8443/",
            "https://example.com/?access_token=secret",
            "https://example.com/?x-api-key=secret",
            "https://example.com\\@evil.example/",
            "http://metadata.google.internal/",
        ):
            with self.subTest(url=url):
                with self.assertRaises(ExecutionValidationError):
                    validate_url(url)
        validate_url("https://example.com/path")

    @patch("workspaces.api_execution.socket.getaddrinfo")
    def test_private_ipv4_ipv6_and_dns_rebinding_are_rejected(self, getaddrinfo):
        for resolved in (
            "10.1.2.3",
            "127.0.0.1",
            "169.254.169.254",
            "fc00::1",
            "::1",
            "::ffff:127.0.0.1",
            "2002:7f00:1::",
            "64:ff9b::7f00:1",
        ):
            getaddrinfo.return_value = [
                (2 if ":" not in resolved else 10, 1, 6, "", (resolved, 443))
            ]
            with self.subTest(address=resolved):
                with self.assertRaises(ExecutionValidationError):
                    _public_address_records("api.example", 443)

        getaddrinfo.return_value = [
            (2, 1, 6, "", ("8.8.8.8", 443)),
            (2, 1, 6, "", ("192.168.1.1", 443)),
        ]
        with self.assertRaises(ExecutionValidationError):
            _public_address_records("api.example", 443)

    @patch("workspaces.api_execution.socket.getaddrinfo")
    def test_dns_resolution_obeys_the_execution_deadline(self, getaddrinfo):
        def slow_lookup(*args, **kwargs):
            time.sleep(0.05)
            return []

        getaddrinfo.side_effect = slow_lookup
        with self.assertRaises(ExecutionTimeoutError):
            _public_address_records(
                "api.example", 443, deadline=time.monotonic() + 0.005
            )
        time.sleep(0.06)

    def test_upstream_response_header_count_is_bounded(self):
        class MemorySocket:
            def __init__(self, contents):
                self.contents = contents

            def makefile(self, mode):
                return io.BytesIO(self.contents)

        valid = _BoundedHTTPResponse(
            MemorySocket(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok"),
            method="GET",
        )
        valid.begin()
        self.assertEqual(valid.status, 200)
        self.assertEqual(valid.read(), b"ok")

        excessive_headers = b"".join(
            [b"HTTP/1.1 200 OK\r\n"]
            + [b"X-Header: value\r\n" for _ in range(51)]
            + [b"\r\n"]
        )
        invalid = _BoundedHTTPResponse(
            MemorySocket(excessive_headers), method="GET"
        )
        with self.assertRaises(_ResponseHeadersTooLarge):
            invalid.begin()

    @patch("workspaces.api_execution._PinnedHTTPConnection")
    @patch("workspaces.api_execution.socket.getaddrinfo")
    def test_transport_pins_the_address_from_its_single_dns_resolution(
        self, getaddrinfo, pinned_connection
    ):
        getaddrinfo.side_effect = [
            [(2, 1, 6, "", ("8.8.8.8", 80))],
            [(2, 1, 6, "", ("127.0.0.1", 80))],
        ]

        class FakeConnection:
            address = None

            def __init__(self, host, port, address, timeout, deadline):
                self.address = address

            def request(self, method, target, body, headers):
                return None

            def getresponse(self):
                return SimpleNamespace(
                    status=200,
                    getheaders=lambda: [],
                    read=lambda amount: b"ok",
                )

            def close(self):
                return None

        pinned_connection.side_effect = FakeConnection
        request = SimpleNamespace(
            url="http://api.example/resource",
            method="GET",
            headers={},
            body=None,
            auth_type="NONE",
        )
        self.assertEqual(execute_request(request)["status_code"], 200)
        self.assertEqual(getaddrinfo.call_count, 1)
        self.assertEqual(pinned_connection.call_args.args[2], "8.8.8.8")

    @patch("workspaces.api_execution._PinnedHTTPConnection")
    @patch("workspaces.api_execution.socket.getaddrinfo")
    def test_response_is_bounded_redirects_are_not_followed_and_secrets_are_redacted(
        self, getaddrinfo, pinned_connection
    ):
        getaddrinfo.return_value = [(2, 1, 6, "", ("8.8.8.8", 443))]
        response_body = "echo runtime-token " + ("x" * MAX_RESPONSE_BODY_BYTES)

        class FakeResponse:
            status = 302

            def getheaders(self):
                return [
                    ("Location", "https://redirect.example/"),
                    ("Set-Cookie", "session=private"),
                    ("X-Api-Key", "runtime-token"),
                    ("Content-Type", "text/plain"),
                ]

            def read(self, amount):
                self.amount = amount
                return response_body.encode()[:amount]

        class FakeConnection:
            instances = []

            def __init__(self, host, port, address, timeout, deadline):
                self.address = address
                self.instances.append(self)

            def request(self, method, target, body, headers):
                self.method = method

            def getresponse(self):
                return FakeResponse()

            def close(self):
                return None

        pinned_connection.side_effect = FakeConnection
        api_request = SimpleNamespace(
            url="http://api.example/resource",
            method="GET",
            headers={},
            body=None,
            auth_type="BEARER",
        )
        result = execute_request(api_request, {"token": "runtime-token"})
        self.assertEqual(result["status_code"], 302)
        self.assertEqual(len(FakeConnection.instances), 1)
        self.assertEqual(FakeConnection.instances[0].address, "8.8.8.8")
        self.assertLessEqual(
            len(result["response_snapshot"]["body"].encode()),
            MAX_RESPONSE_BODY_BYTES,
        )
        self.assertTrue(result["response_snapshot"]["truncated"])
        self.assertNotIn("runtime-token", result["response_snapshot"]["body"])
        self.assertNotIn("set-cookie", result["response_snapshot"]["headers"])
        self.assertNotIn("x-api-key", result["response_snapshot"]["headers"])
        self.assertEqual(getaddrinfo.call_count, 1)

    @patch("workspaces.api_views.execute_request")
    def test_execution_service_validation_error_is_400(self, mocked_execute):
        user = User.objects.create_user(
            email="run-validation@example.test", name="Runner", password="test-password"
        )
        workspace = Workspace.objects.create(name="Run Validation", owner=user)
        project = Project.objects.create(workspace=workspace, name="Project")
        collection = APICollection.objects.create(project=project, name="Collection")
        api_request = APIRequest.objects.create(
            collection=collection, name="Request", url="https://example.com"
        )
        self.client.force_authenticate(user=user)
        mocked_execute.side_effect = ExecutionValidationError("blocked destination")
        response = self.client.post(
            reverse("api-request-run", kwargs={"pk": api_request.id}),
            {},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["detail"], "blocked destination")
