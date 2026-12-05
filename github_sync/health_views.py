import logging
import math
from django.utils import timezone
from django.http import Http404
from rest_framework import permissions, status
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle
from rest_framework.views import APIView

from .health_service import HealthBusy, HealthThrottled, freshness, latest_snapshot, recompute
from .models import EngineeringAlert, GitHubConnection
from workspaces.models import Project, WorkspaceMembership

logger = logging.getLogger(__name__)


def throttled(throttle, detail):
    response = Response({"detail": detail}, status=429)
    response["Retry-After"] = str(max(1, math.ceil(throttle.wait() or 1)))
    return response


def _authorized_project(project_id, user, *, require_admin=False):
    project = Project.objects.select_related("workspace").filter(pk=project_id).first()
    if project is None:
        raise Http404("Project not found.")
    membership = WorkspaceMembership.objects.filter(workspace_id=project.workspace_id, user=user).only("role").first()
    is_owner = project.workspace.owner_id == user.pk
    if membership is None and not is_owner:
        raise Http404("Project not found.")
    if require_admin and not is_owner and membership.role != WorkspaceMembership.RoleChoices.ADMIN:
        raise PermissionDenied("Only workspace Owner or Admin can recompute health.")
    return project


class HealthReadThrottle(UserRateThrottle):
    scope = "health_read"
    rate = "600/hour"


class HealthManualThrottle(UserRateThrottle):
    scope = "health_manual"
    rate = "20/hour"


def snapshot_response(project_id, *, state=None):
    now = timezone.now()
    snapshot = latest_snapshot(project_id)
    connection = GitHubConnection.objects.filter(project_id=project_id).only(
        "last_sync_status", "last_synced_at", "last_successful_synced_at").first()
    fresh = freshness(snapshot, connection, now)
    fresh["last_sync_status"] = connection.last_sync_status if connection else None
    if snapshot is None:
        return {"score": None, "label": None, "signals": {}, "available_weight": 0,
                "insufficient_data": True, "computed_at": None, "data_synced_at": None,
                "detector_availability": {}, "limitations": [], "freshness": fresh, "recompute_status": state or "unavailable"}
    return {"score": snapshot.score, "label": snapshot.reasons.get("label"),
            "signals": snapshot.breakdown, "available_weight": snapshot.reasons.get("available_weight", 0),
            "insufficient_data": snapshot.reasons.get("insufficient_data", True),
            "computed_at": snapshot.computed_at, "data_synced_at": snapshot.data_synced_at,
            "detector_availability": snapshot.reasons.get("detector_availability", {}),
            "limitations": snapshot.reasons.get("limitations", []), "freshness": fresh,
            "recompute_status": state or "cached"}


def refresh_snapshot(project_id, *, skip_fresh=False, now=None):
    if skip_fresh:
        snapshot = latest_snapshot(project_id)
        if snapshot and freshness(snapshot, None, now or timezone.now())["snapshot_fresh"]:
            return "fresh", False
    try:
        _, state = recompute(project_id, only_if_stale=True)
        return state, False
    except HealthBusy:
        return "sync_busy", False
    except HealthThrottled:
        return "cooldown", False
    except Exception as exc:
        logger.error("Health recompute failed for project %s: %s", project_id, type(exc).__name__)
        return "unavailable", latest_snapshot(project_id) is None


class HealthView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, project_id):
        project = _authorized_project(project_id, request.user)
        throttle = HealthReadThrottle()
        if not throttle.allow_request(request, self):
            return throttled(throttle, "Read rate limit exceeded.")
        if request.query_params:
            return Response({"detail": "Unsupported query parameter."}, status=400)
        state, failed = refresh_snapshot(project.pk)
        if failed:
            return Response({"detail": "Health data unavailable."}, status=503)
        return Response(snapshot_response(project.pk, state=state))


class HealthRecomputeView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, project_id):
        project = _authorized_project(project_id, request.user, require_admin=True)
        throttle = HealthManualThrottle()
        if not throttle.allow_request(request, self):
            return throttled(throttle, "Manual recompute rate limit exceeded.")
        if request.query_params or request.data:
            return Response({"detail": "This endpoint accepts no inputs."}, status=400)
        try:
            recompute(project.pk)
        except HealthBusy:
            return Response({"detail": "GitHub sync is in progress."}, status=409)
        except HealthThrottled as exc:
            response = Response({"detail": "Project recompute cooldown is active."}, status=429)
            response["Retry-After"] = str(exc.retry_after)
            return response
        return Response(snapshot_response(project.pk, state="computed"))


class AlertListView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, project_id):
        project = _authorized_project(project_id, request.user)
        throttle = HealthReadThrottle()
        if not throttle.allow_request(request, self):
            return throttled(throttle, "Read rate limit exceeded.")
        if set(request.query_params) - {"page", "page_size"}:
            return Response({"detail": "Unsupported query parameter."}, status=400)
        try:
            page = int(request.query_params.get("page", 1))
            size = int(request.query_params.get("page_size", 20))
        except (ValueError, TypeError):
            return Response({"detail": "Invalid pagination."}, status=400)
        if page < 1 or size < 1 or page > 100000:
            return Response({"detail": "Invalid pagination."}, status=400)
        size = min(size, 100)
        qs = EngineeringAlert.objects.filter(project=project, status="OPEN").order_by("-first_seen", "id")
        count = qs.count()
        rows = list(qs[(page - 1) * size:page * size].values(
            "type", "severity", "message", "metadata", "first_seen", "last_seen"))
        snapshot = latest_snapshot(project.pk)
        conn = GitHubConnection.objects.filter(project=project).only("last_sync_status", "last_synced_at", "last_successful_synced_at").first()
        return Response({"count": count, "page": page, "page_size": size, "results": rows,
                         "freshness": freshness(snapshot, conn, timezone.now()),
                         "detector_availability": snapshot.reasons.get("detector_availability", {}) if snapshot else {}})


class IntelligenceReadView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    service = None

    def get(self, request, project_id):
        project = _authorized_project(project_id, request.user)
        throttle = HealthReadThrottle()
        if not throttle.allow_request(request, self):
            return throttled(throttle, "Read rate limit exceeded.")
        if request.query_params:
            return Response({"detail": "Unsupported query parameter."}, status=400)
        result = self.service(project.pk, timezone.now())
        return result if isinstance(result, Response) else Response(result)


class TrendsView(IntelligenceReadView):
    @staticmethod
    def service(project_id, now):
        from .trends import weekly_trends
        return weekly_trends(project_id, now)


class RecommendationsView(IntelligenceReadView):
    @staticmethod
    def service(project_id, now):
        from .recommendations import recommendations
        state, failed = refresh_snapshot(project_id, skip_fresh=True, now=now)
        if failed:
            return Response({"detail": "Health data unavailable."}, status=503)
        result = recommendations(project_id, now)
        result["recompute_status"] = state
        return result
