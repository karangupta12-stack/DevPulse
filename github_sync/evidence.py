from .models import GitHubConnection


def connection_evidence(project_id):
    return GitHubConnection.objects.filter(project_id=project_id).values(
        "id", "owner", "repo", "last_synced_at", "last_successful_synced_at",
        "last_sync_status", "sync_lock_until").first()


def evidence_changed(before, after, now):
    return before != after or any(
        row and row["sync_lock_until"] and row["sync_lock_until"] > now
        for row in (before, after)
    )
