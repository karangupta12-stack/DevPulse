"""Weekly aggregates of retained observations, not historical health scores."""
from datetime import timedelta, timezone as dt_timezone
from types import SimpleNamespace

from django.db.models import Count, Q
from django.db.models.functions import TruncWeek

from workspaces.models import Task
from .health import TERMINAL, FAILURES
from .health_service import github_freshness
from .models import GitHubPullRequest, GitHubWorkflowRun
from .evidence import connection_evidence, evidence_changed


def _weeks(query, field, start, now):
    return {row["week"]: row["total"] for row in query.filter(**{
        f"{field}__gte": start, f"{field}__lte": now,
    }).order_by().annotate(week=TruncWeek(field, tzinfo=dt_timezone.utc)).values("week").annotate(total=Count("id"))}


def weekly_trends(project_id, now):
    if now.utcoffset() is None:
        raise ValueError("A timezone-aware time is required")
    now = now.astimezone(dt_timezone.utc)
    current = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    start = current - timedelta(weeks=7)
    before = connection_evidence(project_id)
    conn = SimpleNamespace(**before) if before else None
    fresh, synced = github_freshness(conn, now)
    available = bool(synced and synced <= now)
    tasks = _weeks(Task.objects.filter(project_id=project_id), "completed_at", start, now)
    opened = merged = ci = {}
    excluded = {"prs_opened_missing_timestamp": None, "ci_missing_timestamp": None}
    if available:
        prs = GitHubPullRequest.objects.filter(project_id=project_id)
        excluded = {"prs_opened_missing_timestamp": prs.filter(created_at__isnull=True).count(),
                    "ci_missing_timestamp": GitHubWorkflowRun.objects.filter(project_id=project_id, status="completed", conclusion__in=TERMINAL, ended_at__isnull=True).count()}
        opened = _weeks(prs, "created_at", start, now)
        merged = _weeks(prs, "merged_at", start, now)
        rows = GitHubWorkflowRun.objects.filter(project_id=project_id, status="completed", conclusion__in=TERMINAL, ended_at__gte=start, ended_at__lte=now).order_by().annotate(week=TruncWeek("ended_at", tzinfo=dt_timezone.utc)).values("week").annotate(total=Count("id"), successful=Count("id", filter=Q(conclusion="success")), failed=Count("id", filter=Q(conclusion__in=FAILURES)))
        ci = {row["week"]: row for row in rows}
    after = connection_evidence(project_id)
    changed = evidence_changed(before, after, now)
    if changed:
        available = False
        fresh = False
        excluded = {"prs_opened_missing_timestamp": None, "ci_missing_timestamp": None}
    buckets = []
    for i in range(8):
        begin = start + timedelta(weeks=i)
        row = ci.get(begin, {"total": 0, "successful": 0, "failed": 0})
        total = row["total"]
        buckets.append({"start": begin, "end_exclusive": begin + timedelta(weeks=1), "observed_through": now if i == 7 else begin + timedelta(weeks=1), "partial": i == 7,
            "task_completions": tasks.get(begin, 0), "prs_opened": opened.get(begin, 0) if available else None,
            "prs_merged": merged.get(begin, 0) if available else None,
            "ci": {"eligible": total if available else None, "successful": row["successful"] if available else None,
                   "failed": row["failed"] if available else None,
                   "success_rate": round(row["successful"] * 100 / total, 2) if available and total >= 3 else None,
                   "reason_code": "GITHUB_DATA_UNAVAILABLE" if not available else "INSUFFICIENT_CI_SAMPLE" if total < 3 else "AVAILABLE"},
            "github_reason_code": "AVAILABLE" if available else "EVIDENCE_CHANGED_DURING_READ" if changed else "GITHUB_DATA_UNAVAILABLE"})
    return {"buckets": buckets, "excluded_records": excluded, "data_synced_at": synced, "github_data_fresh": fresh,
            "last_sync_status": conn.last_sync_status if conn else None,
            "limitations": ([{"code": "STALE_GITHUB_EVIDENCE", "reason": "EVIDENCE_CHANGED_DURING_READ"}] if changed else []) + ["GitHub observations are retained snapshots limited by the 90-day sync window and resource caps; partial syncs can refresh individual resources.",
                "Zero means no matching retained observations, not proof of no activity.",
                "Task completions reflect current persisted state; reopening or deletion removes historical counts.",
                "The current week is incomplete."]}
