from django.contrib import admin
from django.urls import include, path


from audit.views import WorkspaceAuditView, PersonalAuditView

urlpatterns = [
    path("api/workspaces/<uuid:workspace_id>/audit-logs/", WorkspaceAuditView.as_view(), name="workspace-audit"),
    path("api/users/me/audit-logs/", PersonalAuditView.as_view(), name="personal-audit"),
    path("admin/", admin.site.urls),
    path("api/", include("users.urls")),
    path("api/", include("workspaces.urls")),
    path("api/", include("notifications.urls")),
    path("api/", include("search.urls")),
    path("api/", include("github_sync.urls")),
    path("api/", include("security_scanner.urls")),
]
