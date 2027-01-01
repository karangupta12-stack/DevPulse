from audit.services import record_audit
import datetime
import logging
from itertools import chain
from django.db import models, transaction
from django.db.models import Count, OuterRef, Prefetch, Q, Subquery
from django.http import Http404
from django.utils import timezone
from rest_framework import generics, permissions, status, viewsets
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.generics import get_object_or_404
from rest_framework.response import Response

from .models import (
    APIRequest,
    Document,
    ProjectFile,
    Project,
    Task,
    Workspace,
    WorkspaceInvitation,
    WorkspaceMembership,
)
from .serializers import (
    DocumentSerializer,
    ProjectSerializer,
    TaskSerializer,
    TaskListSerializer,
    WorkspaceInvitationSerializer,
    WorkspaceMembershipSerializer,
    WorkspaceSerializer,
)
from github_sync.models import GitHubWorkflowRun, TaskGitHubLink
from notifications.events import notify_task_assigned, notify_task_status_changed
from search.outbox import (
    enqueue_delete_events,
    enqueue_document_delete,
    enqueue_document_upsert,
    enqueue_task_delete,
    enqueue_task_upsert,
)


logger = logging.getLogger(__name__)


def get_workspace_membership(workspace, user):
    workspace.ensure_owner_membership()
    membership = WorkspaceMembership.objects.filter(
        workspace=workspace,
        user=user,
    ).first()
    if not membership:
        raise Http404("Workspace not found.")
    return membership


def ensure_project_write_permission(membership):
    if membership.role == WorkspaceMembership.RoleChoices.VIEWER:
        raise PermissionDenied("Viewers have read-only access to projects.")


def ensure_task_write_permission(membership):
    if membership.role == WorkspaceMembership.RoleChoices.VIEWER:
        raise PermissionDenied("Viewers have read-only access to tasks.")


def _iter_workspace_search_document_ids(*, project_id=None, workspace_id=None):
    task_filter = {"project_id": project_id} if project_id else {
        "project__workspace_id": workspace_id
    }
    document_filter = task_filter
    file_filter = (
        {"project_id": project_id}
        if project_id
        else {"project__workspace_id": workspace_id}
    )
    request_filter = (
        {"collection__project_id": project_id}
        if project_id
        else {"collection__project__workspace_id": workspace_id}
    )
    return chain(
        (f"task__{id}" for id in Task.objects.filter(**task_filter).values_list("id", flat=True).iterator()),
        (f"document__{id}" for id in Document.objects.filter(**document_filter).values_list("id", flat=True).iterator()),
        (f"api_request__{id}" for id in APIRequest.objects.filter(**request_filter).values_list("id", flat=True).iterator()),
        (f"file__{id}" for id in ProjectFile.objects.filter(**file_filter).values_list("id", flat=True).iterator()),
    )


class WorkspaceViewSet(viewsets.ModelViewSet):
    permission_classes = [permissions.IsAuthenticated]
    serializer_class = WorkspaceSerializer

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Workspace.objects.none()
        return Workspace.objects.filter(
            models.Q(owner=self.request.user) | models.Q(memberships__user=self.request.user)
        ).distinct()

    def get_object(self):
        workspace = super().get_object()
        membership = get_workspace_membership(workspace, self.request.user)
        if self.request.method in ["PUT", "PATCH"]:
            if membership.role not in [
                WorkspaceMembership.RoleChoices.OWNER,
                WorkspaceMembership.RoleChoices.ADMIN,
            ]:
                raise PermissionDenied("Only Owner or Admin can update the workspace.")
        elif self.request.method == "DELETE":
            if membership.role != WorkspaceMembership.RoleChoices.OWNER:
                raise PermissionDenied("Only the workspace owner can delete the workspace.")
        return workspace

    def perform_create(self, serializer):
        workspace = serializer.save(owner=self.request.user)
        workspace.ensure_owner_membership()

    def perform_update(self, serializer):
        with transaction.atomic():
            current = Workspace.objects.select_for_update().get(pk=serializer.instance.pk)
            workspace = serializer.save()
            if current.name != workspace.name:
                record_audit(actor=self.request.user, action="WORKSPACE_RENAMED", object_id=workspace.pk, workspace_id=workspace.pk)

    def perform_destroy(self, instance):
        with transaction.atomic():
            record_audit(actor=self.request.user, action="WORKSPACE_DELETED", object_id=instance.pk, workspace_id=instance.pk)
            enqueue_delete_events(
                _iter_workspace_search_document_ids(workspace_id=instance.id)
            )
            instance.delete()


