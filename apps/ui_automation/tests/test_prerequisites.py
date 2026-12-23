"""有序引用的写入保护、快照与实际步骤循环。"""
import json
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.db import close_old_connections, connection
from django.test import TestCase, TransactionTestCase, override_settings, skipUnlessDBFeature
from django.test.utils import CaptureQueriesContext
from PIL import Image
from rest_framework.test import APIClient

from apps.ui_automation.case_plans import build_case_plan, build_case_plans
from apps.ui_automation.models import (
    Element, LocatorStrategy, TestCase as UiCase, TestCaseExecution, TestCasePrerequisite,
    TestCaseStep, TestExecution, TestSuite, TestSuiteTestCase, UiProject,
)
from apps.ui_automation.prerequisites import prerequisite_ids
from apps.ui_automation.test_executor import TestExecutor, run_single_case
from apps.ui_automation.variable_context import UiVariableContext


class CaseFixture:
    base = '/api/ui-automation/test-cases/'

    def setUp(self):
        self.user = get_user_model().objects.create_user(username='prerequisite-owner')
        self.project = UiProject.objects.create(name='UI', owner=self.user)
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.login = self.case('登录')
        self.order = self.case('创建订单')
        self.main = self.case('修改订单')
        self.other = self.case('取消订单')

    def case(self, name, project=None, empty=False):
        case = UiCase.objects.create(name=name, project=project or self.project, created_by=self.user)
        if not empty:
            TestCaseStep.objects.create(test_case=case, step_number=1, action_type='wait', wait_time=0,
                                        description=name)
        return case

    def url(self, case):
        return f'{self.base}{case.pk}/'

    def update(self, case, **fields):
        return self.client.patch(self.url(case), fields, format='json')

    def link(self, case, *items):
        response = self.update(case, prerequisite_case_ids=[item.pk for item in items])
        self.assertEqual(response.status_code, 200, response.data)
        return response.data


