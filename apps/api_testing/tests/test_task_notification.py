"""覆盖接口定时任务的报告文案、通知渠道格式及执行结果隔离。"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import SimpleTestCase, TestCase, override_settings

from ..models import ApiProject, ApiSuiteExecution, ScheduledTask, TaskExecutionLog, TestSuite
from ..scheduled_tasks import run_scheduled_task
from ..task_notifications import _send_email_notification, _send_webhook_notification, render_task_notification


@override_settings(TESTHUB_BASE_URL='https://testhub.example.com')
class TaskNotificationRenderTests(SimpleTestCase):

    def test_report_uses_task_type_and_this_runs_results(self):
        for task_type, name_key, heading, path in (
            ('API_REQUEST', 'request_name', '失败请求:', 'history'),
            ('SCENARIO_CASE', 'scenario_case_name', '失败用例:', 'scenario-executions'),
        ):
            with self.subTest(task_type=task_type):
                task = ScheduledTask(pk=7, name='API 回归', task_type=task_type)
                log = TaskExecutionLog(result={'results': [
                    {'success': True, name_key: '登录'}, {'success': False, name_key: '下单'},
                ]}, error_message='任务执行未通过')
                notification = render_task_notification(task, log)

                self.assertEqual(notification.title, '**【Testhub-API Testing 测试报告】**')
                self.assertEqual(notification.lines, (
                    '任务名称: API 回归',
                    '执行状态: **已完成**',
                    '通过率: 50.0%（1/2）· 失败 1 条',
                    f'{heading}\n• 下单',
                    f'运行报告: https://testhub.example.com/api-testing/{path}'
                    '?scheduled_task=7&task_name=API+%E5%9B%9E%E5%BD%92',
                ))
                self.assertEqual(notification.email_lines, notification.lines)

    @override_settings(TESTHUB_BASE_URL='')
    def test_execution_error_has_webhook_summary_and_full_email_error(self):
        task = ScheduledTask(pk=7, name='回归任务', task_type='TEST_SUITE')
        error = '执行环境缺失 ' + 'x' * 300
        log = TaskExecutionLog(error_message=error)
        notification = render_task_notification(task, log)

        self.assertEqual(notification.lines, (
            '任务名称: 回归任务', '执行状态: **执行异常**', f'错误信息: {error[:200]}...',
        ))
        self.assertEqual(notification.email_lines[-1], f'错误信息: {error}')

    @override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
    def test_email_delivery_uses_the_shared_notification_sender(self):
        task = ScheduledTask(pk=7, name='回归任务', task_type='API_REQUEST', notify_emails=['qa@example.test'])
        log = TaskExecutionLog(result={'results': [{'success': True}]})
        notification_setting = MagicMock()
        notification_setting.custom_recipients.exists.return_value = False

        with patch('apps.api_testing.task_notifications.NotificationLog.objects.create') as create_log:
            _send_email_notification(task, log, notification_setting)

        email, = mail.outbox
        self.assertEqual(email.to, ['qa@example.test'])
        self.assertEqual(email.subject, '【Testhub-API Testing 测试报告】回归任务')
        self.assertIn('通过率: 100.0%（1/1）· 失败 0 条', email.body)
        self.assertIn('<strong>已完成</strong>', email.alternatives[0].content)
        create_log.assert_called_once()

    def test_webhook_formats_title_for_each_platform_and_delivers_signed_dingtalk(self):
        task = ScheduledTask(pk=7, name='回归任务', task_type='SCENARIO_CASE')
        log = TaskExecutionLog(result={'results': [{'success': False, 'scenario_case_name': '下单'}]})
        bots = [{'type': kind, 'webhook_url': f'https://{kind}.example.com'}
                for kind in ('wechat', 'feishu', 'dingtalk', 'slack')]
        bots[2]['secret'] = 'test-secret'
        config = SimpleNamespace(get_webhook_bots=lambda: bots)
        notification_setting = SimpleNamespace(custom_webhook_bots=[])
        with (
            patch('apps.api_testing.task_notifications.UnifiedNotificationConfig.objects.filter', return_value=[config]),
            patch('apps.api_testing.task_notifications.post_json_webhook') as post,
            patch('apps.api_testing.task_notifications.NotificationLog.objects.create'),
        ):
            _send_webhook_notification(task, log, notification_setting, config, False)

        wechat, feishu, dingtalk, slack = [call.args[1] for call in post.call_args_list]
        title = '【Testhub-API Testing 测试报告】'
        self.assertTrue(wechat['markdown']['content'].startswith(f'**{title}**\n\n'))
        self.assertIn('失败用例:\n\n• 下单', wechat['markdown']['content'])
        self.assertEqual(feishu['card']['header']['title']['content'], title)
        self.assertEqual(dingtalk['markdown']['title'], title)
        self.assertIn('&sign=', post.call_args_list[2].args[0])
        self.assertTrue(slack['text'].startswith(f'*{title}*\n'))
        self.assertIn('执行状态: *已完成*', slack['text'])


class ScheduledNotificationOutcomeTests(TestCase):
    @override_settings(TESTHUB_BASE_URL='https://testhub.example.com')
    def test_suite_report_links_to_this_run_and_includes_suite_error(self):
        user = get_user_model().objects.create_user(username='suite-notification')
        project = ApiProject.objects.create(name='接口项目', owner=user)
        suite = TestSuite.objects.create(name='回归套件', project=project, created_by=user)
        task = ScheduledTask.objects.create(name='套件回归', task_type='TEST_SUITE', test_suite=suite, created_by=user)
        execution = ApiSuiteExecution.objects.create(
            test_suite=suite, scheduled_task=task, executed_by=user, status='FAILED', error_message='执行中断',
        )
        log = TaskExecutionLog(result={'suite_execution_id': execution.pk, 'results': [
            {'status': 'COMPLETED', 'scenario_case_name': '登录'},
            {'status': 'FAILED', 'scenario_case_name': '下单'},
        ]})

        notification = render_task_notification(task, log)

        self.assertIn('通过率: 50.0%（1/2）· 失败 1 条', notification.lines)
        self.assertIn('失败用例:\n• 下单', notification.lines)
        self.assertIn('错误信息: 执行中断', notification.lines)
        self.assertEqual(notification.lines[-1], (
            f'运行报告: https://testhub.example.com/api-testing/reports/{execution.pk}'
            f'?scheduled_task={task.pk}&task_name=%E5%A5%97%E4%BB%B6%E5%9B%9E%E5%BD%92'
        ))

    def test_notification_error_does_not_change_execution_outcome(self):
        user = get_user_model().objects.create_user(username='scheduled-notification')
        task = ScheduledTask.objects.create(name='notification failure', created_by=user)
        log = TaskExecutionLog.objects.create(task=task, executed_by=user)
        with patch('apps.api_testing.scheduled_tasks.execute_scheduled_task', return_value={'success': True}) as execute:
            with patch('apps.api_testing.scheduled_tasks.send_task_notification', side_effect=RuntimeError('delivery failed')):
                with self.assertLogs('apps.api_testing.scheduled_tasks', level='ERROR'):
                    run_scheduled_task(task.pk, log.pk)
                run_scheduled_task(task.pk, log.pk)

        execute.assert_called_once()
        log.refresh_from_db()
        task.refresh_from_db()
        self.assertEqual(log.status, 'COMPLETED')
        self.assertIsNotNone(log.duration)
        self.assertEqual((task.successful_runs, task.failed_runs), (1, 0))
