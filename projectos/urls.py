from django.contrib import admin
from django.urls import include, path


urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/", include("users.urls")),
    path("api/", include("workspaces.urls")),
    path("api/", include("notifications.urls")),
    path("api/", include("search.urls")),
    path("api/", include("github_sync.urls")),
]