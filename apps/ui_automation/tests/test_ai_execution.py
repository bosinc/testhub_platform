"""AI 子进程隔离、数据库停止信号与异常收尾回归。"""

import os
import sqlite3
import subprocess
import sys
import textwrap
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from uuid import uuid4

import psutil
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import SimpleTestCase, TestCase, TransactionTestCase
from rest_framework.test import APIClient

from ..ai import execution as ai_execution
from ..browser_processes import terminate_processes
from ..models import AICase, AIExecutionRecord, UiProject


class AIExecutionTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username='ai-owner')
        self.project = UiProject.objects.create(name='AI', owner=self.user)
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def record(self, status='pending'):
        return AIExecutionRecord.objects.create(
            project=self.project, case_name='isolated', task_description='test',
            status=status, executed_by=self.user,
        )

    def test_both_entrypoints_queue_after_commit_without_importing_agent(self):
        case = AICase.objects.create(name='AI case', project=self.project,
                                     task_description='test', created_by=self.user)
        with patch.object(ai_execution, 'enqueue_task') as enqueue:
            with self.captureOnCommitCallbacks(execute=True):
                response = self.client.post(f'/api/ui-automation/ai-cases/{case.pk}/run/')
                self.assertEqual(response.status_code, 200, response.data)
                enqueue.assert_not_called()
            self.assertEqual(enqueue.call_args.args[0], ai_execution.run_ai_execution)
            self.assertEqual(AIExecutionRecord.objects.get(pk=response.data['execution_id']).status, 'pending')
            with self.captureOnCommitCallbacks(execute=True):
                response = self.client.post('/api/ui-automation/ai-execution-records/run_adhoc/',
                                            {'task_description': 'test', 'enable_gif': 'false'})
            self.assertEqual(response.status_code, 200, response.data)
            self.assertFalse(enqueue.call_args.kwargs['enable_gif'])
        self.assertNotIn('apps.ui_automation.ai.agent', sys.modules)

    def test_queue_failure_does_not_leave_pending_record(self):
        record = self.record()
        with patch.object(ai_execution, 'enqueue_task', side_effect=RuntimeError('queue down')), \
                self.captureOnCommitCallbacks(execute=True):
            ai_execution.queue_ai_execution(record.pk)
        record.refresh_from_db()
        self.assertEqual(record.status, 'failed')
        self.assertIsNotNone(record.end_time)

    def test_stop_survives_stale_child_save_and_is_authorized(self):
        record = self.record('running')
        response = self.client.post(f'/api/ui-automation/ai-execution-records/{record.pk}/stop/')
        self.assertEqual(response.status_code, 200)
        record.status, record.logs = 'passed', 'child output'
        ai_execution.save_progress(record)
        record.refresh_from_db()
        self.assertEqual(record.status, 'stopped')
        self.assertIn('用户请求停止', record.logs)
        self.assertIsNotNone(record.end_time)
        self.client.force_authenticate(get_user_model().objects.create_user(username='outsider'))
        other = self.record('running')
        response = self.client.post(f'/api/ui-automation/ai-execution-records/{other.pk}/stop/')
        self.assertEqual(response.status_code, 404)

    def test_stopped_or_duplicate_delivery_does_not_spawn_process(self):
        with patch.object(ai_execution.subprocess, 'Popen') as spawn:
            for status in ('stopped', 'running', 'passed'):
                ai_execution.run_ai_execution(self.record(status).pk)
            spawn.assert_not_called()

    def test_spawn_failure_and_abrupt_exit_are_finalized(self):
        with patch.object(ai_execution, 'cleanup_execution_process'):
            record = self.record()
            with patch.object(ai_execution.subprocess, 'Popen', side_effect=OSError('cannot spawn')), \
                    self.assertRaises(OSError):
                ai_execution.run_ai_execution(record.pk)
            record.refresh_from_db()
            self.assertEqual(record.status, 'failed')
            record = self.record()
            process = Mock(returncode=-9)
            process.poll.return_value = -9
            with patch.object(ai_execution.subprocess, 'Popen', return_value=process):
                ai_execution.run_ai_execution(record.pk)
            record.refresh_from_db()
            self.assertEqual(record.status, 'failed')
            self.assertIn('-9', record.logs)

    def test_cancel_grace_period_terminates_stuck_child(self):
        record = self.record()
        process = Mock(returncode=-15)
        process.poll.return_value = None

        def start(*args, **kwargs):
            ai_execution.stop_ai_execution(record.pk)
            return process

        with patch.object(ai_execution.subprocess, 'Popen', side_effect=start), \
                patch.object(ai_execution, 'STOP_GRACE_SECONDS', 0), \
                patch.object(ai_execution, 'cleanup_execution_process') as cleanup:
            ai_execution.run_ai_execution(record.pk)
        cleanup.assert_called_once()
        record.refresh_from_db()
        self.assertEqual(record.status, 'stopped')


class AIProcessCleanupTests(SimpleTestCase):
    def test_cleanup_only_kills_marked_processes_including_orphans(self):
        processes = []
        try:
            marker = uuid4().hex
            for value in (marker, uuid4().hex):
                process = subprocess.Popen(
                    [sys.executable, '-c', 'import time; time.sleep(30)'],
                    env={**os.environ, ai_execution.PROCESS_MARKER: value},
                )
                processes.append(process)
            # 主执行进程已退出时，也应按标记回收它遗留的浏览器。
            ai_execution.cleanup_execution_process(None, marker)
            processes[0].wait(timeout=5)
            self.assertIsNone(processes[1].poll())
        finally:
            for process in processes:
                if process.poll() is None:
                    process.kill()
                process.wait(timeout=5)


