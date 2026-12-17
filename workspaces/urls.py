from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import (
    AcceptInvitationAPIView,
    DocumentDetailView,
    ProjectDetailView,
    ProjectDocumentListCreateView,
    ProjectTaskListCreateView,
    RejectInvitationAPIView,
    TaskDetailView,
    UserInvitationListView,
    WorkspaceInvitationDetailView,
    WorkspaceInvitationListCreateAPIView,
    WorkspaceMemberDetailAPIView,
    WorkspaceMemberListAPIView,
    WorkspaceProjectListCreateView,
    WorkspaceViewSet,
)
from .api_views import (
    APICollectionDetailView,
    APICollectionListCreateView,
    APIRequestDetailView,
    APIRequestListCreateView,
    APIRequestRunView,
)
from .file_views import (
    ProjectFileDetailView,
    ProjectFileListView,
    ProjectFileUploadView,
)
from .analytics import AnalyticsView
from .deployment_views import DeploymentListCreateView, DeploymentDetailView

router = DefaultRouter()
router.register(r"workspaces", WorkspaceViewSet, basename="workspace")

urlpatterns = [
    path("projects/<uuid:project_id>/analytics/", AnalyticsView.as_view(), name="project-analytics"),
    path("workspaces/<uuid:workspace_id>/analytics/", AnalyticsView.as_view(), name="workspace-analytics"),
    path('projects/<uuid:project_id>/deployments/', DeploymentListCreateView.as_view(), name='project-deployments'),
    path('projects/<uuid:project_id>/deployments/<uuid:deployment_id>/', DeploymentDetailView.as_view(), name='project-deployment-detail'),
    path("", include(router.urls)),
    path("files/upload/", ProjectFileUploadView.as_view(), name="file-upload"),
    path("projects/<uuid:project_id>/files/", ProjectFileListView.as_view(), name="project-files"),
    path("files/<uuid:pk>/", ProjectFileDetailView.as_view(), name="file-detail"),
    path(
        "projects/<uuid:project_id>/api/collections/",
        APICollectionListCreateView.as_view(),
        name="api-collection-list",
    ),
    path(
        "collections/<uuid:pk>/",
        APICollectionDetailView.as_view(),
        name="api-collection-detail",
    ),
    path(
        "collections/<uuid:collection_id>/requests/",
        APIRequestListCreateView.as_view(),
        name="api-request-list",
    ),
    path(
        "requests/<uuid:pk>/",
        APIRequestDetailView.as_view(),
        name="api-request-detail",
    ),
    path(
        "requests/<uuid:pk>/run/",
        APIRequestRunView.as_view(),
        name="api-request-run",
    ),
    path(
        "workspaces/<uuid:workspace_id>/members/",
        WorkspaceMemberListAPIView.as_view(),
        name="workspace-members",
    ),
    path(
        "workspaces/<uuid:workspace_id>/invitations/",
        WorkspaceInvitationListCreateAPIView.as_view(),
        name="workspace-invitations",
    ),
    path(
        "members/<uuid:pk>/",
        WorkspaceMemberDetailAPIView.as_view(),
        name="member-detail",
    ),
    path(
        "invitations/<uuid:pk>/accept/",
        AcceptInvitationAPIView.as_view(),
        name="invitation-accept",
    ),
    path(
        "invitations/<uuid:pk>/reject/",
        RejectInvitationAPIView.as_view(),
        name="invitation-reject",
    ),
    path(
        "invitations/<uuid:pk>/",
        WorkspaceInvitationDetailView.as_view(),
        name="invitation-detail",
    ),
    path(
        "invitations/",
        UserInvitationListView.as_view(),
        name="user-invitations",
    ),
    path(
        "workspaces/<uuid:workspace_id>/projects/",
        WorkspaceProjectListCreateView.as_view(),
        name="workspace-projects",
    ),
    path(
        "projects/<uuid:pk>/",
        ProjectDetailView.as_view(),
        name="project-detail",
    ),
    path(
        "projects/<uuid:project_id>/tasks/",
        ProjectTaskListCreateView.as_view(),
        name="project-tasks",
    ),
    path(
        "tasks/<uuid:pk>/",
        TaskDetailView.as_view(),
        name="task-detail",
    ),
    path(
        "projects/<uuid:project_id>/documents/",
        ProjectDocumentListCreateView.as_view(),
        name="project-documents",
    ),
    path(
        "documents/<uuid:pk>/",
        DocumentDetailView.as_view(),
        name="document-detail",
    ),
]
