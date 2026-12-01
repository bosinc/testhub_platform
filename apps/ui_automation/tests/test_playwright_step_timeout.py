"""旧步骤的零等待值不能转换成 Playwright 的无限动作超时。"""

import json
import time
import uuid
from threading import Timer
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TransactionTestCase

from ..browser_processes import owned_processes, terminate_processes
from ..models import (
    Element, LocatorStrategy, TestCase as UiCase, TestCaseStep, TestExecution,
    TestSuite, TestSuiteTestCase, UiProject,
)
from ..test_executor import TestExecutor, _launch_playwright_browser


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


class LargeSuiteTimeoutTests(TransactionTestCase):
    def test_case_95_times_out_and_remaining_cases_complete(self):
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
            TestCaseStep(test_case=case, step_number=1, action_type='fill' if index == 94 else 'wait',
                         element=missing if index == 94 else None, wait_time=0,
                         input_value='test' if index == 94 else '', description='zero timeout')
            for index, case in enumerate(cases)
        ])
        record = TestExecution.objects.create(project=project, test_suite=suite, executed_by=user)
        marker = uuid.uuid4().hex
        executor = TestExecutor(test_suite=suite, execution=record, executed_by=user, headless=True)
        executor.browser_env = {'TESTHUB_UI_RUN': marker}
        executor.get_test_cases()
        # 回归出现时可强制打断无限等待，测试不会永久占用浏览器。
        guard = Timer(25, lambda: terminate_processes(
            owned_processes(environment=('TESTHUB_UI_RUN', marker))))
        guard.daemon = True
        guard.start()
        started = time.monotonic()
        try:
            with patch('apps.ui_automation.test_executor._launch_playwright_browser',
                       wraps=_launch_playwright_browser) as launch:
                executor.run_with_playwright()
            self.assertEqual(launch.call_count, 1)
        finally:
            guard.cancel()
            guard.join()
        record.refresh_from_db()
        self.assertEqual(record.status, 'FAILED')
        self.assertEqual((record.total_cases, record.passed_cases, record.failed_cases), (103, 102, 1))
        blocked = record.case_executions.get(test_case=cases[94])
        self.assertEqual(blocked.status, 'failed')
        self.assertIn('Timeout 5000ms exceeded', blocked.error_message)
        self.assertIsNotNone(blocked.finished_at)
        self.assertEqual(len(json.loads(blocked.execution_logs)), 1)
        self.assertEqual(record.case_executions.filter(test_case__in=cases[95:], status='passed').count(), 8)
        self.assertLess(time.monotonic() - started, 25)
