import uuid
from django.conf import settings
from django.db import models, router, transaction
from django.utils import timezone
from django.utils.text import slugify

from core.models import BaseModel


class Workspace(BaseModel):
    name = models.CharField(max_length=100)
    slug = models.SlugField(max_length=140, unique=True, db_index=True)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="workspaces",
    )

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Workspace"
        verbose_name_plural = "Workspaces"

    def ensure_owner_membership(self):
        if self.owner_id:
            membership, _ = WorkspaceMembership.objects.get_or_create(
                workspace=self,
                user=self.owner,
                defaults={"role": WorkspaceMembership.RoleChoices.OWNER},
            )
            return membership
        return None

    def save(self, *args, **kwargs):
        is_new = self._state.adding
        if not self.slug:
            base_slug = slugify(self.name) or "workspace"
            slug = base_slug
            counter = 1
            while Workspace.objects.filter(slug=slug).exclude(pk=self.pk).exists():
                slug = f"{base_slug}-{counter}"
                counter += 1
            self.slug = slug
        super().save(*args, **kwargs)
        if is_new and self.owner_id:
            WorkspaceMembership.objects.get_or_create(
                workspace=self,
                user=self.owner,
                defaults={"role": WorkspaceMembership.RoleChoices.OWNER},
            )

    def __str__(self):
        return self.name


class Project(BaseModel):
    workspace = models.ForeignKey(
        Workspace,
        on_delete=models.CASCADE,
        related_name="projects",
    )
    name = models.CharField(max_length=100)
    description = models.TextField(blank=True, default="")
    last_task_number = models.PositiveIntegerField(default=0)
    health_last_attempt_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Project"
        verbose_name_plural = "Projects"

    def __str__(self):
        return f"{self.workspace.name} / {self.name}"


class Task(BaseModel):
    class StatusChoices(models.TextChoices):
        TODO = "TODO", "To Do"
        IN_PROGRESS = "IN_PROGRESS", "In Progress"
        REVIEW = "REVIEW", "In Review"
        DONE = "DONE", "Done"

    class PriorityChoices(models.TextChoices):
        LOW = "LOW", "Low"
        MEDIUM = "MEDIUM", "Medium"
        HIGH = "HIGH", "High"
        URGENT = "URGENT", "Urgent"

    project = models.ForeignKey(
        Project,
        on_delete=models.CASCADE,
        related_name="tasks",
    )
    number = models.PositiveIntegerField(editable=False)
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True, default="")
    status = models.CharField(
        max_length=20,
        choices=StatusChoices.choices,
        default=StatusChoices.TODO,
        db_index=True,
    )
    priority = models.CharField(
        max_length=20,
        choices=PriorityChoices.choices,
        default=PriorityChoices.MEDIUM,
        db_index=True,
    )
    assignee = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="assigned_tasks",
    )
    due_date = models.DateField(null=True, blank=True)
    completed_at = models.DateTimeField(
        null=True,
        blank=True,
        editable=False,
        help_text=(
            "For tasks already DONE when this field was added, this is "
            "approximated from updated_at."
        ),
    )

    class Meta:
        ordering = ["created_at"]
        verbose_name = "Task"
        verbose_name_plural = "Tasks"
        constraints = [
            models.UniqueConstraint(
                fields=["project", "number"],
                name="task_project_number_uniq",
            ),
            models.CheckConstraint(
                condition=models.Q(number__gte=1),
                name="task_number_positive",
            ),
        ]

    def save(self, *args, **kwargs):
        using = kwargs.get("using") or router.db_for_write(type(self), instance=self)

        if self._state.adding:
            with transaction.atomic(using=using):
                project = (
                    Project.objects.using(using)
                    .select_for_update()
                    .get(pk=self.project_id)
                )
                project.last_task_number += 1
                project.save(
                    using=using,
                    update_fields=["last_task_number"],
                )
                self.number = project.last_task_number
                self.completed_at = (
                    timezone.now() if self.status == self.StatusChoices.DONE else None
                )
                super().save(*args, **kwargs)
            return

        with transaction.atomic(using=using):
            current = (
                type(self)
                .objects.using(using)
                .select_for_update()
                .only("status", "number", "completed_at")
                .get(pk=self.pk)
            )
            self.number = current.number

            update_fields = kwargs.get("update_fields")
            status_is_saved = update_fields is None or "status" in update_fields
            status_changed = status_is_saved and self.status != current.status
            if status_changed:
                self.completed_at = (
                    timezone.now() if self.status == self.StatusChoices.DONE else None
                )
                if update_fields is not None:
                    kwargs["update_fields"] = set(update_fields) | {"completed_at"}
            else:
                self.completed_at = current.completed_at

            super().save(*args, **kwargs)

    def __str__(self):
        return f"[{self.status}] {self.title}"


class WorkspaceMembership(BaseModel):
    class RoleChoices(models.TextChoices):
        OWNER = "OWNER", "Owner"
        ADMIN = "ADMIN", "Admin"
        MEMBER = "MEMBER", "Member"
        VIEWER = "VIEWER", "Viewer"

    workspace = models.ForeignKey(
        Workspace,
        on_delete=models.CASCADE,
        related_name="memberships",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="workspace_memberships",
    )
    role = models.CharField(
        max_length=20,
        choices=RoleChoices.choices,
        default=RoleChoices.MEMBER,
        db_index=True,
    )

    class Meta:
        ordering = ["created_at"]
        verbose_name = "Workspace Membership"
        verbose_name_plural = "Workspace Memberships"
        constraints = [
            models.UniqueConstraint(
                fields=["workspace", "user"],
                name="unique_workspace_membership",
            )
        ]

    def __str__(self):
        return f"{self.user} - {self.workspace.name} ({self.role})"


