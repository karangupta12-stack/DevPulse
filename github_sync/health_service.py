"""Project-locked, database-only engineering health recomputation."""
from audit.services import record_audit
from datetime import timedelta, timezone as dt_timezone

from django.conf import settings
from django.db import transaction
from django.db.models import Count, Q
from django.db.models.functions import TruncDate
from django.utils import timezone

from workspaces.models import Deployment, Project, Task
from .health import GITHUB_TYPES, all_signals_from_counts, deployment_frequency, detect, weighted_score
from .models import EngineeringAlert, GitHubCommit, GitHubConnection, GitHubPullRequest, GitHubWorkflowRun, HealthSnapshot


class HealthBusy(Exception):
    pass


class HealthThrottled(Exception):
    def __init__(self, retry_after):
        self.retry_after = retry_after


def latest_snapshot(project_id):
    return HealthSnapshot.objects.filter(project_id=project_id).order_by("-computed_at", "-id").first()


def github_freshness(connection, now):
    if connection is None:
        return False, None
    synced = connection.last_successful_synced_at
    return bool(synced and synced <= now and now - synced <= timedelta(seconds=getattr(settings, "HEALTH_GITHUB_STALE_SECONDS", 86400))), synced


def freshness(snapshot, connection, now):
    gh_fresh, synced = github_freshness(connection, now)
    snapshot_fresh = bool(snapshot and snapshot.computed_at <= now and now - snapshot.computed_at <= timedelta(seconds=getattr(settings, "HEALTH_SNAPSHOT_STALE_SECONDS", 3600)))
    return {"snapshot_fresh": snapshot_fresh, "github_data_fresh": gh_fresh,
            "snapshot_age_seconds": max(0, int((now - snapshot.computed_at).total_seconds())) if snapshot else None,
            "github_age_seconds": max(0, int((now - synced).total_seconds())) if synced else None}


