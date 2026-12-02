from django.contrib import admin
from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from django.shortcuts import get_object_or_404
from rest_framework.exceptions import APIException
from .models import (
    ApiProject, ApiCollection, ApiRequest, Environment, RequestHistory,
    ScenarioCase, TestExecution, ApiSuiteExecution, ScheduledTask,
    TaskExecutionLog, AIServiceConfig
)
from .script_authorization import (
    check_collection_ownership, check_request_ownership, check_scenario_ownership,
    locked_ownership_write,
)


class ProjectOwnershipAdminMixin:
    """Admin saves use the same project ownership checks as API writes."""

    def save_model(self, request, obj, form, change):
        # The admin form has already populated obj with the submitted values.
        previous = get_object_or_404(self.model, pk=obj.pk) if change else None
        attrs = {field: getattr(obj, field) for field in self.ownership_fields}
        try:
            with locked_ownership_write(previous, attrs) as locked:
                self.check_ownership(request.user, locked, attrs)
                if isinstance(obj, ApiRequest):
                    obj.created_by_id = locked.created_by_id if locked else request.user.pk
                    if not obj.project_id and locked:
                        obj.project_id = locked.project_id
                super().save_model(request, obj, form, change)
        except APIException as exc:
            raise DjangoPermissionDenied(str(exc.detail)) from exc


@admin.register(ApiProject)
class ApiProjectAdmin(admin.ModelAdmin):
    list_display = ['name', 'project_type', 'status', 'owner', 'start_date', 'end_date', 'created_at']
    list_filter = ['project_type', 'status', 'created_at']
    search_fields = ['name', 'description']
    filter_horizontal = ['members']


@admin.register(ApiCollection)
class ApiCollectionAdmin(ProjectOwnershipAdminMixin, admin.ModelAdmin):
    ownership_fields = ('project', 'parent')
    check_ownership = staticmethod(check_collection_ownership)
    list_display = ['name', 'project', 'parent', 'order', 'created_at']
    list_filter = ['project', 'created_at']
    search_fields = ['name', 'description']


@admin.register(ApiRequest)
class ApiRequestAdmin(ProjectOwnershipAdminMixin, admin.ModelAdmin):
    ownership_fields = ('collection',)
    check_ownership = staticmethod(check_request_ownership)
    readonly_fields = ['created_by']
    list_display = ['name', 'method', 'request_type', 'collection', 'created_by', 'created_at']
    list_filter = ['method', 'request_type', 'created_at']
    search_fields = ['name', 'url']


@admin.register(Environment)
class EnvironmentAdmin(admin.ModelAdmin):
    list_display = ['name', 'scope', 'project', 'is_active', 'created_by', 'created_at']
    list_filter = ['scope', 'is_active', 'created_at']
    search_fields = ['name']


@admin.register(RequestHistory)
class RequestHistoryAdmin(admin.ModelAdmin):
    list_display = ['request', 'status_code', 'response_time', 'executed_by', 'executed_at']
    list_filter = ['status_code', 'executed_at']
    search_fields = ['request__name']


@admin.register(ScenarioCase)
class ScenarioCaseAdmin(ProjectOwnershipAdminMixin, admin.ModelAdmin):
    ownership_fields = ('project', 'folder', 'environment')
    check_ownership = staticmethod(check_scenario_ownership)
    list_display = ['name', 'project', 'environment', 'created_by', 'created_at']
    list_filter = ['project', 'created_at']
    search_fields = ['name', 'description']


@admin.register(TestExecution)
class TestExecutionAdmin(admin.ModelAdmin):
    list_display = ['scenario_case', 'scheduled_task', 'status', 'total_requests', 'passed_requests', 'failed_requests', 'executed_by', 'created_at']
    list_filter = ['status', 'created_at']
    search_fields = ['scenario_case__name']


@admin.register(ApiSuiteExecution)
class ApiSuiteExecutionAdmin(admin.ModelAdmin):
    list_display = ['test_suite', 'status', 'total_scenarios', 'passed_scenarios',
                    'failed_scenarios', 'executed_by', 'start_time', 'end_time', 'created_at']
    list_filter = ['status', 'created_at']
    search_fields = ['test_suite__name']
    readonly_fields = ['created_at']


@admin.register(ScheduledTask)
class ScheduledTaskAdmin(admin.ModelAdmin):
    list_display = ['name', 'task_type', 'trigger_type', 'status', 'total_runs', 'successful_runs', 'failed_runs', 'created_by', 'created_at']
    list_filter = ['task_type', 'trigger_type', 'status', 'created_at']
    search_fields = ['name', 'description']
    readonly_fields = ['last_run_time', 'next_run_time', 'total_runs', 'successful_runs', 'failed_runs', 'created_at', 'updated_at']
    
    def get_queryset(self, request):
        """根据用户权限过滤任务"""
        qs = super().get_queryset(request)
        if request.user.is_superuser:
            return qs
        return qs.filter(created_by=request.user)


@admin.register(TaskExecutionLog)
class TaskExecutionLogAdmin(admin.ModelAdmin):
    list_display = ['task', 'status', 'start_time', 'end_time', 'duration', 'executed_by', 'created_at']
    list_filter = ['status', 'created_at']
    search_fields = ['task__name']
    readonly_fields = ['created_at']
    
    def get_queryset(self, request):
        """根据用户权限过滤日志"""
        qs = super().get_queryset(request)
        if request.user.is_superuser:
            return qs
        return qs.filter(task__created_by=request.user)


@admin.register(AIServiceConfig)
class AIServiceConfigAdmin(admin.ModelAdmin):
    list_display = ['name', 'service_type', 'role', 'model_name', 'is_active', 'created_by', 'created_at']
    list_filter = ['service_type', 'role', 'is_active', 'created_at']
    search_fields = ['name', 'model_name']
    readonly_fields = ['created_at', 'updated_at']
    
    def get_queryset(self, request):
        """根据用户权限过滤配置"""
        qs = super().get_queryset(request)
        if request.user.is_superuser:
            return qs
        return qs.filter(created_by=request.user)
