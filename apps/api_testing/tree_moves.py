"""接口树和场景树使用同一套相对落点协议，目录和条目共用同级序号。"""

import re

from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework.exceptions import ValidationError

from .models import ApiCollection, ApiRequest, ScenarioCase, ScenarioCaseFolder
from .script_authorization import accessible_projects
from .utils import log_operation


@transaction.atomic
def move_tree_node(user, project_id, payload, *, scenario=False):
    # 先锁项目，再解析当前父级；两个用户同时移动时按数据库里的最新位置计算。
    get_object_or_404(accessible_projects(user).select_for_update(), pk=project_id)
    if scenario:
        folders = ScenarioCaseFolder.objects.filter(project_id=project_id)
        leaves = ScenarioCase.objects.filter(project_id=project_id)
        leaf_type, parent_field = 'scenarioCase', 'folder_id'
    else:
        folders = ApiCollection.objects.filter(project_id=project_id)
        leaves = ApiRequest.objects.in_projects([project_id])
        leaf_type, parent_field = 'request', 'collection_id'

    def resolve(key):
        match = re.fullmatch(r'(\w+):([1-9][0-9]{0,18})', str(key))
        if not match or match[1] not in ('folder', leaf_type) or int(match[2]) > 2**63 - 1:
            raise ValidationError({'detail': '无效的树节点标识'})
        rows = folders if match[1] == 'folder' else leaves
        return get_object_or_404(rows.select_for_update(), pk=int(match[2]))

    def siblings(parent):
        # 必须与前端建树的平局规则一致，目录和条目可以具有相同的数字 ID。
        rows = [
            *folders.filter(parent_id=parent).only('pk', 'order'),
            *leaves.filter(**{parent_field: parent}).only('pk', 'order'),
        ]
        return sorted(rows, key=lambda row: (row.order, not isinstance(row, folders.model), row.pk))

    updated_orders = {}

    def renumber(rows):
        changed = {folders.model: [], leaves.model: []}
        for index, row in enumerate(rows):
            if row.order != index:
                kind = 'folder' if isinstance(row, folders.model) else leaf_type
                updated_orders[f'{kind}:{row.pk}'] = index
                row.order = index
                changed[type(row)].append(row)
        for model, nodes in changed.items():
            model.objects.bulk_update(nodes, ['order'])

    if not isinstance(payload, dict):
        raise ValidationError({'detail': '无效的移动请求'})
    position = payload.get('position')
    if position not in ('before', 'after', 'inner') or 'target' not in payload:
        raise ValidationError({'detail': '无效的放置方式'})
    source = resolve(payload.get('source'))
    target = resolve(payload['target']) if payload['target'] is not None else None
    if source == target:
        raise ValidationError({'detail': '不能将节点拖到自身'})
    if position == 'inner':
        if target and not isinstance(target, folders.model):
            raise ValidationError({'detail': '只能移入目录'})
        parent = target.pk if target else None
    else:
        if not target:
            raise ValidationError({'detail': '前后排序必须指定目标节点'})
        parent = target.parent_id if isinstance(target, folders.model) else getattr(target, parent_field)

    field = parent_field
    if isinstance(source, folders.model):
        field = 'parent_id'
        ancestor = parent
        seen = {source.pk}
        while ancestor is not None:
            if ancestor in seen:
                raise ValidationError({'detail': '不能将目录移动到自身或子目录'})
            seen.add(ancestor)
            current = folders.filter(pk=ancestor).values_list('parent_id', flat=True)
            if not current.exists():
                raise ValidationError({'detail': '目标目录不存在或不属于当前项目'})
            ancestor = current.first()
        if scenario and folders.filter(parent_id=parent, name=source.name).exclude(pk=source.pk).exists():
            raise ValidationError({'detail': '目标位置已存在同名目录'})

    old_parent = getattr(source, field)
    destination = [row for row in siblings(parent) if row != source]
    index = len(destination) if position == 'inner' else destination.index(target) + (position == 'after')
    destination.insert(index, source)
    if old_parent != parent:
        setattr(source, field, parent)
        fields = [field, 'updated_at']
        if isinstance(source, ApiRequest):
            source.project_id = project_id
            fields.append('project')
        source.save(update_fields=fields)
    renumber(destination)
    if old_parent != parent:
        renumber(siblings(old_parent))
    if not scenario:
        log_operation(operation_type='edit', resource_type='collection' if isinstance(source, ApiCollection) else 'request',
                      resource_id=source.pk, resource_name=source.name, user=user, description=f'移动「{source.name}」')
    return {'key': payload['source'], 'parent': parent, 'sort_order': index, 'orders': updated_orders}
