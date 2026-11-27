from rest_framework import mixins, viewsets, status
from rest_framework import serializers
from rest_framework.decorators import action, api_view
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from rest_framework.exceptions import PermissionDenied, ValidationError
from django.contrib.auth import get_user_model
from django.shortcuts import get_object_or_404
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import filters
from django.db import models
from django.db.models import Exists, OuterRef
from django.db import transaction
from django.utils import timezone
from django.http import HttpResponse, FileResponse, Http404, HttpResponseNotFound
from django.views.static import serve
from django.conf import settings
from django.views.decorators.csrf import csrf_exempt
import requests
import time
import os
import json
import logging
import re
import uuid
import subprocess
from urllib.parse import parse_qsl, quote, urlsplit
from datetime import datetime, timedelta
from copy import deepcopy

from .models import (
    ApiProject, ApiCollection, ApiRequest, Environment,
    RequestHistory, ScenarioCase, ScenarioCaseFolder, ScenarioStep, TestExecution,
    ScheduledTask, TaskExecutionLog, NotificationLog,
    TaskNotificationSetting, OperationLog, AIServiceConfig,
    TestSuite, ApiSuiteExecution,
)

from .serializers import (
    ApiProjectSerializer, ApiCollectionSerializer, ApiRequestSerializer,
    ApiCollectionTreeSerializer, ApiRequestTreeSerializer,
    EnvironmentSerializer, RequestHistorySerializer, ScenarioCaseSerializer,
    ScenarioCaseFolderSerializer, TestExecutionSerializer,
    StepExecutionSerializer, UserSerializer,
    ScheduledTaskSerializer, TaskExecutionLogSerializer,
    NotificationLogSerializer, TaskNotificationSettingSerializer,
    NotificationLogDetailSerializer,
    TaskNotificationSettingDetailSerializer, OperationLogSerializer,
    TestSuiteSerializer, ApiSuiteExecutionSerializer, ApiSuiteExecutionReportSerializer, AIServiceConfigSerializer,
    ScenarioCaseTreeSerializer, ScenarioCaseFolderTreeSerializer, ScenarioCaseDetailSerializer,
)

logger = logging.getLogger(__name__)

from .utils import (
    execute_assertions,
    execute_scenario_case,
    execute_test_suite,
    extract_response_variables,
)
from .operation_logger import log_operation
from apps.projects.services import ensure_workspace_project_for_module, soft_delete_module_project, sync_project_members_from_module, sync_workspace_project_from_module
from .importers import parse_collection
from .environment_resolver import EnvironmentResolver, environment_variables, resolve_request_base
from .request_dto import REQUEST_FIELDS, normalize_request, request_from_model
from .request_executor import (
    build_transport, execute_request, resolve_scoped_request, response_body_preview)
from .scenario_variables import VariableScope
from .database_service import (
    DEBUG_TIMEOUT,
    DatabaseStepError,
    result_payload,
    run_step as run_database_step,
    shrink,
)
from apps.core.task_queue import enqueue_task
from apps.core.notification_templates import render_notification, status_text
from .scenario_service import (
    delete_scenario_with_references,
    import_api_request,
    import_scenario_steps,
    load_definition,
    resolve_source,
    save_definition,
    step_capabilities,
    validate_only,
)
from .scenario_definition import clone_definition
User = get_user_model()


def _wants_async(payload):
    """Accept ``async`` as a JSON boolean or a string flag from form posts."""
    value = payload.get('async') if hasattr(payload, 'get') else None
    if isinstance(value, bool):
        return value
    return str(value).lower() in ('1', 'true', 'yes')


def _parse_sibling_ids(value):
    """Validate the complete ordered sibling id list submitted by a move request."""
    if not isinstance(value, list) or not value:
        return None, '必须提交目标目录下完整的同级节点列表'
    parsed = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, int):
            return None, '同级节点列表必须由整数 id 组成'
        parsed.append(item)
    return parsed, None


def _collection_is_ancestor_of(ancestor, node):
    """Return True when ``ancestor`` is ``node`` or one of its parent collections."""
    seen = set()
    current = node
    while current is not None:
        if current.pk == ancestor.pk:
            return True
        if current.pk in seen:
            return False
        seen.add(current.pk)
        current = current.parent
    return False


def _renumber_siblings(queryset):
    """Persist a compact 0..n-1 ``order`` for one sibling set."""
    siblings = list(queryset.order_by('order', 'created_at', 'id'))
    dirty = []
    for index, item in enumerate(siblings):
        if item.order != index:
            item.order = index
            dirty.append(item)
    if dirty:
        queryset.model.objects.bulk_update(dirty, ['order'])


from rest_framework.pagination import PageNumberPagination

class StandardPagination(PageNumberPagination):
    page_size = 20
    page_size_query_param = 'page_size'
    max_page_size = 1500


class ApiProjectViewSet(viewsets.ModelViewSet):
    queryset = ApiProject.objects.all()
    serializer_class = ApiProjectSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ['project_type', 'status', 'owner']
    search_fields = ['name', 'description']
    ordering_fields = ['created_at', 'name', 'start_date']
    ordering = ['-created_at']
    
    def get_queryset(self):
        user = self.request.user
        # 成员关系用 EXISTS 子查询判断，避免 Q(owner)|Q(members) 带来的
        # M2M JOIN + DISTINCT：分页 count 会物化整个 DISTINCT 结果集，
        # 数据量大时非常慢。ApiProject.objects 已由 ActiveProjectManager
        # 过滤软删除项目，无需重复加 is_deleted 条件。
        member_projects = ApiProject.members.through.objects.filter(
            apiproject_id=OuterRef('pk'), user=user
        )
        return ApiProject.objects.alias(
            is_project_member=Exists(member_projects)
        ).filter(
            models.Q(owner=user) | models.Q(is_project_member=True)
        ).select_related('owner').prefetch_related('members')

    def perform_create(self, serializer):
        """创建项目时记录日志"""
        instance = serializer.save()
        ensure_workspace_project_for_module(instance, 'api', self.request.user)
        sync_project_members_from_module(instance)
        log_operation(
            operation_type='create',
            resource_type='project',
            resource_id=instance.id,
            resource_name=instance.name,
            user=self.request.user
        )
    
    def perform_update(self, serializer):
        """更新项目时记录日志"""
        instance = serializer.save()
        sync_project_members_from_module(instance)
        sync_workspace_project_from_module(instance, 'api')
        log_operation(
            operation_type='edit',
            resource_type='project',
            resource_id=instance.id,
            resource_name=instance.name,
            user=self.request.user
        )
    
    def perform_destroy(self, instance):
        """删除项目时记录日志"""
        log_operation(
            operation_type='delete',
            resource_type='project',
            resource_id=instance.id,
            resource_name=instance.name,
            user=self.request.user
        )
        soft_delete_module_project(instance, self.request.user)
    
    @action(detail=False, methods=['post'], url_path='create-sample')
    def create_sample_project(self, request):
        """创建示例项目（宠物店）"""
        if ApiProject.objects.filter(name='宠物店API示例项目').exists():
            return Response({'message': '示例项目已存在'}, status=status.HTTP_400_BAD_REQUEST)
        
        # 创建示例项目
        project = ApiProject.objects.create(
            name='宠物店API示例项目',
            description='参考Apifox宠物店示例，包含用户管理、宠物管理、订单管理等接口',
            project_type='HTTP',
            status='IN_PROGRESS',
            owner=request.user,
            start_date=datetime.now().date()
        )
        
        # 创建示例数据
        self._create_sample_data(project, request.user)
        
        serializer = self.get_serializer(project)
        return Response(serializer.data, status=status.HTTP_201_CREATED)
    
    def _create_sample_data(self, project, user):
        """创建示例数据"""
        # 用户管理集合
        user_collection = ApiCollection.objects.create(
            project=project,
            name='用户管理',
            description='用户注册、登录、信息管理相关接口',
            order=1
        )
        
        # 用户注册接口
        ApiRequest.objects.create(
            collection=user_collection,
            name='用户注册',
            description='新用户注册接口',
            method='POST',
            url='{{base_url}}/api/users/register',
            headers={'Content-Type': 'application/json'},
            body={
                'type': 'json',
                'data': {
                    'username': 'testuser',
                    'email': 'test@example.com',
                    'password': 'password123'
                }
            },
            created_by=user,
            order=1
        )
        
        # 用户登录接口
        ApiRequest.objects.create(
            collection=user_collection,
            name='用户登录',
            description='用户登录获取token',
            method='POST',
            url='{{base_url}}/api/users/login',
            headers={'Content-Type': 'application/json'},
            body={
                'type': 'json',
                'data': {
                    'username': 'testuser',
                    'password': 'password123'
                }
            },
            created_by=user,
            order=2
        )
        
        # 宠物管理集合
        pet_collection = ApiCollection.objects.create(
            project=project,
            name='宠物管理',
            description='宠物信息增删改查接口',
            order=2
        )
        
        # 获取宠物列表
        ApiRequest.objects.create(
            collection=pet_collection,
            name='获取宠物列表',
            description='分页获取宠物列表',
            method='GET',
            url='{{base_url}}/api/pets',
            headers={'Authorization': 'Bearer {{token}}'},
            params={'page': '1', 'limit': '10'},
            created_by=user,
            order=1
        )
        
        # 创建宠物
        ApiRequest.objects.create(
            collection=pet_collection,
            name='创建宠物',
            description='添加新宠物信息',
            method='POST',
            url='{{base_url}}/api/pets',
            headers={
                'Content-Type': 'application/json',
                'Authorization': 'Bearer {{token}}'
            },
            body={
                'type': 'json',
                'data': {
                    'name': '小白',
                    'category': 'dog',
                    'age': 2,
                    'price': 1000
                }
            },
            created_by=user,
            order=2
        )


