from __future__ import annotations

from audit.services import record_audit

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
import logging
import time
from typing import Any
import uuid

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from workspaces.models import Project

from .client import (
    DEFAULT_REQUEST_TIMEOUT_SECONDS,
    OPEN_PR_REVIEWS_CAP,
    GitHubClient,
    GitHubClientError,
    GitHubRateLimitError,
    parse_github_datetime,
)
from .crypto import TokenEncryptionError, decrypt_token
from .models import (
    GitHubCommit,
    GitHubConnection,
    GitHubPullRequest,
    GitHubWorkflowRun,
)
from .task_references import recompute_task_github_links

SYNC_LOOKBACK_DAYS = 90
SYNC_TIME_BUDGET_SECONDS = 60.0
SYNC_LOCK_LEASE_SECONDS = 120
COMMIT_BODY_MAX_LENGTH = 4000
logger = logging.getLogger(__name__)


class GitHubNotConnectedError(Exception):
    """Raised when a project has no active GitHub connection."""


class SyncLeaseLost(Exception):
    """Fetched data belongs to an expired or replaced lease."""


class SyncAlreadyRunningError(Exception):
    """Raised when another sync holds an active lease for the project."""


@dataclass
class ResourceSyncCounts:
    added: int = 0
    updated: int = 0


@dataclass
class SyncResult:
    status: str
    error: str = ""
    last_synced_at: datetime | None = None
    commits: ResourceSyncCounts = field(default_factory=ResourceSyncCounts)
    pull_requests: ResourceSyncCounts = field(default_factory=ResourceSyncCounts)
    workflow_runs: ResourceSyncCounts = field(default_factory=ResourceSyncCounts)
    resource_errors: dict[str, str] = field(default_factory=dict)

    retry_after: int | None = None

    def resource_failure(self, name, exc):
        self.resource_errors[name] = str(exc)
        if isinstance(exc, GitHubRateLimitError):
            self.retry_after = max(self.retry_after or 0, exc.retry_after)

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "error": self.error,
            "last_synced_at": self.last_synced_at.isoformat() if self.last_synced_at else None,
            "commits": {"added": self.commits.added, "updated": self.commits.updated},
            "pull_requests": {
                "added": self.pull_requests.added,
                "updated": self.pull_requests.updated,
            },
            "workflow_runs": {
                "added": self.workflow_runs.added,
                "updated": self.workflow_runs.updated,
            },
            "resource_errors": self.resource_errors,
        }


def _split_commit_message(message: str) -> tuple[str, str]:
    lines = (message or "").splitlines()
    if not lines:
        return "(no message)", ""
    headline = lines[0].strip()[:255] or "(no message)"
    body = "\n".join(lines[1:]).strip()[:COMMIT_BODY_MAX_LENGTH]
    return headline, body


