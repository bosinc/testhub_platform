from rest_framework import mixins, viewsets, status
from rest_framework.response import Response
from rest_framework.decorators import action
from rest_framework.pagination import PageNumberPagination
from django.db import transaction
from django.db.models import Count, Exists, OuterRef, Prefetch, Q
from drf_spectacular.utils import extend_schema
from . import services
from .models import TestPlan, TestRun, TestRunCase
from apps.testcases.models import TestCase
from apps.users.models import User
from .serializers import (TestPlanSerializer, TestRunSerializer, TestRunListSerializer,
                         TestRunCaseSerializer, TestPlanDetailSerializer,
                         TestRunCaseDetailSerializer, TestRunCaseHistorySerializer,
                         TestPlanOverviewSerializer, TestRunCasePageSerializer,
                         TestPlanListItemSerializer)

class TestPlanViewSet(viewsets.ModelViewSet):
    """
    测试计划视图集

    计划的创建、更新与执行记录同步在 services.py，与 MCP 工具共用。
    """
    queryset = TestPlan.objects.all().order_by('-created_at')
    serializer_class = TestPlanSerializer

    def get_serializer_class(self):
        if self.action == 'retrieve':
            if self.request.query_params.get('overview') == 'true':
                return TestPlanOverviewSerializer
            return TestPlanDetailSerializer
        return super().get_serializer_class()

    def get_queryset(self):
        queryset = super().get_queryset()
        if self.action == 'testcase_ids':
            return services.accessible_test_plans(self.request.user)
        if self.action != 'retrieve':
            run_cases = TestRunCase.objects.filter(test_run__test_plan=OuterRef('pk'))
            has_untested_cases = Exists(run_cases.filter(status='untested'))
            # 有执行用例且全部已测试时，计划才算完成。
            is_completed = Q(Exists(run_cases), ~has_untested_cases)

            params = self.request.query_params
            is_active = params.get('is_active')
            project_id = params.get('project')
            execution_status = params.get('execution_status')

            if is_active in {'true', '1'}:
                queryset = queryset.filter(is_active=True)
            elif is_active in {'false', '0'}:
                queryset = queryset.filter(is_active=False)

            if project_id:
                queryset = queryset.filter(projects__id=project_id)

            has_tested_cases = Exists(run_cases.exclude(status='untested'))
            if execution_status == 'not_started':
                queryset = queryset.annotate(
                    has_tested_cases=has_tested_cases,
                ).filter(has_tested_cases=False)
            elif execution_status == 'in_progress':
                queryset = queryset.annotate(
                    has_untested_cases=has_untested_cases,
                    has_tested_cases=has_tested_cases,
                ).filter(has_untested_cases=True, has_tested_cases=True)
            elif execution_status == 'completed':
                queryset = queryset.filter(is_completed)
            elif execution_status == 'not_completed':
                queryset = queryset.exclude(is_completed)

            if self.action == 'list_all':
                return queryset.distinct()
            return queryset.prefetch_related(
                Prefetch(
                    'test_runs__run_cases',
                    queryset=TestRunCase.objects.only('id', 'test_run_id', 'status'),
                )
            ).distinct()
        if self.request.query_params.get('overview') == 'true':
            return services.plan_overview_queryset()
        return services.plan_detail_queryset()

    @extend_schema(responses=TestPlanListItemSerializer(many=True))
    @action(detail=False, methods=['get'], url_path='list', pagination_class=None,
            serializer_class=TestPlanListItemSerializer)
    def list_all(self, request):
        """返回符合项目、启用状态和执行状态筛选条件的全部计划。"""
        plans = self.get_queryset().only('id', 'name')
        return Response(self.get_serializer(plans, many=True).data)

    @action(detail=True, methods=['get'])
    def testcase_ids(self, request, pk=None):
        """关联弹窗按需读取全部已关联 ID，不依赖列表已加载的页。"""
        plan = self.get_object()
        return Response(list(TestRunCase.objects.filter(test_run__test_plan=plan)
                             .order_by().values_list('testcase_id', flat=True).distinct()))

    def perform_create(self, serializer):
        # 版本 / 指派人 / 项目 / 用例不在 TestPlanSerializer 的可写字段里，
        # 从请求体取出后交给序列化器，由它转给 services.create_test_plan
        data = self.request.data
        serializer.save(
            creator=self.request.user,
            version_id=data.get('version'),
            assignee_ids=data.get('assignees') or [],
            project_ids=data.get('projects', []),
            testcase_ids=data.get('testcases', []),
        )

    @action(detail=True, methods=['post'])
    def link_testcases(self, request, pk=None):
        """为已有测试计划关联/取消关联测试用例，并同步各项目的执行记录。"""
        test_plan = self.get_object()
        testcase_ids = request.data.get('testcases')
        if testcase_ids is None:
            return Response({'error': 'testcases is required'}, status=status.HTTP_400_BAD_REQUEST)
        if not isinstance(testcase_ids, list):
            return Response({'error': 'testcases must be a list'}, status=status.HTTP_400_BAD_REQUEST)

        project_ids = list(test_plan.projects.values_list('id', flat=True))
        if not project_ids:
            return Response({'error': 'plan has no related projects'}, status=status.HTTP_400_BAD_REQUEST)

        # 只保留属于该计划关联项目的用例，避免跨项目串数据
        valid_ids = list(
            TestCase.objects.filter(id__in=testcase_ids, project_id__in=project_ids)
            .values_list('id', flat=True)
        )

        with transaction.atomic():
            # 单一指派人优先，否则新关联用例默认交给本次操作用户。
            services.sync_test_runs(test_plan, project_ids, valid_ids, operator=request.user)

        # 用详情预取链重新取一次，避免返回时按 run_cases / testcase 逐条回查
        test_plan = services.plan_detail_queryset().get(pk=test_plan.pk)
        return Response(TestPlanDetailSerializer(test_plan).data)

    def perform_update(self, serializer):
        # 只处理请求里真正携带的字段。列表页的状态开关是 PATCH {is_active}，
        # 没带的版本 / 指派人 / 项目 / 用例一律保持原样
        data = self.request.data
        relations = {}
        if 'version' in data:
            relations['version_id'] = data.get('version')
        if 'assignees' in data:
            relations['assignee_ids'] = data.get('assignees') or []
        if 'projects' in data:
            relations['project_ids'] = data.get('projects') or []
        if 'testcases' in data:
            relations['testcase_ids'] = data.get('testcases') or []
        serializer.save(operator=self.request.user, **relations)


