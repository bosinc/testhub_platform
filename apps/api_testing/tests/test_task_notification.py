"""定时任务通知文案渲染的单元测试（不依赖 DB）。

覆盖通知里的执行时间：数据库存的是 UTC，通知里要显示本地时间。
"""
from datetime import datetime, timezone as dt_timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from ..models import ScheduledTask, TaskExecutionLog
from ..scheduled_tasks import run_scheduled_task
from ..task_notifications import _send_email_notification, render_task_notification


class TaskNotificationRenderTests(SimpleTestCase):

    def render(self):
        task = MagicMock()
        task.name = '回归任务'
        task.get_task_type_display.return_value = '测试套件执行'
        execution_log = SimpleNamespace(created_at=datetime(2026, 11, 23, 18, 30, 45, tzinfo=dt_timezone.utc))
        return render_task_notification(task, execution_log, True)

    def test_run_time_uses_local_timezone(self):
        """UTC 18:30 在东八区是次日 02:30，Webhook 正文和邮件正文都按本地时间显示"""
        with timezone.override('Asia/Shanghai'):
            notification = self.render()
        for text in (notification.body(), notification.email_body()):
            self.assertIn('2026-11-24 02:30:45', text)
            self.assertNotIn('18:30:45', text)

    def test_email_delivery_uses_the_shared_notification_sender(self):
        task = MagicMock()
        task.name = '回归任务'
        task.get_task_type_display.return_value = '测试套件执行'
        task.notify_emails = ['qa@example.test']
        execution_log = SimpleNamespace(
            created_at=datetime(2026, 11, 23, 18, 30, 45, tzinfo=dt_timezone.utc),
            result={}, error_message='',
        )
        notification_setting = MagicMock()
        notification_setting.custom_recipients.exists.return_value = False

        with patch('apps.api_testing.task_notifications.send_email', return_value=(True, 'ok')) as send_email, \
                patch('apps.api_testing.task_notifications.NotificationLog.objects.create') as create_log:
            _send_email_notification(task, execution_log, notification_setting, None, True)

        self.assertEqual(send_email.call_args.args[1], ['qa@example.test'])
        self.assertEqual(send_email.call_args.kwargs['subject'], '定时任务执行成功: 回归任务')
        self.assertTrue(create_log.called)


class ScheduledNotificationOutcomeTests(TestCase):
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
