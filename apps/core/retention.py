"""运行明细、操作日志和报告产物的统一保留策略。"""

from datetime import datetime, timedelta, timezone as dt_timezone
from pathlib import Path
import shutil
from urllib.parse import unquote, urlparse

from django.conf import settings
from django.core.files.storage import default_storage
from django.db.models import Q
from django.utils import timezone


DEFAULT_BATCH_SIZE = 500
UI_SCREENSHOT_SUFFIXES = {'.png', '.jpg', '.jpeg', '.webp', '.gif'}


def _delete_queryset_in_batches(queryset, *, dry_run=False, batch_size=DEFAULT_BATCH_SIZE):
    """按主键批量删除，避免一次性锁住整张高增长表。"""
    model = queryset.model
    if dry_run:
        return queryset.count()

    deleted = 0
    while True:
        ids = list(queryset.order_by('pk').values_list('pk', flat=True)[:batch_size])
        if not ids:
            return deleted
        deleted += model.objects.filter(pk__in=ids).delete()[0]


def _safe_media_path(value):
    """只返回 MEDIA_ROOT 内的路径，避免清理字段误删宿主机其他文件。"""
    if not value:
        return None
    path_value = unquote(urlparse(str(value)).path)
    media_url = settings.MEDIA_URL.rstrip('/')
    if media_url and path_value.startswith(f'{media_url}/'):
        relative = path_value[len(media_url) + 1:]
    else:
        relative = path_value.lstrip('/')

    media_root = Path(settings.MEDIA_ROOT).resolve()
    candidate = (media_root / relative).resolve()
    if candidate == media_root or media_root not in candidate.parents:
        return None
    return candidate


def _remove_path(path):
    """删除报告文件或目录，返回是否实际删除。"""
    if not path or not path.exists():
        return False
    if path.is_dir():
        shutil.rmtree(path)
    else:
        path.unlink()
    return True


def _remove_ui_report_files(executions):
    """删除 UI 执行记录引用的报告和产物文件。"""
    removed = 0
    for execution in executions:
        candidates = []
        report_path = _safe_media_path(execution.report_url)
        if report_path:
            candidates.append(report_path)
        manifest = execution.artifact_manifest or []
        if isinstance(manifest, dict):
            manifest = [manifest]
        for item in manifest:
            if isinstance(item, dict):
                raw_path = item.get('path') or item.get('url')
            else:
                raw_path = item
            artifact_path = _safe_media_path(raw_path)
            if artifact_path:
                candidates.append(artifact_path)
        for path in {path for path in candidates if path}:
            try:
                removed += int(_remove_path(path))
            except OSError:
                # 文件已经被人工清理时不阻断数据库记录清理。
                continue
    return removed


def remove_api_execution_artifacts(execution_ids):
    """删除 API 执行对应的 Allure results 和 report 目录。"""
    report_root = Path(settings.MEDIA_ROOT)
    removed = 0
    for execution_id in set(execution_ids or []):
        for relative in (
            f'api-testing/allure-results/execution_{execution_id}',
            f'api-testing/allure-reports/execution_{execution_id}',
        ):
            try:
                removed += int(_remove_path((report_root / relative).resolve()))
            except OSError:
                # 单个报告目录删除失败不阻断数据库记录删除。
                continue
    return removed


def remove_ui_execution_artifacts(executions):
    """删除 UI 执行报告、产物文件和 Screenshot 图片文件。"""
    from apps.ui_automation.models import Screenshot

    executions = list(executions or [])
    removed = _remove_ui_report_files(executions)
    execution_ids = [execution.pk for execution in executions if execution.pk]
    for screenshot in Screenshot.objects.filter(
        execution_id__in=execution_ids).only('image'):
        if not screenshot.image:
            continue
        try:
            default_storage.delete(screenshot.image.name)
            removed += 1
        except Exception:
            # 文件已经丢失或存储暂时不可用时，仍继续删除数据库记录。
            continue
    return removed


def _remove_stale_ui_screenshot_files(cutoff, *, dry_run=False):
    """清理按相对路径写入的步骤截图，以及无执行记录关联的失败截图。"""
    from apps.ui_automation.case_screenshots import SCREENSHOT_DIR

    roots = (Path(settings.BASE_DIR) / 'screenshots',
             Path(settings.MEDIA_ROOT) / SCREENSHOT_DIR / 'untracked')
    removed = 0
    for path in (path for root in roots for path in root.rglob('*')):
        if not path.is_file() or path.suffix.lower() not in UI_SCREENSHOT_SUFFIXES:
            continue
        try:
            modified_at = datetime.fromtimestamp(path.stat().st_mtime, tz=dt_timezone.utc)
        except OSError:
            continue
        if modified_at >= cutoff:
            continue
        if dry_run:
            removed += 1
            continue
        try:
            path.unlink()
            removed += 1
        except OSError:
            # 单个截图删除失败不阻断其他记录和文件的清理。
            continue
    return removed


