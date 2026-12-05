from django.urls import path
from .health_views import HealthView, HealthRecomputeView, AlertListView, TrendsView, RecommendationsView

from .views import (
    GitHubCommitListView,
    GitHubConnectionView,
    GitHubPullRequestListView,
    GitHubSyncView,
    GitHubWorkflowRunListView,
)

urlpatterns = [
    path("projects/<uuid:project_id>/trends/", TrendsView.as_view(), name="project-trends"),
    path("projects/<uuid:project_id>/recommendations/", RecommendationsView.as_view(), name="project-recommendations"),
    path("projects/<uuid:project_id>/health/", HealthView.as_view(), name="project-health"),
    path("projects/<uuid:project_id>/health/recompute/", HealthRecomputeView.as_view(), name="project-health-recompute"),
    path("projects/<uuid:project_id>/alerts/", AlertListView.as_view(), name="project-alerts"),
    path(
        "projects/<uuid:project_id>/github/",
        GitHubConnectionView.as_view(),
        name="project-github-connection",
    ),
    path(
        "projects/<uuid:project_id>/github/connect/",
        GitHubConnectionView.as_view(),
        name="project-github-connect",
    ),
    path(
        "projects/<uuid:project_id>/github/sync/",
        GitHubSyncView.as_view(),
        name="project-github-sync",
    ),
    path(
        "projects/<uuid:project_id>/github/commits/",
        GitHubCommitListView.as_view(),
        name="project-github-commits",
    ),
    path(
        "projects/<uuid:project_id>/github/pull-requests/",
        GitHubPullRequestListView.as_view(),
        name="project-github-pull-requests",
    ),
    path(
        "projects/<uuid:project_id>/github/workflow-runs/",
        GitHubWorkflowRunListView.as_view(),
        name="project-github-workflow-runs",
    ),
]
