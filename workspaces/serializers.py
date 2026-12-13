import logging

from django.contrib.auth import get_user_model
from django.db import models
from django.http import Http404
from rest_framework import serializers

from .models import (
    Document,
    Project,
    Task,
    Workspace,
    WorkspaceInvitation,
    WorkspaceMembership,
)

User = get_user_model()
logger = logging.getLogger(__name__)


class WorkspaceSerializer(serializers.ModelSerializer):
    owner = serializers.ReadOnlyField(source="owner.id")
    slug = serializers.ReadOnlyField()

    class Meta:
        model = Workspace
        fields = [
            "id",
            "name",
            "slug",
            "owner",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "slug", "owner", "created_at", "updated_at"]

    def validate_name(self, value):
        cleaned = value.strip()
        if not cleaned:
            raise serializers.ValidationError("Workspace name cannot be empty.")
        return cleaned


class ProjectSerializer(serializers.ModelSerializer):
    workspace = serializers.ReadOnlyField(source="workspace.id")

    class Meta:
        model = Project
        fields = [
            "id",
            "workspace",
            "name",
            "description",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "workspace", "created_at", "updated_at"]

    def validate_name(self, value):
        cleaned = value.strip()
        if not cleaned:
            raise serializers.ValidationError("Project name cannot be empty.")
        return cleaned


class TaskAssigneeSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ["id", "name", "email", "avatar"]


class TaskSerializer(serializers.ModelSerializer):
    project = serializers.ReadOnlyField(source="project.id")
    assignee = serializers.PrimaryKeyRelatedField(
        queryset=User.objects.none(),
        allow_null=True,
        required=False,
    )
    assignee_detail = TaskAssigneeSerializer(source="assignee", read_only=True)
    linked_pull_request_count = serializers.SerializerMethodField()
    linked_commit_count = serializers.SerializerMethodField()
    linked_pull_requests = serializers.SerializerMethodField()
    linked_commits = serializers.SerializerMethodField()

    class Meta:
        model = Task
        fields = [
            "id",
            "project",
            "number",
            "title",
            "description",
            "status",
            "priority",
            "assignee",
            "assignee_detail",
            "linked_pull_request_count",
            "linked_commit_count",
            "linked_pull_requests",
            "linked_commits",
            "due_date",
            "completed_at",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "project",
            "number",
            "assignee_detail",
            "completed_at",
            "created_at",
            "updated_at",
        ]

    def get_linked_pull_requests(self, obj):
        links = obj.github_links.all()
        return [
            {
                "number": link.pull_request.number,
                "title": link.pull_request.title,
                "state": link.pull_request.state,
                "merged_at": link.pull_request.merged_at,
                "ci_conclusion": getattr(link, "latest_ci_conclusion", None),
            }
            for link in links
            if link.pull_request_id is not None
        ]

    def get_linked_commits(self, obj):
        links = obj.github_links.all()
        return [
            {
                "short_sha": link.commit.sha[:7],
                "headline": link.commit.message_headline,
            }
            for link in links
            if link.commit_id is not None
        ]

    def get_linked_pull_request_count(self, obj):
        count = getattr(obj, "linked_pull_request_count", None)
        if count is not None:
            return count
        return obj.github_links.filter(pull_request__isnull=False).count()

    def get_linked_commit_count(self, obj):
        count = getattr(obj, "linked_commit_count", None)
        if count is not None:
            return count
        return obj.github_links.filter(commit__isnull=False).count()

    def _get_workspace(self):
        instance = getattr(self, "instance", None)
        if instance and hasattr(instance, "project") and hasattr(instance.project, "workspace"):
            return instance.project.workspace
        if "workspace" in self.context:
            return self.context["workspace"]
        if "project" in self.context and hasattr(self.context["project"], "workspace"):
            return self.context["project"].workspace
        if "view" in self.context and hasattr(self.context["view"], "get_project"):
            try:
                return self.context["view"].get_project().workspace
            except Http404:
                logger.warning("Task assignee workspace unavailable during project lookup.")
        return None

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        workspace = self._get_workspace()
        if workspace:
            self.fields["assignee"].queryset = User.objects.filter(
                models.Q(workspace_memberships__workspace=workspace)
                | models.Q(id=workspace.owner_id)
            ).distinct()
        else:
            self.fields["assignee"].queryset = User.objects.none()

    def validate_assignee(self, value):
        if value is None:
            return value

        # Validate only when the assignee value changes, so editing an old task
        # that already has a viewer assignee does not fail.
        if self.instance is not None and self.instance.assignee == value:
            return value

        workspace = self._get_workspace()
        if workspace:
            if value.id == workspace.owner_id:
                return value

            membership = WorkspaceMembership.objects.filter(
                workspace=workspace, user=value
            ).first()
            if not membership:
                raise serializers.ValidationError("Assignee must be a member of the workspace.")

            if membership.role == WorkspaceMembership.RoleChoices.VIEWER:
                raise serializers.ValidationError("Viewers cannot be assigned to tasks.")

            if membership.role not in [
                WorkspaceMembership.RoleChoices.OWNER,
                WorkspaceMembership.RoleChoices.ADMIN,
                WorkspaceMembership.RoleChoices.MEMBER,
            ]:
                raise serializers.ValidationError("Assignee has an invalid role.")
        return value

    def validate_title(self, value):
        cleaned = value.strip()
        if not cleaned:
            raise serializers.ValidationError("Task title cannot be empty.")
        return cleaned

    def validate_status(self, value):
        if value not in Task.StatusChoices.values:
            raise serializers.ValidationError(
                f"Invalid status '{value}'. Allowed choices: {', '.join(Task.StatusChoices.values)}"
            )
        return value

    def validate_priority(self, value):
        if value not in Task.PriorityChoices.values:
            raise serializers.ValidationError(
                f"Invalid priority '{value}'. Allowed choices: {', '.join(Task.PriorityChoices.values)}"
            )
        return value


