from django.db import migrations, models


def initialize_studied_notes(apps, schema_editor):
    Note = apps.get_model("learning", "Note")
    Note.objects.using(schema_editor.connection.alias).filter(
        last_studied_date__isnull=False,
    ).update(study_count=1)


class Migration(migrations.Migration):
    dependencies = [("learning", "0017_studentknowledge_last_correct_review")]

    operations = [
        migrations.AddField(
            model_name="note",
            name="study_count",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.RunPython(initialize_studied_notes, migrations.RunPython.noop),
    ]
