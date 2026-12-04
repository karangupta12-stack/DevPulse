from django.db import models

from core.models import BaseModel


class GitHubConnection(BaseModel):
    class SyncStatus(models.TextChoices):
        NEVER = "NEVER", "Never"
        RUNNING = "RUNNING", "Running"
        SUCCESS = "SUCCESS", "Success"
        PARTIAL = "PARTIAL", "Partial"
        FAILED = "FAILED", "Failed"

    project = models.OneToOneField(
        "workspaces.Project",
        on_delete=models.CASCADE,
        related_name="github_connection",
    )
    owner = models.CharField(max_length=100)
    repo = models.CharField(max_length=100)
    encrypted_token = models.TextField(blank=True, default="")
    token_last4 = models.CharField(max_length=4, blank=True, default="")
    last_synced_at = models.DateTimeField(null=True, blank=True)
    last_successful_synced_at = models.DateTimeField(null=True, blank=True)
    last_sync_status = models.CharField(
        max_length=20,
        choices=SyncStatus.choices,
        default=SyncStatus.NEVER,
    )
    last_sync_error = models.TextField(blank=True, default="")
    sync_lock_until = models.DateTimeField(null=True, blank=True)
    sync_lock_token = models.UUIDField(null=True, blank=True)

    class Meta:
        verbose_name = "GitHub Connection"
        verbose_name_plural = "GitHub Connections"

    def __str__(self):
        return f"{self.project_id} -> {self.owner}/{self.repo}"


class GitHubCommit(BaseModel):
    project = models.ForeignKey(
        "workspaces.Project",
        on_delete=models.CASCADE,
        related_name="github_commits",
    )
    sha = models.CharField(max_length=40)
    author_login = models.CharField(max_length=100, null=True, blank=True)
    author_name = models.CharField(max_length=255, null=True, blank=True)
    message_headline = models.CharField(max_length=255)
    message_body = models.TextField(blank=True, default="")
    committed_at = models.DateTimeField(db_index=True)

    class Meta:
        ordering = ["-committed_at", "-created_at"]
        verbose_name = "GitHub Commit"
        verbose_name_plural = "GitHub Commits"
        constraints = [
            models.UniqueConstraint(
                fields=["project", "sha"],
                name="github_commit_project_sha_uniq",
            ),
        ]
        indexes = [
            models.Index(
                fields=["project", "-committed_at"],
                name="gh_commit_proj_comm_idx",
            ),
        ]

    def __str__(self):
        return f"{self.sha[:7]}: {self.message_headline}"


class GitHubPullRequest(BaseModel):
    project = models.ForeignKey(
        "workspaces.Project",
        on_delete=models.CASCADE,
        related_name="github_pull_requests",
    )
    number = models.PositiveIntegerField()
    title = models.CharField(max_length=255)
    head_branch = models.CharField(max_length=255, blank=True, default="")
    state = models.CharField(max_length=20, db_index=True)
    created_at = models.DateTimeField()
    merged_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    first_review_at = models.DateTimeField(null=True, blank=True)
    review_checked_at = models.DateTimeField(null=True, blank=True)
    provider_updated_at = models.DateTimeField(null=True, blank=True)
    head_sha = models.CharField(max_length=40, null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-number"]
        verbose_name = "GitHub Pull Request"
        verbose_name_plural = "GitHub Pull Requests"
        constraints = [
            models.UniqueConstraint(
                fields=["project", "number"],
                name="github_pr_project_number_uniq",
            ),
        ]
        indexes = [
            models.Index(
                fields=["project", "state", "created_at"],
                name="gh_pr_proj_state_created_idx",
            ),
        ]

    def __str__(self):
        return f"#{self.number}: {self.title}"


class GitHubWorkflowRun(BaseModel):
    project = models.ForeignKey(
        "workspaces.Project",
        on_delete=models.CASCADE,
        related_name="github_workflow_runs",
    )
    run_id = models.BigIntegerField()
    workflow_name = models.CharField(max_length=255, blank=True, default="")
    status = models.CharField(max_length=50, db_index=True)
    conclusion = models.CharField(max_length=50, null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    ended_at = models.DateTimeField(null=True, blank=True)
    head_sha = models.CharField(max_length=40, null=True, blank=True)
    head_branch = models.CharField(max_length=255, null=True, blank=True)

    class Meta:
        ordering = ["-started_at", "-run_id"]
        verbose_name = "GitHub Workflow Run"
        verbose_name_plural = "GitHub Workflow Runs"
        constraints = [
            models.UniqueConstraint(
                fields=["project", "run_id"],
                name="github_workflow_run_project_run_id_uniq",
            ),
        ]
        indexes = [
            models.Index(
                fields=["project", "-started_at"],
                name="gh_wf_proj_started_idx",
            ),
        ]

    def __str__(self):
        return f"{self.workflow_name or 'Workflow'} #{self.run_id}"


class TaskGitHubLink(models.Model):
    task = models.ForeignKey(
        "workspaces.Task",
        on_delete=models.CASCADE,
        related_name="github_links",
    )
    commit = models.ForeignKey(
        GitHubCommit,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="task_links",
    )
    pull_request = models.ForeignKey(
        GitHubPullRequest,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="task_links",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(commit__isnull=False, pull_request__isnull=True)
                    | models.Q(commit__isnull=True, pull_request__isnull=False)
                ),
                name="task_gh_link_exactly_one_target",
            ),
            models.UniqueConstraint(
                fields=["task", "commit"],
                name="task_gh_link_task_commit_uniq",
            ),
            models.UniqueConstraint(
                fields=["task", "pull_request"],
                name="task_gh_link_task_pr_uniq",
            ),
        ]


class HealthSnapshot(BaseModel):
    project = models.ForeignKey("workspaces.Project", on_delete=models.CASCADE, related_name="health_snapshots")
    score = models.FloatField(null=True, blank=True)
    breakdown = models.JSONField(default=dict)
    reasons = models.JSONField(default=dict)
    computed_at = models.DateTimeField()
    data_synced_at = models.DateTimeField(null=True, blank=True)
    hour_bucket = models.DateTimeField()
    class Meta:
        constraints = [models.UniqueConstraint(fields=["project", "hour_bucket"], name="health_project_hour_uniq")]
        indexes = [models.Index(fields=["project", "-computed_at"], name="health_project_time_idx")]


class EngineeringAlert(BaseModel):
    class Type(models.TextChoices):
        PR_REVIEW_DELAY = "PR_REVIEW_DELAY"
        CI_FAILURE_RATE = "CI_FAILURE_RATE"
        INACTIVITY = "INACTIVITY"
        TASK_DEADLINE = "TASK_DEADLINE"
    class Severity(models.TextChoices):
        MEDIUM = "MEDIUM"
        HIGH = "HIGH"
    class Status(models.TextChoices):
        OPEN = "OPEN"
        RESOLVED = "RESOLVED"
    project = models.ForeignKey("workspaces.Project", on_delete=models.CASCADE, related_name="engineering_alerts")
    type = models.CharField(max_length=32, choices=Type.choices)
    severity = models.CharField(max_length=8, choices=Severity.choices)
    fingerprint = models.CharField(max_length=96)
    message = models.CharField(max_length=255)
    metadata = models.JSONField(default=dict)
    first_seen = models.DateTimeField()
    last_seen = models.DateTimeField()
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.OPEN)
    class Meta:
        constraints = [models.UniqueConstraint(fields=["project", "fingerprint"], condition=models.Q(status="OPEN"), name="alert_project_open_fingerprint_uniq")]
        indexes = [models.Index(fields=["project", "status", "-first_seen"], name="alert_project_open_idx")]
