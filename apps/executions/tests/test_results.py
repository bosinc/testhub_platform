"""结果服务与页面单条/批量保存的行为回归。"""
from unittest.mock import patch

from apps.executions import services
from apps.executions.models import TestRunCaseHistory
from apps.executions.tests.test_plans import PlanTestBase, User


class TestExecutionResultApiTests(PlanTestBase):
    def setUp(self):
        super().setUp()
        self.plan = self.create_plan()
        self.row = self.run_case(self.plan, self.case_a)
        self.second = self.run_case(self.plan, self.case_b)
        self.url = f'/api/executions/run_cases/{self.row.id}/update_status/'
        self.batch_url = '/api/executions/run_cases/batch_update/'

    def test_single_update_preserves_omitted_fields_and_records_history(self):
        self.row.actual_result = '原始结果'
        self.row.comments = '备注'
        self.row.save()
        response = self.client.patch(self.url, {'status': 'passed'}, format='json')
        self.assertEqual(response.status_code, 200)
        self.row.refresh_from_db()
        self.assertEqual((self.row.actual_result, self.row.comments), ('原始结果', '备注'))
        self.assertEqual(self.row.executed_by, self.assignee)
        self.assertEqual(self.row.history.get().executed_by, self.assignee)
        self.assertEqual(self.row.executed_at, self.row.history.get().executed_at)

    def test_invalid_status_or_text_does_not_write_history(self):
        for payload in ({'status': 'success'}, {'status': None}, {'status': []},
                        {'status': 'passed', 'comments': None}, {'comments': '无状态'}):
            with self.subTest(payload=payload):
                response = self.client.patch(self.url, payload, format='json')
                self.assertEqual(response.status_code, 400)
        self.row.refresh_from_db()
        self.assertEqual(self.row.status, 'untested')
        self.assertFalse(self.row.history.exists())

    def test_batch_result_updates_all_and_keeps_text(self):
        self.row.comments = '保留'
        self.row.save()
        # 同一批包含已指派和未指派用例，只为后者补上操作用户。
        self.second.executed_by = None
        self.second.save(update_fields=['executed_by'])
        response = self.client.post(self.batch_url, {
            'ids': [self.row.id, self.second.id], 'status': 'blocked',
        }, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['updated'], 2)
        self.row.refresh_from_db()
        self.assertEqual((self.row.status, self.row.comments), ('blocked', '保留'))
        self.assertEqual(self.row.executed_by, self.assignee)
        self.second.refresh_from_db()
        self.assertEqual(self.second.executed_by, self.user)
        self.assertEqual(self.row.history.get().executed_by, self.assignee)
        self.assertEqual(self.second.history.get().executed_by, self.user)
        self.assertEqual(TestRunCaseHistory.objects.count(), 2)

    def test_single_result_fills_unassigned_executor(self):
        self.row.executed_by = None
        self.row.save(update_fields=['executed_by'])
        response = self.client.patch(self.url, {'status': 'passed'}, format='json')
        self.assertEqual(response.status_code, 200)
        self.row.refresh_from_db()
        self.assertEqual(self.row.executed_by, self.user)
        self.assertEqual(self.row.history.get().executed_by, self.user)

    def test_comments_and_reset_preserve_assigned_executor(self):
        for changes in ({'comments': '补充说明'}, {'actual_result': '实际结果'}, {'status': 'untested'}):
            with self.subTest(changes=changes):
                response = self.client.post(self.batch_url, {
                    'ids': [self.row.id], **changes,
                }, format='json')
                self.assertEqual(response.status_code, 200)
                self.row.refresh_from_db()
                self.assertEqual(self.row.executed_by, self.assignee)
                self.assertEqual(self.row.history.latest('id').executed_by, self.assignee)

    def test_assignment_only_preserves_result_time_and_history(self):
        services.update_run_case_results(user=self.user, assignee=self.user, results=[
            {'run_case_id': self.row.id, 'status': 'passed'}])
        self.row.refresh_from_db()
        executed_at = self.row.executed_at
        response = self.client.post(self.batch_url, {
            'ids': [self.row.id], 'executed_by': self.assignee.id,
        }, format='json')
        self.assertEqual(response.status_code, 200)
        self.row.refresh_from_db()
        self.assertEqual(self.row.executed_by, self.assignee)
        self.assertEqual((self.row.status, self.row.executed_at), ('passed', executed_at))
        self.assertEqual(self.row.history.count(), 1)

    def test_batch_can_assign_and_record_result_together(self):
        self.row.executed_by = self.user
        self.row.save(update_fields=['executed_by'])
        response = self.client.post(self.batch_url, {
            'ids': [self.row.id], 'executed_by': self.assignee.id, 'status': 'failed',
        }, format='json')
        self.assertEqual(response.status_code, 200)
        self.row.refresh_from_db()
        self.assertEqual(self.row.executed_by, self.assignee)
        self.assertEqual(self.row.history.get().executed_by, self.assignee)

    def test_batch_rejects_missing_duplicate_and_invalid_ids_atomically(self):
        for ids in ([self.row.id, 999999], [self.row.id, self.row.id],
                    [True], [str(self.row.id)], []):
            with self.subTest(ids=ids):
                response = self.client.post(self.batch_url, {
                    'ids': ids, 'status': 'passed',
                }, format='json')
                self.assertEqual(response.status_code, 400)
        self.row.refresh_from_db()
        self.assertEqual(self.row.status, 'untested')
        self.assertFalse(TestRunCaseHistory.objects.exists())

    def test_unauthorized_single_batch_history_and_delete_are_denied(self):
        stranger = User.objects.create(username='stranger_results')
        self.client.force_authenticate(stranger)
        self.assertEqual(self.client.patch(
            self.url, {'status': 'passed'}, format='json').status_code, 404)
        self.assertEqual(self.client.post(self.batch_url, {
            'ids': [self.row.id], 'status': 'passed',
        }, format='json').status_code, 400)
        base = f'/api/executions/run_cases/{self.row.id}/'
        self.assertEqual(self.client.get(f'{base}history/').status_code, 404)
        self.assertEqual(self.client.delete(base).status_code, 404)
        self.assertFalse(TestRunCaseHistory.objects.exists())

    def test_assignee_without_project_membership_can_save(self):
        self.client.force_authenticate(self.assignee)
        response = self.client.patch(self.url, {'status': 'passed'}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.row.history.get().executed_by, self.assignee)

    def test_save_failure_rolls_back_new_history(self):
        with patch('apps.executions.models.TestRunCase.save', side_effect=RuntimeError('保存失败')):
            with self.assertRaises(RuntimeError):
                self.client.patch(self.url, {'status': 'passed'}, format='json')
        self.row.refresh_from_db()
        self.assertEqual(self.row.status, 'untested')
        self.assertFalse(TestRunCaseHistory.objects.exists())
