"""Shared execution service for scheduled and manually triggered API tasks."""

import logging
import threading

from django.db import close_old_connections, connection, transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied

from .models import ApiRequest, ScenarioCase, ScheduledTask, TaskExecutionLog
from .task_notifications import send_task_notification
from .utils import execute_api_request, execute_scenario_case, execute_test_suite

logger = logging.getLogger(__name__)


def submit_scheduled_task(task, user):
    execution_log = TaskExecutionLog.objects.create(task=task, status='PENDING', executed_by=user)
    transaction.on_commit(lambda: start_scheduled_task(task, execution_log))
    return execution_log


def start_scheduled_task(task, execution_log):
    thread = threading.Thread(
        target=run_scheduled_task,
        args=(task.pk, execution_log.pk),
        name=f'api-scheduled-task-{execution_log.pk}',
        daemon=True,
    )
    thread.start()


def run_scheduled_task(task_id, log_id):
    try:
        _run_scheduled_task(task_id, log_id)
    finally:
        if not connection.in_atomic_block:
            close_old_connections()


def _run_scheduled_task(task_id, log_id):
    if not TaskExecutionLog.objects.filter(pk=log_id, task_id=task_id, status='PENDING').update(
        status='RUNNING', start_time=timezone.now(),
    ):
        return
    execution_log = TaskExecutionLog.objects.select_related('task', 'executed_by').get(pk=log_id)
    try:
        result = execute_scheduled_task(execution_log.task, execution_log.executed_by)
        succeeded = bool(isinstance(result, dict) and result.get('success'))
        error = '' if succeeded else str((result or {}).get('error') or '任务执行未通过')
    except Exception as exc:
        logger.exception('定时任务执行异常 task_id=%s', task_id)
        result, succeeded, error = None, False, str(exc)

    # Lock the task while updating counters so concurrent runs cannot lose increments.
    with transaction.atomic():
        task = ScheduledTask.objects.select_for_update().get(pk=task_id)
        execution_log.status = 'COMPLETED' if succeeded else 'FAILED'
        execution_log.end_time = timezone.now()
        execution_log.result = result or {}
        execution_log.error_message = error
        execution_log.save(update_fields=['status', 'end_time', 'duration', 'result', 'error_message'])
        task.last_result = execution_log.result
        if not succeeded:
            task.error_message = error
        task.update_run_stats(success=succeeded)

    try:
        send_task_notification(task, execution_log, success=succeeded)
    except Exception:
        logger.exception('定时任务通知失败 task_id=%s log_id=%s', task_id, log_id)


def execute_scheduled_task(task, executed_by=None):
    """按任务类型执行目标，供定时调度和手动执行共用。"""
    handlers = {
        'TEST_SUITE': _execute_test_suite,
        'API_REQUEST': _execute_api_request,
        'SCENARIO_CASE': _execute_scenario_case,
    }
    try:
        handler = handlers[task.task_type]
    except KeyError as exc:
        raise ValueError(f"未知的任务类型: {task.task_type}") from exc
    if executed_by is None:
        raise PermissionDenied("任务执行者缺失")
    return handler(task, executed_by)

def _execute_test_suite(task, executed_by):
    """执行测试套件"""
    return execute_test_suite(task.test_suite, task.environment, executed_by, scheduled_task=task)

def _execute_api_request(task, executed_by):
    """执行API请求"""
    request_ids = list(dict.fromkeys(task.api_requests or []))
    requests = list(ApiRequest.objects.filter(id__in=request_ids))
    request_map = {item.id: item for item in requests}
    if len(request_map) != len(request_ids):
        raise ValueError('配置的API请求不存在')
    results = []
    for request_id in request_ids:
        api_request = request_map[request_id]
        result = execute_api_request(api_request, task.environment, executed_by, scheduled_task=task)
        # 校验失败时可能没有请求历史，通知使用本次执行保存的名称。
        results.append({**result, 'request_name': api_request.name})
    return {
        'success': bool(results) and all(item.get('success') for item in results),
        'request_count': len(results),
        'passed_count': sum(1 for item in results if item.get('success')),
        'failed_count': sum(1 for item in results if not item.get('success')),
        'history_ids': [item.get('history_id') for item in results if item.get('history_id')],
        'results': results,
    }

def _execute_scenario_case(task, executed_by):
    """按配置顺序执行定时任务绑定的多个场景用例。"""
    scenario_ids = list(dict.fromkeys(task.scenario_cases or []))
    scenarios = list(ScenarioCase.objects.filter(id__in=scenario_ids))
    scenario_map = {scenario.id: scenario for scenario in scenarios}
    if len(scenario_map) != len(scenario_ids):
        raise ValueError('配置的场景用例不存在')

    results = []
    for scenario_id in scenario_ids:
        scenario = scenario_map[scenario_id]
        result = execute_scenario_case(
            scenario, task.environment, executed_by,
            scheduled_task=task,
        )
        # 保存本次执行使用的用例名，通知不受后续改名或删除影响。
        results.append({**result, 'scenario_case_name': scenario.name})

    return {
        'success': bool(results) and all(item.get('success') for item in results),
        'scenario_count': len(results),
        'passed_count': sum(1 for item in results if item.get('success')),
        'failed_count': sum(1 for item in results if not item.get('success')),
        'execution_ids': [item.get('execution_id') for item in results if item.get('execution_id')],
        'results': results,
    }