def _persist_commits(project, raw_commits: list[dict[str, Any]]) -> ResourceSyncCounts:
    parsed_by_sha: dict[str, dict[str, Any]] = {}
    for item in raw_commits:
        sha = (item.get("sha") or "").strip()[:40]
        if not sha:
            continue
        commit_obj = item.get("commit") or {}
        author_meta = commit_obj.get("author") or {}
        committer_meta = commit_obj.get("committer") or {}
        gh_author = item.get("author") or {}

        author_login = gh_author.get("login")
        if author_login is not None:
            author_login = str(author_login)[:100] or None

        author_name = author_meta.get("name")
        if author_name is not None:
            author_name = str(author_name)[:255] or None

        headline, body = _split_commit_message(commit_obj.get("message") or "")
        committed_at = (
            parse_github_datetime(author_meta.get("date"))
            or parse_github_datetime(committer_meta.get("date"))
        )
        if committed_at is None:
            continue
        parsed_by_sha[sha] = {
            "author_login": author_login,
            "author_name": author_name,
            "message_headline": headline,
            "message_body": body,
            "committed_at": committed_at,
        }

    if not parsed_by_sha:
        return ResourceSyncCounts()

    with transaction.atomic():
        existing_map = {
            c.sha: c
            for c in GitHubCommit.objects.filter(
                project=project,
                sha__in=list(parsed_by_sha.keys()),
            )
        }
        to_create: list[GitHubCommit] = []
        to_update: list[GitHubCommit] = []
        now = timezone.now()

        for sha, fields in parsed_by_sha.items():
            existing = existing_map.get(sha)
            if existing is None:
                to_create.append(GitHubCommit(project=project, sha=sha, **fields))
            else:
                changed = False
                for key, value in fields.items():
                    if getattr(existing, key) != value:
                        setattr(existing, key, value)
                        changed = True
                if changed:
                    existing.updated_at = now
                    to_update.append(existing)

        if to_create:
            GitHubCommit.objects.bulk_create(to_create)
        if to_update:
            GitHubCommit.objects.bulk_update(
                to_update,
                [
                    "author_login",
                    "author_name",
                    "message_headline",
                    "message_body",
                    "committed_at",
                    "updated_at",
                ],
            )
    return ResourceSyncCounts(added=len(to_create), updated=len(to_update))


def _compute_first_review_at(
    reviews: list[dict[str, Any]],
    pr_author_login: str | None,
) -> datetime | None:
    author_norm = (pr_author_login or "").strip().lower()
    qualifying_dates: list[datetime] = []
    for review in reviews:
        if (review.get("state") or "").upper() == "PENDING":
            continue
        reviewer_login = ((review.get("user") or {}).get("login") or "").strip().lower()
        if author_norm and reviewer_login == author_norm:
            continue
        submitted_at = parse_github_datetime(review.get("submitted_at"))
        if submitted_at is not None:
            qualifying_dates.append(submitted_at)
    return min(qualifying_dates) if qualifying_dates else None


def _persist_pull_requests(
    project,
    raw_prs: list[dict[str, Any]],
    review_dates_by_number: dict[int, datetime | None],
) -> ResourceSyncCounts:
    parsed_by_number: dict[int, dict[str, Any]] = {}
    for item in raw_prs:
        number = item.get("number")
        if not isinstance(number, int) or number < 1:
            continue
        state = str(item.get("state") or "open")[:20]
        created_at = parse_github_datetime(item.get("created_at"))
        if created_at is None:
            continue
        merged_at = parse_github_datetime(item.get("merged_at"))
        closed_at = parse_github_datetime(item.get("closed_at"))
        head_branch = str(((item.get("head") or {}).get("ref") or ""))[:255]
        title = str(item.get("title") or "")[:255] or f"PR #{number}"

        fields: dict[str, Any] = {
            "title": title,
            "head_branch": head_branch,
            "head_sha": str(((item.get("head") or {}).get("sha") or ""))[:40] or None,
            "state": state,
            "created_at": created_at,
            "merged_at": merged_at,
            "closed_at": closed_at,
            "provider_updated_at": parse_github_datetime(item.get("updated_at")),
        }
        if state != "open":
            # Closed PRs are not review-fetched; an existing confirmed first review is retained below.
            fields["first_review_at"] = None
        elif number in review_dates_by_number:
            fields["first_review_at"] = review_dates_by_number[number]
            fields["review_checked_at"] = timezone.now()
        else:
            fields["review_checked_at"] = None

        parsed_by_number[number] = fields

    if not parsed_by_number:
        return ResourceSyncCounts()

    with transaction.atomic():
        existing_map = {
            pr.number: pr
            for pr in GitHubPullRequest.objects.filter(
                project=project,
                number__in=list(parsed_by_number.keys()),
            )
        }
        to_create: list[GitHubPullRequest] = []
        to_update: list[GitHubPullRequest] = []
        now = timezone.now()

        for number, fields in parsed_by_number.items():
            existing = existing_map.get(number)
            if existing is None:
                create_fields = dict(fields)
                create_fields.setdefault("first_review_at", None)
                to_create.append(
                    GitHubPullRequest(project=project, number=number, **create_fields)
                )
            else:
                if fields["state"] != "open" and existing.first_review_at is not None:
                    fields["first_review_at"] = existing.first_review_at
                    fields["review_checked_at"] = existing.review_checked_at
                if ("review_checked_at" in fields and existing.review_checked_at is not None
                        and existing.first_review_at == fields.get("first_review_at")
                        and (fields.get("first_review_at") is not None
                             or existing.review_checked_at >= fields["created_at"] + timedelta(hours=72))):
                    fields["review_checked_at"] = existing.review_checked_at
                changed = False
                for key, value in fields.items():
                    if getattr(existing, key) != value:
                        setattr(existing, key, value)
                        changed = True
                if changed:
                    existing.updated_at = now
                    to_update.append(existing)

        if to_create:
            GitHubPullRequest.objects.bulk_create(to_create)
        if to_update:
            GitHubPullRequest.objects.bulk_update(
                to_update,
                [
                    "title",
                    "head_branch",
                    "head_sha",
                    "state",
                    "created_at",
                    "merged_at",
                    "closed_at",
                    "first_review_at",
                    "review_checked_at",
                    "provider_updated_at",
                    "updated_at",
                ],
            )
    return ResourceSyncCounts(added=len(to_create), updated=len(to_update))