class AIChildIntegrationTests(TransactionTestCase):
    """使用真实 Python 子进程和隔离 SQLite 副本，仅替换付费模型/浏览器。"""

    def setUp(self):
        self.directory = TemporaryDirectory(prefix='testhub-ai-test-')
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        record = AIExecutionRecord.objects.create(
            case_name='child', task_description='test', status='running')
        self.execution_id = record.pk
        self.database = self.root / 'child.sqlite3'
        with sqlite3.connect(self.database) as copied:
            connection.connection.backup(copied)
        (self.root / 'child_settings.py').write_text(
            'from backend.test_settings import *\n'
            f'DATABASES = {{"default": {{"ENGINE": "django.db.backends.sqlite3", "NAME": {str(self.database)!r}}}}}\n'
            f'MEDIA_ROOT = {str(self.root / "media")!r}\n'
            'LOGGING = {}\n', encoding='utf-8')
        # sitecustomize 仅位于测试临时 PYTHONPATH；生产执行入口没有测试替身开关。
        (self.root / 'sitecustomize.py').write_text(textwrap.dedent('''
            import asyncio, os, sys, types
            from pathlib import Path
            agent = types.ModuleType('apps.ui_automation.ai.agent')
            def run(task, analysis_callback, step_callback, should_stop, **kwargs):
                async def execute():
                    await analysis_callback([{'id': 1, 'description': '检查结果', 'status': 'pending'}])
                    await step_callback({'type': 'log', 'content': 'child ready'})
                    if os.environ.get('AI_TEST_WAIT'):
                        while not await should_stop():
                            await asyncio.sleep(0.05)
                    else:
                        await step_callback({'task_id': 1, 'status': 'completed'})
                    if kwargs['enable_gif']:
                        Path('agent_history.gif').write_bytes(b'GIF89a')
                    return types.SimpleNamespace(steps=[types.SimpleNamespace(action='tested', status='passed')])
                return asyncio.run(execute())
            agent.run_full_process_sync = run
            sys.modules[agent.__name__] = agent
        '''), encoding='utf-8')

    def environment(self, **extra):
        return {**os.environ, 'DJANGO_SETTINGS_MODULE': 'child_settings',
                'PYTHONPATH': os.pathsep.join([str(self.root), str(settings.BASE_DIR)]), **extra}

    def fetch(self):
        with sqlite3.connect(self.database) as database:
            database.row_factory = sqlite3.Row
            return dict(database.execute('SELECT * FROM ui_ai_execution_records WHERE id=?',
                                         (self.execution_id,)).fetchone())

    def launch(self, *, parent_pid=None, **environment):
        process = subprocess.Popen(
            [sys.executable, '-m', 'apps.ui_automation.ai.worker', str(self.execution_id),
             '--parent-pid', str(parent_pid or os.getpid())],
            env=self.environment(**environment), cwd=self.root,
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        )
        self.addCleanup(self.finish, process)
        return process

    @staticmethod
    def finish(process):
        if process.poll() is None:
            terminate_processes([psutil.Process(process.pid)])
        process.wait(timeout=5)
        process.stderr.close()

    def test_real_child_persists_callbacks_result_and_recording(self):
        process = self.launch()
        _, stderr = process.communicate(timeout=30)
        self.assertEqual(process.returncode, 0, stderr.decode())
        record = self.fetch()
        self.assertEqual(record['status'], 'passed')
        self.assertIn('completed', record['planned_tasks'])
        self.assertIn('tested', record['steps_completed'])
        self.assertIn('child ready', record['logs'])
        self.assertTrue((self.root / record['gif_path']).is_file())
        self.assertNotIn('apps.ui_automation.ai.agent', sys.modules)

    def test_real_child_observes_stop_from_another_connection(self):
        process = self.launch(AI_TEST_WAIT='1')
        deadline = time.monotonic() + 20
        while 'child ready' not in self.fetch()['logs'] and time.monotonic() < deadline:
            if process.poll() is not None:
                self.fail(process.stderr.read().decode())
            time.sleep(0.05)
        self.assertIn('child ready', self.fetch()['logs'])
        with sqlite3.connect(self.database) as database:
            database.execute("UPDATE ui_ai_execution_records SET status='stopped' WHERE id=?", (self.execution_id,))
        _, stderr = process.communicate(timeout=20)
        self.assertEqual(process.returncode, 0, stderr.decode())
        self.assertEqual(self.fetch()['status'], 'stopped')

    def test_child_exits_if_owning_worker_has_disappeared(self):
        process = self.launch(parent_pid=99999999, AI_TEST_WAIT='1')
        process.communicate(timeout=20)
        self.assertEqual(process.returncode, 1)
        self.assertEqual(self.fetch()['status'], 'failed')

    def test_sigterm_finalizes_running_record(self):
        process = self.launch(AI_TEST_WAIT='1')
        deadline = time.monotonic() + 20
        while 'child ready' not in self.fetch()['logs'] and time.monotonic() < deadline:
            if process.poll() is not None:
                self.fail(process.stderr.read().decode())
            time.sleep(0.05)
        self.assertIn('child ready', self.fetch()['logs'])
        process.terminate()
        process.communicate(timeout=20)
        self.assertNotEqual(process.returncode, 0)
        self.assertEqual(self.fetch()['status'], 'failed')
