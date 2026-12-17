"""UI 用例的有序前置关系。写入方在同一事务内先锁项目，再锁用例。"""

from django.db.models import Exists, OuterRef
from rest_framework.exceptions import ValidationError

from .models import TestCase, TestCasePrerequisite, TestCaseStep


def prerequisite_ids(case):
    return list(case.prerequisite_links.values_list('prerequisite_case_id', flat=True))


def prerequisites(case):
    return list(TestCase.objects.filter(
        project_id=case.project_id, dependent_links__test_case=case,
    ).order_by('dependent_links__order').values('id', 'name'))


def dependents(case):
    return list(TestCase.objects.filter(
        project_id=case.project_id, prerequisite_links__prerequisite_case=case,
    ).order_by('id').values('id', 'name'))


def validate_prerequisites(case, data, prepared=None, *, lock=False):
    """预览和保存均校验最终状态；未保存的新用例也可用来预览。"""
    ids = data.get('prerequisite_case_ids', None)
    if 'prerequisite_case_ids' not in data:
        ids = prerequisite_ids(case) if case.pk else []
    if not isinstance(ids, list) or any(type(pk) is not int or pk <= 0 for pk in ids):
        raise ValidationError({'prerequisite_case_ids': '前置用例必须是正整数 ID 数组'})
    if len(ids) != len(set(ids)):
        raise ValidationError({'prerequisite_case_ids': '前置用例不能重复'})
    if case.pk in ids:
        raise ValidationError({'prerequisite_case_ids': '不能引用自身作为前置用例'})

    has_steps = bool(prepared) if prepared is not None else case.pk and case.steps.exists()
    referenced = case.pk and (ids or not has_steps) and case.dependent_links.exists()
    if not has_steps and (ids or referenced):
        raise ValidationError({'steps': '配置了前置或正被引用的用例必须保留至少一个步骤'})
    if not ids:
        return []
    if referenced:
        raise ValidationError({'prerequisite_case_ids': '当前用例正被引用，不能再配置前置用例'})

    # 访问权限以 UI 项目为边界，不返回其他项目的用例信息。
    candidates = TestCase.objects.filter(project_id=case.project_id, pk__in=ids).annotate(
        nested=Exists(TestCasePrerequisite.objects.filter(test_case_id=OuterRef('pk'))),
        has_steps=Exists(TestCaseStep.objects.filter(test_case_id=OuterRef('pk'))),
    ).order_by('pk')
    if lock:
        candidates = candidates.select_for_update()
    by_id = {item.pk: item for item in candidates}
    result = []
    for pk in ids:
        item = by_id.get(pk)
        if not item:
            raise ValidationError({'prerequisite_case_ids': f'前置用例 #{pk} 不存在或不属于当前项目'})
        if item.nested:
            raise ValidationError({'prerequisite_case_ids': f'「{item.name}」已有前置用例，不能嵌套引用'})
        if not item.has_steps:
            raise ValidationError({'prerequisite_case_ids': f'前置用例「{item.name}」没有步骤'})
        result.append({'id': pk, 'name': item.name})
    return result


def save_prerequisites(case, data, prepared=None):
    items = validate_prerequisites(case, data, prepared, lock=True)
    if 'prerequisite_case_ids' not in data or [item['id'] for item in items] == prerequisite_ids(case):
        return False
    # 整体替换，避免交换顺序时临时撞上唯一约束。
    case.prerequisite_links.all().delete()
    TestCasePrerequisite.objects.bulk_create([
        TestCasePrerequisite(test_case=case, prerequisite_case_id=item['id'], order=index)
        for index, item in enumerate(items, 1)
    ])
    return True
