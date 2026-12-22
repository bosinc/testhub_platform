"""浏览器启动、执行、取消及结果落库失败时的资源释放回归。"""

import asyncio
import os
import subprocess
import sys
import threading
import time
import uuid
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, patch

import psutil
from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from rest_framework.test import APIClient

from .. import script_runner, test_executor
from ..ai.browser_lifecycle import install_launch_cleanup, run_agent
from ..browser_processes import terminate_processes
from ..models import TestExecution, TestSuite, UiProject


class BrowserCleanupTests(SimpleTestCase):
    def start_process(self, code='import time; time.sleep(30)', *, marker=None, argument=None):
        command = [sys.executable, '-u', '-c', code]
        if argument:
            command.append(argument)
        env = dict(os.environ)
        if marker:
            env['TESTHUB_UI_RUN'] = marker
        process = subprocess.Popen(command, env=env, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, start_new_session=os.name != 'nt')
        self.addCleanup(self.finish_process, process)
        return process

    @staticmethod
    def finish_process(process):
        if process.poll() is None:
            process.kill()
        process.wait(timeout=5)
        if process.stdout:
            process.stdout.close()

    def test_marked_cleanup_includes_detached_browser_and_preserves_other_run(self):
        marker = uuid.uuid4().hex
        other = self.start_process(marker=uuid.uuid4().hex)
        # 子进程脱离进程组并继承标记，覆盖 Playwright 浏览器的启动方式。
        code = (
            'import subprocess, sys, time; '
            'child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], '
            'start_new_session=True); print(child.pid, flush=True); time.sleep(30)'
        )
        parent = self.start_process(code, marker=marker)
        child = psutil.Process(int(parent.stdout.readline()))
        self.addCleanup(terminate_processes, [child])
        script_runner._terminate_process(parent, marker)
        self.assertIsNotNone(parent.poll())
        self.assertTrue(not child.is_running() or child.status() == psutil.STATUS_ZOMBIE)
        self.assertIsNone(other.poll())

    def test_orphan_marker_is_cleaned_when_script_has_already_exited(self):
        marker = uuid.uuid4().hex
        process = self.start_process(marker=marker)
        exited = self.start_process('pass')
        exited.wait(timeout=5)
        script_runner._terminate_process(exited, marker)
        self.assertIsNotNone(process.poll())

    def test_selenium_suite_closes_driver_when_case_status_save_fails(self):
        executor = test_executor.TestExecutor(engine='selenium', browser='chrome')
        executor.test_cases = [object()]
        executor._build_suite_plans = Mock(return_value=[{
            'id': 1, 'project_id': 1, 'name': 'case', 'prerequisites': [], 'validation_error': '',
        }])
        driver = Mock()
        executor.create_selenium_driver = Mock(return_value=driver)
        execution = Mock()
        # 驱动按需启动，模拟浏览器运行完后保存结果失败。
        executor.project = Mock(base_url='')
        executor.execute_test_case_selenium_no_db = Mock(return_value={'status': 'passed', 'steps': []})
        execution.save.side_effect = [None, RuntimeError('database unavailable')]
        with (
            patch.object(test_executor.TestCaseExecution.objects, 'create', return_value=execution),
            patch.object(test_executor.transaction, 'atomic'),
            patch.object(executor, '_lock_active_suite'),
        ):
            with self.assertRaisesRegex(RuntimeError, 'database unavailable'):
                executor.run_with_selenium()
        driver.quit.assert_called_once()

    def test_selenium_initialization_failure_closes_created_driver(self):
        executor = test_executor.TestExecutor(engine='selenium', browser='chrome', desktop=Mock(env={}))
        driver = Mock()
        driver.maximize_window.side_effect = RuntimeError('window initialization failed')
        with (
            patch('apps.ui_automation.selenium_engine.SeleniumTestEngine.check_execution_environment',
                  return_value=(True, '')),
            patch('webdriver_manager.chrome.ChromeDriverManager.install', return_value='/tmp/fake-driver'),
            patch.object(test_executor.webdriver, 'Chrome', return_value=driver),
        ):
            with self.assertRaisesRegex(RuntimeError, 'window initialization failed'):
                test_executor._run_case_selenium(executor, {})
        driver.quit.assert_called_once()

    def test_selenium_quit_failure_still_terminates_driver_process(self):
        process = self.start_process()
        driver = Mock(service=SimpleNamespace(process=process))
        driver.quit.side_effect = RuntimeError('driver disconnected')
        test_executor._close_selenium_driver(driver)
        self.assertIsNotNone(process.poll())

    def test_playwright_context_failure_closes_browser(self):
        executor = Mock(browser='chrome', headless=True, browser_env=None, storage_state_id=None,
                        playwright_session=None, desktop=None, _cancelled=None)
        browser = Mock()
        browser.new_context.side_effect = RuntimeError('new context failed')
        context = MagicMock()
        with (
            patch.object(test_executor, 'sync_playwright', return_value=context),
            patch.object(test_executor, '_launch_playwright_browser', return_value=browser),
        ):
            with self.assertRaisesRegex(RuntimeError, 'new context failed'):
                test_executor._run_case_playwright(executor, {'project_id': 1})
        browser.close.assert_called_once()
        context.__exit__.assert_called_once()

    def test_playwright_page_close_failure_still_stops_browser_and_driver(self):
        from ..playwright_engine import PlaywrightTestEngine
        engine = PlaywrightTestEngine()
        engine.page = SimpleNamespace(close=AsyncMock(side_effect=RuntimeError('page crashed')))
        engine.context = SimpleNamespace(close=AsyncMock())
        engine.browser = SimpleNamespace(close=AsyncMock())
        engine.playwright = SimpleNamespace(stop=AsyncMock())
        asyncio.run(engine.stop())
        engine.context.close.assert_awaited_once()
        engine.browser.close.assert_awaited_once()
        engine.playwright.stop.assert_awaited_once()

    def run_replay(self, code, *, log_failure=False, timeout=5, abort=False):
        execution = Mock(id=81001, pk=81001, headless=True, browser='chromium',
                         run_config={}, test_script=None, execution_logs='')
        children = []
        real_popen = subprocess.Popen

        def start(_command, **kwargs):
            child = real_popen([sys.executable, '-u', '-c', code], **kwargs)
            children.append(child)
            self.addCleanup(self.finish_process, child)
            return child

        logs = Mock()
        if log_failure:
            logs.side_effect = [None, RuntimeError('log write failed'), None]
        query = Mock()
        query.exists.return_value = abort
        with (
            patch.object(script_runner.TestExecution.objects, 'select_related',
                         return_value=Mock(get=Mock(return_value=execution))),
            patch.object(script_runner.TestExecution.objects, 'filter', return_value=query),
            patch.object(script_runner.TestExecution.objects, 'select_for_update',
                         return_value=Mock(get=Mock(return_value=Mock(status='RUNNING', execution_logs='')))),
            patch.object(script_runner.transaction, 'atomic', side_effect=nullcontext),
            patch.object(script_runner, 'close_old_connections'),
            patch.object(script_runner, 'analyze_script',
                         return_value={'normalized_content': 'pass', 'content_hash': 'test'}),
            patch.object(script_runner.subprocess, 'Popen', side_effect=start),
            patch.object(script_runner, '_append_log', logs),
            patch.object(script_runner, 'TIMEOUT_SECONDS', timeout),
        ):
            script_runner.execute_script(execution.id, 'pass')
        self.assertEqual(len(children), 1)
        self.assertIsNotNone(children[0].poll())
        self.assertNotIn(execution.id, script_runner._running)
        self.assertNotIn(execution.id, script_runner._aborted)
        return execution

    def test_replay_log_save_failure_terminates_process_before_failed_result(self):
        execution = self.run_replay(
            'import time; print("browser started", flush=True); time.sleep(30)',
            log_failure=True)
        self.assertEqual(execution.status, 'FAILED')
        self.assertEqual(execution.error_message, 'log write failed')

    def test_silent_replay_obeys_timeout(self):
        started = time.monotonic()
        execution = self.run_replay('import time; time.sleep(30)', timeout=0.3)
        self.assertEqual(execution.status, 'ABORTED')
        self.assertLess(time.monotonic() - started, 5)

    def test_replay_receives_database_abort_while_output_is_silent(self):
        execution = self.run_replay('import time; time.sleep(30)', abort=True)
        self.assertEqual(execution.status, 'ABORTED')

    def test_ai_launch_failure_before_pid_registration_terminates_browser(self):
        directory = f'/tmp/testhub-ai-test-{uuid.uuid4().hex}'
        process = self.start_process(argument=f'--user-data-dir={directory}')
        profile = SimpleNamespace(user_data_dir=directory)

        class Watchdog:
            browser_session = SimpleNamespace(browser_profile=profile)
            _temp_dirs_to_cleanup = []
            _subprocess = None

            async def _launch_browser(self):
                raise RuntimeError('CDP timeout')

        install_launch_cleanup(Watchdog)
        install_launch_cleanup(Watchdog)
        with self.assertRaisesRegex(RuntimeError, 'CDP timeout'):
            asyncio.run(Watchdog()._launch_browser())
        self.assertIsNotNone(process.poll())

    def test_ai_gif_and_close_failure_still_terminate_owned_browser(self):
        directory = f'/tmp/testhub-ai-test-{uuid.uuid4().hex}'
        process = self.start_process(argument=f'--user-data-dir={directory}')
        agent = SimpleNamespace(
            browser_session=SimpleNamespace(browser_profile=SimpleNamespace(user_data_dir=directory)),
            run=AsyncMock(side_effect=OSError('GIF write failed')),
            close=AsyncMock(side_effect=RuntimeError('CDP unavailable')),
        )
        with self.assertRaisesRegex(OSError, 'GIF write failed'):
            asyncio.run(run_agent(agent))
        agent.close.assert_awaited_once()
        self.assertIsNotNone(process.poll())

    def test_ai_stop_cancels_silent_run_and_closes_browser(self):
        async def scenario():
            agent = SimpleNamespace(
                browser_session=SimpleNamespace(browser_profile=SimpleNamespace(user_data_dir=None)),
                run=AsyncMock(side_effect=lambda: None),
                close=AsyncMock(),
                history=['partial result'],
            )
            started = asyncio.Event()

            async def execute():
                started.set()
                await asyncio.sleep(30)

            agent.run = execute
            with patch('apps.ui_automation.ai.browser_lifecycle.browser_processes', return_value=[]):
                result = await run_agent(agent, should_stop=started.is_set)
            self.assertEqual(result, agent.history)
            agent.close.assert_awaited_once()

        asyncio.run(scenario())

    def test_ai_stop_check_failure_still_closes_browser(self):
        async def scenario():
            agent = SimpleNamespace(
                browser_session=SimpleNamespace(browser_profile=SimpleNamespace(user_data_dir=None)),
                run=AsyncMock(side_effect=asyncio.CancelledError()),
                close=AsyncMock(),
            )

            async def wait():
                await asyncio.sleep(30)

            agent.run = wait
            with patch('apps.ui_automation.ai.browser_lifecycle.browser_processes', return_value=[]):
                with self.assertRaisesRegex(RuntimeError, 'database unavailable'):
                    await run_agent(agent, should_stop=Mock(side_effect=RuntimeError('database unavailable')))
            agent.close.assert_awaited_once()

        asyncio.run(scenario())


class SuiteCancellationTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username='browser-cleanup')
        self.project = UiProject.objects.create(name='cleanup', owner=self.user)
        self.suite = TestSuite.objects.create(name='suite', project=self.project)
        self.execution = TestExecution.objects.create(
            project=self.project, test_suite=self.suite, executed_by=self.user,
            status='RUNNING', engine='playwright', headless=True)
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def test_suite_abort_is_observed_and_cannot_be_overwritten_by_completion(self):
        with patch('apps.ui_automation.views.stop_script_execution') as stop_script:
            response = self.client.post(f'/api/ui-automation/test-executions/{self.execution.pk}/abort/')
        self.assertEqual(response.status_code, 200)
        stop_script.assert_not_called()
        executor = test_executor.TestExecutor(test_suite=self.suite, execution=self.execution)
        with self.assertRaisesRegex(RuntimeError, '终止'):
            executor._check_suite_cancelled()
        executor.update_execution_result('SUCCESS', passed=1)
        self.execution.refresh_from_db()
        self.assertEqual(self.execution.status, 'ABORTED')

    def test_cancel_monitor_terminates_only_the_current_execution(self):
        executor = test_executor.TestExecutor(test_suite=self.suite, execution=self.execution)
        executor._cancelled = threading.Event()
        self.execution.status = 'ABORTED'
        self.execution.save(update_fields=['status'])
        done = Mock()
        done.wait.return_value = False
        with (
            patch('apps.ui_automation.test_executor.close_old_connections'),
            patch('apps.ui_automation.test_executor.owned_processes', return_value=['owned']) as owned,
            patch('apps.ui_automation.test_executor.terminate_processes') as terminate,
        ):
            executor._watch_suite_cancel(done, 'this-execution')
        self.assertTrue(executor._cancelled.is_set())
        owned.assert_called_once_with(environment=('TESTHUB_UI_RUN', 'this-execution'))
        terminate.assert_called_once_with(['owned'])
