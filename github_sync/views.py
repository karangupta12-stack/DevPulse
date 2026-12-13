from audit.services import record_audit
from django.db import transaction
from django.utils import timezone
from django.http import Http404
from rest_framework import generics, permissions, status
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from rest_framework.views import APIView

from workspaces.models import Project, WorkspaceMembership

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


    def paginate_queryset(self, queryset, request, view=None):
        params = request.query_params
        allowed = {"page", "page_size"} | getattr(view, "filter_params", set())
        if any(key not in allowed or len(values) != 1 for key, values in params.lists()):
            raise ValidationError("Unknown or duplicate query parameter.")
        for key, limit in (("page", 2147483647), ("page_size", self.max_page_size)):
            if key in params:
                value = params[key]
                if not value.isascii() or not value.isdecimal() or len(value) > 10 or not 1 <= int(value) <= limit:
                    raise ValidationError("Invalid pagination.")
        try:
            return super().paginate_queryset(queryset, request, view)
        except NotFound:
            raise ValidationError("Invalid pagination.") from None


def _get_project(project_id, user, *, require_admin: bool = False):
    project = (
        Project.objects.select_related("workspace")
        .filter(id=project_id)
        .first()
    )
    if project is None:
        raise Http404("Project not found.")
    role = WorkspaceMembership.objects.filter(workspace_id=project.workspace_id, user=user).values_list("role", flat=True).first()
    if role is None:
        if project.workspace.owner_id != user.pk:
            raise Http404("Project not found.")
        role = WorkspaceMembership.RoleChoices.OWNER
    if require_admin and role not in (
        WorkspaceMembership.RoleChoices.OWNER,
        WorkspaceMembership.RoleChoices.ADMIN,
    ):
        raise PermissionDenied(
            "Only workspace Owner or Admin can manage GitHub integration."
        )
    return project


class GitHubConnectionView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, project_id):
        project = _get_project(project_id, request.user)
        connection = GitHubConnection.objects.filter(project=project).first()
        if connection is None or not connection.encrypted_token:
            return Response({"connected": False}, status=status.HTTP_200_OK)
        data = GitHubConnectionStatusSerializer(connection).data
        return Response({"connected": True, **data}, status=status.HTTP_200_OK)

    def post(self, request, project_id):
        project = _get_project(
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
                headers={"Retry-After": str(exc.retry_after)},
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
        project = _get_project(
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
        project = _get_project(
            project_id, request.user, require_admin=True
        )
        try:
            result = sync_project_github(project, actor=request.user)
        except GitHubNotConnectedError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except SyncAlreadyRunningError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)

        if result.retry_after is not None:
            return Response(result.to_dict(), status=429, headers={"Retry-After": str(result.retry_after)})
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
        project = _get_project(
            self.kwargs["project_id"], self.request.user
        )
        return GitHubCommit.objects.filter(project=project).order_by(
            "-committed_at", "-created_at"
        )


class GitHubPullRequestListView(generics.ListAPIView):
    permission_classes = [permissions.IsAuthenticated]
    filter_params = {"state"}
    serializer_class = GitHubPullRequestSerializer
    pagination_class = GitHubPagination

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return GitHubPullRequest.objects.none()
        project = _get_project(
            self.kwargs["project_id"], self.request.user
        )
        qs = GitHubPullRequest.objects.filter(project=project)
        state = self.request.query_params.get("state")
        if state is not None:
            if state not in ("open", "closed"):
                raise ValidationError("Invalid pull request state.")
            qs = qs.filter(state=state)
        return qs.order_by("-created_at", "-number")


class GitHubWorkflowRunListView(generics.ListAPIView):
    permission_classes = [permissions.IsAuthenticated]
    filter_params = {"status"}
    serializer_class = GitHubWorkflowRunSerializer
    pagination_class = GitHubPagination

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return GitHubWorkflowRun.objects.none()
        project = _get_project(
            self.kwargs["project_id"], self.request.user
        )
        qs = GitHubWorkflowRun.objects.filter(project=project)
        run_status = self.request.query_params.get("status")
        if run_status:
            qs = qs.filter(status=run_status)
        return qs.order_by("-started_at", "-run_id")
