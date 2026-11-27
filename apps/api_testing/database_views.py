"""Database connection API: list, save, delete and test a connection.

Signed-in users can read global connections, and superusers manage them.
Project owners manage local connections, which their project members can read. The
password is write-only and stored encrypted; changing the type, host, port or
username requires the caller to send it again, so a stored value cannot be
redirected to another server.

Kept in its own module so ``views.py`` does not grow further; the URL router
imports ``DatabaseConnectionViewSet`` from here.
"""

from rest_framework import serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from django.db import IntegrityError, transaction
from django.db.models import Q

from .database_service import (
    DB_TYPES,
    DEFAULT_PORTS,
    DatabaseStepError,
    resolve_connection_params,
    test_connection,
)
from .environment_resolver import EnvironmentResolver, environment_variables
from .models import ApiProject, DatabaseConnection, ScenarioStep
from .views import StandardPagination
from .operation_logger import log_operation

# Changing any of these makes a stored password a value for a different
# server, so the caller must resend it.
IDENTITY_FIELDS = ('db_type', 'host', 'port', 'username')


def _error(field, message):
    raise ValidationError({'errors': {field: [message]}})


def accessible_projects(user):
    return ApiProject.objects.filter(Q(owner=user) | Q(members=user)).distinct()


def can_access_project(user, project_id):
    return accessible_projects(user).filter(pk=project_id).exists()


def _require_project_owner(user, project):
    # Managing credentials is separate from using a connection in a step.
    if project.owner_id != user.pk:
        raise PermissionDenied('只有项目负责人可以配置项目级数据库连接')


class DatabaseConnectionSerializer(serializers.ModelSerializer):
    created_by = serializers.SerializerMethodField()
    project_name = serializers.CharField(source='project.name', read_only=True)
    has_password = serializers.BooleanField(read_only=True)
    # Write-only. Absent means "keep the stored value"; present (even empty)
    # replaces it. The ciphertext never leaves the server.
    password = serializers.CharField(write_only=True, required=False, allow_null=True, allow_blank=True, trim_whitespace=False)

    class Meta:
        model = DatabaseConnection
        fields = [
            'id', 'scope', 'project', 'project_name', 'name',
            'db_type', 'host', 'port', 'username', 'password', 'database',
            'has_password', 'created_by', 'created_at', 'updated_at',
        ]
        read_only_fields = ['created_at', 'updated_at', 'created_by', 'project_name']
        extra_kwargs = {'port': {'required': False}}

    def get_created_by(self, instance):
        from .serializers import UserSerializer

        return UserSerializer(instance.created_by).data if instance.created_by_id else None

    # -- validation --------------------------------------------------------
    def _scope(self):
        if self.instance is not None:
            return self.instance.scope
        return self.initial_data.get('scope')

    def _project(self):
        if self.instance is not None:
            return self.instance.project_id
        value = self.initial_data.get('project')
        return value if value not in (None, '') else None

    def validate_name(self, value):
        name = (value or '').strip()
        if not name:
            _error('name', '连接名称不能为空')
        duplicate = DatabaseConnection.objects.filter(name=name).exclude(
            pk=self.instance.pk if self.instance else None)
        project = self._project()
        if self._scope() == 'LOCAL' and project:
            duplicate = duplicate.filter(scope='LOCAL', project_id=project)
        else:
            duplicate = duplicate.filter(scope='GLOBAL')
        if duplicate.exists():
            _error('name', '同一范围内已存在同名连接')
        return name

    def validate_db_type(self, value):
        if value not in DB_TYPES:
            _error('db_type', '数据库类型必须是 mysql 或 postgresql')
        return value

    def validate_port(self, value):
        if value is not None and not 1 <= value <= 65535:
            _error('port', '端口必须是 1..65535 的整数')
        return value

    def validate(self, attrs):
        request = self.context.get('request')
        user = getattr(request, 'user', None)
        instance = self.instance
        scope = attrs.get('scope', instance.scope if instance else None)
        if scope not in ('GLOBAL', 'LOCAL'):
            _error('scope', '作用域必须是 GLOBAL 或 LOCAL')

        if instance is not None:
            # Steps reference the row by id; moving it would repoint them.
            if 'scope' in attrs and attrs['scope'] != instance.scope:
                _error('scope', '作用域创建后不可修改')
            if 'project' in attrs and attrs.get('project') != instance.project:
                _error('project', '关联项目创建后不可修改')

        if scope == 'GLOBAL':
            if not user or not user.is_superuser:
                raise PermissionDenied('只有超级管理员可以管理全局数据库连接')
            if any(char in attrs.get('host', '') for char in '{}'):
                _error('host', '全局数据库地址必须使用固定值')
            if attrs.get('project') is not None:
                _error('project', '全局连接不能关联项目')
            attrs['project'] = None
        else:
            project = attrs.get('project', instance.project if instance else None)
            if project is None:
                _error('project', '项目级连接必须关联项目')
            _require_project_owner(user, project)
            attrs['project'] = project

        # A missing or blank port takes the engine default; it never carries a
        # variable, so the stored value is always a plain number.
        if attrs.get('port') in (None, ''):
            if instance is None or 'port' in attrs:
                attrs['port'] = DEFAULT_PORTS[attrs.get('db_type', instance.db_type if instance else None)]
            else:
                attrs.pop('port', None)

        if instance is not None and attrs.get('password') is None:
            changed = [
                key for key in IDENTITY_FIELDS
                if key in attrs and str(attrs[key]) != str(getattr(instance, key))
            ]
            if changed:
                _error('password', '修改数据库类型、地址、端口或用户名时必须重新填写密码')
        return attrs

    def create(self, validated_data):
        raw = validated_data.pop('password', None)
        connection = DatabaseConnection(
            created_by=self.context['request'].user, **validated_data)
        connection.set_password(raw)
        self._save_connection(connection)
        return connection

    def update(self, instance, validated_data):
        if 'password' in validated_data:
            raw = validated_data.pop('password')
        else:
            raw = None
        for key, value in validated_data.items():
            setattr(instance, key, value)
        if raw is not None:
            # An explicitly submitted value always wins, including an empty one.
            instance.set_password(raw)
        self._save_connection(instance)
        return instance

    def _save_connection(self, connection):
        # Convert a concurrent duplicate to the same field error as validation.
        try:
            with transaction.atomic():
                connection.save()
        except IntegrityError:
            matching = DatabaseConnection.objects.filter(
                scope=connection.scope, project_id=connection.project_id, name=connection.name,
            ).exclude(pk=connection.pk)
            if matching.exists():
                _error('name', '同一范围内已存在同名连接')
            raise