class WorkspaceInvitation(BaseModel):
    class StatusChoices(models.TextChoices):
        PENDING = "PENDING", "Pending"
        ACCEPTED = "ACCEPTED", "Accepted"
        REJECTED = "REJECTED", "Rejected"
        EXPIRED = "EXPIRED", "Expired"

    workspace = models.ForeignKey(
        Workspace,
        on_delete=models.CASCADE,
        related_name="invitations",
    )
    email = models.EmailField()
    role = models.CharField(
        max_length=20,
        choices=WorkspaceMembership.RoleChoices.choices,
        default=WorkspaceMembership.RoleChoices.MEMBER,
    )
    invited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="sent_invitations",
    )
    status = models.CharField(
        max_length=20,
        choices=StatusChoices.choices,
        default=StatusChoices.PENDING,
        db_index=True,
    )
    expires_at = models.DateTimeField()

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Workspace Invitation"
        verbose_name_plural = "Workspace Invitations"

    @property
    def is_expired(self):
        return timezone.now() > self.expires_at

    def __str__(self):
        return f"{self.email} -> {self.workspace.name} ({self.status})"


class Document(BaseModel):
    project = models.ForeignKey(
        Project,
        on_delete=models.CASCADE,
        related_name="documents",
    )
    title = models.CharField(max_length=200)
    content = models.TextField(blank=True, default="")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="created_documents",
    )

    class Meta:
        ordering = ["-updated_at"]
        verbose_name = "Document"
        verbose_name_plural = "Documents"

    def __str__(self):
        return f"{self.project.name} / {self.title}"


class APICollection(BaseModel):
    project = models.ForeignKey(
        Project,
        on_delete=models.CASCADE,
        related_name="api_collections",
    )
    name = models.CharField(max_length=120)

    class Meta:
        ordering = ["created_at"]
        indexes = [models.Index(fields=["project", "created_at"])]
        constraints = [
            models.UniqueConstraint(
                fields=["project", "name"],
                name="unique_api_collection_name_per_project",
            )
        ]

    def __str__(self):
        return f"{self.project.name} / {self.name}"


class APIRequest(BaseModel):
    class MethodChoices(models.TextChoices):
        GET = "GET", "GET"
        POST = "POST", "POST"
        PUT = "PUT", "PUT"
        PATCH = "PATCH", "PATCH"
        DELETE = "DELETE", "DELETE"
        HEAD = "HEAD", "HEAD"
        OPTIONS = "OPTIONS", "OPTIONS"

    class AuthChoices(models.TextChoices):
        NONE = "NONE", "None"
        BEARER = "BEARER", "Bearer"
        BASIC = "BASIC", "Basic"

    collection = models.ForeignKey(
        APICollection,
        on_delete=models.CASCADE,
        related_name="requests",
    )
    name = models.CharField(max_length=120)
    method = models.CharField(max_length=10, choices=MethodChoices.choices, default=MethodChoices.GET)
    url = models.URLField(max_length=2048)
    headers = models.JSONField(default=dict, blank=True)
    body = models.JSONField(null=True, blank=True)
    auth_type = models.CharField(max_length=10, choices=AuthChoices.choices, default=AuthChoices.NONE)
    response_snapshot = models.JSONField(null=True, blank=True, editable=False)
    response_status_code = models.PositiveSmallIntegerField(null=True, blank=True, editable=False)
    response_duration_ms = models.PositiveIntegerField(null=True, blank=True, editable=False)
    executed_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        ordering = ["created_at"]
        indexes = [models.Index(fields=["collection", "created_at"])]

    def __str__(self):
        return f"{self.method} {self.name}"


class ProjectFile(BaseModel):
    project = models.ForeignKey(
        Project,
        on_delete=models.CASCADE,
        related_name="files",
    )
    uploader = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="uploaded_project_files",
    )
    public_id = models.CharField(max_length=255, unique=True)
    file_name = models.CharField(max_length=255)
    file_type = models.CharField(max_length=100)
    file_size = models.PositiveBigIntegerField()

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["project", "-created_at"])]

    def __str__(self):
        return f"{self.project.name} / {self.file_name}"


class Deployment(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='deployments')
    environment = models.CharField(max_length=11, choices=[(v, v) for v in ('DEVELOPMENT', 'STAGING', 'PRODUCTION')])
    status = models.CharField(max_length=11, choices=[(v, v) for v in ('SUCCESS', 'FAILED', 'ROLLED_BACK')])
    version = models.CharField(max_length=64)
    commit_sha = models.CharField(max_length=40, null=True, blank=True)
    deployed_at = models.DateTimeField(default=timezone.now)
    notes = models.CharField(max_length=500, blank=True, default='')
    recorded_by = models.UUIDField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=['project', '-deployed_at', '-id'], name='deploy_project_time_idx'),
            models.Index(fields=['project', 'deployed_at'], condition=models.Q(environment='PRODUCTION', status='SUCCESS'), name='deploy_success_prod_idx'),
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValueError('Deployment records are immutable.')
        return super().save(*args, **kwargs)
