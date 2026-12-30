from rest_framework import serializers
from django.db import transaction
from django.contrib.auth import get_user_model
from django.utils import timezone
from datetime import datetime

from .request_spec import (
    REQUEST_FIELDS, normalize_request, request_from_model,
    validate_base_url, validate_extra_base_urls,
)
from .task_notifications import save_task_notification_settings
from .permissions import (
    check_collection_ownership, check_request_ownership, check_scenario_ownership,
    check_scheduled_task_configuration, locked_ownership_write, require_notification_task_management,
)


class NullableDateField(serializers.DateField):
    """允许空字符串的日期字段"""
    def to_internal_value(self, value):
        # 如果是空字符串，返回 None
        if value == '' or value is None:
            return None
        # 否则使用父类的正常处理
        return super().to_internal_value(value)
from .models import (
    ApiProject, ApiCollection, ApiRequest, Environment,
    RequestHistory, ScenarioCase, ScenarioCaseFolder, TestExecution,
    ScheduledTask, TaskExecutionLog, NotificationLog,
    TaskNotificationSetting, OperationLog, AIServiceConfig,
    TestSuite, TestSuiteItem, StepExecution, ApiSuiteExecution,
)

User = get_user_model()


class UserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ['id', 'username', 'email', 'first_name', 'last_name']


class ApiProjectSerializer(serializers.ModelSerializer):
    owner = UserSerializer(read_only=True)
    members = UserSerializer(many=True, read_only=True)
    member_ids = serializers.ListField(child=serializers.IntegerField(), write_only=True, required=False)
    workspace_project_id = serializers.IntegerField(read_only=True, allow_null=True)
    start_date = NullableDateField(required=False, allow_null=True)
    end_date = NullableDateField(required=False, allow_null=True)

    class Meta:
        model = ApiProject
        fields = [
            'id', 'name', 'description', 'project_type', 'status',
            'owner', 'members', 'member_ids', 'start_date', 'end_date',
            'workspace_project_id', 'created_at', 'updated_at'
        ]
        read_only_fields = ['created_at', 'updated_at', 'workspace_project', 'is_deleted', 'deleted_at', 'deleted_by']

    def validate(self, attrs):
        # 将空字符串转换为 None
        if 'start_date' in attrs and attrs['start_date'] == '':
            attrs['start_date'] = None
        if 'end_date' in attrs and attrs['end_date'] == '':
            attrs['end_date'] = None
        return attrs

    def create(self, validated_data):
        member_ids = validated_data.pop('member_ids', [])
        validated_data['owner'] = self.context['request'].user
        project = super().create(validated_data)

        if member_ids:
            members = User.objects.filter(id__in=member_ids)
            project.members.set(members)

        return project

    def update(self, instance, validated_data):
        member_ids = validated_data.pop('member_ids', None)
        project = super().update(instance, validated_data)

        if member_ids is not None:
            members = User.objects.filter(id__in=member_ids)
            project.members.set(members)

        return project


class OwnershipWriteMixin:
    """Revalidate ownership before persistence; views record operation summaries."""

    def create(self, validated_data):
        with locked_ownership_write(None, validated_data):
            data = self.validate(dict(validated_data))
            return super().create(data)

    def update(self, instance, validated_data):
        with locked_ownership_write(instance, validated_data) as locked:
            self.instance = locked
            data = self.validate(dict(validated_data))
            return super().update(locked, data)


class ApiCollectionSerializer(OwnershipWriteMixin, serializers.ModelSerializer):
    children = serializers.SerializerMethodField()

    class Meta:
        model = ApiCollection
        fields = [
            'id', 'name', 'description', 'project', 'parent',
            'order', 'children', 'created_at', 'updated_at'
        ]
        read_only_fields = ['created_at', 'updated_at']

    def get_children(self, obj):
        children = obj.children.all()
        return ApiCollectionSerializer(children, many=True).data

    def validate(self, attrs):
        check_collection_ownership(self.context['request'].user, self.instance, attrs)
        return attrs


class ApiCollectionTreeSerializer(serializers.ModelSerializer):
    class Meta:
        model = ApiCollection
        fields = ['id', 'name', 'project', 'parent', 'order']


class StrictStringField(serializers.CharField):
    """Reject numbers and other non-string inputs instead of coercing them."""

    def to_internal_value(self, data):
        if not isinstance(data, str):
            raise serializers.ValidationError('必须是字符串')
        return super().to_internal_value(data)


