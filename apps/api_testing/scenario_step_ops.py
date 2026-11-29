"""Explicit scenario edits planned against the current tree, without writing it.

Callers hold the scenario row lock while planning and saving. The same planner
is used before issuing a confirmation token and when consuming that token.
"""
from collections import defaultdict
from copy import deepcopy
from uuid import uuid4

from rest_framework.exceptions import ValidationError

from .models import ScenarioStep
from .scenario_service import validate_only
from .step_registry import StepValidationError, canonical_uuid, get_step_type


EDITABLE_FIELDS = frozenset({'name', 'enabled', 'config', 'source_type', 'source_id'})
INSERT_FIELDS = EDITABLE_FIELDS | {'id', 'type'}


def _error(message):
    raise ValidationError({'step_ops': [message]})


def _uuid(value):
    try:
        return canonical_uuid(value)
    except StepValidationError as exc:
        _error(str(exc))


def normalize_step_ops(ops):
    """Allocate insert IDs once, so preview and confirmation refer to the same IDs."""
    if not isinstance(ops, list) or not ops:
        _error('step_ops 必须是非空操作数组')
    normalized = deepcopy(ops)
    for op in normalized:
        if not isinstance(op, dict) or not isinstance(op.get('op'), str) or op['op'] not in {'insert', 'update', 'delete'}:
            _error('op 必须是 insert、update 或 delete')
        kind = op['op']
        allowed = {'op', 'step', 'parent_id', 'before_step_id', 'after_step_id'} if kind == 'insert' else {'op', 'step_id'}
        if kind == 'update':
            allowed.add('changes')
        if set(op) - allowed:
            _error(f'{kind} 含未知操作字段')
        if kind != 'insert':
            op['step_id'] = _uuid(op.get('step_id'))
        else:
            if 'before_step_id' in op and 'after_step_id' in op:
                _error('before_step_id 与 after_step_id 不能同时传入')
            for key in ('parent_id', 'before_step_id', 'after_step_id'):
                if key in op and not (key == 'parent_id' and op[key] is None):
                    op[key] = _uuid(op[key])
        if kind == 'delete':
            continue
        key = 'step' if kind == 'insert' else 'changes'
        payload = op.get(key)
        if not isinstance(payload, dict) or not payload:
            _error(f'{key} 必须是非空对象')
        allowed_fields = INSERT_FIELDS if kind == 'insert' else EDITABLE_FIELDS
        if set(payload) - allowed_fields:
            _error(f'{key} 含不允许编辑的字段（ID、类型、父节点和序号不能通过 changes 修改）')
        if kind == 'insert':
            payload['id'] = _uuid(payload['id']) if 'id' in payload else str(uuid4())
            try:
                get_step_type(payload.get('type'))
            except StepValidationError as exc:
                _error(str(exc))
    return normalized


def _deletion_scope(nodes, root_id):
    """Deleting an If includes its Else; deleting an Else keeps its If."""
    removed = {root_id}
    while True:
        expanded = removed | {
            node['id'] for node in nodes
            if node['parent'] in removed
            or (node['type'] == 'else' and node['config']['if_step_id'] in removed)
        }
        if expanded == removed:
            return removed
        removed = expanded