class WorkspaceProjectListCreateView(generics.ListCreateAPIView):
    permission_classes = [permissions.IsAuthenticated]
    serializer_class = ProjectSerializer

    def get_workspace(self, require_write=False):
        workspace_id = self.kwargs.get("workspace_id")
        workspace = get_object_or_404(Workspace, id=workspace_id)
        membership = get_workspace_membership(workspace, self.request.user)
        if require_write:
            ensure_project_write_permission(membership)
        return workspace

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Project.objects.none()
        workspace = self.get_workspace()
        return Project.objects.filter(workspace=workspace)

    def perform_create(self, serializer):
        workspace = self.get_workspace(require_write=True)
        with transaction.atomic():
            project = serializer.save(workspace=workspace)
            record_audit(actor=self.request.user, action="PROJECT_CREATED", object_id=project.pk, workspace_id=workspace.pk, project_id=project.pk)


class ProjectDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [permissions.IsAuthenticated]
    serializer_class = ProjectSerializer

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Project.objects.none()
        return Project.objects.filter(
            models.Q(workspace__owner=self.request.user)
            | models.Q(workspace__memberships__user=self.request.user)
        ).distinct()

    def get_object(self):
        project = super().get_object()
        membership = get_workspace_membership(project.workspace, self.request.user)
        if self.request.method in ["PUT", "PATCH"]:
            ensure_project_write_permission(membership)
        elif self.request.method == "DELETE":
            if membership.role not in [
                WorkspaceMembership.RoleChoices.OWNER,
                WorkspaceMembership.RoleChoices.ADMIN,
            ]:
                raise PermissionDenied("Only Owner or Admin can delete projects.")
        return project

    def perform_destroy(self, instance):
        with transaction.atomic():
            record_audit(actor=self.request.user, action="PROJECT_DELETED", object_id=instance.pk, workspace_id=instance.workspace_id, project_id=instance.pk)
            enqueue_delete_events(
                _iter_workspace_search_document_ids(project_id=instance.id)
            )
            instance.delete()


class ProjectTaskListCreateView(generics.ListCreateAPIView):
    permission_classes = [permissions.IsAuthenticated]
    serializer_class = TaskSerializer

    def get_serializer_class(self):
        if self.request.method == "GET":
            return TaskListSerializer
        return TaskSerializer

    def get_project(self, require_write=False):
        project_id = self.kwargs.get("project_id")
        project = get_object_or_404(Project, id=project_id)
        membership = get_workspace_membership(project.workspace, self.request.user)
        if require_write:
            ensure_task_write_permission(membership)
        return project

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Task.objects.none()
        project = self.get_project()
        return (
            Task.objects.filter(project=project)
            .select_related("project", "assignee")
            .annotate(
                linked_pull_request_count=Count(
                    "github_links__pull_request", distinct=True
                ),
                linked_commit_count=Count("github_links__commit", distinct=True),
            )
        )

    def get_serializer_context(self):
        context = super().get_serializer_context()
        if not getattr(self, "swagger_fake_view", False):
            try:
                project = self.get_project()
                context["project"] = project
                context["workspace"] = project.workspace
            except Http404:
                logger.warning("Task serializer context unavailable during project lookup.")
        return context

    def perform_create(self, serializer):
        project = self.get_project(require_write=True)
        create_project_task(serializer, project, self.request.user)


def create_project_task(serializer, project, actor):
    with transaction.atomic():
        task = serializer.save(project=project)
        enqueue_task_upsert(task)
    if task.assignee:
        notify_task_assigned(task, actor=actor)
    return task


class TaskDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [permissions.IsAuthenticated]
    serializer_class = TaskSerializer

    def perform_update(self, serializer):
        old_task = self.get_object()
        old_assignee_id = old_task.assignee_id
        old_status = old_task.status
        with transaction.atomic():
            task = serializer.save()
            enqueue_task_upsert(task)

        if task.assignee_id and task.assignee_id != old_assignee_id:
            notify_task_assigned(task, actor=self.request.user)

        if task.status != old_status and task.assignee:
            notify_task_status_changed(
                task,
                actor=self.request.user,
                old_status=old_status,
            )

    def perform_destroy(self, instance):
        task_id = instance.id
        with transaction.atomic():
            record_audit(actor=self.request.user, action="TASK_DELETED", object_id=instance.pk, workspace_id=instance.project.workspace_id, project_id=instance.project_id, details={"task_number": instance.number})
            instance.delete()
            enqueue_task_delete(task_id)

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Task.objects.none()
        latest_ci_conclusion = (
            GitHubWorkflowRun.objects.filter(
                project_id=OuterRef("pull_request__project_id"),
                head_sha__isnull=False,
                head_sha=OuterRef("pull_request__head_sha"),
                started_at__isnull=False,
            )
            .order_by("-started_at", "-run_id")
            .values("conclusion")[:1]
        )
        github_links = TaskGitHubLink.objects.select_related(
            "commit", "pull_request"
        ).annotate(
            latest_ci_conclusion=Subquery(latest_ci_conclusion)
        )
        return Task.objects.filter(
            models.Q(project__workspace__owner=self.request.user)
            | models.Q(project__workspace__memberships__user=self.request.user)
        ).select_related("project__workspace", "assignee").annotate(
            linked_pull_request_count=Count(
                "github_links__pull_request", distinct=True
            ),
            linked_commit_count=Count("github_links__commit", distinct=True),
        ).prefetch_related(Prefetch("github_links", queryset=github_links)).distinct()

    def get_object(self):
        task = super().get_object()
        membership = get_workspace_membership(task.project.workspace, self.request.user)
        if self.request.method in ["PUT", "PATCH", "DELETE"]:
            ensure_task_write_permission(membership)
        return task

    def get_serializer_context(self):
        context = super().get_serializer_context()
        if not getattr(self, "swagger_fake_view", False):
            try:
                task = self.get_object()
                context["project"] = task.project
                context["workspace"] = task.project.workspace
            except (Http404, PermissionDenied):
                logger.warning("Task serializer context unavailable during task access check.")
        return context


class WorkspaceMemberListAPIView(generics.ListAPIView):
    permission_classes = [permissions.IsAuthenticated]
    serializer_class = WorkspaceMembershipSerializer

    def get_workspace(self):
        workspace_id = self.kwargs.get("workspace_id")
        workspace = get_object_or_404(Workspace, id=workspace_id)
        workspace.ensure_owner_membership()

        is_member = WorkspaceMembership.objects.filter(
            workspace=workspace,
            user=self.request.user,
        ).exists()

        if not is_member:
            raise Http404("Workspace not found.")

        return workspace

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return WorkspaceMembership.objects.none()
        workspace = self.get_workspace()
        return WorkspaceMembership.objects.filter(workspace=workspace).select_related("user", "workspace")