class ApiRequestSerializer(OwnershipWriteMixin, serializers.ModelSerializer):
    project = serializers.PrimaryKeyRelatedField(queryset=ApiProject.objects.all(),
                                                write_only=True, required=False, allow_null=True)
    created_by = UserSerializer(read_only=True)
    url = StrictStringField(allow_blank=True, trim_whitespace=False)
    method = StrictStringField(required=False)
    request_type = StrictStringField(required=False)
    scripts = serializers.JSONField(required=False)
    collection = serializers.PrimaryKeyRelatedField(
        queryset=ApiCollection.objects.all(),
        required=False,
        allow_null=True
    )

    class Meta:
        model = ApiRequest
        fields = [
            'id', 'name', 'description', 'request_type', 'method', 'url',
            'headers', 'params', 'path_params', 'body', 'auth', 'scripts', 'settings', 'script_language',
            'assertions', 'extractors', 'collection', 'project', 'order', 'created_by',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['created_at', 'updated_at']

    def is_valid(self, *, raise_exception=False):
        """Keep one error envelope for field and DTO validation failures."""
        valid = super().is_valid(raise_exception=False)
        if not valid and self._errors and 'errors' not in self._errors:
            self._errors = {'errors': dict(self._errors)}
        if not valid and raise_exception:
            raise serializers.ValidationError(self._errors)
        return valid

    def validate(self, attrs):
        overrides = {field: attrs[field] for field in REQUEST_FIELDS if field in attrs}
        dto = request_from_model(self.instance, overrides) if self.instance else normalize_request(overrides)
        check_request_ownership(self.context['request'].user, self.instance, attrs)
        collection = attrs.get('collection', self.instance.collection if self.instance else None)
        if collection:
            # 挂在目录下时，归属项目与目录保持一致（显式提交的不一致已在权限校验中拒绝）。
            attrs.setdefault('project', collection.project)
        elif self.instance and 'project' not in attrs:
            attrs['project'] = self.instance.project
        for field in REQUEST_FIELDS:
            if not self.instance or field in attrs:
                attrs[field] = dto[field]
        return attrs

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data.update(request_from_model(instance))
        return data

    def create(self, validated_data):
        validated_data['created_by'] = self.context['request'].user

        # 根据集合所属项目的类型设置接口类型
        collection = validated_data.get('collection')
        if collection and collection.project:
            if collection.project.project_type == 'WEBSOCKET':
                validated_data['request_type'] = 'WEBSOCKET'
            else:
                validated_data['request_type'] = 'HTTP'

        return super().create(validated_data)


class ApiRequestTreeSerializer(serializers.ModelSerializer):
    class Meta:
        model = ApiRequest
        fields = ['id', 'name', 'request_type', 'method', 'url', 'collection', 'order']


class EnvironmentSerializer(serializers.ModelSerializer):
    created_by = UserSerializer(read_only=True)
    base_url = serializers.CharField(required=False, allow_blank=True, trim_whitespace=False)
    extra_base_urls = serializers.JSONField(required=False)
    project = serializers.PrimaryKeyRelatedField(
        queryset=ApiProject.objects.all(),
        required=False,
        allow_null=True
    )
    project_name = serializers.CharField(source='project.name', read_only=True)

    class Meta:
        model = Environment
        fields = [
            'id', 'name', 'scope', 'project', 'project_name', 'base_url', 'extra_base_urls',
            'variables', 'is_active', 'created_by', 'created_at', 'updated_at'
        ]
        read_only_fields = ['created_at', 'updated_at', 'created_by', 'project_name']

    def validate(self, attrs):
        scope = attrs.get('scope', getattr(self.instance, 'scope', None))
        project = attrs.get('project', getattr(self.instance, 'project', None))
        if scope == 'GLOBAL':
            attrs['project'] = None
        elif scope == 'LOCAL' and not project:
            raise serializers.ValidationError({'errors': {'project': ['局部环境变量必须关联项目']}})
        validate_base_url(attrs.get('base_url', getattr(self.instance, 'base_url', '')),
                          require_base_url=False)
        # A half-submitted update still has to be checked against the other half
        # that stays in the database, so both sides come from the same merge.
        variables = attrs.get('variables', getattr(self.instance, 'variables', None))
        extra = attrs.get('extra_base_urls', getattr(self.instance, 'extra_base_urls', None))
        validate_extra_base_urls(extra, variables=variables)
        return attrs

    def to_representation(self, instance):
        data = super().to_representation(instance)
        return data

    def create(self, validated_data):
        validated_data['created_by'] = self.context['request'].user
        return super().create(validated_data)


class RequestHistorySerializer(serializers.ModelSerializer):
    request = ApiRequestSerializer(read_only=True)
    environment = EnvironmentSerializer(read_only=True)
    executed_by = UserSerializer(read_only=True)
    scheduled_task_name = serializers.CharField(source='scheduled_task.name', read_only=True, allow_null=True)
    can_delete = serializers.SerializerMethodField()

    class Meta:
        model = RequestHistory
        fields = [
            'id', 'request', 'environment', 'request_data', 'response_data',
            'status_code', 'response_time', 'error_message', 'assertions_results',
            'execution_details',
            'scheduled_task', 'scheduled_task_name',
            'executed_by', 'executed_at', 'can_delete',
        ]

    def get_can_delete(self, obj):
        # 个人请求历史可查看，删除权限仍沿用项目范围。
        return obj.request.project_id is not None


class ScenarioCaseFolderSerializer(serializers.ModelSerializer):
    parent = serializers.PrimaryKeyRelatedField(
        queryset=ScenarioCaseFolder.objects.all(), required=False, allow_null=True
    )

    class Meta:
        model = ScenarioCaseFolder
        fields = ['id', 'project', 'parent', 'name', 'order', 'created_at', 'updated_at']
        read_only_fields = ['created_at', 'updated_at', 'order']

    def validate(self, attrs):
        project = attrs.get('project', getattr(self.instance, 'project', None))
        parent = attrs.get('parent', getattr(self.instance, 'parent', None))
        if parent and parent.project_id != project.id:
            raise serializers.ValidationError({'parent': '父文件夹必须属于同一项目'})
        if self.instance and parent:
            ancestor = parent
            while ancestor:
                if ancestor.pk == self.instance.pk:
                    raise serializers.ValidationError({'parent': '不能将文件夹移动到自身子目录中'})
                ancestor = ancestor.parent
        return attrs

    def validate_name(self, value):
        name = value.strip()
        if not name or '/' in name or '\\' in name:
            raise serializers.ValidationError('文件夹名称不能为空且不能包含路径分隔符')
        return name


class ScenarioCaseFolderTreeSerializer(serializers.ModelSerializer):
    """场景树使用的轻量文件夹字段，避免加载无关的时间字段。"""

    class Meta:
        model = ScenarioCaseFolder
        fields = ['id', 'project', 'parent', 'name', 'order']


class ScenarioCaseSerializer(OwnershipWriteMixin, serializers.ModelSerializer):
    created_by = UserSerializer(read_only=True)
    # 维护人编辑使用独立的写入字段，保持响应中的 created_by 继续返回用户详情对象。
    created_by_id = serializers.PrimaryKeyRelatedField(
        source='created_by', queryset=User.objects.all(), write_only=True, required=False,
    )

    class Meta:
        model = ScenarioCase
        fields = [
            'id', 'name', 'description', 'folder', 'project', 'environment', 'order',
            'created_by', 'created_by_id', 'created_at', 'updated_at'
        ]
        read_only_fields = ['created_at', 'updated_at', 'order']

    def create(self, validated_data):
        validated_data['created_by'] = self.context['request'].user
        return super().create(validated_data)

    def validate(self, attrs):
        check_scenario_ownership(self.context['request'].user, self.instance, attrs)
        project = attrs.get('project', self.instance.project if self.instance else None)
        maintainer = attrs.get('created_by')
        if maintainer and project and not (
            project.owner_id == maintainer.pk or project.members.filter(pk=maintainer.pk).exists()
        ):
            raise serializers.ValidationError({'created_by_id': '维护人必须是项目负责人或成员'})
        return attrs


class ScenarioCaseDetailSerializer(ScenarioCaseSerializer):
    """场景详情返回可访问的功能用例，列表和写入接口保持轻量。"""

    linked_test_cases = serializers.SerializerMethodField()
    workspace_project_id = serializers.IntegerField(source='project.workspace_project_id', read_only=True)
    project_name = serializers.CharField(source='project.name', read_only=True)

    class Meta(ScenarioCaseSerializer.Meta):
        fields = [*ScenarioCaseSerializer.Meta.fields, 'workspace_project_id', 'project_name', 'linked_test_cases']

    def get_linked_test_cases(self, obj):
        from django.db.models import Q
        from apps.projects.models import Project
        from apps.testcases.models import TestCase, TestCaseAutomationLink
        from apps.testcases.serializers import TestCaseListSerializer

        workspace_id = obj.project.workspace_project_id
        if not workspace_id:
            return []

        # 关联必须属于同一统一项目且用户可访问，避免历史残留关联泄露其他项目用例。
        user = self.context['request'].user
        accessible_projects = Project.objects.filter(Q(owner=user) | Q(members=user))
        cases = TestCase.objects.filter(
            project_id=workspace_id,
            project__in=accessible_projects,
            automation_links__case_type='api_scenario_case',
            automation_links__object_id=obj.pk,
        ).select_related('project', 'author', 'assignee', 'module').prefetch_related(
            'step_details', 'versions'
        ).order_by('id')
        serialized = TestCaseListSerializer(cases, many=True, context=self.context).data
        link_ids = dict(TestCaseAutomationLink.objects.filter(
            test_case_id__in=[case.id for case in cases],
            case_type='api_scenario_case',
            object_id=obj.pk,
        ).values_list('test_case_id', 'id'))
        for item in serialized:
            item['automation_link_id'] = link_ids.get(item['id'])
        return serialized


class ScenarioCaseTreeSerializer(serializers.ModelSerializer):
    """场景树使用的轻量场景字段，维护人仅返回用户 ID 供树筛选。"""

    class Meta:
        model = ScenarioCase
        fields = ['id', 'name', 'folder', 'project', 'environment', 'order', 'created_by']


class TestSuiteSerializer(serializers.ModelSerializer):
    created_by = UserSerializer(read_only=True)
    scenario_cases = serializers.SerializerMethodField()
    scenario_case_ids = serializers.ListField(child=serializers.IntegerField(), write_only=True, required=False)
    # 测试套件执行必须绑定明确的环境，避免执行时依赖隐式环境回退。
    environment = serializers.PrimaryKeyRelatedField(
        queryset=Environment.objects.all(),
        required=True,
        allow_null=False,
    )
    environment_name = serializers.CharField(source='environment.name', read_only=True, allow_null=True)

    class Meta:
        model = TestSuite
        fields = ['id', 'name', 'description', 'project', 'environment', 'environment_name', 'scenario_cases',
                  'scenario_case_ids', 'created_by', 'created_at', 'updated_at']
        read_only_fields = ['created_at', 'updated_at']

    def get_scenario_cases(self, obj):
        if 'testsuiteitem_set' in getattr(obj, '_prefetched_objects_cache', {}):
            items = obj.testsuiteitem_set.all()
        else:
            items = obj.testsuiteitem_set.select_related('scenario_case', 'scenario_case__created_by').order_by('order')
        scenarios = [item.scenario_case for item in items]
        return ScenarioCaseSerializer(scenarios, many=True, context=self.context).data

    def create(self, validated_data):
        scenario_case_ids = validated_data.pop('scenario_case_ids', [])
        validated_data['created_by'] = self.context['request'].user
        test_suite = super().create(validated_data)
        for i, scenario_case_id in enumerate(scenario_case_ids):
            TestSuiteItem.objects.create(test_suite=test_suite, scenario_case_id=scenario_case_id, order=i)
        return test_suite

    def validate(self, attrs):
        project = attrs.get('project', getattr(self.instance, 'project', None))
        environment = attrs.get('environment', getattr(self.instance, 'environment', None))
        if environment is None:
            raise serializers.ValidationError({'environment': '测试套件必须选择执行环境'})
        if environment.scope == 'LOCAL' and project and environment.project_id != project.id:
            raise serializers.ValidationError({'environment': '局部环境必须属于当前测试套件项目'})
        return attrs

    def update(self, instance, validated_data):
        scenario_case_ids = validated_data.pop('scenario_case_ids', None)
        test_suite = super().update(instance, validated_data)
        if scenario_case_ids is not None:
            test_suite.testsuiteitem_set.all().delete()
            for i, scenario_case_id in enumerate(scenario_case_ids):
                TestSuiteItem.objects.create(test_suite=test_suite, scenario_case_id=scenario_case_id, order=i)
        return test_suite


class TestExecutionSerializer(serializers.ModelSerializer):
    """场景执行摘要序列化器；步骤明细通过 ``/steps/`` 获取。"""

    scenario_case = ScenarioCaseSerializer(read_only=True)
    executed_by = UserSerializer(read_only=True)
    scheduled_task_name = serializers.CharField(source='scheduled_task.name', read_only=True, allow_null=True)

    class Meta:
        model = TestExecution
        fields = [
            'id', 'scenario_case', 'scheduled_task', 'scheduled_task_name', 'status', 'conclusion', 'start_time', 'end_time',
            'heartbeat_at', 'cancel_requested', 'environment_snapshot',
            'total_requests', 'passed_requests', 'failed_requests', 'skipped_steps',
            'results', 'executed_by', 'created_at'
        ]

    def to_representation(self, instance):
        data = super().to_representation(instance)
        # 添加项目名称信息
        if instance.scenario_case and instance.scenario_case.project:
            data['project_name'] = instance.scenario_case.project.name
            data['scenario_case_name'] = instance.scenario_case.name
        return data


class ApiSuiteExecutionSerializer(serializers.ModelSerializer):
    """套件执行摘要；列表不展开场景及其步骤、请求和响应。"""

    test_suite_name = serializers.CharField(source='test_suite.name', read_only=True)
    test_suite_description = serializers.CharField(source='test_suite.description', read_only=True)
    environment_name = serializers.CharField(source='test_suite.environment.name', read_only=True)
    project_name = serializers.CharField(source='test_suite.project.name', read_only=True)
    executed_by_name = serializers.CharField(source='executed_by.username', read_only=True)
    duration = serializers.ReadOnlyField()
    scheduled_task_name = serializers.CharField(source='scheduled_task.name', read_only=True, allow_null=True)

    class Meta:
        model = ApiSuiteExecution
        fields = [
            'id', 'test_suite', 'scheduled_task', 'scheduled_task_name', 'test_suite_name', 'test_suite_description',
            'environment_name', 'project_name', 'status',
            'start_time', 'end_time', 'duration', 'total_scenarios',
            'passed_scenarios', 'failed_scenarios', 'results', 'error_message',
            'executed_by', 'executed_by_name', 'created_at',
        ]


class ApiSuiteScenarioResultSerializer(serializers.ModelSerializer):
    """报告首屏的场景摘要，步骤明细沿用执行记录的 /steps/ 接口。"""

    scenario_case_name = serializers.CharField(source='scenario_case.name', read_only=True)
    scenario_case_id = serializers.IntegerField(read_only=True)

    class Meta:
        model = TestExecution
        fields = [
            'id', 'scenario_case_id', 'scenario_case_name', 'status', 'conclusion',
            'start_time', 'end_time', 'total_requests', 'passed_requests',
            'failed_requests', 'skipped_steps', 'created_at',
        ]


class ApiSuiteExecutionReportSerializer(ApiSuiteExecutionSerializer):
    """详情只批量读取场景摘要，不预取步骤或嵌套场景定义。"""

    scenario_results = serializers.SerializerMethodField()

    class Meta(ApiSuiteExecutionSerializer.Meta):
        fields = [*ApiSuiteExecutionSerializer.Meta.fields, 'scenario_results']

    def get_scenario_results(self, instance):
        items = [item for item in (instance.results or []) if isinstance(item, dict)]
        execution_ids = [
            item['execution_id'] for item in items if item.get('execution_id')
        ]
        # 执行 ID 来自历史 JSON，仅允许读取本套件项目下的记录；显式选列避开大 JSON。
        executions = TestExecution.objects.filter(
            id__in=execution_ids, scenario_case__project_id=instance.test_suite.project_id,
        ).select_related('scenario_case').only(
            'id', 'scenario_case_id', 'scenario_case__name', 'status', 'conclusion',
            'start_time', 'end_time', 'total_requests', 'passed_requests',
            'failed_requests', 'skipped_steps', 'created_at',
        )
        execution_map = {
            str(data['id']): data
            for data in ApiSuiteScenarioResultSerializer(executions, many=True).data
        }
        scenario_results = []
        for item in items:
            data = execution_map.get(str(item.get('execution_id')))
            if data is None:
                # 已删除或未生成执行记录时保留套件快照，不发起无效的明细请求。
                data = {
                    'id': item.get('execution_id'),
                    'scenario_case_id': item.get('scenario_case_id'),
                    'scenario_case_name': item.get('scenario_case_name') or item.get('name', ''),
                    'status': item.get('status'),
                    'passed_requests': item.get('passed', 0),
                    'failed_requests': item.get('failed', 0),
                    'total_requests': item.get('total', 0),
                    'skipped_steps': 0,
                    'detail_available': False,
                }
            else:
                data = {**data, 'detail_available': True}
            # 保留套件本次执行的场景结论，避免单次执行记录与套件汇总状态不一致时误显示为通过。
            data['suite_status'] = item.get('status')
            data['error'] = item.get('error') or ''
            scenario_results.append(data)
        return scenario_results


class StepExecutionSerializer(serializers.ModelSerializer):
    """One step instance; identity is snapshotted so deleted steps stay readable."""

    class Meta:
        model = StepExecution
        fields = [
            'id', 'execution', 'step_id_snapshot', 'name_snapshot', 'type_snapshot',
            'invocation_id', 'parent_invocation_id', 'iteration_path', 'sequence',
            'status', 'request_data', 'response_data', 'assertion_results',
            'extraction_results', 'logs', 'started_at', 'finished_at', 'error', 'output',
        ]
        read_only_fields = fields


class StepExecutionSummarySerializer(serializers.ModelSerializer):
    """Lightweight step row used by execution trees before a detail is opened."""

    summary = serializers.SerializerMethodField()

    class Meta:
        model = StepExecution
        fields = [
            'id', 'execution', 'step_id_snapshot', 'name_snapshot', 'type_snapshot',
            'invocation_id', 'parent_invocation_id', 'iteration_path', 'sequence',
            'status', 'started_at', 'finished_at', 'error', 'summary',
        ]
        read_only_fields = fields

    def get_summary(self, instance):
        """Return only the fields needed to render a step row.

        The complete request, response, logs, and loop items remain available
        through the step detail endpoint. This keeps the tree response small
        while still showing the same method, loop, and condition summaries as
        the scenario editor.
        """
        request_data = instance.request_data if isinstance(instance.request_data, dict) else {}
        output = instance.output if isinstance(instance.output, dict) else {}
        step_type = instance.type_snapshot

        if step_type == 'http':
            return {
                'method': request_data.get('method') or '',
                'url': request_data.get('url') or '',
            }
        if step_type in ('condition', 'break_if'):
            return {
                key: output.get(key)
                for key in ('left', 'operator', 'right', 'right_type')
            }
        if step_type == 'foreach':
            return {
                key: output.get(key)
                for key in (
                    'array_expression', 'item_count', 'iterations',
                    'completed_iterations', 'break_iteration',
                )
            }
        if step_type == 'for':
            return {
                key: output.get(key)
                for key in ('count', 'iterations', 'completed_iterations', 'break_iteration')
            }
        if step_type == 'wait':
            return {'duration_ms': output.get('duration_ms')}
        if step_type == 'database':
            connection = request_data.get('connection')
            connection = connection if isinstance(connection, dict) else {}
            return {
                'connection_name': connection.get('name') or '',
                'sql': str(request_data.get('sql') or '').split('\n', 1)[0],
                'row_count': output.get('row_count'),
                'total_row_count': output.get('total_row_count'),
                'affected_rows': output.get('affected_rows'),
            }
        if step_type == 'script':
            code = str(request_data.get('code') or '')
            return {
                'language': request_data.get('language') or '',
                'code_preview': next((line.strip() for line in code.splitlines() if line.strip()), ''),
            }
        return {}


class ScheduledTaskSerializer(serializers.ModelSerializer):
    """定时任务序列化器"""
    created_by = UserSerializer(read_only=True)
    can_manage = serializers.BooleanField(read_only=True, default=True)
    test_suite = serializers.PrimaryKeyRelatedField(queryset=TestSuite.objects.all(), required=False)
    test_suite_name = serializers.CharField(source='test_suite.name', read_only=True)
    api_requests = serializers.ListField(child=serializers.IntegerField(), required=False)
    api_request_names = serializers.SerializerMethodField()
    scenario_cases = serializers.ListField(child=serializers.IntegerField(), required=False)
    scenario_case_names = serializers.SerializerMethodField()
    environment_name = serializers.CharField(source='environment.name', read_only=True)
    created_by_name = serializers.CharField(source='created_by.username', read_only=True)
    notification_type = serializers.SerializerMethodField(read_only=True)
    notification_type_display = serializers.SerializerMethodField()
    notification_type_input = serializers.CharField(write_only=True, required=False, default='email')

    class Meta:
        model = ScheduledTask
        fields = [
            'id', 'name', 'description', 'task_type', 'trigger_type',
            'cron_expression', 'interval_seconds', 'execute_at',
            'test_suite', 'test_suite_name', 'api_requests', 'api_request_names',
            'scenario_cases', 'scenario_case_names',
            'environment', 'environment_name', 'status', 'last_run_time',
            'next_run_time', 'total_runs', 'successful_runs', 'failed_runs',
            'last_result', 'error_message', 'notify_on_success', 'notify_on_failure',
            'notify_emails', 'notification_type', 'notification_type_display', 'notification_type_input', 'created_by', 'created_by_name',
            'created_at', 'updated_at', 'can_manage',
        ]
        read_only_fields = [
            'last_run_time', 'next_run_time', 'total_runs', 'successful_runs',
            'failed_runs', 'last_result', 'error_message', 'created_at', 'updated_at'
        ]

    def get_notification_type_display(self, obj):
        """获取通知类型显示"""
        try:
            notification_setting = obj.notification_settings.first()
            # 未开启成功/失败通知时，通知类型只是表单默认值，不应在列表中展示。
            if (
                notification_setting
                and notification_setting.is_enabled
                and (obj.notify_on_success or obj.notify_on_failure)
            ):
                return notification_setting.get_notification_type_display()
        except:
            pass
        return "-"

    def get_notification_type(self, obj):
        """获取通知类型原始值"""
        try:
            notification_setting = obj.notification_settings.first()
            # 只有实际启用通知时才返回类型，避免禁用通知的历史设置污染列表展示。
            if (
                notification_setting
                and notification_setting.is_enabled
                and (obj.notify_on_success or obj.notify_on_failure)
            ):
                return notification_setting.notification_type
        except:
            pass
        return None

    def validate(self, attrs):
        """验证定时任务配置"""
        trigger_type = attrs.get('trigger_type')

        if trigger_type == 'CRON':
            if not attrs.get('cron_expression'):
                raise serializers.ValidationError("Cron表达式不能为空")
            # 这里可以添加Cron表达式的格式验证

        elif trigger_type == 'INTERVAL':
            if not attrs.get('interval_seconds'):
                raise serializers.ValidationError("间隔秒数不能为空")
            if attrs['interval_seconds'] < 60:
                raise serializers.ValidationError("间隔秒数不能小于60秒")

        elif trigger_type == 'ONCE':
            if not attrs.get('execute_at'):
                raise serializers.ValidationError("执行时间不能为空")
            if attrs['execute_at'] <= timezone.now():
                raise serializers.ValidationError("执行时间必须大于当前时间")

        # 执行环境必须明确选择，编辑时也不能把已有环境清空。
        environment = attrs.get('environment', getattr(self.instance, 'environment', None))
        if environment is None:
            raise serializers.ValidationError({'environment': '执行环境不能为空'})

        # 验证任务类型配置
        task_type = attrs.get('task_type', getattr(self.instance, 'task_type', None))
        if task_type == 'TEST_SUITE' and not attrs.get('test_suite'):
            if not getattr(self.instance, 'test_suite_id', None):
                raise serializers.ValidationError({'test_suite': '测试套件不能为空'})
        elif task_type == 'API_REQUEST':
            api_requests = attrs.get('api_requests', getattr(self.instance, 'api_requests', []))
            api_requests = list(dict.fromkeys(api_requests or []))
            if not api_requests:
                raise serializers.ValidationError({'api_requests': '至少选择一个API请求'})
            requests = ApiRequest.objects.filter(id__in=api_requests)
            if requests.count() != len(api_requests):
                raise serializers.ValidationError({'api_requests': '存在无效的API请求'})
            attrs['api_requests'] = api_requests
        elif task_type == 'SCENARIO_CASE':
            scenario_cases = attrs.get('scenario_cases', getattr(self.instance, 'scenario_cases', []))
            scenario_cases = list(dict.fromkeys(scenario_cases or []))
            if not scenario_cases:
                raise serializers.ValidationError({'scenario_cases': '至少选择一个场景用例'})
            scenarios = ScenarioCase.objects.filter(id__in=scenario_cases)
            if scenarios.count() != len(scenario_cases):
                raise serializers.ValidationError({'scenario_cases': '存在无效的场景用例'})
            project_ids = set(scenarios.values_list('project_id', flat=True))
            if len(project_ids) != 1:
                raise serializers.ValidationError({'scenario_cases': '场景用例必须属于同一个项目'})
            if environment and environment.scope == 'LOCAL' and environment.project_id not in project_ids:
                raise serializers.ValidationError({'environment': '局部环境必须属于场景用例项目'})
            attrs['scenario_cases'] = scenario_cases

        request = self.context.get('request')
        if request is not None:
            check_scheduled_task_configuration(request.user, self.instance, attrs)
        return attrs

    def get_scenario_case_names(self, obj):
        ids = obj.scenario_cases or []
        names = {item.id: item.name for item in ScenarioCase.objects.filter(id__in=ids)}
        return [names[item_id] for item_id in ids if item_id in names]

    def get_api_request_names(self, obj):
        ids = list(obj.api_requests or [])
        names = {item.id: item.name for item in ApiRequest.objects.filter(id__in=ids)}
        return [names[item_id] for item_id in ids if item_id in names]

    @transaction.atomic
    def create(self, validated_data):
        notification_type = validated_data.pop('notification_type_input', 'email')
        self._clear_unused_targets(validated_data)
        validated_data['created_by'] = self.context['request'].user
        task = super().create(validated_data)
        task.next_run_time = task.calculate_next_run()
        task.save(update_fields=['next_run_time'])
        save_task_notification_settings(task, notification_type)
        return task

    @transaction.atomic
    def update(self, instance, validated_data):
        notification_type = validated_data.pop('notification_type_input', None)
        self._clear_unused_targets(
            validated_data,
            current_task_type=instance.task_type,
        )
        task = super().update(instance, validated_data)
        task.next_run_time = task.calculate_next_run()
        task.save(update_fields=['next_run_time'])
        if notification_type is not None:
            save_task_notification_settings(task, notification_type)
        return task

    @staticmethod
    def _clear_unused_targets(validated_data, current_task_type=None):
        """根据任务类型清理不适用的外键，避免编辑后留下脏关联。"""
        task_type = validated_data.get('task_type', current_task_type)
        target_fields = {
            'TEST_SUITE': 'test_suite',
            'API_REQUEST': 'api_requests',
            'SCENARIO_CASE': 'scenario_cases',
        }
        for field_name in target_fields.values():
            if field_name != target_fields.get(task_type):
                validated_data[field_name] = (
                    [] if field_name in {'api_requests', 'scenario_cases'} else None
                )


class TaskExecutionLogSerializer(serializers.ModelSerializer):
    """任务执行日志序列化器"""
    task_name = serializers.CharField(source='task.name', read_only=True)
    executed_by_name = serializers.CharField(source='executed_by.username', read_only=True)

    class Meta:
        model = TaskExecutionLog
        fields = [
            'id', 'task', 'task_name', 'status', 'start_time', 'end_time',
            'result', 'error_message', 'executed_by', 'executed_by_name',
            'created_at'
        ]
        read_only_fields = ['created_at']


# ================ 通知管理序列化器 ================


class NotificationLogDisplayMixin:
    def get_status_display(self, obj):
        """列表和详情共用通知发送状态的显示值。"""
        return obj.get_status_display()

    def get_notification_type_display(self, obj):
        """获取通知类型显示 - 从任务的通知设置中获取"""
        if obj.task:
            try:
                notification_setting = obj.task.notification_settings.first()
                if notification_setting:
                    return notification_setting.get_notification_type_display()
            except:
                pass
        # 回退到原始的通知类型显示
        return obj.get_notification_type_display()

    def get_task_type_display(self, obj):
        """获取任务类型显示 - 使用保存的快照值"""
        if obj.task_type:
            # 使用保存的任务类型快照
            for choice_value, choice_label in ScheduledTask.TASK_TYPE_CHOICES:
                if choice_value == obj.task_type:
                    return choice_label
            return obj.task_type
        # 如果 task_type 为空，返回未记录，不要从 task 对象获取（避免显示修改后的值）
        return "未记录"

    BOT_LABELS = {
        'wechat': '企微机器人',
        'feishu': '飞书机器人',
        'dingtalk': '钉钉机器人',
        'slack': 'Slack 机器人',
    }


class NotificationLogSerializer(NotificationLogDisplayMixin, serializers.ModelSerializer):
    """通知日志序列化器"""
    recipient_names = serializers.SerializerMethodField()
    status_display = serializers.SerializerMethodField()
    notification_type_display = serializers.SerializerMethodField()
    task_type_display = serializers.SerializerMethodField()
    retry_status = serializers.SerializerMethodField()
    notification_target_display = serializers.SerializerMethodField()
    can_view_detail = serializers.BooleanField(read_only=True)

    class Meta:
        model = NotificationLog
        fields = ['id', 'task_name', 'task_type_display', 'notification_type_display', 'sender_name',
                  'recipient_names', 'notification_target_display', 'status_display', 'created_at', 'sent_at',
                  'retry_status', 'can_view_detail']
        read_only_fields = ['created_at', 'sent_at']

    def get_recipient_names(self, obj):
        """获取收件人姓名列表"""
        return obj.get_recipient_names()

    def get_retry_status(self, obj):
        """获取重试状态"""
        return obj.get_retry_status()

    def get_notification_target_display(self, obj):
        """获取通知对象显示"""
        targets = []

        # 检查是否有webhook机器人信息
        if obj.webhook_bot_info:
            bot_type = obj.webhook_bot_info.get('bot_type', '')
            bot_name = obj.webhook_bot_info.get('bot_name', '')

            bot_display = self.BOT_LABELS.get(bot_type, 'Webhook机器人')
            if bot_name:
                targets.append(f"{bot_display}（{bot_name}）")
            else:
                targets.append(bot_display)

        # 检查是否有邮箱收件人
        if obj.recipient_info:
            if isinstance(obj.recipient_info, list) and len(obj.recipient_info) > 0:
                targets.append('邮箱')
            elif isinstance(obj.recipient_info, dict) and obj.recipient_info.get('email'):
                targets.append('邮箱')

        return ', '.join(targets) if targets else '-'


class NotificationTaskValidation:
    def validate_task(self, task):
        # 新建和改绑通知设置同样需要校验提交的目标任务。
        require_notification_task_management(self.context['request'].user, task.pk)
        return task


class TaskNotificationSettingSerializer(NotificationTaskValidation, serializers.ModelSerializer):
    """定时任务通知设置序列化器"""
    notification_type_display = serializers.SerializerMethodField()
    notification_config_info = serializers.SerializerMethodField()
    active_types = serializers.SerializerMethodField()

    class Meta:
        model = TaskNotificationSetting
        fields = ['id', 'task', 'notification_type_display', 'notification_config_info',
                  'is_enabled', 'notify_on_success', 'notify_on_failure',
                  'notify_on_timeout', 'notify_on_error', 'active_types']
        read_only_fields = ['created_at', 'updated_at']

    def get_notification_type_display(self, obj):
        """获取通知类型显示"""
        return obj.get_notification_type_display()

    def get_notification_config_info(self, obj):
        """获取通知配置信息"""
        config = obj.get_notification_config()
        return f"{config.name}" if config else "未配置通知"

    def get_active_types(self, obj):
        """获取激活的通知类型"""
        types = obj.get_active_notification_types()
        type_names = []
        if 'email' in types:
            type_names.append('邮箱')
        if 'webhook' in types:
            type_names.append('Webhook机器人')
        return ', '.join(type_names) if type_names else "无"


class NotificationLogDetailSerializer(NotificationLogDisplayMixin, serializers.ModelSerializer):
    """通知日志详情序列化器"""
    notification_type_display = serializers.SerializerMethodField()
    status_display = serializers.SerializerMethodField()
    task_type_display = serializers.SerializerMethodField()
    formatted_recipients = serializers.SerializerMethodField()
    webhook_bot_info_display = serializers.SerializerMethodField()
    notification_target_display = serializers.SerializerMethodField()

    class Meta:
        model = NotificationLog
        fields = ['id', 'task_name', 'task_type_display', 'notification_type_display', 'sender_name',
                  'sender_email', 'formatted_recipients', 'webhook_bot_info_display', 'notification_target_display',
                  'notification_content', 'status_display', 'error_message',
                  'created_at', 'sent_at', 'retry_count', 'is_retried']
        read_only_fields = ['created_at', 'sent_at']

    def get_formatted_recipients(self, obj):
        """获取格式化的收件人信息"""
        if not obj.recipient_info:
            return []

        recipients = []
        if isinstance(obj.recipient_info, list):
            for rec in obj.recipient_info:
                email = rec.get('email', '')
                # 尝试从数据库获取用户的中文姓名
                if email:
                    from django.contrib.auth import get_user_model
                    User = get_user_model()
                    try:
                        user = User.objects.get(email=email)
                        name = user.first_name or user.username
                        recipients.append({
                            'name': name,
                            'email': email,
                            'display': f"{name}（{email}）"
                        })
                    except User.DoesNotExist:
                        recipients.append({
                            'name': email,
                            'email': email,
                            'display': email
                        })
        elif isinstance(obj.recipient_info, dict):
            email = obj.recipient_info.get('email', '')
            if email:
                from django.contrib.auth import get_user_model
                User = get_user_model()
                try:
                    user = User.objects.get(email=email)
                    name = user.first_name or user.username
                    recipients.append({
                        'name': name,
                        'email': email,
                        'display': f"{name}（{email}）"
                    })
                except User.DoesNotExist:
                    recipients.append({
                        'name': email,
                        'email': email,
                        'display': email
                    })
        return recipients

    def get_webhook_bot_info_display(self, obj):
        """获取Webhook机器人信息显示"""
        # 检查任务的通知类型是否包含webhook
        if obj.task:
            try:
                notification_setting = obj.task.notification_settings.first()
                if notification_setting and notification_setting.notification_type in ['webhook', 'both']:
                    return obj.webhook_bot_info or {}
            except:
                pass
        return None

    def get_notification_target_display(self, obj):
        """获取通知对象显示 - 返回详细信息"""
        targets = []

        # 检查是否有webhook机器人信息
        if obj.webhook_bot_info:
            bot_type = obj.webhook_bot_info.get('bot_type', '')
            bot_name = obj.webhook_bot_info.get('bot_name', '')

            bot_display = self.BOT_LABELS.get(bot_type, 'Webhook机器人')
            targets.append({
                'type': bot_type,
                'display': bot_display,
                'name': bot_name or bot_display
            })

        # 检查是否有邮箱收件人
        if obj.recipient_info:
            if isinstance(obj.recipient_info, list) and len(obj.recipient_info) > 0:
                # 获取所有邮箱地址
                emails = [rec.get('email', '') for rec in obj.recipient_info if rec.get('email')]
                if emails:
                    targets.append({
                        'type': 'email',
                        'display': '邮箱',
                        'name': ', '.join(emails)
                    })
            elif isinstance(obj.recipient_info, dict) and obj.recipient_info.get('email'):
                targets.append({
                    'type': 'email',
                    'display': '邮箱',
                    'name': obj.recipient_info.get('email')
                })

        return targets


class TaskNotificationSettingDetailSerializer(NotificationTaskValidation, serializers.ModelSerializer):
    """定时任务通知设置详情序列化器"""
    notification_type_display = serializers.SerializerMethodField()
    webhook_bots_display = serializers.SerializerMethodField()
    recipients_detail = serializers.SerializerMethodField()
    notification_config_detail = serializers.SerializerMethodField()

    class Meta:
        model = TaskNotificationSetting
        fields = ['id', 'task', 'notification_type', 'notification_type_display', 'notification_config', 'notification_config_detail',
                  'is_enabled', 'notify_on_success', 'notify_on_failure',
                  'notify_on_timeout', 'notify_on_error', 'custom_webhook_bots',
                  'custom_recipients', 'webhook_bots_display', 'recipients_detail', 'created_at', 'updated_at']
        read_only_fields = ['created_at', 'updated_at']

    def get_notification_type_display(self, obj):
        """获取通知类型显示"""
        return obj.get_notification_type_display()

    def get_notification_config_detail(self, obj):
        """获取通知配置详情"""
        config = obj.get_notification_config()
        if config:
            return {
                'id': config.id,
                'name': config.name,
                'config_type': config.config_type
            }
        return None

    def get_webhook_bots_display(self, obj):
        """获取自定义webhook机器人显示"""
        custom_bots = obj.custom_webhook_bots or {}
        config_bots = []

        if obj.notification_config:
            config_bots = obj.notification_config.get_webhook_bots()

        # 合并自定义机器人和配置机器人
        all_bots = []
        bot_types = ['feishu', 'wechat', 'dingtalk', 'slack']

        for bot_type in bot_types:
            # 检查自定义机器人
            if bot_type in custom_bots:
                all_bots.append({
                    'type': bot_type,
                    'name': custom_bots[bot_type].get('name', f'{bot_type}机器人'),
                    'webhook_url': custom_bots[bot_type].get('webhook_url'),
                    'enabled': custom_bots[bot_type].get('enabled', True),
                    'source': 'custom'
                })

            # 检查配置机器人
            for config_bot in config_bots:
                if config_bot['type'] == bot_type:
                    all_bots.append({
                        'type': bot_type,
                        'name': config_bot['name'],
                        'webhook_url': config_bot['webhook_url'],
                        'enabled': config_bot['enabled'],
                        'source': 'config'
                    })

        return all_bots

    def get_recipients_detail(self, obj):
        """获取收件人详情"""
        recipients = []

        # 只使用自定义收件人，因为通知配置不再有recipients字段
        custom_users = list(obj.custom_recipients.all())
        if custom_users:
            recipients = [{
                'id': user.id,
                'name': user.username,
                'email': user.email,
                'full_name': f"{user.first_name} {user.last_name}".strip(),
                'selected': True
            } for user in custom_users]

        return recipients


class OperationLogSerializer(serializers.ModelSerializer):
    """操作日志序列化器"""
    user_name = serializers.CharField(source='user.username', read_only=True)
    operation_type_display = serializers.CharField(source='get_operation_type_display', read_only=True)
    resource_type_display = serializers.CharField(source='get_resource_type_display', read_only=True)

    class Meta:
        model = OperationLog
        fields = [
            'id', 'operation_type', 'operation_type_display',
            'resource_type', 'resource_type_display', 'resource_id',
            'resource_name', 'description', 'user', 'user_name', 'created_at'
        ]
        read_only_fields = ['created_at']


class AIServiceConfigSerializer(serializers.ModelSerializer):
    """AI服务配置序列化器"""
    service_type_display = serializers.CharField(source='get_service_type_display', read_only=True)
    role_display = serializers.CharField(source='get_role_display', read_only=True)
    created_by_name = serializers.CharField(source='created_by.username', read_only=True)

    class Meta:
        model = AIServiceConfig
        fields = [
            'id', 'name', 'service_type', 'service_type_display',
            'role', 'role_display', 'api_key', 'base_url', 'model_name',
            'max_tokens', 'temperature', 'is_active', 'created_by',
            'created_by_name', 'created_at', 'updated_at'
        ]
        read_only_fields = ['created_at', 'updated_at', 'created_by']

    def create(self, validated_data):
        validated_data['created_by'] = self.context['request'].user
        return super().create(validated_data)
