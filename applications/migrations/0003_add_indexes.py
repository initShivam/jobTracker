# Generated manually for database optimization
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('applications', '0002_remove_jobrole_company_alter_jobapplication_company_and_more'),
    ]

    operations = [
        # Index on user for filtering by user (most common query)
        migrations.AddIndex(
            model_name='jobapplication',
            index=models.Index(fields=['user'], name='applications_user_idx'),
        ),
        # Index on status for filtering by status (dashboard)
        migrations.AddIndex(
            model_name='jobapplication',
            index=models.Index(fields=['status'], name='applications_status_idx'),
        ),
        # Index on employment_type for filtering
        migrations.AddIndex(
            model_name='jobapplication',
            index=models.Index(fields=['employment_type'], name='applications_employment_type_idx'),
        ),
        # Index on application_source for filtering
        migrations.AddIndex(
            model_name='jobapplication',
            index=models.Index(fields=['application_source'], name='applications_source_idx'),
        ),
        # Index on applied_date for sorting (also listed in Meta ordering)
        migrations.AddIndex(
            model_name='jobapplication',
            index=models.Index(fields=['-applied_date'], name='applications_applied_date_idx'),
        ),
        # Composite index for common query pattern: filter by user AND status
        migrations.AddIndex(
            model_name='jobapplication',
            index=models.Index(fields=['user', 'status'], name='applications_user_status_idx'),
        ),
        # Index on interview_date for upcoming interviews query
        migrations.AddIndex(
            model_name='jobapplication',
            index=models.Index(fields=['interview_date'], name='applications_interview_date_idx'),
        ),
    ]