"""Render and deliver scheduled API testing notifications."""

import json
import logging
from urllib.parse import urlencode

import requests
from django.conf import settings
from django.utils import timezone

from apps.core.models import UnifiedNotificationConfig
from apps.core.notification_templates import render_failed_cases, render_notification, render_text
from apps.monitor.utils.notifiers import post_json_webhook, send_email, sign_dingtalk_webhook

from .models import ApiSuiteExecution, NotificationLog, TaskNotificationSetting

logger = logging.getLogger(__name__)


def save_task_notification_settings(task, notification_type):
    """Apply the notification defaults selected on the scheduled task form."""
    active = UnifiedNotificationConfig.objects.filter(is_active=True)
    config = None
    if notification_type in ('webhook', 'both'):
        config = active.filter(config_type__in=(
            'webhook_wechat', 'webhook_feishu', 'webhook_dingtalk', 'webhook_slack',
        )).first()
    if config is None:
        config = active.filter(is_default=True).first()
    TaskNotificationSetting.objects.update_or_create(task=task, defaults={
        'notification_type': notification_type,
        'is_enabled': task.notify_on_success or task.notify_on_failure,
        'notify_on_success': task.notify_on_success,
        'notify_on_failure': task.notify_on_failure,
        'notification_config': config,
    })


def send_task_notification(task, execution_log, *, success):
    """Check notification rules once after the execution result has been saved."""
    notification_setting = task.notification_settings.first()
    execution_status = 'success' if success else 'failed'
    if not notification_setting or not notification_setting.should_notify(execution_status):
        return

    config = notification_setting.get_notification_config()
    if not config and not notification_setting.custom_webhook_bots and not notification_setting.custom_recipients.exists():
        return

    if notification_setting.notification_type in ('email', 'both'):
        _send_email_notification(task, execution_log, notification_setting)
    if notification_setting.notification_type in ('webhook', 'both'):
        _send_webhook_notification(task, execution_log, notification_setting, config, success)


def _task_detail_url(task, suite_execution_id):
    """套件任务优先链接到本次报告，其余链接到对应任务的执行记录列表。"""
    if not settings.TESTHUB_BASE_URL:
        return None
    path = {
        'API_REQUEST': 'history',
        'SCENARIO_CASE': 'scenario-executions',
        'TEST_SUITE': 'reports',
    }.get(task.task_type)
    if not path:
        return None
    if suite_execution_id:
        path = f'{path}/{suite_execution_id}'
    query = urlencode({'scheduled_task': task.pk, 'task_name': task.name})
    return f'{settings.TESTHUB_BASE_URL}/api-testing/{path}?{query}'


def render_task_notification(task, execution_log):
    """用本次执行日志生成报告，避免并发运行时读到任务上的最新结果。"""
    result = execution_log.result or {}
    results = result.get('results') or []
    suite_execution_id = result.get('suite_execution_id')
    error_message = ''
    if task.task_type == 'TEST_SUITE':
        failed = [item for item in results if item.get('status') != 'COMPLETED']
        if suite_execution_id:
            # 套件本身的异常与场景用例失败分开记录，即使已有部分结果也要显示。
            error_message = ApiSuiteExecution.objects.filter(pk=suite_execution_id).values_list(
                'error_message', flat=True).first() or ''
    else:
        failed = [item for item in results if not item.get('success')]
    is_request = task.task_type == 'API_REQUEST'
    name_key = 'request_name' if is_request else 'scenario_case_name'
    names = [item[name_key] for item in failed if item.get(name_key)]
    total_count = len(results)
    success_count = total_count - len(failed)
    if not total_count and not error_message:
        error_message = execution_log.error_message or ''
    # 与 UI 报告一致，有执行结果时省略任务层重复的失败汇总。
    error_summary = error_message[:200] + '...' if len(error_message) > 200 else error_message

    return render_notification(
        'api_testing.scheduled_task',
        task_name=task.name,
        status_text=render_text(
            'scheduled_test_report.run_status.completed' if total_count else 'scheduled_test_report.run_status.error'),
        pass_rate=f'{success_count / total_count * 100:.1f}%' if total_count else None,
        success_count=success_count,
        total_count=total_count,
        failed_count=len(failed),
        failed_cases=render_failed_cases(names, is_request=is_request),
        detail_url=_task_detail_url(task, suite_execution_id),
        error_message=error_message,
        error_summary=error_summary,
    )


