"""在进入浏览器之前批量冻结用例、引用顺序、步骤和元素。"""

from collections import defaultdict
from copy import deepcopy

from django.db import transaction
from django.db.models import Exists, OuterRef

from .case_tree import lock_tree_project
from .models import Element, TestCase, TestCasePrerequisite, TestCaseStep


def _element_snapshot(element):
    """冻结元素定位信息，避免执行期间元素库修改影响已受理的用例。"""
    if not element:
        return None
    return {
        'id': element.id, 'name': element.name, 'locator_value': element.locator_value,
        'locator_strategy': element.locator_strategy.name if element.locator_strategy else 'css',
        'locator_options': element.locator_options or {},
    }


def _snapshot_step(step, condition_element=None):
    element = step.element
    action_params = deepcopy(step.action_params or {})
    condition = action_params.get('condition')
    if isinstance(condition, dict) and condition_element:
        action_params['condition'] = {
            **condition,
            'element': _element_snapshot(condition_element),
        }
    return {
        'id': step.id, 'action_type': step.action_type, 'description': step.description,
        'input_value': step.input_value, 'wait_time': step.wait_time,
        'assert_type': step.assert_type, 'assert_value': step.assert_value,
        'action_params': action_params,
        'element': _element_snapshot(element),
    }


@transaction.atomic
def _load_snapshot(project_id, root_ids):
    # 与保存共用项目锁。仅在读取快照时持锁，浏览器运行期间允许编辑。
    lock_tree_project(project_id)
    links = defaultdict(list)
    ids = set(root_ids)
    for root, target in TestCasePrerequisite.objects.filter(test_case_id__in=root_ids).order_by(
            'test_case_id', 'order').values_list('test_case_id', 'prerequisite_case_id'):
        links[root].append(target)
        ids.add(target)
    cases = TestCase.objects.filter(project_id=project_id, pk__in=ids).annotate(
        nested=Exists(TestCasePrerequisite.objects.filter(test_case_id=OuterRef('pk'))),
        referenced=Exists(TestCasePrerequisite.objects.filter(prerequisite_case_id=OuterRef('pk'))),
    ).only('id', 'name').in_bulk()
    snapshots = defaultdict(list)
    steps = list(TestCaseStep.objects.filter(test_case_id__in=cases.keys()).select_related(
        'element', 'element__locator_strategy').order_by('test_case_id', 'step_number')
    )
    condition_element_ids = {
        condition.get('element_id')
        for step in steps
        for condition in [(step.action_params or {}).get('condition') or {}]
        if isinstance(condition.get('element_id'), int) and condition.get('element_id') > 0
    }
    condition_elements = Element.objects.filter(
        project_id=project_id, pk__in=condition_element_ids
    ).select_related('locator_strategy').in_bulk()
    for step in steps:
        condition = (step.action_params or {}).get('condition') or {}
        condition_element = condition_elements.get(condition.get('element_id'))
        snapshots[step.test_case_id].append(_snapshot_step(step, condition_element))
    return links, cases, snapshots


def build_case_plans(project_id, roots, engine):
    """每条执行链独立编号和校验，公共前置不共享可变的运行时数据。"""
    roots = list(roots)
    links, cases, snapshots = _load_snapshot(project_id, [case.pk for case in roots])
    plans = []
    for root in roots:
        targets = links[root.pk]
        plan = {
            'id': root.pk, 'name': cases[root.pk].name if root.pk in cases else f'#{root.pk}',
            'project_id': project_id, 'steps': [], 'validation_error': '',
            'prerequisites': [{'id': pk, 'name': cases[pk].name if pk in cases else f'#{pk}'} for pk in targets],
        }
        plans.append(plan)
        if root.pk not in cases:
            plan['validation_error'] = '用例不存在或不属于当前项目'
            continue
        if targets and (cases[root.pk].referenced or len(targets) != len(set(targets))):
            plan['validation_error'] = '存在重复、循环或嵌套的前置引用'
            continue
        for pk in [*targets, root.pk]:
            if pk not in cases:
                plan['validation_error'] = f'前置用例 #{pk} 不存在或不属于当前项目'
                break
            if pk != root.pk and cases[pk].nested:
                plan['validation_error'] = f'前置用例「{cases[pk].name}」存在嵌套引用'
                break
            if not snapshots[pk]:
                plan['validation_error'] = f'用例「{cases[pk].name}」没有已保存的步骤，请先添加步骤并保存后再运行'
                break
            for step in snapshots[pk]:
                number = len(plan['steps']) + 1
                plan['steps'].append(dict(deepcopy(step), step_number=number, is_prerequisite=pk != root.pk))
                if engine == 'selenium' and not plan['validation_error']:
                    if step['action_type'] == 'storageState':
                        plan['validation_error'] = f'步骤 {number} 为登录态操作 (storageState)，必须使用 Playwright 执行'
                    elif step['action_type'] == 'readClipboard':
                        plan['validation_error'] = f'步骤 {number} 为读取剪贴板，必须使用 Playwright Chromium 执行'
    return plans


def build_case_plan(case, engine):
    return build_case_plans(case.project_id, [case], engine)[0]
