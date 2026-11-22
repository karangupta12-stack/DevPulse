from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("workspaces", "0007_remove_projectfile_file_url"),
    ]

    operations = [
        migrations.AddField(
            model_name="task",
            name="number",
            field=models.PositiveIntegerField(editable=False, null=True),
        ),
        migrations.AddField(
            model_name="task",
            name="completed_at",
            field=models.DateTimeField(
                blank=True,
                editable=False,
                help_text=(
                    "For tasks already DONE when this field was added, this is "
                    "approximated from updated_at."
                ),
                null=True,
            ),
        ),
        migrations.AddField(
            model_name="project",
            name="last_task_number",
            field=models.PositiveIntegerField(default=0),
        ),
    ]