class ApiCollectionViewSet(viewsets.ModelViewSet):
    queryset = ApiCollection.objects.all()
    serializer_class = ApiCollectionSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = StandardPagination
    filter_backends = [DjangoFilterBackend]
    filterset_fields = ['project', 'parent']

    def get_serializer_class(self):
        if self.action == 'list' and self.request.query_params.get('tree') == '1':
            return ApiCollectionTreeSerializer
        return super().get_serializer_class()
    
    def get_queryset(self):
        user = self.request.user
        queryset = ApiCollection.objects.filter(
            project__in=ApiProject.objects.filter(
                models.Q(owner=user) | models.Q(members=user)
            )
        ).distinct()
        if self.action == 'list' and self.request.query_params.get('tree') == '1':
            queryset = queryset.only('id', 'name', 'project', 'parent', 'order')
        return queryset

    def perform_create(self, serializer):
        """创建集合时记录日志"""
        instance = serializer.save()
        log_operation(
            operation_type='create',
            resource_type='collection',
            resource_id=instance.id,
            resource_name=instance.name,
            user=self.request.user
        )

    def perform_update(self, serializer):
        """更新集合时记录日志"""
        instance = serializer.save()
        log_operation(
            operation_type='edit',
            resource_type='collection',
            resource_id=instance.id,
            resource_name=instance.name,
            user=self.request.user
        )

    def perform_destroy(self, instance):
        """删除集合时记录日志"""
        log_operation(
            operation_type='delete',
            resource_type='collection',
            resource_id=instance.id,
            resource_name=instance.name,
            user=self.request.user
        )
        instance.delete()

    @action(detail=True, methods=['post'], url_path='move')
    def move(self, request, pk=None):
        """把集合移动到新的父目录，并按提交顺序重排同级集合。"""
        collection = self.get_object()
        parent_id = request.data.get('parent')
        collection_ids, error = _parse_sibling_ids(request.data.get('collection_ids'))
        if error:
            return Response({'collection_ids': error}, status=status.HTTP_400_BAD_REQUEST)

        parent = None
        if parent_id is not None:
            try:
                parent = ApiCollection.objects.filter(
                    pk=parent_id, project=collection.project).first()
            except (TypeError, ValueError):
                parent = None
            if parent is None:
                return Response({'parent': '父级目录不存在或不属于当前项目'},
                                status=status.HTTP_400_BAD_REQUEST)
            if _collection_is_ancestor_of(collection, parent):
                return Response({'parent': '不能把集合移动到自身或其子目录下'},
                                status=status.HTTP_400_BAD_REQUEST)

        old_parent_id = collection.parent_id
        new_parent_id = parent.pk if parent else None
        with transaction.atomic():
            siblings = list(
                ApiCollection.objects.select_for_update()
                .filter(project=collection.project, parent=parent)
                .exclude(pk=collection.pk)
            )
            siblings_by_id = {item.pk: item for item in siblings}
            siblings_by_id[collection.pk] = collection
            if (len(collection_ids) != len(siblings_by_id)
                    or set(collection_ids) != set(siblings_by_id)):
                return Response(
                    {'collection_ids': '必须提交目标目录下完整且有效的集合列表'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            collection.parent = parent
            collection.save(update_fields=['parent', 'updated_at'])

            ordered = []
            for order, collection_id in enumerate(collection_ids):
                node = siblings_by_id[collection_id]
                node.order = order
                ordered.append(node)
            ApiCollection.objects.bulk_update(ordered, ['order'])

            if old_parent_id != new_parent_id:
                _renumber_siblings(
                    ApiCollection.objects.select_for_update()
                    .filter(project=collection.project, parent_id=old_parent_id)
                )

        log_operation(
            operation_type='edit',
            resource_type='collection',
            resource_id=collection.id,
            resource_name=collection.name,
            user=request.user,
            description=f"移动集合「{collection.name}」",
        )
        return Response(ApiCollectionTreeSerializer(collection).data)

    @action(detail=True, methods=['get'], url_path='export')
    def export_collection(self, request, pk=None):
        """将集合及其所有子集合导出为 Postman Collection。"""
        collection = self.get_object()

        def key_value_rows(value):
            """Export ordered entries and keep disabled rows visible to the user."""
            if isinstance(value, list):
                return [
                    {
                        'key': row.get('key', ''),
                        'value': row.get('value', ''),
                        'description': row.get('description', ''),
                        'disabled': row.get('enabled') is False,
                    }
                    for row in value
                    if isinstance(row, dict) and row.get('key')
                ]
            if isinstance(value, dict):
                return [
                    {'key': key, 'value': value_item, 'description': '', 'disabled': False}
                    for key, value_item in value.items()
                ]
            return []

        def postman_request(api_request):
            params = key_value_rows(api_request.params)
            headers = key_value_rows(api_request.headers)
            raw_url = (api_request.url or '').strip()
            parsed_url = urlsplit(raw_url)
            path = parsed_url.path or '/'
            host = []
            protocol = parsed_url.scheme or None
            port = None
            if parsed_url.netloc:
                hostname = parsed_url.hostname or parsed_url.netloc
                host = hostname.split('.')
                port = parsed_url.port
            else:
                # Postman URL 结构中将环境变量主机和接口路径分别保存。
                variable_host = re.match(r'^(\{\{[^{}]+\}\})(.*)$', path)
                if variable_host:
                    host = [variable_host.group(1)]
                    path = variable_host.group(2)

            path_segments = [segment for segment in path.strip('/').split('/') if segment]
            path_variable_names = re.findall(r'(?<!\{)\{([^{}]+)\}(?!\})', path)
            path_variable_names = [name.strip() for name in path_variable_names if name.strip()]
            path_variable_keys = {name.casefold() for name in path_variable_names}
            # Path variables live in their own field; fall back to params only for
            # rows that still carry a legacy path variable during the staged migration.
            path_param_rows = key_value_rows(api_request.path_params)
            if not path_param_rows:
                path_param_rows = [
                    row for row in params if row['key'].casefold() in path_variable_keys
                ]
            path_params = {row['key'].casefold(): row for row in path_param_rows}
            variable_rows = [
                {
                    'key': name,
                    'value': path_params.get(name.casefold(), {}).get('value', ''),
                    'description': path_params.get(name.casefold(), {}).get('description', ''),
                    'disabled': path_params.get(name.casefold(), {}).get('disabled', False),
                }
                for name in path_variable_names
            ]
            query_rows = [
                {'key': key, 'value': value, 'description': '', 'disabled': False}
                for key, value in parse_qsl(parsed_url.query, keep_blank_values=True)
            ]
            existing_query_keys = {row['key'] for row in query_rows}
            query_rows.extend(
                {
                    'key': row['key'],
                    'value': row['value'],
                    'description': row.get('description', ''),
                    'disabled': row.get('disabled', False),
                }
                for row in params
                if row.get('key')
                and row['key'].casefold() not in path_variable_keys
                and row['key'] not in existing_query_keys
            )
            postman_url = {
                'raw': raw_url,
                'host': host,
                'path': path_segments,
                'query': query_rows,
            }
            if variable_rows:
                postman_url['variable'] = variable_rows
            if protocol:
                postman_url['protocol'] = protocol
            if port:
                postman_url['port'] = str(port)

            request_data = {
                'method': api_request.method,
                'header': headers,
                'url': postman_url,
            }
            body = api_request.body or {}
            body_type = body.get('type') if isinstance(body, dict) else None
            body_data = body.get('data') if isinstance(body, dict) else None
            if body_type == 'json':
                request_data['body'] = {
                    'mode': 'raw',
                    'raw': json.dumps(body_data, ensure_ascii=False, indent=2),
                    'options': {'raw': {'language': 'json'}},
                }
            elif body_type == 'raw':
                request_data['body'] = {'mode': 'raw', 'raw': body_data or ''}
            elif body_type == 'form-data':
                request_data['body'] = {'mode': 'formdata', 'formdata': body_data or []}
            elif body_type == 'x-www-form-urlencoded':
                request_data['body'] = {'mode': 'urlencoded', 'urlencoded': body_data or []}

            # WebSocket 接口也保留在导出结果中，并在描述中记录 TestHub 接口类型。
            if api_request.request_type != 'HTTP':
                request_data['description'] = f'[TestHub request type: {api_request.request_type}]'
            return {'name': api_request.name, 'request': request_data}

        def collection_item(current):
            items = [postman_request(api_request) for api_request in current.requests.all()]
            items.extend(collection_item(child) for child in current.children.all())
            return {'name': current.name, 'description': current.description, 'item': items}

        payload = {
            'info': {
                'name': collection.name,
                'description': collection.description,
                'schema': 'https://schema.getpostman.com/json/collection/v2.1.0/collection.json',
            },
            'item': collection_item(collection)['item'],
        }
        # 文件名沿用所选根集合名称，同时去除会破坏响应头的字符。
        safe_collection_name = ''.join(
            char for char in collection.name if char not in {'"', '\r', '\n'}
        ).strip() or 'collection'
        filename = quote(f'{safe_collection_name}.postman_collection.json', safe='')
        response = HttpResponse(
            json.dumps(payload, ensure_ascii=False, indent=2),
            content_type='application/json; charset=utf-8',
        )
        # 同时提供普通和 RFC 5987 文件名，确保不同浏览器都保留所选根集合名称。
        response['Content-Disposition'] = (
            f'attachment; filename="{safe_collection_name}.postman_collection.json"; '
            f"filename*=UTF-8''{filename}"
        )
        return response

class ApiRequestViewSet(viewsets.ModelViewSet):
    queryset = ApiRequest.objects.all()
    serializer_class = ApiRequestSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = StandardPagination
    filter_backends = [DjangoFilterBackend, filters.SearchFilter]
    filterset_fields = ['collection', 'method', 'request_type']
    search_fields = ['name', 'url']

    def get_serializer_class(self):
        if self.action == 'list' and self.request.query_params.get('tree') == '1':
            return ApiRequestTreeSerializer
        return super().get_serializer_class()

    def http_method_not_allowed(self, request, *args, **kwargs):
        logger.warning('API请求接口收到不支持的HTTP方法 %s: %s', request.method, request.path)
        return super().http_method_not_allowed(request, *args, **kwargs)
    
    def get_queryset(self):
        user = self.request.user
        # 获取用户有权限的项目
        accessible_projects = ApiProject.objects.filter(
            models.Q(owner=user) | models.Q(members=user)
        )

        # 查询两种接口：
        # 1. 关联到集合的接口（集合所属项目是用户有权限的）
        # 2. 或者是用户创建的且没有关联集合的接口
        queryset = ApiRequest.objects.filter(
            models.Q(
                collection__project__in=accessible_projects
            ) | models.Q(
                collection__isnull=True,
                created_by=user
            )
        ).distinct()

        project_id = self.request.query_params.get('project')
        if project_id:
            # 如果指定了项目，则只查询该项目下的接口（包括未关联集合但创建者是当前用户的）
            queryset = queryset.filter(
                models.Q(collection__project_id=project_id) | models.Q(
                    collection__isnull=True,
                    created_by=user
                )
            ).distinct()

        if self.action == 'list' and self.request.query_params.get('tree') == '1':
            queryset = queryset.only(
                'id', 'name', 'request_type', 'method', 'url', 'collection', 'order'
            )
        return queryset

    def perform_create(self, serializer):
        """创建接口时记录日志"""
        instance = serializer.save()
        log_operation(
            operation_type='create',
            resource_type='request',
            resource_id=instance.id,
            resource_name=instance.name,
            user=self.request.user
        )

    def perform_update(self, serializer):
        """更新接口时记录日志"""
        instance = serializer.save()
        log_operation(
            operation_type='edit',
            resource_type='request',
            resource_id=instance.id,
            resource_name=instance.name,
            user=self.request.user
        )

    def perform_destroy(self, instance):
        """删除接口时记录日志"""
        log_operation(
            operation_type='delete',
            resource_type='request',
            resource_id=instance.id,
            resource_name=instance.name,
            user=self.request.user
        )
        instance.delete()

    @action(detail=True, methods=['post'], url_path='move')
    def move(self, request, pk=None):
        """把接口移动到目标集合，并按提交顺序重排同级接口。"""
        api_request = self.get_object()
        collection_id = request.data.get('collection')
        request_ids, error = _parse_sibling_ids(request.data.get('request_ids'))
        if error:
            return Response({'request_ids': error}, status=status.HTTP_400_BAD_REQUEST)

        collection = None
        if collection_id is not None:
            accessible_projects = ApiProject.objects.filter(
                models.Q(owner=request.user) | models.Q(members=request.user)
            )
            try:
                collection = ApiCollection.objects.filter(
                    pk=collection_id, project__in=accessible_projects).first()
            except (TypeError, ValueError):
                collection = None
            if collection is None:
                return Response({'collection': '目标目录不存在或无权访问'},
                                status=status.HTTP_400_BAD_REQUEST)

        old_collection_id = api_request.collection_id
        new_collection_id = collection.pk if collection else None
        with transaction.atomic():
            sibling_filter = {'collection': collection}
            if collection is None:
                # 根级接口只展示当前用户创建的，排序范围也必须保持一致。
                sibling_filter['created_by'] = request.user
            siblings = list(
                ApiRequest.objects.select_for_update()
                .filter(**sibling_filter)
                .exclude(pk=api_request.pk)
            )
            siblings_by_id = {item.pk: item for item in siblings}
            siblings_by_id[api_request.pk] = api_request
            if (len(request_ids) != len(siblings_by_id)
                    or set(request_ids) != set(siblings_by_id)):
                return Response(
                    {'request_ids': '必须提交目标目录下完整且有效的接口列表'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            api_request.collection = collection
            api_request.save(update_fields=['collection', 'updated_at'])

            ordered = []
            for order, request_id in enumerate(request_ids):
                node = siblings_by_id[request_id]
                node.order = order
                ordered.append(node)
            ApiRequest.objects.bulk_update(ordered, ['order'])

            if old_collection_id != new_collection_id:
                source_queryset = ApiRequest.objects.select_for_update().filter(
                    collection_id=old_collection_id)
                if old_collection_id is None:
                    source_queryset = source_queryset.filter(created_by=request.user)
                _renumber_siblings(source_queryset)

        log_operation(
            operation_type='edit',
            resource_type='request',
            resource_id=api_request.id,
            resource_name=api_request.name,
            user=request.user,
            description=f"移动接口「{api_request.name}」",
        )
        return Response(ApiRequestTreeSerializer(api_request).data)

    def _parse_import_file(self, request):
        """Read a bounded upload and convert it to normalized interface records."""
        uploaded = request.FILES.get('file')
        if not uploaded:
            raise ValueError('请选择要导入的文件')
        if uploaded.size > 10 * 1024 * 1024:
            raise ValueError('文件不能超过 10 MB')
        return parse_collection(uploaded.read(), uploaded.name)

    @action(detail=False, methods=['post'], url_path='import-preview')
    def import_preview(self, request):
        """Parse an OpenAPI or Postman file and return selectable grouped interfaces."""
        try:
            items = self._parse_import_file(request)
        except ValueError as exc:
            logger.warning('API接口导入预览解析失败: %s', exc)
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        groups = {}
        for index, item in enumerate(items):
            group_name = item.pop('group')
            item['id'] = str(index)
            groups.setdefault(group_name, []).append(item)

        return Response({
            'total': len(items),
            'groups': [{'name': name, 'items': group_items} for name, group_items in groups.items()],
        })

    @action(detail=False, methods=['post'], url_path='import-batch')
    def import_batch(self, request):
        """将选中的导入接口按源文件分组创建。"""
        try:
            items = self._parse_import_file(request)
        except ValueError as exc:
            logger.warning('API接口批量导入解析失败: %s', exc)
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        try:
            project_id = int(request.data.get('project'))
            selected_ids = {int(value) for value in request.data.getlist('selected_ids')}
        except (TypeError, ValueError):
            return Response({'error': '项目或接口选择无效'}, status=status.HTTP_400_BAD_REQUEST)
        project = ApiProject.objects.filter(
            models.Q(owner=request.user) | models.Q(members=request.user),
            id=project_id,
        ).distinct().first()
        if not project:
            return Response({'error': '无权访问目标项目'}, status=status.HTTP_403_FORBIDDEN)
        target_collection = None
        target_collection_id = request.data.get('collection')
        if target_collection_id:
            target_collection = ApiCollection.objects.filter(
                id=target_collection_id,
                project=project,
            ).first()
            if not target_collection:
                return Response({'error': '目标集合无效'}, status=status.HTTP_400_BAD_REQUEST)
        selected = [(index, item) for index, item in enumerate(items) if index in selected_ids]
        if not selected:
            return Response({'error': '请至少选择一个接口'}, status=status.HTTP_400_BAD_REQUEST)
        # Reject blocking issues before any collection is created so a partial
        # import cannot leave half of the source tree behind.
        blocked = [
            {'name': item.get('name', ''), 'errors': list(item.get('blocking_errors') or [])}
            for _, item in selected if item.get('blocking_errors')
        ]
        if blocked:
            return Response(
                {'error': '选中的接口存在阻断问题，请修正后再导入', 'blocked': blocked},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            with transaction.atomic():
                collection_by_name = {}
                created = 0
                for index, item in selected:
                    # 使用解析器保留的结构化路径，避免集合名称中的斜杠造成错误拆分。
                    group_path = item.get('group_path')
                    if isinstance(group_path, list):
                        group_parts = [str(part).strip() for part in group_path if str(part).strip()]
                    else:
                        group_parts = [part.strip() for part in item.get('group', '').split('/') if part.strip()]
                    if not group_parts:
                        group_parts = ['Imported APIs']
                    parent = target_collection
                    path_parts = []
                    collection = None
                    for part in group_parts:
                        path_parts.append(part)
                        # 元组按层级区分集合，根集合和子集合不会被合并。
                        path_key = tuple(path_parts)
                        collection = collection_by_name.get(path_key)
                        if collection is None:
                            collection = ApiCollection.objects.create(
                                project=project,
                                parent=parent,
                                name=part,
                                description='由接口定义文件导入',
                            )
                            collection_by_name[path_key] = collection
                        parent = collection
                    # Persist the complete canonical DTO, never a lossy projection.
                    dto = normalize_request({
                        field: item[field] for field in REQUEST_FIELDS if field in item
                    })
                    ApiRequest.objects.create(
                        collection=collection,
                        name=item['name'][:200], description=item.get('description', ''),
                        method=dto['method'], url=dto['url'], request_type=dto['request_type'],
                        headers=dto['headers'], params=dto['params'], path_params=dto['path_params'],
                        body=dto['body'], auth=dto['auth'],
                        pre_request_script=dto['scripts']['pre_request'],
                        post_request_script=dto['scripts']['post_request'],
                        assertions=dto['assertions'], extractors=dto['extractors'],
                        settings=dto['settings'], created_by=request.user,
                        order=index,
                    )
                    created += 1
        except serializers.ValidationError as exc:
            return Response({'error': '导入的接口配置不合法', 'detail': exc.detail},
                            status=status.HTTP_400_BAD_REQUEST)
        except Exception:
            logger.exception('批量导入 API 接口失败')
            return Response({'error': '接口导入失败'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        return Response({'imported': created, 'groups': len(collection_by_name)}, status=status.HTTP_201_CREATED)
    
    def _project_id(self, api_request):
        return api_request.collection.project_id if api_request.collection_id else None

    def _resolve_draft(self, request, api_request):
        """Merge submitted overrides into the canonical DTO without persisting them."""
        overrides = {field: request.data[field] for field in REQUEST_FIELDS if field in request.data}
        scripts = overrides.get('scripts')
        if 'pre_request_script' in request.data or 'post_request_script' in request.data:
            base = scripts if isinstance(scripts, dict) else {}
            overrides['scripts'] = {
                'pre_request': request.data.get(
                    'pre_request_script', base.get('pre_request', api_request.pre_request_script)),
                'post_request': request.data.get(
                    'post_request_script', base.get('post_request', api_request.post_request_script)),
            }
        return request_from_model(api_request, overrides)

    def _environment_snapshot(self, request, api_request):
        project_id = self._project_id(api_request)
        environment = EnvironmentResolver.resolve(
            request.data.get('environment_id'), user=request.user, project_id=project_id)
        return EnvironmentResolver.snapshot(environment, user=request.user, project_id=project_id)

    @action(detail=True, methods=['post'], url_path='preview-url')
    def preview_url(self, request, pk=None):
        """Return the final address for the submitted draft; the backend owns addressing."""
        api_request = self.get_object()
        snapshot = self._environment_snapshot(request, api_request)
        draft = self._resolve_draft(request, api_request)
        # build_transport resolves variables itself, so the prefix has to come
        # off the draft before that call, not inside it.
        base_url, path = resolve_request_base(
            draft.get('url'), default_base_url=snapshot['base_url'],
            base_urls=snapshot.get('base_urls'))
        transport = build_transport({**draft, 'url': path}, base_url=base_url,
                                    variables=snapshot['variables'])
        return Response({'url': transport['url'], 'environment_id': snapshot['id']})

    @action(detail=True, methods=['post'])
    def execute(self, request, pk=None):
        """Execute one request through the shared environment, DTO and transport contract."""
        api_request = self.get_object()
        # Preflight failures (missing environment, no permission, invalid address)
        # are raised as API exceptions so nothing is sent and no history is written.
        snapshot = self._environment_snapshot(request, api_request)
        dto, base_url = resolve_scoped_request(
            self._resolve_draft(request, api_request), base_url=snapshot['base_url'],
            base_urls=snapshot.get('base_urls'), variables=snapshot['variables'])
        transport = build_transport(dto, base_url=base_url)
        try:
            result = execute_request(dto, base_url=base_url)
            response = result['response']
            response_time = result['response_time']

            assertions = dto['assertions']
            for assertion in assertions:
                if assertion.get('type') == 'response_time':
                    assertion['actual_time'] = response_time
            assertions_results = execute_assertions(response, assertions)
            # Extraction results stay local to this execution; they never write back
            # to the environment.
            extraction_results, extracted_variables = extract_response_variables(
                response, dto['extractors'])

            history = RequestHistory.objects.create(
                request=api_request,
                environment_id=snapshot['id'],
                request_data=result['request'],
                response_data={
                    'headers': dict(response.headers),
                    'body': response.text,
                    'json': response.json() if response.headers.get(
                        'content-type', '').startswith('application/json') else None
                },
                status_code=response.status_code,
                response_time=response_time,
                assertions_results=assertions_results,
                executed_by=request.user
            )

            log_operation(
                operation_type='execute',
                resource_type='request',
                resource_id=api_request.id,
                resource_name=api_request.name,
                user=request.user
            )

            history_data = RequestHistorySerializer(history).data
            history_data['assertions_results'] = assertions_results
            history_data['extraction_results'] = extraction_results
            history_data['extracted_variables'] = extracted_variables
            return Response(history_data)

        except Exception as e:
            logger.warning('API请求执行失败 request_id=%s: %s', api_request.id, e)
            history = RequestHistory.objects.create(
                request=api_request,
                environment_id=snapshot['id'],
                request_data={
                    'url': transport['url'],
                    'method': transport['method'],
                    'headers': transport['headers'],
                    'params': transport['params'],
                    'body': response_body_preview(transport),
                },
                error_message=str(e),
                executed_by=request.user
            )
            return Response(RequestHistorySerializer(history).data, status=status.HTTP_400_BAD_REQUEST)


class EnvironmentViewSet(viewsets.ModelViewSet):
    queryset = Environment.objects.all()
    serializer_class = EnvironmentSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend]
    filterset_fields = ['scope', 'project', 'is_active']
    ordering = ['-created_at']
    
    def get_queryset(self):
        user = self.request.user
        return Environment.objects.filter(
            models.Q(scope='GLOBAL') | 
            models.Q(
                scope='LOCAL',
                project__in=ApiProject.objects.filter(
                    models.Q(owner=user) | models.Q(members=user)
                )
            )
        ).distinct().order_by('-created_at')
    
    @action(detail=True, methods=['post'])
    def activate(self, request, pk=None):
        """激活环境"""
        environment = self.get_object()
        
        # 如果是局部环境，取消同项目下其他环境的激活状态
        if environment.scope == 'LOCAL' and environment.project:
            Environment.objects.filter(
                project=environment.project,
                scope='LOCAL'
            ).update(is_active=False)
        # 如果是全局环境，取消其他全局环境的激活状态
        elif environment.scope == 'GLOBAL':
            Environment.objects.filter(scope='GLOBAL').update(is_active=False)
        
        environment.is_active = True
        environment.save()
        
        return Response({'message': '环境已激活'})

    def perform_create(self, serializer):
        """创建环境时记录日志"""
        instance = serializer.save()
        log_operation(
            operation_type='create',
            resource_type='environment',
            resource_id=instance.id,
            resource_name=instance.name,
            user=self.request.user
        )

    def perform_update(self, serializer):
        """更新环境时记录日志"""
        instance = serializer.save()
        log_operation(
            operation_type='edit',
            resource_type='environment',
            resource_id=instance.id,
            resource_name=instance.name,
            user=self.request.user
        )

    def perform_destroy(self, instance):
        """删除环境时记录日志"""
        log_operation(
            operation_type='delete',
            resource_type='environment',
            resource_id=instance.id,
            resource_name=instance.name,
            user=self.request.user
        )
        instance.delete()


class RequestHistoryViewSet(viewsets.ModelViewSet):
    queryset = RequestHistory.objects.all()
    serializer_class = RequestHistorySerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend, filters.OrderingFilter]
    filterset_fields = ['request__request_type', 'status_code', 'scheduled_task']
    ordering = ['-executed_at']
    pagination_class = StandardPagination
    
    def get_queryset(self):
        user = self.request.user
        return RequestHistory.objects.filter(
            request__collection__project__in=ApiProject.objects.filter(
                models.Q(owner=user) | models.Q(members=user)
            )
        ).select_related(
            'request', 'environment', 'executed_by',
            'request__created_by', 'environment__created_by', 'environment__project'
        ).distinct()

    @action(detail=False, methods=['post'], url_path='batch-delete')
    def batch_delete(self, request):
        """批量删除请求历史"""
        ids = request.data.get('ids', [])
        if not ids:
            return Response({'error': '未提供要删除的记录ID'}, status=status.HTTP_400_BAD_REQUEST)
        
        # 确保只能删除有权限的记录
        # 先获取有权限的ID列表，避免在distinct()后调用delete()
        queryset = self.get_queryset()
        valid_ids = list(queryset.filter(id__in=ids).values_list('id', flat=True))
        
        # 使用有权限的ID列表进行删除
        deleted_count, _ = RequestHistory.objects.filter(id__in=valid_ids).delete()
        
        return Response({'message': f'成功删除 {deleted_count} 条记录'})


class ScenarioCaseFolderViewSet(viewsets.ModelViewSet):
    serializer_class = ScenarioCaseFolderSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = StandardPagination
    http_method_names = ['get', 'post', 'put', 'patch', 'delete', 'head', 'options']

    def get_queryset(self):
        user = self.request.user
        queryset = ScenarioCaseFolder.objects.filter(
            project__in=ApiProject.objects.filter(models.Q(owner=user) | models.Q(members=user))
        ).distinct()
        project_id = self.request.query_params.get('project')
        return queryset.filter(project_id=project_id) if project_id else queryset

    def perform_create(self, serializer):
        project = serializer.validated_data['project']
        if not ApiProject.objects.filter(
            pk=project.pk,
        ).filter(models.Q(owner=self.request.user) | models.Q(members=self.request.user)).exists():
            raise Http404
        serializer.save()

    def perform_update(self, serializer):
        folder = self.get_object()
        if serializer.validated_data.get('project', folder.project) != folder.project:
            raise serializers.ValidationError({'project': '文件夹不能移动到其他项目'})
        serializer.save()

    @transaction.atomic
    def perform_destroy(self, instance):
        # 删除目录树前先解除用例关联，场景用例本身保留并显示在未分组列表中。
        folder_ids = [instance.pk]
        pending_ids = [instance.pk]
        while pending_ids:
            pending_ids = list(ScenarioCaseFolder.objects.filter(
                project_id=instance.project_id,
                parent_id__in=pending_ids,
            ).values_list('pk', flat=True))
            folder_ids.extend(pending_ids)

        ScenarioCase.objects.filter(folder_id__in=folder_ids).update(
            folder=None,
            updated_at=timezone.now(),
        )
        instance.delete()


class ScenarioCaseViewSet(viewsets.ModelViewSet):
    queryset = ScenarioCase.objects.all()
    serializer_class = ScenarioCaseSerializer
    permission_classes = [IsAuthenticated]
    # 默认分页不识别 page_size，前端传 page_size 时只能按 20 条逐页翻。
    pagination_class = StandardPagination
    filter_backends = [DjangoFilterBackend]
    filterset_fields = ['project']

    def get_serializer_class(self):
        # 仅详情展开关联功能用例，避免树、列表和套件批量查询额外加载详情。
        if self.action == 'retrieve':
            return ScenarioCaseDetailSerializer
        return ScenarioCaseSerializer

    def get_queryset(self):
        user = self.request.user
        queryset = ScenarioCase.objects.filter(
            project__in=ApiProject.objects.filter(
                models.Q(owner=user) | models.Q(members=user)
            )
        ).distinct()
        if self.action in ('list', 'retrieve'):
            # 列表和详情都会序列化创建人，联表取出避免逐行查询用户。
            queryset = queryset.select_related('created_by')
        if self.action == 'retrieve':
            queryset = queryset.select_related('project')
        if self.action == 'list':
            # 列表不返回变量和执行配置，不读取这两个 JSON 列。
            queryset = queryset.defer('variables', 'execution_config')
        return queryset

    @action(detail=False, methods=['get'], url_path='tree')
    def tree(self, request):
        """一次返回场景树所需的轻量文件夹和场景数据。"""
        scenario_queryset = self.filter_queryset(self.get_queryset())
        # 以可访问项目为边界加载文件夹，确保没有场景用例时仍能显示空文件夹。
        project_queryset = ApiProject.objects.filter(
            models.Q(owner=request.user) | models.Q(members=request.user)
        ).distinct()
        project_id = request.query_params.get('project')
        if project_id:
            project_queryset = project_queryset.filter(pk=project_id)
        folder_queryset = ScenarioCaseFolder.objects.filter(
            project_id__in=project_queryset.values('id')
        ).only('id', 'project', 'parent', 'name')
        scenario_queryset = scenario_queryset.only(
            'id', 'name', 'folder', 'project', 'environment'
        )
        return Response({
            'folders': ScenarioCaseFolderTreeSerializer(folder_queryset, many=True).data,
            'scenario_cases': ScenarioCaseTreeSerializer(scenario_queryset, many=True).data,
        })

    @action(detail=True, methods=['post'])
    def execute(self, request, pk=None):
        """执行场景用例。

        变量替换、请求发送、断言执行与历史落库统一复用
        ``utils.execute_scenario_case``，与定时任务、MCP 执行同一条实现。
        """
        scenario_case = self.get_object()
        # An explicitly submitted environment wins; otherwise the scenario default
        # configured on the page is used. The executor never guesses an "active"
        # environment on its own.
        environment_id = request.data.get('environment_id')
        if environment_id:
            environment = EnvironmentResolver.resolve(
                environment_id, user=request.user, project_id=scenario_case.project_id)
        else:
            environment = scenario_case.environment
            # A step-tree scenario cannot be executed without a base URL, so the
            # failure is reported before an execution record is created.
            if environment is None and scenario_case.steps.exists():
                return Response({'errors': {'environment_id': ['场景执行必须明确选择环境']}},
                                status=status.HTTP_400_BAD_REQUEST)

        if _wants_async(request.data) and scenario_case.steps.exists():
            return self._submit_async(scenario_case, environment, request.user)

        result = execute_scenario_case(scenario_case, environment, request.user)

        # 执行体内部已把异常落成 FAILED；没有执行记录说明记录都没建起来。
        if not result.get('execution_id'):
            return Response({'error': result.get('error') or '执行失败'},
                            status=status.HTTP_400_BAD_REQUEST)

        log_operation(
            operation_type='execute',
            resource_type='scenario_case',
            resource_id=scenario_case.id,
            resource_name=scenario_case.name,
            user=request.user
        )
        execution = TestExecution.objects.get(id=result['execution_id'])
        return Response(TestExecutionSerializer(execution).data)

    def _submit_async(self, scenario_case, environment, user):
        """Queue a tree execution and return ``202`` with the record id."""
        from .tasks import run_scenario_execution

        execution = TestExecution.objects.create(
            scenario_case=scenario_case, status='PENDING', executed_by=user,
            environment_snapshot={'id': environment.pk if environment else None,
                                  'base_url': environment.base_url if environment else ''},
        )
        environment_id = environment.pk if environment else None
        transaction.on_commit(
            lambda: enqueue_task(run_scenario_execution, execution.id, environment_id))
        log_operation(
            operation_type='execute',
            resource_type='scenario_case',
            resource_id=scenario_case.id,
            resource_name=scenario_case.name,
            user=user,
        )
        return Response({'execution_id': execution.id, 'status': execution.status},
                        status=status.HTTP_202_ACCEPTED)

    def perform_create(self, serializer):
        """创建场景用例时记录日志"""
        instance = serializer.save()
        log_operation(
            operation_type='create',
            resource_type='scenario_case',
            resource_id=instance.id,
            resource_name=instance.name,
            user=self.request.user
        )

    def perform_update(self, serializer):
        """更新场景用例时记录日志"""
        instance = serializer.save()
        log_operation(
            operation_type='edit',
            resource_type='scenario_case',
            resource_id=instance.id,
            resource_name=instance.name,
            user=self.request.user
        )

    def perform_destroy(self, instance):
        """删除场景用例时记录日志"""
        log_operation(
            operation_type='delete',
            resource_type='scenario_case',
            resource_id=instance.id,
            resource_name=instance.name,
            user=self.request.user
        )
        delete_scenario_with_references(instance, user=self.request.user)

    def _definition_payload(self, scenario_case):
        return {
            'steps': load_definition(scenario_case),
            'variables': scenario_case.variables or {},
            'execution_config': scenario_case.execution_config or {},
            'environment': scenario_case.environment_id,
        }

    @action(detail=True, methods=['get', 'put'], url_path='definition')
    def definition(self, request, pk=None):
        """Read or atomically replace the whole step tree."""
        scenario_case = self.get_object()
        if request.method == 'GET':
            return Response(self._definition_payload(scenario_case))
        steps = request.data.get('steps')
        if not isinstance(steps, list):
            return Response({'errors': {'steps': ['steps 必须是节点列表']}},
                            status=status.HTTP_400_BAD_REQUEST)
        save_definition(
            scenario_case, steps, user=request.user,
            variables=request.data.get('variables'),
            execution_config=request.data.get('execution_config'),
        )
        scenario_case.refresh_from_db()
        log_operation(
            operation_type='edit',
            resource_type='scenario_case',
            resource_id=scenario_case.id,
            resource_name=scenario_case.name,
            user=request.user,
        )
        return Response(self._definition_payload(scenario_case))

    @action(detail=True, methods=['post'], url_path='duplicate')
    def duplicate(self, request, pk=None):
        """完整复制场景用例：基本信息、步骤树、变量与执行配置。"""
        scenario_case = self.get_object()
        name = request.data.get('name')
        if name is not None and (not isinstance(name, str) or not name.strip()):
            return Response({'errors': {'name': ['场景用例名称不能为空']}},
                            status=status.HTTP_400_BAD_REQUEST)
        duplicate_name = (name or f'{scenario_case.name} - 副本').strip()[:200]

        with transaction.atomic():
            clone = ScenarioCase.objects.create(
                project=scenario_case.project,
                name=duplicate_name,
                description=scenario_case.description,
                folder=scenario_case.folder,
                environment=scenario_case.environment,
                variables=deepcopy(scenario_case.variables or {}),
                execution_config=deepcopy(scenario_case.execution_config or {}),
                created_by=request.user,
            )
            # clone_definition 会重新生成步骤 id 并重写父子引用，可直接写入新场景。
            save_definition(
                clone, clone_definition(load_definition(scenario_case)), user=request.user)

        log_operation(
            operation_type='create',
            resource_type='scenario_case',
            resource_id=clone.id,
            resource_name=clone.name,
            user=request.user,
            description=f"复制场景用例「{scenario_case.name}」",
        )
        return Response(ScenarioCaseSerializer(clone).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['put'], url_path=r'steps/(?P<step_id>[^/.]+)')
    def save_step(self, request, pk=None, step_id=None):
        """只保存指定步骤，不改动场景其他步骤和场景级配置。"""
        scenario_case = self.get_object()

        updates = {}
        if 'name' in request.data:
            name = request.data.get('name')
            if not isinstance(name, str) or not name.strip():
                return Response({'errors': {'name': ['步骤名称不能为空']}},
                                status=status.HTTP_400_BAD_REQUEST)
            updates['name'] = name.strip()
        if 'enabled' in request.data:
            enabled = request.data.get('enabled')
            if not isinstance(enabled, bool):
                return Response({'errors': {'enabled': ['enabled 必须是布尔值']}},
                                status=status.HTTP_400_BAD_REQUEST)
            updates['enabled'] = enabled
        if 'config' in request.data:
            config = request.data.get('config')
            if not isinstance(config, dict):
                return Response({'errors': {'config': ['config 必须是对象']}},
                                status=status.HTTP_400_BAD_REQUEST)
            updates['config'] = config

        with transaction.atomic():
            scenario_case = ScenarioCase.objects.select_for_update().get(pk=scenario_case.pk)
            definition = load_definition(scenario_case)
            if not any(str(node['id']) == str(step_id) for node in definition):
                return Response({'detail': '步骤不存在'}, status=status.HTTP_404_NOT_FOUND)

            # 用服务端现有定义做校验，避免客户端只提交单个步骤时丢失树上下文。
            merged = []
            for node in definition:
                node = dict(node)
                if str(node['id']) == str(step_id):
                    node.update(updates)
                merged.append(node)
            nodes = validate_only(scenario_case, merged, user=request.user)
            saved = next(node for node in nodes if str(node['id']) == str(step_id))

            step = ScenarioStep.objects.get(pk=step_id)
            step.name = saved['name']
            step.enabled = saved['enabled']
            step.config = saved['config']
            step.save(update_fields=['name', 'enabled', 'config', 'updated_at'])

        log_operation(
            operation_type='edit',
            resource_type='scenario_case',
            resource_id=scenario_case.id,
            resource_name=scenario_case.name,
            user=request.user,
            description=f"保存步骤「{saved['name']}」",
        )
        return Response(saved)

    @action(detail=True, methods=['post'], url_path='validate')
    def validate_definition_view(self, request, pk=None):
        """Validate a submitted definition without persisting it."""
        scenario_case = self.get_object()
        steps = request.data.get('steps')
        if not isinstance(steps, list):
            return Response({'errors': {'steps': ['steps 必须是节点列表']}},
                            status=status.HTTP_400_BAD_REQUEST)
        validate_only(scenario_case, steps, user=request.user)
        return Response({'valid': True})

    @action(detail=True, methods=['post'], url_path='import-request')
    def import_request_step(self, request, pk=None):
        """Append an HTTP step copied from a saved single-interface case."""
        scenario_case = self.get_object()
        steps = import_api_request(
            scenario_case, request.data.get('request_id'), user=request.user,
            parent_id=request.data.get('parent_id'),
        )
        return Response({'steps': steps}, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'], url_path='import-scenario')
    def import_scenario(self, request, pk=None):
        """Deep-copy steps from another scenario into this one."""
        scenario_case = self.get_object()
        steps = import_scenario_steps(
            scenario_case, request.data.get('scenario_id'), user=request.user,
            parent_id=request.data.get('parent_id'),
        )
        return Response({'steps': steps}, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=['get'], url_path='step-capabilities')
    def step_capabilities_view(self, request):
        """Type capabilities for the editor; unknown types stay unrenderable."""
        return Response({'types': step_capabilities()})

    @action(detail=True, methods=['post'], url_path='debug-step')
    def debug_step(self, request, pk=None):
        """Execute one step request draft for debugging without saving it.

        Debug runs against the selected environment and the scenario's initial
        variables only. Outputs from earlier steps are intentionally unavailable,
        so a reference such as ``{{ steps.x... }}`` fails before sending.
        """
        scenario_case = self.get_object()
        if request.data.get('type') == 'database':
            return self._debug_database_step(request, scenario_case)
        payload = request.data.get('request')
        if not isinstance(payload, dict):
            return Response({'errors': {'request': ['请求配置必须是对象']}},
                            status=status.HTTP_400_BAD_REQUEST)
        try:
            environment = EnvironmentResolver.resolve(
                request.data.get('environment_id') or scenario_case.environment_id,
                user=request.user, project_id=scenario_case.project_id)
            snapshot = EnvironmentResolver.snapshot(
                environment, user=request.user, project_id=scenario_case.project_id)
            # Same scope as a real run minus earlier step outputs, so assertions
            # and extractors see resolved values too.
            dto, base_url = resolve_scoped_request(
                normalize_request(payload), base_url=snapshot['base_url'],
                base_urls=snapshot.get('base_urls'), variables=VariableScope(
                    environment=snapshot.get('variables') or {},
                    variables=scenario_case.variables or {}))
            result = execute_request(dto, base_url=base_url)
            response = result['response']
            for assertion in dto['assertions']:
                if assertion.get('type') == 'response_time':
                    assertion['actual_time'] = result['response_time']
            assertion_results = execute_assertions(response, dto['assertions'])
            extraction_results, extracted_variables = extract_response_variables(
                response, dto['extractors'])
            content_type = (response.headers.get('content-type') or '').lower()
            return Response({
                'status_code': response.status_code,
                'response_time': result['response_time'],
                'request_data': result['request'],
                'response_data': {
                    'headers': dict(response.headers),
                    'body': response.text,
                    'json': response.json() if 'json' in content_type else None,
                },
                'assertions_results': assertion_results,
                'extraction_results': extraction_results,
                'extracted_variables': extracted_variables,
            })
        except ValidationError as exc:
            return Response(exc.detail, status=status.HTTP_400_BAD_REQUEST)
        except Exception as exc:  # noqa: BLE001 - debug failure must not 500
            logger.warning('场景步骤调试失败 scenario_id=%s: %s', scenario_case.id, exc)
            return Response({'errors': {'request': [str(exc)]}},
                            status=status.HTTP_400_BAD_REQUEST)

    def _debug_database_step(self, request, scenario_case):
        """Run one SQL draft; earlier step outputs are unavailable, as for HTTP."""
        config = request.data.get('config')
        if not isinstance(config, dict):
            return Response({'errors': {'sql': ['步骤配置必须是对象']}},
                            status=status.HTTP_400_BAD_REQUEST)
        source_id = request.data.get('source_id')
        connection = None
        if source_id:
            connection = resolve_source(
                scenario_case, 'database_connection', source_id, user=request.user)
            if connection is None:
                return Response({'errors': {'source_id': ['数据库连接不存在或无权限']}},
                                status=status.HTTP_400_BAD_REQUEST)
            # Global connections can run in saved scenarios, while draft SQL
            # debugging is restricted to superusers.
            if connection.scope == 'GLOBAL' and not request.user.is_superuser:
                raise PermissionDenied('只有超级管理员可以调试全局数据库连接步骤')
        environment = None
        if request.data.get('environment_id'):
            environment = EnvironmentResolver.resolve(
                request.data['environment_id'], user=request.user,
                project_id=scenario_case.project_id, require_base_url=False)
        # Same scope as HTTP debugging: the environment plus the scenario's
        # initial variables, never earlier step output.
        scope = VariableScope(
            environment=environment_variables(environment),
            variables=scenario_case.variables or {})
        try:
            if connection is None:
                raise DatabaseStepError('未选择数据库连接')
            outcome = run_database_step(
                connection, config, scope, timeout=DEBUG_TIMEOUT)
        except ValidationError as exc:
            return Response(exc.detail, status=status.HTTP_400_BAD_REQUEST)
        except DatabaseStepError as exc:
            return Response({'errors': {'sql': [str(exc)]}},
                            status=status.HTTP_400_BAD_REQUEST)
        extraction_results = outcome['extraction_results']
        return Response({
            **result_payload(outcome['result']),
            'connection': {
                'id': str(connection.pk), 'name': connection.name,
                **outcome['params'].summary(),
            },
            'sql': outcome['sql'],
            'extraction_results': shrink(extraction_results),
            'extracted_variables': shrink(outcome['extracted'])
            if all(item['success'] for item in extraction_results) else {},
        })

class TestSuiteViewSet(viewsets.ModelViewSet):
    """测试套件：固定场景用例集合。"""
    serializer_class = TestSuiteSerializer
    permission_classes = [IsAuthenticated]
    # 默认分页不识别 page_size，前端取全量时只能按 20 条逐页翻。
    pagination_class = StandardPagination
    filter_backends = [DjangoFilterBackend]
    filterset_fields = ['project']

    def get_queryset(self):
        user = self.request.user
        queryset = TestSuite.objects.filter(
            project__in=ApiProject.objects.filter(
                models.Q(owner=user) | models.Q(members=user)
            )
        ).distinct()
        if self.action in ('list', 'retrieve'):
            # 套件会嵌套序列化环境、创建人和全部场景用例（含各自的创建人），
            # 这里一次取出，避免查询数随套件数和用例数增长。
            queryset = queryset.select_related('created_by', 'environment').prefetch_related(
                models.Prefetch(
                    'scenario_cases',
                    queryset=ScenarioCase.objects.select_related('created_by').defer(
                        'variables', 'execution_config'),
                )
            )
        return queryset

    @action(detail=True, methods=['post'])
    def execute(self, request, pk=None):
        """依次执行测试套件中的场景用例。

        循环、汇总与成功判定统一复用 ``utils.execute_test_suite``
        （与定时任务、MCP 异步执行同一实现），本视图只负责返回结果。
        """
        test_suite = self.get_object()
        if not test_suite.environment_id:
            return Response(
                {'detail': '测试套件必须先配置执行环境'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        result = execute_test_suite(test_suite, test_suite.environment, request.user)
        return Response({
            'success': result['success'],
            'test_suite': result['test_suite'],
            'suite_execution_id': result['suite_execution_id'],
            'results': result['results'],
        })


class TestExecutionViewSet(mixins.DestroyModelMixin, viewsets.ReadOnlyModelViewSet):
    queryset = TestExecution.objects.all()
    serializer_class = TestExecutionSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend, filters.OrderingFilter]
    filterset_fields = ['status', 'scenario_case', 'scheduled_task']
    ordering = ['-created_at']
    pagination_class = StandardPagination
    
    def get_queryset(self):
        user = self.request.user
        queryset = TestExecution.objects.filter(
            scenario_case__project__in=ApiProject.objects.filter(
                models.Q(owner=user) | models.Q(members=user)
            )
        ).distinct()
        scenario_case_id = self.request.query_params.get('scenario_case')
        if scenario_case_id:
            queryset = queryset.filter(scenario_case_id=scenario_case_id)
        scheduled_task_id = self.request.query_params.get('scheduled_task')
        if scheduled_task_id:
            queryset = queryset.filter(scheduled_task_id=scheduled_task_id)
        return queryset

    def perform_destroy(self, instance):
        """只允许删除已结束的执行记录，避免影响正在运行的任务。"""
        if instance.status in ('PENDING', 'RUNNING'):
            raise ValidationError({'error': '执行中的记录不能删除'})
        instance.delete()

    @action(detail=False, methods=['post'], url_path='batch-delete')
    def batch_delete(self, request):
        """批量删除当前用户有权限访问且已结束的执行记录。"""
        ids = request.data.get('ids', [])
        if not isinstance(ids, list) or not ids:
            return Response({'error': '未提供要删除的记录ID'}, status=status.HTTP_400_BAD_REQUEST)

        # 与单条删除保持一致，批量操作不能删除待执行或执行中的记录。
        queryset = self.get_queryset().filter(id__in=ids)
        if queryset.filter(status__in=('PENDING', 'RUNNING')).exists():
            return Response({'error': '执行中的记录不能删除'}, status=status.HTTP_400_BAD_REQUEST)

        # 权限查询使用 distinct()，先取出合法 ID，再对基础查询集执行删除。
        valid_ids = list(queryset.values_list('id', flat=True))
        deleted_count = len(valid_ids)
        TestExecution.objects.filter(id__in=valid_ids).delete()
        return Response({'message': f'成功删除 {deleted_count} 条记录', 'deleted_count': deleted_count})

    @action(detail=True, methods=['get'], url_path='steps')
    def steps(self, request, pk=None):
        """Incrementally read step results; ``after_sequence`` is the cursor."""
        execution = self.get_object()
        queryset = execution.step_executions.order_by('sequence')
        after = request.query_params.get('after_sequence')
        if after not in (None, ''):
            try:
                queryset = queryset.filter(sequence__gt=int(after))
            except (TypeError, ValueError):
                return Response({'errors': {'after_sequence': ['必须是整数']}},
                                status=status.HTTP_400_BAD_REQUEST)
        return Response({
            'execution_id': execution.id,
            'status': execution.status,
            'conclusion': execution.conclusion,
            'passed': execution.passed_requests,
            'failed': execution.failed_requests,
            'skipped': execution.skipped_steps,
            'total': execution.total_requests,
            'cancel_requested': execution.cancel_requested,
            'steps': StepExecutionSerializer(queryset, many=True).data,
        })

    @action(detail=True, methods=['post'])
    def cancel(self, request, pk=None):
        """Request cancellation; a queued run is cancelled immediately."""
        execution = self.get_object()
        if execution.status in ('COMPLETED', 'FAILED', 'CANCELLED'):
            return Response({'error': '执行已结束，无法取消'},
                            status=status.HTTP_400_BAD_REQUEST)
        execution.cancel_requested = True
        fields = ['cancel_requested']
        if execution.status == 'PENDING':
            execution.status = 'CANCELLED'
            execution.conclusion = 'CANCELLED'
            execution.end_time = timezone.now()
            fields += ['status', 'conclusion', 'end_time']
        execution.save(update_fields=fields)
        return Response({'execution_id': execution.id, 'status': execution.status,
                         'cancel_requested': True})
    
    @action(detail=True, methods=['post'], url_path='generate-allure-report')
    def generate_allure_report(self, request, pk=None):
        """生成Allure报告数据"""
        execution = self.get_object()
        
        try:
            # 创建报告目录
            results_dir = os.path.join(settings.MEDIA_ROOT, 'api-testing', 'allure-results', f'execution_{execution.id}')
            os.makedirs(results_dir, exist_ok=True)
            
            # 生成测试结果文件
            self._generate_test_result_files(execution, results_dir)
            
            # 生成Allure报告
            report_output_dir = os.path.join(settings.MEDIA_ROOT, 'api-testing', 'allure-reports', f'execution_{execution.id}')
            os.makedirs(report_output_dir, exist_ok=True)
            
            # 使用Allure命令行工具生成完整报告
            import subprocess
            import shutil
            import time
            from pathlib import Path
            
            # 检查 Java 环境
            java_available = self._check_java_environment()
            if not java_available:
                logger.warning("Java 环境未配置，将使用简单报告")
            
            # Allure命令行工具路径 - 使用相对路径
            base_dir = Path(__file__).resolve().parent.parent.parent
            
            # 根据操作系统确定可执行文件名
            if os.name == 'nt':
                allure_executable = 'allure.bat'
            else:
                allure_executable = 'allure'
                
            allure_cmd = base_dir / 'allure' / 'bin' / allure_executable

            if not allure_cmd.exists():
                logger.warning(f"Allure command not found at: {allure_cmd}, trying system paths")
                # 尝试其他可能的路径
                possible_paths = [
                    Path('/usr/local/bin/allure'),  # 系统安装的allure
                    Path('/usr/bin/allure'),  # 系统安装的allure
                ]
                allure_cmd = None
                for path in possible_paths:
                    if path.exists():
                        allure_cmd = path
                        break
            
            # 确保所有目录存在
            os.makedirs(results_dir, exist_ok=True)
            
            if allure_cmd and java_available:
                try:
                    for _ in range(3):  # 重试机制
                        try:
                            # 如果目录已存在，先清理（处理权限问题）
                            if os.path.exists(report_output_dir):
                                try:
                                    shutil.rmtree(report_output_dir)
                                except PermissionError as pe:
                                    logger.warning(f"无法删除目录（权限不足）：{report_output_dir}，尝试清理内容")
                                    # 尝试只删除内容，保留目录
                                    for item in os.listdir(report_output_dir):
                                        item_path = os.path.join(report_output_dir, item)
                                        try:
                                            if os.path.isdir(item_path):
                                                shutil.rmtree(item_path)
                                            else:
                                                os.remove(item_path)
                                        except Exception:
                                            pass  # 跳过无法删除的文件
                            
                            # 构建命令行参数（路径统一使用字符串格式）
                            if os.name == 'nt':
                                # Windows 下通过 cmd /c 执行批处理文件
                                cmd_list = [
                                    'cmd', '/c',
                                    str(allure_cmd),
                                    'generate',
                                    str(Path(results_dir)),
                                    '--clean',
                                    '--output', str(Path(report_output_dir))
                                ]
                            else:
                                # Linux/Mac 直接执行
                                cmd_list = [
                                    str(allure_cmd),
                                    'generate',
                                    str(Path(results_dir)),
                                    '--clean',
                                    '--output', str(Path(report_output_dir))
                                ]
                            
                            # 生成Allure报告
                            result = subprocess.run(
                                cmd_list,
                                check=True,
                                capture_output=True,
                                text=True,
                                timeout=30
                            )
                            logger.info(f"Allure 报告生成成功: {result.stdout}")
                            break
                        except subprocess.TimeoutExpired:
                            if _ == 2:  # 最后一次尝试
                                raise
                            logger.warning(f"Allure 命令超时，第 {_ + 1} 次重试...")
                            time.sleep(1)
                            continue
                except (subprocess.CalledProcessError, FileNotFoundError, subprocess.TimeoutExpired) as e:
                    # 如果Allure命令失败，记录详细错误信息
                    error_detail = str(e)
                    if hasattr(e, 'stderr') and e.stderr:
                        error_detail = f"{error_detail}\nStderr: {e.stderr}"
                    logger.error(f"Allure 命令执行失败: {error_detail}")
                    
                    # 不再使用回退方案，直接返回错误
                    return Response({
                        'error': 'Allure 报告生成失败',
                        'detail': error_detail,
                        'suggestion': (
                            '请检查以下项目：\n'
                            '1. Java 是否已安装并配置（JAVA_HOME 或 java 命令可用）\n'
                            '2. Allure 工具是否完整（项目根目录 allure/bin/ 目录）\n'
                            '3. 目录权限是否正确\n'
                            '4. 查看后端日志获取详细错误信息'
                        )
                    }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
            else:
                # 如果没有 Allure 工具或 Java 环境，生成简单的 HTML 报告
                logger.warning("Allure 工具或 Java 环境不可用，生成简单报告")
                os.makedirs(report_output_dir, exist_ok=True)
                fallback_html = f"""
<!DOCTYPE html>
<html>
<head>
    <title>测试报告 - {execution.scenario_case.name}</title>
</head>
<body>
    <h1>测试报告</h1>
    <p>场景用例: {execution.scenario_case.name}</p>
    <p>状态: {execution.get_status_display()}</p>
    <p>总请求数: {execution.total_requests}</p>
    <p>通过: {execution.passed_requests}</p>
    <p>失败: {execution.failed_requests}</p>
</body>
</html>
"""
                with open(os.path.join(report_output_dir, 'index.html'), 'w', encoding='utf-8') as f:
                    f.write(fallback_html)
            
            # 创建自定义的summary.html页面作为报告概览
            status_class = "status-passed" if execution.status == "COMPLETED" else "status-failed"
            index_content = f"""
<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <title>测试报告概览 - {execution.scenario_case.name}</title>
    <style>
        body {{
            font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif;
            margin: 0;
            padding: 0;
            background-color: #f5f7fa;
            color: #333;
        }}
        .header {{
            background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
            color: white;
            padding: 0;
            box-shadow: 0 2px 10px rgba(0,0,0,0.1);
        }}
        .header-content {{
            display: flex;
            justify-content: space-between;
            align-items: flex-start;
            padding: 2rem;
            max-width: 1200px;
            margin: 0 auto;
            position: relative;
        }}
        .header-info {{
            flex: 1;
            text-align: center;
        }}
        .header-actions {{
            position: absolute;
            right: 2rem;
            bottom: 2rem;
        }}
        .allure-report-btn {{
            display: inline-block;
            padding: 0.8rem 1.5rem;
            background: rgba(255, 255, 255, 0.2);
            color: white;
            border: 2px solid rgba(255, 255, 255, 0.3);
            border-radius: 6px;
            text-decoration: none;
            font-weight: bold;
            transition: all 0.3s ease;
        }}
        .allure-report-btn:hover {{
            background: rgba(255, 255, 255, 0.3);
            border-color: rgba(255, 255, 255, 0.5);
            transform: translateY(-2px);
            text-decoration: none;
        }}
        .status-row {{
            display: flex;
            align-items: center;
            gap: 1rem;
            margin-bottom: 1rem;
        }}
        .execution-time {{
            color: #666;
            font-size: 0.9rem;
        }}
        .container {{
            max-width: 1200px;
            margin: 0 auto;
            padding: 2rem;
        }}
        .summary-card {{
            background: white;
            border-radius: 10px;
            padding: 2rem;
            margin-bottom: 2rem;
            box-shadow: 0 2px 10px rgba(0,0,0,0.1);
        }}
        .summary-grid {{
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
            gap: 1rem;
            margin-top: 1rem;
        }}
        .summary-item {{
            text-align: center;
            padding: 1rem;
            border-radius: 8px;
        }}
        .summary-item.total {{
            background: #e3f2fd;
        }}
        .summary-item.passed {{
            background: #e8f5e9;
        }}
        .summary-item.failed {{
            background: #ffebee;
        }}
        .summary-number {{
            font-size: 2rem;
            font-weight: bold;
            display: block;
        }}
        .summary-label {{
            font-size: 0.9rem;
            opacity: 0.8;
        }}
        .status-badge {{
            display: inline-block;
            padding: 0.5rem 1rem;
            border-radius: 20px;
            font-weight: bold;
            margin-bottom: 1rem;
        }}
        .status-passed {{
            background: #4caf50;
            color: white;
        }}
        .status-failed {{
            background: #f44336;
            color: white;
        }}
        .test-results {{
            background: white;
            border-radius: 10px;
            padding: 2rem;
            box-shadow: 0 2px 10px rgba(0,0,0,0.1);
        }}
        .test-result-item {{
            padding: 1rem;
            border-left: 4px solid #eee;
            margin-bottom: 1rem;
            border-radius: 4px;
        }}
        .test-result-item.passed {{
            border-left-color: #4caf50;
            background: #f8fff8;
        }}
        .test-result-item.failed {{
            border-left-color: #f44336;
            background: #fff8f8;
        }}
        .test-header {{
            display: flex;
            align-items: center;
            gap: 0.5rem;
            margin-bottom: 0.5rem;
        }}
        .test-name {{
            font-weight: bold;
            font-size: 1.1rem;
        }}
        .test-method {{
            display: inline-block;
            padding: 0.2rem 0.5rem;
            border-radius: 4px;
            font-size: 0.9rem;
            margin-right: 0.5rem;
        }}
        .method-get {{ background: #2196f3; color: white; }}
        .method-post {{ background: #4caf50; color: white; }}
        .method-put {{ background: #ff9800; color: white; }}
        .method-delete {{ background: #f44336; color: white; }}
        .test-url {{
            color: #666;
            font-size: 0.9rem;
            margin: 0.5rem 0;
            word-break: break-all;
        }}
        .test-error {{
            color: #f44336;
            font-size: 0.9rem;
            margin-top: 0.5rem;
            padding: 0.5rem;
            background: #ffebee;
            border-radius: 4px;
        }}
        .footer {{
            text-align: center;
            margin-top: 2rem;
            padding: 1rem;
            color: #666;
            font-size: 0.9rem;
        }}
        a {{
            color: #667eea;
            text-decoration: none;
        }}
        a:hover {{
            text-decoration: underline;
        }}
    </style>
</head>
<body>
    <div class="header">
        <div class="header-content">
            <div class="header-info">
                <h1>接口测试报告</h1>
                <p>场景用例: {execution.scenario_case.name}</p>
                <p>项目: {execution.scenario_case.project.name}</p>
            </div>
            <div class="header-actions">
                <a href="index.html" target="_blank" class="allure-report-btn">查看完整Allure报告</a>
            </div>
        </div>
    </div>
    
    <div class="container">
        <div class="summary-card">
            <div class="status-row">
                <div class="status-badge {status_class}">
                    状态: {execution.get_status_display()}
                </div>
                <span class="execution-time">
                    执行时间: {execution.created_at.strftime('%Y-%m-%d %H:%M:%S') if execution.created_at else 'N/A'}
                </span>
            </div>
            
            <div class="summary-grid">
                <div class="summary-item total">
                    <span class="summary-number">{execution.total_requests or 0}</span>
                    <span class="summary-label">总请求数</span>
                </div>
                <div class="summary-item passed">
                    <span class="summary-number">{execution.passed_requests or 0}</span>
                    <span class="summary-label">通过数</span>
                </div>
                <div class="summary-item failed">
                    <span class="summary-number">{execution.failed_requests or 0}</span>
                    <span class="summary-label">失败数</span>
                </div>
            </div>
        </div>
        
        <div class="test-results">
            <h2>测试结果详情</h2>
"""
            
            # 添加测试结果列表
            step_rows = list(execution.step_executions.order_by('sequence'))
            if step_rows:
                for i, step in enumerate(step_rows):
                    request_data = step.request_data or {}
                    result_class = "passed" if step.status == 'PASSED' else "failed"
                    method_class = f"method-{request_data.get('method', 'GET').lower()}"
                    index_content += f"""
            <div class="test-result-item {result_class}">
                <div class="test-header">
                    <span class="test-method {method_class}">{request_data.get('method', 'GET')}</span>
                    <span class="test-name">{step.name_snapshot or f'步骤 {i+1}'}</span>
                </div>
                <div class="test-url">{request_data.get('url', '')}</div>
                <div><strong>状态:</strong> {'通过' if step.status == 'PASSED' else step.status}</div>
                {f'<div class="test-error"><strong>错误:</strong> {step.error}</div>' if step.error else ""}
            </div>
"""
            
            index_content += f"""
        </div>
        <div class="footer">
            <p>报告生成时间: {execution.created_at.strftime('%Y-%m-%d %H:%M:%S') if execution.created_at else 'N/A'}</p>
        </div>
    </div>
</body>
</html>
"""
            # 保存为summary.html，避免覆盖Allure生成的index.html
            summary_file = os.path.join(report_output_dir, 'summary.html')
            with open(summary_file, 'w', encoding='utf-8') as f:
                f.write(index_content)
            
            return Response({
                'message': 'Allure报告生成成功',
                'report_url': f'/media/api-testing/allure-reports/execution_{execution.id}/summary.html'
            })
        except Exception as e:
            import traceback
            error_detail = str(e)
            error_traceback = traceback.format_exc()
            logger.error(f"生成Allure报告失败: {error_detail}\n{error_traceback}")
            return Response({
                'error': error_detail,
                'detail': error_traceback
            }, status=status.HTTP_400_BAD_REQUEST)
    
    def _check_java_environment(self):
        """检查 Java 运行环境是否可用"""
        try:
            # 首先检查 JAVA_HOME 环境变量
            java_home = os.environ.get('JAVA_HOME')
            if java_home:
                logger.info(f"检测到 JAVA_HOME: {java_home}")
            
            # 尝试执行 java -version 命令
            result = subprocess.run(
                ['java', '-version'],
                capture_output=True,
                text=True,
                timeout=5
            )
            
            if result.returncode == 0:
                # Java 可用，记录版本信息
                java_version = result.stderr.split('\n')[0] if result.stderr else 'Unknown'
                logger.info(f"Java 环境可用: {java_version}")
                return True
            else:
                logger.warning(f"Java 命令执行失败: {result.stderr}")
                return False
                
        except (subprocess.CalledProcessError, FileNotFoundError, subprocess.TimeoutExpired) as e:
            logger.warning(f"Java 环境检查失败: {str(e)}")
            return False
    
    def _generate_test_result_files(self, execution, report_dir):
        """生成测试结果文件"""
        try:
            step_rows = list(execution.step_executions.order_by('sequence'))
            if not step_rows:
                logger.warning(f"执行记录 {execution.id} 没有结果数据")
                return

            # 生成容器文件，定义测试套件
            container_data = {
                "uuid": str(execution.id),
                "name": execution.scenario_case.name,
                "children": []
            }

            # 为每个测试请求添加到children列表
            for i, step in enumerate(step_rows):
                container_data["children"].append(f"{execution.id}-{i}")

            # 保存容器文件
            container_file_path = os.path.join(report_dir, f'{execution.id}-container.json')
            with open(container_file_path, 'w', encoding='utf-8') as f:
                json.dump(container_data, f, ensure_ascii=False, indent=2)

            # 只生成每个测试请求的结果文件，不生成测试套件的结果文件
            for i, step in enumerate(step_rows):
                request_data = step.request_data or {}
                status_passed = step.status == 'PASSED'
                request_result = {
                    "uuid": f"{execution.id}-{i}",
                    "name": step.name_snapshot or f'步骤 {i+1}',
                    "status": "passed" if status_passed else "failed",
                    "stage": "finished",
                    "start": int(time.time() * 1000) - 1000,  # 模拟开始时间
                    "stop": int(time.time() * 1000),  # 模拟结束时间
                    "description": f"Method: {request_data.get('method', 'GET')}\nURL: {request_data.get('url', '')}",
                    "historyId": f"{execution.scenario_case.id}-{i}",
                    "fullName": f"{execution.scenario_case.name} / {step.name_snapshot or f'步骤 {i+1}'}",
                    "links": [],
                    "labels": [
                        {"name": "suite", "value": execution.scenario_case.name},
                        {"name": "testClass", "value": execution.scenario_case.name},
                        {"name": "package", "value": "api_testing"},
                        {"name": "project", "value": execution.scenario_case.project.name}
                    ],
                    "parameters": [
                        {"name": "method", "value": request_data.get('method', 'GET')},
                        {"name": "url", "value": request_data.get('url', '')}
                    ],
                    "steps": [
                        {
                            "name": "发送请求",
                            "status": "passed" if status_passed else "failed",
                            "stage": "finished",
                            "start": int(time.time() * 1000) - 1000,
                            "stop": int(time.time() * 1000) - 500,
                            "steps": []
                        },
                        {
                            "name": "验证响应",
                            "status": "passed" if status_passed else "failed",
                            "stage": "finished",
                            "start": int(time.time() * 1000) - 500,
                            "stop": int(time.time() * 1000),
                            "steps": []
                        }
                    ]
                }
                
                # 添加错误信息（如果有的话）
                if step.error:
                    request_result["statusDetails"] = {
                        "message": step.error,
                        "trace": ""
                    }
                
                # 保存请求结果
                request_file_path = os.path.join(report_dir, f'{execution.id}-{i}-result.json')
                with open(request_file_path, 'w', encoding='utf-8') as f:
                    json.dump(request_result, f, ensure_ascii=False, indent=2)

        except Exception as e:
            import traceback
            logger.error(f"生成测试结果文件失败: {str(e)}\n{traceback.format_exc()}")
            raise


class ApiSuiteExecutionViewSet(mixins.DestroyModelMixin, viewsets.ReadOnlyModelViewSet):
    """接口测试套件执行报告，按套件维度提供列表与详情。"""

    serializer_class = ApiSuiteExecutionSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend, filters.OrderingFilter]
    filterset_fields = ['status', 'test_suite', 'scheduled_task']
    ordering = ['-created_at']
    pagination_class = StandardPagination

    def get_serializer_class(self):
        if self.action == 'retrieve':
            return ApiSuiteExecutionReportSerializer
        return ApiSuiteExecutionSerializer

    def get_queryset(self):
        user = self.request.user
        return ApiSuiteExecution.objects.filter(
            test_suite__project__in=ApiProject.objects.filter(
                models.Q(owner=user) | models.Q(members=user)
            )
        ).select_related(
            'test_suite__project', 'test_suite__environment', 'executed_by', 'scheduled_task',
        ).only(
            # 与报告展示字段对应，避免关联查询顺带读取环境变量、任务配置和用户资料。
            'id', 'test_suite_id', 'test_suite__name', 'test_suite__description',
            'test_suite__project_id', 'test_suite__project__name',
            'test_suite__environment_id', 'test_suite__environment__name',
            'scheduled_task_id', 'scheduled_task__name', 'executed_by_id', 'executed_by__username',
            'status', 'start_time', 'end_time', 'total_scenarios', 'passed_scenarios',
            'failed_scenarios', 'results', 'error_message', 'created_at',
        ).distinct()

    @action(detail=False, methods=['post'], url_path='batch-delete')
    def batch_delete(self, request):
        """批量删除已结束的套件报告。"""
        ids = request.data.get('ids', [])
        if not isinstance(ids, list) or not ids:
            return Response({'error': '未提供记录ID'}, status=status.HTTP_400_BAD_REQUEST)
        queryset = self.get_queryset().filter(id__in=ids)
        if queryset.filter(status__in=('PENDING', 'RUNNING')).exists():
            return Response({'error': '执行中的记录不能删除'}, status=status.HTTP_400_BAD_REQUEST)
        valid_ids = list(queryset.values_list('id', flat=True))
        deleted_count = len(valid_ids)
        ApiSuiteExecution.objects.filter(id__in=valid_ids).delete()
        return Response({'message': f'成功删除 {deleted_count} 条记录', 'deleted_count': deleted_count})


class UserViewSet(viewsets.ReadOnlyModelViewSet):
    """用户列表接口，用于项目成员选择"""
    queryset = User.objects.all().order_by('username')
    serializer_class = UserSerializer
    permission_classes = [IsAuthenticated]
    # 用户选择器需要一次拿到完整候选集，避免分页导致下拉选项缺失。
    pagination_class = None
    filter_backends = [filters.SearchFilter]
    search_fields = ['username', 'email', 'first_name', 'last_name']


class ScheduledTaskViewSet(viewsets.ModelViewSet):
    """定时任务视图集"""
    queryset = ScheduledTask.objects.all()
    serializer_class = ScheduledTaskSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ['task_type', 'status', 'trigger_type']
    search_fields = ['name', 'description']
    ordering_fields = ['created_at', 'updated_at', 'last_run_time']
    ordering = ['-created_at']
    
    def get_queryset(self):
        """根据用户权限过滤任务"""
        queryset = super().get_queryset()
        
        # 管理员可以看到所有任务
        if self.request.user.is_staff:
            return queryset
        
        # 普通用户只能看到自己创建的任务
        return queryset.filter(created_by=self.request.user)
    
    @action(detail=True, methods=['post'])
    def run_now(self, request, pk=None):
        """立即执行定时任务"""
        import logging
        logger = logging.getLogger(__name__)
        logger.info("=== run_now 方法被调用 ===")
        
        task = self.get_object()
        logger.info(f"获取任务对象: {task.id} - {task.name}")
        
        # 检查权限
        if not request.user.is_staff and task.created_by != request.user:
            logger.info("权限检查失败")
            return Response(
                {'error': '无权执行此任务'}, 
                status=status.HTTP_403_FORBIDDEN
            )
        
        try:
            # 创建执行日志
            execution_log = TaskExecutionLog.objects.create(
                task=task,
                status='PENDING',
                executed_by=request.user
            )
            logger.info(f"创建执行日志: {execution_log.id}")
            
            # 异步执行任务
            logger.info("调用 _execute_task_async 方法")
            self._execute_task_async(task, execution_log)
            
            logger.info("任务开始执行")
            return Response(
                {'message': '任务已开始执行', 'execution_id': execution_log.id},
                status=status.HTTP_200_OK
            )
            
        except Exception as e:
            return Response(
                {'error': f'执行任务失败: {str(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=True, methods=['post'])
    def activate(self, request, pk=None):
        """激活定时任务"""
        task = self.get_object()
        
        if task.status == 'ACTIVE':
            return Response(
                {'error': '任务已经是激活状态'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        task.status = 'ACTIVE'
        task.next_run_time = task.calculate_next_run()
        task.save()
        
        return Response(
            {'message': '任务已激活', 'next_run_time': task.next_run_time},
            status=status.HTTP_200_OK
        )
    
    @action(detail=True, methods=['post'])
    def pause(self, request, pk=None):
        """暂停定时任务"""
        task = self.get_object()
        
        if task.status == 'PAUSED':
            return Response(
                {'error': '任务已经是暂停状态'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        task.status = 'PAUSED'
        task.next_run_time = None
        task.save()
        
        return Response(
            {'message': '任务已暂停'},
            status=status.HTTP_200_OK
        )
    
    @action(detail=True, methods=['get'])
    def execution_logs(self, request, pk=None):
        """获取任务执行日志"""
        task = self.get_object()
        
        # 检查权限
        if not request.user.is_staff and task.created_by != request.user:
            return Response(
                {'error': '无权查看此任务的执行日志'}, 
                status=status.HTTP_403_FORBIDDEN
            )
        
        logs = TaskExecutionLog.objects.filter(task=task).order_by('-created_at')
        page = self.paginate_queryset(logs)
        
        if page is not None:
            serializer = TaskExecutionLogSerializer(page, many=True)
            return self.get_paginated_response(serializer.data)
        
        serializer = TaskExecutionLogSerializer(logs, many=True)
        return Response(serializer.data)
    
    def _execute_task_async(self, task, execution_log):
        """异步执行任务"""
        import threading
        from datetime import datetime
        
        # 添加测试日志
        import logging
        logger = logging.getLogger(__name__)
        logger.info("=== _execute_task_async 方法被调用 ===")
        
        def execute():
            try:
                # 更新执行状态
                execution_log.status = 'RUNNING'
                execution_log.start_time = timezone.now()
                execution_log.save()
                
                # 统一通过任务类型分发，确保调度器和立即执行共用同一入口。
                result = self._execute_task(task)
                
                # 更新执行结果：任务是否成功以执行结论为准，不能只看"没抛异常"。
                succeeded = bool(isinstance(result, dict) and result.get('success'))
                execution_log.status = 'COMPLETED' if succeeded else 'FAILED'
                execution_log.end_time = timezone.now()
                execution_log.result = result
                if not succeeded:
                    execution_log.error_message = str(
                        (result or {}).get('error') or '任务执行未通过')
                execution_log.save()

                # 更新任务统计
                task.update_run_stats(success=succeeded)
                task.last_result = result
                if not succeeded:
                    task.error_message = execution_log.error_message
                task.save()
                
                logger.info("=== 开始检查发送成功通知 ===")
                # 发送通知（如果配置了）
                # 检查任务是否有通知设置
                notification_setting = None
                if hasattr(task, 'notification_settings'):
                    try:
                        notification_setting = task.notification_settings.first()
                        logger.info(f"获取到通知设置: {notification_setting}")
                        if notification_setting:
                            logger.info(f"通知设置详情 - ID: {notification_setting.id}, 是否启用: {notification_setting.is_enabled}, 成功通知: {notification_setting.notify_on_success}")
                        else:
                            logger.info("没有找到通知设置")
                    except Exception as e:
                        logger.error(f"获取任务通知设置时出错: {e}")
                        import traceback
                        traceback.print_exc()
                else:
                    logger.info("任务没有notification_settings属性")
                
                if notification_setting and notification_setting.is_enabled:
                    # 结论失败时走失败通知规则，不能把失败发成"成功"。
                    should_notify = (notification_setting.notify_on_success if succeeded
                                     else notification_setting.notify_on_failure)
                    logger.info("通知设置已启用，准备发送%s通知",
                                "成功" if succeeded else "失败")
                    if should_notify:
                        self._send_notification(task, execution_log, success=succeeded)
                    else:
                        logger.info("通知设置中未启用%s通知",
                                    "成功" if succeeded else "失败")
                else:
                    logger.info("通知设置未启用或不存在，跳过通知")
                logger.info("=== 结束检查发送成功通知 ===")
                
            except Exception as e:
                # 记录执行失败
                execution_log.status = 'FAILED'
                execution_log.end_time = timezone.now()
                execution_log.error_message = str(e)
                execution_log.save()
                
                # 更新任务统计
                task.update_run_stats(success=False)
                task.error_message = str(e)
                task.save()
                
                logger.info("=== 开始检查发送失败通知 ===")
                # 发送失败通知（如果配置了）
                # 检查任务是否有通知设置
                notification_setting = None
                if hasattr(task, 'notification_settings'):
                    try:
                        notification_setting = task.notification_settings.first()
                        logger.info(f"获取到通知设置（失败情况）: {notification_setting}")
                        if notification_setting:
                            logger.info(f"通知设置详情（失败情况） - ID: {notification_setting.id}, 是否启用: {notification_setting.is_enabled}, 失败通知: {notification_setting.notify_on_failure}")
                        else:
                            logger.info("没有找到通知设置（失败情况）")
                    except Exception as e:
                        logger.error(f"获取任务通知设置时出错（失败情况）: {e}")
                        import traceback
                        traceback.print_exc()
                else:
                    logger.info("任务没有notification_settings属性（失败情况）")
                
                if notification_setting and notification_setting.is_enabled:
                    logger.info("通知设置已启用，准备发送失败通知")
                    if notification_setting.notify_on_failure:
                        logger.info("调用 _send_notification 方法发送失败通知")
                        self._send_notification(task, execution_log, success=False)
                    else:
                        logger.info("通知设置中未启用失败通知")
                else:
                    logger.info("通知设置未启用或不存在，跳过失败通知")
                logger.info("=== 结束检查发送失败通知 ===")
        
        # 在新线程中执行
        thread = threading.Thread(target=execute)
        thread.daemon = True
        thread.start()

    def _execute_task(self, task):
        """按任务类型执行目标，供定时调度和手动执行共用。"""
        handlers = {
            'TEST_SUITE': self._execute_test_suite,
            'API_REQUEST': self._execute_api_request,
            'SCENARIO_CASE': self._execute_scenario_case,
        }
        try:
            handler = handlers[task.task_type]
        except KeyError as exc:
            raise ValueError(f"未知的任务类型: {task.task_type}") from exc
        return handler(task)
    
    def _execute_test_suite(self, task):
        """执行测试套件"""
        from .utils import execute_test_suite
        
        result = execute_test_suite(
            task.test_suite,
            task.environment, 
            task.created_by,
            scheduled_task=task,
        )
        return result
    
    def _execute_api_request(self, task):
        """执行API请求"""
        from .utils import execute_api_request
        request_ids = list(dict.fromkeys(task.api_requests or []))
        requests = list(ApiRequest.objects.filter(id__in=request_ids))
        request_map = {item.id: item for item in requests}
        if len(request_map) != len(request_ids):
            raise ValueError('配置的API请求不存在')
        results = [
            execute_api_request(request_map[request_id], task.environment, task.created_by,
                                scheduled_task=task)
            for request_id in request_ids
        ]
        return {
            'success': bool(results) and all(item.get('success') for item in results),
            'request_count': len(results),
            'passed_count': sum(1 for item in results if item.get('success')),
            'failed_count': sum(1 for item in results if not item.get('success')),
            'history_ids': [item.get('history_id') for item in results if item.get('history_id')],
            'results': results,
        }

    def _execute_scenario_case(self, task):
        """按配置顺序执行定时任务绑定的多个场景用例。"""
        scenario_ids = list(dict.fromkeys(task.scenario_cases or []))
        scenarios = list(ScenarioCase.objects.filter(id__in=scenario_ids))
        scenario_map = {scenario.id: scenario for scenario in scenarios}
        if len(scenario_map) != len(scenario_ids):
            raise ValueError('配置的场景用例不存在')

        results = []
        for scenario_id in scenario_ids:
            result = execute_scenario_case(
                scenario_map[scenario_id], task.environment, task.created_by,
                scheduled_task=task,
            )
            results.append(result)

        return {
            'success': bool(results) and all(item.get('success') for item in results),
            'scenario_count': len(results),
            'passed_count': sum(1 for item in results if item.get('success')),
            'failed_count': sum(1 for item in results if not item.get('success')),
            'execution_ids': [item.get('execution_id') for item in results if item.get('execution_id')],
            'results': results,
        }
    
    def _send_notification(self, task, execution_log, success=True):
        """发送通知邮件"""
        try:
            import logging
            logger = logging.getLogger(__name__)
            from django.core.mail import send_mail
            from django.conf import settings

            logger.info("=== _send_notification 方法被调用 ===")
            logger.info(f"任务ID: {task.id}, 任务名称: {task.name}, 执行状态: {success}")

            # 检查任务是否有通知设置
            notification_setting = None
            if hasattr(task, 'notification_settings'):
                try:
                    notification_setting = task.notification_settings.first()
                    logger.info(f"获取到通知设置: {notification_setting}")
                except Exception as e:
                    logger.error(f"获取任务通知设置时出错: {e}")
                    import traceback
                    traceback.print_exc()

            if not notification_setting:
                logger.warning(f"任务 {task.id} 没有通知设置")
                return

            logger.info(f"通知设置详情 - ID: {notification_setting.id}, 是否启用: {notification_setting.is_enabled}")

            if not notification_setting.is_enabled:
                logger.info(f"任务 {task.id} 的通知设置未启用")
                return

            # 检查是否应该发送通知
            execution_status = 'success' if success else 'failed'
            should_notify = notification_setting.should_notify(execution_status)
            logger.info(f"执行状态: {execution_status}, should_notify结果: {should_notify}")
            if not should_notify:
                logger.info(f"根据执行状态 {execution_status}，不应该发送通知")
                return

            logger.info("通过了通知条件检查")

            # 获取通知配置
            notification_config = notification_setting.get_notification_config()
            
            # 检查是否有通知配置或自定义配置
            has_config = notification_config is not None
            has_custom_bots = bool(notification_setting.custom_webhook_bots)
            has_custom_recipients = notification_setting.custom_recipients.exists()
            
            if not (has_config or has_custom_bots or has_custom_recipients):
                logger.warning("没有找到通知配置且无自定义设置")
                return

            if notification_config:
                logger.info(f"找到了通知配置: {notification_config.name}")
            else:
                logger.info("使用自定义通知设置")

            # 根据通知类型发送不同类型的通知
            logger.info(f"通知类型: {notification_setting.notification_type}")

            if notification_setting.notification_type in ['email', 'both']:
                logger.info("发送邮件通知")
                self._send_email_notification(task, execution_log, notification_setting, notification_config, success)

            if notification_setting.notification_type in ['webhook', 'both']:
                logger.info("发送Webhook通知")
                self._send_webhook_notification(task, execution_log, notification_setting, notification_config, success)

        except Exception as e:
            logger.error(f"发送通知失败: {str(e)}", exc_info=True)

    def _render_task_notification(self, task, execution_log, success, **extra):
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

    def _send_email_notification(self, task, execution_log, notification_setting, notification_config, success):
        """发送邮件通知"""
        try:
            import logging
            logger = logging.getLogger(__name__)
            from django.core.mail import send_mail
            from django.conf import settings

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
            notification = self._render_task_notification(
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
            send_mail(
                subject=subject,
                message=message,
                from_email=from_email,
                recipient_list=recipients,
                fail_silently=False,
            )
            logger.info("邮件发送成功")

            # 记录通知日志
            from .models import NotificationLog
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
                from .models import NotificationLog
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

    def _send_webhook_notification(self, task, execution_log, notification_setting, notification_config, success):
        """发送Webhook通知"""
        try:
            import logging
            import requests
            import json
            logger = logging.getLogger(__name__)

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
            notification = self._render_task_notification(task, execution_log, success)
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
                        import time
                        import hmac
                        import hashlib
                        import base64
                        import urllib.parse

                        timestamp = str(round(time.time() * 1000))
                        string_to_sign = f'{timestamp}\n{secret}'
                        string_to_sign_enc = string_to_sign.encode('utf-8')
                        secret_enc = secret.encode('utf-8')
                        hmac_code = hmac.new(secret_enc, string_to_sign_enc, digestmod=hashlib.sha256).digest()
                        sign = urllib.parse.quote_plus(base64.b64encode(hmac_code))

                        # 在URL中添加签名参数
                        if '?' in webhook_url:
                            webhook_url += f'&timestamp={timestamp}&sign={sign}'
                        else:
                            webhook_url += f'?timestamp={timestamp}&sign={sign}'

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
                    response = requests.post(
                        webhook_url,
                        json=message_data,
                        headers={'Content-Type': 'application/json'},
                        timeout=10
                    )
                    response.raise_for_status()
                    logger.info(f"Webhook通知发送成功 - {bot_type}: {response.status_code}")

                    # 记录成功的通知日志
                    from .models import NotificationLog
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
                        from .models import NotificationLog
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


class TaskExecutionLogViewSet(viewsets.ReadOnlyModelViewSet):
    """任务执行日志视图集"""
    queryset = TaskExecutionLog.objects.all()
    serializer_class = TaskExecutionLogSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend, filters.OrderingFilter]
    filterset_fields = ['task', 'status']
    ordering = ['-created_at']
    
    def get_queryset(self):
        user = self.request.user
        return TaskExecutionLog.objects.filter(
            task__created_by=user
        ).select_related('task', 'executed_by')




# ================ 通知管理相关视图集 ================


class NotificationLogViewSet(viewsets.ReadOnlyModelViewSet):
    """通知日志视图集"""
    queryset = NotificationLog.objects.all()
    serializer_class = NotificationLogSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend, filters.OrderingFilter]
    filterset_fields = ['status', 'notification_type']
    ordering = ['-created_at']
    
    def get_queryset(self):
        user = self.request.user
        # 修复查询逻辑：通过任务的创建者或相关项目过滤通知日志
        return NotificationLog.objects.filter(
            models.Q(
                task__test_suite__project__in=ApiProject.objects.filter(
                    models.Q(owner=user) | models.Q(members=user)
                )
            ) | models.Q(
                task__created_by=user
            )
        ).distinct()
    
    @action(detail=True, methods=['get'], url_path='detail')
    def get_notification_detail(self, request, pk=None):
        """获取通知详情"""
        notification = self.get_object()
        serializer = NotificationLogDetailSerializer(notification)
        return Response(serializer.data)


class TaskNotificationSettingViewSet(viewsets.ModelViewSet):
    """定时任务通知设置视图集"""
    queryset = TaskNotificationSetting.objects.all()
    serializer_class = TaskNotificationSettingSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend]
    filterset_fields = ['task', 'is_enabled']
    ordering = ['-created_at']
    
    def get_queryset(self):
        user = self.request.user
        return TaskNotificationSetting.objects.filter(
            models.Q(
                task__test_suite__project__in=ApiProject.objects.filter(
                    models.Q(owner=user) | models.Q(members=user)
                )
            ) | models.Q(
                task__created_by=user
            )
        ).distinct()
    
    @action(detail=True, methods=['post'], url_path='update-settings')
    def update_notification_settings(self, request, pk=None):
        """更新通知设置"""
        setting = self.get_object()
        serializer = TaskNotificationSettingDetailSerializer(setting, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        
        return Response(serializer.data)


# ================ 通知管理相关模型 ================




class OperationLogViewSet(viewsets.ReadOnlyModelViewSet):
    """操作日志视图集"""
    queryset = OperationLog.objects.all()
    serializer_class = OperationLogSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend, filters.OrderingFilter]
    filterset_fields = ['operation_type', 'resource_type', 'user']
    ordering = ['-created_at']
    
    def get_queryset(self):
        """只返回当前用户相关的操作日志"""
        user = self.request.user
        # 可以根据需要调整权限逻辑，这里返回所有日志
        return OperationLog.objects.all().order_by('-created_at')


class ApiDashboardViewSet(viewsets.ViewSet):
    """API测试仪表盘视图集"""
    permission_classes = [IsAuthenticated]

    @action(detail=False, methods=['get'])
    def stats(self, request):
        """获取仪表盘统计数据"""
        user = request.user
        
        # 获取用户可访问的项目ID列表
        accessible_projects = ApiProject.objects.filter(
            models.Q(owner=user) | models.Q(members=user)
        ).distinct()
        project_ids = accessible_projects.values_list('id', flat=True)

        # 统计数据
        project_count = accessible_projects.count()
        
        # 接口数量 (通过项目关联)
        interface_count = ApiRequest.objects.filter(
            collection__project_id__in=project_ids
        ).count()
        
        # 场景用例数量
        scenario_case_count = ScenarioCase.objects.filter(
            project_id__in=project_ids
        ).count()
        
        # 执行记录数量 (仅统计当前用户有权访问的)
        history_count = RequestHistory.objects.filter(
            request__collection__project_id__in=project_ids
        ).count()

        return Response({
            'project_count': project_count,
            'interface_count': interface_count,
            'scenario_case_count': scenario_case_count,
            'history_count': history_count
        })


class AIServiceConfigViewSet(viewsets.ModelViewSet):
    """AI服务配置视图集"""
    queryset = AIServiceConfig.objects.all()
    serializer_class = AIServiceConfigSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ['service_type', 'role', 'is_active']
    search_fields = ['name', 'model_name']
    ordering_fields = ['created_at', 'name']
    ordering = ['-created_at']

    def get_queryset(self):
        user = self.request.user
        return AIServiceConfig.objects.filter(created_by=user)

    @action(detail=False, methods=['post'])
    def test_connection(self, request):
        """测试AI服务连接"""
        config_id = request.data.get('config_id')
        if not config_id:
            return Response({'error': '请提供配置ID'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            config = AIServiceConfig.objects.get(id=config_id, created_by=request.user)
        except AIServiceConfig.DoesNotExist:
            return Response({'error': '配置不存在'}, status=status.HTTP_404_NOT_FOUND)

        try:
            headers = {
                'Authorization': f'Bearer {config.api_key}',
                'Content-Type': 'application/json'
            }

            test_data = {
                'model': config.model_name,
                'messages': [{'role': 'user', 'content': 'Hello'}],
                'max_tokens': 10
            }

            response = requests.post(
                f"{config.base_url}/chat/completions",
                headers=headers,
                json=test_data,
                timeout=10
            )

            if response.status_code == 200:
                return Response({'message': '连接测试成功', 'status': 'success'})
            else:
                return Response({
                    'error': f'连接测试失败: {response.status_code}',
                    'details': response.text
                }, status=status.HTTP_400_BAD_REQUEST)

        except requests.exceptions.Timeout:
            return Response({'error': '连接超时'}, status=status.HTTP_408_REQUEST_TIMEOUT)
        except requests.exceptions.RequestException as e:
            return Response({'error': f'连接失败: {str(e)}'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        except Exception as e:
            return Response({'error': f'未知错误: {str(e)}'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['post'])
    def complete_parameter_descriptions(self, request):
        """使用AI自动补全参数描述"""
        request_id = request.data.get('request_id')
        if not request_id:
            return Response({'error': '请提供请求ID'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            api_request = ApiRequest.objects.get(id=request_id)
        except ApiRequest.DoesNotExist:
            return Response({'error': '请求不存在'}, status=status.HTTP_404_NOT_FOUND)

        try:
            config = AIServiceConfig.objects.filter(
                role='description',
                is_active=True
            ).first()

            if not config:
                return Response({'error': '未找到可用的参数描述补全AI配置'}, status=status.HTTP_400_BAD_REQUEST)

            headers = {
                'Authorization': f'Bearer {config.api_key}',
                'Content-Type': 'application/json'
            }

            request_info = {
                'name': api_request.name,
                'description': api_request.description,
                'method': api_request.method,
                'url': api_request.url,
                'headers': api_request.headers,
                'params': api_request.params,
                'body': api_request.body
            }

            prompt = f"""请为以下API请求的参数生成详细的描述说明：

接口名称: {request_info['name']}
接口描述: {request_info['description']}
请求方法: {request_info['method']}
请求URL: {request_info['url']}

请求头参数:
{json.dumps(request_info['headers'], ensure_ascii=False, indent=2)}

URL参数:
{json.dumps(request_info['params'], ensure_ascii=False, indent=2)}

请求体参数:
{json.dumps(request_info['body'], ensure_ascii=False, indent=2)}

请为每个参数生成详细的描述说明，包括：
1. 参数用途
2. 数据类型
3. 是否必填
4. 取值范围或示例值
5. 其他注意事项

请返回JSON格式的结果，格式如下：
{{
  "headers": {{
    "参数名": "参数描述"
  }},
  "params": {{
    "参数名": "参数描述"
  }},
  "body": {{
    "参数名": "参数描述"
  }}
}}"""

            ai_data = {
                'model': config.model_name,
                'messages': [{'role': 'user', 'content': prompt}],
                'max_tokens': config.max_tokens,
                'temperature': config.temperature
            }

            response = requests.post(
                f"{config.base_url}/chat/completions",
                headers=headers,
                json=ai_data,
                timeout=30
            )

            if response.status_code == 200:
                result = response.json()
                content = result['choices'][0]['message']['content']
                try:
                    descriptions = json.loads(content)
                    return Response({'descriptions': descriptions})
                except json.JSONDecodeError:
                    return Response({'descriptions': {}, 'raw_content': content})
            else:
                return Response({
                    'error': f'AI服务调用失败: {response.status_code}',
                    'details': response.text
                }, status=status.HTTP_400_BAD_REQUEST)

        except requests.exceptions.Timeout:
            return Response({'error': 'AI服务调用超时'}, status=status.HTTP_408_REQUEST_TIMEOUT)
        except requests.exceptions.RequestException as e:
            return Response({'error': f'AI服务调用失败: {str(e)}'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        except Exception as e:
            return Response({'error': f'未知错误: {str(e)}'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['post'])
    def generate_mock_data(self, request):
        """使用AI生成模拟数据"""
        schema = request.data.get('schema', {})
        count = request.data.get('count', 1)
        if not schema:
            return Response({'error': '请提供数据结构定义'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            config = AIServiceConfig.objects.filter(
                role='mock_data',
                is_active=True
            ).first()

            if not config:
                return Response({'error': '未找到可用的模拟数据生成AI配置'}, status=status.HTTP_400_BAD_REQUEST)

            headers = {
                'Authorization': f'Bearer {config.api_key}',
                'Content-Type': 'application/json'
            }

            prompt = f"""请根据以下数据结构定义，生成{count}条符合该结构的模拟数据：

数据结构定义：
{json.dumps(schema, ensure_ascii=False, indent=2)}

要求：
1. 数据必须符合给定的结构定义
2. 字符串字段生成有意义的中文内容
3. 数值字段生成合理的数值
4. 日期字段生成有效的日期时间
5. 布尔字段随机生成true/false
6. 数组字段生成适当数量的元素

请返回JSON数组格式的结果。"""

            ai_data = {
                'model': config.model_name,
                'messages': [{'role': 'user', 'content': prompt}],
                'max_tokens': config.max_tokens,
                'temperature': config.temperature
            }

            response = requests.post(
                f"{config.base_url}/chat/completions",
                headers=headers,
                json=ai_data,
                timeout=30
            )

            if response.status_code == 200:
                result = response.json()
                content = result['choices'][0]['message']['content']
                try:
                    mock_data = json.loads(content)
                    return Response({'data': mock_data})
                except json.JSONDecodeError:
                    return Response({'data': [], 'raw_content': content})
            else:
                return Response({
                    'error': f'AI服务调用失败: {response.status_code}',
                    'details': response.text
                }, status=status.HTTP_400_BAD_REQUEST)

        except requests.exceptions.Timeout:
            return Response({'error': 'AI服务调用超时'}, status=status.HTTP_408_REQUEST_TIMEOUT)
        except requests.exceptions.RequestException as e:
            return Response({'error': f'AI服务调用失败: {str(e)}'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        except Exception as e:
            return Response({'error': f'未知错误: {str(e)}'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['post'])
    def normalize_parameter_names(self, request):
        """使用AI规范化参数名称"""
        parameters = request.data.get('parameters', [])
        if not parameters:
            return Response({'error': '请提供参数列表'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            config = AIServiceConfig.objects.filter(
                role='naming',
                is_active=True
            ).first()

            if not config:
                return Response({'error': '未找到可用的参数命名规范化AI配置'}, status=status.HTTP_400_BAD_REQUEST)

            headers = {
                'Authorization': f'Bearer {config.api_key}',
                'Content-Type': 'application/json'
            }

            params_info = '\n'.join([f"- {param.get('key', '')}: {param.get('value', '')}" for param in parameters])

            prompt = f"""请对以下API参数名称进行规范化处理，使其符合RESTful API命名规范：

{params_info}

请返回JSON格式的结果，包含：
1. 原始参数名
2. 建议的规范化参数名（使用小写字母、下划线分隔、语义清晰）
3. 修改原因

返回格式示例：
[
  {{
    "original": "userName",
    "suggested": "user_name",
    "reason": "使用下划线分隔单词，符合Python命名规范"
  }}
]"""

            ai_data = {
                'model': config.model_name,
                'messages': [{'role': 'user', 'content': prompt}],
                'max_tokens': config.max_tokens,
                'temperature': config.temperature
            }

            response = requests.post(
                f"{config.base_url}/chat/completions",
                headers=headers,
                json=ai_data,
                timeout=30
            )

            if response.status_code == 200:
                result = response.json()
                content = result['choices'][0]['message']['content']
                try:
                    suggestions = json.loads(content)
                    return Response({'suggestions': suggestions})
                except json.JSONDecodeError:
                    return Response({'suggestions': [], 'raw_content': content})
            else:
                return Response({
                    'error': f'AI服务调用失败: {response.status_code}',
                    'details': response.text
                }, status=status.HTTP_400_BAD_REQUEST)

        except requests.exceptions.Timeout:
            return Response({'error': 'AI服务调用超时'}, status=status.HTTP_408_REQUEST_TIMEOUT)
        except requests.exceptions.RequestException as e:
            return Response({'error': f'AI服务调用失败: {str(e)}'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        except Exception as e:
            return Response({'error': f'未知错误: {str(e)}'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['post'])
    def extract_documentation(self, request):
        """使用AI提取API文档"""
        request_id = request.data.get('request_id')
        if not request_id:
            return Response({'error': '请提供请求ID'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            api_request = ApiRequest.objects.get(id=request_id)
        except ApiRequest.DoesNotExist:
            return Response({'error': '请求不存在'}, status=status.HTTP_404_NOT_FOUND)

        try:
            config = AIServiceConfig.objects.filter(
                role='doc_extractor',
                is_active=True
            ).first()

            if not config:
                return Response({'error': '未找到可用的API文档提取AI配置'}, status=status.HTTP_400_BAD_REQUEST)

            request_data = {
                'method': api_request.method,
                'url': api_request.url,
                'headers': api_request.headers,
                'params': api_request.params,
                'body': api_request.body,
                'description': api_request.description
            }

            headers = {
                'Authorization': f'Bearer {config.api_key}',
                'Content-Type': 'application/json'
            }

            prompt = f"""请根据以下API请求信息，生成详细的API文档：

请求方法: {request_data['method']}
请求URL: {request_data['url']}
请求头: {json.dumps(request_data['headers'], ensure_ascii=False)}
URL参数: {json.dumps(request_data['params'], ensure_ascii=False)}
请求体: {json.dumps(request_data['body'], ensure_ascii=False)}
描述: {request_data['description']}

请生成包含以下内容的API文档：
1. 接口概述
2. 请求参数说明（包括路径参数、查询参数、请求头、请求体）
3. 响应示例
4. 错误码说明

请以Markdown格式返回文档内容。"""

            ai_data = {
                'model': config.model_name,
                'messages': [{'role': 'user', 'content': prompt}],
                'max_tokens': config.max_tokens,
                'temperature': config.temperature
            }

            response = requests.post(
                f"{config.base_url}/chat/completions",
                headers=headers,
                json=ai_data,
                timeout=30
            )

            if response.status_code == 200:
                result = response.json()
                documentation = result['choices'][0]['message']['content']
                return Response({'documentation': documentation})
            else:
                return Response({
                    'error': f'AI服务调用失败: {response.status_code}',
                    'details': response.text
                }, status=status.HTTP_400_BAD_REQUEST)

        except requests.exceptions.Timeout:
            return Response({'error': 'AI服务调用超时'}, status=status.HTTP_408_REQUEST_TIMEOUT)
        except requests.exceptions.RequestException as e:
            return Response({'error': f'AI服务调用失败: {str(e)}'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        except Exception as e:
            return Response({'error': f'未知错误: {str(e)}'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