class RunCasePagination(PageNumberPagination):
    """执行用例滚动列表使用的页大小，其他执行接口沿用全局配置。"""
    page_size = 50
    page_size_query_param = 'page_size'
    max_page_size = 100


class TestRunViewSet(viewsets.ReadOnlyModelViewSet):
    """
    测试执行记录（只读）。
    """
    queryset = TestRun.objects.all().order_by('-created_at')
    serializer_class = TestRunSerializer

    def get_serializer_class(self):
        if self.action == 'list':
            return TestRunListSerializer
        return TestRunSerializer

    def get_queryset(self):
        queryset = super().get_queryset().select_related('project', 'assignee')
        if self.action in ('cases', 'case_ids', 'summary'):
            user = self.request.user
            return queryset.filter(Q(test_plan__creator=user) | Q(test_plan__assignees=user)
                                   | Q(project__owner=user) | Q(project__members=user)).distinct()
        if self.action == 'list':
            return queryset.prefetch_related(
                Prefetch(
                    'run_cases',
                    queryset=TestRunCase.objects.only('id', 'test_run_id', 'status').order_by(),
                )
            )
        if self.action == 'retrieve':
            return queryset.prefetch_related(
                Prefetch(
                    'run_cases',
                    queryset=TestRunCase.objects.select_related(
                        'testcase__module',
                        'testcase__author',
                        'testcase__assignee',
                        'testcase__project',
                        'executed_by',
                    ).prefetch_related('testcase__step_details').order_by('testcase__id')
                )
            )
        return queryset

    def page_queryset(self, run):
        """沿用执行结果接口的项目访问范围，避免分页/全选扩大可见范围。"""
        return TestRunCase.objects.filter(pk__in=services.accessible_run_cases(
            self.request.user).values('pk'), test_run=run)

    @action(detail=True, methods=['get'], pagination_class=RunCasePagination)
    def cases(self, request, pk=None):
        run = self.get_object()
        matched = services.filter_run_cases(self.page_queryset(run), request.query_params, project_id=run.project_id)
        queryset = services.order_run_cases(matched, request.query_params)
        page = self.paginate_queryset(queryset.select_related(
            'testcase__module', 'testcase__author', 'executed_by').prefetch_related(
                'testcase__automation_links').defer('testcase__description', 'testcase__notes',
                                                  'testcase__preconditions'))
        response = self.get_paginated_response(TestRunCasePageSerializer(page, many=True).data)
        # 后续滚动页只取列表；统计在筛选首次加载时计算一次。
        if request.query_params.get('page', '1') == '1' and request.query_params.get('include_summary') != 'false':
            response.data.update(services.run_case_list_summary(matched))
        return response

    @action(detail=True, methods=['get'])
    def case_ids(self, request, pk=None):
        run = self.get_object()
        matched = services.filter_run_cases(self.page_queryset(run), request.query_params, project_id=run.project_id)
        queryset = services.order_run_cases(matched, request.query_params)
        # 轻量 ID 快照用于跨页全选和执行弹窗导航，不下载全部正文。
        return Response(list(queryset.values('id', 'testcase_id')))

    @action(detail=True, methods=['get'])
    def summary(self, request, pk=None):
        run = self.get_object()
        base = self.page_queryset(run)
        matched = services.filter_run_cases(base, request.query_params, include_module=False)
        counts = list(matched.order_by().values('testcase__module_id').annotate(count=Count('id')))
        return Response({
            'module_counts': {str(row['testcase__module_id']): row['count'] for row in counts
                              if row['testcase__module_id'] is not None},
            'total': sum(row['count'] for row in counts),
            'unassigned': sum(row['count'] for row in counts if row['testcase__module_id'] is None),
            'executor_options': list(base.exclude(executed_by__isnull=True).order_by('executed_by__username')
                                     .values_list('executed_by__username', flat=True).distinct()),
            'progress': run.progress_stats,
        })

