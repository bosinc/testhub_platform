import json
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from apps.ui_automation.models import (
    TestCase as UiTestCase, TestCaseExecution, TestExecution, TestScript, TestSuite,
    TestSuiteScript, TestSuiteTestCase, UiProject,
)


class SuiteExecutionListApiTests(TestCase):
    """套件与执行记录列表不展开详情，数量增长也不增加查询次数。"""

    @classmethod
    def setUpTestData(cls):
        cls.owner = get_user_model().objects.create_user(username='summary-owner')
        cls.member = get_user_model().objects.create_user(username='summary-member')
        cls.project = UiProject.objects.create(name='UI project', owner=cls.owner)
        cls.project.members.add(cls.member)
        cls.suite = TestSuite.objects.create(
            project=cls.project, name='Checkout', description='Payment flows',
            execution_status='failed', passed_count=2, failed_count=1,
        )
        cls.script = TestScript.objects.create(
            project=cls.project, name='Checkout script', content='print("large script")\n' * 1000,
        )
        other_script = TestScript.objects.create(project=cls.project, name='Other script', content='pass')
        TestSuiteScript.objects.bulk_create([
            TestSuiteScript(test_suite=cls.suite, test_script=cls.script, order=0),
            TestSuiteScript(test_suite=cls.suite, test_script=other_script, order=1),
        ])
        # MySQL 的 bulk_create 不回填主键，关联夹具逐条创建。
        cases = [
            UiTestCase.objects.create(project=cls.project, created_by=cls.owner, name=f'Case {index}')
            for index in range(3)
        ]
        TestSuiteTestCase.objects.bulk_create([
            TestSuiteTestCase(test_suite=cls.suite, test_case=case, order=index)
            for index, case in enumerate(cases)
        ])
        cls.execution = TestExecution.objects.create(
            project=cls.project, test_suite=cls.suite, test_script=cls.script,
            executed_by=cls.owner, status='FAILED', environment='FIREFOX', browser='firefox',
            total_cases=4, passed_cases=2, failed_cases=1, skipped_cases=1, duration=2.5,
            execution_logs='execution log\n' * 1000, error_message='failure details\n' * 1000,
            result_data={'test_cases': [{'name': 'Case 0', 'logs': 'step log\n' * 1000}]},
            run_config={'private': 'config'}, artifact_manifest=[{'path': 'trace.zip'}],
            report_url='/media/report.html',
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(self.owner)
        self.suite_url = reverse('testsuite-list')
        # API 测试模块注册了同名路由，执行接口使用明确的 UI 路径避免反向解析到其他模块。
        self.execution_url = '/api/ui-automation/test-executions/'
        self.params = {'project': self.project.pk}

    def assert_lightweight_execution_queries(self, queries):
        for query in queries:
            # 除去 WHERE 中的过滤条件，返回列不能包含任何日志、结果或嵌套正文。
            selected = query['sql'].split(' FROM ')[0].lower()
            # project 过滤器会单独校验项目，重点检查执行记录查询的返回列。
            if 'FROM "ui_test_executions"' in query['sql']:
                for field in ('execution_logs', 'result_data', 'run_config', 'artifact_manifest',
                              'error_message', 'content', 'variables', 'password'):
                    self.assertNotIn(f'"{field}"', selected)
            for table in ('ui_test_suite_test_cases', 'ui_test_suite_scripts', 'ui_test_cases'):
                self.assertNotIn(table, query['sql'])

    def test_suite_list_returns_flat_summary_and_count_without_loading_relations(self):
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(self.suite_url, self.params)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(queries), 3)
        self.assertEqual(response.data['count'], 1)
        row = response.data['results'][0]
        self.assertEqual(set(row), {
            'id', 'project', 'project_name', 'name', 'description', 'test_case_count',
            'execution_status', 'active_execution_id', 'passed_count', 'failed_count',
            'created_at', 'updated_at',
        })
        self.assertIsNone(row['active_execution_id'])
        self.assertEqual(row['project'], self.project.pk)
        self.assertEqual(row['project_name'], self.project.name)
        self.assertEqual(row['test_case_count'], 3)
        self.assertEqual(row['passed_count'], 2)
        self.assertEqual(row['failed_count'], 1)
        for query in queries:
            for table in ('ui_test_scripts', 'ui_test_cases', 'ui_test_suite_scripts', 'users_user'):
                self.assertNotIn(table, query['sql'])

    def test_suite_list_exposes_latest_active_execution_until_all_are_stopped(self):
        running = TestExecution.objects.create(project=self.project, test_suite=self.suite, status='RUNNING')
        pending = TestExecution.objects.create(project=self.project, test_suite=self.suite, status='PENDING')
        for execution, next_id in ((pending, running.pk), (running, None)):
            row = self.client.get(self.suite_url, self.params).data['results'][0]
            self.assertEqual(row['active_execution_id'], execution.pk)
            self.assertEqual(row['execution_status'], 'running')
            response = self.client.post(f'{self.execution_url}{execution.pk}/abort/')
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.data['status'], 'ABORTED')
            row = self.client.get(self.suite_url, self.params).data['results'][0]
            self.assertEqual(row['active_execution_id'], next_id)
            self.assertEqual(row['execution_status'], 'running' if next_id else 'failed')

    def test_headless_suite_can_be_stopped_before_its_worker_starts(self):
        with (
            patch('apps.ui_automation.playwright_engine.PlaywrightTestEngine.check_execution_environment_sync',
                  return_value=(True, '')),
            patch('threading.Thread') as thread,
        ):
            response = self.client.post(reverse('testsuite-run-suite', args=[self.suite.pk]), {'headless': True})
        self.assertEqual(response.status_code, 200, response.data)
        execution_id = response.data['execution_id']
        row = self.client.get(self.suite_url, self.params).data['results'][0]
        self.assertEqual(row['active_execution_id'], execution_id)
        self.assertEqual(self.client.post(f'{self.execution_url}{execution_id}/abort/').status_code, 200)
        # 执行一个已排队的启动回调，确认它不会复活已停止的记录或打开浏览器。
        with patch('apps.ui_automation.test_executor.TestExecutor.run_with_playwright') as run:
            thread.call_args.kwargs['target']()
        run.assert_not_called()
        execution = TestExecution.objects.get(pk=execution_id)
        self.assertEqual(execution.status, 'ABORTED')
        self.assertIsNone(execution.started_at)

    def test_suite_query_count_stays_fixed_and_empty_suite_counts_zero(self):
        with CaptureQueriesContext(connection) as before:
            self.client.get(self.suite_url, self.params)
        TestSuite.objects.bulk_create([
            TestSuite(project=self.project, name=f'Empty suite {index:03}') for index in range(25)
        ])
        with CaptureQueriesContext(connection) as after:
            response = self.client.get(self.suite_url, self.params)
        self.assertEqual(response.data['count'], 26)
        self.assertEqual(len(after), len(before))
        self.assertIsNotNone(response.data['next'])
        self.assertTrue(all(row['test_case_count'] == 0 for row in response.data['results']))

    def test_suite_detail_and_selected_cases_remain_available(self):
        response = self.client.get(reverse('testsuite-detail', args=[self.suite.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['project']['id'], self.project.pk)
        self.assertEqual(response.data['suite_scripts'][0]['test_script']['content'], self.script.content)
        with CaptureQueriesContext(connection) as queries:
            selected = self.client.get(reverse('testsuite-test-cases', args=[self.suite.pk]))
        self.assertEqual(selected.status_code, 200)
        self.assertEqual(len(selected.data), 3)
        self.assertEqual([row['order'] for row in selected.data], [0, 1, 2])
        self.assertEqual(len(queries), 2)

    def test_execution_list_omits_large_fields_and_returns_display_statistics(self):
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(self.execution_url, self.params)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(queries), 3)
        self.assert_lightweight_execution_queries(queries)
        row = response.data['results'][0]
        for name in ('execution_logs', 'result_data', 'error_message', 'run_config', 'artifact_manifest'):
            self.assertNotIn(name, row)
        self.assertEqual(row['project'], self.project.pk)
        self.assertEqual(row['test_suite'], self.suite.pk)
        self.assertEqual(row['test_script'], self.script.pk)
        self.assertEqual(row['executed_by'], self.owner.pk)
        self.assertEqual(row['test_suite_name'], self.suite.name)
        self.assertEqual(row['test_script_name'], self.script.name)
        self.assertEqual(row['executed_by_name'], self.owner.username)
        self.assertEqual(row['pass_rate'], 50)
        self.assertEqual(row['skipped_cases'], 1)
        self.assertEqual(row['report_url'], '/media/report.html')

    def test_execution_query_count_stays_fixed_and_nullable_links_are_handled(self):
        with CaptureQueriesContext(connection) as before:
            self.client.get(self.execution_url, self.params)
        TestExecution.objects.bulk_create([
            TestExecution(project=self.project, status='PENDING') for _ in range(30)
        ])
        with CaptureQueriesContext(connection) as after:
            response = self.client.get(self.execution_url, {**self.params, 'page_size': 1000})
        self.assertEqual(response.data['count'], 31)
        self.assertEqual(len(before), len(after))
        self.assert_lightweight_execution_queries(after)
        row = response.data['results'][0]
        self.assertIsNone(row['test_suite'])
        self.assertIsNone(row['test_script'])
        self.assertIsNone(row['executed_by'])
        self.assertEqual(row['test_suite_name'], '-')
        self.assertEqual(row['test_script_name'], '-')
        self.assertEqual(row['executed_by_name'], '-')
        self.assertEqual(row['pass_rate'], 0)

    def test_execution_report_selects_only_case_summaries_and_loads_logs_on_demand(self):
        cases = list(UiTestCase.objects.filter(project=self.project).order_by('id'))
        steps = [{'description': 'click'}, {'description': 'assert'}]
        screenshots = [{'url': 'data:image/png;base64,' + 'a' * 10000}]
        child = TestCaseExecution.objects.create(
            project=self.project, test_case=cases[0], suite_execution=self.execution,
            created_by=self.owner, status='failed', started_at=timezone.now(),
            execution_logs=json.dumps(steps), screenshots=screenshots, error_message='Assertion failed',
        )
        other_execution = TestExecution.objects.create(project=self.project, test_suite=self.suite)
        TestCaseExecution.objects.create(
            project=self.project, test_case=cases[0], suite_execution=other_execution, created_by=self.owner,
        )
        report_url = f'{self.execution_url}{self.execution.pk}/'
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(report_url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(queries), 2)
        self.assertEqual(response.data['test_suite_name'], self.suite.name)
        self.assertEqual(response.data['executed_by_name'], self.owner.username)
        self.assertEqual(response.data['pass_rate'], 50)
        self.assertEqual(response.data['error_message'], self.execution.error_message)
        self.assertEqual(len(response.data['case_results']), 1)
        row = response.data['case_results'][0]
        self.assertEqual(set(row), {'id', 'test_case', 'test_case_name', 'status', 'started_at', 'step_count'})
        self.assertEqual(row['id'], child.pk)
        self.assertEqual(row['test_case'], child.test_case_id)
        self.assertEqual(row['test_case_name'], child.test_case.name)
        self.assertEqual(row['status'], 'failed')
        self.assertIsNotNone(row['started_at'])
        self.assertEqual(row['step_count'], 2)
        for field in ('project', 'test_suite', 'test_script', 'result_data', 'execution_logs',
                      'run_config', 'artifact_manifest'):
            self.assertNotIn(field, response.data)
        parents_sql, cases_sql = [query['sql'].replace('`', '"') for query in queries]
        for field in ('result_data', 'execution_logs', 'run_config', 'artifact_manifest', 'content'):
            self.assertNotIn(f'"{field}"', parents_sql)
        self.assertNotIn('"screenshots"', cases_sql)
        self.assertNotIn('"error_message"', cases_sql)
        self.assertNotIn('JSON_TYPE(', cases_sql.upper())

        detail_url = f'/api/ui-automation/test-case-executions/{child.pk}/'
        self.client.force_authenticate(self.member)
        detail = self.client.get(detail_url)
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(json.loads(detail.data['execution_logs']), steps)
        self.assertEqual(detail.data['screenshots'], screenshots)
        self.assertEqual(detail.data['error_message'], 'Assertion failed')
        logs = self.client.get(f'{self.execution_url}{self.execution.pk}/logs/')
        self.assertEqual(logs.data['logs'], self.execution.execution_logs)
        self.client.force_authenticate(get_user_model().objects.create_user(username='report-outsider'))
        self.assertEqual(self.client.get(report_url).status_code, 404)
        self.assertEqual(self.client.get(detail_url).status_code, 404)

    def test_report_orders_case_results_and_handles_missing_or_non_array_logs(self):
        case = UiTestCase.objects.filter(project=self.project).first()
        # 保留历史脏日志的容错，并覆盖前导空白、嵌套数组和字符串内的括号。
        log_cases = [
            ('', 0), ('plain text', 0), ('{"step": 1}', 0), ('[]', 0),
            ('null', 0), ('42', 0), ('"[not an array]"', 0),
            ('[1,', 0), ('[1,]', 0), ('[{}] trailing', 0),
            ('\u00a0[1]', 0),
            (' \t\r\n[{}, {}]', 2),
            ('["[brackets]", {"nested": [1, 2]}, [3, 4]]', 3),
        ]
        TestCaseExecution.objects.bulk_create([
            TestCaseExecution(project=self.project, test_case=case, suite_execution=self.execution,
                              created_by=self.owner, execution_logs=logs)
            for logs, _ in log_cases
        ])
        child_ids = list(self.execution.case_executions.order_by('id').values_list('id', flat=True))

        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(f'{self.execution_url}{self.execution.pk}/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(queries), 2)
        self.assertEqual([row['id'] for row in response.data['case_results']], child_ids)
        self.assertEqual([row['step_count'] for row in response.data['case_results']],
                         [count for _, count in log_cases])

        # 报告按当前日志计算，更新日志后步骤数应立即变化。
        TestCaseExecution.objects.filter(pk=child_ids[-1]).update(execution_logs='[{}]')
        response = self.client.get(f'{self.execution_url}{self.execution.pk}/')
        self.assertEqual(response.data['case_results'][-1]['step_count'], 1)

    def test_execution_filters_search_and_pagination_keep_working(self):
        newer = TestExecution.objects.create(project=self.project, status='SUCCESS')
        TestExecution.objects.filter(project=self.project).update(created_at=timezone.now())
        params = {**self.params, 'page_size': 1}
        first = self.client.get(self.execution_url, params)
        second = self.client.get(self.execution_url, {**params, 'page': 2})
        self.assertEqual(first.data['results'][0]['id'], newer.pk)
        self.assertEqual(second.data['results'][0]['id'], self.execution.pk)
        self.assertIsNotNone(first.data['next'])
        self.assertIsNone(second.data['next'])
        filtered = self.client.get(self.execution_url, {
            **self.params, 'search': 'failure details', 'status': 'FAILED',
            'test_suite': self.suite.pk, 'test_script': self.script.pk,
            'executed_by': self.owner.pk, 'environment': 'FIREFOX',
        })
        self.assertEqual(filtered.data['count'], 1)
        self.assertEqual(filtered.data['results'][0]['id'], self.execution.pk)

    def test_suite_search_and_stable_order(self):
        newer = TestSuite.objects.create(project=self.project, name='Another suite')
        TestSuite.objects.filter(project=self.project).update(created_at=timezone.now())
        response = self.client.get(self.suite_url, self.params)
        self.assertEqual([row['id'] for row in response.data['results']], [newer.pk, self.suite.pk])
        filtered = self.client.get(self.suite_url, {**self.params, 'search': 'Payment flows'})
        self.assertEqual(filtered.data['count'], 1)
        self.assertEqual(filtered.data['results'][0]['test_case_count'], 3)

    def test_both_lists_preserve_project_permissions_and_soft_deletion(self):
        other = get_user_model().objects.create_user(username='summary-private')
        private_project = UiProject.objects.create(name='Private', owner=other)
        TestSuite.objects.create(project=private_project, name='Private suite')
        TestExecution.objects.create(project=private_project)
        deleted = UiProject.objects.create(name='Deleted', owner=self.owner, is_deleted=True)
        TestSuite.objects.create(project=deleted, name='Deleted suite')
        TestExecution.objects.create(project=deleted)
        for url in (self.suite_url, self.execution_url):
            self.assertEqual(self.client.get(url).data['count'], 1)
            self.assertEqual(self.client.get(url, {'project': private_project.pk}).data['results'], [])
            self.client.force_authenticate(self.member)
            self.assertEqual(self.client.get(url, self.params).data['count'], 1)
            self.client.force_authenticate(other)
            self.assertEqual(self.client.get(url, self.params).data['results'], [])
            self.client.force_authenticate(None)
            self.assertEqual(self.client.get(url).status_code, 401)
            self.client.force_authenticate(self.owner)

    def test_script_history_uses_lightweight_response(self):
        response = self.client.get(reverse('testscript-script-executions', args=[self.script.pk]))
        self.assertEqual(response.status_code, 200)
        row = response.data['results'][0]
        self.assertEqual(row['id'], self.execution.pk)
        self.assertEqual(row['test_script_name'], self.script.name)
        self.assertNotIn('execution_logs', row)
        self.assertNotIn('result_data', row)
