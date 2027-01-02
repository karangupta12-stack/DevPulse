import json
import threading
from uuid import UUID

from django.db import close_old_connections, transaction
from django.http import Http404
from django.shortcuts import get_object_or_404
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
from workspaces.serializers import TaskSerializer
from workspaces.views import create_project_task, ensure_task_write_permission, get_workspace_membership

from .comparison import fingerprint, store_findings
from .languages import RULESETS, rules_for
from .exports import attachment
from .analyzer import AnalysisLimit, AnalyzerUnavailable, InvalidSource, analyze, analyze_javascript, worker_reaped
from .admission import acquire, release
from .inputs import TooLarge, UnsupportedSource, read_source, unique_object
from .limits import MAX_SCANS
from .models import Finding, Remediation, Scan, TaskLink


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


def task_info(task):
    return {"id": task.pk, "number": task.number, "status": task.status}


def report(scan):
    findings = []
    for row in scan.findings.select_related("remediation__tasklink__task"):
        link = getattr(row.remediation, "tasklink", None)
        task = link.task if link and link.task.project_id == scan.project_id else None
        findings.append({**{field: getattr(row, field) for field in FINDING},
                         "fingerprint": fingerprint(row),
                         "task": task_info(task) if task else None})
    return {
        **{field: getattr(scan, field) for field in SUMMARY},
        "assessment": "Potential issues only. Review each finding before treating it as a vulnerability.",
        "findings": findings,
        "previous_scan_id": scan.previous_scan_id,
        "comparison": scan.comparison,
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
    def post(self, request, project_id, scan_id=None):
        project, _ = project_role(project_id, request.user, SCAN_ROLES)
        if scan_id:
            get_object_or_404(Scan, project=project, pk=scan_id)
        if Scan.objects.filter(project=project).count() >= MAX_SCANS:
            return Response({"detail": "Project scan limit reached."}, status=409)
        try:
            source, language = read_source(request, with_language=True)
            size = len(source)
            permit = acquire(request.user.pk)
            if permit is None:
                return Response({"detail": "Scanner capacity reached."}, status=429,
                                headers={"Retry-After": "5"})
            reaped = threading.Event()
            reaped.set()  # No worker has started yet.
            context = worker_reaped.set(reaped)
            try:
                findings, truncated = (analyze(source) if language == "python"
                                       else analyze_javascript(source, language))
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
            return Response({"detail": "Submit supported source JSON or one supported file."}, status=415)
        except InvalidSource:
            return Response({"detail": "Invalid source input."}, status=400)
        except AnalysisLimit:
            return Response({"detail": "Analysis resource limit reached."}, status=422)
        except AnalyzerUnavailable:
            return Response({"detail": "Analysis unavailable."}, status=503)

        with transaction.atomic():
            project = locked_project(project_id, request.user, SCAN_ROLES)
            if Scan.objects.filter(project=project).count() >= MAX_SCANS:
                return Response({"detail": "Project scan limit reached."}, status=409)
            previous = get_object_or_404(Scan, project=project, pk=scan_id) if scan_id else None
            scan = Scan.objects.create(
                previous_scan_id=scan_id, ruleset=RULESETS[language],
                project=project, created_by=request.user.pk, language=language,
                source_bytes=size, finding_count=len(findings), truncated=truncated,
            )
            store_findings(scan, findings, previous)
            audit_scan(request.user, project, scan, "SECURITY_SCAN_CREATED")
            if previous:
                record_audit(actor=request.user, workspace_id=project.workspace_id,
                             project_id=project.pk, action="SECURITY_RESCAN",
                             object_id=scan.pk, details={"target_id": previous.pk})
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
        group_ids = list(scan.findings.values_list("remediation_id", flat=True))
        scan.delete()
        Remediation.objects.filter(project=project, pk__in=group_ids, finding__isnull=True).delete()
        return Response(status=204)


class RescanView(ScanListCreateView):
    http_method_names = ["post", "options"]


class PDFRenderer(JSONRenderer):
    media_type = "application/pdf"
    format = "pdf"


class MarkdownRenderer(JSONRenderer):
    media_type = "text/markdown"
    format = "md"


class ExportView(ScanView):
    def get_renderers(self):
        renderer = PDFRenderer if self.kwargs["kind"] == "pdf" else MarkdownRenderer
        return [JSONRenderer(), renderer()]

    def finalize_response(self, request, response, *args, **kwargs):
        if isinstance(response, Response):
            request.accepted_renderer = JSONRenderer()
            request.accepted_media_type = "application/json"
        return super().finalize_response(request, response, *args, **kwargs)

    def get(self, request, project_id, scan_id, kind):
        project, _ = project_role(project_id, request.user, READ_ROLES)
        return attachment(get_object_or_404(Scan, project=project, pk=scan_id), kind)


class RemediationView(ScanView):
    @transaction.atomic
    def post(self, request, project_id, scan_id, finding_id):
        project = locked_project(project_id, request.user, SCAN_ROLES)
        ensure_task_write_permission(get_workspace_membership(project.workspace, request.user))
        finding = get_object_or_404(Finding, scan__project=project, scan_id=scan_id, pk=finding_id)
        if not finding.remediation_id:  # Legacy finding, created before remediation support.
            finding.remediation = Remediation.objects.create(project=project)
            finding.save(update_fields=["remediation"])
        group = get_object_or_404(Remediation, pk=finding.remediation_id, project=project)
        if TaskLink.objects.filter(remediation=group).exists():
            return Response({"detail": "Finding already has a task."}, status=409)
        rule = rules_for(finding.scan.language).get(finding.rule_id)
        if rule is None:
            raise ValidationError("Unknown security rule.")
        raw = request.read(1025)
        try:
            if len(raw) > 1024:
                raise ValueError
            options = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object) if raw else {}
            if not isinstance(options, dict) or set(options) - {"assignee"}:
                raise ValueError
            assignee = UUID(str(options["assignee"])) if options.get("assignee") is not None else None
        except (InvalidSource, ValueError, RecursionError):
            raise ValidationError("Invalid task options.") from None
        data = {
            "assignee": assignee,
            "title": f"Review {rule.category} at line {finding.line_number}",
            "description": (f"Potential issue from scan {scan_id} ({finding.rule_id}). "
                            f"{rule.explanation} Suggested fix: {rule.fix}"),
            "priority": rule.severity,
        }
        serializer = TaskSerializer(data=data, context={"project": project, "request": request})
        if not serializer.is_valid():
            raise ValidationError("Invalid task options.")
        task = create_project_task(serializer, project, request.user)
        TaskLink.objects.create(remediation=group, task=task)
        record_audit(actor=request.user, workspace_id=project.workspace_id, project_id=project.pk,
                     action="SECURITY_TASK_CREATED", object_id=task.pk,
                     details={"target_id": finding.pk, "task_number": task.number})
        return Response(task_info(task), status=201)


