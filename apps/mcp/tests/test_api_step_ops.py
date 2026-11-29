"""Scenario MCP detail and explicit tree edits across preview/confirm/approval."""
import json
from copy import deepcopy
from unittest.mock import patch

from django.db import IntegrityError
from django.test import override_settings
from mcp.server.fastmcp.exceptions import ToolError

from apps.api_testing.models import ApiProject, ScenarioCase, ScenarioCaseFolder, ScenarioStep
from apps.api_testing.scenario_service import load_definition, save_definition
from apps.api_testing.tests.test_scenario_service import group_node, http_node, wait_node
from apps.mcp import tools
from apps.mcp.confirm import approve_pending
from apps.mcp.models import McpPendingConfirm
from apps.mcp.tests.test_tools_extended import BaseFixture
from apps.mcp.tests.utils import ctx_with_jwt


class ApiStepOpsTests(BaseFixture):
    def setUp(self):
        super().setUp()
        self.folder = ScenarioCaseFolder.objects.create(name='订单', project=self.api_project)
        self.scenario = ScenarioCase.objects.create(
            project=self.api_project, created_by=self.user, folder=self.folder, name='原场景',
            variables={'initial': 'value'}, execution_config={'total_timeout_ms': 10000, 'on_error': 'stop'},
        )
        self.group = group_node(position=0)
        self.child = wait_node(parent=self.group['id'])
        self.http = http_node(position=1)
        self.last = wait_node(position=2)
        save_definition(self.scenario, [self.group, self.child, self.http, self.last], user=self.user)
        self.other_scenario = ScenarioCase.objects.create(
            project=self.api_project, created_by=self.user, name='另一场景')
        self.foreign = wait_node()
        save_definition(self.other_scenario, [self.foreign], user=self.user)

    def detail(self):
        return tools.get_api_scenario_case(self.ctx, self.scenario.pk)

    def preview(self, ops, **fields):
        return tools.preview_update_api_scenario_case(
            self.ctx, self.scenario.pk, {'step_ops': ops, **fields})

    def confirm(self, preview):
        return tools.confirm_update_api_scenario_case(self.ctx, preview['confirm_token'])

    def by_id(self):
        return {node['id']: node for node in self.detail()['steps']}

    def pair(self):
        condition = {**group_node(position=3), 'type': 'condition', 'name': 'If', 'config': {
            'left': '{{vars.status}}', 'operator': 'eq', 'right': 'ok', 'right_type': 'string',
        }}
        otherwise = {**group_node(position=4), 'type': 'else', 'name': 'Else',
                     'config': {'if_step_id': condition['id']}}
        then_child = wait_node(parent=condition['id'])
        else_child = wait_node(parent=otherwise['id'])
        save_definition(self.scenario, load_definition(self.scenario) + [
            condition, then_child, otherwise, else_child,
        ], user=self.user)
        return condition, otherwise, then_child, else_child

    def test_detail_complete_fresh_and_permission_scoped(self):
        detail = self.detail()
        self.assertEqual(detail['scenario_case_id'], self.scenario.pk)
        self.assertEqual(detail['folder_path'], '订单')
        self.assertEqual(detail['variables'], {'initial': 'value'})
        self.assertEqual(detail['execution_config']['total_timeout_ms'], 10000)
        self.assertEqual(detail['steps'], load_definition(self.scenario))
        self.assertEqual(detail['steps'][1]['parent'], self.group['id'])
        self.assertIsInstance(detail['steps'][0]['reference_id'], int)
        ScenarioStep.objects.filter(pk=self.last['id']).update(name='即时可见')
        self.assertEqual(self.by_id()[self.last['id']]['name'], '即时可见')
        other_ctx, _ = ctx_with_jwt(self.other)
        for ctx, case_id in ((other_ctx, self.scenario.pk), (self.ctx, 999999)):
            with self.assertRaises(ToolError):
                tools.get_api_scenario_case(ctx, case_id)
        with self.assertRaises(ToolError):
            tools.preview_update_api_scenario_case(other_ctx, self.scenario.pk, {'steps': []})

    def test_mixed_ops_preview_diff_stable_insert_id_and_result_counts(self):
        before = self.detail()['steps']
        original_config = deepcopy(self.http['config'])
        ops = [
            {'op': 'update', 'step_id': self.http['id'], 'changes': {'name': '只修改名称'}},
            {'op': 'insert', 'after_step_id': self.http['id'],
             'step': {'type': 'wait', 'name': '新等待', 'config': {'duration_ms': 0}}},
            {'op': 'delete', 'step_id': self.last['id']},
        ]
        preview = self.preview(ops)
        self.assertEqual(self.detail()['steps'], before)
        self.assertNotIn('id', ops[1]['step'])  # Caller payload is not mutated.
        changes = json.loads(preview['preview'].split('\n', 1)[1])
        new_id = next(item['step_id'] for item in changes if item['op'] == 'insert')
        self.assertEqual(McpPendingConfirm.objects.get().arguments['data']['step_ops'][1]['step']['id'], new_id)
        result = self.confirm(preview)
        self.assertEqual(result['created_step_ids'], [new_id])
        self.assertEqual(result['updated_step_ids'], [self.http['id']])
        self.assertEqual(result['deleted_step_ids'], [self.last['id']])
        self.assertEqual((result['steps_created'], result['steps_updated'], result['steps_deleted']), (1, 1, 1))
        self.assertEqual(self.by_id()[self.http['id']]['config'], original_config)
        self.assertEqual(self.by_id()[self.http['id']]['reference_id'], before[2]['reference_id'])
        with self.assertRaises(ToolError):
            self.confirm(preview)

    def test_insert_order_parent_inference_and_append(self):
        ops = [{'op': 'insert', key: self.child['id'],
                'step': {'type': 'wait', 'config': {'duration_ms': duration}}}
               for key, duration in [('before_step_id', 1), ('before_step_id', 2),
                                     ('after_step_id', 3), ('after_step_id', 4)]]
        ops += [
            {'op': 'insert', 'parent_id': self.group['id'],
             'step': {'type': 'wait', 'config': {'duration_ms': 5}}},
            {'op': 'insert', 'step': {'type': 'wait', 'config': {'duration_ms': 6}}},
        ]
        self.confirm(self.preview(ops))
        children = [node for node in self.detail()['steps'] if node['parent'] == self.group['id']]
        self.assertEqual([node['config']['duration_ms'] for node in children], [1, 2, 100, 3, 4, 5])
        self.assertEqual([node['position'] for node in children], list(range(6)))
        self.assertEqual(self.detail()['steps'][-1]['config']['duration_ms'], 6)

    def test_delete_if_removes_else_and_both_subtrees_in_preview_and_result(self):
        condition, otherwise, then_child, else_child = self.pair()
        removed = {node['id'] for node in (condition, otherwise, then_child, else_child)}
        preview = self.preview([{'op': 'delete', 'step_id': condition['id']}])
        changes = json.loads(preview['preview'].split('\n', 1)[1])
        self.assertEqual({item['step_id'] for item in changes if item['op'] == 'delete'}, removed)
        self.assertEqual(set(self.confirm(preview)['deleted_step_ids']), removed)
        self.assertFalse(removed & set(self.by_id()))

    def test_delete_else_keeps_if(self):
        condition, otherwise, then_child, else_child = self.pair()
        result = self.confirm(self.preview([{'op': 'delete', 'step_id': otherwise['id']}]))
        self.assertEqual(set(result['deleted_step_ids']), {otherwise['id'], else_child['id']})
        self.assertTrue({condition['id'], then_child['id']} <= set(self.by_id()))

    def test_delete_container_removes_descendants(self):
        result = self.confirm(self.preview([{'op': 'delete', 'step_id': self.group['id']}]))
        self.assertEqual(set(result['deleted_step_ids']), {self.group['id'], self.child['id']})
        self.assertEqual([node['position'] for node in self.detail()['steps']], [0, 1])

    def test_if_else_enabled_is_synchronized_and_conflicts_rejected(self):
        condition, otherwise, _, _ = self.pair()
        result = self.confirm(self.preview([{
            'op': 'update', 'step_id': otherwise['id'], 'changes': {'enabled': False},
        }]))
        self.assertEqual(set(result['updated_step_ids']), {condition['id'], otherwise['id']})
        self.assertFalse(self.by_id()[condition['id']]['enabled'])
        self.assertFalse(self.by_id()[otherwise['id']]['enabled'])
        with self.assertRaises(ToolError):
            self.preview([
                {'op': 'update', 'step_id': condition['id'], 'changes': {'enabled': True}},
                {'op': 'update', 'step_id': otherwise['id'], 'changes': {'enabled': False}},
            ])

    def test_insert_between_if_else_is_rejected(self):
        condition, otherwise, _, _ = self.pair()
        for key, target in [('after_step_id', condition['id']), ('before_step_id', otherwise['id'])]:
            with self.subTest(key=key), self.assertRaises(ToolError):
                self.preview([{'op': 'insert', key: target, 'step': {'type': 'wait', 'config': {'duration_ms': 1}}}])

    def test_explicit_else_insert_and_loop_child_validation(self):
        condition = {**group_node(position=3), 'type': 'condition', 'config': {
            'left': 1, 'operator': 'eq', 'right': 1, 'right_type': 'number',
        }}
        loop = {**group_node(position=4), 'type': 'for', 'config': {'count': 2}}
        save_definition(self.scenario, load_definition(self.scenario) + [condition, loop], user=self.user)
        result = self.confirm(self.preview([
            {'op': 'insert', 'after_step_id': condition['id'],
             'step': {'type': 'else', 'config': {'if_step_id': condition['id']}}},
            {'op': 'insert', 'parent_id': loop['id'],
             'step': {'type': 'break_if', 'config': condition['config']}},
        ]))
        self.assertEqual(result['steps_created'], 2)
        with self.assertRaises(ToolError):
            self.preview([{'op': 'insert', 'parent_id': self.group['id'],
                           'step': {'type': 'break_if', 'config': condition['config']}}])

    def test_invalid_operations_issue_no_token_and_preserve_state(self):
        insert = {'op': 'insert', 'step': {'type': 'wait', 'config': {'duration_ms': 1}}}
        invalid = [
            [], None, [{'op': {}}], [{'op': 'move', 'step_id': self.http['id']}],
            [{'op': 'delete', 'step_id': 1}], [{'op': 'delete', 'step_id': self.foreign['id']}],
            [{'op': 'update', 'step_id': self.http['id'], 'changes': {}}],
            [{'op': 'update', 'step_id': self.http['id'], 'changes': {'type': 'wait'}}],
            [{'op': 'update', 'step_id': self.http['id'], 'changes': {'parent': None}}],
            [{'op': 'update', 'step_id': self.http['id'], 'changes': {'config': None}}],
            [{'op': 'delete', 'step_id': self.http['id']}] * 2,
            [{'op': 'delete', 'step_id': self.group['id']}, {'op': 'delete', 'step_id': self.child['id']}],
            [{'op': 'delete', 'step_id': self.group['id']},
             {'op': 'update', 'step_id': self.child['id'], 'changes': {'name': 'invalid'}}],
            [{**insert, 'parent_id': self.http['id']}],
            [{**insert, 'parent_id': self.foreign['id']}],
            [{**insert, 'after_step_id': self.foreign['id']}],
            [{**insert, 'after_step_id': self.child['id'], 'parent_id': None}],
            [{**insert, 'before_step_id': self.child['id'], 'after_step_id': self.child['id']}],
            [{**insert, 'parent_id': self.group['id']}, {'op': 'delete', 'step_id': self.group['id']}],
            [{**insert, 'after_step_id': self.child['id']}, {'op': 'delete', 'step_id': self.group['id']}],
            [{'op': 'insert', 'step': {'type': 'wait', 'config': {'duration_ms': -1}}}],
            [{'op': 'insert', 'step': {'type': 'wait', 'id': self.foreign['id'], 'config': {'duration_ms': 0}}}],
        ]
        before = self.detail()['steps']
        for ops in invalid:
            with self.subTest(ops=ops), self.assertRaises(ToolError):
                self.preview(ops)
        with self.assertRaises(ToolError):
            self.preview([insert], steps=[])
        with self.assertRaises(ToolError):
            tools.preview_update_api_scenario_case(self.ctx, self.scenario.pk, {'steps': None})
        self.assertFalse(McpPendingConfirm.objects.exists())
        self.assertEqual(self.detail()['steps'], before)

    def test_complete_list_sync_preserves_identity_and_reports_actual_changes(self):
        current = self.detail()['steps']
        refs = {node['id']: node['reference_id'] for node in current}
        submitted = [node for node in current if node['id'] not in {self.group['id'], self.child['id']}]
        submitted[0]['name'] = '改名'
        preview = tools.preview_update_api_scenario_case(self.ctx, self.scenario.pk, {'steps': submitted})
        result = self.confirm(preview)
        self.assertEqual(result['steps_created'], 0)
        self.assertEqual(set(result['deleted_step_ids']), {self.group['id'], self.child['id']})
        for node in self.detail()['steps']:
            self.assertEqual(node['reference_id'], refs[node['id']])
        self.confirm(tools.preview_update_api_scenario_case(self.ctx, self.scenario.pk, {'steps': []}))
        self.assertEqual(self.detail()['steps'], [])

    def test_metadata_only_retains_steps_and_configuration(self):
        before = self.detail()
        result = self.confirm(tools.preview_update_api_scenario_case(self.ctx, self.scenario.pk, {'name': '新场景'}))
        after = self.detail()
        self.assertEqual(after['name'], '新场景')
        for field in ('steps', 'variables', 'execution_config'):
            self.assertEqual(after[field], before[field])
        self.assertEqual(result['steps_updated'], 0)

    def test_complete_tree_reparent_does_not_cascade_delete_retained_child(self):
        submitted = [node for node in self.detail()['steps'] if node['id'] != self.group['id']]
        submitted[0]['parent'] = None
        result = self.confirm(tools.preview_update_api_scenario_case(
            self.ctx, self.scenario.pk, {'steps': submitted}))
        self.assertEqual(result['deleted_step_ids'], [self.group['id']])
        self.assertIn(self.child['id'], self.by_id())
        self.assertIsNone(self.by_id()[self.child['id']]['parent'])

    def test_confirmation_merges_latest_values_without_version_check(self):
        preview = self.preview([{'op': 'update', 'step_id': self.http['id'], 'changes': {'name': 'MCP名称'}}])
        current = load_definition(self.scenario)
        node = next(node for node in current if node['id'] == self.http['id'])
        node['name'] = '其他人的名称'
        node['config']['request']['url'] = '/concurrent'
        save_definition(self.scenario, current, user=self.user)
        self.confirm(preview)
        saved = self.by_id()[self.http['id']]
        self.assertEqual(saved['name'], 'MCP名称')
        self.assertEqual(saved['config']['request']['url'], '/concurrent')

    def test_confirmation_rejects_missing_target_and_rechecks_permissions(self):
        preview = self.preview([{'op': 'delete', 'step_id': self.last['id']}])
        ScenarioStep.objects.filter(pk=self.last['id']).delete()
        with self.assertRaises(ToolError):
            self.confirm(preview)
        preview2 = self.preview([{'op': 'update', 'step_id': self.http['id'], 'changes': {'name': '修改'}}])
        ApiProject.objects.filter(pk=self.api_project.pk).update(owner=self.other)
        with self.assertRaises(ToolError):
            self.confirm(preview2)
        self.assertEqual(set(McpPendingConfirm.objects.values_list('status', flat=True)), {'pending'})

    def test_config_replacement_and_source_project_validation(self):
        config = deepcopy(self.http['config'])
        config['request']['url'] = '/replacement'
        result = self.confirm(self.preview([{'op': 'update', 'step_id': self.http['id'], 'changes': {'config': config}}]))
        self.assertEqual(result['updated_step_ids'], [self.http['id']])
        self.assertEqual(self.by_id()[self.http['id']]['config'], config)
        with self.assertRaises(ToolError):
            self.preview([{'op': 'insert', 'step': {
                'type': 'scenario_ref', 'source_type': 'scenario_case', 'source_id': str(self.scenario.pk),
            }}])
        with self.assertRaises(ToolError):
            self.preview([{'op': 'insert', 'step': {
                'type': 'database', 'source_type': 'database_connection', 'source_id': '999999',
                'config': {'operation': 'query', 'sql': 'SELECT 1'},
            }}])

    def test_persistence_failure_rolls_back_metadata_steps_and_token(self):
        before = self.detail()['steps']
        preview = self.preview([
            {'op': 'update', 'step_id': self.http['id'], 'changes': {'name': '不得保存'}},
            {'op': 'insert', 'step': {'type': 'wait', 'config': {'duration_ms': 1}}},
        ], name='不得保存')
        with patch('apps.api_testing.scenario_service.ScenarioStep.objects.create', side_effect=IntegrityError('failed')):
            with self.assertRaises(ToolError):
                self.confirm(preview)
        self.assertEqual(self.detail()['name'], '原场景')
        self.assertEqual(self.detail()['steps'], before)
        self.assertEqual(McpPendingConfirm.objects.get().status, 'pending')

    @override_settings(MCP_HUMAN_APPROVAL=True)
    def test_human_approval_uses_same_plan_and_generated_ids(self):
        with patch('apps.mcp.confirm.notify_pending_approval'):
            preview = self.preview([{'op': 'insert', 'step': {'type': 'wait', 'config': {'duration_ms': 1}}}])
        pending = McpPendingConfirm.objects.get()
        new_id = pending.arguments['data']['step_ops'][0]['step']['id']
        self.assertEqual(self.confirm(preview)['status'], 'awaiting_approval')
        self.assertNotIn(new_id, self.by_id())
        result = approve_pending(pending, self.user)
        self.assertEqual(result['created_step_ids'], [new_id])
        self.assertIn(new_id, self.by_id())
