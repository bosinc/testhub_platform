from collections import defaultdict

from django.db import migrations, models


def initialize_tree_order(apps, schema_editor):
    """保留升级前目录在前、用例在后且各自按名称排序的展示结果。"""
    Folder = apps.get_model('ui_automation', 'TestCaseFolder')
    Case = apps.get_model('ui_automation', 'TestCase')
    Project = apps.get_model('ui_automation', 'UiProject')
    alias = schema_editor.connection.alias
    for project_id in Project.objects.using(alias).values_list('pk', flat=True).iterator():
        counters = defaultdict(int)
        for model, parent_field in ((Folder, 'parent_id'), (Case, 'folder_id')):
            batch = []
            for node in model.objects.using(alias).filter(project_id=project_id).order_by('name', 'id').iterator():
                parent = getattr(node, parent_field)
                node.sort_order = counters[parent]
                counters[parent] += 1
                batch.append(node)
                if len(batch) == 500:
                    model.objects.using(alias).bulk_update(batch, ['sort_order'], batch_size=500)
                    batch = []
            model.objects.using(alias).bulk_update(batch, ['sort_order'], batch_size=500)


class Migration(migrations.Migration):
    dependencies = [('ui_automation', '0007_storagestate_note')]
    operations = [
        migrations.AddField(
            model_name='testcase', name='sort_order',
            field=models.PositiveIntegerField(default=0, verbose_name='树排序'),
        ),
        migrations.AddField(
            model_name='testcasefolder', name='sort_order',
            field=models.PositiveIntegerField(default=0, verbose_name='树排序'),
        ),
        migrations.RunPython(initialize_tree_order, migrations.RunPython.noop),
    ]