class TestConnectionSerializer(serializers.Serializer):
    id = serializers.IntegerField(required=False)
    project = serializers.IntegerField(required=False)
    db_type = serializers.CharField()
    host = serializers.CharField()
    port = serializers.IntegerField(required=False, allow_null=True)
    username = serializers.CharField(required=False, allow_blank=True, default='')
    password = serializers.CharField(required=False, allow_null=True, allow_blank=True, trim_whitespace=False, default=None)
    database = serializers.CharField(required=False, allow_blank=True, default='')
    environment_id = serializers.IntegerField(required=False, allow_null=True)

    def validate_db_type(self, value):
        if value not in DB_TYPES:
            _error('db_type', '数据库类型必须是 mysql 或 postgresql')
        return value

    def validate_port(self, value):
        if value is not None and not 1 <= value <= 65535:
            _error('port', '端口必须是 1..65535 的整数')
        return value


def _draft_value(draft, key):
    value = draft.get(key)
    if key == 'port':
        return value if value not in (None, '') else DEFAULT_PORTS[draft['db_type']]
    return value or ''


class DatabaseConnectionViewSet(viewsets.ModelViewSet):
    serializer_class = DatabaseConnectionSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = StandardPagination

    def get_queryset(self):
        user = self.request.user
        visible = Q(scope='GLOBAL') | Q(scope='LOCAL', project__in=accessible_projects(user))
        return DatabaseConnection.objects.filter(visible).select_related('project', 'created_by')

    def filter_queryset(self, queryset):
        params = self.request.query_params
        scope = params.get('scope')
        if scope in ('GLOBAL', 'LOCAL'):
            queryset = queryset.filter(scope=scope)
        project = params.get('project')
        if project is not None:
            # A project filter never widens visibility to global rows.
            queryset = queryset.filter(scope='LOCAL', project_id=self._accessible_project_id(project))
        for_project = params.get('for_project')
        if for_project is not None:
            # The editor asks "what may I use for this project"; answering for a
            # project the caller cannot access would imply a permission it does
            # not have, so the query is rejected instead of silently narrowed.
            for_project = self._accessible_project_id(for_project)
            queryset = queryset.filter(
                Q(scope='GLOBAL') | Q(scope='LOCAL', project_id=for_project))
        return queryset.order_by('-created_at')

    def _accessible_project_id(self, value):
        try:
            project_id = int(value)
        except (TypeError, ValueError):
            raise ValidationError('项目 ID 必须为整数')
        if not can_access_project(self.request.user, project_id):
            raise PermissionDenied('没有该项目的访问权限')
        return project_id

    def _log(self, operation_type, instance):
        log_operation(
            operation_type=operation_type,
            resource_type='database_connection',
            resource_id=instance.id,
            resource_name=instance.name,
            user=self.request.user,
        )

    def perform_create(self, serializer):
        self._log('create', serializer.save())

    def perform_update(self, serializer):
        self._log('edit', serializer.save())

    def perform_destroy(self, instance):
        # A visible global connection is writable only by a superuser.
        if instance.scope == 'GLOBAL' and not self.request.user.is_superuser:
            raise PermissionDenied('只有超级管理员可以管理全局数据库连接')
        if instance.scope == 'LOCAL':
            _require_project_owner(self.request.user, instance.project)
        visible, hidden = self._references(instance)
        if visible or hidden:
            raise ValidationError({'errors': {'id': [self._reference_message(visible, hidden)]}})
        self._log('delete', instance)
        instance.delete()

    def _references(self, instance):
        """Return ``(accessible scenario names, hidden reference count)``."""
        steps = ScenarioStep.objects.filter(
            source_type='database_connection', source_id=str(instance.pk),
        ).select_related('scenario_case')
        visible = sorted({
            step.scenario_case.name for step in steps
            if can_access_project(self.request.user, step.scenario_case.project_id)
        })
        hidden = sum(
            1 for step in steps
            if not can_access_project(self.request.user, step.scenario_case.project_id))
        return visible, hidden

    @staticmethod
    def _reference_message(visible, hidden):
        parts = []
        if visible:
            parts.append('被以下场景引用：' + '、'.join(visible))
        if hidden:
            parts.append(f'另有 {hidden} 处引用不可见')
        return '连接仍被步骤引用，无法删除；' + '；'.join(parts)

    @action(detail=False, methods=['post'])
    def test(self, request):
        """Connect with the submitted values; no row is written."""
        serializer = TestConnectionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        project_id = data.get('project')
        if project_id is not None:
            project = ApiProject.objects.filter(pk=project_id, owner=request.user).first()
            if project is None:
                raise PermissionDenied('只有项目负责人可以配置项目级数据库连接')
        elif not request.user.is_superuser:
            raise PermissionDenied('只有超级管理员可以测试全局数据库连接')

        saved = None
        if data.get('id') is not None:
            saved = self.get_queryset().filter(pk=data['id'], project_id=project_id).first()
            if saved is None:
                _error('id', '数据库连接不存在或无权限')

        environment = None
        if project_id is not None and data.get('environment_id') is not None:
            environment = EnvironmentResolver.resolve(
                data['environment_id'], user=request.user, project_id=project_id,
                require_base_url=False)
        variables = environment_variables(environment)

        draft = {
            'scope': 'GLOBAL' if project_id is None else 'LOCAL',
            'db_type': data['db_type'], 'host': data['host'], 'port': data.get('port'),
            'username': data.get('username') or '', 'database': data.get('database') or '',
        }
        raw = data.get('password')
        if raw is None and saved is not None:
            # Reuse the stored value only while the target is unchanged.
            if not all(str(_draft_value(draft, key)) == str(getattr(saved, key))
                       for key in IDENTITY_FIELDS):
                _error('password', '修改数据库类型、地址、端口或用户名时必须重新填写密码')
            # A stored value that cannot be decrypted has no plaintext to
            # send; the caller must enter it again.
            raw = saved.decrypt_password()
            if raw is None:
                _error('password', '密码无法解密，请重新填写')
        elif raw is None:
            raw = ''

        if project_id is not None and '{' in data['host'] and data.get('environment_id') is None:
            _error('environment_id', '连接参数含变量时必须指定环境')

        try:
            params = resolve_connection_params({**draft, 'password': raw}, variables)
        except DatabaseStepError as exc:
            _error('host', str(exc))
        return Response(test_connection(params), status=status.HTTP_200_OK)
