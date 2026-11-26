from django.contrib import admin

from .models import (
    GitHubCommit,
    GitHubConnection,
    GitHubPullRequest,
    GitHubWorkflowRun,
)


@admin.register(GitHubConnection)
class GitHubConnectionAdmin(admin.ModelAdmin):
    list_display = (
        "project",
        "owner",
        "repo",
        "token_last4",
        "last_sync_status",
        "last_synced_at",
    )
    readonly_fields = ("encrypted_token", "token_last4", "sync_lock_token")


admin.site.register(GitHubCommit)
admin.site.register(GitHubPullRequest)
admin.site.register(GitHubWorkflowRun)
