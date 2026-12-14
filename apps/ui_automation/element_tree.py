"""元素树移动：真实页面内混排子页面和元素，根页面与未关联元素分别排序。"""

import re

from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework.exceptions import ValidationError

from .case_tree import lock_tree_project
from .models import Element, ElementGroup


def _resolve(project_id, key):
    match = re.fullmatch(r'(group|element):([1-9][0-9]{0,18})', str(key))
    if not match or int(match[2]) > 2**63 - 1:
        raise ValidationError({'detail': '无效的树节点标识'})
    model = ElementGroup if match[1] == 'group' else Element
    return get_object_or_404(model.objects.select_for_update(), project_id=project_id, pk=int(match[2]))


def _parent_id(node):
    return node.parent_group_id if isinstance(node, ElementGroup) else node.group_id


def _siblings(project_id, parent_id, is_group):
    # 与树查询使用相同的平局规则；parent_id 为空时两种节点在界面上并不同级。
    rows = []
    if parent_id is not None or is_group:
        rows.extend(ElementGroup.objects.select_for_update().filter(
            project_id=project_id, parent_group_id=parent_id,
        ).only('id', 'order').order_by('order', 'name', 'id'))
    if parent_id is not None or not is_group:
        rows.extend(Element.objects.select_for_update().filter(
            project_id=project_id, group_id=parent_id,
        ).only('id', 'order').order_by('order', 'page', 'id'))
    return sorted(rows, key=lambda row: row.order)


def _write_order(rows):
    changed = {ElementGroup: [], Element: []}
    for index, row in enumerate(rows):
        if row.order != index:
            row.order = index
            changed[type(row)].append(row)
    for model, nodes in changed.items():
        model.objects.bulk_update(nodes, ['order'])


def _validate_parent(source, parent_id):
    """从目标位置向上检查，前后插入也不得把页面放进自己的子树。"""
    groups = ElementGroup.objects.filter(project_id=source.project_id)
    is_group = isinstance(source, ElementGroup)
    seen = {source.pk} if is_group else set()
    current_id = parent_id
    page = ''
    while current_id is not None:
        if current_id in seen:
            raise ValidationError({'detail': '不能将页面移入自身或子页面，目标页面也不能存在循环关系'})
        seen.add(current_id)
        group = groups.select_for_update().filter(pk=current_id).only('name', 'parent_group_id').first()
        if group is None:
            raise ValidationError({'detail': '目标页面不存在或不属于当前项目'})
        if current_id == parent_id:
            page = group.name
        current_id = group.parent_group_id
    if is_group and source.parent_group_id != parent_id and groups.filter(
        parent_group_id=parent_id, name=source.name,
    ).exists():
        raise ValidationError({'detail': '目标位置已存在同名页面'})
    return page


@transaction.atomic
def move_node(project_id, payload):
    """与用例树共用项目锁及相对落点协议，只写源节点归属及受影响的同级序号。"""
    position = payload.get('position')
    if position not in ('before', 'after', 'inner') or 'target' not in payload:
        raise ValidationError({'detail': '无效的放置方式'})
    lock_tree_project(project_id)
    source = _resolve(project_id, payload.get('source'))
    is_group = isinstance(source, ElementGroup)
    target_key = payload['target']
    if target_key == 'group:unassigned':
        if is_group or position != 'inner':
            raise ValidationError({'detail': '未关联页面只能接收元素'})
        target_key = None
    target = _resolve(project_id, target_key) if target_key is not None else None
    if source == target:
        raise ValidationError({'detail': '不能将节点拖到自身'})
    if position == 'inner':
        if target is not None and not isinstance(target, ElementGroup):
            raise ValidationError({'detail': '元素不能包含子节点'})
        parent_id = target.pk if target else None
    else:
        if target is None:
            raise ValidationError({'detail': '前后排序必须指定目标节点'})
        parent_id = _parent_id(target)
        if parent_id is None and is_group != isinstance(target, ElementGroup):
            raise ValidationError({'detail': '根页面与未关联元素不能混排'})

    page = _validate_parent(source, parent_id)
    old_parent = _parent_id(source)
    destination = [row for row in _siblings(project_id, parent_id, is_group) if row != source]
    index = len(destination)
    if position != 'inner':
        index = destination.index(target) + (position == 'after')
    destination.insert(index, source)
    if old_parent != parent_id:
        if is_group:
            source.parent_group_id = parent_id
            source.save(update_fields=['parent_group', 'updated_at'])
        else:
            # 仅跨组时同步页面名，纯排序不改写历史未关联元素的 page 文本。
            source.group_id = parent_id
            source.page = page
            source.save(update_fields=['group', 'page', 'updated_at'])
        _write_order(_siblings(project_id, old_parent, is_group))
    _write_order(destination)
    return source, parent_id
