"""测试计划的可见范围、执行用例查询、详情预取与写入逻辑。

REST 视图（TestPlanViewSet）与 MCP 工具共用本模块：
计划的创建、更新、执行记录同步和结果写入只在这里实现一份。
"""
import hashlib
import json

from django.db import transaction
from django.db.models import Case, Count, IntegerField, Prefetch, Q, Value, When
from django.utils import timezone

from apps.projects.models import Project
from apps.testcases.models import TestCase, TestCaseAutomationLink, TestCaseModule
from apps.versions.models import Version
from .models import TestPlan, TestRun, TestRunCase, TestRunCaseHistory, TestRunCaseStepResult, build_run_progress

#: 「未传该参数」的占位：区别于显式传 None（清空）
UNSET = object()


def accessible_test_plans(user):
    """用户可见的测试计划：本人创建、被指派，或关联项目里有本人。"""
    projects = Project.objects.filter(Q(owner=user) | Q(members=user))
    return TestPlan.objects.filter(
        Q(creator=user) | Q(assignees=user) | Q(projects__in=projects)
    ).distinct()


class ExecutionResultError(ValueError):
    """执行结果参数、权限或预览版本校验失败。"""


def accessible_run_cases(user):
    """创建者/指派人可操作整个计划，项目成员只可操作自己项目的执行用例。"""
    projects = Project.objects.filter(Q(owner=user) | Q(members=user))
    return TestRunCase.objects.filter(
        test_run__test_plan__in=accessible_test_plans(user),
    ).filter(
        Q(test_run__test_plan__creator=user)
        | Q(test_run__test_plan__assignees=user)
        | Q(test_run__project__in=projects)
    ).distinct()


def validate_result_updates(results, *, allow_assignment_only=False):
    """校验部分更新；不接受重复 ID、未知字段或 null，空字符串表示清空文本。"""
    if not isinstance(results, list) or not results:
        raise ExecutionResultError('results 必须是非空数组')
    seen = set()
    allowed = {'run_case_id', 'status', 'actual_result', 'comments', 'step_results'}
    for item in results:
        if not isinstance(item, dict) or set(item) - allowed:
            raise ExecutionResultError('results 每项只支持 run_case_id/status/actual_result/comments/step_results')
        case_id = item.get('run_case_id')
        if isinstance(case_id, bool) or not isinstance(case_id, int) or case_id <= 0:
            raise ExecutionResultError('run_case_id 必须是正整数')
        if case_id in seen:
            raise ExecutionResultError(f'run_case_id {case_id} 重复')
        seen.add(case_id)
        if len(item) == 1 and not allow_assignment_only:
            raise ExecutionResultError(f'执行用例 {case_id} 至少提供一个结果字段')
        if 'status' in item and (
                not isinstance(item['status'], str)
                or item['status'] not in dict(TestRunCase.STATUS_CHOICES)):
            raise ExecutionResultError('status 必须是 untested/passed/failed/blocked/skipped')
        for field in ('actual_result', 'comments'):
            if field in item and not isinstance(item[field], str):
                raise ExecutionResultError(f'{field} 必须是字符串，清空请传空字符串')
        if 'step_results' in item:
            validate_step_result_updates(item['step_results'])
            if not item['step_results'] and set(item) == {'run_case_id', 'step_results'} and not allow_assignment_only:
                raise ExecutionResultError('至少提供一条步骤结果或一个用例结果字段')
    return results


def validate_step_result_updates(updates):
    """步骤只做部分更新；未提交的步骤和字段保持原值。"""
    if not isinstance(updates, list):
        raise ExecutionResultError('step_results 必须是数组')
    seen = set()
    for item in updates:
        if not isinstance(item, dict) or set(item) - {'step_id', 'status', 'actual_result'}:
            raise ExecutionResultError('步骤结果只支持 step_id/status/actual_result')
        step_id = item.get('step_id')
        if isinstance(step_id, bool) or not isinstance(step_id, int) or step_id <= 0:
            raise ExecutionResultError('step_id 必须是正整数')
        if step_id in seen:
            raise ExecutionResultError(f'step_id {step_id} 重复')
        seen.add(step_id)
        if len(item) == 1:
            raise ExecutionResultError(f'步骤 {step_id} 至少提供一个结果字段')
        if 'status' in item and (
                not isinstance(item['status'], str)
                or item['status'] not in dict(TestRunCase.STATUS_CHOICES)):
            raise ExecutionResultError('步骤状态必须是 untested/passed/failed/blocked/skipped')
        if 'actual_result' in item and not isinstance(item['actual_result'], str):
            raise ExecutionResultError('步骤 actual_result 必须是字符串')


