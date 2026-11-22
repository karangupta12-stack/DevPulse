from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("workspaces", "0009_backfill_task_tracking"),
    ]

    operations = [
        migrations.AlterField(
            model_name="task",
            name="number",
            field=models.PositiveIntegerField(editable=False),
        ),
        migrations.AddConstraint(
            model_name="task",
            constraint=models.UniqueConstraint(
                fields=("project", "number"),
                name="task_project_number_uniq",
            ),
        ),
        migrations.AddConstraint(
            model_name="task",
            constraint=models.CheckConstraint(
                condition=models.Q(("number__gte", 1)),
                name="task_number_positive",
            ),
        ),
    ]
