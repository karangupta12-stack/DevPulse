from audit.services import record_audit
from django.db import transaction
from django.utils import timezone
from django.http import Http404
from rest_framework import generics, permissions, status
from rest_framework.exceptions import PermissionDenied
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from rest_framework.views import APIView

from workspaces.models import Project, WorkspaceMembership
from workspaces.views import get_workspace_membership

from .client import (
    GitHubAuthError,
    GitHubClient,
    GitHubClientError,
    GitHubNotFoundError,
    GitHubPermissionError,
    GitHubRateLimitError,
    GitHubRepoMovedError,
    GitHubTimeoutError,
    InvalidRepoIdentifierError,
)
from .crypto import TokenEncryptionError, decrypt_token, encrypt_token, get_token_last4
from .models import (
    GitHubCommit,
    GitHubConnection,
    GitHubPullRequest,
    GitHubWorkflowRun,
)
from .serializers import (
    GitHubCommitSerializer,
    GitHubConnectionStatusSerializer,
    GitHubConnectSerializer,
    GitHubPullRequestSerializer,
    GitHubWorkflowRunSerializer,
)
from .sync import (
    GitHubNotConnectedError,
    SyncAlreadyRunningError,
    sync_project_github,
)
from .health_service import clear_repository_health


class GitHubPagination(PageNumberPagination):
    page_size = 20
    page_size_query_param = "page_size"
    max_page_size = 100


def _get_project_and_membership(project_id, user, *, require_admin: bool = False):
    project = (
        Project.objects.select_related("workspace")
        .filter(id=project_id)
        .first()
    )
    if project is None:
        raise Http404("Project not found.")
    membership = get_workspace_membership(project.workspace, user)
    if require_admin and membership.role not in (
        WorkspaceMembership.RoleChoices.OWNER,
        WorkspaceMembership.RoleChoices.ADMIN,
    ):
        raise PermissionDenied(
            "Only workspace Owner or Admin can manage GitHub integration."
        )
    return project, membership


