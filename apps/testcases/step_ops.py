"""功能用例的局部步骤编辑。预览和确认共用校验，只对显式变更写库。"""
from collections import defaultdict

from .models import TestCaseStep
from .steps import validate_step_payload


def _step_text(payload, original):
    """只清洗传入的字段，避免局部编辑改动原有文本或把空行当成删除。"""
    if not isinstance(payload, dict) or not payload or set(payload) - {'action', 'expected'}:
        raise ValueError('step / changes 只能包含 action、expected，至少提供一项')
    values = {}
    for field, value in payload.items():
        if not isinstance(value, str):
            raise ValueError(f'{field} 必须是字符串，清空请传空字符串')
        values[field] = value.strip()
    merged = {**original, **values}
    if not merged.get('action', '').strip() and not merged.get('expected', '').strip():
        raise ValueError('操作和预期结果不能同时为空，删除步骤请使用 delete')
    errors = validate_step_payload([merged])
    if errors:
        raise ValueError('；'.join(errors))
    return values


def prepare_step_ops(ops, existing):
    """以原步骤 ID 定位；同一位置的多次插入按请求顺序排列。"""
    if not isinstance(ops, list) or not ops:
        raise ValueError('step_ops 必须是非空操作数组')
    original = {row['id']: row for row in existing}
    updates, deleted = {}, set()
    before, after = defaultdict(list), defaultdict(list)

    def target(step_id):
        if isinstance(step_id, bool) or not isinstance(step_id, int) or step_id <= 0:
            raise ValueError('步骤 ID 必须是正整数')
        if step_id not in original:
            raise ValueError(f'步骤 {step_id} 不存在或不属于当前用例')
        return step_id

    for op in ops:
        if not isinstance(op, dict) or op.get('op') not in ('insert', 'update', 'delete'):
            raise ValueError('操作 op 必须是 insert、update 或 delete')
        kind = op['op']
        if kind == 'insert':
            if set(op) - {'op', 'step', 'before_step_id', 'after_step_id'}:
                raise ValueError('insert 操作含未知字段')
            if 'before_step_id' in op and 'after_step_id' in op:
                raise ValueError('before_step_id 与 after_step_id 不能同时传入')
            values = _step_text(op.get('step'), {})
            if 'before_step_id' in op:
                before[target(op['before_step_id'])].append(values)
            else:
                anchor = target(op['after_step_id']) if 'after_step_id' in op else None
                after[anchor].append(values)
            continue

        allowed = {'op', 'step_id', 'changes'} if kind == 'update' else {'op', 'step_id'}
        if set(op) - allowed:
            raise ValueError(f'{kind} 操作含未知字段')
        step_id = target(op.get('step_id'))
        if step_id in updates or step_id in deleted:
            raise ValueError(f'步骤 {step_id} 不能重复修改或删除')
        if kind == 'delete':
            deleted.add(step_id)
        else:
            updates[step_id] = _step_text(op.get('changes'), original[step_id])
    if deleted.intersection(before) or deleted.intersection(after):
        raise ValueError('不能以本批次待删除的步骤作为插入位置')

    # 纯文本修改保留原序号（包括不连续的序号），增删时按最终展示顺序重排。
    reorder = bool(before or after or deleted)
    planned = []
    for step_id in original:
        if step_id not in deleted:
            planned.extend(before.get(step_id, ()))
            planned.append({'id': step_id, **updates.get(step_id, {})})
            planned.extend(after.get(step_id, ()))
    planned.extend(after.get(None, ()))

    changes = []
    for index, item in enumerate(planned):
        if 'id' not in item:
            changes.append({'op': 'insert', 'after': {'sort_order': index, 'action': '', 'expected': '', **item}})
            continue
        step_id = item.pop('id')
        if reorder:
            item['sort_order'] = index
        old = original[step_id]
        diff = {key: value for key, value in item.items() if old[key] != value}
        if diff:
            changes.append({'op': 'update', 'step_id': step_id,
                            'before': {key: old[key] for key in diff}, 'after': diff})
    changes.extend({'op': 'delete', 'step_id': key, 'before': original[key]} for key in sorted(deleted))
    return changes


def save_step_changes(testcase, changes):
    """调用方在同一事务内锁定用例和步骤后，按差异保存，保留步骤主键和执行结果。"""
    created, updated, deleted = [], [], []
    batches = defaultdict(list)
    for change in changes:
        if change['op'] == 'insert':
            # MySQL 批量新增无法回填自增主键，逐条创建以便返回准确的 ID。
            created.append(testcase.step_details.create(**change['after']).pk)
        elif change['op'] == 'delete':
            deleted.append(change['step_id'])
        else:
            values = change['after']
            batches[tuple(sorted(values))].append(TestCaseStep(pk=change['step_id'], **values))
            updated.append(change['step_id'])

    # 按字段分组，重排时只更新序号。删除统计不计入级联删除的执行结果。
    for fields, rows in batches.items():
        testcase.step_details.bulk_update(rows, fields, batch_size=500)
    if deleted:
        testcase.step_details.filter(pk__in=deleted).delete()
    return {'created': created, 'updated': updated, 'deleted': deleted}
