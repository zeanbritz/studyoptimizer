from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("dashboard", "0011_studyprofile_review_tour_completed")]

    operations = [
        migrations.AddField(
            model_name="dailyreviewplan",
            name="study_targets",
            field=models.JSONField(blank=True, default=dict),
        ),
    ]