class GitHubConnectionView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, project_id):
        project, _ = _get_project_and_membership(project_id, request.user)
        connection = GitHubConnection.objects.filter(project=project).first()
        if connection is None or not connection.encrypted_token:
            return Response({"connected": False}, status=status.HTTP_200_OK)
        data = GitHubConnectionStatusSerializer(connection).data
        return Response({"connected": True, **data}, status=status.HTTP_200_OK)

    def post(self, request, project_id):
        project, _ = _get_project_and_membership(
            project_id, request.user, require_admin=True
        )
        serializer = GitHubConnectSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        owner = serializer.validated_data["owner"]
        repo = serializer.validated_data["repo"]
        token = serializer.validated_data["token"]

        try:
            GitHubClient(token).validate_repo(owner, repo)
        except InvalidRepoIdentifierError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except (GitHubAuthError, GitHubPermissionError, GitHubNotFoundError, GitHubRepoMovedError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except GitHubRateLimitError as exc:
            return Response(
                {"detail": str(exc)},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )
        except GitHubTimeoutError as exc:
            return Response(
                {"detail": str(exc)},
                status=status.HTTP_504_GATEWAY_TIMEOUT,
            )
        except GitHubClientError as exc:
            return Response(
                {"detail": str(exc)},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        try:
            encrypted = encrypt_token(token)
        except TokenEncryptionError as exc:
            return Response(
                {"detail": str(exc)},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        last4 = get_token_last4(token)
        created = False
        with transaction.atomic():
            Project.objects.select_for_update().get(pk=project.pk)
            existing = (
                GitHubConnection.objects.select_for_update()
                .filter(project=project)
                .first()
            )
            if existing is None:
                connection = GitHubConnection.objects.create(
                    project=project,
                    owner=owner,
                    repo=repo,
                    encrypted_token=encrypted,
                    token_last4=last4,
                )
                created = True
            else:
                if existing.sync_lock_until and existing.sync_lock_until > timezone.now():
                    return Response({"detail": "GitHub sync is in progress."}, status=status.HTTP_409_CONFLICT)
                repo_changed = existing.owner != owner or existing.repo != repo
                try:
                    token_unchanged = decrypt_token(existing.encrypted_token) == token
                except TokenEncryptionError:
                    token_unchanged = False
                if not repo_changed and token_unchanged:
                    return Response({"connected": True, **GitHubConnectionStatusSerializer(existing).data})
                if repo_changed:
                    clear_repository_health(project.pk)
                    GitHubCommit.objects.filter(project=project).delete()
                    GitHubPullRequest.objects.filter(project=project).delete()
                    GitHubWorkflowRun.objects.filter(project=project).delete()
                    existing.last_synced_at = None
                    existing.last_successful_synced_at = None
                    existing.last_sync_status = GitHubConnection.SyncStatus.NEVER
                    existing.last_sync_error = ""
                existing.owner = owner
                existing.repo = repo
                existing.encrypted_token = encrypted
                existing.token_last4 = last4
                existing.save()
                connection = existing

            record_audit(actor=request.user, action="GITHUB_CONNECTED", object_id=connection.pk, workspace_id=project.workspace_id, project_id=project.pk)
        data = GitHubConnectionStatusSerializer(connection).data
        return Response(
            {"connected": True, **data},
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )

    def delete(self, request, project_id):
        project, _ = _get_project_and_membership(
            project_id, request.user, require_admin=True
        )
        with transaction.atomic():
            Project.objects.select_for_update().get(pk=project.pk)
            existing = GitHubConnection.objects.filter(project=project).first()
            if existing and existing.sync_lock_until and existing.sync_lock_until > timezone.now():
                return Response({"detail": "GitHub sync is in progress."}, status=status.HTTP_409_CONFLICT)
            clear_repository_health(project.pk)
            GitHubCommit.objects.filter(project=project).delete()
            GitHubPullRequest.objects.filter(project=project).delete()
            GitHubWorkflowRun.objects.filter(project=project).delete()
            if existing:
                record_audit(actor=request.user, action="GITHUB_DISCONNECTED", object_id=existing.pk, workspace_id=project.workspace_id, project_id=project.pk)
            GitHubConnection.objects.filter(project=project).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class GitHubSyncView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, project_id):
        project, _ = _get_project_and_membership(
            project_id, request.user, require_admin=True
        )
        try:
            result = sync_project_github(project, actor=request.user)
        except GitHubNotConnectedError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except SyncAlreadyRunningError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)

        http_status = (
            status.HTTP_502_BAD_GATEWAY
            if result.status == GitHubConnection.SyncStatus.FAILED
            else status.HTTP_200_OK
        )
        return Response(result.to_dict(), status=http_status)


class GitHubCommitListView(generics.ListAPIView):
    permission_classes = [permissions.IsAuthenticated]
    serializer_class = GitHubCommitSerializer
    pagination_class = GitHubPagination

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return GitHubCommit.objects.none()
        project, _ = _get_project_and_membership(
            self.kwargs["project_id"], self.request.user
        )
        return GitHubCommit.objects.filter(project=project).order_by(
            "-committed_at", "-created_at"
        )


class GitHubPullRequestListView(generics.ListAPIView):
    permission_classes = [permissions.IsAuthenticated]
    serializer_class = GitHubPullRequestSerializer
    pagination_class = GitHubPagination

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return GitHubPullRequest.objects.none()
        project, _ = _get_project_and_membership(
            self.kwargs["project_id"], self.request.user
        )
        qs = GitHubPullRequest.objects.filter(project=project)
        state = self.request.query_params.get("state")
        if state in ("open", "closed"):
            qs = qs.filter(state=state)
        return qs.order_by("-created_at", "-number")


class GitHubWorkflowRunListView(generics.ListAPIView):
    permission_classes = [permissions.IsAuthenticated]
    serializer_class = GitHubWorkflowRunSerializer
    pagination_class = GitHubPagination

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return GitHubWorkflowRun.objects.none()
        project, _ = _get_project_and_membership(
            self.kwargs["project_id"], self.request.user
        )
        qs = GitHubWorkflowRun.objects.filter(project=project)
        run_status = self.request.query_params.get("status")
        if run_status:
            qs = qs.filter(status=run_status)
        return qs.order_by("-started_at", "-run_id")
