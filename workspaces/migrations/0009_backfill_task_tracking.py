from django.db import migrations


def backfill_task_tracking(apps, schema_editor):
    """Backfill stable task numbers and approximate DONE completion times.

    Existing DONE tasks use updated_at because no completion timestamp existed.
    """
    Task = apps.get_model("workspaces", "Task")
    Project = apps.get_model("workspaces", "Project")
    database = schema_editor.connection.alias
    next_number_by_project = {}
    tasks_to_update = []

    tasks = (
        Task.objects.using(database)
        .order_by("project_id", "created_at", "id")
        .values_list("id", "project_id", "status", "updated_at")
        .iterator()
    )
    for task_id, project_id, status, updated_at in tasks:
        number = next_number_by_project.get(project_id, 0) + 1
        next_number_by_project[project_id] = number
        tasks_to_update.append(
            Task(
                id=task_id,
                number=number,
                completed_at=updated_at if status == "DONE" else None,
            )
        )
        if len(tasks_to_update) == 1000:
            Task.objects.using(database).bulk_update(
                tasks_to_update, ["number", "completed_at"]
            )
            tasks_to_update = []

    if tasks_to_update:
        Task.objects.using(database).bulk_update(
            tasks_to_update, ["number", "completed_at"]
        )

    for project_id, last_number in next_number_by_project.items():
        Project.objects.using(database).filter(pk=project_id).update(
            last_task_number=last_number
        )


def reverse_task_tracking(apps, schema_editor):
    Task = apps.get_model("workspaces", "Task")
    Project = apps.get_model("workspaces", "Project")
    database = schema_editor.connection.alias
    Task.objects.using(database).update(number=None, completed_at=None)
    Project.objects.using(database).update(last_task_number=0)


class Migration(migrations.Migration):

    dependencies = [
        ("workspaces", "0008_task_completion_tracking"),
    ]

    operations = [
        migrations.RunPython(backfill_task_tracking, reverse_task_tracking),
    ]