class TaskListSerializer(TaskSerializer):
    class Meta(TaskSerializer.Meta):
        fields = [
            field
            for field in TaskSerializer.Meta.fields
            if field not in ("linked_pull_requests", "linked_commits")
        ]


class WorkspaceMemberUserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ["id", "name", "email", "avatar"]


class WorkspaceMembershipSerializer(serializers.ModelSerializer):
    user = WorkspaceMemberUserSerializer(read_only=True)
    workspace = serializers.ReadOnlyField(source="workspace.id")
    workspace_name = serializers.ReadOnlyField(source="workspace.name")

    class Meta:
        model = WorkspaceMembership
        fields = [
            "id",
            "workspace",
            "workspace_name",
            "user",
            "role",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "workspace",
            "workspace_name",
            "user",
            "created_at",
            "updated_at",
        ]

    def validate_role(self, value):
        if not value:
            raise serializers.ValidationError("Role cannot be empty.")
        val_upper = str(value).strip().upper()
        if val_upper not in WorkspaceMembership.RoleChoices.values:
            raise serializers.ValidationError(
                f"Invalid role '{value}'. Allowed choices: {', '.join(WorkspaceMembership.RoleChoices.values)}"
            )
        if val_upper == WorkspaceMembership.RoleChoices.OWNER:
            raise serializers.ValidationError("Cannot assign Owner role.")
        return val_upper


class WorkspaceInvitationSerializer(serializers.ModelSerializer):
    workspace = serializers.ReadOnlyField(source="workspace.id")
    workspace_name = serializers.ReadOnlyField(source="workspace.name")
    invited_by = WorkspaceMemberUserSerializer(read_only=True)
    email = serializers.EmailField()

    class Meta:
        model = WorkspaceInvitation
        fields = [
            "id",
            "workspace",
            "workspace_name",
            "email",
            "role",
            "status",
            "invited_by",
            "expires_at",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "workspace",
            "workspace_name",
            "status",
            "invited_by",
            "expires_at",
            "created_at",
            "updated_at",
        ]

    def validate_email(self, value):
        cleaned = value.strip().lower()
        if not cleaned:
            raise serializers.ValidationError("Email is required.")
        return cleaned

    def validate_role(self, value):
        if not value:
            return WorkspaceMembership.RoleChoices.MEMBER
        val_upper = str(value).strip().upper()
        if val_upper not in WorkspaceMembership.RoleChoices.values:
            raise serializers.ValidationError(
                f"Invalid role '{value}'. Allowed choices: {', '.join(WorkspaceMembership.RoleChoices.values)}"
            )
        if val_upper == WorkspaceMembership.RoleChoices.OWNER:
            raise serializers.ValidationError("Cannot invite as Owner.")
        return val_upper


class DocumentSerializer(serializers.ModelSerializer):
    project = serializers.ReadOnlyField(source="project.id")
    created_by = serializers.ReadOnlyField(source="created_by.id")
    created_by_detail = WorkspaceMemberUserSerializer(source="created_by", read_only=True)

    class Meta:
        model = Document
        fields = [
            "id",
            "project",
            "title",
            "content",
            "created_by",
            "created_by_detail",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "project",
            "created_by",
            "created_by_detail",
            "created_at",
            "updated_at",
        ]

    def validate_title(self, value):
        cleaned = value.strip()
        if not cleaned:
            raise serializers.ValidationError("Document title cannot be empty.")
        return cleaned

    def validate_content(self, value):
        if value is None:
            return ""
        return value
