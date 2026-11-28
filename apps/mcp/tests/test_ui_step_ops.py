"""MCP UI 详情及显式步骤增删改，覆盖预览、确认和人工批准入口。"""
import json
from unittest.mock import patch

from django.db import IntegrityError
from django.test import override_settings
from mcp.server.fastmcp.exceptions import ToolError
from rest_framework.test import APIClient

from apps.mcp import tools
from apps.mcp.confirm import approve_pending
from apps.mcp.models import McpPendingConfirm
from apps.mcp.tests.test_tools_extended import BaseFixture
from apps.mcp.tests.utils import ctx_with_jwt
from apps.ui_automation.models import Element, LocatorStrategy, TestCase as UiCase, TestCaseStep


class UiStepOpsTests(BaseFixture):
    def setUp(self):
        super().setUp()
        self.case = UiCase.objects.create(name='UI用例', project=self.ui_project, created_by=self.user)
        element = Element.objects.create(
            name='输入框', project=self.ui_project,
            locator_strategy=LocatorStrategy.objects.create(name='css'), locator_value='#input',
        )
        self.first = TestCaseStep.objects.create(
            test_case=self.case, step_number=1, action_type='fill', element=element,
            input_value='原输入', action_params={'old': True}, wait_time=1234, description='原描述',
        )
        self.second = TestCaseStep.objects.create(
            test_case=self.case, step_number=2, action_type='wait', description='删除这一步',
        )
        self.third = TestCaseStep.objects.create(test_case=self.case, step_number=3, action_type='wait')

    def preview(self, ops, **fields):
        return tools.preview_update_ui_case(self.ctx, self.case.pk, {'step_ops': ops, **fields})

    def detail(self):
        return tools.get_ui_case(self.ctx, self.case.pk)

    def test_detail_is_complete_uncached_and_permission_checked(self):
        detail = self.detail()
        self.assertEqual(detail['case_id'], self.case.pk)
        self.assertEqual([item['id'] for item in detail['steps']], [self.first.pk, self.second.pk, self.third.pk])
        self.assertEqual(detail['steps'][0]['element_id'], self.first.element_id)
        self.assertEqual(detail['steps'][0]['action_params'], {'old': True})
        self.first.description = '更新后立即可见'
        self.first.save()
        self.assertEqual(self.detail()['steps'][0]['description'], '更新后立即可见')
        other_ctx, _ = ctx_with_jwt(self.other)
        with self.assertRaises(ToolError):
            tools.get_ui_case(other_ctx, self.case.pk)
        with self.assertRaises(ToolError):
            tools.get_ui_case(self.ctx, 999999)

    def test_preview_and_mixed_ops_preserve_untouched_values(self):
        before = self.detail()['steps']
        preview = self.preview([
            {'op': 'update', 'step_id': self.first.pk, 'changes': {'input_value': '新输入'}},
            {'op': 'insert', 'after_step_id': self.first.pk, 'step': {'action_type': 'wait', 'wait_time': 0}},
            {'op': 'delete', 'step_id': self.second.pk},
        ])
        self.assertEqual(self.detail()['steps'], before)
        changes = json.loads(preview['preview'].split('\n', 1)[1])
        update = next(item for item in changes if item['op'] == 'update')
        self.assertEqual(update['before']['input_value'], '原输入')
        self.assertEqual(update['after']['input_value'], '新输入')
        self.assertIn('删除这一步', preview['preview'])
        result = tools.confirm_update_ui_case(self.ctx, preview['confirm_token'])
        self.assertEqual((result['steps_created'], result['steps_updated'], result['steps_deleted']), (1, 1, 1))
        self.assertEqual(result['deleted_step_ids'], [self.second.pk])
        self.assertEqual([item['id'] for item in self.detail()['steps']],
                         [self.first.pk, result['created_step_ids'][0], self.third.pk])
        self.first.refresh_from_db()
        self.assertEqual((self.first.action_type, self.first.wait_time, self.first.description), ('fill', 1234, '原描述'))
        with self.assertRaises(ToolError):
            tools.confirm_update_ui_case(self.ctx, preview['confirm_token'])

    def test_multiple_inserts_keep_request_order_and_append_by_default(self):
        ops = [{'op': 'insert', key: self.second.pk, 'step': {'action_type': 'wait', 'description': label}}
               for key, label in [('before_step_id', 'before1'), ('before_step_id', 'before2'),
                                  ('after_step_id', 'after1'), ('after_step_id', 'after2')]]
        ops.append({'op': 'insert', 'step': {'action_type': 'wait', 'description': 'last'}})
        preview = self.preview(ops)
        tools.confirm_update_ui_case(self.ctx, preview['confirm_token'])
        self.assertEqual([step['description'] for step in self.detail()['steps']],
                         ['原描述', 'before1', 'before2', '删除这一步', 'after1', 'after2', '', 'last'])
        self.assertEqual(list(self.case.steps.values_list('step_number', flat=True)), list(range(1, 9)))

    def test_partial_update_clear_and_replace_params(self):
        preview = self.preview([{'op': 'update', 'step_id': self.first.pk, 'changes': {
            'action_type': 'navigate', 'element_id': None, 'input_value': 'https://example.com',
            'description': '', 'action_params': {'new': True}, 'wait_time': 0,
        }}])
        tools.confirm_update_ui_case(self.ctx, preview['confirm_token'])
        self.first.refresh_from_db()
        self.assertIsNone(self.first.element_id)
        self.assertEqual((self.first.action_params, self.first.wait_time, self.first.description), ({'new': True}, 0, ''))

    def test_invalid_ops_are_rejected_before_issuing_token(self):
        other_case = UiCase.objects.create(name='other', project=self.ui_project, created_by=self.user)
        foreign = TestCaseStep.objects.create(test_case=other_case, step_number=1, action_type='wait')
        invalid = [
            [], None,
            [{'op': 'delete', 'step_id': foreign.pk}],
            [{'op': 'delete', 'step_id': 999999}],
            [{'op': 'delete', 'step_id': True}],
            [{'op': 'replace', 'step_id': self.first.pk}],
            [{'op': 'update', 'step_id': self.first.pk, 'changes': {}}],
            [{'op': 'update', 'step_id': self.first.pk, 'changes': {'step_number': 3}}],
            [{'op': 'update', 'step_id': self.first.pk, 'changes': {'element_id': None}}],
            [{'op': 'update', 'step_id': self.first.pk, 'changes': {'wait_time': -1}}],
            [{'op': 'update', 'step_id': self.first.pk, 'changes': {'action_type': {}}}],
            [{'op': 'update', 'step_id': self.first.pk, 'changes': {'action_params': None}}],
            [{'op': 'delete', 'step_id': self.first.pk}, {'op': 'delete', 'step_id': self.first.pk}],
            [{'op': 'insert', 'before_step_id': self.first.pk, 'after_step_id': self.second.pk,
              'step': {'action_type': 'wait'}}],
            [{'op': 'insert', 'after_step_id': foreign.pk, 'step': {'action_type': 'wait'}}],
            [{'op': 'insert', 'after_step_id': self.second.pk, 'step': {'action_type': 'wait'}},
             {'op': 'delete', 'step_id': self.second.pk}],
        ]
        before = self.detail()['steps']
        for ops in invalid:
            with self.subTest(ops=ops), self.assertRaises(ToolError):
                self.preview(ops)
        with self.assertRaises(ToolError):
            self.preview([{'op': 'delete', 'step_id': self.first.pk}], steps=[])
        self.assertFalse(McpPendingConfirm.objects.exists())
        self.assertEqual(self.detail()['steps'], before)

    def test_confirmation_revalidates_deleted_target(self):
        preview = self.preview([{'op': 'update', 'step_id': self.second.pk, 'changes': {'description': '修改'}}])
        self.second.delete()
        with self.assertRaises(ToolError):
            tools.confirm_update_ui_case(self.ctx, preview['confirm_token'])
        self.assertEqual(McpPendingConfirm.objects.get().status, 'pending')

    def test_page_save_keeps_id_and_confirmation_merges_current_values_without_version_check(self):
        preview = self.preview([{'op': 'update', 'step_id': self.first.pk, 'changes': {'input_value': 'MCP输入'}}])
        client = APIClient()
        client.force_authenticate(self.user)
        steps = self.detail()['steps']
        steps[0].update(input_value='页面输入', description='页面新描述')
        response = client.patch(f'/api/ui-automation/test-cases/{self.case.pk}/', {'steps': steps}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        tools.confirm_update_ui_case(self.ctx, preview['confirm_token'])
        self.first.refresh_from_db()
        self.assertEqual((self.first.input_value, self.first.description), ('MCP输入', '页面新描述'))

    def test_complete_list_sync_keeps_ids_and_omission_deletes(self):
        preview = tools.preview_update_ui_case(self.ctx, self.case.pk, {'steps': [
            {'id': self.third.pk}, {'id': self.first.pk, 'description': 'updated'}, {'action_type': 'wait'},
        ]})
        result = tools.confirm_update_ui_case(self.ctx, preview['confirm_token'])
        self.assertEqual(result['deleted_step_ids'], [self.second.pk])
        self.assertEqual([step['id'] for step in self.detail()['steps'][:2]], [self.third.pk, self.first.pk])

    def test_confirmation_failure_rolls_back_entire_operation_and_token(self):
        before = self.detail()['steps']
        preview = self.preview([{'op': 'delete', 'step_id': self.second.pk},
                                {'op': 'insert', 'step': {'action_type': 'wait'}}], name='不应保存')
        with patch('apps.ui_automation.steps.TestCaseStep.objects.create', side_effect=IntegrityError('failed')):
            with self.assertRaises(ToolError):
                tools.confirm_update_ui_case(self.ctx, preview['confirm_token'])
        self.assertEqual(self.detail()['steps'], before)
        self.case.refresh_from_db()
        self.assertEqual(self.case.name, 'UI用例')
        self.assertEqual(McpPendingConfirm.objects.get().status, 'pending')

    @override_settings(MCP_HUMAN_APPROVAL=True)
    def test_human_approval_uses_same_step_operations(self):
        with patch('apps.mcp.confirm.notify_pending_approval'):
            preview = self.preview([{'op': 'delete', 'step_id': self.second.pk}])
        result = tools.confirm_update_ui_case(self.ctx, preview['confirm_token'])
        self.assertEqual(result['status'], 'awaiting_approval')
        self.assertTrue(self.case.steps.filter(pk=self.second.pk).exists())
        approved = approve_pending(McpPendingConfirm.objects.get(pk=result['pending_id']), self.user)
        self.assertEqual(approved['deleted_step_ids'], [self.second.pk])
        self.assertFalse(self.case.steps.filter(pk=self.second.pk).exists())
