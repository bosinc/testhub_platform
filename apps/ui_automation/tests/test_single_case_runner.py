# -*- coding: utf-8 -*-
"""单用例执行收敛后的行为测试。

页面「运行用例」与 MCP 异步执行现在都走 ``test_executor.run_single_case``，
本文件覆盖四件事：
1. 共享入口确实复用 TestExecutor 的步骤执行（含 storageState，不再假通过）
2. 执行结果正确落到预建的 TestCaseExecution
3. 视图与 MCP worker 只是委托，不再各自维护步骤循环
4. 运行通过后草稿用例转为就绪，失败不回退，其他状态不改

运行: python manage.py test apps.ui_automation.test_single_case_runner
"""
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import MagicMock, call, patch

from django.contrib.auth import get_user_model
from django.db import connections
from django.test import SimpleTestCase, TestCase as DjangoTestCase, TransactionTestCase, skipUnlessDBFeature
from django.utils import timezone
from rest_framework.test import APIClient

from apps.core.management.commands.run_all_scheduled_tasks import Command

from ..case_execution import (
    CaseExecutionBusy, begin_pending_case_execution, create_running_case_execution, finish_case_execution,
)
from ..mcp_runner import start_case_execution
from ..models import (
    TestCase, TestCaseExecution, TestCaseStep, TestSuite, UiProject, UiRemoteSession,
)
from ..scheduled_tasks import sweep_stale_case_executions
from ..test_executor import TestExecutor, run_single_case
from ..variable_context import UiVariableContext

User = get_user_model()


class SingleCaseFixture(DjangoTestCase):
    def setUp(self):
        self.user = User.objects.create(username='ui_single_user', email='ui@a.com')
        self.project = UiProject.objects.create(
            name='UI 项目', base_url='https://example.com', owner=self.user)
        self.case = TestCase.objects.create(
            name='登录用例', project=self.project, created_by=self.user)

    def _execution(self):
        return TestCaseExecution.objects.create(
            test_case=self.case, project=self.project, execution_source='manual',
            status='running', engine='playwright', browser='chrome',
            headless=True, created_by=self.user, started_at=timezone.now())

    def _step_data(self, **overrides):
        data = {
            'id': 1,
            'step_number': 1,
            'action_type': 'storageState',
            'description': '切换登录态',
            'input_value': '',
            'wait_time': 1000,
            'assert_type': '',
            'assert_value': '',
            'action_params': {'operation': 'switch', 'storage_state_id': 3},
            'element': None,
        }
        data.update(overrides)
        return data


class CaseDataTest(SingleCaseFixture):
    def test_build_case_data_keeps_action_params_and_element(self):
        TestCaseStep.objects.create(
            test_case=self.case, step_number=1, action_type='storageState',
            action_params={'operation': 'save', 'name': '登录态'})

        executor = TestExecutor(project=self.project)
        case_data = executor._build_case_data(self.case)

        self.assertEqual(case_data['project_id'], self.project.id)
        self.assertEqual(case_data['steps'][0]['action_params']['operation'], 'save')


class StorageStateStepTest(SingleCaseFixture):
    def test_shared_step_executor_handles_storage_state(self):
        """storageState 必须由 TestExecutor 处理，不能落到引擎的「未知动作」。"""
        TestCaseStep.objects.create(
            test_case=self.case, step_number=1, action_type='storageState',
            action_params={'operation': 'switch', 'storage_state_id': 3})
        executor = TestExecutor(project=self.project)
        executor.variables = UiVariableContext(self.project.variables, run={})
        executor._execute_storage_state_action = MagicMock()

        result = executor.execute_step_playwright(self._step_data())

        self.assertTrue(result['success'])
        executor._execute_storage_state_action.assert_called_once_with(
            {'operation': 'switch', 'storage_state_id': 3})