def cleanup_retained_data(*, retention_days=None, dry_run=False):
    """清理过期的运行明细、操作日志、MCP 日志和报告文件。"""
    from apps.api_testing.models import (
        ApiSuiteExecution,
        OperationLog,
        RequestHistory,
        TaskExecutionLog,
        TestExecution as ApiTestExecution,
    )
    from apps.mcp.models import McpCallLog, McpPendingConfirm
    from apps.ui_automation.models import (
        OperationRecord,
        Screenshot,
        TestCaseExecution as UiTestCaseExecution,
        TestExecution as UiTestExecution,
    )

    now = timezone.now()
    days = retention_days if retention_days is not None else settings.DATA_RETENTION_DAYS
    if days < 1:
        raise ValueError('retention_days 必须大于等于 1')
    cutoff = now - timedelta(days=days)
    result = {
        'mcp_pending_confirms': 0,
        'mcp_call_logs': 0,
        'api_operation_logs': 0,
        'ui_operation_records': 0,
        'api_request_histories': 0,
        'api_task_execution_logs': 0,
        'api_suite_executions': 0,
        'api_test_executions': 0,
        'ui_test_case_executions': 0,
        'ui_test_executions': 0,
        'ui_screenshots': 0,
        'files_removed': 0,
        'dry_run': dry_run,
    }

    # confirm 令牌过期后不再有业务用途，已消费/拒绝记录也只留一天供排查。
    pending_cutoff = now - timedelta(days=1)
    result['mcp_pending_confirms'] = _delete_queryset_in_batches(
        McpPendingConfirm.objects.filter(
            Q(expires_at__lt=now)
            | Q(status__in=['consumed', 'rejected', 'expired'], updated_at__lt=pending_cutoff)
        ),
        dry_run=dry_run,
    )
    result['mcp_call_logs'] = _delete_queryset_in_batches(
        McpCallLog.objects.filter(created_at__lt=cutoff), dry_run=dry_run)

    result['api_operation_logs'] = _delete_queryset_in_batches(
        OperationLog.objects.filter(created_at__lt=cutoff), dry_run=dry_run)
    result['ui_operation_records'] = _delete_queryset_in_batches(
        OperationRecord.objects.filter(created_at__lt=cutoff), dry_run=dry_run)
    result['api_request_histories'] = _delete_queryset_in_batches(
        RequestHistory.objects.filter(executed_at__lt=cutoff), dry_run=dry_run)
    result['api_task_execution_logs'] = _delete_queryset_in_batches(
        TaskExecutionLog.objects.filter(created_at__lt=cutoff), dry_run=dry_run)

    # 先收集 API 报告对应的执行 ID，删除数据库记录后仍可清理媒体目录。
    api_execution_ids = set(
        ApiTestExecution.objects.filter(
            created_at__lt=cutoff,
            status__in=['COMPLETED', 'FAILED', 'CANCELLED'],
        ).values_list('id', flat=True)
    )
    old_suite_rows = list(
        ApiSuiteExecution.objects.filter(
            created_at__lt=cutoff,
            status__in=['COMPLETED', 'FAILED', 'CANCELLED'],
        ).only('id', 'results')
    )
    for suite in old_suite_rows:
        for item in suite.results or []:
            if isinstance(item, dict) and item.get('execution_id'):
                try:
                    api_execution_ids.add(int(item['execution_id']))
                except (TypeError, ValueError):
                    continue

    if not dry_run:
        result['files_removed'] += remove_api_execution_artifacts(api_execution_ids)

    result['api_suite_executions'] = _delete_queryset_in_batches(
        ApiSuiteExecution.objects.filter(
            created_at__lt=cutoff,
            status__in=['COMPLETED', 'FAILED', 'CANCELLED'],
        ),
        dry_run=dry_run,
    )
    result['api_test_executions'] = _delete_queryset_in_batches(
        ApiTestExecution.objects.filter(
            created_at__lt=cutoff,
            status__in=['COMPLETED', 'FAILED', 'CANCELLED'],
        ),
        dry_run=dry_run,
    )

    old_ui_executions = list(
        UiTestExecution.objects.filter(
            created_at__lt=cutoff,
            status__in=['SUCCESS', 'FAILED', 'ABORTED'],
        ).only('id', 'report_url', 'artifact_manifest')
    )
    if not dry_run:
        result['files_removed'] += remove_ui_execution_artifacts(old_ui_executions)

    screenshot_rows = list(
        Screenshot.objects.filter(
            execution__created_at__lt=cutoff,
            execution__status__in=['SUCCESS', 'FAILED', 'ABORTED'],
        ).only('id', 'image')
    )
    result['ui_screenshots'] = _delete_queryset_in_batches(
        Screenshot.objects.filter(
            execution__created_at__lt=cutoff,
            execution__status__in=['SUCCESS', 'FAILED', 'ABORTED'],
        ),
        dry_run=dry_run,
    )
    result['files_removed'] += _remove_stale_ui_screenshot_files(
        cutoff, dry_run=dry_run)
    result['ui_test_case_executions'] = _delete_queryset_in_batches(
        UiTestCaseExecution.objects.filter(
            created_at__lt=cutoff,
            status__in=['passed', 'failed', 'error'],
        ),
        dry_run=dry_run,
    )
    result['ui_test_executions'] = _delete_queryset_in_batches(
        UiTestExecution.objects.filter(
            created_at__lt=cutoff,
            status__in=['SUCCESS', 'FAILED', 'ABORTED'],
        ),
        dry_run=dry_run,
    )
    return result