class WorkspaceInvitationListCreateAPIView(generics.ListCreateAPIView):
    permission_classes = [permissions.IsAuthenticated]
    serializer_class = WorkspaceInvitationSerializer

    def get_workspace_and_check_permission(self):
        workspace_id = self.kwargs.get("workspace_id")
        workspace = get_object_or_404(Workspace, id=workspace_id)
        workspace.ensure_owner_membership()

        membership = WorkspaceMembership.objects.filter(
            workspace=workspace,
            user=self.request.user,
        ).first()

        if not membership:
            raise Http404("Workspace not found.")

        if membership.role not in [
            WorkspaceMembership.RoleChoices.OWNER,
            WorkspaceMembership.RoleChoices.ADMIN,
        ]:
            raise PermissionDenied("Only Owner or Admin can manage invitations.")

        return workspace

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return WorkspaceInvitation.objects.none()
        workspace = self.get_workspace_and_check_permission()
        now = timezone.now()
        WorkspaceInvitation.objects.filter(
            workspace=workspace,
            status=WorkspaceInvitation.StatusChoices.PENDING,
            expires_at__lt=now,
        ).update(status=WorkspaceInvitation.StatusChoices.EXPIRED)
        return WorkspaceInvitation.objects.filter(workspace=workspace).select_related("invited_by", "workspace")

    def perform_create(self, serializer):
        workspace = self.get_workspace_and_check_permission()
        email = serializer.validated_data.get("email").strip().lower()
        role = serializer.validated_data.get("role", WorkspaceMembership.RoleChoices.MEMBER)

        caller_membership = WorkspaceMembership.objects.filter(
            workspace=workspace,
            user=self.request.user,
        ).first()
        if (
            caller_membership
            and caller_membership.role != WorkspaceMembership.RoleChoices.OWNER
            and role == WorkspaceMembership.RoleChoices.ADMIN
        ):
            raise PermissionDenied("Only the workspace owner can grant the Admin role.")

        if WorkspaceMembership.objects.filter(
            workspace=workspace,
            user__email__iexact=email,
        ).exists():
            raise ValidationError({"email": "User is already a member of this workspace."})

        now = timezone.now()
        if WorkspaceInvitation.objects.filter(
            workspace=workspace,
            email__iexact=email,
            status=WorkspaceInvitation.StatusChoices.PENDING,
            expires_at__gt=now,
        ).exists():
            raise ValidationError({"email": "An active invitation already exists for this email."})

        with transaction.atomic():
            expires_at = now + datetime.timedelta(days=7)
            invitation = serializer.save(
                workspace=workspace,
                invited_by=self.request.user,
                email=email,
                role=role,
                expires_at=expires_at,
                status=WorkspaceInvitation.StatusChoices.PENDING,
            )
            record_audit(actor=self.request.user, action="MEMBER_INVITED", object_id=invitation.pk, workspace_id=workspace.pk, details={"role": role})



class WorkspaceMemberDetailAPIView(generics.RetrieveUpdateDestroyAPIView):
    def perform_update(self, serializer):
        with transaction.atomic():
            previous = WorkspaceMembership.objects.select_for_update().get(pk=serializer.instance.pk)
            member = serializer.save()
            if previous.role != member.role:
                record_audit(actor=self.request.user, action="MEMBER_ROLE_CHANGED", object_id=member.pk,
                    workspace_id=member.workspace_id, details={"target_id": str(member.user_id), "old_role": previous.role, "new_role": member.role})

    def perform_destroy(self, instance):
        with transaction.atomic():
            record_audit(actor=self.request.user, action="MEMBER_REMOVED", object_id=instance.pk,
                workspace_id=instance.workspace_id, details={"target_id": str(instance.user_id)})
            instance.delete()

    permission_classes = [permissions.IsAuthenticated]
    serializer_class = WorkspaceMembershipSerializer

    def get_object(self):
        membership_id = self.kwargs.get("pk")
        target_membership = get_object_or_404(
            WorkspaceMembership.objects.select_related("workspace", "user"),
            id=membership_id,
        )
        workspace = target_membership.workspace
        workspace.ensure_owner_membership()

        caller_membership = WorkspaceMembership.objects.filter(
            workspace=workspace,
            user=self.request.user,
        ).first()

        if not caller_membership:
            raise Http404("Workspace membership not found.")

        if caller_membership.role not in [
            WorkspaceMembership.RoleChoices.OWNER,
            WorkspaceMembership.RoleChoices.ADMIN,
        ]:
            raise PermissionDenied("Only Owner or Admin can manage members.")

        if caller_membership.role == WorkspaceMembership.RoleChoices.ADMIN:
            if target_membership.role == WorkspaceMembership.RoleChoices.ADMIN and caller_membership.id != target_membership.id:
                if self.request.method in ["PATCH", "PUT", "DELETE"]:
                    raise PermissionDenied("Admins cannot modify or remove other Admins. Only Owner can.")

        self.caller_membership = caller_membership
        return target_membership

    def update(self, request, *args, **kwargs):
        partial = kwargs.pop("partial", True)
        instance = self.get_object()

        if instance.role == WorkspaceMembership.RoleChoices.OWNER or instance.user == instance.workspace.owner:
            raise ValidationError({"detail": "Owner role cannot be modified."})

        serializer = self.get_serializer(instance, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)

        new_role = serializer.validated_data.get("role")
        if new_role == WorkspaceMembership.RoleChoices.ADMIN:
            caller_membership = getattr(self, "caller_membership", None)
            if not caller_membership:
                caller_membership = WorkspaceMembership.objects.filter(
                    workspace=instance.workspace,
                    user=request.user,
                ).first()
            if not caller_membership or caller_membership.role != WorkspaceMembership.RoleChoices.OWNER:
                raise PermissionDenied("Only the workspace owner can grant the Admin role.")

        self.perform_update(serializer)
        return Response(serializer.data)

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()

        if instance.role == WorkspaceMembership.RoleChoices.OWNER or instance.user == instance.workspace.owner:
            raise ValidationError({"detail": "Owner cannot be removed from the workspace."})

        self.perform_destroy(instance)
        return Response(status=status.HTTP_204_NO_CONTENT)


