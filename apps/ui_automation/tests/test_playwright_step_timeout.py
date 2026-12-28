"""验证引擎主动返回的超时和执行进程失去响应时的行为。"""

import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.db import connections
from django.test import SimpleTestCase, TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIClient
from selenium.common.exceptions import TimeoutException

from ..browser_processes import owned_processes
from ..models import (
    Element, LocatorStrategy, TestCase as UiCase, TestCaseExecution, TestCaseStep, TestExecution,
    TestSuite, TestSuiteTestCase, UiProject,
)
from ..scheduled_tasks import sweep_stale_suite_executions
from ..suite_worker import SupervisedBrowserSession
from ..test_executor import TestExecutor, run_single_case


def step_data(action, wait_time=0, assert_type=''):
    return {
        'step_number': 1, 'action_type': action, 'wait_time': wait_time,
        'description': 'timeout regression', 'input_value': 'value',
        'assert_type': assert_type, 'assert_value': 'value', 'action_params': {},
        'element': {'name': 'target', 'locator_strategy': 'css', 'locator_value': '#target'},
    }


class ActionTimeoutTests(SimpleTestCase):
    def setUp(self):
        self.executor = TestExecutor()
        self.executor.current_page = MagicMock()
        self.locator = MagicMock()
        self.locator.count.return_value = 1
        self.locator.text_content.return_value = 'value'
        self.locator.get_attribute.return_value = 'value'

    def test_zero_missing_and_negative_values_have_finite_action_timeout(self):
        actions = (
            ('click', '', 'click'), ('fill', '', 'fill'), ('press', '', 'press'),
            ('select', '', 'select_option'), ('check', '', 'check'),
            ('uncheck', '', 'uncheck'), ('getText', '', 'text_content'),
            ('waitFor', '', 'wait_for'), ('hover', '', 'hover'),
            ('assert', 'textContains', 'text_content'),
            ('assert', 'textEquals', 'text_content'),
            ('assert', 'hasAttribute', 'get_attribute'),
            ('assert', 'isNotVisible', 'wait_for'),
        )
        with patch('apps.ui_automation.test_executor.build_playwright_locator', return_value=self.locator):
            for wait_time in (0, None, -1):
                for action, assertion, method in actions:
                    with self.subTest(wait_time=wait_time, action=action, assertion=assertion):
                        self.locator.reset_mock()
                        result = self.executor.execute_step_playwright(step_data(action, wait_time, assertion))
                        self.assertTrue(result['success'], result.get('error'))
                        self.assertEqual(getattr(self.locator, method).call_args.kwargs['timeout'], 5000)

    def test_explicit_positive_timeout_is_preserved(self):
        with patch('apps.ui_automation.test_executor.build_playwright_locator', return_value=self.locator):
            result = self.executor.execute_step_playwright(step_data('fill', 25000))
        self.assertTrue(result['success'])
        self.locator.fill.assert_called_once_with('value', timeout=25000)

    def test_fixed_wait_zero_remains_immediate(self):
        step = {**step_data('wait'), 'element': None}
        result = self.executor.execute_step_playwright(step)
        self.assertTrue(result['success'])
        self.executor.current_page.wait_for_timeout.assert_called_once_with(0)

    def test_step_start_is_logged_before_blocking_action(self):
        step = {**step_data('wait'), 'element': None}
        observed = []
        with patch('apps.ui_automation.test_executor.logger.info') as log:
            def execute(data):
                observed.append(log.call_args.args)
                return {'step_number': 1, 'action_type': 'wait', 'success': True}
            self.executor.execute_step_playwright = execute
            result = self.executor.execute_test_case_playwright_no_db({'id': 74, 'name': 'case', 'steps': [step]})
        self.assertEqual(result['status'], 'passed')
        self.assertIn('步骤开始', observed[0][0])
        self.assertEqual(observed[0][1:4], (74, 1, 'wait'))

    def test_selenium_timeout_is_distinct_from_an_assertion_failure(self):
        driver = MagicMock()
        step = step_data('assert', assert_type='textEquals')
        driver.find_element.return_value.text = 'different'
        assertion = self.executor.execute_step_selenium(driver, step)
        self.assertFalse(assertion['success'])
        self.assertFalse(assertion.get('timed_out'))
        driver.find_element.side_effect = TimeoutException('driver did not respond')
        timeout = self.executor.execute_step_selenium(driver, step)
        self.assertFalse(timeout['success'])
        self.assertTrue(timeout['timed_out'])

    def test_supervisor_prefers_received_result_at_deadline(self):
        executor = TestExecutor(project=SimpleNamespace(base_url=''), storage_state_id=42)
        session = SupervisedBrowserSession()
        session.process = MagicMock()
        step = step_data('waitFor', 10000)
        result = {'status': 'failed', 'timed_out': True, 'error': 'Locator.wait_for: Timeout 10000ms exceeded',
                  'steps': [{'step_number': 1, 'success': False, 'timed_out': True}]}
        session.incoming.put(('step_start', step))
        session.incoming.put(('step_finish', result['steps'][0]))
        session.incoming.put(('result', result))
        # 主线程被调度回来时，步骤截止时间已过，但执行进程的响应已到达。
        with (
            patch.object(session, '_stop') as stop,
            patch('apps.ui_automation.suite_worker.time.monotonic', side_effect=[0, 0, 0, 0, 21, 21, 21]),
        ):
            self.assertEqual(session.run_case(executor, {'steps': [step]}), result)
        stop.assert_not_called()
        self.assertEqual(session.outgoing.get_nowait()['storage_state_id'], 42)


