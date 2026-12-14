"""功能用例步骤的局部修改，覆盖 MCP 预览、确认和关联执行结果。"""
import json
from unittest.mock import patch

from django.db import IntegrityError
from django.test import override_settings
from mcp.server.fastmcp.exceptions import ToolError

from apps.executions.models import TestRunCase
from apps.mcp import tools
from apps.mcp.confirm import approve_pending
from apps.mcp.models import McpPendingConfirm
from apps.mcp.tests.test_tools_test_plans import PlanToolBase
from apps.testcases.steps import STEP_TEXT_MAX_LENGTH


@override_settings(MCP_HUMAN_APPROVAL=False)
class TestcaseStepOpsTests(PlanToolBase):
    def setUp(self):
        super().setUp()
        self.first = self.case_a.step_details.create(action='打开页面', expected='显示登录框', sort_order=0)
        self.second = self.case_a.step_details.create(action='提交', expected='登录成功', sort_order=1)
        self.third = self.case_a.step_details.create(action='退出', sort_order=2)

    def preview(self, ops, **fields):
        return tools.preview_update_testcase(self.ctx, self.case_a.pk, {'step_ops': ops, **fields})

    def confirm(self, preview):
        return tools.confirm_update_testcase(self.ctx, preview['confirm_token'])

    def steps(self):
        return tools.get_testcase(self.ctx, self.case_a.pk)['steps']

    def create_results(self):
        plan_id = self.create_plan()['plan_id']
        row = TestRunCase.objects.get(test_run__test_plan_id=plan_id, testcase=self.case_a)
        for step in (self.first, self.second, self.third):
            row.step_results.create(step=step, status='passed', actual_result=step.action)
        return row

    def test_update_only_expected_preserves_ids_order_and_execution_results(self):
        row = self.create_results()
        results = list(row.step_results.values())
        self.case_a.step_details.filter(pk=self.third.pk).update(sort_order=10)
        steps = self.steps()
        preview = self.preview([{'op': 'update', 'step_id': steps[1]['id'],
                                 'changes': {'expected': '进入首页'}}])
        self.assertEqual(self.steps(), steps)
        self.assertEqual(json.loads(preview['preview'].split('\n', 1)[1]), [
            {'op': 'update', 'step_id': self.second.pk,
             'before': {'expected': '登录成功'}, 'after': {'expected': '进入首页'}},
        ])
        result = self.confirm(preview)
        self.assertEqual(result['updated_step_ids'], [self.second.pk])
        steps[1]['expected'] = '进入首页'
        self.assertEqual(self.steps(), steps)
        self.assertEqual(list(row.step_results.values()), results)

    def test_mixed_ops_only_delete_named_step_and_its_result(self):
        row = self.create_results()
        preview = self.preview([
            {'op': 'update', 'step_id': self.first.pk, 'changes': {'expected': ''}},
            {'op': 'insert', 'after_step_id': self.first.pk, 'step': {'action': '扫码登录'}},
            {'op': 'delete', 'step_id': self.second.pk},
        ], title='扫码')
        self.assertIn('关联执行结果', preview['preview'])
        result = self.confirm(preview)
        self.assertEqual((result['steps_created'], result['steps_updated'], result['steps_deleted']), (1, 1, 1))
        self.assertEqual(result['deleted_step_ids'], [self.second.pk])
        self.assertEqual([step['id'] for step in self.steps()],
                         [self.first.pk, result['created_step_ids'][0], self.third.pk])
        self.assertEqual(self.steps()[0]['expected'], '')
        self.assertEqual(list(row.step_results.values_list('step_id', flat=True)), [self.first.pk, self.third.pk])
        self.case_a.refresh_from_db()
        self.assertEqual(self.case_a.title, '扫码')

    def test_inserts_keep_request_order_and_append_by_default(self):
        ops = [{'op': 'insert', key: self.second.pk, 'step': {'action': action}}
               for key, action in [('before_step_id', '前一'), ('before_step_id', '前二'),
                                   ('after_step_id', '后一'), ('after_step_id', '后二')]]
        ops.append({'op': 'insert', 'step': {'expected': '结束'}})
        self.confirm(self.preview(ops))
        steps = self.steps()
        self.assertEqual([item['action'] or item['expected'] for item in steps],
                         ['打开页面', '前一', '前二', '提交', '后一', '后二', '退出', '结束'])
        self.assertEqual([item['sort_order'] for item in steps], list(range(8)))

    def test_invalid_ops_and_foreign_targets_do_not_issue_token(self):
        foreign = self.case_b.step_details.create(action='其他用例')
        delete = {'op': 'delete', 'step_id': self.first.pk}
        insert = {'op': 'insert', 'before_step_id': self.first.pk, 'step': {'action': '检查'}}
        invalid = [
            None, [], {}, [None], [{'op': 'replace'}],
            [delete, delete], [insert, delete],
            [{**delete, 'step_id': True}], [{**delete, 'step_id': foreign.pk}],
            [{**insert, 'before_step_id': foreign.pk}], [{**insert, 'after_step_id': self.second.pk}],
            [{'op': 'insert', 'step': {'action': '   '}}],
        ]
        for fields in ({}, {'sort_order': 4}, {'id': self.first.pk}, {'action': None},
                       {'action': ''}, {'expected': 'a' * (STEP_TEXT_MAX_LENGTH + 1)}):
            invalid.append([{'op': 'update', 'step_id': self.third.pk, 'changes': fields}])
        for ops in invalid:
            with self.subTest(ops=ops), self.assertRaises(ToolError):
                self.preview(ops)
        with self.assertRaises(ToolError):
            self.preview([delete], steps=[])
        with self.assertRaises(ToolError):
            tools.preview_update_testcase(self.other_ctx, self.case_a.pk, {'step_ops': [delete]})
        self.assertFalse(McpPendingConfirm.objects.exists())

    def test_confirmation_revalidates_target_and_preserves_intervening_changes(self):
        op = {'op': 'update', 'step_id': self.second.pk, 'changes': {'action': '登录'}}
        preview = self.preview([op])
        self.case_a.step_details.filter(pk=self.second.pk).update(expected='页面已修改')
        extra = self.case_a.step_details.create(sort_order=3, action='新步骤')
        self.confirm(preview)
        self.second.refresh_from_db()
        self.assertEqual((self.second.action, self.second.expected), ('登录', '页面已修改'))
        self.assertTrue(self.case_a.step_details.filter(pk=extra.pk).exists())
        preview = self.preview([op], title='不应生效')
        self.second.delete()
        with self.assertRaises(ToolError):
            self.confirm(preview)
        self.case_a.refresh_from_db()
        self.assertEqual(self.case_a.title, '用例 A')

    def test_failure_rolls_back_case_steps_and_token(self):
        before = self.steps()
        preview = self.preview([{'op': 'insert', 'step': {'action': '新增'}},
                                {'op': 'delete', 'step_id': self.third.pk}], title='不应生效')
        with patch('django.db.models.query.QuerySet.delete', side_effect=IntegrityError('failed')):
            with self.assertRaises(ToolError):
                self.confirm(preview)
        self.assertEqual(self.steps(), before)
        self.case_a.refresh_from_db()
        self.assertEqual(self.case_a.title, '用例 A')
        self.assertEqual(McpPendingConfirm.objects.get().status, 'pending')

    @override_settings(MCP_HUMAN_APPROVAL=True)
    def test_approval_applies_original_ops(self):
        preview = self.preview([{'op': 'delete', 'step_id': self.first.pk}])
        pending = self.confirm(preview)
        self.assertEqual(pending['status'], 'awaiting_approval')
        self.assertEqual(len(self.steps()), 3)
        approve_pending(McpPendingConfirm.objects.get(pk=pending['pending_id']), self.user)
        self.assertEqual([item['id'] for item in self.steps()], [self.second.pk, self.third.pk])
