from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0002_profile_resume"),
        ("applications", "0006_alter_resumeanalysis_resume"),
    ]

    operations = [
        migrations.AddField(
            model_name="resumeanalysis",
            name="source_profile",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="resume_analyses",
                to="accounts.profile",
            ),
        ),
    ]
