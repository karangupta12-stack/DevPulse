from django.urls import path

from .views import (
    GitHubCommitListView,
    GitHubConnectionView,
    GitHubPullRequestListView,
    GitHubSyncView,
    GitHubWorkflowRunListView,
)

urlpatterns = [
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
