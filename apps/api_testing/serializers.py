from rest_framework import serializers
from django.contrib.auth import get_user_model
from django.utils import timezone
from datetime import datetime

from .environment_resolver import validate_base_url, validate_extra_base_urls
from .request_dto import REQUEST_FIELDS, normalize_request, request_from_model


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


class ApiCollectionSerializer(serializers.ModelSerializer):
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

    def validate_parent(self, value):
        """拒绝把集合挂到自身或自己的子孙目录下，避免形成环。"""
        if value is None or not self.instance:
            return value
        current = value
        seen = set()
        while current is not None:
            if current.pk == self.instance.pk:
                raise serializers.ValidationError('不能把集合移动到自身或其子目录下')
            if current.pk in seen:
                break
            seen.add(current.pk)
            current = current.parent
        return value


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


class ApiRequestSerializer(serializers.ModelSerializer):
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
            'headers', 'params', 'path_params', 'body', 'auth', 'scripts', 'settings', 'pre_request_script',
            'post_request_script', 'assertions', 'extractors', 'collection', 'order', 'created_by',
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
        scripts = overrides.get('scripts', {})
        for column, key in (('pre_request_script', 'pre_request'), ('post_request_script', 'post_request')):
            if column in attrs:
                if not isinstance(scripts, dict):
                    raise serializers.ValidationError({'errors': {'scripts': ['前后置脚本必须是对象']}})
                if key in scripts and scripts[key] != attrs[column]:
                    raise serializers.ValidationError({'errors': {'scripts': ['脚本字段与DTO配置冲突']}})
                scripts = {**scripts, key: attrs[column]}
        if scripts or 'scripts' in overrides:
            if self.instance and isinstance(scripts, dict):
                scripts = {'pre_request': self.instance.pre_request_script,
                           'post_request': self.instance.post_request_script, **scripts}
            overrides['scripts'] = scripts
        dto = request_from_model(self.instance, overrides) if self.instance else normalize_request(overrides)
        for field in REQUEST_FIELDS:
            if field != 'scripts' and (not self.instance or field in attrs):
                attrs[field] = dto[field]
        attrs.pop('scripts', None)
        if not self.instance or 'scripts' in overrides:
            attrs['pre_request_script'] = dto['scripts']['pre_request']
            attrs['post_request_script'] = dto['scripts']['post_request']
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

    class Meta:
        model = RequestHistory
        fields = [
            'id', 'request', 'environment', 'request_data', 'response_data',
            'status_code', 'response_time', 'error_message', 'assertions_results',
            'scheduled_task', 'scheduled_task_name',
            'executed_by', 'executed_at'
        ]


class ScenarioCaseFolderSerializer(serializers.ModelSerializer):
    parent = serializers.PrimaryKeyRelatedField(
        queryset=ScenarioCaseFolder.objects.all(), required=False, allow_null=True
    )

    class Meta:
        model = ScenarioCaseFolder
        fields = ['id', 'project', 'parent', 'name', 'created_at', 'updated_at']
        read_only_fields = ['created_at', 'updated_at']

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
        fields = ['id', 'project', 'parent', 'name']


class ScenarioCaseSerializer(serializers.ModelSerializer):
    created_by = UserSerializer(read_only=True)

    class Meta:
        model = ScenarioCase
        fields = [
            'id', 'name', 'description', 'folder', 'project', 'environment',
            'created_by', 'created_at', 'updated_at'
        ]
        read_only_fields = ['created_at', 'updated_at']

    def create(self, validated_data):
        validated_data['created_by'] = self.context['request'].user
        return super().create(validated_data)

    def validate(self, attrs):
        project = attrs.get('project', getattr(self.instance, 'project', None))
        folder = attrs.get('folder', getattr(self.instance, 'folder', None))
        if folder and folder.project_id != project.id:
            raise serializers.ValidationError({'folder': '文件夹必须属于场景用例所属项目'})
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
    """场景树使用的轻量场景字段，避免序列化创建人等详情数据。"""

    class Meta:
        model = ScenarioCase
        fields = ['id', 'name', 'folder', 'project', 'environment']


class TestSuiteSerializer(serializers.ModelSerializer):
    created_by = UserSerializer(read_only=True)
    scenario_cases = ScenarioCaseSerializer(many=True, read_only=True)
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