class ConfirmRemediationView(ScanView):
    @transaction.atomic
    def post(self, request, project_id, scan_id, finding_id, previous_finding_id):
        project = locked_project(project_id, request.user, SCAN_ROLES)
        ensure_task_write_permission(get_workspace_membership(project.workspace, request.user))
        scan = get_object_or_404(Scan, pk=scan_id, project=project)
        current = get_object_or_404(Finding, pk=finding_id, scan=scan)
        previous = get_object_or_404(
            Finding, pk=previous_finding_id, scan_id=scan.previous_scan_id,
            scan__project=project,
        )
        if len(request.read(1025)) > 1024:
            raise ValidationError("Invalid confirmation body.")
        previous_scan = previous.scan
        comparison = scan.comparison
        candidate = {"previous": str(previous.pk), "current": str(current.pk)}
        if (not isinstance(comparison, dict) or comparison.get("status") not in {"complete", "partial"}
                or candidate not in comparison.get("candidates", [])
                or scan.ruleset != previous_scan.ruleset
                or scan.ruleset != RULESETS.get(scan.language) or scan.language != previous_scan.language
                or not fingerprint(current) or fingerprint(current) != fingerprint(previous)):
            return Response({"detail": "Findings are not eligible for confirmation."}, status=409)
        link = (TaskLink.objects.filter(remediation_id=previous.remediation_id,
                                        remediation__project=project, task__project=project)
                .select_related("task").select_for_update(of=("self", "task")).first())
        if link is None:
            return Response({"detail": "Previous finding has no eligible task."}, status=409)
        if current.remediation_id == previous.remediation_id:
            return Response(task_info(link.task))
        if (TaskLink.objects.filter(remediation_id=current.remediation_id).exists()
                or Finding.objects.filter(scan=scan, remediation_id=previous.remediation_id).exclude(pk=current.pk).exists()):
            return Response({"detail": "Conflicting remediation link."}, status=409)
        old_group = current.remediation_id
        current.remediation_id = previous.remediation_id
        current.save(update_fields=["remediation"])
        record_audit(actor=request.user, workspace_id=project.workspace_id, project_id=project.pk,
                     action="SECURITY_LINK_CONFIRMED", object_id=link.task.pk,
                     details={"target_id": current.pk, "task_number": link.task.number})
        Remediation.objects.filter(pk=old_group, project=project, finding__isnull=True).delete()
        return Response(task_info(link.task))