class TestRunCaseViewSet(mixins.RetrieveModelMixin, mixins.DestroyModelMixin, viewsets.GenericViewSet):
    """
    测试执行用例视图集
    """
    queryset = TestRunCase.objects.all()
    serializer_class = TestRunCaseSerializer

    def get_serializer_class(self):
        return TestRunCaseDetailSerializer if self.action == 'retrieve' else self.serializer_class

    def get_queryset(self):
        # 与 MCP 使用相同目标范围，历史查询和删除也不能绕过项目权限。
        queryset = services.accessible_run_cases(self.request.user)
        if self.action == 'retrieve':
            return queryset.select_related('testcase__module', 'testcase__author', 'testcase__assignee',
                                           'testcase__project', 'executed_by').prefetch_related(
                                               'testcase__step_details', 'testcase__automation_links', 'step_results')
        return queryset

    @action(detail=True, methods=['patch'])
    def update_status(self, request, pk=None):
        """
        更新单个用例的执行状态，并自动创建历史记录
        """
        run_case = self.get_object()
        if 'status' not in request.data and 'step_results' not in request.data:
            return Response({'error': 'Status is required'}, status=status.HTTP_400_BAD_REQUEST)
        # 仅更新显式提交的字段，避免状态更新意外清空已有结果和备注。
        changes = {key: request.data[key] for key in ('status', 'actual_result', 'comments', 'step_results')
                   if key in request.data}
        try:
            run_case, = services.update_run_case_results(
                user=request.user, results=[{'run_case_id': run_case.id, **changes}])
        except services.ExecutionResultError as exc:
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(TestRunCaseDetailSerializer(run_case).data)

    @action(detail=False, methods=['post'])
    def batch_update(self, request):
        """
        批量更新执行用例：支持统一设置执行人 / 执行结果。
        """
        # 列表批量操作只处理用例级字段，防止意外套用同一组步骤结果。
        if 'step_results' in request.data:
            return Response({'error': '批量操作不支持步骤结果'}, status=status.HTTP_400_BAD_REQUEST)
        ids = request.data.get('ids') or []
        if not isinstance(ids, list) or not ids:
            return Response({'error': 'ids is required'}, status=status.HTTP_400_BAD_REQUEST)

        assignee_id = request.data.get('executed_by')
        assignee = services.UNSET
        if 'executed_by' in request.data:
            if isinstance(assignee_id, bool) or not isinstance(assignee_id, int) or assignee_id <= 0:
                return Response({'error': 'executed_by must be a positive integer'},
                                status=status.HTTP_400_BAD_REQUEST)
            assignee = User.objects.filter(pk=assignee_id, is_active=True).first()
            if not assignee:
                return Response({'error': 'user not found'}, status=status.HTTP_400_BAD_REQUEST)

        changes = {key: request.data[key] for key in ('status', 'actual_result', 'comments')
                   if key in request.data}
        try:
            run_cases = services.update_run_case_results(
                user=request.user, assignee=assignee,
                results=[{'run_case_id': case_id, **changes} for case_id in ids])
        except services.ExecutionResultError as exc:
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response({'updated': len(run_cases)})

    @action(detail=True, methods=['get'])
    def history(self, request, pk=None):
        """
        获取用例执行历史记录
        """
        run_case = self.get_object()
        history = run_case.history.all().order_by('-executed_at')
        serializer = TestRunCaseHistorySerializer(history, many=True)
        return Response(serializer.data)