class AcceptInvitationAPIView(generics.GenericAPIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, pk=None):
        invitation = get_object_or_404(
            WorkspaceInvitation.objects.select_related("workspace"),
            id=pk,
        )

        now = timezone.now()

        if invitation.status == WorkspaceInvitation.StatusChoices.PENDING and now > invitation.expires_at:
            invitation.status = WorkspaceInvitation.StatusChoices.EXPIRED
            invitation.save(update_fields=["status", "updated_at"])
            raise ValidationError({"detail": "Invitation has expired."})

        if invitation.status != WorkspaceInvitation.StatusChoices.PENDING:
            raise ValidationError(
                {"detail": f"Invitation has already been {invitation.status.lower()}."}
            )

        if request.user.email.strip().lower() != invitation.email.strip().lower():
            raise PermissionDenied("This invitation was issued to a different email address.")

        if WorkspaceMembership.objects.filter(
            workspace=invitation.workspace,
            user=request.user,
        ).exists():
            invitation.status = WorkspaceInvitation.StatusChoices.ACCEPTED
            invitation.save(update_fields=["status", "updated_at"])
            raise ValidationError({"detail": "You are already a member of this workspace."})

        with transaction.atomic():
            invitation = WorkspaceInvitation.objects.select_for_update().get(pk=invitation.pk)
            if invitation.status != WorkspaceInvitation.StatusChoices.PENDING:
                raise ValidationError({"detail": "Invitation is no longer pending."})
            membership = WorkspaceMembership.objects.create(
                workspace=invitation.workspace,
                user=request.user,
                role=invitation.role,
            )
            invitation.status = WorkspaceInvitation.StatusChoices.ACCEPTED
            invitation.save(update_fields=["status", "updated_at"])

            record_audit(actor=request.user, action="INVITATION_ACCEPTED", object_id=invitation.pk,
                workspace_id=invitation.workspace_id, details={"role": invitation.role})
        return Response(
            {
                "detail": "Invitation accepted successfully.",
                "membership": WorkspaceMembershipSerializer(membership).data,
            },
            status=status.HTTP_200_OK,
        )


class RejectInvitationAPIView(generics.GenericAPIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, pk=None):
        invitation = get_object_or_404(WorkspaceInvitation, id=pk)

        if request.user.email.strip().lower() != invitation.email.strip().lower():
            raise PermissionDenied("This invitation was issued to a different email address.")

        if invitation.status != WorkspaceInvitation.StatusChoices.PENDING:
            raise ValidationError(
                {"detail": f"Invitation is already {invitation.status.lower()}."}
            )

        invitation.status = WorkspaceInvitation.StatusChoices.REJECTED
        invitation.save(update_fields=["status", "updated_at"])

        return Response(
            {"detail": "Invitation rejected successfully."},
            status=status.HTTP_200_OK,
        )