def recompute(project_id, *, actor=None, now=None, bypass_cooldown=False, only_if_stale=False):
    now = now or timezone.now()
    # The gate commits before calculation, so a failed calculation still throttles retries.
    with transaction.atomic():
        project = Project.objects.select_for_update().get(pk=project_id)
        snapshot = latest_snapshot(project_id)
        connection = GitHubConnection.objects.filter(project_id=project_id).only(
            "id", "last_sync_status", "last_synced_at", "last_successful_synced_at", "sync_lock_until").first()
        if connection and connection.sync_lock_until and connection.sync_lock_until > now:
            raise HealthBusy()
        if only_if_stale and freshness(snapshot, connection, now)["snapshot_fresh"]:
            return snapshot, "fresh"
        interval = getattr(settings, "HEALTH_MIN_RECOMPUTE_SECONDS", 60)
        if not bypass_cooldown and project.health_last_attempt_at and now - project.health_last_attempt_at < timedelta(seconds=interval):
            remaining = interval - (now - project.health_last_attempt_at).total_seconds()
            raise HealthThrottled(max(1, int(remaining + 0.999)))
        project.health_last_attempt_at = now
        project.save(update_fields=["health_last_attempt_at"])

    with transaction.atomic():
        Project.objects.select_for_update().get(pk=project_id)
        connection = GitHubConnection.objects.filter(project_id=project_id).only(
            "id", "last_sync_status", "last_synced_at", "last_successful_synced_at", "sync_lock_until").first()
        if connection and connection.sync_lock_until and connection.sync_lock_until > now:
            raise HealthBusy()
        github_ok, synced_at = github_freshness(connection, now)
        task_qs = Task.objects.filter(project_id=project_id)
        counts = task_qs.aggregate(
            total=Count("id"),
            current=Count("id", filter=Q(completed_at__gte=now - timedelta(days=7), completed_at__lte=now)),
            historical=Count("id", filter=Q(completed_at__gte=now - timedelta(days=35), completed_at__lt=now - timedelta(days=7))))
        tasks = list(task_qs.filter(due_date__isnull=False, due_date__lte=now.date() + timedelta(days=3))
                     .exclude(status="DONE").values("id", "number", "status", "due_date"))
        prs = list(GitHubPullRequest.objects.filter(project_id=project_id).values(
            "number", "state", "created_at", "provider_updated_at", "first_review_at", "review_checked_at")) if github_ok else []
        runs = list(GitHubWorkflowRun.objects.filter(project_id=project_id).values(
            "status", "conclusion", "started_at", "ended_at")) if github_ok else []
        commits = list(GitHubCommit.objects.filter(project_id=project_id).values_list("committed_at", flat=True)) if github_ok else []
        result = all_signals_from_counts(counts["total"], counts["current"], counts["historical"], prs, runs, now, github_ok)
        as_of = now.astimezone(dt_timezone.utc)
        window_end = as_of.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
        window_start = window_end - timedelta(days=30)
        deployments = Deployment.objects.filter(project_id=project_id).aggregate(
            total=Count("id"),
            successful_days=Count(TruncDate("deployed_at", tzinfo=dt_timezone.utc), distinct=True,
                filter=Q(environment="PRODUCTION", status="SUCCESS",
                         deployed_at__gte=window_start, deployed_at__lt=window_end,
                         deployed_at__lte=as_of)))
        result["signals"]["deploy_frequency"] = deployment_frequency(
            deployments["total"], deployments["successful_days"], window_start, window_end, as_of)
        result = weighted_score(result["signals"])
        activity = commits + [stamp for p in prs for stamp in (p["created_at"], p["provider_updated_at"])] + [stamp for r in runs for stamp in (r["started_at"], r["ended_at"])]
        observed, availability = detect(tasks, prs, runs, activity, now, github_ok)
        bucket = now.astimezone(dt_timezone.utc).replace(minute=0, second=0, microsecond=0)
        reasons = {"label": result["label"], "available_weight": result["available_weight"],
                   "insufficient_data": result["insufficient_data"], "detector_availability": availability,
                   "limitations": ["Task completion reflects current task state.",
                                   "GitHub snapshots are capped and default-branch commits only are synced.",
                                   "Changes in available signal weights limit historical score comparability.",
                                   "Self-reported deployments, privileged backdating and deletion can influence health scores."]}
        snapshot, _ = HealthSnapshot.objects.update_or_create(
            project_id=project_id, hour_bucket=bucket,
            defaults={"score": result["score"], "breakdown": result["signals"],
                      "reasons": reasons, "computed_at": now, "data_synced_at": synced_at})
        open_alerts = {a.fingerprint: a for a in EngineeringAlert.objects.filter(project_id=project_id, status="OPEN")}
        updates, creates, resolves = [], [], []
        for fingerprint, (kind, severity, message, metadata) in observed.items():
            existing = open_alerts.pop(fingerprint, None)
            if existing:
                existing.last_seen = now
                existing.severity = severity
                existing.message = message[:255]
                existing.metadata = metadata
                updates.append(existing)
            else:
                creates.append(EngineeringAlert(project_id=project_id, type=kind, severity=severity,
                    fingerprint=fingerprint[:96], message=message[:255], metadata=metadata,
                    first_seen=now, last_seen=now))
        unknown_prs = {f"PR_REVIEW_DELAY:{p['number']}" for p in prs
                       if p["state"] == "open" and p["first_review_at"] is None and
                       (p["review_checked_at"] is None or p["review_checked_at"] < p["created_at"] + timedelta(hours=72))}
        for alert in open_alerts.values():
            if alert.type in GITHUB_TYPES and not github_ok:
                continue
            if alert.type == "INACTIVITY" and availability["inactivity"] != "AVAILABLE":
                continue
            if alert.type == "CI_FAILURE_RATE" and availability["ci_failure_rate"] != "AVAILABLE":
                continue
            if alert.fingerprint in unknown_prs:
                continue
            alert.status = "RESOLVED"
            resolves.append(alert)
        if creates:
            EngineeringAlert.objects.bulk_create(creates)
        if updates:
            EngineeringAlert.objects.bulk_update(updates, ["last_seen", "severity", "message", "metadata"])
        if resolves:
            EngineeringAlert.objects.bulk_update(resolves, ["status"])
        HealthSnapshot.objects.filter(project_id=project_id, computed_at__lt=now - timedelta(days=90)).delete()
        if actor is not None:
            record_audit(actor=actor, action="HEALTH_RECOMPUTED", object_id=snapshot.pk, workspace_id=project.workspace_id, project_id=project.pk)
        return snapshot, "computed"


def clear_repository_health(project_id):
    HealthSnapshot.objects.filter(project_id=project_id).delete()
    EngineeringAlert.objects.filter(project_id=project_id, type__in=GITHUB_TYPES).delete()
    Project.objects.filter(pk=project_id).update(health_last_attempt_at=None)
