"""UI 步骤写入服务：完整列表按 ID 同步，局部编辑使用显式操作。

调用方在同一事务中锁定用例行后读取、校验和保存，REST 与 MCP 共用此处规则。
"""
from copy import deepcopy

from django.db import transaction
from rest_framework.exceptions import ValidationError

from .models import Element, StorageState, TestCase, TestCaseStep


STEP_FIELDS = (
    'action_type', 'element_id', 'input_value', 'action_params', 'wait_time',
    'assert_type', 'assert_value', 'description',
)


def step_data(step):
    """返回可回传的步骤数据；序号由最终数组顺序决定。"""
    return {'id': step.id, 'step_number': step.step_number,
            **{field: deepcopy(getattr(step, field)) for field in STEP_FIELDS}}


def _step_id(value):
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValidationError('步骤 ID 必须是正整数')
    return value


def _normalize_step(project_id, data):
    """先合并旧值再调用本函数，避免局部修改被新步骤默认值覆盖。"""
    from .serializers import validate_test_case_step_data

    action = data.get('action_type')
    if not isinstance(action, str) or action not in dict(TestCaseStep.ACTION_TYPE_CHOICES):
        raise ValidationError('步骤 action_type 无效')
    result = {'action_type': action, 'element_id': data.get('element_id')}
    for field in ('input_value', 'assert_type', 'assert_value', 'description'):
        value = data.get(field, '')
        if not isinstance(value, str):
            raise ValidationError(f'步骤 {field} 必须是字符串，清空请传空字符串')
        result[field] = value
    if result['assert_type'] and result['assert_type'] not in dict(TestCaseStep.ASSERT_TYPE_CHOICES):
        raise ValidationError('步骤 assert_type 无效')
    wait_time = data.get('wait_time', 1000)
    if isinstance(wait_time, bool) or not isinstance(wait_time, int) or not 0 <= wait_time <= 2147483647:
        raise ValidationError('步骤 wait_time 必须是非负整数（毫秒）')
    result['wait_time'] = wait_time
    params = data.get('action_params', {})
    if not isinstance(params, dict):
        raise ValidationError('步骤 action_params 必须是对象')
    result['action_params'] = deepcopy(params)

    element = None
    if result['element_id'] is not None:
        element_id = _step_id(result['element_id'])
        element = Element.objects.filter(pk=element_id, project_id=project_id).first()
        if element is None:
            raise ValidationError(f'目标元素 {element_id} 不存在或不属于当前项目')
    validate_test_case_step_data(
        action_type=action, element=element, project_id=project_id,
        input_value=result['input_value'], assert_type=result['assert_type'],
        assert_value=result['assert_value'], action_params=params,
    )
    # 保存覆盖和切换登录态均不能引用其他项目的资源。
    if action == 'storageState' and (
        params.get('operation') == 'switch'
        or (params.get('operation') == 'save' and params.get('mode') == 'overwrite')
    ):
        state_id = _step_id(params.get('storage_state_id'))
        if not StorageState.objects.filter(pk=state_id, project_id=project_id).exists():
            raise ValidationError('登录态不存在或不属于当前项目')
    return result


def prepare_steps(project_id, steps, existing=()):
    """完整列表：带 ID 更新、不带 ID 新增，未提交的旧步骤删除。"""
    if not isinstance(steps, list):
        raise ValidationError('steps 必须是数组，清空请传 []')
    by_id = {step.id: step for step in existing}
    seen, prepared = set(), []
    for index, raw in enumerate(steps, 1):
        if not isinstance(raw, dict):
            raise ValidationError(f'步骤 {index} 必须是对象')
        step_id = raw.get('id')
        base = {}
        if step_id is not None:
            _step_id(step_id)
            if step_id in seen:
                raise ValidationError(f'步骤 ID {step_id} 重复')
            if step_id not in by_id:
                raise ValidationError(f'步骤 {step_id} 不存在或不属于当前用例')
            seen.add(step_id)
            base = step_data(by_id[step_id])
        base.update({field: raw[field] for field in STEP_FIELDS if field in raw})
        prepared.append({'id': step_id, 'step_number': index,
                         **_normalize_step(project_id, base)})
    return prepared


