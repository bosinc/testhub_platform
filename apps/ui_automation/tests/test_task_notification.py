"""定时任务通知文案渲染测试。

覆盖：通过率与失败用例列表、运行报告链接（套件任务指向本次报告，用例任务指向执行记录列表）、
任务本身出错时的错误信息（Webhook 摘要截断，邮件保留全文）。
"""
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from apps.ui_automation.models import (
    TestCase as UiTestCase, TestCaseExecution, TestExecution, TestSuite, UiProject, UiScheduledTask,
    UiNotificationLog,
)
from apps.ui_automation.views import UiScheduledTaskViewSet

BASE_URL = 'https://testhub.example.com'


class TaskNotificationVisibilityTests(TestCase):
    """通知的列表、详情和重试入口都受关联任务的项目权限约束。"""

    url = '/api/ui-automation/notification-logs/'

    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.owner = users.create_user(username='ui-notify-project-owner')
        cls.member = users.create_user(username='ui-notify-project-member')
        cls.staff = users.create_user(username='ui-notify-other-staff', is_staff=True)
        cls.project = UiProject.objects.create(name='共享项目', owner=cls.owner)
        cls.project.members.add(cls.member)
        other_project = UiProject.objects.create(name='其他项目', owner=cls.staff)
        suite = TestSuite.objects.create(name='套件', project=cls.project)

        cls.suite_log = cls.create_log(cls.project, 'TEST_SUITE', test_suite=suite)
        cls.case_log = cls.create_log(cls.project, 'TEST_CASE')
        cls.other_log = cls.create_log(other_project, 'TEST_CASE')
        cls.unlinked_log = cls.create_log(cls.project, 'TEST_CASE')
        cls.unlinked_log.task.delete()

    @staticmethod
    def create_log(project, task_type, **task_fields):
        task = UiScheduledTask.objects.create(
            project=project, created_by=project.owner, name=f'{project.name}-{task_type}',
            task_type=task_type, trigger_type='INTERVAL', interval_seconds=600, **task_fields,
        )
        return UiNotificationLog.objects.create(
            task=task, task_name=task.name, task_type=task_type, notification_type='task_execution',
            status='failed', notification_content=f'{task.name}报告正文', recipient_info=[],
        )

    def test_project_owner_and_member_can_view_suite_and_case_notifications(self):
        client = APIClient()
        self.assertEqual(client.get(self.url).status_code, 401)
        for user in (self.owner, self.member):
            with self.subTest(username=user.username):
                client.force_authenticate(user)
                response = client.get(self.url)
                self.assertEqual(response.status_code, 200)
                self.assertEqual({row['id'] for row in response.data['results']}, {self.suite_log.pk, self.case_log.pk})
                for log in (self.suite_log, self.case_log):
                    detail = client.get(f'{self.url}{log.pk}/')
                    self.assertEqual(detail.status_code, 200)
                    self.assertEqual(detail.data['notification_content'], log.notification_content)
                self.assertEqual(client.get(f'{self.url}{self.unlinked_log.pk}/').status_code, 404)

    def test_staff_only_sees_authorized_project_and_cannot_retry_another_projects_log(self):
        client = APIClient()
        client.force_authenticate(self.staff)
        response = client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual([row['id'] for row in response.data['results']], [self.other_log.pk])
        self.assertEqual(client.get(f'{self.url}{self.suite_log.pk}/').status_code, 404)
        self.assertEqual(client.post(f'{self.url}{self.suite_log.pk}/retry/').status_code, 404)
        self.suite_log.refresh_from_db()
        self.assertEqual(self.suite_log.retry_count, 0)

    def test_member_loses_log_access_when_removed_from_project(self):
        client = APIClient()
        client.force_authenticate(self.member)
        self.project.members.remove(self.member)

        response = client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['results'], [])
        self.assertEqual(client.get(f'{self.url}{self.case_log.pk}/').status_code, 404)

    def test_notification_list_supports_date_range_and_page_size(self):
        from datetime import timedelta

        from django.utils import timezone

        UiNotificationLog.objects.filter(pk=self.suite_log.pk).update(
            created_at=timezone.now() - timedelta(days=3),
        )
        client = APIClient()
        client.force_authenticate(self.owner)
        today = timezone.localdate().isoformat()

        response = client.get(self.url, {'start_date': today, 'end_date': today})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['count'], 1)
        self.assertEqual([row['id'] for row in response.data['results']], [self.case_log.pk])

        response = client.get(self.url, {'page': 1, 'page_size': 1})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['count'], 2)
        self.assertEqual(len(response.data['results']), 1)

        response = client.get(self.url, {'start_date': '2026/12/21'})
        self.assertEqual(response.status_code, 400)

    def test_notification_list_supports_search_status_and_ordering(self):
        client = APIClient()
        client.force_authenticate(self.owner)

        response = client.get(self.url, {'search': 'TEST_SUITE'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual([row['id'] for row in response.data['results']], [self.suite_log.pk])

        response = client.get(self.url, {'status': 'failed'})
        self.assertEqual(response.data['count'], 2)

        response = client.get(self.url, {'status': 'success'})
        self.assertEqual(response.data['count'], 0)

        response = client.get(self.url, {'ordering': 'task_name'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [row['id'] for row in response.data['results']],
            [self.case_log.pk, self.suite_log.pk],
        )

        response = client.get(self.url, {'ordering': 'status'})
        self.assertEqual(response.status_code, 200)


@override_settings(TESTHUB_BASE_URL=BASE_URL)
class TaskNotificationRenderTests(TestCase):

    def setUp(self):
        self.user = get_user_model().objects.create_user(username='notify-owner')
        self.project = UiProject.objects.create(name='UI', owner=self.user)
        self.suite = TestSuite.objects.create(name='Suite', project=self.project)

    def make_task(self, task_type, **extra):
        return UiScheduledTask.objects.create(
            name='Daily UI automation', task_type=task_type, trigger_type='INTERVAL',
            interval_seconds=600, project=self.project, created_by=self.user,
            test_suite=self.suite if task_type == 'TEST_SUITE' else None, **extra,
        )

    def make_case_executions(self, task, statuses, suite_execution=None, name='Case {index}'):
        executions = []
        for index, status in enumerate(statuses):
            case = UiTestCase.objects.create(
                name=name.format(index=index), project=self.project, created_by=self.user)
            executions.append(TestCaseExecution.objects.create(
                test_case=case, project=self.project, scheduled_task=task, status=status,
                suite_execution=suite_execution, created_by=self.user,
            ))
        return executions

    def render_case_task(self, statuses, **kwargs):
        """用例任务跑完后的通知，last_result 与 scheduled_tasks._run_task 写入的结构一致"""
        task = self.make_task('TEST_CASE')
        executions = self.make_case_executions(task, statuses, **kwargs)
        passed = statuses.count('passed')
        failed = len(statuses) - passed
        task.last_result = {
            'status': 'success' if not failed else 'partial', 'suite_execution_id': None,
            'case_execution_ids': [execution.id for execution in executions],
            'success_count': passed, 'failed_count': failed, 'test_case_count': len(statuses),
        }
        task.error_message = f'{failed}个测试用例执行失败' if failed else ''
        return task, UiScheduledTaskViewSet()._render_task_notification(task, not failed)

    def render_suite_task(self, statuses, error=''):
        task = self.make_task('TEST_SUITE')
        passed = statuses.count('passed')
        failed = statuses.count('failed') + statuses.count('error')
        skipped = statuses.count('skipped')
        execution = TestExecution.objects.create(
            project=self.project, test_suite=self.suite, scheduled_task=task,
            status='FAILED' if failed else 'SUCCESS', error_message=error,
            total_cases=len(statuses), passed_cases=passed, failed_cases=failed, skipped_cases=skipped,
        )
        self.make_case_executions(task, statuses, suite_execution=execution)
        task.last_result = {
            'status': 'failed' if failed else 'success', 'suite_execution_id': execution.id,
            'case_execution_ids': [], 'success_count': passed, 'failed_count': failed, 'skipped_count': skipped,
            'test_case_count': len(statuses),
        }
        task.error_message = error or ('套件执行失败' if failed else '')
        return task, execution, UiScheduledTaskViewSet()._render_task_notification(task, not failed)

    def render_broken_task(self, error):
        """任务本身出错：没有任何用例结果"""
        task = self.make_task('TEST_CASE')
        task.last_result = {'status': 'failed', 'error': error}
        task.error_message = error
        return UiScheduledTaskViewSet()._render_task_notification(task, False)

    def test_title_and_subject(self):
        _, notification = self.render_case_task(['passed'])
        self.assertEqual(notification.title, '**【Testhub-UI Automation 测试报告】**')
        self.assertEqual(notification.plain_title, '【Testhub-UI Automation 测试报告】')
        self.assertEqual(notification.bold_title('*'), '*【Testhub-UI Automation 测试报告】*')
        self.assertEqual(notification.email_subject, '【Testhub-UI Automation 测试报告】Daily UI automation')

    def test_status_is_bold(self):
        _, notification = self.render_case_task(['passed'])
        self.assertIn('执行状态: **已完成**', notification.lines)
        self.assertIn('执行状态: **已完成**', notification.email_lines)

    def test_email_html_converts_bold_markers(self):
        _, notification = self.render_case_task(['passed'])
        html = notification.email_html_body()
        self.assertIn('<strong>已完成</strong>', html)
        self.assertNotIn('**', html)

    def test_case_task_lists_failed_cases_and_links_to_execution_list(self):
        task, notification = self.render_case_task(['passed', 'failed', 'error'])
        self.assertEqual(notification.lines, (
            '任务名称: Daily UI automation',
            '执行状态: **已完成**',
            '通过率: 33.3%（1/3）· 失败 2 条',
            '失败用例:\n• Case 1\n• Case 2',
            f'运行报告: {BASE_URL}/ui-automation/executions'
            f'?project={self.project.id}&scheduled_task={task.id}&task_name=Daily+UI+automation',
        ))
        # 邮件正文与 Webhook 正文一致
        self.assertEqual(notification.email_lines, notification.lines)

    def test_suite_task_links_to_this_report(self):
        task, execution, notification = self.render_suite_task(['passed', 'failed'])
        self.assertEqual(notification.lines, (
            '任务名称: Daily UI automation',
            '执行状态: **已完成**',
            '通过率: 50.0%（1/2）· 失败 1 条',
            '失败用例:\n• Case 1',
            f'运行报告: {BASE_URL}/ui-automation/reports/{execution.id}'
            f'?project={self.project.id}&scheduled_task={task.id}&task_name=Daily+UI+automation',
        ))

    def test_only_failed_cases_of_this_run_are_listed(self):
        """同一任务其他运行的失败用例不能混进本次通知"""
        task, _ = self.render_case_task(['passed'])
        self.make_case_executions(task, ['failed'], name='Other run case {index}')
        notification = UiScheduledTaskViewSet()._render_task_notification(task, True)
        self.assertNotIn('失败用例', notification.body())

    def test_all_passed_has_no_failed_cases_or_error_line(self):
        _, notification = self.render_case_task(['passed', 'passed'])
        self.assertIn('通过率: 100.0%（2/2）· 失败 0 条', notification.lines)
        self.assertNotIn('失败用例', notification.body())
        self.assertNotIn('错误信息', notification.body())

    def test_failed_cases_are_capped_and_long_names_truncated(self):
        _, notification = self.render_case_task(['failed'] * 12, name='N{index}-' + 'x' * 100)
        failed_cases = notification.lines[3].split('\n')
        self.assertEqual(len(failed_cases), 12)  # 标题行 + 10 条 + 说明行
        self.assertEqual(failed_cases[1], '• ' + ('N0-' + 'x' * 100)[:80] + '...')
        self.assertEqual(failed_cases[-1], '… 仅列出前 10 条，共 12 条')

    def test_suite_error_is_shown_with_results(self):
        """套件自身的错误（如浏览器环境异常）要展示，用例失败的汇总文案不展示"""
        _, _, with_error = self.render_suite_task(['failed', 'failed'], error='浏览器启动失败')
        self.assertIn('执行状态: **执行异常**', with_error.lines)
        self.assertIn('错误信息: 浏览器启动失败', with_error.lines)
        self.assertIn('错误信息: 浏览器启动失败', with_error.email_lines)
        _, _, without_error = self.render_suite_task(['passed', 'failed'])
        self.assertNotIn('错误信息', without_error.body())

    def test_watchdog_timeout_reports_run_error_with_partial_results(self):
        case_label = '用例 Followed shops list and details page (ID=112)'
        reason = '步骤 3 (click) 监控超时（30 秒内未返回）'
        error = f'{case_label} {reason}，已终止套件执行'
        _, _, notification = self.render_suite_task(['passed', 'failed', 'skipped'], error=error)
        for lines in (notification.lines, notification.email_lines):
            self.assertIn('执行状态: **执行异常**', lines)
            self.assertIn('通过率: 33.3%（1/3）· 失败 1 条', lines)
            self.assertIn('失败用例:\n• Case 1', lines)
            self.assertIn(f'错误信息: {error}', lines)

    def test_broken_task_shows_error_instead_of_pass_rate(self):
        notification = self.render_broken_task('登录态不存在')
        self.assertEqual(notification.lines[:3], (
            '任务名称: Daily UI automation', '执行状态: **执行异常**', '错误信息: 登录态不存在'))
        self.assertNotIn('通过率', notification.body())

    def test_long_error_is_truncated_in_webhook_only(self):
        error = '浏览器启动失败: ' + 'x' * 500
        notification = self.render_broken_task(error)
        self.assertIn(error[:200] + '...', notification.body())
        self.assertNotIn(error, notification.body())
        self.assertIn(error, notification.email_body())

    def test_suite_task_without_execution_links_to_report_list(self):
        """线程没启动起来时结果里没有执行记录 ID，退回到该任务的报告列表"""
        task = self.make_task('TEST_SUITE')
        task.last_result = {'status': 'failed', 'error': '线程启动失败'}
        task.error_message = '线程启动失败'
        notification = UiScheduledTaskViewSet()._render_task_notification(task, False)
        self.assertEqual(
            notification.lines[-1],
            f'运行报告: {BASE_URL}/ui-automation/reports'
            f'?project={self.project.id}&scheduled_task={task.id}&task_name=Daily+UI+automation')

    @override_settings(TESTHUB_BASE_URL='')
    def test_no_detail_line_without_base_url(self):
        _, notification = self.render_case_task(['passed'])
        self.assertNotIn('运行报告', notification.body())
        self.assertNotIn('运行报告', notification.email_body())