def validate_step_result_targets(run_case, updates):
    """预览与实际保存共用归属校验；未测试仅用于初始化，不能重置已有结果。"""
    if not updates:
        return
    ids = {item['step_id'] for item in updates}
    allowed = set(run_case.testcase.step_details.filter(id__in=ids).values_list('id', flat=True))
    if ids - allowed:
        raise ExecutionResultError('步骤不存在或不属于当前执行用例')
    existing = dict(run_case.step_results.filter(step_id__in=ids).values_list('step_id', 'status'))
    for item in updates:
        if item.get('status') == 'untested' and existing.get(item['step_id'], 'untested') != 'untested':
            raise ExecutionResultError('已有步骤结果不能恢复为未测试')


def resolve_result_targets(user, results, *, plan_id=None, lock=False):
    """完整检查所有目标，禁止静默忽略不存在、越权或属于其他计划的 ID。"""
    if plan_id is not None:
        if isinstance(plan_id, bool) or not isinstance(plan_id, int) or plan_id <= 0:
            raise ExecutionResultError('plan_id 必须是正整数')
        if not accessible_test_plans(user).filter(pk=plan_id).exists():
            raise ExecutionResultError(f'测试计划 {plan_id} 不存在或无权限')
    ids = [item['run_case_id'] for item in results]
    # 权限过滤放入子查询，行锁只作用于执行用例；固定顺序避免批量操作反向加锁。
    queryset = TestRunCase.objects.filter(
        pk__in=accessible_run_cases(user).values('pk'), id__in=ids,
    ).order_by('pk')
    if plan_id is not None:
        queryset = queryset.filter(test_run_id__in=TestRun.objects.filter(
            test_plan_id=plan_id).values('pk'))
    if lock:
        queryset = queryset.select_for_update()
    targets = {row.id: row for row in queryset.prefetch_related('test_run', 'testcase')}
    missing = sorted(set(ids) - set(targets))
    if missing:
        raise ExecutionResultError(
            f'执行用例不存在、无权限或不属于指定计划: {", ".join(map(str, missing))}')
    return targets


def result_snapshot(run_case):
    """绑定预览时的内容和版本，兼顾未更新 updated_at 的旧写入路径。"""
    state = {name: getattr(run_case, name) for name in (
        'test_run_id', 'testcase_id', 'status', 'actual_result', 'comments',
        'executed_by_id', 'executed_at', 'updated_at',
    )}
    state.update(plan_id=run_case.test_run.test_plan_id,
                 project_id=run_case.test_run.project_id)
    raw = json.dumps(state, sort_keys=True, default=str, ensure_ascii=False)
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


