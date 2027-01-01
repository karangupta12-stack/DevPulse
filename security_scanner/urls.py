from django.urls import path

from .views import ScanDetailView, ScanListCreateView


urlpatterns = [
    path("projects/<uuid:project_id>/security-scans/", ScanListCreateView.as_view(),
         name="project-security-scans"),
    path("projects/<uuid:project_id>/security-scans/<uuid:scan_id>/", ScanDetailView.as_view(),
         name="project-security-scan-detail"),
]