def _persist_workflow_runs(
    project, raw_runs: list[dict[str, Any]]
) -> ResourceSyncCounts:
    parsed_by_run_id: dict[int, dict[str, Any]] = {}
    for item in raw_runs:
        run_id = item.get("id")
        if not isinstance(run_id, int):
            continue
        status_val = str(item.get("status") or "")[:50]
        conclusion = item.get("conclusion")
        if conclusion is not None:
            conclusion = str(conclusion)[:50] or None
        workflow_name = str(item.get("name") or "")[:255]
        started_at = parse_github_datetime(
            item.get("run_started_at") or item.get("created_at")
        )
        ended_at = (
            parse_github_datetime(item.get("updated_at"))
            if status_val == "completed"
            else None
        )
        parsed_by_run_id[run_id] = {
            "workflow_name": workflow_name,
            "status": status_val,
            "conclusion": conclusion,
            "started_at": started_at,
            "ended_at": ended_at,
            "head_sha": str(item.get("head_sha") or "")[:40] or None,
            "head_branch": str(item.get("head_branch") or "")[:255] or None,
        }

    if not parsed_by_run_id:
        return ResourceSyncCounts()

    with transaction.atomic():
        existing_map = {
            run.run_id: run
            for run in GitHubWorkflowRun.objects.filter(
                project=project,
                run_id__in=list(parsed_by_run_id.keys()),
            )
        }
        to_create: list[GitHubWorkflowRun] = []
        to_update: list[GitHubWorkflowRun] = []
        now = timezone.now()

        for run_id, fields in parsed_by_run_id.items():
            existing = existing_map.get(run_id)
            if existing is None:
                to_create.append(
                    GitHubWorkflowRun(project=project, run_id=run_id, **fields)
                )
            else:
                changed = False
                for key, value in fields.items():
                    if getattr(existing, key) != value:
                        setattr(existing, key, value)
                        changed = True
                if changed:
                    existing.updated_at = now
                    to_update.append(existing)

        if to_create:
            GitHubWorkflowRun.objects.bulk_create(to_create)
        if to_update:
            GitHubWorkflowRun.objects.bulk_update(
                to_update,
                [
                    "workflow_name",
                    "status",
                    "conclusion",
                    "started_at",
                    "ended_at",
                    "head_sha",
                    "head_branch",
                    "updated_at",
                ],
            )
    return ResourceSyncCounts(added=len(to_create), updated=len(to_update))


