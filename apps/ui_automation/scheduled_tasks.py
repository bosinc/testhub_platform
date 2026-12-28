"""UI 定时任务共用入口：先保存执行记录，再交给后台线程运行。"""
import logging
import threading
from contextlib import ExitStack, nullcontext
from datetime import timedelta
from pathlib import Path

import portalocker
from django.conf import settings
from django.db import close_old_connections, connections, transaction
from django.db.models import Count, Exists, F, OuterRef, Q
from django.db.models.functions import Coalesce
from django.utils import timezone

from .case_execution import (
    ACTIVE_CASE_STATUSES, CASE_STOP_MESSAGE, CaseExecutionBusy,
    active_standalone_cases, begin_pending_case_execution, fail_case_execution,
)
from .models import (
    StorageState, TestCase, TestCaseExecution, TestExecution,
    TestSuite, UiRemoteSession, UiScheduledTask,
)
from .remote.sessions import ACTIVE as ACTIVE_REMOTE_SESSIONS
from .suite_worker import SupervisedBrowserSession
from .test_executor import TestExecutor, run_single_case

logger = logging.getLogger(__name__)


class ScheduledTaskBusy(Exception):
    """同一个定时任务已有执行在进行。"""


def _try_lock(locks, path):
    """文件描述符持有锁，关闭或进程退出时释放；锁文件不能删除。"""
    handle = path.open('a+b')
    try:
        portalocker.lock(handle, portalocker.LOCK_EX | portalocker.LOCK_NB)
    except portalocker.exceptions.AlreadyLocked:
        handle.close()
        return False
    except BaseException:
        handle.close()
        raise
    locks.enter_context(handle)
    return True


def sweep_stale_suite_executions():
    """结束失联套件，保留已完成的结果并跳过尚未开始的用例。"""
    now = timezone.now()
    stale = TestExecution.objects.filter(
        test_suite__isnull=False, execution_type='legacy', status__in=['PENDING', 'RUNNING'],
    ).alias(active_since=Coalesce('started_at', 'created_at')).filter(
        Q(heartbeat_at__lt=now - timedelta(minutes=2))
        # 旧版执行与尚未启动的执行没有心跳，使用更长的失联窗口。
        | Q(heartbeat_at__isnull=True, active_since__lt=now - timedelta(minutes=30))
    )
    count = 0
    for execution_id in stale.values_list('pk', flat=True).iterator():
        with transaction.atomic():
            # 拿锁后重新检查心跳和状态，避免结束刚续约或已完成的执行。
            execution = stale.select_for_update().filter(pk=execution_id).first()
            if execution is None:
                continue
            error = '套件执行进程失联，已终止执行'
            cases = execution.case_executions.all()
            cases.filter(status='running').update(status='failed', finished_at=now, error_message=error)
            cases.filter(status='pending').update(
                status='skipped', finished_at=now, execution_time=0, error_message='套件执行进程失联，未执行',
            )
            counts = cases.aggregate(
                passed=Count('pk', filter=Q(status='passed')),
                failed=Count('pk', filter=Q(status__in=['failed', 'error'])),
                skipped=Count('pk', filter=Q(status='skipped')),
            )
            TestExecution.objects.filter(pk=execution.pk).update(
                status='FAILED', finished_at=now, error_message=error,
                duration=(now - execution.started_at).total_seconds() if execution.started_at else 0,
                total_cases=sum(counts.values()), passed_cases=counts['passed'],
                failed_cases=counts['failed'], skipped_cases=counts['skipped'],
            )
            active = TestExecution.objects.filter(
                test_suite_id=execution.test_suite_id, status__in=['PENDING', 'RUNNING'],
            )
            TestSuite.objects.filter(pk=execution.test_suite_id, execution_status='running').filter(
                ~Exists(active),
            ).update(execution_status='failed')
            count += 1
    return count


def sweep_stale_case_executions(execution_id=None):
    """结束失联的单用例执行，保留原有步骤日志和截图。"""
    now = timezone.now()
    active_remote = UiRemoteSession.objects.filter(
        case_execution_id=OuterRef('pk'), status__in=ACTIVE_REMOTE_SESSIONS,
        heartbeat_at__gte=now - timedelta(minutes=1), expires_at__gt=now,
    )
    stale = active_standalone_cases().annotate(active_since=Coalesce('started_at', 'created_at')).filter(
        Q(heartbeat_at__lt=now - timedelta(minutes=2))
        # 旧版单用例没有心跳，保留仍有桌面心跳的记录并使用更长的失联窗口。
        | (Q(heartbeat_at__isnull=True, active_since__lt=now - timedelta(minutes=10)) & ~Exists(active_remote))
    )
    if execution_id is not None:
        stale = stale.filter(pk=execution_id)
    count = 0
    for case_execution_id, active_since, state in stale.values_list('pk', 'active_since', 'status').iterator():
        # 更新时重查心跳和状态，防止覆盖仍在运行或刚落库的结果。
        stopped = state == 'stopping'
        count += stale.filter(pk=case_execution_id, status=state).update(
            status='aborted' if stopped else 'failed',
            error_message=CASE_STOP_MESSAGE if stopped else '用例执行进程失联，监控超时', finished_at=now,
            execution_time=(now - active_since).total_seconds(),
        )
    return count