class LargeSuiteTimeoutTests(TransactionTestCase):
    def test_case_95_click_timeout_does_not_stop_later_cases(self):
        user = get_user_model().objects.create_user(username='suite-timeout-regression')
        project = UiProject.objects.create(name='timeout regression', owner=user)
        suite = TestSuite.objects.create(project=project, name='103 cases')
        cases = UiCase.objects.bulk_create([
            UiCase(project=project, created_by=user, name=f'Case {index + 1}')
            for index in range(103)
        ])
        TestSuiteTestCase.objects.bulk_create([
            TestSuiteTestCase(test_suite=suite, test_case=case, order=index)
            for index, case in enumerate(cases)
        ])
        strategy = LocatorStrategy.objects.create(name='css', description='CSS')
        missing = Element.objects.create(
            project=project, name='missing field', locator_strategy=strategy,
            locator_value='#field-that-never-appears')
        TestCaseStep.objects.bulk_create([
            TestCaseStep(test_case=case, step_number=1, action_type='click' if index == 94 else 'wait',
                         element=missing if index == 94 else None, wait_time=0,
                         description='zero timeout')
            for index, case in enumerate(cases)
        ])
        record = TestExecution.objects.create(project=project, test_suite=suite, executed_by=user)
        executor = TestExecutor(test_suite=suite, execution=record, executed_by=user, headless=True)
        started = time.monotonic()
        executor.run()
        record.refresh_from_db()
        self.assertEqual(record.status, 'FAILED')
        self.assertEqual((record.total_cases, record.passed_cases, record.failed_cases, record.skipped_cases),
                         (103, 102, 1, 0))
        blocked = record.case_executions.get(test_case=cases[94])
        self.assertEqual(blocked.status, 'failed')
        self.assertIn('Timeout 5000ms exceeded', blocked.error_message)
        self.assertIsNotNone(blocked.finished_at)
        steps = json.loads(blocked.execution_logs)
        self.assertEqual(len(steps), 1)
        self.assertTrue(steps[0]['timed_out'])
        self.assertFalse(steps[0].get('watchdog_timeout'))
        self.assertEqual(record.case_executions.filter(
            test_case__in=cases[95:], status='passed', started_at__isnull=False).count(), 8)
        self.assertLess(time.monotonic() - started, 25)