def _send_email_notification(task, execution_log, notification_setting):
    """发送邮件通知"""
    try:
        logger.info("=== 开始发送邮件通知 ===")

        # 准备邮件内容
        notification = render_task_notification(task, execution_log)
        subject = notification.email_subject
        message = notification.email_body()

        # 获取收件人列表
        recipients = []
        # 首先检查自定义收件人
        if notification_setting.custom_recipients.exists():
            recipients = [user.email for user in notification_setting.custom_recipients.all() if user.email]
            logger.info(f"使用自定义收件人: {recipients}")

        # 如果定时任务表单中指定了通知邮箱，也添加到收件人列表
        if hasattr(task, 'notify_emails') and task.notify_emails:
            if isinstance(task.notify_emails, list):
                recipients.extend(task.notify_emails)
            else:
                recipients.append(task.notify_emails)
            logger.info(f"添加任务表单中的通知邮箱: {task.notify_emails}")

        # 去重收件人
        recipients = list(set(recipients))
        logger.info(f"最终收件人列表: {recipients}")

        if not recipients:
            logger.warning("没有找到任何邮件收件人")
            return

        # 发送邮件
        from_email = settings.DEFAULT_FROM_EMAIL
        logger.info(f"准备发送邮件，发件人: {from_email}, 收件人: {recipients}")
        sent, detail = send_email(message, recipients, subject=subject, html_message=notification.email_html_body())
        if not sent:
            raise RuntimeError(detail)
        logger.info("邮件发送成功")

        # 记录通知日志
        NotificationLog.objects.create(
            task=task,
            task_name=task.name,
            task_type=task.task_type,
            notification_type='task_execution',
            sender_name='系统邮件通知',
            sender_email=from_email,
            recipient_info=[{'email': email} for email in recipients],
            notification_content=message,
            status='success',
            sent_at=timezone.now()
        )

    except Exception as e:
        logger.error(f"发送邮件通知失败: {str(e)}", exc_info=True)
        # 记录通知发送失败的日志
        try:
            NotificationLog.objects.create(
                task=task,
                task_name=task.name,
                task_type=task.task_type,
                notification_type='task_execution',
                sender_name='系统邮件通知',
                sender_email=settings.DEFAULT_FROM_EMAIL,
                recipient_info=[{'email': email} for email in recipients] if 'recipients' in locals() else [],
                notification_content=f"发送邮件通知失败: {str(e)}",
                status='failed',
                error_message=str(e)
            )
        except:
            pass

