import uuid
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import transaction
from django.test import TestCase, override_settings
from django.utils import timezone
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from search.client import (
    _get_search_client,
    is_available,
    reset_client,
    search_documents,
    upsert_document,
)
from search.documents import (
    build_api_request_document,
    build_document_document,
    build_file_document,
    build_task_document,
    sanitize_api_url,
)
from search.models import SearchOutboxEvent
from search.outbox import (
    enqueue_api_request_delete,
    enqueue_api_request_upsert,
    enqueue_document_delete,
    enqueue_document_upsert,
    enqueue_file_delete,
    enqueue_file_upsert,
    enqueue_task_delete,
    enqueue_task_upsert,
)
from search.permissions import filter_authorized_result_ids, get_authorized_workspace_ids
from search.pg_fallback import pg_search, pg_search_count
from search.views import _get_snippet
from search.tasks import MAX_ATTEMPTS, dispatch_pending_outbox, process_outbox_event
from workspaces.models import (
    APICollection,
    APIRequest,
    Document,
    Project,
    ProjectFile,
    Task,
    Workspace,
    WorkspaceMembership,
)

User = get_user_model()


class DocumentBuilderTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            email="owner@example.com", name="Owner", password="Password123!"
        )
        self.workspace = Workspace.objects.create(name="Eng Workspace", owner=self.owner)
        self.project = Project.objects.create(workspace=self.workspace, name="Search Engine")

    def test_build_task_document(self):
        task = Task.objects.create(
            project=self.project,
            title="Implement Meilisearch",
            description="Build index sync and outbox",
            status=Task.StatusChoices.IN_PROGRESS,
            priority=Task.PriorityChoices.HIGH,
        )
        doc = build_task_document(task)
        self.assertEqual(doc["id"], f"task__{task.id}")
        self.assertEqual(doc["type"], "task")
        self.assertEqual(doc["workspace_id"], str(self.workspace.id))
        self.assertEqual(doc["project_id"], str(self.project.id))
        self.assertEqual(doc["title"], "Implement Meilisearch")
        self.assertEqual(doc["content"], "Build index sync and outbox")
        self.assertIn(str(task.id), doc["url"])
        self.assertIsNotNone(doc["updated_at"])

    def test_build_document_document(self):
        document = Document.objects.create(
            project=self.project,
            title="Search Architecture",
            content="# Design\nPostgreSQL is source of truth.",
            created_by=self.owner,
        )
        doc = build_document_document(document)
        self.assertEqual(doc["id"], f"document__{document.id}")
        self.assertEqual(doc["type"], "document")
        self.assertEqual(doc["workspace_id"], str(self.workspace.id))
        self.assertEqual(doc["project_id"], str(self.project.id))
        self.assertEqual(doc["title"], "Search Architecture")
        self.assertEqual(doc["content"], "# Design\nPostgreSQL is source of truth.")
        self.assertIn(str(document.id), doc["url"])

    def test_build_api_request_document_excludes_secrets(self):
        collection = APICollection.objects.create(project=self.project, name="Auth Endpoints")
        api_request = APIRequest.objects.create(
            collection=collection,
            name="Login API",
            method=APIRequest.MethodChoices.POST,
            url="https://api.example.com/login",
            headers={
                "Authorization": "Bearer super-secret-token",
                "X-Api-Key": "my-secret-key",
                "Content-Type": "application/json",
                "X-Custom-Header": "custom-val",
            },
            body={"password": "super-secret-password"},
            auth_type=APIRequest.AuthChoices.BEARER,
            response_snapshot={"access_token": "secret-jwt"},
        )
        doc = build_api_request_document(api_request)
        self.assertEqual(doc["id"], f"api_request__{api_request.id}")
        self.assertEqual(doc["type"], "api_request")
        self.assertEqual(doc["title"], "POST Login API")
        # Ensure secrets, tokens, passwords, authorization headers are NOT in indexed content
        self.assertNotIn("super-secret-token", doc["content"])
        self.assertNotIn("my-secret-key", doc["content"])
        self.assertNotIn("super-secret-password", doc["content"])
        self.assertNotIn("secret-jwt", doc["content"])
        self.assertNotIn("Authorization", doc["content"])
        # Safe header name can be present
        self.assertIn("Content-Type", doc["content"])

    def test_api_request_url_redacts_query_and_path_credentials(self):
        sensitive_urls = (
            "https://api.example.com/v1/items?token=query-token",
            "https://api.example.com/v1/items?password=query-password",
            "https://api.example.com/v1/items?api_key=query-api-key",
            "https://api.example.com/v1/token/path-token-value",
            "https://api.example.com/v1/api-key/sk_live_1234567890abcdef",
        )
        secrets = (
            "query-token",
            "query-password",
            "query-api-key",
            "path-token-value",
            "sk_live_1234567890abcdef",
        )
        for url, secret in zip(sensitive_urls, secrets):
            with self.subTest(url=url):
                sanitized = sanitize_api_url(url)
                self.assertNotIn(secret, sanitized)
                self.assertIn("api.example.com/v1", sanitized)

    def test_api_request_document_indexes_only_sanitized_url(self):
        collection = APICollection.objects.create(project=self.project, name="Credentials")
        api_request = APIRequest.objects.create(
            collection=collection,
            name="Token endpoint",
            url="https://api.example.com/v1/token/path-secret?api_key=query-secret",
        )
        document = build_api_request_document(api_request)
        self.assertIn("api.example.com/v1/token", document["content"])
        self.assertNotIn("path-secret", document["content"])
        self.assertNotIn("query-secret", document["content"])

    def test_api_request_snippet_sanitizes_legacy_index_content(self):
        snippet = _get_snippet(
            {
                "id": "api_request__legacy",
                "type": "api_request",
                "content": "GET https://api.example.com/v1/items?token=legacy-secret",
            }
        )
        self.assertIn("api.example.com/v1/items", snippet)
        self.assertNotIn("legacy-secret", snippet)

    def test_build_file_document_excludes_bytes_and_urls(self):
        file_obj = ProjectFile.objects.create(
            project=self.project,
            uploader=self.owner,
            public_id="cloudinary_public_12345",
            file_name="architecture_diagram.png",
            file_type="image/png",
            file_size=102400,
        )
        doc = build_file_document(file_obj)
        self.assertEqual(doc["id"], f"file__{file_obj.id}")
        self.assertEqual(doc["type"], "file")
        self.assertEqual(doc["title"], "architecture_diagram.png")
        self.assertEqual(doc["content"], "image/png")
        # Ensure internal Cloudinary public_id is not in title or content
        self.assertNotIn("cloudinary_public_12345", doc["title"])
        self.assertNotIn("cloudinary_public_12345", doc["content"])


class OutboxTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            email="outbox_owner@example.com", name="Owner", password="Password123!"
        )
        self.workspace = Workspace.objects.create(name="Outbox WS", owner=self.owner)
        self.project = Project.objects.create(workspace=self.workspace, name="Outbox Project")
        self.task = Task.objects.create(project=self.project, title="Test Task")
        self.document = Document.objects.create(
            project=self.project, title="Test Doc", created_by=self.owner
        )
        self.collection = APICollection.objects.create(project=self.project, name="Test Col")
        self.api_req = APIRequest.objects.create(
            collection=self.collection, name="Test Req", url="https://example.com"
        )
        self.file_obj = ProjectFile.objects.create(
            project=self.project,
            uploader=self.owner,
            public_id="pub_123",
            file_name="file.pdf",
            file_type="application/pdf",
            file_size=5000,
        )

    def test_enqueue_task_upsert_and_delete(self):
        event = enqueue_task_upsert(self.task)
        self.assertIsNotNone(event)
        self.assertEqual(event.event_type, SearchOutboxEvent.EventType.UPSERT)
        self.assertEqual(event.document_id, f"task__{self.task.id}")
        self.assertEqual(event.status, SearchOutboxEvent.Status.PENDING)

        del_event = enqueue_task_delete(self.task.id)
        self.assertIsNotNone(del_event)
        self.assertEqual(del_event.event_type, SearchOutboxEvent.EventType.DELETE)
        self.assertEqual(del_event.document_id, f"task__{self.task.id}")

    def test_enqueue_document_upsert_and_delete(self):
        event = enqueue_document_upsert(self.document)
        self.assertIsNotNone(event)
        self.assertEqual(event.event_type, SearchOutboxEvent.EventType.UPSERT)
        self.assertEqual(event.document_id, f"document__{self.document.id}")

        del_event = enqueue_document_delete(self.document.id)
        self.assertEqual(del_event.event_type, SearchOutboxEvent.EventType.DELETE)

    def test_enqueue_api_request_upsert_and_delete(self):
        event = enqueue_api_request_upsert(self.api_req)
        self.assertIsNotNone(event)
        self.assertEqual(event.event_type, SearchOutboxEvent.EventType.UPSERT)
        self.assertEqual(event.document_id, f"api_request__{self.api_req.id}")

        del_event = enqueue_api_request_delete(self.api_req.id)
        self.assertEqual(del_event.event_type, SearchOutboxEvent.EventType.DELETE)

    def test_enqueue_file_upsert_and_delete(self):
        event = enqueue_file_upsert(self.file_obj)
        self.assertIsNotNone(event)
        self.assertEqual(event.event_type, SearchOutboxEvent.EventType.UPSERT)
        self.assertEqual(event.document_id, f"file__{self.file_obj.id}")

        del_event = enqueue_file_delete(self.file_obj.id)
        self.assertEqual(del_event.event_type, SearchOutboxEvent.EventType.DELETE)

    @patch("search.models.SearchOutboxEvent.objects.create")
    def test_outbox_failure_is_propagated(self, mock_create):
        mock_create.side_effect = RuntimeError("DB connection error")
        with self.assertRaises(RuntimeError):
            enqueue_task_upsert(self.task)

    @patch("search.models.SearchOutboxEvent.objects.create")
    def test_outbox_failure_rolls_back_business_write(self, mock_create):
        mock_create.side_effect = RuntimeError("outbox insert failed")
        task_id = uuid.uuid4()
        with self.assertRaises(RuntimeError):
            with transaction.atomic():
                task = Task.objects.create(
                    id=task_id,
                    project=self.project,
                    title="Must roll back",
                )
                enqueue_task_upsert(task)
        self.assertFalse(Task.objects.filter(id=task_id).exists())

    @patch("search.outbox._dispatch_event")
    def test_dispatch_is_registered_after_commit(self, mock_dispatch):
        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            with transaction.atomic():
                event = enqueue_task_upsert(self.task)
                mock_dispatch.assert_not_called()
        self.assertEqual(len(callbacks), 1)
        mock_dispatch.assert_called_once_with(event.id)


