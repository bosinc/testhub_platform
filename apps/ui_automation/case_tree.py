"""用例树的混合排序与结构变更；所有写入口先锁项目，再锁节点。"""

import re

from django.db import transaction
from django.db.models import Max
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from .models import TestCase, TestCaseFolder, UiProject
from .prerequisites import dependents


def lock_tree_project(project_id):
    """项目行作为目录和用例两张表共用的锁，调用方必须处于事务内。"""
    return get_object_or_404(UiProject.objects.select_for_update(), pk=project_id)


def parent_id(node):
    return node.parent_id if isinstance(node, TestCaseFolder) else node.folder_id


def node_key(node):
    return f"{'folder' if isinstance(node, TestCaseFolder) else 'case'}:{node.pk}"


def siblings(project_id, folder_id):
    """仅加载直接子节点，排序相同时使用固定兜底规则。"""
    folders = TestCaseFolder.objects.filter(project_id=project_id, parent_id=folder_id).only(
        'id', 'name', 'sort_order', 'parent_id', 'project_id')
    cases = TestCase.objects.filter(project_id=project_id, folder_id=folder_id).only(
        'id', 'name', 'sort_order', 'folder_id', 'project_id')
    return sorted([*folders, *cases], key=lambda node: (
        node.sort_order, 0 if isinstance(node, TestCaseFolder) else 1, node.name, node.pk,
    ))


def write_order(nodes):
    """只批量写入发生变化的序号，不修改用例正文或步骤。"""
    folders, cases = [], []
    for index, node in enumerate(nodes):
        if node.sort_order != index:
            node.sort_order = index
            (folders if isinstance(node, TestCaseFolder) else cases).append(node)
    TestCaseFolder.objects.bulk_update(folders, ['sort_order'])
    TestCase.objects.bulk_update(cases, ['sort_order'])


def validate_destination(node, folder_id):
    """按当前数据库结构检查归属和环，兼容历史异常父子关系。"""
    current_id = folder_id
    seen = {node.pk} if isinstance(node, TestCaseFolder) and node.pk else set()
    while current_id is not None:
        if current_id in seen:
            raise ValidationError({'detail': '不能将目录移入自身或子目录，目标目录也不能存在循环关系'})
        seen.add(current_id)
        folder = TestCaseFolder.objects.filter(pk=current_id, project_id=node.project_id).values('parent_id').first()
        if folder is None:
            raise ValidationError({'detail': '目标目录不存在或不属于当前项目'})
        current_id = folder['parent_id']
    if isinstance(node, TestCaseFolder) and TestCaseFolder.objects.filter(
        project_id=node.project_id, parent_id=folder_id, name=node.name,
    ).exclude(pk=node.pk).exists():
        # 根目录的 parent=NULL 无法依赖 MySQL 唯一约束判重。
        raise ValidationError({'detail': '目标位置已存在同名目录'})


def prepare_new_node(node):
    """模型创建入口复用：普通新建、复制、脚本转换和 MCP 均追加到末尾。"""
    lock_tree_project(node.project_id)
    folder_id = parent_id(node)
    validate_destination(node, folder_id)
    maxima = [
        TestCaseFolder.objects.filter(project_id=node.project_id, parent_id=folder_id).aggregate(value=Max('sort_order'))['value'],
        TestCase.objects.filter(project_id=node.project_id, folder_id=folder_id).aggregate(value=Max('sort_order'))['value'],
    ]
    node.sort_order = max((value for value in maxima if value is not None), default=-1) + 1


def relocate_node(node, folder_id, target=None, position='inner'):
    """调用方持有项目锁；更新父节点并归一化源、目标位置的混合顺序。"""
    validate_destination(node, folder_id)
    old_parent_id = parent_id(node)
    key = node_key(node)
    destination = [item for item in siblings(node.project_id, folder_id) if node_key(item) != key]
    index = len(destination)
    if target is not None:
        index = next((i for i, item in enumerate(destination) if node_key(item) == node_key(target)), None)
        if index is None:
            raise ValidationError({'detail': '目标节点位置已变化，请刷新后重试'})
        index += position == 'after'
    field = 'parent_id' if isinstance(node, TestCaseFolder) else 'folder_id'
    setattr(node, field, folder_id)
    node.updated_at = timezone.now()
    changes = {field: folder_id, 'updated_at': node.updated_at}
    if isinstance(node, TestCaseFolder):
        # PATCH 可同时重命名和移动，单次更新避免旧名称在目标目录暂时触发唯一约束。
        changes['name'] = node.name
    type(node).objects.filter(pk=node.pk).update(**changes)
    destination.insert(index, node)
    write_order(destination)
    if old_parent_id != folder_id:
        write_order(siblings(node.project_id, old_parent_id))
    return node


def resolve_node(project_id, key):
    match = re.fullmatch(r'(folder|case):([1-9][0-9]{0,18})', str(key))
    if not match or int(match[2]) > 9223372036854775807:
        raise ValidationError({'detail': '无效的树节点标识'})
    model = TestCaseFolder if match[1] == 'folder' else TestCase
    return get_object_or_404(model.objects.select_for_update(), project_id=project_id, pk=int(match[2]))


@transaction.atomic
def move_node(project_id, source_key, target_key, position):
    lock_tree_project(project_id)
    if position not in ('before', 'after', 'inner'):
        raise ValidationError({'detail': '无效的放置方式'})
    source = resolve_node(project_id, source_key)
    target = resolve_node(project_id, target_key) if target_key is not None else None
    if target is not None and node_key(source) == node_key(target):
        raise ValidationError({'detail': '不能将节点拖到自身'})
    if position == 'inner':
        if target is not None and not isinstance(target, TestCaseFolder):
            raise ValidationError({'detail': '用例不能包含子节点'})
        return relocate_node(source, target.pk if target else None)
    if target is None:
        raise ValidationError({'detail': '前后排序必须指定目标节点'})
    return relocate_node(source, parent_id(target), target, position)


@transaction.atomic
def delete_node(node):
    """删除目录时保留全部后代用例，按原树遍历顺序追加到根目录。"""
    lock_tree_project(node.project_id)
    node = resolve_node(node.project_id, node_key(node))
    old_parent_id = parent_id(node)
    if isinstance(node, TestCaseFolder):
        folders = set()
        cases = []
        pending = [node]
        while pending:
            item = pending.pop()
            if isinstance(item, TestCaseFolder):
                if item.pk in folders:
                    continue
                folders.add(item.pk)
                pending.extend(reversed(siblings(node.project_id, item.pk)))
            else:
                cases.append(item)
        roots = [item for item in siblings(node.project_id, None) if node_key(item) != node_key(node)]
        TestCase.objects.filter(pk__in=[item.pk for item in cases]).update(folder=None, updated_at=timezone.now())
        node.delete()
        write_order([*roots, *cases])
    else:
        references = dependents(node)
        if references:
            names = '、'.join(f"{item['name']} (#{item['id']})" for item in references)
            raise ValidationError({'detail': f'请先解除以下主用例的前置引用：{names}', 'dependents': references})
        node.delete()
    write_order(siblings(node.project_id, old_parent_id))