def prepare_step_ops(scenario, ops, existing, *, user):
    """Merge explicit operations, then validate the final definition as a whole."""
    ops = normalize_step_ops(ops)
    original = {node['id']: deepcopy(node) for node in existing}
    touched, deleted, inserted_ids = set(), set(), set()
    requested_enabled = {}
    for op in ops:
        if op['op'] == 'insert':
            new_id = op['step']['id']
            if new_id in inserted_ids or new_id in original:
                _error(f'新增步骤 ID {new_id} 重复或已存在')
            inserted_ids.add(new_id)
            continue
        target = op['step_id']
        if target not in original:
            _error(f'步骤 {target} 不存在或不属于当前场景')
        if target in touched:
            _error(f'步骤 {target} 不能在同一批次重复修改或删除')
        touched.add(target)
        if op['op'] == 'delete':
            scope = _deletion_scope(existing, target)
            if scope & deleted:
                _error('删除范围重叠，请只提交父步骤或 If 的删除操作')
            deleted.update(scope)
        elif 'enabled' in op['changes']:
            requested_enabled[target] = op['changes']['enabled']
    if inserted_ids and ScenarioStep.objects.filter(pk__in=inserted_ids).exists():
        _error('新增步骤 ID 已存在，请使用新的 UUID')
    for op in ops:
        if op['op'] == 'update' and op['step_id'] in deleted:
            _error('不能修改本批次将被删除的步骤或其子步骤')

    # Existing siblings are kept in their current order; inserts never use
    # client-supplied numeric positions or silently fall back to another parent.
    siblings = defaultdict(list)
    for node in original.values():
        if node['id'] not in deleted:
            siblings[node['parent']].append(node)
    for children in siblings.values():
        children.sort(key=lambda node: (node['position'], node['id']))
    after_tails = {}
    for op in ops:
        if op['op'] == 'delete':
            continue
        if op['op'] == 'update':
            original[op['step_id']].update(deepcopy(op['changes']))
            continue
        anchor_id = op.get('before_step_id') or op.get('after_step_id')
        if anchor_id is not None:
            if anchor_id not in original or anchor_id in deleted:
                _error('插入定位步骤不存在、不属于当前场景或将在本批次被删除')
            parent = original[anchor_id]['parent']
            if 'parent_id' in op and op['parent_id'] != parent:
                _error('parent_id 必须与插入定位步骤的父节点一致')
        else:
            parent = op.get('parent_id')
        if parent is not None:
            if parent not in original or parent in deleted:
                _error('父步骤不存在、不属于当前场景或将在本批次被删除')
            if not get_step_type(original[parent]['type']).allows_children:
                _error('只能向容器步骤中插入子步骤')
        node = {'parent': parent, 'position': 0, **deepcopy(op['step'])}
        children = siblings[parent]
        if 'before_step_id' in op:
            position = children.index(original[anchor_id])
        elif 'after_step_id' in op:
            tail = after_tails.get(anchor_id, original[anchor_id])
            position = next(i for i, child in enumerate(children) if child is tail) + 1
            after_tails[anchor_id] = node
        else:
            position = len(children)
        children.insert(position, node)

    # If/Else form one enabled unit, matching the editor. Contradictory edits
    # fail rather than depending on the order of operations in the request.
    final = [node for children in siblings.values() for node in children]
    by_id = {node['id']: node for node in final}
    for node in final:
        if node['type'] != 'else':
            continue
        config = node.get('config')
        if_id = config.get('if_step_id') if isinstance(config, dict) else None
        condition = by_id.get(if_id) if isinstance(if_id, str) else None
        if condition is None:
            continue  # The definition validator reports an invalid pairing.
        values = [requested_enabled[key] for key in (node['id'], if_id) if key in requested_enabled]
        if values:
            if any(value != values[0] or type(value) is not bool for value in values):
                _error('If/Else 的 enabled 修改必须是相同的布尔值')
            node['enabled'] = condition['enabled'] = values[0]
    for children in siblings.values():
        for position, node in enumerate(children):
            node['position'] = position
    return validate_only(scenario, final, user=user)


def describe_step_changes(existing, prepared):
    """Return actual changes, including cascaded deletions and sibling reordering."""
    previous = {node['id']: node for node in existing}
    kept = {node['id'] for node in prepared}
    changes = []
    for node in prepared:
        step_id = node['id']
        if step_id not in previous:
            changes.append({'op': 'insert', 'step_id': step_id, 'after': node})
            continue
        # reference_id is assigned by persistence and cannot be edited.
        fields = [key for key in node if key not in {'id', 'reference_id'} and previous[step_id].get(key) != node[key]]
        if fields:
            changes.append({'op': 'update', 'step_id': step_id,
                            'before': {key: previous[step_id].get(key) for key in fields},
                            'after': {key: node[key] for key in fields}})
    changes.extend({'op': 'delete', 'step_id': key, 'before': node}
                   for key, node in previous.items() if key not in kept)
    return changes
