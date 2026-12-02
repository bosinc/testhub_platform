"""Add metadata for the two supported HTTP script stages."""

import hashlib
import json

from django.db import migrations, models
import apps.api_testing.models


def _content_hash(request):
    payload = json.dumps(request, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()


def remove_pre_send_from_steps(apps, schema_editor):
    step_model = apps.get_model('api_testing', 'ScenarioStep')
    steps = step_model.objects.using(schema_editor.connection.alias).filter(
        type='http', config__request__scripts__has_key='pre_send',
    ).order_by().values_list('pk', 'config')
    for pk, config in steps.iterator(chunk_size=500):
        request = config['request']
        source_meta = config.get('source_meta')
        # Keep snapshots that matched their source in sync without masking local edits.
        matches_source = isinstance(source_meta, dict) and source_meta.get('content_hash') == _content_hash(request)
        request['scripts'].pop('pre_send')
        if matches_source:
            source_meta['content_hash'] = _content_hash(request)
        steps.filter(pk=pk).update(config=config)


class Migration(migrations.Migration):
    dependencies = [('api_testing', '0009_database_connection')]
    operations = [
        migrations.AddField('apirequest', 'script_language', models.CharField(default='python', max_length=20, verbose_name='脚本语言')),
        migrations.AddField(
            model_name='apirequest',
            name='scripts',
            field=models.JSONField(
                default=apps.api_testing.models.default_request_scripts,
                verbose_name='前后置脚本'),
        ),
        migrations.AddField('requesthistory', 'execution_details', models.JSONField(blank=True, default=dict, verbose_name='执行阶段详情')),
        migrations.RunPython(remove_pre_send_from_steps, migrations.RunPython.noop),
        migrations.RemoveField(model_name='apirequest', name='pre_request_script'),
        migrations.RemoveField(model_name='apirequest', name='post_request_script'),
    ]