class PrerequisiteWriteTests(CaseFixture, TestCase):
    def test_order_create_preserve_clear_and_selector_only_annotation(self):
        ids = [self.order.pk, self.login.pk]
        response = self.client.post(self.base, {
            'name': '新用例', 'project': self.project.pk, 'prerequisite_case_ids': ids,
            'steps': [{'action_type': 'wait'}],
        }, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        case = UiCase.objects.get(pk=response.data['id'])
        self.assertEqual([item['id'] for item in response.data['prerequisites']], ids)
        self.assertEqual(self.update(case, name='重命名').status_code, 200)
        self.assertEqual(prerequisite_ids(case), ids)
        self.link(case, self.login, self.order)
        self.assertEqual(prerequisite_ids(case), ids[::-1])
        self.assertEqual(self.client.get(self.url(self.login)).data['dependents'], [{'id': case.pk, 'name': '重命名'}])
        for params in ({}, {'prerequisite_candidates': 1}):
            tree = self.client.get(self.base + 'tree/', {'project': self.project.pk, **params}).data
            node = next(item for item in tree if item['id'] == case.pk)
            self.assertEqual(node['steps_count'], 1)
            self.assertEqual(node.get('has_prerequisites'), True if params else None)
        self.link(case)
        self.assertEqual(prerequisite_ids(case), [])

    def test_both_nesting_directions_invalid_ids_and_other_project(self):
        foreign = self.case('跨项目', UiProject.objects.create(name='其他', owner=self.user))
        empty = self.case('空草稿', empty=True)
        self.link(self.main, self.login)
        self.link(self.other, self.login)
        for case, ids in [(self.login, [self.order.pk]), (self.order, [self.main.pk]),
                          (self.login, [self.main.pk]), (empty, [self.order.pk]),
                          *[(self.main, value) for value in ([foreign.pk], [empty.pk], [self.main.pk],
                                                            [self.login.pk] * 2, [0], [True], ['1'], None, 1)]]:
            with self.subTest(case=case, ids=ids):
                response = self.update(case, name='应回滚', prerequisite_case_ids=ids)
                self.assertEqual(response.status_code, 400, response.data)
        self.assertFalse(UiCase.objects.filter(name='应回滚').exists())
        self.assertEqual(prerequisite_ids(self.main), [self.login.pk])
        self.assertEqual(prerequisite_ids(self.login), [])

    def test_final_state_protects_last_step_and_referenced_delete(self):
        self.link(self.main, self.login)
        self.link(self.other, self.login)
        for case in (self.main, self.login):
            step_id = case.steps.get().pk
            self.assertEqual(self.update(case, steps=[]).status_code, 400)
            self.assertEqual(self.update(case, step_ops=[{'op': 'delete', 'step_id': step_id}]).status_code, 400)
            response = self.client.delete(f'/api/ui-automation/test-case-steps/{step_id}/')
            self.assertEqual(response.status_code, 400)
            self.assertTrue(case.steps.exists())
        response = self.client.delete(self.url(self.login))
        self.assertEqual(response.status_code, 400)
        self.assertIn(self.main.name, response.data['detail'])
        self.assertIn(self.other.name, response.data['detail'])
        self.assertEqual(self.update(self.main, steps=[], prerequisite_case_ids=[]).status_code, 200)
        self.assertFalse(self.main.steps.exists())
        self.assertEqual(self.client.delete(self.url(self.other)).status_code, 204)
        self.assertEqual(self.client.delete(self.url(self.login)).status_code, 204)

    def test_copy_is_atomic_and_shares_only_targets(self):
        self.link(self.main, self.order, self.login)
        url = self.url(self.main) + 'copy_case/'
        before = UiCase.objects.count()
        with patch.object(TestCasePrerequisite.objects, 'bulk_create', side_effect=RuntimeError('写入失败')):
            self.assertEqual(self.client.post(url).status_code, 500)
        self.assertEqual(UiCase.objects.count(), before)
        self.assertEqual(TestCaseStep.objects.count(), before)
        response = self.client.post(url)
        self.assertEqual(response.status_code, 201, response.data)
        copied = UiCase.objects.get(pk=response.data['id'])
        self.assertEqual(copied.status, 'draft')
        self.assertEqual(prerequisite_ids(copied), [self.order.pk, self.login.pk])
        self.assertNotEqual(copied.steps.get().pk, self.main.steps.get().pk)
        self.assertEqual(UiCase.objects.count(), before + 1)


class PrerequisiteConcurrencyTests(CaseFixture, TransactionTestCase):
    @skipUnlessDBFeature('has_select_for_update')
    def test_concurrent_opposite_references_only_one_can_commit(self):
        barrier = Barrier(2)

        def link(source, target):
            close_old_connections()
            try:
                client = APIClient()
                client.force_authenticate(self.user)
                barrier.wait(timeout=10)
                return client.patch(self.url(source), {'prerequisite_case_ids': [target.pk]}, format='json').status_code
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [pool.submit(link, self.main, self.login), pool.submit(link, self.login, self.main)]
            self.assertEqual(sorted(result.result(timeout=20) for result in results), [200, 400])
        self.assertEqual(TestCasePrerequisite.objects.count(), 1)


class PrerequisiteExecutionTests(CaseFixture, TestCase):
    def suite(self, *cases, engine='selenium'):
        suite = TestSuite.objects.create(name='回归', project=self.project)
        for index, case in enumerate(cases):
            TestSuiteTestCase.objects.create(test_suite=suite, test_case=case, order=index)
        record = TestExecution.objects.create(project=self.project, test_suite=suite, executed_by=self.user)
        executor = TestExecutor(suite, engine=engine, execution=record, executed_by=self.user)
        executor.get_test_cases()
        return executor

    def test_shared_snapshot_read_once_and_independent_runtime_copies(self):
        self.link(self.main, self.login, self.order)
        self.link(self.other, self.login, self.order)
        self.login.steps.update(action_params={'options': ['初始值']})
        with CaptureQueriesContext(connection) as queries:
            first, second, standalone = build_case_plans(
                self.project.pk, [self.main, self.other, self.login], 'playwright')
        self.assertEqual(sum(TestCaseStep._meta.db_table in query['sql'] for query in queries), 1)
        first['steps'][0]['action_params']['options'].append('运行时')
        self.assertEqual(second['steps'][0]['action_params']['options'], ['初始值'])
        self.assertEqual([step['step_number'] for step in first['steps']], [1, 2, 3])
        self.assertEqual([step['is_prerequisite'] for step in first['steps']], [True, True, False])
        self.assertFalse(standalone['steps'][0]['is_prerequisite'])
        self.assertEqual(self.main.steps.get().step_number, 1)

    def test_failure_breaks_at_four_and_screenshot_and_error_use_plan(self):
        media_root = self.enterContext(TemporaryDirectory())
        self.enterContext(override_settings(MEDIA_ROOT=media_root))
        png = BytesIO()
        Image.new('RGB', (1920, 1080), '#eeeeee').save(png, format='PNG')
        self.link(self.main, self.login, self.order)
        for case in (self.login, self.main):
            TestCaseStep.objects.create(test_case=case, step_number=2, action_type='wait', wait_time=0)
        element = Element.objects.create(name='前置按钮', project=self.project, locator_value='#btn',
                                         locator_strategy=LocatorStrategy.objects.create(name='css'))
        TestCaseStep.objects.create(test_case=self.order, step_number=2, action_type='click', element=element,
                                    input_value='{{missing}}')
        TestCaseStep.objects.create(test_case=self.order, step_number=3, action_type='wait', wait_time=0)
        for engine in ('playwright', 'selenium'):
            driver = Mock()
            driver.screenshot.return_value = driver.get_screenshot_as_png.return_value = png.getvalue()

            def run(executor, plan):
                # 运行时编辑不会改变错误定位或本次实际执行内容。
                executor.current_page = driver
                if engine == 'playwright':
                    return executor.execute_test_case_playwright_no_db(plan)
                return executor.execute_test_case_selenium_no_db(driver, plan)

            with self.subTest(engine=engine), patch('apps.ui_automation.test_executor.check_engine_environment',
                                                    return_value=(True, '')), patch(
                    f'apps.ui_automation.test_executor._run_case_{engine}', side_effect=run):
                response = self.client.post(self.url(self.main) + 'run/', {'engine': engine, 'headless': True}, format='json')
                self.assertEqual(response.status_code, 200, response.data)
                logs = json.loads(response.data['logs'])
                self.assertEqual([step['step_number'] for step in logs], [1, 2, 3, 4])
                self.assertTrue(all(step['is_prerequisite'] for step in logs))
                self.assertFalse(logs[-1]['success'])
                self.assertEqual(response.data['screenshots'][0]['step_number'], 4)
                self.assertNotIn('is_prerequisite', response.data['screenshots'][0])
                self.assertEqual(response.data['errors'][0]['element'], element.name)
                self.assertIn('4/7', response.data['errors'][0]['message'])
                execution = TestCaseExecution.objects.get(test_case=self.main)
                url = execution.screenshots[0]['url']
                self.assertEqual(url, response.data['screenshots'][0]['url'])
                self.assertTrue(url.startswith(f'{settings.MEDIA_URL}ui-automation/screenshots/{execution.pk}/'))
                name = url.removeprefix(settings.MEDIA_URL)
                self.assertLess(default_storage.size(name), len(png.getvalue()))
                with default_storage.open(name) as file, Image.open(file) as screenshot:
                    self.assertEqual(screenshot.format, 'WEBP')
                    self.assertEqual(screenshot.size, (1920, 1080))
                legacy_name = default_storage.save(
                    f'ui-case-screenshots/{execution.pk}/old.png', ContentFile(png.getvalue()))
                with self.captureOnCommitCallbacks(execute=True):
                    execution.delete()
                    self.assertTrue(default_storage.exists(name))
                self.assertFalse(default_storage.exists(name))
                self.assertFalse(default_storage.exists(legacy_name))

    def test_variable_propagation_overwrite_and_reset_on_both_engines(self):
        self.link(self.main, self.login, self.order)
        for case, name, value in [(self.login, 'orderNo', 'first'), (self.order, 'orderNo', 'second'),
                                  (self.main, 'copy', '{{orderNo}}')]:
            case.steps.update(action_type='setVariable', input_value=name, assert_value=value)
        for engine in ('playwright', 'selenium'):
            executor = TestExecutor(project=self.project, engine=engine)
            executor.variables = UiVariableContext(run={'orderNo': 'original'})
            plan = executor._build_case_data(self.main)
            result = (executor.execute_test_case_playwright_no_db(plan) if engine == 'playwright'
                      else executor.execute_test_case_selenium_no_db(Mock(), plan))
            self.assertEqual(result['status'], 'passed', result)
            self.assertEqual(result['steps'][-1]['variables']['copy'], 'second')
            self.assertEqual(executor.variables.values, {'orderNo': 'original'})
            self.assertFalse(executor.variables.strict)

    def test_real_playwright_public_prerequisite_failure_only_stops_first_chain(self):
        from apps.ui_automation.playwright_engine import build_playwright_locator

        self.link(self.main, self.login, self.order)
        self.link(self.other, self.login, self.order)
        element = Element.objects.create(project=self.project, name='订单号', locator_value='#order',
                                         locator_strategy=LocatorStrategy.objects.create(name='css'))
        self.login.steps.update(action_type='navigate', input_value='data:text/html,<span id="order">OD-123</span>')
        TestCaseStep.objects.create(test_case=self.login, step_number=2, action_type='getText',
                                    element=element, assert_value='orderNo', wait_time=300)
        self.order.steps.update(action_type='setVariable', input_value='actual', assert_value='{{orderNo}}')
        for case in (self.main, self.other):
            case.steps.update(action_type='assert', element=element, assert_type='textEquals', assert_value='{{actual}}')
        executor = self.suite(self.main, self.other, engine='playwright')
        executor.headless = True
        pages = []

        # 只让第一次登录找不到目标，其余步骤使用真实页面、定位器和变量解析。
        def locator(page, strategy, value, options):
            pages.append(page)
            return build_playwright_locator(page, strategy, '#missing' if len(pages) == 1 else value, options)

        with patch('apps.ui_automation.test_executor.build_playwright_locator', side_effect=locator):
            executor.run_with_playwright()
        record = executor.execution
        self.assertEqual((record.total_cases, record.failed_cases, record.passed_cases, record.skipped_cases), (2, 1, 1, 0))
        first = record.case_executions.get(test_case=self.main)
        second = record.case_executions.get(test_case=self.other)
        self.assertEqual([step['success'] for step in json.loads(first.execution_logs)], [True, False])
        logs = json.loads(second.execution_logs)
        self.assertEqual([step['is_prerequisite'] for step in logs], [True, True, True, False])
        self.assertEqual(logs[-1]['variables']['actual'], 'OD-123')
        self.assertIsNot(pages[0], pages[1])
        self.assertIs(pages[1], pages[2])
        self.assertEqual(record.case_executions.count(), 2)
        self.login.refresh_from_db()
        self.assertEqual(self.login.status, 'draft')

    def test_selenium_shared_prerequisite_reruns_after_failure_with_isolated_drivers(self):
        self.link(self.main, self.login, self.order)
        self.link(self.other, self.login, self.order)
        executor = self.suite(self.main, self.other, self.login)
        drivers = [Mock() for _ in range(3)]
        executor.create_selenium_driver = Mock(side_effect=drivers)
        seen = []

        def run(driver, plan):
            self.assertNotIn('temporary', executor.variables.values)
            seen.append((driver, [step['description'] for step in plan['steps']]))
            if driver is drivers[0]:
                self.login.steps.update(description='新版登录')
                executor.variables.set_temporary('temporary', 'first')
                raise RuntimeError('首次登录失败')
            return executor.execute_test_case_selenium_no_db(driver, plan)

        with patch('apps.ui_automation.test_executor._execute_selenium_case',
                   side_effect=lambda _, driver, plan: run(driver, plan)):
            executor.run_with_selenium()
        self.assertEqual(seen, [(drivers[0], ['登录', '创建订单', '修改订单']),
                                (drivers[1], ['登录', '创建订单', '取消订单']), (drivers[2], ['登录'])])
        for driver in drivers:
            driver.quit.assert_called_once()
        self.assertEqual(build_case_plan(self.other, 'selenium')['steps'][0]['description'], '新版登录')
        result = executor.execution
        self.assertEqual((result.total_cases, result.passed_cases, result.failed_cases, result.skipped_cases), (3, 2, 1, 0))
        self.assertEqual(result.case_executions.count(), 3)
        self.assertFalse(json.loads(result.case_executions.get(test_case=self.login).execution_logs)[0]['is_prerequisite'])

    def test_invalid_selenium_chain_fails_before_browser_and_next_case_runs(self):
        self.link(self.main, self.login, self.order)
        self.order.steps.update(action_type='storageState')
        executor = self.suite(self.main, self.other)
        executor.create_selenium_driver = Mock()
        executor.run_with_selenium()
        executor.create_selenium_driver.assert_called_once()
        record = executor.execution.case_executions.get(test_case=self.main)
        self.assertEqual(record.status, 'failed')
        self.assertIn('步骤 2', record.error_message)
        self.assertFalse(record.execution_logs)
        self.assertEqual((executor.execution.passed_cases, executor.execution.failed_cases), (1, 1))
        self.assertEqual(self.client.post(self.url(self.main) + 'run/', {'engine': 'selenium'}).status_code, 400)

    def test_invalid_accepted_chain_does_not_run_or_promote_case(self):
        self.link(self.main, self.login)
        self.login.steps.all().delete()  # 模拟历史异常数据。
        execution = TestCaseExecution.objects.create(test_case=self.main, project=self.project, created_by=self.user)
        with patch('apps.ui_automation.test_executor._run_case_playwright') as runner:
            run_single_case(self.main, execution=execution)
        runner.assert_not_called()
        execution.refresh_from_db()
        self.assertEqual(execution.status, 'failed')
        self.assertEqual(json.loads(execution.execution_logs), [])
        self.assertIn('登录', execution.error_message)

    def test_global_startup_error_finishes_pending_records(self):
        for engine in ('playwright', 'selenium'):
            executor = self.suite(self.main, self.other, engine=engine)
            target = 'PlaywrightSession._get_browser' if engine == 'playwright' else 'TestExecutor.create_selenium_driver'
            with patch(f'apps.ui_automation.test_executor.{target}', side_effect=RuntimeError('环境缺失')) as launch:
                getattr(executor, f'run_with_{engine}')()
            launch.assert_called_once()
            self.assertEqual(executor.execution.status, 'FAILED')
            self.assertEqual(executor.execution.case_executions.filter(status='failed', finished_at__isnull=False).count(), 2)
            self.assertIn('环境缺失', executor.execution.error_message)
