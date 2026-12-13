from datetime import datetime, timedelta, timezone as dt_timezone
import asyncio
import json
from unittest.mock import patch
import uuid

from cryptography.fernet import Fernet
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
import httpx
from rest_framework import status
from rest_framework.test import APIClient

from users.models import User
from workspaces.models import Project, Task, Workspace, WorkspaceMembership

from .client import (
    COMMITS_CAP,
    OPEN_PR_REVIEWS_CAP,
    WORKFLOW_RUNS_CAP,
    GitHubClient,
    GitHubClientError,
    GitHubTimeoutError,
    GitHubPermissionError,
    GitHubRateLimitError,
    GitHubRepoMovedError,
    InvalidRepoIdentifierError,
    validate_owner_repo,
)
from .crypto import (
    TokenEncryptionError,
    decrypt_token,
    encrypt_token,
    get_token_last4,
)
from .models import (
    GitHubCommit,
    GitHubConnection,
    GitHubPullRequest,
    TaskGitHubLink,
    GitHubWorkflowRun,
)
from .sync import (
    SyncAlreadyRunningError,
    _persist_pull_requests,
    _persist_workflow_runs,
    sync_project_github,
)
from .task_references import (
    build_task_github_link,
    parse_task_references,
    recompute_task_github_links,
)

TEST_FERNET_KEY = Fernet.generate_key().decode("utf-8")


@override_settings(GITHUB_TOKEN_ENCRYPTION_KEY=TEST_FERNET_KEY)
class TokenEncryptionTests(TestCase):
    def test_encryption_round_trip(self):
        raw_token = "github_pat_11ABCDEF0123456789_secretvalue"
        encrypted = encrypt_token(raw_token)
        self.assertNotEqual(encrypted, raw_token)
        self.assertNotIn(raw_token, encrypted)
        self.assertEqual(decrypt_token(encrypted), raw_token)
        self.assertEqual(get_token_last4(raw_token), "alue")

    @override_settings(GITHUB_TOKEN_ENCRYPTION_KEY="")
    def test_missing_key_fails_closed(self):
        with self.assertRaises(TokenEncryptionError):
            encrypt_token("ghp_1234567890")
        with self.assertRaises(TokenEncryptionError):
            decrypt_token("gAAAAABsomeciphertext")

    @override_settings(GITHUB_TOKEN_ENCRYPTION_KEY="not-a-valid-fernet-key")
    def test_invalid_key_fails_closed(self):
        with self.assertRaises(TokenEncryptionError):
            encrypt_token("ghp_1234567890")


class GitHubClientTests(TestCase):
    def test_response_size_limit(self):
        async def chunks():
            yield b" " * 24
            yield b" " * 24
            self.fail("Read beyond the response limit")

        transport = httpx.MockTransport(lambda _: httpx.Response(200, content=chunks()))
        client = GitHubClient("fixture", transport=transport)
        with patch("github_sync.client.MAX_RESPONSE_BYTES", 32):
            with self.assertRaisesRegex(GitHubClientError, "size limit"):
                client.validate_repo("org", "repo")

    def test_slow_body_deadline(self):
        async def chunks():
            yield b" "
            await asyncio.Event().wait()

        transport = httpx.MockTransport(lambda _: httpx.Response(200, content=chunks()))
        client = GitHubClient("fixture", transport=transport, timeout_seconds=0.05)
        with self.assertRaises(GitHubTimeoutError):
            client.validate_repo("org", "repo")

    def test_malformed_list_elements(self):
        for element in (None, {"commit": {"author": []}}):
            with self.subTest(element=element):
                transport = httpx.MockTransport(lambda _: httpx.Response(200, json=[element]))
                client = GitHubClient("fixture", transport=transport)
                with self.assertRaisesRegex(GitHubClientError, "Unexpected response format"):
                    client.fetch_commits("org", "repo", timezone.now())

    def test_owner_repo_validation(self):
        self.assertEqual(validate_owner_repo("octocat", "hello-world.py"), ("octocat", "hello-world.py"))
        for bad_owner, bad_repo in [
            ("-bad", "repo"),
            ("bad-", "repo"),
            ("bad/owner", "repo"),
            ("octocat", ".."),
            ("octocat", "a..b"),
            ("octocat", "repo/sub"),
            ("", "repo"),
        ]:
            with self.assertRaises(InvalidRepoIdentifierError):
                validate_owner_repo(bad_owner, bad_repo)

    def test_redirect_treated_as_repo_moved_without_following(self):
        def handler(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.headers["Accept"], "application/vnd.github+json")
            self.assertEqual(request.headers["X-GitHub-Api-Version"], "2022-11-28")
            return httpx.Response(301, headers={"Location": "https://evil.example.com"})

        client = GitHubClient("ghp_testtoken1234", transport=httpx.MockTransport(handler))
        with self.assertRaises(GitHubRepoMovedError) as ctx:
            client.validate_repo("octocat", "old-repo")
        self.assertEqual(str(ctx.exception), "Repository moved or renamed.")

    def test_403_permission_vs_rate_limit(self):
        def perm_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                403,
                json={"message": "Resource not accessible by personal access token - RAW SECRET"},
            )

        client = GitHubClient("ghp_testtoken1234", transport=httpx.MockTransport(perm_handler))
        with self.assertRaises(GitHubPermissionError) as ctx:
            client.fetch_workflow_runs("octocat", "repo", timezone.now() - timedelta(days=90))
        self.assertIn("Actions", str(ctx.exception))
        self.assertNotIn("RAW SECRET", str(ctx.exception))

        def rate_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                403,
                headers={"X-RateLimit-Remaining": "0", "Retry-After": "42"},
                json={"message": "API rate limit exceeded"},
            )

        rl_client = GitHubClient("ghp_testtoken1234", transport=httpx.MockTransport(rate_handler))
        with self.assertRaises(GitHubRateLimitError) as rl_ctx:
            rl_client.fetch_commits("octocat", "repo", timezone.now() - timedelta(days=90))
        self.assertEqual(rl_ctx.exception.retry_after, 42)


