from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('ui_automation', '0011_read_clipboard'),
    ]

    operations = [
        migrations.AddField(
            model_name='testcaseexecution',
            name='heartbeat_at',
            field=models.DateTimeField(blank=True, null=True, verbose_name='单用例执行心跳'),
        ),
        migrations.AlterField(
            model_name='testcaseexecution',
            name='status',
            field=models.CharField(
                choices=[
                    ('pending', '待执行'),
                    ('running', '执行中'),
                    ('stopping', '停止中'),
                    ('aborted', '已中止'),
                    ('passed', '通过'),
                    ('failed', '失败'),
                    ('skipped', '跳过'),
                    ('error', '错误'),
                ],
                default='pending',
                max_length=20,
                verbose_name='执行状态',
            ),
        ),
    ]
