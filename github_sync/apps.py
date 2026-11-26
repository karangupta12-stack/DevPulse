from django.apps import AppConfig


class GitHubSyncConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "github_sync"
    verbose_name = "GitHub Sync"
