from django.urls import path

from .assistance import AssistanceView

from .views import ConfirmRemediationView, ExportView, RemediationView, RescanView, ScanDetailView, ScanListCreateView


ITEM = "projects/<uuid:project_id>/security-scans/<uuid:scan_id>/"


urlpatterns = [
    path(ITEM + "findings/<uuid:finding_id>/ai/preview/", AssistanceView.as_view(),
         {"preview": True}, name="scan-ai-preview"),
    path(ITEM + "findings/<uuid:finding_id>/ai/", AssistanceView.as_view(), name="scan-ai"),
    path(ITEM + "export/markdown/", ExportView.as_view(), {"kind": "md"}, name="scan-markdown"),
    path(ITEM + "export/pdf/", ExportView.as_view(), {"kind": "pdf"}, name="scan-pdf"),
    path(ITEM + "rescan/", RescanView.as_view(), name="scan-rescan"),
    path(ITEM + "findings/<uuid:finding_id>/task/", RemediationView.as_view(), name="scan-task"),
    path(ITEM + "findings/<uuid:finding_id>/confirm/<uuid:previous_finding_id>/", ConfirmRemediationView.as_view(), name="scan-confirm-task"),
    path("projects/<uuid:project_id>/security-scans/", ScanListCreateView.as_view(),
         name="project-security-scans"),
    path(ITEM, ScanDetailView.as_view(),
         name="project-security-scan-detail"),
]