def start_scheduled_task(task_id, *, automatic=False, background=True):
    """领取一次运行，把该任务的锁交给执行线程。"""
    with ExitStack() as locks, transaction.atomic():
        task = UiScheduledTask.objects.select_for_update().get(pk=task_id)
        if automatic and not task.should_run_now():
            return None

        lock_dir = Path(settings.UI_SCHEDULED_LOCK_DIR)
        lock_dir.mkdir(parents=True, exist_ok=True)
        if not _try_lock(locks, lock_dir / f'task-{task.id}.lock'):
            if automatic:
                return None
            raise ScheduledTaskBusy('该定时任务仍在执行')

        if task.task_type == 'TEST_SUITE':
            if not task.test_suite_id or task.test_suite.project_id != task.project_id:
                raise ValueError('该任务未配置有效的同项目测试套件')
            cases = list(task.test_suite.test_cases.all())
        elif task.task_type == 'TEST_CASE':
            # 按配置顺序运行，禁止把其他项目或已删除的用例混入执行记录。
            case_ids = list(dict.fromkeys(task.test_cases or []))
            case_map = {case.id: case for case in TestCase.objects.filter(
                id__in=case_ids, project_id=task.project_id)}
            if len(case_map) != len(case_ids):
                raise ValueError('配置的测试用例不存在或不属于任务关联项目')
            cases = [case_map[case_id] for case_id in case_ids]
        else:
            raise ValueError('不支持的任务类型')
        if not cases:
            raise ValueError('该任务未包含任何测试用例，无法执行')
        if task.engine not in ('playwright', 'selenium'):
            raise ValueError('不支持的执行引擎')
        if task.storage_state_id and not StorageState.objects.filter(
                pk=task.storage_state_id, project_id=task.project_id).exists():
            raise ValueError('登录态不存在或不属于任务关联项目')
        # 步骤级登录态由每条执行链单独校验，不能阻断同批其他用例。
        if task.engine == 'selenium' and task.storage_state_id:
            raise ValueError('包含登录态配置的任务必须使用 Playwright 执行')
        if not automatic and task.engine == 'playwright':
            from .playwright_engine import PlaywrightTestEngine
            ready, error = PlaywrightTestEngine.check_execution_environment_sync(task.browser)
            if not ready:
                raise ValueError(error)

        config = {
            'engine': task.engine, 'browser': task.browser, 'headless': task.headless,
            'storage_state_id': task.storage_state_id,
        }
        suite_execution_id = None
        case_execution_ids = []
        if task.task_type == 'TEST_SUITE':
            # 先锁定套件行，再登记执行，与套件页面的启动接口保持相同顺序。
            TestSuite.objects.filter(pk=task.test_suite_id).update(execution_status='running')
            execution = TestExecution.objects.create(
                project_id=task.project_id, test_suite_id=task.test_suite_id,
                scheduled_task=task, executed_by=task.created_by, status='PENDING',
                engine=task.engine, browser=task.browser, headless=task.headless,
                run_config={'storage_state_id': task.storage_state_id},
            )
            suite_execution_id = execution.id
        else:
            # 预建本批全部记录；启动线程失败时也能留下明确的失败结果。
            for case in cases:
                execution = TestCaseExecution.objects.create(
                    test_case=case, project_id=task.project_id, scheduled_task=task,
                    execution_source='scheduled', status='pending',
                    engine=task.engine, browser=task.browser, headless=task.headless,
                    created_by=task.created_by,
                )
                case_execution_ids.append(execution.id)

        task.last_run_time = timezone.now()
        task.total_runs = F('total_runs') + 1
        # 只有已领取才推进时间；上一轮仍在运行的到期任务留到下轮扫描。
        task.next_run_time = task.calculate_next_run()
        task.save(update_fields=['last_run_time', 'total_runs', 'next_run_time', 'updated_at'])
        reservation = locks.pop_all()
        transaction.on_commit(lambda: _launch_task(
            task.id, suite_execution_id, case_execution_ids, config, reservation, background=background))

        return {
            'message': '测试任务开始执行', 'task_id': task.id, 'task_name': task.name,
            'test_case_count': len(cases), 'engine': task.engine,
            'browser': task.browser, 'headless': task.headless,
            'suite_execution_id': suite_execution_id, 'case_execution_ids': case_execution_ids,
        }


def _fail_unfinished(suite_execution_id, case_execution_ids, error):
    """执行体异常或线程启动失败时，仅收尾本次运行尚未完成的记录。"""
    if not suite_execution_id:
        for execution_id in case_execution_ids:
            fail_case_execution(execution_id, error)
        return

    now = timezone.now()
    TestExecution.objects.filter(pk=suite_execution_id, status__in=['PENDING', 'RUNNING']).update(
        status='FAILED', error_message=error, finished_at=now)
    TestSuite.objects.filter(executions__id=suite_execution_id).update(execution_status='failed')
    TestCaseExecution.objects.filter(suite_execution_id=suite_execution_id, status__in=['pending', 'running']).update(
        status='failed', error_message=error, finished_at=now)