class ReadClipboardStepTest(SimpleTestCase):
    def setUp(self):
        self.executor = TestExecutor()
        self.page = self.executor.current_page = MagicMock()
        self.page.evaluate.return_value = 'https://example.com'
        self.step = {'step_number': 1, 'action_type': 'readClipboard', 'description': '',
                     'assert_value': 'purchase_link', 'element': None, 'wait_time': 1500}

    def test_text_is_preserved_in_the_report_and_for_the_next_step(self):
        link = 'https://example.com/purchase?token=a%2Bb#checkout'
        handle = self.page.wait_for_function.return_value
        handle.json_value.return_value = {'text': link}

        result = self.executor.execute_step_playwright(self.step)
        self.assertTrue(result['success'])
        self.assertEqual(result['result'], link)
        self.assertEqual(result['variables'], {'purchase_link': link})
        self.page.context.grant_permissions.assert_called_once_with(
            ['clipboard-read'], origin='https://example.com')
        self.page.context.clear_permissions.assert_called_once_with()
        handle.dispose.assert_called_once_with()

        with patch.object(self.executor, '_goto_with_load_fallback') as goto:
            result = self.executor.execute_step_playwright(dict(
                self.step, action_type='navigate', input_value='{{purchase_link}}'))
        goto.assert_called_once_with(self.page, link, timeout=30000)
        self.assertTrue(result['success'])

    def test_clipboard_result_is_visible_even_when_variable_snapshot_is_masked(self):
        clipboard_text = 'https://example.com/purchase?token=a%2Bb#checkout'
        self.page.wait_for_function.return_value.json_value.return_value = {'text': clipboard_text}

        result = self.executor.execute_step_playwright(dict(self.step, assert_value='purchase_token'))

        self.assertEqual(result['result'], clipboard_text)
        self.assertEqual(result['variables'], {'purchase_token': '***'})

    def test_failed_read_revokes_permission_and_leaves_no_variable(self):
        self.page.wait_for_function.side_effect = TimeoutError('读取剪贴板超时')
        result = self.executor.execute_step_playwright(self.step)
        self.assertFalse(result['success'])
        self.assertTrue(result['timed_out'])
        self.assertEqual(self.executor.variables.values, {})
        self.page.context.clear_permissions.assert_called_once_with()

    def test_case_grants_write_before_copy_and_clears_permissions_after_read(self):
        self.page.wait_for_function.return_value.json_value.return_value = {'text': 'copied text'}
        click = dict(self.step, action_type='click', assert_value='', element={
            'locator_strategy': 'css', 'locator_value': '#copy',
        })
        result = self.executor.execute_test_case_playwright_no_db({
            'id': 1, 'name': '读取剪贴板',
            'steps': [click, dict(self.step, step_number=2), dict(click, step_number=3)],
        })

        self.assertEqual(result['status'], 'passed', result)
        self.assertEqual(self.page.context.grant_permissions.call_args_list, [
            call(['clipboard-write'], origin='https://example.com'),
            call(['clipboard-read'], origin='https://example.com'),
        ])
        self.page.context.clear_permissions.assert_called_once_with()


class RunSingleCaseTest(SingleCaseFixture):
    def setUp(self):
        super().setUp()
        TestCaseStep.objects.create(test_case=self.case, step_number=1, action_type='wait')

    def test_persists_result_into_prebuilt_execution(self):
        execution = self._execution()
        screenshot_url = f'/media/ui-automation/screenshots/{execution.pk}/example.webp'
        case_result = {
            'test_case_id': self.case.id, 'test_case_name': self.case.name,
            'status': 'failed', 'steps': [{'step_number': 1, 'success': False,
                                          'error': '元素超时'}],
            'error': '元素超时', 'screenshots': [{'url': screenshot_url}],
        }
        with patch('apps.ui_automation.test_executor._run_case_playwright',
                   return_value=case_result):
            result = run_single_case(
                self.case, engine='playwright', browser='chrome',
                headless=True, executed_by=self.user, execution=execution)

        execution.refresh_from_db()
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(execution.status, 'failed')
        self.assertEqual(execution.error_message, '元素超时')
        self.assertEqual(json.loads(execution.execution_logs)[0]['error'], '元素超时')
        self.assertEqual(execution.screenshots[0]['url'], screenshot_url)
        self.assertIsNotNone(execution.finished_at)
        self.assertIsNotNone(execution.execution_time)

    def test_execution_exception_is_persisted_as_failed(self):
        execution = self._execution()
        with patch('apps.ui_automation.test_executor._run_case_playwright',
                   side_effect=RuntimeError('浏览器崩溃')):
            result = run_single_case(
                self.case, engine='playwright', executed_by=self.user,
                execution=execution)

        execution.refresh_from_db()
        self.assertEqual(result['status'], 'failed')
        self.assertIn('浏览器崩溃', result['error'])
        self.assertEqual(execution.status, 'failed')
        self.assertIn('浏览器崩溃', execution.error_message)

    def test_late_result_preserves_failure_written_by_stale_recovery(self):
        execution = self._execution()
        stale_heartbeat = timezone.now() - timedelta(minutes=3)

        def run_case(executor, case_data):
            TestCaseExecution.objects.filter(pk=execution.pk).update(heartbeat_at=stale_heartbeat)
            self.assertEqual(sweep_stale_case_executions(), 1)
            return {'status': 'passed', 'steps': [{'step_number': 1, 'success': True}]}

        with patch('apps.ui_automation.test_executor._run_case_playwright', side_effect=run_case):
            run_single_case(self.case, execution=execution)

        self.assertEqual(execution.status, 'failed')
        self.assertIn('失联', execution.error_message)
        self.case.refresh_from_db()
        self.assertEqual(self.case.status, 'draft')