class ScheduledTaskSerializer(serializers.ModelSerializer):
    """定时任务序列化器"""
    created_by = UserSerializer(read_only=True)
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
            'created_at', 'updated_at'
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
            environment = attrs.get('environment', getattr(self.instance, 'environment', None))
            if environment and environment.scope == 'LOCAL' and environment.project_id not in project_ids:
                raise serializers.ValidationError({'environment': '局部环境必须属于场景用例项目'})
            attrs['scenario_cases'] = scenario_cases

        return attrs

    def get_scenario_case_names(self, obj):
        ids = obj.scenario_cases or []
        names = {item.id: item.name for item in ScenarioCase.objects.filter(id__in=ids)}
        return [names[item_id] for item_id in ids if item_id in names]

    def get_api_request_names(self, obj):
        ids = list(obj.api_requests or [])
        names = {item.id: item.name for item in ApiRequest.objects.filter(id__in=ids)}
        return [names[item_id] for item_id in ids if item_id in names]

    def create(self, validated_data):
        """创建定时任务"""
        # 提取通知相关数据
        notification_type = validated_data.pop('notification_type_input', 'email')

        # 只保留当前任务类型对应的执行目标，避免无效关联影响后续维护。
        self._clear_unused_targets(validated_data)

        validated_data['created_by'] = self.context['request'].user
        task = super().create(validated_data)

        # 计算下次运行时间
        task.next_run_time = task.calculate_next_run()
        task.save()

        # 创建对应的通知设置
        from .models import TaskNotificationSetting
        import logging
        logger = logging.getLogger(__name__)
        logger.info(f"=== 开始创建通知设置 ===")
        logger.info(
            f"任务ID: {task.id}, 通知类型: {notification_type}, 成功通知: {task.notify_on_success}, 失败通知: {task.notify_on_failure}")

        try:
            # 根据通知类型选择合适的通知配置
            from apps.core.models import UnifiedNotificationConfig
            notification_config = None
            if notification_type in ['webhook', 'both']:
                # 如果需要Webhook通知，优先选择Webhook配置
                notification_config = UnifiedNotificationConfig.objects.filter(
                    config_type__in=['webhook_wechat', 'webhook_feishu', 'webhook_dingtalk', 'webhook_slack'],
                    is_active=True
                ).first()
                if not notification_config:
                    logger.warning("没有找到可用的Webhook通知配置，使用默认邮件配置")
                    notification_config = UnifiedNotificationConfig.objects.filter(is_default=True, is_active=True).first()
            else:
                # 邮件通知使用默认配置
                notification_config = UnifiedNotificationConfig.objects.filter(is_default=True, is_active=True).first()

            logger.info(f"选择的通知配置: {notification_config.name if notification_config else 'None'}")

            notification_setting, created = TaskNotificationSetting.objects.get_or_create(
                task=task,
                defaults={
                    'notification_type': notification_type,
                    'is_enabled': task.notify_on_success or task.notify_on_failure,
                    'notify_on_success': task.notify_on_success,
                    'notify_on_failure': task.notify_on_failure,
                    'notification_config': notification_config,
                }
            )

            logger.info(f"通知设置创建结果 - ID: {notification_setting.id}, 是否新创建: {created}")
            logger.info(
                f"通知设置详情 - 类型: {notification_setting.notification_type}, 启用: {notification_setting.is_enabled}")
        except Exception as e:
            logger.error(f"创建通知设置时出错: {e}")
            import traceback
            traceback.print_exc()

        logger.info("=== 结束创建通知设置 ===")

        return task

    def update(self, instance, validated_data):
        """更新定时任务"""
        import logging
        logger = logging.getLogger(__name__)
        logger.info("=== 开始更新定时任务 ===")

        # 提取通知相关数据
        notification_type = validated_data.pop('notification_type_input', None)
        logger.info(f"任务ID: {instance.id}, 收到的通知类型: {notification_type}")

        # 切换任务类型时清理旧目标关联，保证任务只指向一个实际执行对象。
        self._clear_unused_targets(
            validated_data,
            current_task_type=instance.task_type,
            clear_targets='task_type' in validated_data,
        )

        # 更新任务基本信息
        task = super().update(instance, validated_data)

        # 重新计算下次运行时间
        task.next_run_time = task.calculate_next_run()
        task.save()

        # 更新通知设置
        if notification_type is not None:
            from .models import TaskNotificationSetting
            from apps.core.models import UnifiedNotificationConfig
            try:
                # 根据通知类型选择合适的通知配置
                notification_config = None
                if notification_type in ['webhook', 'both']:
                    # 如果需要Webhook通知，优先选择Webhook配置
                    notification_config = UnifiedNotificationConfig.objects.filter(
                        config_type__in=['webhook_wechat', 'webhook_feishu', 'webhook_dingtalk', 'webhook_slack'],
                        is_active=True
                    ).first()
                    if not notification_config:
                        logger.warning("没有找到可用的Webhook通知配置，使用默认邮件配置")
                        notification_config = UnifiedNotificationConfig.objects.filter(is_default=True, is_active=True).first()
                else:
                    # 邮件通知使用默认配置
                    notification_config = UnifiedNotificationConfig.objects.filter(is_default=True, is_active=True).first()

                logger.info(f"选择的通知配置: {notification_config.name if notification_config else 'None'}")

                notification_setting, created = TaskNotificationSetting.objects.get_or_create(
                    task=task,
                    defaults={
                        'notification_type': notification_type,
                        'is_enabled': task.notify_on_success or task.notify_on_failure,
                        'notify_on_success': task.notify_on_success,
                        'notify_on_failure': task.notify_on_failure,
                        'notification_config': notification_config,
                    }
                )

                # 如果通知设置已存在，更新它
                if not created:
                    notification_setting.notification_type = notification_type
                    notification_setting.is_enabled = task.notify_on_success or task.notify_on_failure
                    notification_setting.notify_on_success = task.notify_on_success
                    notification_setting.notify_on_failure = task.notify_on_failure
                    notification_setting.notification_config = notification_config
                    notification_setting.save()
                    logger.info(f"通知设置已更新 - 类型: {notification_setting.notification_type}, 配置: {notification_config.name}")
                else:
                    logger.info(f"通知设置已创建 - 类型: {notification_setting.notification_type}, 配置: {notification_config.name}")

            except Exception as e:
                logger.error(f"更新通知设置时出错: {e}")
                import traceback
                traceback.print_exc()

        logger.info("=== 结束更新定时任务 ===")
        return task

    @staticmethod
    def _clear_unused_targets(validated_data, current_task_type=None, clear_targets=True):
        """根据任务类型清理不适用的外键，避免编辑后留下脏关联。"""
        if not clear_targets:
            return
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