def _complete_task(task_id, result):
    """按真实测试结果更新次数；通知失败不能把成功运行再次计为失败。"""
    success = result['status'] == 'success'
    counter = 'successful_runs' if success else 'failed_runs'
    UiScheduledTask.objects.filter(pk=task_id).update(
        **{counter: F(counter) + 1}, last_result=result,
        error_message=result.get('error', ''), updated_at=timezone.now())
    task = UiScheduledTask.objects.filter(pk=task_id).first()
    if task:
        try:
            from .views import UiScheduledTaskViewSet
            UiScheduledTaskViewSet()._send_task_notification(task, success=success)
        except Exception:
            logger.exception('UI 定时任务通知失败 task_id=%s', task_id)


def _launch_task(task_id, suite_execution_id, case_execution_ids, config, reservation, *, background=True):
    """显式传入本次记录 ID 和配置，避免调度循环变量串到其他任务。"""
    if not background:
        _run_task(task_id, suite_execution_id, case_execution_ids, config, reservation)
        return
    try:
        threading.Thread(
            target=_run_task, args=(task_id, suite_execution_id, case_execution_ids, config, reservation),
            daemon=True,
        ).start()
    except Exception as exc:
        logger.exception('UI 定时任务线程启动失败 task_id=%s', task_id)
        with reservation:
            _fail_unfinished(suite_execution_id, case_execution_ids, str(exc))
            _complete_task(task_id, {'status': 'failed', 'error': str(exc)})


def _run_task(task_id, suite_execution_id, case_execution_ids, config, reservation=None):
    """自动触发与立即运行共用执行体，记录不依赖任务之后的配置修改。"""
    with reservation or nullcontext():
        try:
            _execute_task(task_id, suite_execution_id, case_execution_ids, config)
        finally:
            # 长驻调度器不复用每次执行线程的数据库连接。
            connections.close_all()


def _execute_task(task_id, suite_execution_id, case_execution_ids, config):
    close_old_connections()
    result = {
        'status': 'failed', 'suite_execution_id': suite_execution_id,
        'case_execution_ids': case_execution_ids,
    }
    try:
        if suite_execution_id:
            execution = TestExecution.objects.select_related('test_suite', 'executed_by').get(
                pk=suite_execution_id)
            executor = TestExecutor(
                test_suite=execution.test_suite, executed_by=execution.executed_by,
                execution=execution, **config)
            executor.run()
            execution.refresh_from_db()
            # TestExecutor 内部捕获异常，因此必须读取落库状态判定成功。
            success = execution.status == 'SUCCESS'
            if not success:
                _fail_unfinished(suite_execution_id, [], execution.error_message or '套件执行失败')
            result.update(
                status='success' if success else 'failed',
                success_count=execution.passed_cases, failed_count=execution.failed_cases,
                skipped_count=execution.skipped_cases,
                test_case_count=execution.total_cases,
                error=execution.error_message or ('' if success else '套件执行失败'),
            )
        else:
            passed = 0
            session_context = (SupervisedBrowserSession()
                               if config['engine'] == 'playwright' else nullcontext(None))
            # 同一定时任务的顺序用例复用浏览器，Context 和变量仍按用例重建。
            with session_context as session:
                for execution_id in case_execution_ids:
                    execution = TestCaseExecution.objects.select_related('test_case__project', 'created_by').get(
                        pk=execution_id)
                    if not execution.test_case.steps.exists():
                        # 零步骤会被执行器判为通过：不启动浏览器，直接记为失败，其余用例照常执行。
                        _fail_unfinished(None, [execution_id], '用例没有定义任何步骤，未执行')
                        continue
                    try:
                        if not begin_pending_case_execution(execution):
                            continue
                    except CaseExecutionBusy as exc:
                        _fail_unfinished(None, [execution_id], str(exc))
                        continue
                    try:
                        run_single_case(
                            execution.test_case, executed_by=execution.created_by,
                            execution=execution, browser_session=session, **config)
                        execution.refresh_from_db(fields=['status'])
                        # 保存失败不能只凭返回值计成功，防止记录一直停留在 running。
                        if execution.status in ('pending', *ACTIVE_CASE_STATUSES):
                            raise RuntimeError('用例执行结果未保存')
                        passed += execution.status == 'passed'
                    except Exception as exc:
                        logger.exception('UI 定时用例执行异常 execution_id=%s', execution_id)
                        _fail_unfinished(None, [execution_id], str(exc))
            failed = len(case_execution_ids) - passed
            result.update(
                status='success' if not failed else ('partial' if passed else 'failed'),
                success_count=passed, failed_count=failed, test_case_count=len(case_execution_ids),
                error=f'{failed}个测试用例执行失败' if failed else '',
            )
    except Exception as exc:
        logger.exception('UI 定时任务执行异常 task_id=%s', task_id)
        result.update(status='failed', error=str(exc))
        _fail_unfinished(suite_execution_id, case_execution_ids, str(exc))
    finally:
        _complete_task(task_id, result)