@transaction.atomic
def update_run_case_results(*, user, results, plan_id=None, expected_snapshots=None,
                            assignee=UNSET):
    """REST/MCP 共用的结果写入：整批校验、加锁、记录历史，同事务提交。

    assignee 仅供 REST 既有批量指派功能使用；仅指派时不改执行时间、不写历史。
    更新结果时保留已有执行人，未指派时才使用操作发起人；显式指派优先。
    """
    validate_result_updates(results, allow_assignment_only=assignee is not UNSET)
    targets = resolve_result_targets(user, results, plan_id=plan_id, lock=True)
    if expected_snapshots is not None:
        current = {str(case_id): result_snapshot(row) for case_id, row in targets.items()}
        if current != expected_snapshots:
            raise ExecutionResultError('执行结果在预览后已发生变化，请重新预览后确认')

    # 所有步骤先校验再写入；父执行用例行锁串行化同一用例的保存，不引入版本校验。
    for item in results:
        validate_step_result_targets(targets[item['run_case_id']], item.get('step_results', []))

    now = timezone.now()
    for item in results:
        run_case = targets[item['run_case_id']]
        fields = set(item) - {'run_case_id', 'step_results'}
        for field in fields:
            setattr(run_case, field, item[field])
        step_updates = item.get('step_results', [])
        for step_result in step_updates:
            TestRunCaseStepResult.objects.update_or_create(
                run_case=run_case, step_id=step_result['step_id'],
                defaults={key: value for key, value in step_result.items() if key != 'step_id'},
            )
        if fields or step_updates:
            # 结果更新不覆盖已有指派；页面显式更改执行人时仍使用指定用户。
            if assignee is not UNSET:
                run_case.executed_by = assignee
            elif run_case.executed_by_id is None:
                run_case.executed_by = user
            run_case.executed_at = now
            # 单独保存步骤不制造用例历史；既有用例级历史仍只记录整体结果。
            if fields:
                TestRunCaseHistory.objects.create(
                    run_case=run_case, status=run_case.status,
                    actual_result=run_case.actual_result, comments=run_case.comments,
                    executed_by=run_case.executed_by, executed_at=now,
                )
            fields.update({'executed_by', 'executed_at'})
        elif assignee is not UNSET:
            run_case.executed_by = assignee
            fields.add('executed_by')
        run_case.save(update_fields=sorted(fields | {'updated_at'}))
    return [targets[item['run_case_id']] for item in results]


def filter_run_cases(queryset, params, *, include_module=True, project_id=None):
    """执行列表、全选 ID 和统计共用筛选条件。"""
    search = params.get('search', '').strip()
    if search:
        condition = Q(testcase__title__icontains=search)
        if search.isascii() and search.isdigit() and len(search) <= 19 and 0 < int(search) <= 9223372036854775807:
            condition |= Q(testcase_id=int(search))
        queryset = queryset.filter(condition)
    def multi_values(key):
        return [value for value in params.get(key, '').split(',') if value]

    statuses = multi_values('status')
    if statuses:
        queryset = queryset.filter(status__in=statuses)
    executors = multi_values('executor')
    if executors:
        queryset = queryset.filter(executed_by__username__in=executors)
    priorities = multi_values('priority')
    if priorities:
        queryset = queryset.filter(testcase__priority__in=priorities)
    automatability = set(multi_values('automatability')) & {'true', 'false'}
    # 同时勾选“是/否”等于不限制，只在只选一边时过滤。
    if len(automatability) == 1:
        queryset = queryset.filter(testcase__automatability='true' in automatability)
    module = params.get('module', '') if include_module else ''
    if module == 'none':
        queryset = queryset.filter(testcase__module__isnull=True)
    elif module:
        if not module.isdigit() or len(module) > 19 or int(module) > 9223372036854775807:
            return queryset.none()
        # 从完整项目目录确定后代，不能受当前搜索/分页裁剪影响。
        children = {}
        for mid, parent in TestCaseModule.objects.filter(project_id=project_id).values_list('id', 'parent_id'):
            children.setdefault(parent, []).append(mid)
        ids, pending = set(), [int(module)]
        while pending:
            mid = pending.pop()
            if mid not in ids:
                ids.add(mid)
                pending.extend(children.get(mid, []))
        queryset = queryset.filter(testcase__module_id__in=ids)
    return queryset


def order_run_cases(queryset, params):
    """列表和导航 ID 使用相同的排序，以用例 ID 和执行记录 ID 处理同值。"""
    ordering = params.get('ordering', 'id')
    field = ordering.lstrip('-')
    prefix = '-' if ordering.startswith('-') else ''
    ranks = {'priority': ('critical', 'high', 'medium', 'low'),
             'status': ('failed', 'blocked', 'skipped', 'untested', 'passed')}
    if field in ranks:
        source = 'testcase__priority' if field == 'priority' else 'status'
        queryset = queryset.annotate(_rank=Case(*[
            When(**{source: value}, then=Value(index)) for index, value in enumerate(ranks[field])
        ], default=Value(9), output_field=IntegerField()))
        return queryset.order_by(f'{prefix}_rank', 'testcase_id', 'id')
    if field == 'executed_at':
        return queryset.order_by(f'{prefix}executed_at', 'testcase_id', 'id')
    if field == 'executed_by':
        return queryset.order_by(f'{prefix}executed_by__username', 'testcase_id', 'id')
    return queryset.order_by(f'{prefix}testcase_id', 'id')