class SingleCaseStaleRecoveryTests(SingleCaseFixture):
    def test_scheduler_closes_stale_cases_and_preserves_active_executions(self):
        now = timezone.now()
        before = now - timedelta(hours=1)

        def create(**fields):
            return TestCaseExecution.objects.create(
                test_case=self.case, project=self.project, created_by=self.user,
                **{'status': 'running', 'started_at': before, **fields},
            )

        legacy = create(started_at=now - timedelta(minutes=11), execution_logs='保存的日志')
        recent_without_heartbeat = create(started_at=now - timedelta(minutes=9))
        stale = create(heartbeat_at=now - timedelta(minutes=3), started_at=now - timedelta(minutes=4))
        fresh = create(heartbeat_at=now)
        remote = create()
        UiRemoteSession.objects.create(
            owner=self.user, case_execution=remote, status='running', node='test',
            display=':99', port=5900, heartbeat_at=now, expires_at=now + timedelta(minutes=1),
        )
        pending = create(status='pending')
        suite = create(test_suite=TestSuite.objects.create(project=self.project, name='suite'))

        Command().sweep_ui_case_executions()

        for execution in (legacy, stale):
            execution.refresh_from_db()
            self.assertEqual(execution.status, 'failed')
            self.assertIn('监控超时', execution.error_message)
            self.assertIsNotNone(execution.finished_at)
            self.assertAlmostEqual(execution.execution_time, (execution.finished_at - execution.started_at).total_seconds())
        self.assertEqual(legacy.execution_logs, '保存的日志')
        for execution in (recent_without_heartbeat, fresh, remote, suite):
            execution.refresh_from_db()
            self.assertEqual(execution.status, 'running')
        pending.refresh_from_db()
        self.assertEqual(pending.status, 'pending')
        self.assertEqual(sweep_stale_case_executions(), 0)


