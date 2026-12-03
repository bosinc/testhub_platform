"""AI 执行的轻量调度层与结果回写；仅子进程入口加载 AI SDK。"""

import logging
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from uuid import uuid4

from asgiref.sync import sync_to_async
from django.conf import settings
from django.db import DatabaseError, close_old_connections, connections, transaction
from django.utils import timezone

from apps.core.task_queue import enqueue_task

from ..browser_processes import owned_processes, process_tree, terminate_processes
from ..models import AIExecutionRecord
from .results import (
    append_execution_summary,
    backfill_prior_pending_tasks,
    extract_step_info,
    is_infrastructure_failure,
    mark_first_active_task,
    summarize_planned_tasks,
    update_planned_task_status,
)

logger = logging.getLogger(__name__)
PROCESS_MARKER = 'TESTHUB_AI_EXECUTION'
STOP_GRACE_SECONDS = 15


def finish_execution(execution_id, message, *, status='failed'):
    """仅收尾仍在运行/排队的记录，不能覆盖其他进程已保存的停止或结果。"""
    with transaction.atomic():
        record = AIExecutionRecord.objects.select_for_update().filter(pk=execution_id).first()
        if record is None or record.status not in ('pending', 'running'):
            return False
        record.status = status
        record.end_time = timezone.now()
        record.duration = (record.end_time - record.start_time).total_seconds()
        record.logs += f'\n[System] {message}'
        record.save(update_fields=['status', 'end_time', 'duration', 'logs'])
    return True


def stop_ai_execution(execution_id):
    return finish_execution(execution_id, '任务已由用户请求停止。', status='stopped')


def queue_ai_execution(execution_id, *, enable_gif=True):
    """复用 ORM 队列的并发与超时；事务提交前不让子进程读取执行记录。"""
    def submit():
        try:
            enqueue_task(run_ai_execution, execution_id, enable_gif=enable_gif)
        except Exception:
            logger.exception('AI 执行入队失败 execution_id=%s', execution_id)
            finish_execution(execution_id, '任务入队失败，请检查任务队列后重试。')

    transaction.on_commit(submit)


def cleanup_execution_process(process, marker):
    """按独立标记清理本次进程树，包含已脱离父进程的浏览器。"""
    processes = {item.pid: item for item in owned_processes(environment=(PROCESS_MARKER, marker))}
    if process is not None and process.poll() is None:
        processes.update((item.pid, item) for item in process_tree(process.pid))
    terminate_processes(list(processes.values()))
    if process is not None:
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def run_ai_execution(execution_id, *, enable_gif=True):
    """Q2 仅监管子进程，不导入 browser-use/LangChain，也不接收整个执行历史。"""
    close_old_connections()
    # 重复投递和排队期间停止的任务不得再次启动浏览器。
    if not AIExecutionRecord.objects.filter(pk=execution_id, status='pending').update(
        status='running', start_time=timezone.now(), logs='正在分析任务...\n',
    ):
        return
    marker = uuid4().hex
    process = None
    try:
        # 每次执行有自己的 cwd，避免 browser-use 的 agent_history.gif 相互覆盖。
        with tempfile.TemporaryDirectory(prefix=f'testhub-ai-{execution_id}-') as directory:
            env = dict(os.environ)
            env[PROCESS_MARKER] = marker
            env['PYTHONPATH'] = os.pathsep.join(filter(None, [str(settings.BASE_DIR), env.get('PYTHONPATH')]))
            command = [sys.executable, '-m', 'apps.ui_automation.ai.worker', str(execution_id),
                       '--parent-pid', str(os.getpid())]
            if not enable_gif:
                command.append('--no-gif')
            process = subprocess.Popen(command, cwd=directory, env=env, stdin=subprocess.DEVNULL)
            stopped_at = None
            try:
                while process.poll() is None:
                    close_old_connections()
                    active = AIExecutionRecord.objects.filter(pk=execution_id, status='running').exists()
                    if not active:
                        stopped_at = stopped_at or time.monotonic()
                        if time.monotonic() - stopped_at >= STOP_GRACE_SECONDS:
                            break
                    time.sleep(0.5)
            finally:
                # 超时/异常也先回收进程，再删除本次临时工作目录。
                cleanup_execution_process(process, marker)
            finish_execution(execution_id, f'AI 执行进程退出但未写入结果（退出码 {process.returncode}）。')
    except BaseException:
        # Q2 超时和中断同样需要清理，异常继续交给队列记录。
        cleanup_execution_process(process, marker)
        finish_execution(execution_id, 'AI 执行进程启动失败或被中断。')
        raise
    finally:
        close_old_connections()