def prepare_step_ops(project_id, ops, existing):
    """计算显式增删改后的完整列表，校验阶段不写入数据库。"""
    if not isinstance(ops, list) or not ops:
        raise ValidationError('step_ops 必须是非空操作数组')
    original = {step.id: step_data(step) for step in existing}
    touched, deleted, anchors = set(), set(), set()
    for op in ops:
        if not isinstance(op, dict) or op.get('op') not in {'insert', 'update', 'delete'}:
            raise ValidationError('操作 op 必须是 insert、update 或 delete')
        kind = op['op']
        allowed = {'op', 'step', 'before_step_id', 'after_step_id'} if kind == 'insert' else {'op', 'step_id'}
        if kind == 'update':
            allowed.add('changes')
        if set(op) - allowed:
            raise ValidationError(f'{kind} 操作含未知字段: {", ".join(sorted(set(op) - allowed))}')
        if kind in {'update', 'delete'}:
            target = _step_id(op.get('step_id'))
            if target not in original:
                raise ValidationError(f'步骤 {target} 不存在或不属于当前用例')
            if target in touched:
                raise ValidationError(f'步骤 {target} 不能在同一批操作中重复修改或删除')
            touched.add(target)
            if kind == 'delete':
                deleted.add(target)
        if kind == 'insert':
            if 'before_step_id' in op and 'after_step_id' in op:
                raise ValidationError('before_step_id 与 after_step_id 不能同时传入')
            for key in ('before_step_id', 'after_step_id'):
                if key in op:
                    anchor = _step_id(op[key])
                    if anchor not in original:
                        raise ValidationError(f'定位步骤 {anchor} 不存在或不属于当前用例')
                    anchors.add(anchor)
        if kind != 'delete':
            payload = op.get('step' if kind == 'insert' else 'changes')
            if not isinstance(payload, dict) or not payload:
                raise ValidationError('step / changes 必须是非空对象')
            if set(payload) - set(STEP_FIELDS):
                raise ValidationError('step / changes 只能包含可编辑步骤字段，不能修改 ID 或序号')
    if anchors & deleted:
        raise ValidationError('不能以本批次待删除的步骤作为插入位置')

    planned = list(original.values())
    after_tails = {}
    for op in ops:
        kind = op['op']
        if kind == 'update':
            # action_params 按整个对象替换，不进行隐式深层合并。
            original[op['step_id']].update(deepcopy(op['changes']))
        elif kind == 'delete':
            planned.remove(original[op['step_id']])
        else:
            inserted = deepcopy(op['step'])
            if 'before_step_id' in op:
                position = planned.index(original[op['before_step_id']])
            elif 'after_step_id' in op:
                anchor = op['after_step_id']
                tail = after_tails.get(anchor, original[anchor])
                position = next(i for i, item in enumerate(planned) if item is tail) + 1
                after_tails[anchor] = inserted
            else:
                position = len(planned)
            planned.insert(position, inserted)
    return prepare_steps(project_id, planned, existing)


def describe_step_changes(existing, prepared):
    """供预览及执行结果使用，显式记录新建、修改、删除与重排。"""
    old = {step.id: step_data(step) for step in existing}
    kept = {item['id'] for item in prepared if item['id'] is not None}
    changes = []
    for item in prepared:
        if item['id'] is None:
            changes.append({'op': 'insert', 'after': item})
        else:
            fields = [key for key in (*STEP_FIELDS, 'step_number') if old[item['id']][key] != item[key]]
            if fields:
                changes.append({'op': 'update', 'step_id': item['id'],
                                'before': {key: old[item['id']][key] for key in fields},
                                'after': {key: item[key] for key in fields}})
    changes.extend({'op': 'delete', 'step_id': key, 'before': value}
                   for key, value in old.items() if key not in kept)
    return changes


@transaction.atomic
def save_steps(case, prepared):
    """持久化已校验的最终列表；保留 ID，重排时避开步骤序号唯一约束。"""
    TestCase.objects.select_for_update().get(pk=case.pk)
    existing = {step.id: step for step in TestCaseStep.objects.filter(test_case=case)}
    kept = {item['id'] for item in prepared if item['id'] is not None}
    if not kept <= set(existing):
        raise ValidationError('步骤已不存在，请重新获取用例详情')
    deleted = sorted(set(existing) - kept)
    changes = describe_step_changes(existing.values(), prepared)
    updated = [item['step_id'] for item in changes if item['op'] == 'update']
    if deleted:
        case.steps.filter(id__in=deleted).delete()
    # 所有需移动的旧步骤先放入不相交的正整数区间，再写入连续序号。
    moving = [item for item in prepared if item['id'] is not None
              and existing[item['id']].step_number != item['step_number']]
    offset = max([len(prepared), *(step.step_number for step in existing.values())], default=0) + 1
    for index, item in enumerate(moving):
        case.steps.filter(pk=item['id']).update(step_number=offset + index)
    created = []
    for item in prepared:
        values = {field: item[field] for field in (*STEP_FIELDS, 'step_number')}
        if item['id'] is None:
            step = TestCaseStep.objects.create(test_case=case, **values)
            created.append(step.id)
        elif item['id'] in updated:
            case.steps.filter(pk=item['id']).update(**values)
    # 清除详情视图可能已有的预取结果，响应必须返回本次保存后的步骤。
    getattr(case, '_prefetched_objects_cache', {}).pop('steps', None)
    return {'created': created, 'updated': updated, 'deleted': deleted}
