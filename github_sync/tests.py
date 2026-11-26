from datetime import datetime, timedelta, timezone as dt_timezone
import json
from unittest.mock import patch
import uuid

from cryptography.fernet import Fernet
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
import httpx
from rest_framework import status
from rest_framework.test import APIClient

from users.models import User
from workspaces.models import Project, Workspace, WorkspaceMembership

from .client import (
    COMMITS_CAP,
    OPEN_PR_REVIEWS_CAP,
    WORKFLOW_RUNS_CAP,
    GitHubClient,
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
    GitHubWorkflowRun,
)
from .sync import SyncAlreadyRunningError, sync_project_github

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
                                "head": {"ref": "feat/stale"},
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
                            "head": {"ref": "fix/bug"},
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
        self.assertEqual(
            open_pr.first_review_at,
            datetime.fromisoformat(review_iso.replace("Z", "+00:00")),
        )
        closed_pr = GitHubPullRequest.objects.get(project=self.project, number=12)
        self.assertIsNone(closed_pr.first_review_at)

        # Idempotent resync: added=0, updated=0
        result2 = sync_project_github(self.project, transport=transport)
        self.assertEqual(result2.commits.added, 0)
        self.assertEqual(result2.commits.updated, 0)
        self.assertEqual(result2.pull_requests.added, 0)
        self.assertEqual(result2.pull_requests.updated, 0)
        self.assertEqual(result2.workflow_runs.added, 0)
        self.assertEqual(result2.workflow_runs.updated, 0)

        # Disconnect clears connection and all snapshots
        self.client.force_authenticate(user=self.owner)
        del_resp = self.client.delete(self._connect_url())
        self.assertEqual(del_resp.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(GitHubConnection.objects.filter(project=self.project).exists())
        self.assertEqual(GitHubCommit.objects.filter(project=self.project).count(), 0)
        self.assertEqual(GitHubPullRequest.objects.filter(project=self.project).count(), 0)
        self.assertEqual(GitHubWorkflowRun.objects.filter(project=self.project).count(), 0)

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