def save_progress(record, fields=None):
    """短事务写入进度，重连后重试；保留跨进程停止的状态和日志。"""
    fields = fields or ['status', 'end_time', 'duration', 'logs', 'planned_tasks',
                        'steps_completed', 'gif_path']
    for attempt in range(3):
        try:
            close_old_connections()
            with transaction.atomic():
                current = AIExecutionRecord.objects.select_for_update().filter(pk=record.pk).first()
                if current is None:
                    return
                if current.status == 'stopped':
                    record.status, record.end_time, record.duration = current.status, current.end_time, current.duration
                    # 保留停止请求追加的日志，后续回调不得覆盖它。
                    if '任务已由用户请求停止。' not in record.logs:
                        record.logs += '\n[System] 任务已由用户请求停止。'
                elif current.status != 'running':
                    return
                record.save(update_fields=fields)
            return
        except DatabaseError:
            if attempt == 2:
                raise
            connections.close_all()
            time.sleep(0.5)


def execution_should_stop(execution_id):
    close_old_connections()
    return not AIExecutionRecord.objects.filter(pk=execution_id, status='running').exists()


def save_recording(record):
    """从本次私有工作目录保存 GIF，文件名包含执行 ID，避免并发覆盖。"""
    source = Path('agent_history.gif')
    if not source.is_file():
        return
    target = Path(settings.MEDIA_ROOT) / 'ai_recording' / f'execution-{record.pk}.gif'
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(source), target)
    record.gif_path = f'media/ai_recording/{target.name}'


def execute_in_child(execution_id, *, enable_gif=True):
    """独立进程里的执行体；异步回调通过同步桥接回写数据库。"""
    record = AIExecutionRecord.objects.filter(pk=execution_id, status='running').first()
    if record is None:
        return

    async def should_stop():
        return await sync_to_async(execution_should_stop)(execution_id)

    async def analysis_complete(tasks):
        record.planned_tasks = tasks
        record.logs += '任务分析完成，开始执行...\n'
        await sync_to_async(save_progress)(record, ['planned_tasks', 'logs'])

    async def step_update(info):
        if info.get('type') == 'log':
            if info.get('content'):
                record.logs += info['content']
                await sync_to_async(save_progress)(record, ['logs'])
            return
        task_id, task_status = info.get('task_id'), info.get('status')
        if task_id is None or not task_status:
            return
        backfilled = []
        if str(task_status).strip().lower() == 'completed':
            backfilled = backfill_prior_pending_tasks(record.planned_tasks, task_id)
            if backfilled:
                record.logs += f"\n[System] 已补齐遗漏标记的前序子任务: {', '.join(map(str, backfilled))}"
        if update_planned_task_status(record.planned_tasks, task_id, task_status):
            await sync_to_async(save_progress)(record, ['planned_tasks', 'logs'])

    try:
        # 此导入必须留在子进程执行体中，普通 Web/队列启动不加载 AI SDK。
        from .agent import run_full_process_sync

        history = run_full_process_sync(
            record.task_description, analysis_callback=analysis_complete, step_callback=step_update,
            should_stop=should_stop, execution_mode=record.execution_mode, enable_gif=enable_gif,
            case_name=record.case_name,
        )
        history_steps = getattr(history, 'steps', []) if history else []
        record.steps_completed = [extract_step_info(step, index) for index, step in enumerate(history_steps)]
        if execution_should_stop(execution_id):
            record.status = 'stopped'
        else:
            failed = any(task.get('status') in ('failed', 'error') for task in record.planned_tasks)
            failed = failed or any(getattr(step, 'status', None) == 'failed' for step in history_steps)
            record.status = 'failed' if failed else 'passed'
            record.logs += '\n执行完成，但检测到失败步骤或任务。' if failed else '\n执行完成。'
        if enable_gif:
            try:
                save_recording(record)
            except OSError:
                logger.warning('AI GIF 保存失败 execution_id=%s', execution_id, exc_info=True)
    except Exception as exc:
        error = str(exc)
        record.status = 'failed'
        task_id = None if is_infrastructure_failure(error) else mark_first_active_task(record.planned_tasks, 'failed')
        record.logs += f'\n执行出错: {error}'
        if task_id is not None:
            record.logs += f'\n[System] 子任务 {task_id} 已自动标记为失败。'
        logger.exception('AI 执行失败 execution_id=%s', execution_id)
    finally:
        record.end_time = timezone.now()
        record.duration = (record.end_time - record.start_time).total_seconds()
        record.logs = append_execution_summary(record.logs, summarize_planned_tasks(record.planned_tasks))
        save_progress(record)
        connections.close_all()
