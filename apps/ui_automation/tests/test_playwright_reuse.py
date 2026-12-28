"""验证启动次数、Context 隔离以及浏览器恢复后的执行记录。"""

import asyncio
import os
import subprocess
import threading
from types import SimpleNamespace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, Mock, patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TransactionTestCase, override_settings
from rest_framework.test import APIClient

from .. import scheduled_tasks
from ..models import (
    TestCase as UiCase, TestCaseStep, TestCaseExecution, TestExecution,
    StorageState, TestSuite, TestSuiteTestCase, UiProject, UiScheduledTask,
)
from ..playwright_engine import PlaywrightTestEngine
from ..suite_worker import SupervisedBrowserSession
from ..test_executor import BrowserStartupError, PlaywrightSession, TestExecutor, _run_case_playwright


class PlaywrightReuseTests(SimpleTestCase):
    def setUp(self):
        self.launcher = patch('apps.ui_automation.test_executor._launch_playwright_browser')
        self.launch = self.launcher.start()
        self.addCleanup(self.launcher.stop)
        self.browser = MagicMock()
        self.browser.is_connected.return_value = True
        self.launch.return_value = self.browser
        self.runtime = patch('apps.ui_automation.test_executor.sync_playwright', return_value=MagicMock())
        self.playwright = self.runtime.start()
        self.addCleanup(self.runtime.stop)
        self.processes = patch('apps.ui_automation.test_executor.owned_processes', return_value=[])
        self.processes.start()
        self.addCleanup(self.processes.stop)
        self.executor = TestExecutor(project=SimpleNamespace(base_url=''))
        self.executor.execute_test_case_playwright_no_db = Mock(return_value={'status': 'passed'})
        self.case_data = {'project_id': 1}

    def test_environment_check_does_not_start_playwright(self):
        ready, error = PlaywrightTestEngine.check_execution_environment_sync('chrome')
        self.assertTrue(ready, error)
        self.assertTrue(asyncio.run(PlaywrightTestEngine.check_execution_environment('firefox'))[0])
        self.playwright.assert_not_called()
        self.launch.assert_not_called()

    def test_browser_is_reused_and_context_is_created_and_closed_for_each_case(self):
        contexts = [MagicMock(), MagicMock()]
        self.browser.new_context.side_effect = contexts
        with PlaywrightSession('chrome', True) as session:
            session.run_case(self.executor, self.case_data)
            contexts[0].close.assert_called_once()
            self.browser.close.assert_not_called()
            session.run_case(self.executor, self.case_data)
        self.launch.assert_called_once()
        self.assertEqual(self.browser.new_context.call_count, 2)
        for context in contexts:
            context.close.assert_called_once()
        self.browser.close.assert_called_once()

    def test_all_browser_calls_run_on_one_thread_and_caller_has_no_event_loop(self):
        threads = []
        self.launch.side_effect = lambda *args, **kwargs: (threads.append(threading.get_ident()), self.browser)[1]
        self.executor.execute_test_case_playwright_no_db.side_effect = lambda data: threads.append(threading.get_ident())
        with PlaywrightSession('chrome', True) as session:
            session.run_case(self.executor, self.case_data)
            with self.assertRaises(RuntimeError):
                asyncio.get_running_loop()
            session.run_case(self.executor, self.case_data)
        self.assertEqual(len(set(threads)), 1)
        self.assertNotEqual(threads[0], threading.get_ident())

    def test_closes_context_replaced_by_storage_state_step(self):
        initial, replacement = MagicMock(), MagicMock()
        self.browser.new_context.return_value = initial

        def switch(data):
            self.executor.context.close()
            self.executor.context = replacement
            return {'status': 'passed'}

        self.executor.execute_test_case_playwright_no_db.side_effect = switch
        with PlaywrightSession('chrome', True) as session:
            session.run_case(self.executor, self.case_data)
        initial.close.assert_called_once()
        replacement.close.assert_called_once()

    def test_context_close_failure_restarts_browser_for_next_case(self):
        failed, next_context = MagicMock(), MagicMock()
        failed.close.side_effect = RuntimeError('context disconnected')
        first_browser, next_browser = self.browser, MagicMock()
        first_browser.new_context.return_value = failed
        next_browser.new_context.return_value = next_context
        self.launch.side_effect = [first_browser, next_browser]
        with PlaywrightSession('chrome', True) as session:
            session.run_case(self.executor, self.case_data)
            session.run_case(self.executor, self.case_data)
        self.assertEqual(self.launch.call_count, 2)
        first_browser.close.assert_called_once()
        next_context.close.assert_called_once()

    def test_browser_crash_restarts_only_for_next_case(self):
        next_browser = MagicMock()
        self.launch.side_effect = [self.browser, next_browser]
        with PlaywrightSession('chrome', True) as session:
            session.run_case(self.executor, self.case_data)
            self.browser.is_connected.return_value = False
            session.run_case(self.executor, self.case_data)
        self.assertEqual(self.launch.call_count, 2)
        self.assertEqual(self.executor.execute_test_case_playwright_no_db.call_count, 2)

    def test_case_exception_does_not_retry_actions_and_next_case_can_run(self):
        self.executor.execute_test_case_playwright_no_db.side_effect = [
            RuntimeError('navigation failed'), {'status': 'passed'}]
        with PlaywrightSession('chrome', True) as session:
            with self.assertRaisesRegex(RuntimeError, 'navigation failed'):
                session.run_case(self.executor, self.case_data)
            session.run_case(self.executor, self.case_data)
        self.assertEqual(self.launch.call_count, 2)
        self.assertEqual(self.executor.execute_test_case_playwright_no_db.call_count, 2)

    def test_empty_session_does_not_start_driver_or_browser(self):
        with PlaywrightSession('chrome', True):
            pass
        self.playwright.assert_not_called()
        self.launch.assert_not_called()

    def test_single_case_launches_once_and_closes_before_return(self):
        _run_case_playwright(self.executor, self.case_data)
        self.launch.assert_called_once()
        self.browser.new_context.return_value.close.assert_called_once()
        self.browser.close.assert_called_once()

    def test_cancel_during_launch_prevents_case_steps(self):
        self.executor._cancelled = threading.Event()
        self.launch.side_effect = lambda *args, **kwargs: (self.executor._cancelled.set(), self.browser)[1]
        with PlaywrightSession('chrome', True) as session:
            with self.assertRaisesRegex(RuntimeError, '终止'):
                session.run_case(self.executor, self.case_data)
        self.executor.execute_test_case_playwright_no_db.assert_not_called()
        self.browser.close.assert_called_once()

    def test_context_close_timeout_uses_current_run_marker(self):
        # 缩短定时器等待，仅验证卡住的 Context 被回收信号打断。
        close_released = threading.Event()
        self.browser.new_context.return_value.close.side_effect = lambda: close_released.wait(2)
        timer = threading.Timer
        with (
            patch('apps.ui_automation.test_executor.Timer',
                  side_effect=lambda interval, callback, **kwargs: timer(0.02, callback, **kwargs)),
            patch.object(PlaywrightSession, '_terminate_browser_processes',
                         side_effect=close_released.set) as terminate,
        ):
            with PlaywrightSession('chrome', True) as session:
                session.run_case(self.executor, self.case_data)
        terminate.assert_called_once()
        self.assertTrue(close_released.is_set())