def run_case_list_summary(queryset):
    """同一次聚合统计全部匹配用例的执行进度和自动化覆盖。"""
    statuses = {status: Count('id', filter=Q(status=status)) for status, _ in TestRunCase.STATUS_CHOICES}
    # 独立子查询避免一条用例关联多个自动化记录时重复计数。
    counts = queryset.aggregate(
        matched_total=Count('id'),
        automatable_total=Count('id', filter=Q(testcase__automatability=True)),
        **{name: Count('id', filter=Q(testcase_id__in=TestCaseAutomationLink.objects.filter(
            case_type=kind).values('test_case_id'))) for name, kind in
           [('ui_linked', 'ui_test_case'), ('api_linked', 'api_scenario_case')]},
        **statuses,
    )
    progress = build_run_progress({status: counts.pop(status) for status in statuses}, counts.pop('matched_total'))
    total = counts['automatable_total']
    counts.update(ui_rate=round(counts['ui_linked'] / total * 100, 1) if total else 0,
                  api_rate=round(counts['api_linked'] / total * 100, 1) if total else 0)
    return {'progress': progress, 'automation_summary': counts}


def plan_overview_queryset():
    """首屏进度只需状态，避免为标题和进度加载全部用例正文。"""
    return TestPlan.objects.select_related('creator', 'version').prefetch_related(
        'assignees', Prefetch('test_runs', queryset=TestRun.objects.select_related(
            'project', 'assignee').prefetch_related(Prefetch(
                'run_cases', queryset=TestRunCase.objects.only('id', 'test_run_id', 'status')))))


def plan_detail_queryset():
    """计划详情的一次性预取链。"""
    return TestPlan.objects.select_related('creator', 'version').prefetch_related(
        # 不预取 projects：序列化器直接 values_list('id', 'name') 读 M2M，
        # 只取两列、不加载 Project 实例，避免把整个项目行拉回来
        'assignees',
        Prefetch(
            'test_runs',
            queryset=TestRun.objects.select_related('project', 'assignee').prefetch_related(
                Prefetch(
                    'run_cases',
                    queryset=TestRunCase.objects.select_related(
                        'testcase__module',
                        'testcase__author',
                        'testcase__assignee',
                        'testcase__project',  # 序列化 testcase.project_name 需要
                        'executed_by',
                    ).prefetch_related(
                        'testcase__step_details',
                        'testcase__automation_links',
                    ).order_by('testcase__id')
                )
            )
        ),
    )


def default_executor(test_plan, operator):
    """
    新增执行用例的默认执行人：计划恰好指派一人时取该人，否则取操作用户。
    """
    assignees = list(test_plan.assignees.order_by('id')[:2])
    return assignees[0] if len(assignees) == 1 else operator