@override_settings(GITHUB_TOKEN_ENCRYPTION_KEY=TEST_FERNET_KEY)
class GitHubIntegrationAPITests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.owner = User.objects.create_user(
            email="owner@example.com", name="Owner", password="password123"
        )
        self.admin = User.objects.create_user(
            email="admin@example.com", name="Admin", password="password123"
        )
        self.member = User.objects.create_user(
            email="member@example.com", name="Member", password="password123"
        )
        self.viewer = User.objects.create_user(
            email="viewer@example.com", name="Viewer", password="password123"
        )
        self.outsider = User.objects.create_user(
            email="outsider@example.com", name="Outsider", password="password123"
        )

        self.workspace = Workspace.objects.create(name="WS1", owner=self.owner)
        WorkspaceMembership.objects.create(
            workspace=self.workspace, user=self.admin, role=WorkspaceMembership.RoleChoices.ADMIN
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace, user=self.member, role=WorkspaceMembership.RoleChoices.MEMBER
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace, user=self.viewer, role=WorkspaceMembership.RoleChoices.VIEWER
        )
        self.project = Project.objects.create(workspace=self.workspace, name="Proj1")

        # Separate workspace for cross-workspace isolation tests
        self.other_ws = Workspace.objects.create(name="WS2", owner=self.outsider)
        self.other_project = Project.objects.create(workspace=self.other_ws, name="Proj2")

    def _connect_url(self, project_id=None):
        return reverse(
            "project-github-connection",
            kwargs={"project_id": project_id or self.project.id},
        )

    def _sync_url(self, project_id=None):
        return reverse(
            "project-github-sync",
            kwargs={"project_id": project_id or self.project.id},
        )

    def test_private_project_lookup_is_read_only_and_indistinguishable(self):
        membership = WorkspaceMembership.objects.filter(workspace=self.workspace, user=self.owner)
        membership.delete()
        self.client.force_authenticate(self.outsider)
        existing = self.client.get(self._connect_url())
        missing = self.client.get(self._connect_url(uuid.uuid4()))
        self.assertEqual((existing.status_code, missing.status_code), (404, 404))
        self.assertEqual(existing.json(), missing.json())
        self.client.force_authenticate(self.owner)
        self.assertEqual(self.client.get(self._connect_url()).status_code, 200)
        self.assertFalse(membership.exists())

    def test_invalid_tokens_rejected_before_client(self):
        self.client.force_authenticate(self.owner)
        with patch("github_sync.views.GitHubClient") as client:
            for value in ("a" * 256, "caf\u00e9", "abc\n"):
                response = self.client.post(self._connect_url(), {"owner": "org", "repo": "repo", "token": value}, format="json")
                self.assertEqual(response.status_code, 400)
            client.assert_not_called()

    def test_pr_query_validation(self):
        self.client.force_authenticate(self.owner)
        url = reverse("project-github-pull-requests", kwargs={"project_id": self.project.pk})
        for query in ("state=invalid", "state=open&state=closed", "sort=title", "page=-1", "page=2", "page_size=101"):
            with self.subTest(query=query):
                self.assertEqual(self.client.get(f"{url}?{query}").status_code, 400)

    def test_bounded_upstream_retry_after(self):
        self.client.force_authenticate(self.owner)
        with patch.object(GitHubClient, "validate_repo", side_effect=GitHubRateLimitError("Rate limited", 5000)):
            response = self.client.post(self._connect_url(), {"owner": "org", "repo": "repo", "token": "fixture"}, format="json")
        self.assertEqual((response.status_code, response["Retry-After"]), (429, "900"))

    def test_lease_or_generation_loss_discards_fetched_results(self):
        conn = GitHubConnection.objects.create(project=self.project, owner="org", repo="repo", encrypted_token=encrypt_token("fixture"))
        replacement = uuid.uuid4()
        data = [{"sha": "a" * 40, "commit": {"author": {"date": timezone.now().isoformat()}}}]
        for changes in ({"sync_lock_token": replacement}, {"repo": "new"}):
            with self.subTest(fields=list(changes)):
                def replace_connection(*args, **kwargs):
                    GitHubConnection.objects.filter(pk=conn.pk).update(**changes)
                    return []

                with patch.object(GitHubClient, "fetch_commits", return_value=data), patch.object(
                    GitHubClient, "fetch_pull_requests", return_value=[]
                ), patch.object(GitHubClient, "fetch_workflow_runs", side_effect=replace_connection):
                    result = sync_project_github(self.project)
                conn.refresh_from_db()
                self.assertEqual(result.status, "FAILED")
                self.assertEqual(conn.last_sync_status, "RUNNING")
                self.assertFalse(GitHubCommit.objects.filter(project=self.project).exists())
                self.assertIsNotNone(conn.sync_lock_token)
                if "sync_lock_token" in changes:
                    self.assertEqual(conn.sync_lock_token, replacement)
                GitHubConnection.objects.filter(pk=conn.pk).update(sync_lock_until=None)

    def test_unexpected_sync_failure_finalizes_owner_lease(self):
        conn = GitHubConnection.objects.create(project=self.project, owner="org", repo="repo", encrypted_token=encrypt_token("fixture"))
        with patch.object(GitHubClient, "fetch_commits", side_effect=RuntimeError("internal diagnostic")):
            result = sync_project_github(self.project)
        conn.refresh_from_db()
        self.assertEqual(result.status, conn.last_sync_status)
        self.assertEqual(conn.last_sync_status, "FAILED")
        self.assertIsNone(conn.sync_lock_token)
        self.assertIsNone(conn.sync_lock_until)
        self.assertNotIn("internal diagnostic", conn.last_sync_error)

    def test_rbac_permissions_and_cross_workspace_isolation(self):
        raw_token = "ghp_secret_token_9876"
        with patch.object(GitHubClient, "validate_repo", return_value={"id": 1}):
            # Viewer and Member cannot connect
            for user in (self.viewer, self.member):
                self.client.force_authenticate(user=user)
                resp = self.client.post(
                    self._connect_url(),
                    {"owner": "octocat", "repo": "hello", "token": raw_token},
                    format="json",
                )
                self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

            # Outsider gets 404
            self.client.force_authenticate(user=self.outsider)
            resp = self.client.post(
                self._connect_url(),
                {"owner": "octocat", "repo": "hello", "token": raw_token},
                format="json",
            )
            self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

            # Admin can connect
            self.client.force_authenticate(user=self.admin)
            resp = self.client.post(
                self._connect_url(),
                {"owner": "octocat", "repo": "hello", "token": raw_token},
                format="json",
            )
            self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
            self.assertTrue(resp.data["connected"])
            self.assertEqual(resp.data["token_last4"], "9876")
            self.assertNotIn(raw_token, json.dumps(resp.data))
            self.assertNotIn("encrypted_token", resp.data)

        # Viewer and Member can read status & lists, cannot sync or disconnect
        for user in (self.viewer, self.member):
            self.client.force_authenticate(user=user)
            self.assertEqual(self.client.get(self._connect_url()).status_code, status.HTTP_200_OK)
            self.assertEqual(
                self.client.get(
                    reverse("project-github-commits", kwargs={"project_id": self.project.id})
                ).status_code,
                status.HTTP_200_OK,
            )
            self.assertEqual(
                self.client.get(
                    reverse("project-github-pull-requests", kwargs={"project_id": self.project.id})
                ).status_code,
                status.HTTP_200_OK,
            )
            self.assertEqual(
                self.client.get(
                    reverse("project-github-workflow-runs", kwargs={"project_id": self.project.id})
                ).status_code,
                status.HTTP_200_OK,
            )
            self.assertEqual(
                self.client.post(self._sync_url()).status_code, status.HTTP_403_FORBIDDEN
            )
            self.assertEqual(
                self.client.delete(self._connect_url()).status_code,
                status.HTTP_403_FORBIDDEN,
            )

        # Outsider gets 404 on read/sync/disconnect
        self.client.force_authenticate(user=self.outsider)
        self.assertEqual(self.client.get(self._connect_url()).status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(self.client.post(self._sync_url()).status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(self.client.delete(self._connect_url()).status_code, status.HTTP_404_NOT_FOUND)

    def test_invalid_repo_and_invalid_token_on_connect(self):
        self.client.force_authenticate(user=self.owner)
        resp = self.client.post(
            self._connect_url(),
            {"owner": "octo/cat", "repo": "hello", "token": "ghp_123456"},
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

        def unauthorized_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(401, json={"message": "Bad credentials"})

        with patch("github_sync.views.GitHubClient") as mock_cls:
            mock_cls.return_value = GitHubClient(
                "ghp_bad", transport=httpx.MockTransport(unauthorized_handler)
            )
            resp = self.client.post(
                self._connect_url(),
                {"owner": "octocat", "repo": "hello", "token": "ghp_bad"},
                format="json",
            )
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(GitHubConnection.objects.filter(project=self.project).exists())

    def test_sync_idempotency_reviews_and_disconnect_clearing(self):
        raw_token = "ghp_valid_token_4321"
        conn = GitHubConnection.objects.create(
            project=self.project,
            owner="octocat",
            repo="hello",
            encrypted_token=encrypt_token(raw_token),
            token_last4="4321",
        )
        now = timezone.now()
        recent_iso = (now - timedelta(days=2)).isoformat().replace("+00:00", "Z")
        stale_open_iso = (now - timedelta(days=150)).isoformat().replace("+00:00", "Z")
        review_iso = (now - timedelta(days=1)).isoformat().replace("+00:00", "Z")
        self_review_iso = (now - timedelta(days=2)).isoformat().replace("+00:00", "Z")
        pending_review_iso = (now - timedelta(days=3)).isoformat().replace("+00:00", "Z")

        def transport_handler(request: httpx.Request) -> httpx.Response:
            path = request.url.path
            if path.endswith("/commits"):
                return httpx.Response(
                    200,
                    json=[
                        {
                            "sha": "a" * 40,
                            "author": None,  # nullable author_login
                            "commit": {
                                "author": {"name": None, "date": recent_iso, "email": "x@y.com"},
                                "message": "Initial commit\n\nDetailed body here",
                            },
                        }
                    ],
                )
            if path.endswith("/pulls"):
                state = request.url.params.get("state")
                if state == "open":
                    return httpx.Response(
                        200,
                        json=[
                            {
                                "number": 10,
                                "title": "Stale Open PR",
                                "state": "open",
                                "user": {"login": "alice"},
                                "head": {"ref": "feat/stale", "sha": "d" * 40},
                                "created_at": stale_open_iso,
                                "updated_at": stale_open_iso,
                                "merged_at": None,
                                "closed_at": None,
                            }
                        ],
                    )
                return httpx.Response(
                    200,
                    json=[
                        {
                            "number": 12,
                            "title": "Merged PR",
                            "state": "closed",
                            "user": {"login": "bob"},
                            "head": {"ref": "fix/bug", "sha": "e" * 40},
                            "created_at": recent_iso,
                            "updated_at": recent_iso,
                            "merged_at": recent_iso,
                            "closed_at": recent_iso,
                        }
                    ],
                )
            if path.endswith("/pulls/10/reviews"):
                return httpx.Response(
                    200,
                    json=[
                        # Self-review: must be ignored
                        {"user": {"login": "alice"}, "state": "COMMENTED", "submitted_at": self_review_iso},
                        # Pending review: must be ignored
                        {"user": {"login": "carol"}, "state": "PENDING", "submitted_at": pending_review_iso},
                        # Valid review
                        {"user": {"login": "carol"}, "state": "APPROVED", "submitted_at": review_iso},
                    ],
                )
            if path.endswith("/actions/runs"):
                return httpx.Response(
                    200,
                    json={
                        "workflow_runs": [
                            {
                                "id": 5001,
                                "name": "CI",
                                "status": "completed",
                                "conclusion": "success",
                                "run_started_at": recent_iso,
                                "updated_at": recent_iso,
                                "head_sha": "d" * 40,
                                "head_branch": "feat/stale",
                            }
                        ]
                    },
                )
            return httpx.Response(404)

        transport = httpx.MockTransport(transport_handler)
        result1 = sync_project_github(self.project, transport=transport)
        self.assertEqual(result1.status, GitHubConnection.SyncStatus.SUCCESS)
        self.assertEqual(result1.commits.added, 1)
        self.assertEqual(result1.pull_requests.added, 2)
        self.assertEqual(result1.workflow_runs.added, 1)

        commit = GitHubCommit.objects.get(project=self.project, sha="a" * 40)
        self.assertIsNone(commit.author_login)
        self.assertIsNone(commit.author_name)
        self.assertEqual(commit.message_headline, "Initial commit")
        self.assertEqual(commit.message_body, "Detailed body here")

        open_pr = GitHubPullRequest.objects.get(project=self.project, number=10)
        self.assertIsNotNone(open_pr.first_review_at)
        self.assertEqual(open_pr.head_sha, "d" * 40)
        self.assertEqual(
            open_pr.first_review_at,
            datetime.fromisoformat(review_iso.replace("Z", "+00:00")),
        )
        closed_pr = GitHubPullRequest.objects.get(project=self.project, number=12)
        self.assertIsNone(closed_pr.first_review_at)
        self.assertEqual(closed_pr.head_sha, "e" * 40)
        workflow_run = GitHubWorkflowRun.objects.get(project=self.project, run_id=5001)
        self.assertEqual(workflow_run.head_sha, "d" * 40)
        self.assertEqual(workflow_run.head_branch, "feat/stale")

        # Idempotent resync: added=0, updated=0
        result2 = sync_project_github(self.project, transport=transport)
        self.assertEqual(result2.commits.added, 0)
        self.assertEqual(result2.commits.updated, 0)
        self.assertEqual(result2.pull_requests.added, 0)
        self.assertEqual(result2.pull_requests.updated, 0)
        self.assertEqual(result2.workflow_runs.added, 0)
        self.assertEqual(result2.workflow_runs.updated, 0)

        # Disconnect clears connection and all snapshots
        linked_task = Task.objects.create(project=self.project, title="Linked task")
        TaskGitHubLink.objects.create(task=linked_task, commit=commit)
        TaskGitHubLink.objects.create(task=linked_task, pull_request=open_pr)
        self.assertEqual(TaskGitHubLink.objects.count(), 2)
        self.client.force_authenticate(user=self.owner)
        del_resp = self.client.delete(self._connect_url())
        self.assertEqual(del_resp.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(GitHubConnection.objects.filter(project=self.project).exists())
        self.assertEqual(GitHubCommit.objects.filter(project=self.project).count(), 0)
        self.assertEqual(GitHubPullRequest.objects.filter(project=self.project).count(), 0)
        self.assertEqual(GitHubWorkflowRun.objects.filter(project=self.project).count(), 0)
        self.assertEqual(TaskGitHubLink.objects.count(), 0)

    def test_changing_repo_clears_old_snapshots_atomically(self):
        GitHubConnection.objects.create(
            project=self.project,
            owner="octocat",
            repo="old-repo",
            encrypted_token=encrypt_token("ghp_old_1111"),
            token_last4="1111",
        )
        GitHubCommit.objects.create(
            project=self.project,
            sha="b" * 40,
            message_headline="Old commit",
            committed_at=timezone.now(),
        )
        self.client.force_authenticate(user=self.owner)
        with patch.object(GitHubClient, "validate_repo", return_value={"id": 2}):
            resp = self.client.post(
                self._connect_url(),
                {"owner": "octocat", "repo": "new-repo", "token": "ghp_new_2222"},
                format="json",
            )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(GitHubCommit.objects.filter(project=self.project).count(), 0)
        conn = GitHubConnection.objects.get(project=self.project)
        self.assertEqual(conn.repo, "new-repo")
        self.assertEqual(conn.token_last4, "2222")

    def test_partial_failure_does_not_rollback_successful_resources_or_delete_existing(self):
        GitHubConnection.objects.create(
            project=self.project,
            owner="octocat",
            repo="hello",
            encrypted_token=encrypt_token("ghp_partial_1234"),
            token_last4="1234",
        )
        # Pre-existing workflow run should NOT be deleted when workflow runs fetch fails
        GitHubWorkflowRun.objects.create(
            project=self.project,
            run_id=999,
            workflow_name="Existing Run",
            status="completed",
            conclusion="success",
            started_at=timezone.now(),
        )
        recent_iso = (timezone.now() - timedelta(days=1)).isoformat().replace("+00:00", "Z")

        def partial_handler(request: httpx.Request) -> httpx.Response:
            path = request.url.path
            if path.endswith("/commits"):
                return httpx.Response(
                    200,
                    json=[
                        {
                            "sha": "c" * 40,
                            "author": {"login": "dev"},
                            "commit": {"author": {"name": "Dev", "date": recent_iso}, "message": "Fix"},
                        }
                    ],
                )
            if path.endswith("/pulls"):
                return httpx.Response(200, json=[])
            if path.endswith("/actions/runs"):
                return httpx.Response(403, json={"message": "Secret raw github error body"})
            return httpx.Response(404)

        result = sync_project_github(
            self.project, transport=httpx.MockTransport(partial_handler)
        )
        self.assertEqual(result.status, GitHubConnection.SyncStatus.PARTIAL)
        self.assertEqual(result.commits.added, 1)
        self.assertIn("workflow_runs", result.resource_errors)
        self.assertNotIn("Secret raw github error body", result.error)
        self.assertTrue(GitHubCommit.objects.filter(project=self.project, sha="c" * 40).exists())
        self.assertTrue(GitHubWorkflowRun.objects.filter(project=self.project, run_id=999).exists())

    def test_concurrent_sync_lock_and_stale_lease_takeover(self):
        conn = GitHubConnection.objects.create(
            project=self.project,
            owner="octocat",
            repo="hello",
            encrypted_token=encrypt_token("ghp_lock_1234"),
            token_last4="1234",
            sync_lock_until=timezone.now() + timedelta(seconds=60),
            sync_lock_token=uuid.uuid4(),
        )
        with self.assertRaises(SyncAlreadyRunningError):
            sync_project_github(self.project)

        # Stale lease can be taken over
        conn.sync_lock_until = timezone.now() - timedelta(seconds=5)
        conn.save(update_fields=["sync_lock_until"])

        def empty_handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/actions/runs"):
                return httpx.Response(200, json={"workflow_runs": []})
            return httpx.Response(200, json=[])

        result = sync_project_github(
            self.project, transport=httpx.MockTransport(empty_handler)
        )
        self.assertEqual(result.status, GitHubConnection.SyncStatus.SUCCESS)
        conn.refresh_from_db()
        self.assertIsNone(conn.sync_lock_until)
        self.assertIsNone(conn.sync_lock_token)

    def test_pagination_caps_and_open_pr_review_cap(self):
        GitHubConnection.objects.create(
            project=self.project,
            owner="octocat",
            repo="hello",
            encrypted_token=encrypt_token("ghp_caps_1234"),
            token_last4="1234",
        )
        recent_iso = (timezone.now() - timedelta(days=1)).isoformat().replace("+00:00", "Z")
        review_calls = []

        def cap_handler(request: httpx.Request) -> httpx.Response:
            path = request.url.path
            if path.endswith("/commits"):
                page = int(request.url.params.get("page", 1))
                return httpx.Response(
                    200,
                    json=[
                        {
                            "sha": f"{page:02d}{i:038d}",
                            "author": {"login": "u"},
                            "commit": {"author": {"name": "U", "date": recent_iso}, "message": "m"},
                        }
                        for i in range(100)
                    ],
                )
            if path.endswith("/pulls"):
                if request.url.params.get("state") == "open":
                    return httpx.Response(
                        200,
                        json=[
                            {
                                "number": 100 + i,
                                "title": f"Open {i}",
                                "state": "open",
                                "user": {"login": "author"},
                                "head": {"ref": "b"},
                                "created_at": recent_iso,
                                "updated_at": recent_iso,
                            }
                            for i in range(40)
                        ],
                    )
                return httpx.Response(200, json=[])
            if "/reviews" in path:
                review_calls.append(path)
                return httpx.Response(200, json=[])
            if path.endswith("/actions/runs"):
                page = int(request.url.params.get("page", 1))
                return httpx.Response(
                    200,
                    json={
                        "workflow_runs": [
                            {
                                "id": page * 1000 + i,
                                "name": "CI",
                                "status": "completed",
                                "conclusion": "success",
                                "run_started_at": recent_iso,
                                "updated_at": recent_iso,
                            }
                            for i in range(100)
                        ]
                    },
                )
            return httpx.Response(404)

        result = sync_project_github(
            self.project, transport=httpx.MockTransport(cap_handler)
        )
        self.assertEqual(result.commits.added, COMMITS_CAP)
        self.assertEqual(result.workflow_runs.added, WORKFLOW_RUNS_CAP)
        self.assertEqual(len(review_calls), OPEN_PR_REVIEWS_CAP)

    def test_timeout_handling_returns_sanitized_error(self):
        GitHubConnection.objects.create(
            project=self.project,
            owner="octocat",
            repo="hello",
            encrypted_token=encrypt_token("ghp_timeout_1234"),
            token_last4="1234",
        )

        def timeout_handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("raw internal timeout detail with Authorization")

        result = sync_project_github(
            self.project, transport=httpx.MockTransport(timeout_handler)
        )
        self.assertEqual(result.status, GitHubConnection.SyncStatus.FAILED)
        self.assertNotIn("Authorization", result.error)
        self.assertIn("timed out", result.error)

    def test_sync_recomputes_task_links_from_upserted_snapshots(self):
        GitHubConnection.objects.create(
            project=self.project,
            owner="octocat",
            repo="hello",
            encrypted_token=encrypt_token("ghp_task_refs_1234"),
            token_last4="1234",
        )
        task = Task.objects.create(project=self.project, title="Referenced task")
        committed_at = (timezone.now() - timedelta(days=1)).isoformat()

        def transport_for(message):
            def handler(request: httpx.Request) -> httpx.Response:
                if request.url.path.endswith("/commits"):
                    return httpx.Response(
                        200,
                        json=[
                            {
                                "sha": "9" * 40,
                                "author": None,
                                "commit": {
                                    "author": {"date": committed_at},
                                    "message": message,
                                },
                            }
                        ],
                    )
                if request.url.path.endswith("/pulls"):
                    return httpx.Response(200, json=[])
                if request.url.path.endswith("/actions/runs"):
                    return httpx.Response(200, json={"workflow_runs": []})
                return httpx.Response(404)

            return httpx.MockTransport(handler)

        first_result = sync_project_github(
            self.project, transport=transport_for("TASK-1 referenced")
        )
        self.assertEqual(first_result.status, GitHubConnection.SyncStatus.SUCCESS)
        commit = GitHubCommit.objects.get(project=self.project, sha="9" * 40)
        self.assertTrue(TaskGitHubLink.objects.filter(task=task, commit=commit).exists())

        second_result = sync_project_github(
            self.project, transport=transport_for("Reference removed")
        )
        self.assertEqual(second_result.status, GitHubConnection.SyncStatus.SUCCESS)
        self.assertFalse(TaskGitHubLink.objects.filter(task=task, commit=commit).exists())


class TaskReferenceParserTests(TestCase):
    def test_reference_boundaries_case_and_multiple_matches(self):
        references = parse_task_references(
            "TASK-0 task-12 TASK-3 and TASK-12; TASK-1234567 "
            "MYTASK-14 TASK-15abc xTASK-16 TASK-17x"
        )
        self.assertEqual(references, {0, 3, 12})


class TaskGitHubLinkTests(TestCase):
    def setUp(self):
        owner = User.objects.create_user(
            email="task-links@example.com", name="Task Links", password="password123"
        )
        workspace = Workspace.objects.create(name="Task Link Workspace", owner=owner)
        self.project = Project.objects.create(workspace=workspace, name="Primary")
        self.other_project = Project.objects.create(workspace=workspace, name="Other")
        self.tasks = [
            Task.objects.create(project=self.project, title=f"Task {number}")
            for number in range(1, 5)
        ]
        self.other_task = Task.objects.create(
            project=self.other_project, title="Other project task"
        )

    def test_recompute_scans_commit_fields_and_only_pr_title_and_branch(self):
        commit = GitHubCommit.objects.create(
            project=self.project,
            sha="a" * 40,
            message_headline="TASK-1 task-1 TASK-0 TASK-1234567",
            message_body="Work for TASK-2 and unrelated TASK-99 MYTASK-4 TASK-3abc",
            committed_at=timezone.now(),
        )
        _persist_pull_requests(
            self.project,
            [
                {
                    "number": 20,
                    "title": "Handle TASK-1",
                    "body": "TASK-4 must not link",
                    "state": "open",
                    "head": {"ref": "feature/task-3", "sha": "b" * 40},
                    "created_at": timezone.now().isoformat(),
                }
            ],
            {},
        )

        self.assertEqual(recompute_task_github_links(self.project), 4)
        links = list(
            TaskGitHubLink.objects.filter(task__project=self.project).order_by(
                "task__number", "commit_id"
            )
        )
        self.assertEqual(len(links), 4)
        self.assertEqual(
            set(
                TaskGitHubLink.objects.filter(commit=commit).values_list(
                    "task__number", flat=True
                )
            ),
            {1, 2},
        )
        pr = GitHubPullRequest.objects.get(project=self.project, number=20)
        self.assertEqual(
            set(
                TaskGitHubLink.objects.filter(pull_request=pr).values_list(
                    "task__number", flat=True
                )
            ),
            {1, 3},
        )
        self.assertFalse(
            TaskGitHubLink.objects.filter(task=self.tasks[3]).exists()
        )

    def test_recompute_is_idempotent_and_removes_removed_references(self):
        commit = GitHubCommit.objects.create(
            project=self.project,
            sha="c" * 40,
            message_headline="TASK-1",
            message_body="TASK-2",
            committed_at=timezone.now(),
        )
        first_count = recompute_task_github_links(self.project)
        self.assertEqual(first_count, 2)
        self.assertEqual(recompute_task_github_links(self.project), 2)
        self.assertEqual(TaskGitHubLink.objects.count(), 2)

        commit.message_headline = "No task reference"
        commit.save(update_fields=["message_headline"])
        self.assertEqual(recompute_task_github_links(self.project), 1)
        self.assertFalse(
            TaskGitHubLink.objects.filter(task=self.tasks[0], commit=commit).exists()
        )
        self.assertTrue(
            TaskGitHubLink.objects.filter(task=self.tasks[1], commit=commit).exists()
        )

    def test_recompute_is_project_scoped_and_link_builder_rejects_cross_project(self):
        commit = GitHubCommit.objects.create(
            project=self.project,
            sha="d" * 40,
            message_headline="TASK-1",
            committed_at=timezone.now(),
        )
        recompute_task_github_links(self.project)
        self.assertTrue(
            TaskGitHubLink.objects.filter(task=self.tasks[0], commit=commit).exists()
        )
        self.assertFalse(
            TaskGitHubLink.objects.filter(task=self.other_task, commit=commit).exists()
        )
        with self.assertRaises(ValidationError):
            build_task_github_link(self.other_task, commit=commit)

    def test_failed_replace_rolls_back_old_links(self):
        commit = GitHubCommit.objects.create(
            project=self.project,
            sha="e" * 40,
            message_headline="TASK-1",
            committed_at=timezone.now(),
        )
        recompute_task_github_links(self.project)
        old_link_id = TaskGitHubLink.objects.get(commit=commit).id
        commit.message_headline = "TASK-2"
        commit.save(update_fields=["message_headline"])

        with patch(
            "github_sync.task_references.TaskGitHubLink.objects.bulk_create",
            side_effect=IntegrityError("simulated insert failure"),
        ):
            with self.assertRaises(IntegrityError):
                recompute_task_github_links(self.project)

        self.assertEqual(
            list(
                TaskGitHubLink.objects.filter(commit=commit).values_list(
                    "id", flat=True
                )
            ),
            [old_link_id],
        )

    def test_database_enforces_target_and_unique_constraints(self):
        commit = GitHubCommit.objects.create(
            project=self.project,
            sha="f" * 40,
            message_headline="Commit",
            committed_at=timezone.now(),
        )
        pull_request = GitHubPullRequest.objects.create(
            project=self.project,
            number=30,
            title="PR",
            state="open",
            created_at=timezone.now(),
        )
        task = self.tasks[0]
        TaskGitHubLink.objects.create(task=task, commit=commit)
        TaskGitHubLink.objects.create(task=task, pull_request=pull_request)

        invalid_targets = [
            {"task": self.tasks[1]},
            {"task": self.tasks[1], "commit": commit, "pull_request": pull_request},
        ]
        for values in invalid_targets:
            with self.subTest(values=values):
                with self.assertRaises(IntegrityError):
                    with transaction.atomic():
                        TaskGitHubLink.objects.create(**values)

        for values in (
            {"task": task, "commit": commit},
            {"task": task, "pull_request": pull_request},
        ):
            with self.subTest(unique_values=values):
                with self.assertRaises(IntegrityError):
                    with transaction.atomic():
                        TaskGitHubLink.objects.create(**values)

    def test_snapshot_upserts_populate_and_update_head_fields(self):
        now = timezone.now()
        pr_payload = {
            "number": 50,
            "title": "PR",
            "state": "open",
            "head": {"ref": "branch-one", "sha": "1" * 40},
            "created_at": now.isoformat(),
        }
        _persist_pull_requests(self.project, [pr_payload], {})
        pr_payload["head"] = {"ref": "branch-two", "sha": "2" * 40}
        self.assertEqual(_persist_pull_requests(self.project, [pr_payload], {}).updated, 1)
        pull_request = GitHubPullRequest.objects.get(project=self.project, number=50)
        self.assertEqual(pull_request.head_sha, "2" * 40)
        self.assertEqual(pull_request.head_branch, "branch-two")

        run_payload = {
            "id": 500,
            "name": "CI",
            "status": "completed",
            "conclusion": "success",
            "run_started_at": now.isoformat(),
            "head_sha": "3" * 40,
            "head_branch": "branch-three",
        }
        _persist_workflow_runs(self.project, [run_payload])
        run_payload.update(head_sha="4" * 40, head_branch="branch-four")
        self.assertEqual(_persist_workflow_runs(self.project, [run_payload]).updated, 1)
        workflow_run = GitHubWorkflowRun.objects.get(project=self.project, run_id=500)
        self.assertEqual(workflow_run.head_sha, "4" * 40)
        self.assertEqual(workflow_run.head_branch, "branch-four")


class TaskGitHubAPIResponseTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.owner = User.objects.create_user(
            email="task-api-owner@example.com", name="Owner", password="password123"
        )
        self.member = User.objects.create_user(
            email="task-api-member@example.com", name="Member", password="password123"
        )
        self.viewer = User.objects.create_user(
            email="task-api-viewer@example.com", name="Viewer", password="password123"
        )
        self.workspace = Workspace.objects.create(name="Task API Workspace", owner=self.owner)
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.member,
            role=WorkspaceMembership.RoleChoices.MEMBER,
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.viewer,
            role=WorkspaceMembership.RoleChoices.VIEWER,
        )
        self.project = Project.objects.create(workspace=self.workspace, name="API project")
        self.task = Task.objects.create(project=self.project, title="Linked task")
        self.pull_request = GitHubPullRequest.objects.create(
            project=self.project,
            number=42,
            title="Fix linked task",
            state="closed",
            merged_at=timezone.now(),
            created_at=timezone.now(),
            head_sha="a" * 40,
        )
        self.commit = GitHubCommit.objects.create(
            project=self.project,
            sha="b" * 40,
            message_headline="Implement linked task",
            committed_at=timezone.now(),
        )
        TaskGitHubLink.objects.create(task=self.task, pull_request=self.pull_request)
        TaskGitHubLink.objects.create(task=self.task, commit=self.commit)
        now = timezone.now()
        GitHubWorkflowRun.objects.create(
            project=self.project,
            run_id=1,
            workflow_name="Old matching run",
            status="completed",
            conclusion="failure",
            started_at=now - timedelta(days=2),
            head_sha="a" * 40,
        )
        GitHubWorkflowRun.objects.create(
            project=self.project,
            run_id=2,
            workflow_name="Latest matching run",
            status="completed",
            conclusion="success",
            started_at=now - timedelta(days=1),
            head_sha="a" * 40,
        )
        GitHubWorkflowRun.objects.create(
            project=self.project,
            run_id=3,
            workflow_name="Different SHA",
            status="completed",
            conclusion="cancelled",
            started_at=now,
            head_sha="c" * 40,
        )
        self.task_list_url = reverse(
            "project-tasks", kwargs={"project_id": self.project.id}
        )
        self.task_detail_url = reverse("task-detail", kwargs={"pk": self.task.id})

    def test_detail_includes_linked_records_and_latest_matching_ci(self):
        self.client.force_authenticate(user=self.owner)
        response = self.client.get(self.task_detail_url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.data["linked_pull_requests"],
            [
                {
                    "number": 42,
                    "title": "Fix linked task",
                    "state": "closed",
                    "merged_at": response.data["linked_pull_requests"][0]["merged_at"],
                    "ci_conclusion": "success",
                }
            ],
        )
        self.assertEqual(
            response.data["linked_commits"],
            [{"short_sha": "bbbbbbb", "headline": "Implement linked task"}],
        )
        self.assertEqual(response.data["linked_pull_request_count"], 1)
        self.assertEqual(response.data["linked_commit_count"], 1)

    def test_no_matching_ci_run_returns_null_and_read_roles_are_unchanged(self):
        unmatched_task = Task.objects.create(
            project=self.project, title="No CI task"
        )
        unmatched_pr = GitHubPullRequest.objects.create(
            project=self.project,
            number=43,
            title="No matching run",
            state="open",
            created_at=timezone.now(),
            head_sha="z" * 40,
        )
        TaskGitHubLink.objects.create(
            task=unmatched_task, pull_request=unmatched_pr
        )
        missing_conclusion_task = Task.objects.create(
            project=self.project, title="Missing conclusion task"
        )
        missing_conclusion_pr = GitHubPullRequest.objects.create(
            project=self.project,
            number=44,
            title="Matching run without conclusion",
            state="open",
            created_at=timezone.now(),
            head_sha="d" * 40,
        )
        TaskGitHubLink.objects.create(
            task=missing_conclusion_task, pull_request=missing_conclusion_pr
        )
        GitHubWorkflowRun.objects.create(
            project=self.project,
            run_id=4,
            workflow_name="No conclusion",
            status="completed",
            conclusion=None,
            started_at=timezone.now(),
            head_sha="d" * 40,
        )

        for user in (self.member, self.viewer):
            with self.subTest(role=user.email):
                self.client.force_authenticate(user=user)
                self.assertEqual(
                    self.client.get(self.task_list_url).status_code, 200
                )
                detail = self.client.get(
                    reverse("task-detail", kwargs={"pk": unmatched_task.id})
                )
                self.assertEqual(detail.status_code, 200)
                self.assertIsNone(
                    detail.data["linked_pull_requests"][0]["ci_conclusion"]
                )
                missing_conclusion = self.client.get(
                    reverse(
                        "task-detail", kwargs={"pk": missing_conclusion_task.id}
                    )
                )
                self.assertEqual(missing_conclusion.status_code, 200)
                self.assertIsNone(
                    missing_conclusion.data["linked_pull_requests"][0][
                        "ci_conclusion"
                    ]
                )

    def test_list_returns_counts_only_and_query_count_does_not_grow_per_task(self):
        self.client.force_authenticate(user=self.owner)

        def capture_list_query_count():
            with CaptureQueriesContext(connection) as queries:
                response = self.client.get(self.task_list_url)
            self.assertEqual(response.status_code, 200)
            self.assertNotIn("linked_pull_requests", response.data[0])
            self.assertNotIn("linked_commits", response.data[0])
            self.assertIn("linked_pull_request_count", response.data[0])
            self.assertIn("linked_commit_count", response.data[0])
            return len(queries), [query["sql"] for query in queries]

        first_count, _ = capture_list_query_count()
        for index in range(4):
            task = Task.objects.create(
                project=self.project, title=f"Additional task {index}"
            )
            commit = GitHubCommit.objects.create(
                project=self.project,
                sha=f"{index + 10:040d}",
                message_headline="Additional commit",
                committed_at=timezone.now(),
            )
            TaskGitHubLink.objects.create(task=task, commit=commit)
        expanded_count, expanded_queries = capture_list_query_count()
        self.assertEqual(
            expanded_count,
            first_count,
            msg="\n".join(expanded_queries),
        )