def _send_webhook_notification(task, execution_log, notification_setting, notification_config, success):
    """发送Webhook通知"""
    try:
        logger.info("=== 开始发送Webhook通知 ===")

        all_webhook_bots = []

        # 使用统一的通知配置
        try:
            from apps.core.models import UnifiedNotificationConfig
            all_webhook_configs = UnifiedNotificationConfig.objects.filter(
                config_type__in=['webhook_wechat', 'webhook_feishu', 'webhook_dingtalk', 'webhook_slack'],
                is_active=True
            )
            logger.info("使用统一通知配置 (UnifiedNotificationConfig)")

            for config in all_webhook_configs:
                bots = config.get_webhook_bots()
                for bot in bots:
                    # 只添加启用了"接口测试"的机器人
                    if bot.get('enabled', True) and bot.get('enable_api_testing', True):
                        all_webhook_bots.append(bot)
                        logger.info(f"从统一配置获取机器人: {bot.get('name')} (接口测试已启用)")
                    elif bot.get('enabled', True):
                        logger.info(f"统一配置机器人 {bot.get('name')} 未启用接口测试，跳过")

        except ImportError:
            logger.warning("无法导入统一配置，尝试使用 API 测试模块配置")
            # 回退到旧的逻辑
            if notification_config:
                bots = notification_config.get_webhook_bots()
                for bot in bots:
                    if bot.get('enabled', True):
                        all_webhook_bots.append(bot)
                        logger.info(f"从 API 测试配置获取机器人: {bot.get('name')}")
        except Exception as e:
            logger.error(f"获取统一配置时出错: {e}")

        # 获取自定义机器人配置 (覆盖同名/同类型或者是累加，这里选择累加)
        if notification_setting.custom_webhook_bots:
            logger.info(f"发现自定义Webhook机器人配置: {len(notification_setting.custom_webhook_bots)}个")
            for bot_type, bot_config in notification_setting.custom_webhook_bots.items():
                # 构造统一的bot结构
                bot_data = {
                    'type': bot_type,
                    'name': bot_config.get('name', f'自定义{bot_type}机器人'),
                    'webhook_url': bot_config.get('webhook_url'),
                    'enabled': bot_config.get('enabled', True)
                }
                if bot_type == 'dingtalk' and bot_config.get('secret'):
                    bot_data['secret'] = bot_config.get('secret')

                if bot_data.get('enabled', True) and bot_data.get('webhook_url'):
                    all_webhook_bots.append(bot_data)

        if not all_webhook_bots:
            logger.warning("没有找到任何启用的webhook机器人配置")
            return

        logger.info(f"总共找到 {len(all_webhook_bots)} 个待发送的webhook机器人")

        # 准备通知内容
        notification = render_task_notification(task, execution_log)
        title = notification.plain_title
        markdown_title = notification.bold_title()
        plain_body = notification.body()
        # Markdown 的空行也适用于失败用例列表内部，Slack 使用单换行。
        markdown_body = plain_body.replace('\n', '\n\n')

        # 为不同的机器人平台准备消息格式
        for bot in all_webhook_bots:
            if not bot.get('enabled', True) or not bot.get('webhook_url'):
                logger.info(f"跳过未启用或无URL的机器人: {bot.get('name', 'Unknown')}")
                continue

            bot_type = bot.get('type', 'unknown')
            webhook_url = bot['webhook_url']
            logger.info(f"发送通知到 {bot_type} 机器人: {bot.get('name', 'Unknown')}")

            # 根据机器人类型构造消息格式
            if bot_type == 'wechat':  # 企业微信
                message_data = {
                    "msgtype": "markdown",
                    "markdown": {
                        "content": f"{markdown_title}\n\n{markdown_body}"
                    }
                }
            elif bot_type == 'feishu':  # 飞书
                message_data = {
                    "msg_type": "interactive",
                    "card": {
                        "elements": [{
                            "tag": "div",
                            "text": {
                                "content": f"{markdown_title}\n\n{markdown_body}",
                                "tag": "lark_md"
                            }
                        }],
                        "header": {
                            "title": {
                                "content": title,
                                "tag": "plain_text"
                            },
                            "template": "green" if success else "red"
                        }
                    }
                }
            elif bot_type == 'dingtalk':  # 钉钉
                message_data = {
                    "msgtype": "markdown",
                    "markdown": {
                        "title": title,
                        "text": f"{markdown_title}\n\n{markdown_body}"
                    }
                }

                # 钉钉机器人签名验证
                secret = bot.get('secret')
                if secret:
                    webhook_url = sign_dingtalk_webhook(webhook_url, secret)
                else:
                    logger.info("钉钉机器人未配置签名密钥，使用无签名模式")
            elif bot_type == 'slack':  # Slack Incoming Webhook
                # Slack 使用单星号加粗标题和执行状态。
                message_data = {
                    "text": f"{notification.bold_title('*')}\n{plain_body.replace('**', '*')}"
                }
            else:  # 通用格式
                message_data = {
                    "text": f"{title}\n{plain_body}"
                }

            # 发送webhook请求
            try:
                response = post_json_webhook(webhook_url, message_data, timeout=10)
                response.raise_for_status()
                logger.info(f"Webhook通知发送成功 - {bot_type}: {response.status_code}")

                # 记录成功的通知日志
                NotificationLog.objects.create(
                    task=task,
                    task_name=task.name,
                    task_type=task.task_type,
                    notification_type='task_execution',
                    sender_name=f'系统Webhook通知-{bot_type}',
                    sender_email='',
                    recipient_info=[],
                    webhook_bot_info={
                        'bot_type': bot_type,
                        'bot_name': bot.get('name', 'Unknown'),
                        'webhook_url': webhook_url[:50] + '...' if len(webhook_url) > 50 else webhook_url
                    },
                    notification_content=json.dumps(message_data, ensure_ascii=False),
                    status='success',
                    sent_at=timezone.now(),
                    response_info={
                        'status_code': response.status_code,
                        'response_text': response.text[:500]
                    }
                )

            except requests.exceptions.RequestException as e:
                logger.error(f"Webhook通知发送失败 - {bot_type}: {str(e)}")

                # 记录失败的通知日志
                try:
                    NotificationLog.objects.create(
                        task=task,
                        task_name=task.name,
                        task_type=task.task_type,
                        notification_type='task_execution',
                        sender_name=f'系统Webhook通知-{bot_type}',
                        sender_email='',
                        recipient_info=[],
                        webhook_bot_info={
                            'bot_type': bot_type,
                            'bot_name': bot.get('name', 'Unknown'),
                            'webhook_url': webhook_url[:50] + '...' if len(webhook_url) > 50 else webhook_url
                        },
                        notification_content=json.dumps(message_data, ensure_ascii=False),
                        status='failed',
                        error_message=str(e),
                        sent_at=timezone.now()
                    )
                except:
                    pass

        logger.info("=== 结束发送Webhook通知 ===")

    except Exception as e:
        logger.error(f"发送Webhook通知失败: {str(e)}", exc_info=True)