class CaseStatusTransitionTest(SingleCaseFixture):
    """单用例运行通过后草稿转就绪；状态只前进，不回退。"""

    def _run(self, status, during=None, steps=None):
        """按给定结果跑一次，返回落库后的用例状态。"""
        TestCaseStep.objects.get_or_create(test_case=self.case, step_number=1, defaults={'action_type': 'wait'})
        if steps is None:
            steps = [{'step_number': 1, 'success': status == 'passed'}]

        def run_case(executor, case_data):
            if during:
                during()
            return {
                'test_case_id': self.case.id, 'test_case_name': self.case.name,
                'status': status, 'steps': steps, 'error': '', 'screenshots': [],
            }

        with patch('apps.ui_automation.test_executor._run_case_playwright',
                   side_effect=run_case):
            run_single_case(
                self.case, engine='playwright', executed_by=self.user,
                execution=self._execution())
        self.case.refresh_from_db()
        return self.case.status

    def test_passed_run_marks_draft_case_ready(self):
        before = timezone.now() - timedelta(days=1)
        TestCase.objects.filter(pk=self.case.pk).update(updated_at=before)

        self.assertEqual(self._run('passed'), 'ready')
        self.assertGreater(self.case.updated_at, before)

    def test_failed_run_keeps_draft(self):
        self.assertEqual(self._run('failed'), 'draft')

    def test_passed_run_without_steps_keeps_draft(self):
        """没有步骤的用例会直接得到 passed，但什么都没执行，不算跑通过。"""
        self.assertEqual(self._run('passed', steps=[]), 'draft')

    def test_failed_run_does_not_revert_ready_case(self):
        self.assertEqual(self._run('passed'), 'ready')
        self.assertEqual(self._run('failed'), 'ready')

    def test_passed_run_keeps_status_set_elsewhere(self):
        """草稿以外的状态只会经 MCP/接口写入，运行通过不替调用方改掉。"""
        TestCase.objects.filter(pk=self.case.pk).update(status='failed')

        self.assertEqual(self._run('passed'), 'failed')

    def test_passed_run_keeps_edits_made_during_execution(self):
        """流转只改状态，不能用运行前加载的旧对象整体回写。"""
        def rename():
            TestCase.objects.filter(pk=self.case.pk).update(name='执行期间改名')

        self.assertEqual(self._run('passed', during=rename), 'ready')
        self.assertEqual(self.case.name, '执行期间改名')


class McpWorkerDelegatesTest(SingleCaseFixture):
    def test_worker_calls_shared_runner_with_prebuilt_execution(self):
        from apps.ui_automation import mcp_runner

        execution = self._execution()
        with patch('apps.ui_automation.test_executor.run_single_case') as runner, \
                patch.object(mcp_runner, 'connection'):
            mcp_runner._worker_case(execution, self.case, 'playwright', 'chrome', True)

        runner.assert_called_once()
        self.assertIs(runner.call_args.kwargs['execution'], execution)

    def test_worker_marks_failed_when_runner_raises(self):
        from apps.ui_automation import mcp_runner

        execution = self._execution()
        with patch('apps.ui_automation.test_executor.run_single_case',
                   side_effect=RuntimeError('启动失败')), \
                patch.object(mcp_runner, 'connection'):
            mcp_runner._worker_case(execution, self.case, 'playwright', 'chrome', True)

        execution.refresh_from_db()
        self.assertEqual(execution.status, 'failed')
        self.assertIn('启动失败', execution.error_message)


class CaseExecutionConcurrencyTest(TransactionTestCase):
    @skipUnlessDBFeature('has_select_for_update')
    def test_manual_and_scheduled_admission_contend_for_the_same_case(self):
        user = User.objects.create_user(username='ui_case_concurrent')
        project = UiProject.objects.create(name='并发用例项目', owner=user)
        case = TestCase.objects.create(name='并发运行', project=project, created_by=user)
        pending = TestCaseExecution.objects.create(test_case=case, project=project, created_by=user,
                                                   execution_source='scheduled')
        barrier = Barrier(2)

        def reserve(scheduled):
            try:
                barrier.wait(timeout=10)
                if scheduled:
                    return begin_pending_case_execution(pending)
                create_running_case_execution(case, user=user, engine='playwright', browser='chrome', headless=True)
                return True
            except CaseExecutionBusy:
                return False
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(reserve, scheduled) for scheduled in (False, True)]
            self.assertEqual(sorted(future.result(timeout=20) for future in futures), [False, True])
        self.assertEqual(TestCaseExecution.objects.filter(test_case=case, status='running').count(), 1)


