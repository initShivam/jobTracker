from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("applications", "0007_resumeanalysis_source_profile"),
    ]

    operations = [
        migrations.AddField(
            model_name="resumeanalysis",
            name="score_confidence",
            field=models.DecimalField(
                blank=True,
                decimal_places=2,
                max_digits=5,
                null=True,
            ),
        ),
        migrations.AddField(
            model_name="resumeanalysis",
            name="score_status",
            field=models.CharField(
                default="insufficient_information",
                max_length=32,
            ),
        ),
    ]