class PlaywrightReuseIntegrationTests(TransactionTestCase):
    def setUp(self):
        environment = patch.dict(os.environ)
        environment.start()
        self.addCleanup(environment.stop)
        os.environ.pop('DJANGO_ALLOW_ASYNC_UNSAFE', None)
        self.user = get_user_model().objects.create_user(username='playwright-reuse')
        self.project = UiProject.objects.create(name='reuse', owner=self.user)
        self.cases = [UiCase.objects.create(name=f'case {index}', project=self.project,
                                           created_by=self.user) for index in range(2)]
        for case in self.cases:
            TestCaseStep.objects.create(test_case=case, step_number=1, action_type='wait', input_value='0')
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    @staticmethod
    def result(executor, case):
        return {'status': 'passed', 'error': '', 'steps': [{'success': True}], 'screenshots': []}

    def test_real_browser_reuses_process_but_isolates_cookie_and_storage(self):
        from ..test_executor import _launch_playwright_browser
        observations = []
        owner_threads = []

        def inspect_case(executor, case):
            page = executor.current_page
            page.route('https://testhub.test/**',
                       lambda route: route.fulfill(body='<html><body>test</body></html>', content_type='text/html'))
            page.goto('https://testhub.test/')
            observations.append((
                page.context.cookies(),
                page.evaluate('localStorage.getItem("previous")'),
                page.evaluate('sessionStorage.getItem("previous")'),
            ))
            page.context.add_cookies([{'name': 'previous', 'value': '1', 'url': 'https://testhub.test/'}])
            page.evaluate('localStorage.setItem("previous", "1"); sessionStorage.setItem("previous", "1")')
            owner_threads.append(threading.get_ident())
            return self.result(executor, case)

        with patch('apps.ui_automation.test_executor._launch_playwright_browser',
                   wraps=_launch_playwright_browser) as launch:
            with PlaywrightSession('chrome', True) as session:
                for case in self.cases:
                    executor = TestExecutor(project=self.project)
                    executor.execute_test_case_playwright_no_db = lambda data: inspect_case(executor, data)
                    session.run_case(executor, {'project_id': self.project.pk})
                    self.assertEqual(UiCase.objects.count(), 2)
        self.assertEqual(launch.call_count, 1)
        self.assertEqual(observations, [([], None, None), ([], None, None)])
        self.assertEqual(len(set(owner_threads)), 1)
        self.assertNotIn('DJANGO_ALLOW_ASYNC_UNSAFE', os.environ)

    def test_scheduled_case_batch_launches_once_and_persists_each_result(self):
        task = UiScheduledTask.objects.create(
            name='batch', project=self.project, created_by=self.user,
            task_type='TEST_CASE', trigger_type='INTERVAL', interval_seconds=600,
            engine='playwright', browser='chrome', headless=True,
            test_cases=[case.pk for case in self.cases])
        records = [TestCaseExecution.objects.create(
            project=self.project, test_case=case, created_by=self.user,
            scheduled_task=task, execution_source='scheduled', status='pending')
            for case in self.cases]
        with (
            patch('apps.ui_automation.suite_worker.subprocess.Popen', wraps=subprocess.Popen) as start_worker,
            patch('apps.ui_automation.views.UiScheduledTaskViewSet._send_task_notification'),
        ):
            scheduled_tasks._run_task(task.pk, None, [record.pk for record in records],
                                      {'engine': 'playwright', 'browser': 'chrome', 'headless': True})
        start_worker.assert_called_once()
        self.assertEqual(TestCaseExecution.objects.filter(status='passed').count(), 2)
        task.refresh_from_db()
        self.assertEqual(task.successful_runs, 1)
        self.assertNotIn('DJANGO_ALLOW_ASYNC_UNSAFE', os.environ)

    def test_suite_launches_once_and_preserves_case_records(self):
        suite = TestSuite.objects.create(project=self.project, name='suite')
        for index, case in enumerate(self.cases):
            TestSuiteTestCase.objects.create(test_suite=suite, test_case=case, order=index)
        record = TestExecution.objects.create(project=self.project, test_suite=suite, executed_by=self.user)
        executor = TestExecutor(test_suite=suite, execution=record, executed_by=self.user)
        executor.get_test_cases()
        browser = MagicMock()
        with (
            patch('apps.ui_automation.test_executor._launch_playwright_browser', return_value=browser) as launch,
            patch.object(TestExecutor, 'execute_test_case_playwright_no_db', self.result),
        ):
            executor.run_with_playwright()
        launch.assert_called_once()
        self.assertEqual(browser.new_context.call_count, 2)
        self.assertEqual(record.case_executions.filter(status='passed').count(), 2)
        record.refresh_from_db()
        self.assertEqual(record.status, 'SUCCESS')
        self.assertNotIn('DJANGO_ALLOW_ASYNC_UNSAFE', os.environ)

    def test_page_records_browser_start_failure_reported_by_worker(self):
        with patch.object(SupervisedBrowserSession, 'run_case',
                          side_effect=BrowserStartupError('Chromium missing system libraries')) as run:
            response = self.client.post(
                f'/api/ui-automation/test-cases/{self.cases[0].pk}/run/',
                {'engine': 'playwright', 'headless': True}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.data['success'])
        run.assert_called_once()
        record = TestCaseExecution.objects.latest('id')
        self.assertEqual(record.status, 'failed')
        self.assertIn('missing system libraries', record.error_message)

    def test_page_passes_selected_login_state_to_the_single_launch(self):
        browser = MagicMock()

        def run_case(executor, plan):
            # 登录态保存在测试事务的数据库中，直接调用浏览器会话验证加载行为。
            with PlaywrightSession(executor.browser, executor.headless) as session:
                return session.run_case(executor, plan)

        with TemporaryDirectory() as directory, override_settings(MEDIA_ROOT=directory):
            state = StorageState.objects.create(project=self.project, name='selected login')
            state.write_content(b'{"cookies": [], "origins": []}')
            self.assertTrue(Path(state.file.path).exists())
            with (
                patch('apps.ui_automation.test_executor._launch_playwright_browser',
                      return_value=browser) as launch,
                patch.object(TestExecutor, 'execute_test_case_playwright_no_db', self.result),
                patch.object(SupervisedBrowserSession, 'run_case', side_effect=run_case),
            ):
                response = self.client.post(
                    f'/api/ui-automation/test-cases/{self.cases[0].pk}/run/',
                    {'engine': 'playwright', 'headless': True, 'storage_state_id': state.pk},
                    format='json')
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.data['success'])
            launch.assert_called_once()
            self.assertEqual(browser.new_context.call_args.kwargs['storage_state'], state.file.path)
