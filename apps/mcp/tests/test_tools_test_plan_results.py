"""计划执行结果工具的预览、确认、审批和失败回滚。"""
from datetime import timedelta
from unittest.mock import patch

from django.test import override_settings
from django.utils import timezone
from mcp.server.fastmcp.exceptions import ToolError

from apps.executions import services
from apps.executions.models import TestPlan, TestRunCase, TestRunCaseHistory
from apps.mcp import tools
from apps.mcp.confirm import ConfirmError, approve_pending
from apps.mcp.models import McpCallLog, McpPendingConfirm
from apps.mcp.tests.test_tools_test_plans import PlanToolBase
from apps.projects.models import Project
from apps.testcases.models import TestCase as FunctionalTestCase, TestCaseStep


@override_settings(MCP_HUMAN_APPROVAL=False)
class TestPlanResultsToolsTests(PlanToolBase):
    def setUp(self):
        super().setUp()
        self.plan_id = self.create_plan()['plan_id']
        self.rows = list(TestRunCase.objects.filter(
            test_run__test_plan_id=self.plan_id).order_by('testcase_id'))

    def preview(self, results=None, ctx=None, plan_id=None):
        return tools.preview_update_test_plan_results(
            ctx or self.ctx, self.plan_id if plan_id is None else plan_id,
            results if results is not None else [
                {'run_case_id': self.rows[0].id, 'status': 'passed'}])

    def confirm(self, preview, ctx=None):
        return tools.confirm_update_test_plan_results(ctx or self.ctx, preview['confirm_token'])

    def pending(self):
        return McpPendingConfirm.objects.filter(
            tool_name='confirm_update_test_plan_results').latest('id')

    def test_preview_then_confirm_mixed_results_and_progress(self):
        preview = self.preview([
            {'run_case_id': self.rows[0].id, 'status': 'passed', 'actual_result': '登录成功'},
            {'run_case_id': self.rows[1].id, 'status': 'failed', 'comments': '缺少提示'},
        ])
        self.assertIn('2 条执行结果', preview['preview'])
        self.assertIn('"untested" → "passed"', preview['preview'])
        self.assertIn('登录成功', preview['preview'])
        self.assertEqual(self.pending().status, 'pending')
        self.assertFalse(TestRunCaseHistory.objects.exists())
        self.assertEqual(self.case_status(self.plan_id, self.case_a), 'untested')

        result = self.confirm(preview)

        self.assertEqual(result['updated'], 2)
        self.assertEqual([item['status'] for item in result['items']], ['passed', 'failed'])
        for row in self.rows:
            row.refresh_from_db()
            history = row.history.get()
            self.assertEqual(history.executed_by, self.user)
            self.assertEqual(history.executed_at, row.executed_at)
            self.assertEqual(history.status, row.status)
            self.assertEqual(history.actual_result, row.actual_result)
            self.assertEqual(history.comments, row.comments)
        detail = tools.get_test_plan(self.ctx, self.plan_id)
        self.assertEqual(detail['progress']['tested'], 2)
        self.assertEqual(detail['progress']['progress'], 100.0)
        self.assertEqual(self.pending().status, 'consumed')
        self.assertTrue(McpCallLog.objects.filter(
            tool_name='confirm_update_test_plan_results', status='success').exists())

    def test_partial_update_preserves_full_text_and_can_clear_comments(self):
        full_text = '完整结果' * 200
        row = self.rows[0]
        TestRunCase.objects.filter(pk=row.pk).update(
            status='failed', actual_result=full_text, comments='旧备注')
        self.confirm(self.preview([{'run_case_id': row.id, 'comments': ''}]))
        row.refresh_from_db()
        self.assertEqual((row.status, row.actual_result, row.comments), ('failed', full_text, ''))
        self.assertEqual(row.history.get().actual_result, full_text)

    def test_step_preview_confirm_and_optional_read_without_history(self):
        """MCP 明确预览步骤写入，默认详情仍轻量，步骤单独保存不生成历史。"""
        row = self.rows[0]
        step = TestCaseStep.objects.create(testcase=row.testcase, action='点击登录')
        preview = self.preview([{'run_case_id': row.id, 'step_results': [
            {'step_id': step.id, 'status': 'failed', 'actual_result': '提示未出现'},
        ]}])
        self.assertIn(f'步骤 {step.id}', preview['preview'])
        self.assertIn('提示未出现', preview['preview'])
        self.assertFalse(row.step_results.exists())
        result = self.confirm(preview)
        self.assertEqual(result['items'][0]['step_results'][0]['status'], 'failed')
        self.assertFalse(row.history.exists())
        default = tools.get_test_plan(self.ctx, self.plan_id)
        self.assertNotIn('step_results', default['run_cases']['items'][0])
        detail = tools.get_test_plan(self.ctx, self.plan_id, include_step_results=True)
        item = next(item for item in detail['run_cases']['items'] if item['run_case_id'] == row.id)
        self.assertEqual(item['step_results'][0]['actual_result'], '提示未出现')

    def test_step_preview_rejects_foreign_steps(self):
        step = TestCaseStep.objects.create(testcase=self.rows[1].testcase, action='其他用例步骤')
        with self.assertRaises(ToolError):
            self.preview([{'run_case_id': self.rows[0].id, 'step_results': [
                {'step_id': step.id, 'status': 'passed'},
            ]}])

    def test_result_update_preserves_executor_and_fills_only_unassigned(self):
        self.project.members.add(self.other)
        TestRunCase.objects.filter(pk=self.rows[1].pk).update(executed_by=None)
        preview = self.preview([
            {'run_case_id': self.rows[0].id, 'status': 'passed'},
            {'run_case_id': self.rows[1].id, 'comments': '补充备注'},
        ], ctx=self.other_ctx)
        self.assertIn('保留已有执行人', preview['preview'])
        result = self.confirm(preview, ctx=self.other_ctx)
        self.assertEqual([item['executed_by_id'] for item in result['items']],
                         [self.user.id, self.other.id])
        for row, expected in zip(self.rows, (self.user, self.other)):
            row.refresh_from_db()
            self.assertEqual(row.executed_by, expected)
            self.assertEqual(row.history.get().executed_by, expected)

    def test_all_statuses_including_reset_are_supported(self):
        for state in dict(TestRunCase.STATUS_CHOICES):
            with self.subTest(state=state):
                result = self.confirm(self.preview([
                    {'run_case_id': self.rows[0].id, 'status': state}]))
                self.assertEqual(result['items'][0]['status'], state)
        self.assertEqual(self.rows[0].history.count(), 5)

    def test_invalid_input_does_not_create_pending_or_history(self):
        case_id = self.rows[0].id
        invalid = [
            [], {}, 'passed', [None], [{'run_case_id': case_id}],
            [{'run_case_id': True, 'status': 'passed'}],
            [{'run_case_id': str(case_id), 'status': 'passed'}],
            [{'run_case_id': 0, 'status': 'passed'}],
            [{'testcase_id': self.case_a.id, 'status': 'passed'}],
            [{'run_case_id': case_id, 'status': 'success'}],
            [{'run_case_id': case_id, 'status': []}],
            [{'run_case_id': case_id, 'actual_result': None}],
            [{'run_case_id': case_id, 'comments': 42}],
            [{'run_case_id': case_id, 'executed_by': self.other.id}],
            [{'run_case_id': case_id, 'status': 'passed'}] * 2,
            [{'run_case_id': index + 1, 'status': 'passed'} for index in range(101)],
        ]
        for results in invalid:
            with self.subTest(results=results), self.assertRaises(ToolError):
                self.preview(results)
        for plan_id in (0, -1, True, '42'):
            with self.subTest(plan_id=plan_id), self.assertRaises(ToolError):
                self.preview(plan_id=plan_id)
        self.assertFalse(McpPendingConfirm.objects.filter(
            tool_name='confirm_update_test_plan_results').exists())
        self.assertFalse(TestRunCaseHistory.objects.exists())

    def test_batch_of_100_is_accepted(self):
        cases = FunctionalTestCase.objects.bulk_create([
            FunctionalTestCase(project=self.project, title=f'批量 {index}', author=self.user)
            for index in range(100)])
        plan_id = self.create_plan(testcases=[case.id for case in cases])['plan_id']
        rows = TestRunCase.objects.filter(test_run__test_plan_id=plan_id)
        result = self.confirm(self.preview(
            [{'run_case_id': row.id, 'status': 'passed'} for row in rows], plan_id=plan_id))
        self.assertEqual(result['updated'], 100)
        self.assertEqual(TestRunCaseHistory.objects.count(), 100)

    def test_same_functional_case_in_another_plan_is_not_modified(self):
        other_plan_id = self.create_plan()['plan_id']
        foreign_row = TestRunCase.objects.get(
            test_run__test_plan_id=other_plan_id, testcase=self.case_a)
        with self.assertRaises(ToolError):
            self.preview([{'run_case_id': foreign_row.id, 'status': 'passed'}])
        self.confirm(self.preview())
        foreign_row.refresh_from_db()
        self.assertEqual(foreign_row.status, 'untested')

    def test_member_cannot_change_other_project_in_visible_plan(self):
        second_project = Project.objects.create(name='第二项目', owner=self.user)
        second_case = FunctionalTestCase.objects.create(
            project=second_project, title='第二项目用例', author=self.user)
        plan_id = self.create_plan(
            projects=[self.project.id, second_project.id],
            testcases=[self.case_a.id, second_case.id])['plan_id']
        second_row = TestRunCase.objects.get(test_run__test_plan_id=plan_id, testcase=second_case)
        self.project.members.add(self.other)
        with self.assertRaises(ToolError):
            self.preview([{'run_case_id': second_row.id, 'status': 'passed'}],
                         ctx=self.other_ctx, plan_id=plan_id)
        self.confirm(self.preview(ctx=self.other_ctx), ctx=self.other_ctx)
        self.rows[0].refresh_from_db()
        self.assertEqual(self.rows[0].executed_by_id, self.user.id)

    def test_plan_assignee_can_update_without_project_membership(self):
        TestPlan.objects.get(id=self.plan_id).assignees.add(self.other)
        self.confirm(self.preview(ctx=self.other_ctx), ctx=self.other_ctx)
        self.rows[0].refresh_from_db()
        self.assertEqual(self.rows[0].executed_by_id, self.user.id)

    def test_unauthorized_and_revoked_permissions(self):
        with self.assertRaises(ToolError):
            self.preview(ctx=self.other_ctx)
        self.project.members.add(self.other)
        preview = self.preview(ctx=self.other_ctx)
        self.project.members.remove(self.other)
        with self.assertRaises(ToolError):
            self.confirm(preview, ctx=self.other_ctx)
        self.assertFalse(TestRunCaseHistory.objects.exists())
        self.assertEqual(self.pending().status, 'pending')

    def test_stale_result_rejects_whole_batch_even_without_timestamp_change(self):
        preview = self.preview([
            {'run_case_id': row.id, 'status': 'passed'} for row in self.rows])
        # 模拟旧写入路径只改结果，不更新 updated_at。
        TestRunCase.objects.filter(pk=self.rows[1].pk).update(comments='他人刚修改')
        with self.assertRaisesMessage(ToolError, '重新预览'):
            self.confirm(preview)
        self.assertEqual(self.case_status(self.plan_id, self.case_a), 'untested')
        self.assertFalse(TestRunCaseHistory.objects.exists())
        self.assertEqual(self.pending().status, 'pending')

    def test_rest_update_invalidates_preview(self):
        preview = self.preview()
        services.update_run_case_results(user=self.user, results=[
            {'run_case_id': self.rows[0].id, 'status': 'failed'}])
        with self.assertRaisesMessage(ToolError, '重新预览'):
            self.confirm(preview)
        self.assertEqual(self.case_status(self.plan_id, self.case_a), 'failed')
        self.assertEqual(TestRunCaseHistory.objects.count(), 1)

    def test_deleted_target_rejects_without_partial_write(self):
        preview = self.preview([
            {'run_case_id': row.id, 'status': 'passed'} for row in self.rows])
        self.rows[1].delete()
        with self.assertRaises(ToolError):
            self.confirm(preview)
        self.assertEqual(self.case_status(self.plan_id, self.case_a), 'untested')
        self.assertFalse(TestRunCaseHistory.objects.exists())

    def test_history_failure_rolls_back_results_history_and_token(self):
        preview = self.preview([
            {'run_case_id': row.id, 'status': 'passed'} for row in self.rows])
        create = TestRunCaseHistory.objects.create
        calls = 0

        def fail_second(**kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise RuntimeError('模拟历史写入失败')
            return create(**kwargs)

        with patch.object(TestRunCaseHistory.objects, 'create', side_effect=fail_second):
            with self.assertRaises(ToolError):
                self.confirm(preview)
        self.assertFalse(TestRunCaseHistory.objects.exists())
        self.assertEqual(self.case_status(self.plan_id, self.case_a), 'untested')
        self.assertEqual(self.pending().status, 'pending')
        self.assertEqual(self.confirm(preview)['updated'], 2)

    def test_token_is_bound_to_user_and_operation_and_is_single_use(self):
        preview = self.preview()
        with self.assertRaises(ToolError):
            self.confirm(preview, ctx=self.other_ctx)
        wrong_operation = tools.preview_update_test_plan(
            self.ctx, self.plan_id, {'name': '不应改名'})
        with self.assertRaisesMessage(ToolError, '不属于执行结果更新'):
            self.confirm(wrong_operation)
        self.assertEqual(TestPlan.objects.get(pk=self.plan_id).name, '回归计划')
        self.confirm(preview)
        with self.assertRaises(ToolError):
            self.confirm(preview)
        self.assertEqual(TestRunCaseHistory.objects.count(), 1)

    def test_expired_pending_cannot_write(self):
        preview = self.preview()
        McpPendingConfirm.objects.filter(pk=self.pending().pk).update(
            expires_at=timezone.now() - timedelta(seconds=1))
        with self.assertRaisesMessage(ToolError, '过期'):
            self.confirm(preview)
        self.assertFalse(TestRunCaseHistory.objects.exists())

    @override_settings(MCP_HUMAN_APPROVAL=True)
    def test_approval_preserves_assigned_executor_and_uses_initiator_for_unassigned(self):
        TestRunCase.objects.filter(pk=self.rows[0].pk).update(executed_by=self.other)
        TestRunCase.objects.filter(pk=self.rows[1].pk).update(executed_by=None)
        with patch('apps.mcp.confirm.notify_pending_approval'):
            preview = self.preview([
                {'run_case_id': row.id, 'status': 'passed'} for row in self.rows])
        self.assertEqual(self.confirm(preview)['status'], 'awaiting_approval')
        self.assertFalse(TestRunCaseHistory.objects.exists())
        approve_pending(self.pending(), self.other)
        self.assertEqual(self.rows[0].history.get().executed_by_id, self.other.id)
        self.assertEqual(self.rows[1].history.get().executed_by_id, self.user.id)
        status = tools.get_approval_status(self.ctx, preview['confirm_token'])
        self.assertEqual(status['status'], 'approved')
        self.assertEqual(status['result']['updated'], 2)

    @override_settings(MCP_HUMAN_APPROVAL=True)
    def test_approval_rechecks_conflicts_and_permissions(self):
        self.project.members.add(self.other)
        with patch('apps.mcp.confirm.notify_pending_approval'):
            preview = self.preview(ctx=self.other_ctx)
        self.confirm(preview, ctx=self.other_ctx)
        TestRunCase.objects.filter(pk=self.rows[0].pk).update(status='blocked')
        with self.assertRaisesMessage(ConfirmError, '重新预览'):
            approve_pending(self.pending(), self.user)
        self.project.members.remove(self.other)
        with self.assertRaises(ConfirmError):
            approve_pending(self.pending(), self.user)
        self.assertFalse(TestRunCaseHistory.objects.exists())
        self.assertEqual(self.pending().status, 'pending')