class RunViewDelegatesTest(SingleCaseFixture):
    def setUp(self):
        super().setUp()
        TestCaseStep.objects.create(
            test_case=self.case, step_number=1, action_type='click',
            description='点击按钮')
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    @patch('apps.ui_automation.test_executor.check_engine_environment', return_value=(True, ''))
    @patch('apps.ui_automation.test_executor._run_case_playwright', return_value={'status': 'passed', 'steps': []})
    def test_mcp_execution_blocks_page_and_batch_until_the_case_finishes(self, browser_run, check):
        member = User.objects.create_user(username='ui_single_member')
        self.project.members.add(member)
        self.client.force_authenticate(member)
        other = TestCase.objects.create(name='另一个用例', project=self.project, created_by=self.user)
        TestCaseStep.objects.create(test_case=other, step_number=1, action_type='wait', input_value='1')
        prefix = '/api/ui-automation/test-cases/'

        with self.captureOnCommitCallbacks(execute=False):
            execution = start_case_execution(self.case, self.user)
        response = self.client.post(f'{prefix}{self.case.pk}/run/', {'headless': True}, format='json')
        self.assertEqual(response.status_code, 409, response.data)
        self.assertIn('该用例正在执行', response.data['error'])
        batch = self.client.post(f'{prefix}batch_run/', {'test_case_ids': [self.case.pk]}, format='json')
        self.assertEqual(batch.data['results'][0]['error'], response.data['error'])
        browser_run.assert_not_called()
        self.assertEqual(TestCaseExecution.objects.filter(test_case=self.case).count(), 1)

        self.assertTrue(self.client.post(f'{prefix}{other.pk}/run/', {'headless': True}, format='json').data['success'])
        # 监控结束失联执行后，同一用例可以重新运行。
        TestCaseExecution.objects.filter(pk=execution.pk).update(
            heartbeat_at=timezone.now() - timedelta(minutes=3))
        self.assertEqual(sweep_stale_case_executions(), 1)
        retried = self.client.post(f'{prefix}{self.case.pk}/run/', {'headless': True}, format='json')
        self.assertTrue(retried.data['success'])

    @patch('apps.ui_automation.test_executor.check_engine_environment', return_value=(True, ''))
    @patch('apps.ui_automation.mcp_runner.threading.Thread')
    def test_mcp_startup_failure_releases_case(self, thread, check):
        thread.return_value.start.side_effect = RuntimeError('线程启动失败')
        with self.captureOnCommitCallbacks(execute=True):
            execution = start_case_execution(self.case, self.user)
        execution.refresh_from_db()
        self.assertEqual(execution.status, 'failed')
        self.assertIsNotNone(execution.finished_at)

        thread.return_value.start.side_effect = None
        with self.captureOnCommitCallbacks(execute=True):
            retry = start_case_execution(self.case, self.user)
        self.assertEqual(retry.status, 'running')

    def test_running_execution_cannot_be_removed_or_manually_ended(self):
        execution = self._execution()
        root = '/api/ui-automation/test-case-executions/'
        url = f'{root}{execution.pk}/'
        self.assertEqual(self.client.patch(url, {'status': 'failed'}, format='json').status_code, 409)
        self.assertEqual(self.client.delete(url).status_code, 409)
        self.assertEqual(self.client.post(f'{root}batch-delete/', {'ids': [execution.pk]}, format='json').status_code, 409)
        execution.refresh_from_db()
        self.assertEqual(execution.status, 'running')
        TestCaseExecution.objects.filter(pk=execution.pk).update(status='passed')
        self.assertEqual(self.client.delete(url).status_code, 204)

    def test_stop_holds_admission_until_the_worker_finishes(self):
        execution = self._execution()
        url = f'/api/ui-automation/test-case-executions/{execution.pk}/stop/'
        self.assertEqual(self.client.post(url).status_code, 202)
        self.assertEqual(self.client.post(url).status_code, 202)
        execution.refresh_from_db()
        self.assertEqual(execution.status, 'stopping')
        self.assertIsNone(execution.finished_at)
        options = {'user': self.user, 'engine': 'selenium', 'browser': 'chrome', 'headless': True}
        with self.assertRaises(CaseExecutionBusy):
            create_running_case_execution(self.case, **options)

        # 收到停止请求后，即使浏览器恰好返回成功，仍按手动中止记录结果。
        finish_case_execution(execution.pk, status='passed', error_message='', execution_logs='[]')
        execution.refresh_from_db()
        self.assertEqual(execution.status, 'aborted')
        self.assertEqual(execution.error_message, '用户手动终止执行')
        self.assertIsNotNone(execution.finished_at)
        self.assertEqual(self.client.post(url).status_code, 409)
        self.assertEqual(create_running_case_execution(self.case, **options).status, 'running')

    def test_stop_closes_a_stale_record_and_checks_project_access(self):
        execution = self._execution()
        TestCaseExecution.objects.filter(pk=execution.pk).update(started_at=timezone.now() - timedelta(minutes=11))
        url = f'/api/ui-automation/test-case-executions/{execution.pk}/stop/'
        outsider = User.objects.create_user(username='stop-outsider')
        self.client.force_authenticate(outsider)
        self.assertEqual(self.client.post(url).status_code, 404)
        self.client.force_authenticate(self.user)
        response = self.client.post(url)
        self.assertEqual((response.status_code, response.data['status']), (200, 'aborted'))
        execution.refresh_from_db()
        self.assertEqual(execution.status, 'aborted')

    def test_view_returns_structured_errors_from_shared_runner(self):
        case_result = {
            'test_case_id': self.case.id, 'test_case_name': self.case.name,
            'status': 'failed',
            'steps': [{'step_number': 1, 'action_type': 'click',
                       'description': '点击按钮', 'success': False,
                       'error': '元素超时'}],
            'error': '元素超时', 'screenshots': [],
        }

        def fake_run(case, *, engine, browser, headless, executed_by, execution, case_data):
            execution.status = 'failed'
            execution.error_message = '元素超时'
            execution.execution_logs = json.dumps(case_result['steps'], ensure_ascii=False)
            execution.execution_time = 1.5
            execution.save()
            return case_result

        with patch('apps.ui_automation.test_executor.check_engine_environment',
                   return_value=(True, '')), \
                patch('apps.ui_automation.test_executor.run_single_case',
                      side_effect=fake_run) as runner:
            response = self.client.post(
                f'/api/ui-automation/test-cases/{self.case.id}/run/',
                {'engine': 'playwright', 'browser': 'chrome'}, format='json')

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.data['success'])
        self.assertEqual(response.data['execution_time'], 1.5)
        self.assertEqual(response.data['errors'][0]['action_type'], '点击')
        self.assertEqual(response.data['errors'][0]['details'], '元素超时')
        self.assertEqual(runner.call_args.kwargs['execution'].id,
                         TestCaseExecution.objects.latest('id').id)

    def test_passed_run_from_page_marks_draft_case_ready(self):
        case_result = {
            'test_case_id': self.case.id, 'test_case_name': self.case.name,
            'status': 'passed',
            'steps': [{'step_number': 1, 'action_type': 'click',
                       'description': '点击按钮', 'success': True}],
            'error': '', 'screenshots': [],
        }

        # 无头运行不进入远程桌面分支，同步走共享入口。
        with patch('apps.ui_automation.test_executor.check_engine_environment',
                   return_value=(True, '')), \
                patch('apps.ui_automation.test_executor._run_case_playwright',
                      return_value=case_result):
            response = self.client.post(
                f'/api/ui-automation/test-cases/{self.case.id}/run/',
                {'engine': 'playwright', 'browser': 'chrome', 'headless': True},
                format='json')

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['success'])
        self.case.refresh_from_db()
        self.assertEqual(self.case.status, 'ready')

    def test_view_rejects_case_without_saved_steps(self):
        """零步骤会被执行器判为通过，页面入口要在建记录和检查环境之前拒绝。"""
        empty = TestCase.objects.create(
            name='空用例', project=self.project, created_by=self.user)

        with patch('apps.ui_automation.test_executor.check_engine_environment',
                   return_value=(True, '')) as check, \
                patch('apps.ui_automation.test_executor.run_single_case') as runner:
            response = self.client.post(
                f'/api/ui-automation/test-cases/{empty.id}/run/',
                {'engine': 'playwright', 'browser': 'chrome', 'headless': True},
                format='json')

        self.assertEqual(response.status_code, 400)
        self.assertIn('没有已保存的步骤', response.data['error'])
        check.assert_not_called()
        runner.assert_not_called()
        self.assertFalse(TestCaseExecution.objects.filter(test_case=empty).exists())
