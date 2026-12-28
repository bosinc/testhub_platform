"""页面、MCP 和定时任务共用的单用例执行登记。"""
from django.db import transaction
from django.utils import timezone

from .models import TestCase, TestCaseExecution

ACTIVE_CASE_STATUSES = ('running', 'stopping')
CASE_STOP_MESSAGE = '用户手动终止执行'


class CaseExecutionBusy(ValueError):
    """同一用例已有单独执行在进行。"""


class CaseExecutionStopped(RuntimeError):
    """执行者收到停止请求，需要回收当前浏览器。"""


def active_standalone_cases():
    return TestCaseExecution.objects.filter(
        status__in=ACTIVE_CASE_STATUSES, test_suite__isnull=True, suite_execution__isnull=True,
    )


def _lock_available_case(case_id):
    # 即使还没有执行记录，也按用例行串行检查和登记。浏览器在事务提交后运行。
    TestCase.objects.select_for_update().only('pk').get(pk=case_id)
    if active_standalone_cases().filter(test_case_id=case_id).exists():
        raise CaseExecutionBusy('该用例正在执行，请等待结束后再运行')


@transaction.atomic
def create_running_case_execution(case, *, user, engine, browser, headless):
    _lock_available_case(case.pk)
    return TestCaseExecution.objects.create(
        test_case=case, project_id=case.project_id, created_by=user,
        execution_source='manual', status='running', started_at=timezone.now(),
        engine=engine, browser=browser, headless=headless,
    )


@transaction.atomic
def begin_pending_case_execution(execution):
    _lock_available_case(execution.test_case_id)
    # 定时用例排到执行时才占用名额，已结束的记录不能重新进入运行中。
    started_at = timezone.now()
    updated = TestCaseExecution.objects.filter(pk=execution.pk, status='pending').update(
        status='running', started_at=started_at,
    )
    if updated:
        execution.status = 'running'
        execution.started_at = started_at
    return bool(updated)


@transaction.atomic
def finish_case_execution(execution_id, *, status, error_message, **results):
    # 停止请求和正常完成争用同一行，浏览器回收前继续占用用例执行名额。
    current = TestCaseExecution.objects.select_for_update().filter(pk=execution_id).values(
        'status', 'started_at',
    ).first()
    if current is None or current['status'] not in ('pending', *ACTIVE_CASE_STATUSES):
        return None

    finished_at = timezone.now()
    if current['status'] == 'stopping':
        status, error_message = 'aborted', CASE_STOP_MESSAGE
        if current['started_at']:
            results['execution_time'] = (finished_at - current['started_at']).total_seconds()
    fields = {'status': status, 'error_message': error_message, 'finished_at': finished_at, **results}
    TestCaseExecution.objects.filter(pk=execution_id).update(**fields)
    return fields


def fail_case_execution(execution_id, message, *, logs=None):
    fields = {'execution_logs': logs} if logs is not None else {}
    finish_case_execution(execution_id, status='failed', error_message=message, **fields)