class ProcessOutboxEventTests(TestCase):
    def setUp(self):
        self.event = SearchOutboxEvent.objects.create(
            event_type=SearchOutboxEvent.EventType.UPSERT,
            document_id="task__12345",
            payload={"id": "task__12345", "title": "Test Title"},
            status=SearchOutboxEvent.Status.PENDING,
        )

    @patch("search.tasks.upsert_document")
    def test_process_upsert_event_success(self, mock_upsert):
        mock_upsert.return_value = True
        with patch("search.tasks.build_current_document", return_value=self.event.payload):
            process_outbox_event(str(self.event.id))
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, SearchOutboxEvent.Status.DONE)
        self.assertEqual(self.event.attempts, 1)
        mock_upsert.assert_called_once_with({"id": "task__12345", "title": "Test Title"})

    @patch("search.tasks.delete_document")
    def test_process_delete_event_success(self, mock_delete):
        del_event = SearchOutboxEvent.objects.create(
            event_type=SearchOutboxEvent.EventType.DELETE,
            document_id="task__delete-12345",
            payload=None,
            status=SearchOutboxEvent.Status.PENDING,
        )
        mock_delete.return_value = True
        with patch("search.tasks.build_current_document", return_value=None):
            process_outbox_event(str(del_event.id))
        del_event.refresh_from_db()
        self.assertEqual(del_event.status, SearchOutboxEvent.Status.DONE)
        mock_delete.assert_called_once_with("task__delete-12345")

    @patch("search.tasks.process_outbox_event.apply_async")
    @patch("search.tasks.upsert_document")
    def test_process_event_transient_failure_retries(self, mock_upsert, mock_apply_async):
        mock_upsert.side_effect = RuntimeError("Meilisearch connection timeout")
        with self.captureOnCommitCallbacks(execute=True):
            with patch("search.tasks.build_current_document", return_value=self.event.payload):
                process_outbox_event(str(self.event.id))
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, SearchOutboxEvent.Status.PENDING)
        self.assertEqual(self.event.attempts, 1)
        self.assertIn("Meilisearch connection timeout", self.event.last_error)
        mock_apply_async.assert_called_once()

    @patch("search.tasks.upsert_document")
    def test_process_event_permanent_failure_after_max_attempts(self, mock_upsert):
        self.event.attempts = MAX_ATTEMPTS - 1
        self.event.save()
        mock_upsert.side_effect = RuntimeError("Fatal Meilisearch error")
        with patch("search.tasks.build_current_document", return_value=self.event.payload):
            process_outbox_event(str(self.event.id))
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, SearchOutboxEvent.Status.FAILED)
        self.assertEqual(self.event.attempts, MAX_ATTEMPTS)

    @patch("search.tasks.upsert_document")
    def test_idempotency_skip_already_done(self, mock_upsert):
        self.event.status = SearchOutboxEvent.Status.DONE
        self.event.save()
        process_outbox_event(str(self.event.id))
        mock_upsert.assert_not_called()

    @patch("search.tasks.process_outbox_event.delay")
    def test_dispatch_pending_outbox(self, mock_delay):
        count = dispatch_pending_outbox()
        self.assertGreaterEqual(count, 1)
        mock_delay.assert_called_with(str(self.event.id))

    @patch("search.tasks.process_outbox_event.apply_async")
    @patch("search.tasks.upsert_document")
    def test_false_meilisearch_result_is_retried(self, mock_upsert, mock_apply_async):
        mock_upsert.return_value = False
        with self.captureOnCommitCallbacks(execute=True):
            with patch("search.tasks.build_current_document", return_value=self.event.payload):
                process_outbox_event(str(self.event.id))
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, SearchOutboxEvent.Status.PENDING)
        self.assertIn("did not confirm", self.event.last_error)
        mock_apply_async.assert_called_once()

    @patch("search.tasks.process_outbox_event.delay")
    def test_expired_processing_lease_is_reclaimed(self, mock_delay):
        self.event.status = SearchOutboxEvent.Status.PROCESSING
        self.event.lease_token = uuid.uuid4()
        self.event.lease_expires_at = timezone.now() - timedelta(seconds=1)
        self.event.save()

        dispatch_pending_outbox()

        self.event.refresh_from_db()
        self.assertEqual(self.event.status, SearchOutboxEvent.Status.PENDING)
        self.assertIsNone(self.event.lease_token)
        mock_delay.assert_called_once_with(str(self.event.id))

    @patch("search.tasks.process_outbox_event.delay")
    def test_active_processing_lease_is_not_reclaimed(self, mock_delay):
        self.event.status = SearchOutboxEvent.Status.PROCESSING
        self.event.lease_token = uuid.uuid4()
        self.event.lease_expires_at = timezone.now() + timedelta(minutes=2)
        self.event.save()

        dispatch_pending_outbox()

        self.event.refresh_from_db()
        self.assertEqual(self.event.status, SearchOutboxEvent.Status.PROCESSING)
        mock_delay.assert_not_called()

    @patch("search.tasks.upsert_document")
    def test_older_event_cannot_overwrite_newer_event(self, mock_upsert):
        newer = SearchOutboxEvent.objects.create(
            event_type=SearchOutboxEvent.EventType.UPSERT,
            document_id=self.event.document_id,
            payload={"id": self.event.document_id, "title": "New"},
        )
        SearchOutboxEvent.objects.filter(id=newer.id).update(
            created_at=self.event.created_at + timedelta(seconds=1)
        )

        process_outbox_event(str(self.event.id))

        self.event.refresh_from_db()
        self.assertEqual(self.event.status, SearchOutboxEvent.Status.DONE)
        mock_upsert.assert_not_called()

    @patch("search.tasks.upsert_document")
    def test_processing_event_cannot_be_claimed_twice(self, mock_upsert):
        self.event.status = SearchOutboxEvent.Status.PROCESSING
        self.event.lease_token = uuid.uuid4()
        self.event.lease_expires_at = timezone.now() + timedelta(minutes=2)
        self.event.save()

        process_outbox_event(str(self.event.id))

        mock_upsert.assert_not_called()

    @patch("search.tasks.process_outbox_event.delay")
    def test_watchdog_respects_retry_backoff(self, mock_delay):
        self.event.available_at = timezone.now() + timedelta(minutes=5)
        self.event.save()
        dispatch_pending_outbox()
        mock_delay.assert_not_called()


