from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('api_testing', '0007_scheduled_task_scenario_case'),
    ]

    operations = [
        migrations.AddField(
            model_name='environment',
            name='extra_base_urls',
            field=models.JSONField(blank=True, default=list,
                                   help_text='形如 [{"name": "pay_host", "url": "https://pay.test.com"}]',
                                   verbose_name='其他前置URL'),
        ),
    ]
