import re

from django.core.exceptions import ValidationError
from django.db import transaction

from workspaces.models import Project, Task

from .models import GitHubCommit, GitHubPullRequest, TaskGitHubLink

TASK_REFERENCE_PATTERN = re.compile(r"(?<!\w)TASK-(\d{1,6})(?!\w)", re.IGNORECASE)


def parse_task_references(text: str | None) -> set[int]:
    if not text:
        return set()
    return {int(match.group(1)) for match in TASK_REFERENCE_PATTERN.finditer(text)}


def build_task_github_link(
    task: Task,
    *,
    commit: GitHubCommit | None = None,
    pull_request: GitHubPullRequest | None = None,
) -> TaskGitHubLink:
    if (commit is None) == (pull_request is None):
        raise ValidationError("Exactly one GitHub snapshot target is required.")
    snapshot = commit or pull_request
    if task.project_id != snapshot.project_id:
        raise ValidationError("Task and GitHub snapshot must belong to the same project.")
    if commit is not None:
        return TaskGitHubLink(task=task, commit=commit)
    return TaskGitHubLink(task=task, pull_request=pull_request)


def recompute_task_github_links(project: Project) -> int:
    tasks_by_number = {
        task.number: task
        for task in Task.objects.filter(project=project).only("id", "project_id", "number")
    }
    desired_links: list[TaskGitHubLink] = []

    commits = GitHubCommit.objects.filter(project=project).only(
        "id", "project_id", "message_headline", "message_body"
    )
    for commit in commits:
        references = parse_task_references(commit.message_headline)
        references.update(parse_task_references(commit.message_body))
        for number in references:
            task = tasks_by_number.get(number)
            if task is not None:
                desired_links.append(build_task_github_link(task, commit=commit))

    pull_requests = GitHubPullRequest.objects.filter(project=project).only(
        "id", "project_id", "title", "head_branch"
    )
    for pull_request in pull_requests:
        references = parse_task_references(pull_request.title)
        references.update(parse_task_references(pull_request.head_branch))
        for number in references:
            task = tasks_by_number.get(number)
            if task is not None:
                desired_links.append(
                    build_task_github_link(task, pull_request=pull_request)
                )

    with transaction.atomic():
        TaskGitHubLink.objects.filter(task__project=project).delete()
        if desired_links:
            TaskGitHubLink.objects.bulk_create(desired_links)

    return len(desired_links)
