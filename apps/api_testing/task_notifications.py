"""Render and deliver scheduled API testing notifications."""

import logging
import json

import requests
from django.conf import settings
from apps.monitor.utils.notifiers import post_json_webhook, send_email, sign_dingtalk_webhook

from django.utils import timezone

from apps.core.models import UnifiedNotificationConfig
from apps.core.notification_templates import render_notification, status_text

from .models import NotificationLog, TaskNotificationSetting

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
        _send_email_notification(task, execution_log, notification_setting, config, success)
    if notification_setting.notification_type in ('webhook', 'both'):
        _send_webhook_notification(task, execution_log, notification_setting, config, success)


def render_task_notification(task, execution_log, success, **extra):
    """渲染定时任务通知文案，模板见 apps/core/notification_templates.py"""
    return render_notification(
        'api_testing.scheduled_task',
        task_name=task.name,
        status_text=status_text(success),
        # 转换执行时间到本地时区
        run_time=timezone.localtime(execution_log.created_at).strftime('%Y-%m-%d %H:%M:%S'),
        task_type=task.get_task_type_display(),
        **extra,
    )

def _send_email_notification(task, execution_log, notification_setting, notification_config, success):
    """发送邮件通知"""
    try:
        logger.info("=== 开始发送邮件通知 ===")

        # 过滤掉详细的测试结果数据，只保留概要信息
        summary_info = ''
        if execution_log.result:
            result_data = execution_log.result
            # 只保留高级概要字段,过滤掉详细的'results'数组
            summary_fields = {
                'success': result_data.get('success'),
                'execution_id': result_data.get('execution_id'),
                'passed_count': result_data.get('passed_count'),
                'failed_count': result_data.get('failed_count'),
                'total_count': result_data.get('total_count')
            }
            # 只保留有值的字段
            summary_info = '\n'.join([f'{k}: {v}' for k, v in summary_fields.items() if v is not None])

        # 准备邮件内容
        notification = render_task_notification(
            task, execution_log, success,
            summary=summary_info,
            error_message=execution_log.error_message,
        )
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
        sent, detail = send_email(message, recipients, subject=subject)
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
        notification = render_task_notification(task, execution_log, success)
        title = notification.title
        # 企业微信、钉钉行间空一行，其余平台单换行
        markdown_body = notification.body('\n\n')
        plain_body = notification.body('\n')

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
                        "content": f"**{title}**\n\n{markdown_body}"
                    }
                }
            elif bot_type == 'feishu':  # 飞书
                message_data = {
                    "msg_type": "interactive",
                    "card": {
                        "elements": [{
                            "tag": "div",
                            "text": {
                                "content": f"**{title}**\n{plain_body}",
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
                        "text": f"**{title}**\n\n{markdown_body}"
                    }
                }

                # 钉钉机器人签名验证
                secret = bot.get('secret')
                if secret:
                    webhook_url = sign_dingtalk_webhook(webhook_url, secret)

                    logger.info(f"钉钉机器人签名验证 - 时间戳: {timestamp}")
                    logger.info(f"签名字符串: {string_to_sign}")
                    logger.info(f"生成的签名: {sign}")
                    logger.info(f"最终URL: {webhook_url}")
                else:
                    logger.info("钉钉机器人未配置签名密钥，使用无签名模式")
            elif bot_type == 'slack':  # Slack Incoming Webhook
                # Slack Incoming Webhook 接收简单的 text 载荷。
                message_data = {
                    "text": f"{title}\n{plain_body}"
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