class MeilisearchClientTests(TestCase):
    def tearDown(self):
        reset_client()

    @override_settings(
        MEILI_ENABLED=True,
        MEILI_URL="http://meili.test",
        MEILI_MASTER_KEY="master-secret",
        MEILI_SEARCH_KEY="search-only-secret",
    )
    @patch("search.client._new_client")
    def test_search_client_uses_only_restricted_key(self, new_client):
        reset_client()
        _get_search_client()
        new_client.assert_called_once_with("search-only-secret")

    @override_settings(
        MEILI_ENABLED=True,
        MEILI_URL="http://meili.test",
        MEILI_MASTER_KEY="master-secret",
        MEILI_SEARCH_KEY="",
    )
    def test_search_client_never_falls_back_to_master_key(self):
        reset_client()
        self.assertIsNone(_get_search_client())

    @override_settings(
        MEILI_ENABLED=True,
        MEILI_URL="http://meili.test",
        MEILI_MASTER_KEY="same-key",
        MEILI_SEARCH_KEY="same-key",
    )
    def test_master_key_cannot_be_used_as_search_key(self):
        reset_client()
        self.assertIsNone(_get_search_client())

    @patch("search.client._get_search_client")
    def test_search_uses_search_client(self, get_search_client):
        index = MagicMock()
        index.search.return_value = {"hits": []}
        client = MagicMock()
        client.index.return_value = index
        get_search_client.return_value = client

        self.assertEqual(search_documents("query"), {"hits": []})
        client.index.assert_called_once()
        index.search.assert_called_once()

    @patch("search.client.get_index", return_value=None)
    @patch("search.client._get_client", return_value=MagicMock())
    def test_unavailable_admin_index_raises_for_upsert(self, get_client, get_index):
        with self.assertRaises(RuntimeError):
            upsert_document({"id": "task__one"})

    @patch("search.client.get_index")
    @patch("search.client._get_client")
    def test_upsert_waits_for_successful_meilisearch_task(self, get_client, get_index):
        task_info = SimpleNamespace(task_uid=42)
        task_result = SimpleNamespace(status="succeeded", error=None)
        client = MagicMock()
        client.wait_for_task.return_value = task_result
        index = MagicMock()
        index.add_documents.return_value = task_info
        get_client.return_value = client
        get_index.return_value = index

        self.assertTrue(upsert_document({"id": "task__one"}))
        client.wait_for_task.assert_called_once_with(42, timeout_in_ms=30000)

    @patch("search.client.get_index")
    @patch("search.client._get_client")
    def test_failed_meilisearch_task_is_not_success(self, get_client, get_index):
        client = MagicMock()
        client.wait_for_task.return_value = SimpleNamespace(
            status="failed", error={"code": "invalid_document"}
        )
        index = MagicMock()
        index.add_documents.return_value = SimpleNamespace(task_uid=43)
        get_client.return_value = client
        get_index.return_value = index

        with self.assertRaisesRegex(RuntimeError, "failed"):
            upsert_document({"id": "task__one"})