class NotificationLogSerializer(serializers.ModelSerializer):
    """通知日志序列化器"""
    recipient_names = serializers.SerializerMethodField()
    status_display = serializers.SerializerMethodField()
    notification_type_display = serializers.SerializerMethodField()
    task_type_display = serializers.SerializerMethodField()
    retry_status = serializers.SerializerMethodField()
    notification_target_display = serializers.SerializerMethodField()

    class Meta:
        model = NotificationLog
        fields = ['id', 'task_name', 'task_type_display', 'notification_type_display', 'sender_name',
                  'recipient_names', 'notification_target_display', 'status_display', 'created_at', 'sent_at', 'retry_status']
        read_only_fields = ['created_at', 'sent_at']

    def get_recipient_names(self, obj):
        """获取收件人姓名列表"""
        return obj.get_recipient_names()

    def get_status_display(self, obj):
        """获取状态显示"""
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

            # 根据机器人类型返回友好名称
            type_map = {
                'wechat': '企微机器人',
                'feishu': '飞书机器人',
                'dingtalk': '钉钉机器人',
                'slack': 'Slack 机器人'
            }
            bot_display = type_map.get(bot_type, 'Webhook机器人')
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


class TaskNotificationSettingSerializer(serializers.ModelSerializer):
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


class NotificationLogDetailSerializer(serializers.ModelSerializer):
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

    def get_status_display(self, obj):
        """获取状态显示"""
        return obj.get_status_display()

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

            # 根据机器人类型返回友好名称
            type_map = {
                'wechat': '企微机器人',
                'feishu': '飞书机器人',
                'dingtalk': '钉钉机器人',
                'slack': 'Slack 机器人'
            }
            bot_display = type_map.get(bot_type, 'Webhook机器人')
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


class TaskNotificationSettingDetailSerializer(serializers.ModelSerializer):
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
