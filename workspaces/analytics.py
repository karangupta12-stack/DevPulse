"""Read-only task analytics with UTC ranges and bounded result sets."""
from datetime import datetime, time, timedelta, timezone as utc
import re

from django.db import DatabaseError, connection, transaction
from django.db.models import Count, Q
from django.http import Http404
from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle
from rest_framework.views import APIView

from .models import Project, Task, Workspace, WorkspaceMembership

STATEMENT_TIMEOUT_MS = 5000
PROJECT_CAP = 200
ASSIGNEE_CAP = 50
OPEN_STATUSES = ("TODO", "IN_PROGRESS", "REVIEW")


class AnalyticsThrottle(UserRateThrottle):
    scope = "analytics_read"
    rate = "30/min"


def date_range(params, today):
    if set(params) - {"date_from", "date_to"} or any(len(values) != 1 for _, values in params.lists()):
        raise ValueError
    dates = {}
    for key, default in (("date_from", today - timedelta(days=29)), ("date_to", today)):
        raw = params.get(key)
        if raw is None:
            dates[key] = default
        else:
            if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", raw):
                raise ValueError
            dates[key] = datetime.strptime(raw, "%Y-%m-%d").date()
    start, end = dates["date_from"], dates["date_to"]
    if not start <= end <= today or (end - start).days >= 90:
        raise ValueError
    return start, end


def authorized_scope(user, project_id=None, workspace_id=None):
    if project_id is not None:
        project = Project.objects.select_related("workspace").filter(pk=project_id).first()
        if project is None:
            raise Http404("Analytics scope not found.")
        workspace = project.workspace
    else:
        workspace = Workspace.objects.filter(pk=workspace_id).first()
        if workspace is None:
            raise Http404("Analytics scope not found.")
    role = WorkspaceMembership.objects.filter(workspace=workspace, user=user).values_list("role", flat=True).first()
    if workspace.owner_id == user.pk:
        role = "OWNER"
    if role is None:
        raise Http404("Analytics scope not found.")
    return workspace, role


def cycle_time(project_ids, start, end):
    # Both overall and daily ordered-set aggregates execute in PostgreSQL.
    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT (completed_at AT TIME ZONE 'UTC')::date AS day,
                   percentile_cont(0.5) WITHIN GROUP (
                       ORDER BY EXTRACT(EPOCH FROM (completed_at - created_at)) / 3600.0),
                   percentile_cont(0.9) WITHIN GROUP (
                       ORDER BY EXTRACT(EPOCH FROM (completed_at - created_at)) / 3600.0),
                   COUNT(*)
            FROM workspaces_task
            WHERE project_id = ANY(%s::uuid[]) AND status = 'DONE'
              AND completed_at IS NOT NULL AND completed_at >= created_at
              AND completed_at >= %s AND completed_at < %s
            GROUP BY GROUPING SETS (((completed_at AT TIME ZONE 'UTC')::date), ())
        """, [project_ids, datetime.combine(start, time.min, utc.utc),
              datetime.combine(end + timedelta(days=1), time.min, utc.utc)])
        rows = {day: {"median_hours": median, "p90_hours": p90, "sample_count": count}
                for day, median, p90, count in cursor.fetchall()}
    empty = {"median_hours": None, "p90_hours": None, "sample_count": 0}
    result = rows.get(None, empty).copy()
    result["daily"] = [
        {"date": (start + timedelta(days=i)).isoformat(),
         **rows.get(start + timedelta(days=i), empty)}
        for i in range((end - start).days + 1)
    ]
    return result


def aggregate(workspace, role, project_id, start, end, now):
    projects = Project.objects.filter(workspace=workspace)
    if project_id is not None:
        projects = projects.filter(pk=project_id)
    project_ids = list(projects.order_by("id").values_list("id", flat=True)[:PROJECT_CAP + 1])
    truncated = len(project_ids) > PROJECT_CAP
    project_ids = project_ids[:PROJECT_CAP]
    tasks = Task.objects.filter(project_id__in=project_ids)
    counts = tasks.aggregate(
        **{key: Count("id", filter=Q(status=key)) for key in OPEN_STATUSES},
        overdue=Count("id", filter=~Q(status="DONE") & Q(due_date__lt=now.date())),
        unassigned=Count("id", filter=~Q(status="DONE") & Q(assignee__isnull=True)),
    )
    result = {
        "as_of": now.isoformat(),
        "date_range": {"date_from": start.isoformat(), "date_to": end.isoformat()},
        "open_tasks_by_status": {key: counts[key] for key in OPEN_STATUSES},
        "overdue_tasks": counts["overdue"],
        "cycle_time": cycle_time(project_ids, start, end),
    }
    if project_id is None:
        result["projects"] = {"included_count": len(project_ids), "limit": PROJECT_CAP, "truncated": truncated}
    if role in ("OWNER", "ADMIN"):
        rows = list(tasks.exclude(status="DONE").filter(assignee__isnull=False).order_by()
                    .values("assignee_id").annotate(open_tasks=Count("id"))
                    .order_by("-open_tasks", "assignee_id")[:ASSIGNEE_CAP + 1])
        names = dict(WorkspaceMembership.objects.filter(
            workspace=workspace, user_id__in=[row["assignee_id"] for row in rows[:ASSIGNEE_CAP]]
        ).values_list("user_id", "user__name"))
        result["workload"] = {
            "assignees": [{"id": str(row["assignee_id"]),
                           "name": names.get(row["assignee_id"], "Former member"),
                           "open_tasks": row["open_tasks"]} for row in rows[:ASSIGNEE_CAP]],
            "unassigned_count": counts["unassigned"],
            "truncated": len(rows) > ASSIGNEE_CAP,
        }
    return result


class AnalyticsView(APIView):
    permission_classes = [IsAuthenticated]
    throttle_classes = [AnalyticsThrottle]

    def get(self, request, project_id=None, workspace_id=None):
        # APIView authenticates and checks throttles before dispatching here.
        now = timezone.now().astimezone(utc.utc)
        try:
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute("SHOW statement_timeout")
                    previous_timeout = cursor.fetchone()[0]
                    cursor.execute("SET LOCAL statement_timeout = %s", [STATEMENT_TIMEOUT_MS])
                workspace, role = authorized_scope(request.user, project_id, workspace_id)
                try:
                    start, end = date_range(request.query_params, now.date())
                except ValueError:
                    response = Response({"code": "INVALID_ANALYTICS_FILTER"}, status=400)
                else:
                    response = Response(aggregate(workspace, role, project_id, start, end, now))
                # Restore when called from an enclosing transaction as well.
                with connection.cursor() as cursor:
                    cursor.execute("SET LOCAL statement_timeout = %s", [previous_timeout])
                return response
        except DatabaseError as exc:
            if getattr(exc.__cause__, "pgcode", None) == "57014":
                return Response({"code": "ANALYTICS_TEMPORARILY_UNAVAILABLE"}, status=503)
            raise
