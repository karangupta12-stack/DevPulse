from rest_framework import serializers

from .client import InvalidRepoIdentifierError, validate_owner_repo
from .models import (
    GitHubCommit,
    GitHubConnection,
    GitHubPullRequest,
    GitHubWorkflowRun,
)


class GitHubConnectSerializer(serializers.Serializer):
    owner = serializers.CharField(max_length=100)
    repo = serializers.CharField(max_length=100)
    token = serializers.CharField(write_only=True, max_length=255, trim_whitespace=False)

    def validate_token(self, value: str) -> str:
        if not value.isascii() or not value.isprintable():
            raise serializers.ValidationError("GitHub token must contain printable ASCII only.")
        cleaned = (value or "").strip()
        if not cleaned:
            raise serializers.ValidationError("GitHub token is required.")
        return cleaned

    def validate(self, attrs):
        try:
            owner, repo = validate_owner_repo(attrs.get("owner", ""), attrs.get("repo", ""))
        except InvalidRepoIdentifierError as exc:
            raise serializers.ValidationError({"repo": str(exc)}) from exc
        attrs["owner"] = owner
        attrs["repo"] = repo
        return attrs


class GitHubConnectionStatusSerializer(serializers.ModelSerializer):
    class Meta:
        model = GitHubConnection
        fields = [
            "id",
            "owner",
            "repo",
            "token_last4",
            "last_synced_at",
            "last_sync_status",
            "last_sync_error",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields


class GitHubCommitSerializer(serializers.ModelSerializer):
    class Meta:
        model = GitHubCommit
        fields = [
            "id",
            "sha",
            "author_login",
            "author_name",
            "message_headline",
            "message_body",
            "committed_at",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields


class GitHubPullRequestSerializer(serializers.ModelSerializer):
    class Meta:
        model = GitHubPullRequest
        fields = [
            "id",
            "number",
            "title",
            "head_branch",
            "state",
            "created_at",
            "merged_at",
            "closed_at",
            "first_review_at",
            "updated_at",
        ]
        read_only_fields = fields


class GitHubWorkflowRunSerializer(serializers.ModelSerializer):
    class Meta:
        model = GitHubWorkflowRun
        fields = [
            "id",
            "run_id",
            "workflow_name",
            "status",
            "conclusion",
            "started_at",
            "ended_at",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields
