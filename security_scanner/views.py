from django.db import transaction
from django.db import close_old_connections
import threading
from django.http import Http404
from django.views.decorators.debug import sensitive_variables
from django.utils.decorators import method_decorator
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle
from rest_framework.views import APIView

from audit.services import record_audit
from workspaces.deployment_views import project_role
from workspaces.models import Project, WorkspaceMembership

from .analyzer import AnalysisLimit, AnalyzerUnavailable, InvalidSource, analyze, worker_reaped
from .admission import acquire, release
from .inputs import TooLarge, UnsupportedSource, read_source
from .limits import MAX_SCANS
from .models import Finding, Scan


DELETE_ROLES = {"OWNER", "ADMIN"}
SCAN_ROLES = DELETE_ROLES | {"MEMBER"}
READ_ROLES = SCAN_ROLES | {"VIEWER"}
SUMMARY = ("id", "project_id", "created_by", "created_at", "language", "source_bytes",
           "finding_count", "truncated")
FINDING = ("id", "rule_id", "category", "severity", "confidence", "cwe", "owasp",
           "line_number", "snippet", "explanation", "fix")


class ScanReadThrottle(UserRateThrottle):
    scope = "security_scan_read"
    rate = "60/min"


class ScanWriteThrottle(UserRateThrottle):
    scope = "security_scan_write"
    rate = "10/min"


def report(scan):
    return {
        **{field: getattr(scan, field) for field in SUMMARY},
        "assessment": "Potential issues only. Review each finding before treating it as a vulnerability.",
        "findings": list(scan.findings.values(*FINDING)),
    }


def locked_project(project_id, user, roles):
    # Recheck access after analysis, holding locks through the audit insert.
    project = Project.objects.select_related("workspace").select_for_update().filter(pk=project_id).first()
    if project is None:
        raise Http404
    WorkspaceMembership.objects.select_for_update().filter(
        workspace_id=project.workspace_id, user=user
    ).first()
    return project_role(project_id, user, roles)[0]


def audit_scan(user, project, scan, action):
    record_audit(actor=user, workspace_id=project.workspace_id, project_id=project.pk,
                 object_id=scan.pk, action=action)


class ScanView(APIView):
    permission_classes = [IsAuthenticated]
    renderer_classes = [JSONRenderer]
    parser_classes = []  # Only read_source may consume the bounded request stream.

    def get_throttles(self):
        if self.request.method in {"GET", "HEAD", "OPTIONS"}:
            return [ScanReadThrottle()]
        return [ScanWriteThrottle()]

    def options(self, request, project_id, **kwargs):
        project_role(project_id, request.user, READ_ROLES)
        return super().options(request, project_id, **kwargs)


@method_decorator(transaction.non_atomic_requests, name="dispatch")
class ScanListCreateView(ScanView):
    def get(self, request, project_id):
        project, _ = project_role(project_id, request.user, READ_ROLES)
        params = request.query_params
        if set(params) - {"page", "page_size"} or any(
            len(params.getlist(key)) != 1 or not value.isascii() or not value.isdecimal()
            or len(value) > 4 or int(value) < 1 for key, value in params.items()
        ):
            raise ValidationError("Invalid pagination.")
        page = int(params.get("page", 1))
        size = min(50, int(params.get("page_size", 20)))
        start = (page - 1) * size
        scans = Scan.objects.filter(project=project)
        return Response({"count": scans.count(), "page": page, "page_size": size,
                         "results": list(scans.values(*SUMMARY)[start:start + size])})

    @sensitive_variables()
    def post(self, request, project_id):
        project, _ = project_role(project_id, request.user, SCAN_ROLES)
        if Scan.objects.filter(project=project).count() >= MAX_SCANS:
            return Response({"detail": "Project scan limit reached."}, status=409)
        try:
            source = read_source(request)
            size = len(source)
            permit = acquire(request.user.pk)
            if permit is None:
                return Response({"detail": "Scanner capacity reached."}, status=429,
                                headers={"Retry-After": "5"})
            reaped = threading.Event()
            reaped.set()  # No worker has started yet.
            context = worker_reaped.set(reaped)
            try:
                findings, truncated = analyze(source)
            finally:
                worker_reaped.reset(context)
                if reaped.is_set():
                    release(permit)
                else:
                    def release_when_reaped():
                        reaped.wait()
                        try:
                            close_old_connections()
                            release(permit)
                        finally:
                            close_old_connections()
                    threading.Thread(target=release_when_reaped, daemon=True).start()
            del source
        except TooLarge:
            return Response({"detail": "Source exceeds the 200 KB limit."}, status=413)
        except UnsupportedSource:
            return Response({"detail": "Submit Python JSON or one .py file."}, status=415)
        except InvalidSource:
            return Response({"detail": "Invalid Python input."}, status=400)
        except AnalysisLimit:
            return Response({"detail": "Analysis resource limit reached."}, status=422)
        except AnalyzerUnavailable:
            return Response({"detail": "Analysis unavailable."}, status=503)

        with transaction.atomic():
            project = locked_project(project_id, request.user, SCAN_ROLES)
            if Scan.objects.filter(project=project).count() >= MAX_SCANS:
                return Response({"detail": "Project scan limit reached."}, status=409)
            scan = Scan.objects.create(
                project=project, created_by=request.user.pk, language="python",
                source_bytes=size, finding_count=len(findings), truncated=truncated,
            )
            Finding.objects.bulk_create([Finding(scan=scan, **row) for row in findings])
            audit_scan(request.user, project, scan, "SECURITY_SCAN_CREATED")
            return Response(report(scan), status=201)


class ScanDetailView(ScanView):
    def get(self, request, project_id, scan_id):
        project, _ = project_role(project_id, request.user, READ_ROLES)
        scan = Scan.objects.filter(project=project, pk=scan_id).first()
        if scan is None:
            raise Http404
        return Response(report(scan))

    @transaction.atomic
    def delete(self, request, project_id, scan_id):
        project = locked_project(project_id, request.user, DELETE_ROLES)
        scan = Scan.objects.filter(project=project, pk=scan_id).first()
        if scan is None:
            raise Http404
        audit_scan(request.user, project, scan, "SECURITY_SCAN_DELETED")
        scan.delete()
        return Response(status=204)
