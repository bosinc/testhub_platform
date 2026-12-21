"""列表接口通用的日期区间过滤工具。"""
from datetime import datetime, time, timedelta

from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework.exceptions import ValidationError


def _parse_date_param(value, param_name):
    if value in (None, ''):
        return None
    try:
        parsed_date = parse_date(str(value).strip())
    except ValueError:
        parsed_date = None
    if not parsed_date:
        raise ValidationError({param_name: '日期格式应为 YYYY-MM-DD'})
    return parsed_date


def _day_start(date):
    return timezone.make_aware(datetime.combine(date, time.min), timezone.get_current_timezone())


def filter_by_date_range(queryset, query_params, field_name='created_at'):
    """按 start_date / end_date（含当天，YYYY-MM-DD）过滤指定时间字段。

    使用当前时区换算后的时间边界而不是 ``__date`` 查询：MySQL 的 ``__date``
    依赖 CONVERT_TZ，时区表未初始化时会返回 NULL 导致过滤结果为空。
    """
    start_date = _parse_date_param(query_params.get('start_date'), 'start_date')
    end_date = _parse_date_param(query_params.get('end_date'), 'end_date')
    if start_date:
        queryset = queryset.filter(**{f'{field_name}__gte': _day_start(start_date)})
    if end_date:
        queryset = queryset.filter(**{f'{field_name}__lt': _day_start(end_date + timedelta(days=1))})
    return queryset