def sync_test_runs(test_plan, project_ids, testcase_ids, *, operator, executor=None):
    """把计划的关联项目、执行记录与执行用例同步为给定集合。

    差量同步：仍在集合里的执行用例原样保留（含执行结果），
    只删除被移出的、新增缺少的；不属于关联项目的用例会被忽略。
    executor 仅作用于新增执行用例；未指定时沿用计划的默认执行人。
    operator 由调用入口传入，保证更新和关联用例时使用实际操作人。
    """
    if not project_ids:
        test_plan.projects.clear()
        test_plan.test_runs.all().delete()
        return

    valid_projects = list(Project.objects.filter(id__in=project_ids))
    valid_project_ids = [project.id for project in valid_projects]
    test_plan.projects.set(valid_project_ids)

    executor = executor if executor is not None else default_executor(test_plan, operator)

    testcase_queryset = TestCase.objects.filter(
        id__in=testcase_ids,
        project_id__in=valid_project_ids
    ).select_related('project')

    existing_runs = {test_run.project_id: test_run for test_run in test_plan.test_runs.all()}

    for project_id, test_run in list(existing_runs.items()):
        if project_id not in valid_project_ids:
            test_run.delete()
            existing_runs.pop(project_id, None)

    for project in valid_projects:
        test_run = existing_runs.get(project.id)
        if not test_run:
            test_run = TestRun.objects.create(
                name=f"{test_plan.name} - {project.name} Execution",
                test_plan=test_plan,
                project=project,
                version=test_plan.version,
                creator=test_plan.creator,
                assignee=test_plan.creator
            )
            existing_runs[project.id] = test_run
        else:
            test_run.name = f"{test_plan.name} - {project.name} Execution"
            test_run.version = test_plan.version
            test_run.save(update_fields=['name', 'version', 'updated_at'])

        run_testcases = [testcase for testcase in testcase_queryset if testcase.project_id == project.id]
        TestRunCase.objects.filter(test_run=test_run).exclude(
            testcase_id__in=[testcase.id for testcase in run_testcases]
        ).delete()

        existing_case_ids = set(
            TestRunCase.objects.filter(test_run=test_run).values_list('testcase_id', flat=True)
        )
        new_cases = [
            TestRunCase(
                test_run=test_run,
                testcase=testcase,
                priority=testcase.priority,
                executed_by=executor,
            )
            for testcase in run_testcases
            if testcase.id not in existing_case_ids
        ]
        if new_cases:
            TestRunCase.objects.bulk_create(new_cases)

        test_run.testcases.set([testcase.id for testcase in run_testcases])


def _resolve_version(version_id):
    """按 ID 取版本；未传或不存在返回 None。"""
    if not version_id:
        return None
    return Version.objects.filter(id=version_id).first()


@transaction.atomic
def create_test_plan(*, creator, fields, version_id=None, assignee_ids=None,
                     project_ids=None, testcase_ids=None):
    """创建测试计划，并为每个关联项目生成执行记录与执行用例。

    fields 是 TestPlan 自身的普通字段（name / description / is_active 等）。
    整体在一个事务里：执行记录同步失败时不会留下半成品计划。
    """
    test_plan = TestPlan.objects.create(
        creator=creator, version=_resolve_version(version_id), **fields)

    # 「指派给」必须先于 sync_test_runs 落库，新增执行用例才能拿到默认执行人
    if assignee_ids:
        test_plan.assignees.set(assignee_ids)

    sync_test_runs(test_plan, project_ids or [], testcase_ids or [], operator=creator)
    return test_plan


@transaction.atomic
def update_test_plan(test_plan, *, operator, fields=None, version_id=UNSET, assignee_ids=None,
                     project_ids=None, testcase_ids=None, executor=None):
    """更新测试计划，只处理显式传入的部分（None / UNSET 表示该部分不改）。

    project_ids、testcase_ids 任一传入即同步执行记录，另一项沿用计划当前值。
    executor 是本次新增用例的执行人，不保存为计划配置、不覆盖已有用例。
    """
    for name, value in (fields or {}).items():
        setattr(test_plan, name, value)
    if version_id is not UNSET:
        test_plan.version = _resolve_version(version_id)
    test_plan.save()

    if assignee_ids is not None:
        # 先落「指派给」：sync_test_runs 要用它给新增用例设置默认执行人
        test_plan.assignees.set(assignee_ids)

    if project_ids is not None or testcase_ids is not None:
        if project_ids is None:
            project_ids = list(test_plan.projects.values_list('id', flat=True))
        if testcase_ids is None:
            testcase_ids = list(
                TestRunCase.objects.filter(test_run__test_plan=test_plan)
                .values_list('testcase_id', flat=True)
            )
        sync_test_runs(test_plan, project_ids, testcase_ids, operator=operator, executor=executor)
    return test_plan
