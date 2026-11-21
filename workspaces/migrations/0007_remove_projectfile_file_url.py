from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("workspaces", "0006_projectfile"),
    ]

    operations = [
        migrations.RemoveField(
            model_name="projectfile",
            name="file_url",
        ),
    ]