def sync_project_github(
    project,
    *,
    actor=None,
    time_budget_seconds: float = SYNC_TIME_BUDGET_SECONDS,
    request_timeout_seconds: float = DEFAULT_REQUEST_TIMEOUT_SECONDS,
    transport=None,
) -> SyncResult:
    """
    Synchronize commits, pull requests (+ open PR reviews), and workflow runs
    for a connected project.

    Trade-off note:
    Fetching PR reviews requires 1 API request per open PR. To keep sync latency
    and rate-limit consumption bounded, review lookups are restricted to open
    PRs ordered oldest-created first and capped at OPEN_PR_REVIEWS_CAP (30).
    Non-open PRs are not review-fetched. Previously confirmed reviews are retained;
    otherwise first_review_at remains null ("unknown").
    """
    connection = GitHubConnection.objects.filter(project=project).first()
    if connection is None or not connection.encrypted_token:
        raise GitHubNotConnectedError("GitHub repository is not connected for this project.")

    lock_token = uuid.uuid4()

    with transaction.atomic():
        Project.objects.select_for_update().get(pk=project.pk)
        connection = GitHubConnection.objects.filter(pk=connection.pk).first()
        if connection is None or not connection.encrypted_token:
            raise GitHubNotConnectedError("GitHub repository is not connected for this project.")
        now = timezone.now()
        lease_until = now + timedelta(seconds=SYNC_LOCK_LEASE_SECONDS)
        acquired = (
            GitHubConnection.objects.filter(pk=connection.pk)
            .filter(Q(sync_lock_until__isnull=True) | Q(sync_lock_until__lte=now))
            .update(sync_lock_until=lease_until, sync_lock_token=lock_token,
                    last_sync_status=GitHubConnection.SyncStatus.RUNNING)
        )
        if acquired and actor is not None:
            record_audit(actor=actor, action="GITHUB_SYNC_STARTED", object_id=connection.pk, workspace_id=project.workspace_id, project_id=project.pk)
    if acquired == 0:
        raise SyncAlreadyRunningError(
            "A GitHub sync is already in progress for this project."
        )

    result = SyncResult(status=GitHubConnection.SyncStatus.FAILED)
    succeeded_resources = 0
    failed_resources = 0

    # Reconfiguration saves updated_at; lease and status updates do not.
    generation = GitHubConnection.objects.filter(
        pk=connection.pk, project=project, owner=connection.owner, repo=connection.repo,
        updated_at=connection.updated_at, sync_lock_token=lock_token,
    )

    def lock_generation():
        Project.objects.select_for_update().filter(pk=project.pk).exists()
        if not generation.select_for_update().filter(sync_lock_until__gt=timezone.now()).exists():
            raise SyncLeaseLost

    def finalize(**fields):
        if not generation.filter(sync_lock_until__gt=timezone.now()).update(
            sync_lock_token=None, sync_lock_until=None, **fields
        ):
            raise SyncLeaseLost

    raw_commits = raw_prs = raw_runs = None
    try:
        token = decrypt_token(connection.encrypted_token)
        client = GitHubClient(
            token,
            timeout_seconds=request_timeout_seconds,
            transport=transport,
        )
        since = now - timedelta(days=SYNC_LOOKBACK_DAYS)
        deadline = time.monotonic() + time_budget_seconds

        # 1. Commits
        try:
            raw_commits = client.fetch_commits(
                connection.owner,
                connection.repo,
                since,
                deadline_monotonic=deadline,
            )
            succeeded_resources += 1
        except GitHubClientError as exc:
            failed_resources += 1
            result.resource_failure("commits", exc)

        # 2. Pull requests (+ bounded open PR reviews)
        try:
            raw_prs = client.fetch_pull_requests(
                connection.owner,
                connection.repo,
                since,
                deadline_monotonic=deadline,
            )
            open_prs = [
                pr
                for pr in raw_prs
                if pr.get("state") == "open" and isinstance(pr.get("number"), int)
            ]
            open_prs.sort(
                key=lambda pr: parse_github_datetime(pr.get("created_at"))
                or datetime.max.replace(tzinfo=UTC)
            )
            review_dates_by_number: dict[int, datetime | None] = {}
            for pr in open_prs[:OPEN_PR_REVIEWS_CAP]:
                pr_number = pr["number"]
                try:
                    reviews = client.fetch_pr_reviews(
                        connection.owner,
                        connection.repo,
                        pr_number,
                        deadline_monotonic=deadline,
                    )
                    pr_author = (pr.get("user") or {}).get("login")
                    review_dates_by_number[pr_number] = _compute_first_review_at(
                        reviews, pr_author
                    )
                except GitHubClientError as exc:
                    result.resource_failure("pull_request_reviews", exc)
                    break

            succeeded_resources += 1
        except GitHubClientError as exc:
            failed_resources += 1
            result.resource_failure("pull_requests", exc)

        # 3. Workflow runs
        try:
            raw_runs = client.fetch_workflow_runs(
                connection.owner,
                connection.repo,
                since,
                deadline_monotonic=deadline,
            )
            succeeded_resources += 1
        except GitHubClientError as exc:
            failed_resources += 1
            result.resource_failure("workflow_runs", exc)

        has_partial_review_error = "pull_request_reviews" in result.resource_errors
        if failed_resources == 0 and not has_partial_review_error:
            result.status = GitHubConnection.SyncStatus.SUCCESS
            result.error = ""
            synced_at = timezone.now()
            result.last_synced_at = synced_at
        elif succeeded_resources > 0:
            result.status = GitHubConnection.SyncStatus.PARTIAL
            result.error = "; ".join(
                f"{k}: {v}" for k, v in result.resource_errors.items()
            )
            synced_at = timezone.now()
            result.last_synced_at = synced_at
        else:
            result.status = GitHubConnection.SyncStatus.FAILED
            result.error = "; ".join(
                f"{k}: {v}" for k, v in result.resource_errors.items()
            )
            synced_at = connection.last_synced_at
            result.last_synced_at = synced_at

        update_fields = {"last_sync_status": result.status,
                         "last_sync_error": result.error, "last_synced_at": synced_at}
        if result.status == GitHubConnection.SyncStatus.SUCCESS:
            update_fields["last_successful_synced_at"] = synced_at
        # No network I/O inside the transaction. The project and connection
        # locks fence every persistence step, including task links and status.
        with transaction.atomic():
            lock_generation()
            if raw_commits is not None:
                result.commits = _persist_commits(project, raw_commits)
            if raw_prs is not None and "pull_requests" not in result.resource_errors:
                result.pull_requests = _persist_pull_requests(project, raw_prs, review_dates_by_number)
            if raw_runs is not None:
                result.workflow_runs = _persist_workflow_runs(project, raw_runs)
            recompute_task_github_links(project)
            finalize(**update_fields)
    except SyncLeaseLost:
        return SyncResult(status=GitHubConnection.SyncStatus.FAILED, error="GitHub sync lease lost.")
    except Exception as exc:
        message = str(exc) if isinstance(exc, TokenEncryptionError) else "GitHub sync could not be completed."
        result = SyncResult(status=GitHubConnection.SyncStatus.FAILED, error=message)
        try:
            with transaction.atomic():
                lock_generation()
                finalize(last_sync_status=result.status, last_sync_error=message)
        except SyncLeaseLost:
            return SyncResult(status=GitHubConnection.SyncStatus.FAILED, error="GitHub sync lease lost.")
    if result.status == GitHubConnection.SyncStatus.SUCCESS:
        try:
            from .health_service import recompute
            recompute(project.pk, bypass_cooldown=True)
        except Exception:
            logger.error("Health recompute failed after successful sync for project %s.", project.pk)
    return result