class SearchViewTests(APITestCase):
    def setUp(self):
        reset_client()
        self.user_a = User.objects.create_user(
            email="user_a@example.com", name="User A", password="Password123!"
        )
        self.user_b = User.objects.create_user(
            email="user_b@example.com", name="User B", password="Password123!"
        )
        self.workspace_a = Workspace.objects.create(name="Workspace A", owner=self.user_a)
        self.workspace_b = Workspace.objects.create(name="Workspace B", owner=self.user_b)
        self.project_a = Project.objects.create(workspace=self.workspace_a, name="Project A")
        self.task_a = Task.objects.create(
            project=self.project_a,
            title="Authentication system",
            description="Implement JWT bearer tokens",
        )
        self.search_url = reverse("search")

    def tearDown(self):
        reset_client()

    def test_search_requires_authentication(self):
        response = self.client.get(self.search_url, {"q": "auth"})
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_search_missing_q_returns_400(self):
        self.client.force_authenticate(user=self.user_a)
        response = self.client.get(self.search_url)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("required", response.data["detail"])

    def test_search_empty_q_returns_400(self):
        self.client.force_authenticate(user=self.user_a)
        response = self.client.get(self.search_url, {"q": "   "})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_search_q_too_long_returns_400(self):
        self.client.force_authenticate(user=self.user_a)
        response = self.client.get(self.search_url, {"q": "a" * 301})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("exceeds maximum length", response.data["detail"])

    def test_search_invalid_type_returns_400(self):
        self.client.force_authenticate(user=self.user_a)
        response = self.client.get(self.search_url, {"q": "test", "type": "malicious_type"})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("Invalid resource type", response.data["detail"])

    def test_search_invalid_pagination_returns_400(self):
        self.client.force_authenticate(user=self.user_a)
        response = self.client.get(self.search_url, {"q": "test", "page": "invalid"})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        response = self.client.get(self.search_url, {"q": "test", "page": "-1"})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_search_workspace_isolation_never_trust_client_workspace(self):
        self.client.force_authenticate(user=self.user_a)
        # User A requests workspace_b which they are not a member of
        response = self.client.get(
            self.search_url, {"q": "auth", "workspace_id": str(self.workspace_b.id)}
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        # Must return empty results without error or leakage
        self.assertEqual(response.data["results"], [])
        self.assertEqual(response.data["total"], 0)

    def test_search_invalid_workspace_id_returns_400(self):
        self.client.force_authenticate(user=self.user_a)
        response = self.client.get(
            self.search_url, {"q": "auth", "workspace_id": "not-a-uuid"}
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["detail"], "Invalid workspace_id parameter.")

    @patch("search.views.is_available")
    @patch("search.views.search_documents")
    def test_meilisearch_search_success(self, mock_search_documents, mock_is_available):
        mock_is_available.return_value = True
        mock_search_documents.return_value = {
            "hits": [
                {
                    "id": f"task__{self.task_a.id}",
                    "type": "task",
                    "title": "Authentication system",
                    "content": "Implement JWT bearer tokens",
                    "url": f"/workspaces/{self.workspace_a.id}/projects/{self.project_a.id}/tasks/{self.task_a.id}/",
                    "updated_at": self.task_a.updated_at.isoformat(),
                }
            ],
            "totalHits": 99,
        }
        self.client.force_authenticate(user=self.user_a)
        response = self.client.get(self.search_url, {"q": "auth", "type": "task"})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["degraded"], False)
        self.assertEqual(len(response.data["results"]), 1)
        self.assertEqual(response.data["results"][0]["title"], "Authentication system")
        self.assertEqual(response.data["total"], 1)

    @patch("search.views.is_available", return_value=True)
    @patch("search.views.search_documents")
    def test_meilisearch_search_is_scoped_to_requested_workspace(
        self, mock_search_documents, mock_is_available
    ):
        project_b = Project.objects.create(workspace=self.workspace_b, name="Project B")
        task_b = Task.objects.create(
            project=project_b,
            title="Authentication in workspace B",
            description="Workspace-specific result",
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace_b,
            user=self.user_a,
            role=WorkspaceMembership.RoleChoices.MEMBER,
        )
        mock_search_documents.return_value = {
            "hits": [
                {
                    "id": f"task__{self.task_a.id}",
                    "type": "task",
                    "title": self.task_a.title,
                    "content": self.task_a.description,
                    "url": f"/workspaces/{self.workspace_a.id}/projects/{self.project_a.id}/tasks/{self.task_a.id}/",
                },
                {
                    "id": f"task__{task_b.id}",
                    "type": "task",
                    "title": task_b.title,
                    "content": task_b.description,
                    "url": f"/workspaces/{self.workspace_b.id}/projects/{project_b.id}/tasks/{task_b.id}/",
                },
            ]
        }
        self.client.force_authenticate(user=self.user_a)

        response = self.client.get(
            self.search_url,
            {
                "q": "Authentication",
                "type": "task",
                "workspace_id": str(self.workspace_a.id),
            },
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            [result["id"] for result in response.data["results"]],
            [f"task__{self.task_a.id}"],
        )
        self.assertIn(
            f'workspace_id = "{self.workspace_a.id}"',
            mock_search_documents.call_args.kwargs["filters"],
        )

    @patch("search.views.is_available", return_value=False)
    def test_postgres_fallback_search_is_scoped_to_requested_workspace(
        self, mock_is_available
    ):
        project_b = Project.objects.create(workspace=self.workspace_b, name="Project B")
        Task.objects.create(
            project=project_b,
            title="Authentication in workspace B",
            description="Workspace-specific result",
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace_b,
            user=self.user_a,
            role=WorkspaceMembership.RoleChoices.MEMBER,
        )
        self.client.force_authenticate(user=self.user_a)

        response = self.client.get(
            self.search_url,
            {
                "q": "Authentication",
                "type": "task",
                "workspace_id": str(self.workspace_a.id),
            },
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data["degraded"])
        self.assertEqual(
            [result["id"] for result in response.data["results"]],
            [f"task__{self.task_a.id}"],
        )

    @patch("search.views.is_available", return_value=True)
    @patch("search.views.search_documents")
    def test_workspace_member_can_search_selected_workspace(
        self, mock_search_documents, mock_is_available
    ):
        member = User.objects.create_user(
            email="workspace_member@example.com",
            name="Workspace Member",
            password="Password123!",
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace_a,
            user=member,
            role=WorkspaceMembership.RoleChoices.MEMBER,
        )
        mock_search_documents.return_value = {
            "hits": [
                {
                    "id": f"task__{self.task_a.id}",
                    "type": "task",
                    "title": "Authentication system",
                    "content": "Implement JWT bearer tokens",
                    "url": f"/workspaces/{self.workspace_a.id}/projects/{self.project_a.id}/tasks/{self.task_a.id}/",
                    "updated_at": self.task_a.updated_at.isoformat(),
                }
            ]
        }
        self.client.force_authenticate(user=member)

        response = self.client.get(
            self.search_url,
            {"q": "auth", "workspace_id": str(self.workspace_a.id)},
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data["results"]), 1)

    @patch("search.outbox.SearchOutboxEvent.objects.create")
    def test_task_creation_rolls_back_when_outbox_insert_fails(self, mock_create):
        mock_create.side_effect = RuntimeError("outbox failure")
        self.client.force_authenticate(user=self.user_a)
        with self.assertRaises(RuntimeError):
            self.client.post(
                reverse("project-tasks", kwargs={"project_id": self.project_a.id}),
                {"title": "Atomic task"},
                format="json",
            )
        self.assertFalse(Task.objects.filter(title="Atomic task").exists())

    @patch("search.outbox.SearchOutboxEvent.objects.create", side_effect=RuntimeError)
    def test_document_create_update_and_delete_are_atomic_with_outbox(self, mock_create):
        self.client.force_authenticate(user=self.user_a)
        url = reverse("project-documents", kwargs={"project_id": self.project_a.id})
        with self.assertRaises(RuntimeError):
            self.client.post(
                url,
                {"title": "Atomic document", "content": "content"},
                format="json",
            )
        self.assertFalse(Document.objects.filter(title="Atomic document").exists())

        document = Document.objects.create(
            project=self.project_a,
            title="Existing document",
            content="before",
            created_by=self.user_a,
        )
        detail_url = reverse("document-detail", kwargs={"pk": document.id})
        with self.assertRaises(RuntimeError):
            self.client.patch(detail_url, {"content": "after"}, format="json")
        document.refresh_from_db()
        self.assertEqual(document.content, "before")

        with self.assertRaises(RuntimeError):
            self.client.delete(detail_url)
        self.assertTrue(Document.objects.filter(pk=document.id).exists())

    @patch("search.outbox.SearchOutboxEvent.objects.create", side_effect=RuntimeError)
    def test_task_update_and_delete_are_atomic_with_outbox(self, mock_create):
        self.client.force_authenticate(user=self.user_a)
        detail_url = reverse("task-detail", kwargs={"pk": self.task_a.id})
        with self.assertRaises(RuntimeError):
            self.client.patch(detail_url, {"title": "Changed"}, format="json")
        self.task_a.refresh_from_db()
        self.assertEqual(self.task_a.title, "Authentication system")

        with self.assertRaises(RuntimeError):
            self.client.delete(detail_url)
        self.assertTrue(Task.objects.filter(pk=self.task_a.id).exists())

    def test_project_and_collection_cascade_deletes_enqueue_search_deletes(self):
        task = Task.objects.create(project=self.project_a, title="Cascade task")
        document = Document.objects.create(
            project=self.project_a, title="Cascade document", created_by=self.user_a
        )
        collection = APICollection.objects.create(project=self.project_a, name="Cascade")
        api_request = APIRequest.objects.create(
            collection=collection, name="Cascade request", url="https://api.example.com"
        )
        project_file = ProjectFile.objects.create(
            project=self.project_a,
            uploader=self.user_a,
            public_id="cascade-file-public-id",
            file_name="cascade.txt",
            file_type="text/plain",
            file_size=10,
        )
        self.client.force_authenticate(user=self.user_a)

        response = self.client.delete(
            reverse("project-detail", kwargs={"pk": self.project_a.id})
        )
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        for document_id in (
            f"task__{task.id}",
            f"document__{document.id}",
            f"api_request__{api_request.id}",
            f"file__{project_file.id}",
        ):
            self.assertTrue(
                SearchOutboxEvent.objects.filter(
                    document_id=document_id,
                    event_type=SearchOutboxEvent.EventType.DELETE,
                ).exists()
            )

        project = Project.objects.create(workspace=self.workspace_a, name="Collection project")
        collection = APICollection.objects.create(project=project, name="Delete children")
        child = APIRequest.objects.create(
            collection=collection, name="Delete child", url="https://api.example.com"
        )
        response = self.client.delete(
            reverse("api-collection-detail", kwargs={"pk": collection.id})
        )
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertTrue(
            SearchOutboxEvent.objects.filter(
                document_id=f"api_request__{child.id}",
                event_type=SearchOutboxEvent.EventType.DELETE,
            ).exists()
        )

    @patch("search.views.is_available")
    @patch("search.views.search_documents")
    def test_stale_index_membership_revocation(self, mock_search_documents, mock_is_available):
        # User A used to be in workspace B, but membership was revoked
        mock_is_available.return_value = True
        task_b = Task.objects.create(
            project=Project.objects.create(workspace=self.workspace_b, name="PB"),
            title="Secret Task B",
        )
        # Stale Meilisearch index returns task_b
        mock_search_documents.return_value = {
            "hits": [
                {
                    "id": f"task__{task_b.id}",
                    "type": "task",
                    "title": "Secret Task B",
                    "content": "Confidential",
                    "url": f"/tasks/{task_b.id}/",
                    "updated_at": task_b.updated_at.isoformat(),
                }
            ],
            "totalHits": 1,
        }
        self.client.force_authenticate(user=self.user_a)
        response = self.client.get(self.search_url, {"q": "Secret"})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        # Because candidate ID is validated against DB permissions, task_b is dropped!
        self.assertEqual(len(response.data["results"]), 0)

    @patch("search.views.is_available")
    def test_meilisearch_unavailable_uses_postgres_fallback(self, mock_is_available):
        mock_is_available.return_value = False
        self.client.force_authenticate(user=self.user_a)
        response = self.client.get(self.search_url, {"q": "Authentication"})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data["degraded"])
        self.assertIn("notice", response.data)
        self.assertEqual(len(response.data["results"]), 1)
        self.assertEqual(response.data["results"][0]["id"], f"task__{self.task_a.id}")

    @patch("search.views.pg_search")
    @patch("search.views.is_available")
    def test_both_search_providers_fail_returns_503(self, mock_is_available, mock_pg_search):
        mock_is_available.return_value = False
        mock_pg_search.side_effect = RuntimeError("PostgreSQL search crashed")
        self.client.force_authenticate(user=self.user_a)
        response = self.client.get(self.search_url, {"q": "test"})
        self.assertEqual(response.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertIn("temporarily unavailable", response.data["detail"])


class PgFallbackTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            email="pg_owner@example.com", name="Owner", password="Password123!"
        )
        self.member = User.objects.create_user(
            email="pg_member@example.com", name="Member", password="Password123!"
        )
        self.other_member = User.objects.create_user(
            email="pg_other@example.com", name="Other", password="Password123!"
        )
        self.workspace = Workspace.objects.create(name="PG Workspace", owner=self.owner)
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.member,
            role=WorkspaceMembership.RoleChoices.MEMBER,
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.other_member,
            role=WorkspaceMembership.RoleChoices.MEMBER,
        )
        self.project = Project.objects.create(workspace=self.workspace, name="PG Project")

    def test_pg_fallback_task_search(self):
        task = Task.objects.create(
            project=self.project,
            title="Deploy Postgres",
            description="Setup replication and connection pooling",
        )
        result = pg_search(
            self.owner,
            "Deploy",
            ["task"],
            [self.workspace.id],
        )
        self.assertTrue(result["degraded"])
        self.assertEqual(len(result["results"]), 1)
        self.assertEqual(result["results"][0]["title"], "Deploy Postgres")

    def test_pg_fallback_document_search(self):
        doc = Document.objects.create(
            project=self.project,
            title="Deploy Guide",
            content="Run migrations before restarting service",
            created_by=self.owner,
        )
        result = pg_search(
            self.owner,
            "migrations",
            ["document"],
            [self.workspace.id],
        )
        self.assertEqual(len(result["results"]), 1)
        self.assertEqual(result["results"][0]["id"], f"document__{doc.id}")

    def test_pg_fallback_api_request_search(self):
        col = APICollection.objects.create(project=self.project, name="Payment API")
        req = APIRequest.objects.create(
            collection=col,
            name="Charge Card",
            method=APIRequest.MethodChoices.POST,
            url="https://api.stripe.com/v1/token/path-secret?api_key=query-secret",
        )
        result = pg_search(
            self.owner,
            "stripe",
            ["api_request"],
            [self.workspace.id],
        )
        self.assertEqual(len(result["results"]), 1)
        self.assertEqual(result["results"][0]["id"], f"api_request__{req.id}")
        self.assertNotIn("path-secret", result["results"][0]["snippet"])
        self.assertNotIn("query-secret", result["results"][0]["snippet"])

    def test_pg_search_count_applies_membership_and_member_file_rules(self):
        first_file = ProjectFile.objects.create(
            project=self.project,
            uploader=self.member,
            public_id="count_member_file",
            file_name="matching_contract.pdf",
            file_type="application/pdf",
            file_size=1000,
        )
        other_file = ProjectFile.objects.create(
            project=self.project,
            uploader=self.other_member,
            public_id="count_other_file",
            file_name="matching_contract_other.pdf",
            file_type="application/pdf",
            file_size=1000,
        )

        self.assertEqual(
            pg_search_count(
                self.member, "matching_contract", ["file"], [self.workspace.id]
            ),
            2,
        )
        self.assertEqual(
            pg_search_count(
                self.owner, "matching_contract", ["file"], [self.workspace.id]
            ),
            2,
        )
        self.assertEqual(
            pg_search_count(
                self.member,
                "matching_contract",
                ["file"],
                [Workspace.objects.create(name="Private", owner=self.other_member).id],
            ),
            0,
        )

    def test_pg_fallback_file_search_member_visibility(self):
        file1 = ProjectFile.objects.create(
            project=self.project,
            uploader=self.member,
            public_id="file_1_id",
            file_name="member_contract.pdf",
            file_type="application/pdf",
            file_size=1000,
        )
        file2 = ProjectFile.objects.create(
            project=self.project,
            uploader=self.other_member,
            public_id="file_2_id",
            file_name="other_contract.pdf",
            file_type="application/pdf",
            file_size=1000,
        )

        # Member should see all files in their project
        result_member = pg_search(
            self.member,
            "contract",
            ["file"],
            [self.workspace.id],
        )
        file_ids = [r["id"] for r in result_member["results"]]
        self.assertIn(f"file__{file1.id}", file_ids)
        self.assertIn(f"file__{file2.id}", file_ids)

        # Owner should see all files
        result_owner = pg_search(
            self.owner,
            "contract",
            ["file"],
            [self.workspace.id],
        )
        owner_file_ids = [r["id"] for r in result_owner["results"]]
        self.assertIn(f"file__{file1.id}", owner_file_ids)
        self.assertIn(f"file__{file2.id}", owner_file_ids)

        # Authorized filter should include all project files for member and viewer
        viewer_user = User.objects.create_user(
            email="fallback_viewer@example.com", name="Viewer User"
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=viewer_user,
            role=WorkspaceMembership.RoleChoices.VIEWER,
        )
        candidate_ids = [f"file__{file1.id}", f"file__{file2.id}"]
        auth_member = filter_authorized_result_ids(
            self.member, candidate_ids, [self.workspace.id]
        )
        self.assertEqual(auth_member, set(candidate_ids))

        auth_viewer = filter_authorized_result_ids(
            viewer_user, candidate_ids, [self.workspace.id]
        )
        self.assertEqual(auth_viewer, set(candidate_ids))


class ManagementCommandTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            email="cmd_owner@example.com", name="Owner", password="Password123!"
        )
        self.workspace = Workspace.objects.create(name="Cmd WS", owner=self.owner)
        self.project = Project.objects.create(workspace=self.workspace, name="Cmd Project")
        self.task = Task.objects.create(project=self.project, title="Command Task")

    @patch("search.management.commands.reindex_search.configure_index")
    def test_reindex_command_queues_outbox_events(self, mock_configure_index):
        mock_configure_index.return_value = True

        call_command("reindex_search")
        mock_configure_index.assert_called_once()
        self.assertTrue(
            SearchOutboxEvent.objects.filter(
                document_id=f"task__{self.task.id}",
                event_type=SearchOutboxEvent.EventType.UPSERT,
            ).exists()
        )

    @patch("search.management.commands.reindex_search.configure_index")
    def test_reindex_command_meili_unavailable(self, mock_configure_index):
        mock_configure_index.return_value = False
        call_command("reindex_search")
        mock_configure_index.assert_called_once()

    @patch("search.management.commands.reconcile_search.wait_for_task")
    @patch("search.management.commands.reconcile_search.configure_index")
    @patch("search.management.commands.reconcile_search.get_index")
    def test_reconcile_command_removes_orphans_and_queues_missing(
        self, mock_get_index, mock_configure_index, mock_wait_for_task
    ):
        mock_configure_index.return_value = True
        mock_index = MagicMock()
        # Meilisearch has an orphaned ID ("task__deleted-uuid") but is missing self.task
        mock_index.get_documents.return_value = MagicMock(
            results=[{"id": "task__deleted-uuid"}]
        )
        mock_get_index.return_value = mock_index

        call_command("reconcile_search")
        # Verify orphan was deleted from index
        mock_index.delete_documents.assert_called_with(["task__deleted-uuid"])
        mock_wait_for_task.assert_called_once()
        # Verify missing task was queued in the transactional outbox.
        self.assertTrue(
            SearchOutboxEvent.objects.filter(
                document_id=f"task__{self.task.id}",
            ).exists()
        )
        self.assertEqual(
            SearchOutboxEvent.objects.filter(
                document_id=f"task__{self.task.id}",
                event_type=SearchOutboxEvent.EventType.UPSERT,
            ).count(),
            1,
        )

    def test_replay_failed_search_is_bounded(self):
        events = []
        for _ in range(3):
            event_id = uuid.uuid4()
            events.append(
                SearchOutboxEvent.objects.create(
                    event_type=SearchOutboxEvent.EventType.UPSERT,
                    document_id=f"task__{event_id}",
                    payload={"id": f"task__{event_id}"},
                    status=SearchOutboxEvent.Status.FAILED,
                    attempts=MAX_ATTEMPTS,
                    last_error="failed",
                )
            )
        first_created_at = timezone.now()
        for index, event in enumerate(events):
            SearchOutboxEvent.objects.filter(id=event.id).update(
                created_at=first_created_at + timedelta(seconds=index)
            )
        call_command("replay_failed_search", limit=2)
        self.assertEqual(
            SearchOutboxEvent.objects.filter(
                id__in=[event.id for event in events],
                status=SearchOutboxEvent.Status.PENDING,
                attempts=0,
            ).count(),
            2,
        )
        self.assertEqual(
            SearchOutboxEvent.objects.filter(
                id=events[2].id,
                status=SearchOutboxEvent.Status.FAILED,
            ).count(),
            1,
        )


class MeilisearchRealIntegrationTests(TestCase):
    """
    Integration tests against a live local Meilisearch instance.
    Skipped gracefully when Meilisearch is not running.
    """

    def setUp(self):
        if not is_available():
            self.skipTest("Local Meilisearch instance is not running on MEILI_URL")

    def test_live_meilisearch_indexing_and_search(self):
        from search.client import delete_document, search_documents, upsert_document

        doc_id = f"test_doc__{uuid.uuid4()}"
        doc = {
            "id": doc_id,
            "type": "task",
            "workspace_id": str(uuid.uuid4()),
            "project_id": str(uuid.uuid4()),
            "title": "Integration Test Document",
            "content": "Verify live Meilisearch indexing and search capability",
            "url": "/test/url/",
            "updated_at": "2026-11-16T12:00:00Z",
        }
        upsert_document(doc)
        results = search_documents("Integration", filters=f'type = "task"')
        self.assertIn("hits", results)
        delete_document(doc_id)