class UserInvitationListView(generics.ListAPIView):
    permission_classes = [permissions.IsAuthenticated]
    serializer_class = WorkspaceInvitationSerializer

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return WorkspaceInvitation.objects.none()
        now = timezone.now()
        WorkspaceInvitation.objects.filter(
            email__iexact=self.request.user.email,
            status=WorkspaceInvitation.StatusChoices.PENDING,
            expires_at__lt=now,
        ).update(status=WorkspaceInvitation.StatusChoices.EXPIRED)

        return WorkspaceInvitation.objects.filter(
            email__iexact=self.request.user.email,
            status=WorkspaceInvitation.StatusChoices.PENDING,
        ).select_related("workspace", "invited_by")


class WorkspaceInvitationDetailView(generics.RetrieveDestroyAPIView):
    permission_classes = [permissions.IsAuthenticated]
    serializer_class = WorkspaceInvitationSerializer

    def get_object(self):
        invitation_id = self.kwargs.get("pk")
        invitation = get_object_or_404(
            WorkspaceInvitation.objects.select_related("workspace"),
            id=invitation_id,
        )
        workspace = invitation.workspace
        workspace.ensure_owner_membership()

        caller_membership = WorkspaceMembership.objects.filter(
            workspace=workspace,
            user=self.request.user,
        ).first()

        if not caller_membership:
            raise Http404("Invitation not found.")

        if caller_membership.role not in [
            WorkspaceMembership.RoleChoices.OWNER,
            WorkspaceMembership.RoleChoices.ADMIN,
        ]:
            raise PermissionDenied("Only Owner or Admin can manage invitations.")

        return invitation


class ProjectDocumentListCreateView(generics.ListCreateAPIView):
    permission_classes = [permissions.IsAuthenticated]
    serializer_class = DocumentSerializer

    def get_project(self, require_write=False):
        project_id = self.kwargs.get("project_id")
        project = get_object_or_404(
            Project.objects.select_related("workspace"),
            id=project_id,
        )
        workspace = project.workspace
        workspace.ensure_owner_membership()

        membership = WorkspaceMembership.objects.filter(
            workspace=workspace,
            user=self.request.user,
        ).first()

        if not membership:
            raise Http404("Project not found.")

        if require_write and membership.role == WorkspaceMembership.RoleChoices.VIEWER:
            raise PermissionDenied("Viewers have read-only access to documents.")

        return project

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Document.objects.none()
        project = self.get_project(require_write=False)
        return Document.objects.filter(project=project).select_related("created_by", "project")

    def perform_create(self, serializer):
        project = self.get_project(require_write=True)
        with transaction.atomic():
            document = serializer.save(project=project, created_by=self.request.user)
            enqueue_document_upsert(document)


class DocumentDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [permissions.IsAuthenticated]
    serializer_class = DocumentSerializer

    def perform_update(self, serializer):
        with transaction.atomic():
            document = serializer.save()
            enqueue_document_upsert(document)

    def perform_destroy(self, instance):
        doc_id = instance.id
        with transaction.atomic():
            record_audit(actor=self.request.user, action="DOCUMENT_DELETED", object_id=instance.pk, workspace_id=instance.project.workspace_id, project_id=instance.project_id)
            instance.delete()
            enqueue_document_delete(doc_id)

    def get_object(self):
        document_id = self.kwargs.get("pk")
        document = get_object_or_404(
            Document.objects.select_related("project", "project__workspace", "created_by"),
            id=document_id,
        )
        workspace = document.project.workspace
        workspace.ensure_owner_membership()

        membership = WorkspaceMembership.objects.filter(
            workspace=workspace,
            user=self.request.user,
        ).first()

        if not membership:
            raise Http404("Document not found.")

        if self.request.method in ["PATCH", "PUT", "DELETE"]:
            if membership.role == WorkspaceMembership.RoleChoices.VIEWER:
                raise PermissionDenied("Viewers have read-only access to documents.")

        return document