class BrowserWatchdogTests(TransactionTestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username='suite-watchdog')
        self.project = UiProject.objects.create(name='watchdog', owner=self.user)
        self.suite = TestSuite.objects.create(project=self.project, name='watchdog')
        self.execution = TestExecution.objects.create(project=self.project, test_suite=self.suite, executed_by=self.user)
        self.cases = []
        for index in range(3):
            case = UiCase.objects.create(project=self.project, created_by=self.user, name=f'case {index}')
            TestSuiteTestCase.objects.create(test_suite=self.suite, test_case=case, order=index)
            TestCaseStep.objects.create(test_case=case, step_number=1, action_type='wait', wait_time=0)
            self.cases.append(case)

    def test_playwright_wait_for_timeout_allows_next_case(self):
        locator = LocatorStrategy.objects.create(name='text')
        element = Element.objects.create(
            project=self.project, name='Missing product title', locator_strategy=locator,
            locator_value='product-title-that-does-not-exist',
        )
        self.cases[1].steps.update(action_type='waitFor', element=element, wait_time=10000)

        # 用真实 Chromium 验证等待文本可见时主动返回的超时可以继续套件。
        TestExecutor(self.suite, execution=self.execution, executed_by=self.user, headless=True).run()

        self.execution.refresh_from_db()
        self.assertEqual(self.execution.status, 'FAILED')
        self.assertEqual((self.execution.passed_cases, self.execution.failed_cases, self.execution.skipped_cases),
                         (2, 1, 0))
        current = self.execution.case_executions.get(test_case=self.cases[1])
        self.assertEqual(current.status, 'failed')
        self.assertIn('Locator.wait_for: Timeout 10000ms exceeded', current.error_message)
        step, = json.loads(current.execution_logs)
        self.assertTrue(step['timed_out'])
        self.assertFalse(step.get('watchdog_timeout'))
        self.assertEqual(self.execution.case_executions.get(test_case=self.cases[2]).status, 'passed')

    def test_blocked_step_restarts_worker_and_keeps_completed_steps(self):
        self.project.variables = [{'name': 'run_value', 'type': 'number', 'value': '${timestamp()}'}]
        self.project.save(update_fields=['variables'])
        self.cases[1].steps.update(action_type='setVariable', input_value='run_value', assert_value='456')
        TestCaseStep.objects.create(test_case=self.cases[1], step_number=2, action_type='click', wait_time=0)
        TestCaseStep.objects.create(test_case=self.cases[1], step_number=3, action_type='wait', wait_time=0)
        with patch('apps.ui_automation.variable_context._StrictFactory._evaluate_expression',
                   return_value=123) as evaluate:
            self._run_with_worker('step', expected_workers=2)
        evaluate.assert_called_once_with('timestamp()')
        current = self._assert_continued_suite()
        steps = json.loads(current.execution_logs)
        self.assertEqual([(step['step_number'], step['success']) for step in steps], [(1, True), (2, False)])
        self.assertTrue(steps[-1]['watchdog_timeout'])
        self.assertIn('步骤 2 (click) 监控超时', current.error_message)
        self.assertEqual(steps[0]['variables']['run_value'], 456)
        for case in (self.cases[0], self.cases[2]):
            execution = self.execution.case_executions.get(test_case=case)
            self.assertEqual(json.loads(execution.execution_logs)[0]['variables']['run_value'], 123)

    def test_blocked_case_setup_restarts_worker(self):
        self._run_with_worker('case', expected_workers=2)
        current = self._assert_continued_suite()
        self.assertIn('用例监控超时', current.error_message)

    def test_blocked_case_cleanup_restarts_worker_after_step_returned_timeout(self):
        self._run_with_worker('cleanup', expected_workers=2)
        current = self._assert_continued_suite()
        self.assertIn('用例监控超时', current.error_message)
        self.assertTrue(json.loads(current.execution_logs)[0]['timed_out'])

    def test_engine_returned_case_timeout_allows_next_case(self):
        self._run_with_worker('engine-timeout')
        self.execution.refresh_from_db()
        self.assertEqual((self.execution.passed_cases, self.execution.failed_cases, self.execution.skipped_cases),
                         (2, 1, 0))
        self.assertIn('page navigation timeout',
                      self.execution.case_executions.get(test_case=self.cases[1]).error_message)

    def test_ordinary_failure_allows_next_case(self):
        self._run_with_worker('assertion')
        self.execution.refresh_from_db()
        self.assertEqual(self.execution.status, 'FAILED')
        self.assertEqual((self.execution.passed_cases, self.execution.failed_cases, self.execution.skipped_cases),
                         (2, 1, 0))
        self.assertEqual(self.execution.case_executions.get(test_case=self.cases[2]).status, 'passed')

    def test_page_single_case_persists_watchdog_timeout(self):
        case = self.cases[1]
        TestCaseStep.objects.create(test_case=case, step_number=2, action_type='click', wait_time=0)
        client = APIClient()
        client.force_authenticate(self.user)
        for engine in ('playwright', 'selenium'):
            with self.subTest(engine=engine), patch(
                'apps.ui_automation.test_executor.check_engine_environment', return_value=(True, ''),
            ):
                response = self._run_with_worker('step', run=lambda: client.post(
                    f'/api/ui-automation/test-cases/{case.pk}/run/',
                    {'engine': engine, 'headless': True}, format='json',
                ))
                self.assertEqual(response.status_code, 200)
                self.assertFalse(response.data['success'])
                self.assertIn('步骤 2 (click) 监控超时', response.data['errors'][0]['details'])
                execution = TestCaseExecution.objects.get(test_case=case, engine=engine)
                self.assertEqual(execution.status, 'failed')
                self.assertIn('步骤 2 (click) 监控超时', execution.error_message)
                self.assertIsNotNone(execution.heartbeat_at)
                self.assertIsNotNone(execution.finished_at)
                self.assertIsNotNone(execution.execution_time)
                steps = json.loads(execution.execution_logs)
                self.assertEqual([step['success'] for step in steps], [True, False])
                self.assertTrue(steps[-1]['watchdog_timeout'])

    def test_single_case_persists_timeout_when_browser_close_hangs(self):
        case = self.cases[1]
        execution = TestCaseExecution.objects.create(
            status='running', test_case=case, project=self.project, created_by=self.user,
        )
        self._run_with_worker('browser-close', run=lambda: run_single_case(
            case, execution=execution, executed_by=self.user, headless=True,
        ))

        execution.refresh_from_db()
        self.assertEqual(execution.status, 'failed')
        self.assertIn('用例收尾未按时完成', execution.error_message)
        self.assertEqual([step['success'] for step in json.loads(execution.execution_logs)], [True])

    def test_single_case_stop_terminates_blocked_worker_and_keeps_completed_steps(self):
        case = self.cases[1]
        TestCaseStep.objects.create(test_case=case, step_number=2, action_type='click', wait_time=0)
        execution = TestCaseExecution.objects.create(
            status='running', test_case=case, project=self.project, created_by=self.user,
        )
        blocked = Event()

        def read_messages(stream, messages):
            try:
                for line in stream:
                    event, data = json.loads(line)
                    messages.put((event, data))
                    if event == 'step_start' and data['step_number'] == 2:
                        blocked.set()
            finally:
                messages.put(None)

        def run_case():
            try:
                return run_single_case(case, execution=execution, executed_by=self.user, headless=True)
            finally:
                connections.close_all()

        def stop_while_running():
            with ThreadPoolExecutor(max_workers=1) as executor:
                result = executor.submit(run_case)
                self.assertTrue(blocked.wait(10))
                client = APIClient()
                client.force_authenticate(self.user)
                response = client.post(f'/api/ui-automation/test-case-executions/{execution.pk}/stop/')
                self.assertEqual(response.status_code, 202, response.data)
                return result.result(timeout=10)

        # 工作者进程模拟步骤卡死，确认回收发生在步骤监控超时之前。
        with patch('apps.ui_automation.suite_worker._read_messages', side_effect=read_messages):
            result = self._run_with_worker('step', run=stop_while_running, watchdog_seconds=20)
        execution.refresh_from_db()
        self.assertEqual((result['status'], execution.status), ('aborted', 'aborted'))
        self.assertEqual([step['step_number'] for step in json.loads(execution.execution_logs)], [1])

    def _assert_continued_suite(self):
        self.execution.refresh_from_db()
        self.assertEqual(self.execution.status, 'FAILED')
        self.assertEqual(self.execution.error_message, '')
        self.assertEqual((self.execution.total_cases, self.execution.passed_cases, self.execution.failed_cases,
                          self.execution.skipped_cases), (3, 2, 1, 0))
        current = self.execution.case_executions.get(test_case=self.cases[1])
        self.assertEqual(current.status, 'failed')
        self.assertIsNotNone(current.finished_at)
        following = self.execution.case_executions.get(test_case=self.cases[2])
        self.assertEqual(following.status, 'passed')
        self.assertGreaterEqual(following.started_at, current.finished_at)
        return current

    def _run_with_worker(self, failure, expected_workers=1, run=None, watchdog_seconds=0.5):
        # 启动真实子进程和子进程内的执行循环，替换浏览器调用以稳定复现永不返回。
        worker_script = """
import os
import subprocess
import sys
import time

import django
django.setup()

from apps.ui_automation import test_executor
from apps.ui_automation.suite_worker import main

failure = sys.argv[1]

def run_case(session, executor, plan):
    if executor.engine == 'selenium':
        return executor.execute_test_case_selenium_no_db(None, plan)
    if plan['name'] != 'case 1':
        return executor.execute_test_case_playwright_no_db(plan)
    if failure == 'case':
        hang()
    if failure == 'engine-timeout':
        raise test_executor.PlaywrightTimeoutError('page navigation timeout')
    result = executor.execute_test_case_playwright_no_db(plan)
    if failure == 'cleanup':
        hang()
    return result

def hang():
    subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
    time.sleep(60)

original_execute_step = test_executor.TestExecutor._execute_step_playwright

def execute_step(executor, step):
    if step['action_type'] == 'click':
        hang()
    if step['id'] == int(os.environ['TEST_STEP_ID']):
        if failure == 'assertion':
            return {'step_number': 1, 'success': False, 'error': 'ordinary assertion failure'}
        if failure == 'cleanup':
            return {'step_number': 1, 'success': False, 'timed_out': True, 'error': 'engine timeout'}
    if step['action_type'] == 'setVariable':
        return original_execute_step(executor, step)
    return {'step_number': step['step_number'], 'success': True}

test_executor.PlaywrightSession.run_case = run_case
test_executor.SeleniumSession.run_case = run_case
test_executor.TestExecutor._execute_step_playwright = execute_step
test_executor.TestExecutor._execute_step_selenium = lambda executor, driver, step: execute_step(executor, step)
if failure == 'browser-close':
    test_executor.PlaywrightSession._close = lambda session: hang()
main()
"""
        popen = subprocess.Popen
        processes = []

        def start_worker(command, **kwargs):
            for previous, _ in processes:
                self.assertIsNotNone(previous.poll())
            kwargs['env']['TEST_STEP_ID'] = str(self.cases[1].steps.get(step_number=1).pk)
            process = popen([command[0], '-u', '-c', worker_script, failure], **kwargs)
            processes.append((process, kwargs['env']['TESTHUB_UI_WORKER']))
            return process

        with (
            patch('apps.ui_automation.suite_worker.subprocess.Popen', side_effect=start_worker),
            patch('apps.ui_automation.suite_worker.step_watchdog_timeout', return_value=watchdog_seconds),
            patch('apps.ui_automation.suite_worker.CASE_SETUP_SECONDS', 3),
            patch('apps.ui_automation.suite_worker.CASE_CLEANUP_SECONDS', 1),
        ):
            if run is None:
                result = TestExecutor(self.suite, execution=self.execution, executed_by=self.user, headless=True).run()
            else:
                result = run()
        self.assertEqual(len(processes), expected_workers)
        for process, marker in processes:
            self.assertIsNotNone(process.poll())
            self.assertFalse(owned_processes(environment=('TESTHUB_UI_WORKER', marker)))
        return result

    def test_stale_recovery_preserves_finished_cases(self):
        now = timezone.now()
        self.execution.status = 'RUNNING'
        self.execution.started_at = now - timedelta(minutes=10)
        self.execution.heartbeat_at = now - timedelta(minutes=3)
        self.execution.save()
        fresh = TestExecution.objects.create(
            project=self.project, test_suite=self.suite, status='RUNNING',
            started_at=self.execution.started_at, heartbeat_at=now,
        )
        for case, status in zip(self.cases, ('passed', 'running', 'pending')):
            TestCaseExecution.objects.create(
                test_case=case, suite_execution=self.execution, test_suite=self.suite,
                project=self.project, created_by=self.user, status=status,
            )
        self.assertEqual(sweep_stale_suite_executions(), 1)
        self.assertEqual(sweep_stale_suite_executions(), 0)
        self.execution.refresh_from_db()
        fresh.refresh_from_db()
        self.assertEqual(fresh.status, 'RUNNING')
        self.assertEqual(self.execution.status, 'FAILED')
        self.assertEqual((self.execution.passed_cases, self.execution.failed_cases, self.execution.skipped_cases),
                         (1, 1, 1))
        self.assertCountEqual(self.execution.case_executions.values_list('status', flat=True),
                              ['passed', 'failed', 'skipped'])
