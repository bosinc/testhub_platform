"""MCP entry points for API scenario and suite execution."""

import logging
import threading

from django.db import connection, transaction
from django.utils import timezone

from .models import ApiSuiteExecution
from .tasks import submit_scenario_execution
from .utils import execute_test_suite

logger = logging.getLogger(__name__)


def start_scenario_execution(scenario_case, user, environment=None):
    """Queue a scenario and return its execution record for MCP polling."""
    if not scenario_case.steps.filter(enabled=True).exists():
        raise ValueError('场景未包含启用的步骤，无法执行')
    return submit_scenario_execution(scenario_case, environment or scenario_case.environment, user)


def _run_suite_worker(suite_execution, test_suite, environment, user):
    """后台执行套件：循环、进度汇总与成功判定统一收敛在 execute_test_suite。"""
    try:
        execute_test_suite(
            test_suite, environment, user, suite_execution=suite_execution)
    except Exception as exc:  # noqa: BLE001 - 后台线程兜底，避免记录卡在 RUNNING
        logger.exception('[ApiSuiteRunner] 套件执行异常 suite_id=%s', test_suite.id)
        suite_execution.status = 'FAILED'
        suite_execution.error_message = str(exc)
        suite_execution.end_time = timezone.now()
        try:
            suite_execution.save()
        except Exception:  # noqa: BLE001
            logger.exception('[ApiSuiteRunner] 套件执行记录落库失败 id=%s', suite_execution.id)
    finally:
        connection.close()


def start_suite_execution(test_suite, user, environment=None):
    """异步启动测试套件执行，立即返回 ApiSuiteExecution（status=RUNNING）。

    Raises:
        ValueError: 套件内没有启用的场景用例
    """
    from .models import TestSuiteItem

    items = list(TestSuiteItem.objects.filter(
        test_suite=test_suite, enabled=True).select_related('scenario_case'))
    total_scenarios = len(items)
    if not total_scenarios:
        raise ValueError(f'测试套件「{test_suite.name}」未包含任何启用的场景用例，无法执行')
    suite_execution = ApiSuiteExecution.objects.create(
        test_suite=test_suite,
        status='RUNNING',
        start_time=timezone.now(),
        total_scenarios=total_scenarios,
        executed_by=user,
    )
    thread = threading.Thread(
        target=_run_suite_worker,
        args=(suite_execution, test_suite, environment, user),
        name=f'mcp-api-suite-{suite_execution.id}',
        daemon=False,
    )
    # 确认流程回滚时丢弃启动回调，避免后台执行未提交的记录。
    transaction.on_commit(thread.start)
    logger.info('[ApiSuiteRunner] 套件 %s (id=%s) 已异步启动, execution_id=%s',
                test_suite.name, test_suite.id, suite_execution.id)
    return suite_execution
