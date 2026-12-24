"""页面与独立步骤 API：稳定 ID、顺序、权限校验和原子保存。"""
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import IntegrityError
from django.test import TestCase
from rest_framework.test import APIClient

from apps.ui_automation.case_plans import build_case_plan
from apps.ui_automation.models import TestCase as UiCase, TestCaseStep, UiProject


class UiStepSyncTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username='step-sync-owner')
        self.project = UiProject.objects.create(name='UI', owner=self.user)
        self.case = UiCase.objects.create(name='原用例', project=self.project, created_by=self.user)
        self.steps = [TestCaseStep.objects.create(
            test_case=self.case, step_number=i, action_type='wait', input_value=str(i),
            description=f'步骤 {i}', wait_time=1000,
        ) for i in range(1, 4)]
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.url = f'/api/ui-automation/test-cases/{self.case.pk}/'
        self.step_url = '/api/ui-automation/test-case-steps/'

    def snapshot(self):
        return list(self.case.steps.values('id', 'step_number', 'input_value', 'description'))

    def test_page_roundtrip_reorders_updates_inserts_and_deletes_with_stable_ids(self):
        created_at = self.steps[0].created_at
        original = self.client.get(self.url).data['steps']
        # 页面保存应只发送业务字段；测试同时覆盖详情中其余只读字段不会改变 ID。
        submitted = [dict(original[2], input_value='修改'), original[0], {'action_type': 'wait', 'wait_time': 0}]
        response = self.client.patch(self.url, {'steps': submitted}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        result = response.data['steps']
        self.assertEqual([item['id'] for item in result[:2]], [self.steps[2].pk, self.steps[0].pk])
        self.assertEqual([item['step_number'] for item in result], [1, 2, 3])
        self.assertEqual(result[0]['input_value'], '修改')
        self.assertEqual(result[2]['wait_time'], 0)
        self.assertFalse(self.case.steps.filter(pk=self.steps[1].pk).exists())
        self.assertNotIn(result[2]['id'], [step.pk for step in self.steps])
        again = self.client.patch(self.url, {'steps': result}, format='json')
        self.assertEqual([item['id'] for item in again.data['steps']], [item['id'] for item in result])
        self.steps[0].refresh_from_db()
        self.assertEqual(self.steps[0].created_at, created_at)

    def test_fields_only_keeps_steps_and_empty_list_clears(self):
        before = self.snapshot()
        response = self.client.patch(self.url, {'name': '新名称'}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.snapshot(), before)
        response = self.client.patch(self.url, {'steps': []}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['steps'], [])
        self.assertFalse(self.case.steps.exists())

    def test_read_clipboard_requires_variable_and_can_be_saved_without_element(self):
        step = {'action_type': 'readClipboard', 'wait_time': 1500}
        response = self.client.patch(self.url, {'steps': [step]}, format='json')
        self.assertEqual(response.status_code, 400)

        step['assert_value'] = 'purchase_link'
        response = self.client.patch(self.url, {'steps': [step]}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        saved = self.case.steps.get()
        self.assertEqual(saved.assert_value, 'purchase_link')
        self.assertIsNone(saved.element_id)
        self.assertIn('Playwright Chromium', build_case_plan(self.case, 'selenium')['validation_error'])

    def test_invalid_ids_and_null_steps_do_not_partially_save(self):
        other = UiCase.objects.create(name='同项目另一用例', project=self.project, created_by=self.user)
        foreign_step = TestCaseStep.objects.create(test_case=other, step_number=1, action_type='wait')
        before = self.snapshot()
        for steps in (None, [{'id': 999999}], [{'id': foreign_step.pk}],
                      [{'id': self.steps[0].pk}, {'id': self.steps[0].pk}], [{'id': 'new-1'}]):
            with self.subTest(steps=steps):
                response = self.client.patch(self.url, {'name': '不应保存', 'steps': steps}, format='json')
                self.assertEqual(response.status_code, 400, response.data)
                self.case.refresh_from_db()
                self.assertEqual(self.case.name, '原用例')
                self.assertEqual(self.snapshot(), before)

    def test_write_failure_rolls_back_name_deletions_and_reorder(self):
        before = self.snapshot()
        with patch('apps.ui_automation.steps.TestCaseStep.objects.create', side_effect=IntegrityError('write failed')):
            with self.assertRaises(IntegrityError):
                self.client.patch(self.url, {'name': '不应保存', 'steps': [
                    {'id': self.steps[2].pk}, {'action_type': 'wait'},
                ]}, format='json')
        self.case.refresh_from_db()
        self.assertEqual(self.case.name, '原用例')
        self.assertEqual(self.snapshot(), before)

    def test_independent_step_insert_move_delete_preserves_ids_and_numbers(self):
        response = self.client.post(self.step_url, {
            'test_case': self.case.pk, 'step_number': 2, 'action_type': 'wait',
        }, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        inserted_id = response.data['id']
        response = self.client.patch(f'{self.step_url}{self.steps[2].pk}/', {
            'step_number': 1, 'description': '移到最前面',
        }, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        response = self.client.delete(f'{self.step_url}{inserted_id}/')
        self.assertEqual(response.status_code, 204)
        self.assertEqual(list(self.case.steps.values_list('id', flat=True)),
                         [self.steps[2].pk, self.steps[0].pk, self.steps[1].pk])
        self.assertEqual(list(self.case.steps.values_list('step_number', flat=True)), [1, 2, 3])

    def test_invalid_create_does_not_leave_case(self):
        response = self.client.post('/api/ui-automation/test-cases/', {
            'name': '不应创建', 'project': self.project.pk,
            'steps': [{'action_type': 'navigate', 'input_value': 'invalid'}],
        }, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertFalse(UiCase.objects.filter(name='不应创建').exists())
