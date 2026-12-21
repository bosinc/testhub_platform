"""清理运行明细、操作日志、MCP 日志和报告产物。"""

from django.core.management.base import BaseCommand, CommandError

from apps.core.retention import cleanup_retained_data


class Command(BaseCommand):
    help = '清理过期的运行明细、操作日志、MCP 日志和报告文件'

    def add_arguments(self, parser):
        parser.add_argument(
            '--retention-days',
            type=int,
            default=None,
            help='保留天数，默认读取 settings.DATA_RETENTION_DAYS',
        )
        parser.add_argument('--dry-run', action='store_true', help='只统计不删除')

    def handle(self, *args, **options):
        try:
            result = cleanup_retained_data(
                retention_days=options['retention_days'],
                dry_run=options['dry_run'],
            )
        except ValueError as exc:
            raise CommandError(str(exc)) from exc
        prefix = '[DRY-RUN] ' if result['dry_run'] else ''
        self.stdout.write(self.style.SUCCESS(
            f'{prefix}清理完成：'
            f'MCP待确认 {result["mcp_pending_confirms"]}，'
            f'MCP调用日志 {result["mcp_call_logs"]}，'
            f'API操作日志 {result["api_operation_logs"]}，'
            f'UI操作记录 {result["ui_operation_records"]}，'
            f'API请求历史 {result["api_request_histories"]}，'
            f'API执行 {result["api_test_executions"]}，'
            f'UI执行 {result["ui_test_executions"]}，'
            f'截图记录 {result["ui_screenshots"]}，'
            f'删除文件 {result["files_removed"]}'
        ))
