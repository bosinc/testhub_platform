from django.http import FileResponse
from rest_framework import generics, permissions, status, pagination
from rest_framework.response import Response
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import filters
from django.db import models, transaction
from rest_framework.parsers import MultiPartParser, FormParser, JSONParser
from rest_framework.exceptions import NotFound
from rest_framework.views import APIView
from rest_framework import serializers
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.gzip import gzip_page

from .models import TestCase, TestCaseAutomationLink, TestCaseModule, TestCaseStep, TestCaseAttachment, TestCaseComment, TestCaseImportRecord
from apps.core.date_filters import filter_by_date_range
from .serializers import (
    TestCaseSerializer, TestCaseListSerializer, TestCaseCreateSerializer, TestCaseUpdateSerializer,
    TestCaseImportRecordListSerializer, TestCaseImportRecordDetailSerializer
)
from apps.projects.models import Project
from apps.users.models import User
from .services import TEMPLATE_VERSION, TestCaseImportTemplateService, TestCaseExcelImportService
from .tasks import import_testcases_from_excel

class TestCasePagination(pagination.PageNumberPagination):
    page_size = 10
    page_size_query_param = 'page_size'
    max_page_size = 100


class TestCaseImportRecordPagination(pagination.PageNumberPagination):
    page_size = 10
    page_size_query_param = 'page_size'
    max_page_size = 100


# 优先级在数据库中是字符串枚举，字典序（critical < high < low < medium）与业务含义不符，
# 因此按「低 → 中 → 高 → 紧急」的语义顺序排序。
PRIORITY_SORT_ORDER = ['low', 'medium', 'high', 'critical']


class TestCaseOrderingFilter(filters.OrderingFilter):
    """测试用例列表排序：priority 走语义顺序，其余字段按普通字段排序。"""

    def filter_queryset(self, request, queryset, view):
        ordering = self.get_ordering(request, queryset, view)
        if not ordering:
            return queryset
        order_by = []
        fields = [term.lstrip('-') for term in ordering]
        for term in ordering:
            field = term.lstrip('-')
            if field == 'priority':
                queryset = queryset.annotate(
                    _priority_rank=models.Case(
                        *[
                            models.When(priority=value, then=models.Value(index))
                            for index, value in enumerate(PRIORITY_SORT_ORDER)
                        ],
                        default=models.Value(len(PRIORITY_SORT_ORDER)),
                        output_field=models.IntegerField(),
                    )
                )
                order_by.append(f'-_priority_rank' if term.startswith('-') else '_priority_rank')
            else:
                order_by.append(term)
        # 追加主键作为兜底排序键，避免同值记录在分页间抖动
        if 'id' not in fields:
            order_by.append('id')
        return queryset.order_by(*order_by)


class TestCaseSearchFilter(filters.SearchFilter):
    """用例列表搜索：纯数字按 ID 精确匹配（兼顾标题），其余仅按标题模糊匹配。"""

    def filter_queryset(self, request, queryset, view):
        search = request.query_params.get(self.search_param, '').strip()
        # BigAutoField 上限为 19 位，超出范围的数字按普通文本处理，避免整数溢出。
        if search.isdigit() and len(search) <= 19 and 0 < int(search) <= 9223372036854775807:
            return queryset.filter(
                models.Q(id=int(search)) | models.Q(title__icontains=search)
            )
        return super().filter_queryset(request, queryset, view)


def get_user_accessible_projects(user):
    return Project.objects.filter(
        models.Q(owner=user) | models.Q(members=user)
    ).distinct()


class TestCaseFilterMixin:
    """列表与模块统计共用非模块筛选，保证分页、目录选择不影响各目录的匹配数量。"""

    filter_backends = [DjangoFilterBackend, TestCaseSearchFilter, TestCaseOrderingFilter]
    filterset_fields = ['id', 'priority', 'test_type', 'automatability']
    search_fields = ['title']
    ordering_fields = ['id', 'created_at', 'updated_at', 'priority']
    ordering = ['-created_at']

    def get_queryset(self):
        # 权限通过子查询过滤，不产生重复行，也不需要对含 TEXT 的列做 distinct。
        queryset = TestCase.objects.filter(project__in=get_user_accessible_projects(self.request.user))
        params = self.request.query_params
        project_param = params.get('project')
        if project_param:
            project_ids = [int(pid) for pid in project_param.split(',') if pid.strip().isdigit()]
            if project_ids:
                queryset = queryset.filter(project_id__in=project_ids)
        maintainer_param = params.get('maintainer')
        if maintainer_param and maintainer_param.isdigit():
            queryset = queryset.filter(author_id=int(maintainer_param))
        return filter_by_date_range(queryset, params)


def serialize_module_tree(project_id, queryset=None, *, include_counts=True):
    """返回 (模块树, 未分配模块的用例数量)，两者共用同一条按模块分组的统计查询。"""
    modules = list(TestCaseModule.objects.filter(project_id=project_id).order_by('sort_order', 'name', 'id'))
    if queryset is None:
        queryset = TestCase.objects.all()
    # 聚合前清除列表排序，避免排序字段进入 GROUP BY 后拆散同一模块的计数。
    # 计划详情使用自身执行用例统计，只请求目录结构时跳过全项目用例聚合。
    counts = (dict(queryset.filter(project_id=project_id).order_by()
                   .values_list('module_id').annotate(count=models.Count('id')))
              if include_counts else {})
    nodes = {module.id: {'id': module.id, 'name': module.name, 'project_id': module.project_id,
                         'parent_id': module.parent_id, 'count': counts.get(module.id, 0), 'children': []}
             for module in modules}
    roots = []
    for module in modules:
        (nodes[module.parent_id]['children'] if module.parent_id in nodes else roots).append(nodes[module.id])

    def add_descendant_counts(node):
        node['count'] += sum(add_descendant_counts(child) for child in node['children'])
        return node['count']

    for node in roots:
        add_descendant_counts(node)
    return roots, counts.get(None, 0)


def validate_module_for_project(module_id, project):
    if module_id in (None, ''):
        return None
    try:
        return TestCaseModule.objects.get(pk=module_id, project=project)
    except (TestCaseModule.DoesNotExist, ValueError, TypeError):
        raise serializers.ValidationError({'module_id': '模块不存在或不属于所选项目'})


@method_decorator(gzip_page, name='dispatch')
class TestCasesByProjectsView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        """按项目返回激活用例，供多个模块共用的选择弹窗使用。"""
        project_ids = request.query_params.getlist('project_ids')
        if not project_ids:
            return Response({
                'error': '请先选择项目',
                'detail': '请先选择项目后再选择测试用例'
            }, status=status.HTTP_400_BAD_REQUEST)

        project_ids = [int(project_id) for project_id in project_ids
                       if project_id and project_id.isdigit()]
        if not project_ids:
            return Response({
                'error': '无效的项目 ID',
                'detail': '请选择有效的项目'
            }, status=status.HTTP_400_BAD_REQUEST)

        testcases = TestCase.objects.filter(
            project_id__in=project_ids,
            status='active',
        ).values(
            'id', 'title', 'priority', 'test_type', 'project_id',
            'project__name', 'module_id', 'created_at',
        )
        return Response({'results': list(testcases)})


class TestCaseModuleListCreateView(TestCaseFilterMixin, generics.GenericAPIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        project_id = request.query_params.get('project')
        if not project_id or not project_id.isdigit() or not get_user_accessible_projects(request.user).filter(pk=project_id).exists():
            return Response({'detail': '项目不存在或无权访问'}, status=status.HTTP_404_NOT_FOUND)
        queryset = self.filter_queryset(self.get_queryset())
        roots, unassigned_count = serialize_module_tree(
            int(project_id), queryset, include_counts=request.query_params.get('include_counts') != 'false')
        # 默认仍返回模块树数组；include_unassigned=true 时附带未分配模块的用例数量，
        # 避免前端为这一个数字再请求一次用例列表。
        if request.query_params.get('include_unassigned') == 'true':
            return Response({'modules': roots, 'unassigned_count': unassigned_count})
        return Response(roots)

    def post(self, request):
        project_id = request.data.get('project_id')
        project = get_user_accessible_projects(request.user).filter(pk=project_id).first()
        if not project:
            return Response({'project_id': '项目不存在或无权访问'}, status=status.HTTP_400_BAD_REQUEST)
        parent_id = request.data.get('parent_id')
        parent = validate_module_for_project(parent_id, project) if parent_id else None
        name = str(request.data.get('name', '')).strip()
        if not name:
            return Response({'name': '模块名称不能为空'}, status=status.HTTP_400_BAD_REQUEST)
        if parent and module_depth(parent) >= 8:
            return Response({'parent_id': '模块最多支持8层'}, status=status.HTTP_400_BAD_REQUEST)
        if TestCaseModule.objects.filter(project=project, parent=parent, name=name).exists():
            return Response({'name': '同一父模块下不能有重名模块'}, status=status.HTTP_400_BAD_REQUEST)
        module = TestCaseModule.objects.create(
            project=project,
            parent=parent,
            name=name,
            sort_order=TestCaseModule.next_sort_order(project, parent),
        )
        return Response({'id': module.id, 'name': module.name, 'project_id': project.id,
                         'parent_id': module.parent_id, 'count': 0, 'children': []}, status=status.HTTP_201_CREATED)


class TestCaseModuleReorderSerializer(serializers.Serializer):
    project_id = serializers.IntegerField(min_value=1)
    parent_id = serializers.IntegerField(min_value=1, allow_null=True)
    module_ids = serializers.ListField(child=serializers.IntegerField(min_value=1), allow_empty=True)

    def validate_module_ids(self, value):
        if len(value) != len(set(value)):
            raise serializers.ValidationError('目录列表不能包含重复项')
        return value


class TestCaseModuleReorderView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        serializer = TestCaseModuleReorderSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        project_id = serializer.validated_data['project_id']
        parent_id = serializer.validated_data['parent_id']
        module_ids = serializer.validated_data['module_ids']
        project = get_user_accessible_projects(request.user).filter(pk=project_id).first()
        if not project:
            return Response({'detail': '项目不存在或无权访问'}, status=status.HTTP_404_NOT_FOUND)
        parent = validate_module_for_project(parent_id, project) if parent_id is not None else None

        with transaction.atomic():
            siblings = list(TestCaseModule.objects.select_for_update().filter(
                project=project, parent=parent
            ).order_by('id'))
            sibling_ids = {module.id for module in siblings}
            if len(module_ids) != len(siblings) or set(module_ids) != sibling_ids:
                return Response({'module_ids': '必须提交该父目录下完整且有效的目录列表'}, status=status.HTTP_400_BAD_REQUEST)

            modules_by_id = {module.id: module for module in siblings}
            now = timezone.now()
            ordered_modules = []
            for sort_order, module_id in enumerate(module_ids):
                module = modules_by_id[module_id]
                module.sort_order = sort_order
                module.updated_at = now
                ordered_modules.append(module)
            TestCaseModule.objects.bulk_update(ordered_modules, ['sort_order', 'updated_at'])

        return Response({'updated': len(module_ids)})


class TestCaseModuleDetailView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get_object(self, request, pk):
        return TestCaseModule.objects.filter(pk=pk, project__in=get_user_accessible_projects(request.user)).first()

    def patch(self, request, pk):
        module = self.get_object(request, pk)
        if not module:
            return Response({'detail': '模块不存在或无权访问'}, status=status.HTTP_404_NOT_FOUND)
        name = str(request.data.get('name', '')).strip()
        if not name:
            return Response({'name': '模块名称不能为空'}, status=status.HTTP_400_BAD_REQUEST)
        if TestCaseModule.objects.filter(project=module.project, parent=module.parent, name=name).exclude(pk=module.pk).exists():
            return Response({'name': '同一父模块下不能有重名模块'}, status=status.HTTP_400_BAD_REQUEST)
        module.name = name
        module.save(update_fields=['name', 'updated_at'])
        return Response({'id': module.id, 'name': module.name, 'project_id': module.project_id, 'parent_id': module.parent_id})

    def delete(self, request, pk):
        module = self.get_object(request, pk)
        if not module:
            return Response({'detail': '模块不存在或无权访问'}, status=status.HTTP_404_NOT_FOUND)
        if module.children.exists() or module.testcases.exists():
            return Response({'detail': '请先移动模块下的用例和子模块'}, status=status.HTTP_400_BAD_REQUEST)
        module.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    def put(self, request, pk):
        """移动模块到同项目的另一个父模块，parent_id 为空表示移到根级。"""
        module = self.get_object(request, pk)
        if not module:
            return Response({'detail': '模块不存在或无权访问'}, status=status.HTTP_404_NOT_FOUND)
        parent_id = request.data.get('parent_id')
        parent = validate_module_for_project(parent_id, module.project) if parent_id else None
        if parent and (parent.pk == module.pk or is_module_descendant(parent, module)):
            return Response({'parent_id': '不能移动到自身或其子模块下'}, status=status.HTTP_400_BAD_REQUEST)
        if parent and module_depth(parent) + module_subtree_height(module) > 8:
            return Response({'parent_id': '移动后模块层级不能超过8层'}, status=status.HTTP_400_BAD_REQUEST)
        if TestCaseModule.objects.filter(project=module.project, parent=parent, name=module.name).exclude(pk=module.pk).exists():
            return Response({'name': '目标父模块下已有同名模块'}, status=status.HTTP_400_BAD_REQUEST)
        module.parent = parent
        module.sort_order = TestCaseModule.next_sort_order(module.project, parent)
        module.save(update_fields=['parent', 'sort_order', 'updated_at'])
        return Response({'id': module.id, 'parent_id': module.parent_id})


class TestCaseMoveView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        ids = request.data.get('testcase_ids', [])
        module_id = request.data.get('module_id')
        if not isinstance(ids, list) or not ids:
            return Response({'testcase_ids': '请选择至少一个用例'}, status=status.HTTP_400_BAD_REQUEST)
        cases = TestCase.objects.filter(pk__in=ids, project__in=get_user_accessible_projects(request.user))
        case_list = list(cases)
        if len(case_list) != len(set(ids)):
            return Response({'testcase_ids': '包含不存在或无权访问的用例'}, status=status.HTTP_404_NOT_FOUND)
        projects = {case.project_id for case in case_list}
        if len(projects) != 1:
            return Response({'testcase_ids': '批量移动的用例必须属于同一项目'}, status=status.HTTP_400_BAD_REQUEST)
        module = validate_module_for_project(module_id, case_list[0].project) if module_id is not None else None
        with transaction.atomic():
            cases.update(module=module)
        return Response({'updated': len(case_list)})


class TestCaseCopyView(APIView):
    """将选中的测试用例复制到同项目的目标模块。"""

    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        ids = request.data.get('testcase_ids', [])
        module_id = request.data.get('module_id')
        if not isinstance(ids, list) or not ids:
            return Response({'testcase_ids': '请选择至少一个用例'}, status=status.HTTP_400_BAD_REQUEST)

        cases = list(
            TestCase.objects.filter(
                pk__in=ids,
                project__in=get_user_accessible_projects(request.user),
            ).prefetch_related('versions', 'step_details')
        )
        if len(cases) != len(set(ids)):
            return Response({'testcase_ids': '包含不存在或无权访问的用例'}, status=status.HTTP_404_NOT_FOUND)

        projects = {case.project_id for case in cases}
        if len(projects) != 1:
            return Response({'testcase_ids': '批量复制的用例必须属于同一项目'}, status=status.HTTP_400_BAD_REQUEST)

        module = validate_module_for_project(module_id, cases[0].project) if module_id is not None else None
        copied_ids = []
        with transaction.atomic():
            for case in cases:
                copied_case = TestCase.objects.create(
                    project=case.project,
                    module=module,
                    title=case.title,
                    description=case.description,
                    notes=case.notes,
                    preconditions=case.preconditions,
                    priority=case.priority,
                    status=case.status,
                    test_type=case.test_type,
                    automatability=case.automatability,
                    tags=case.tags,
                    author=request.user,
                    assignee=case.assignee,
                )
                copied_case.versions.set(case.versions.all())
                TestCaseStep.objects.bulk_create([
                    TestCaseStep(
                        testcase=copied_case,
                        sort_order=step.sort_order,
                        action=step.action,
                        expected=step.expected,
                    )
                    for step in case.step_details.all()
                ])
                copied_ids.append(copied_case.id)

        return Response({'created': len(copied_ids), 'testcase_ids': copied_ids}, status=status.HTTP_201_CREATED)


class TestCaseBulkUpdateSerializer(serializers.Serializer):
    testcase_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1, max_value=9223372036854775807),
        allow_empty=False,
    )
    automatability = serializers.BooleanField(required=False)
    priority = serializers.ChoiceField(choices=TestCase.PRIORITY_CHOICES, required=False)
    test_type = serializers.ChoiceField(choices=TestCase.TYPE_CHOICES, required=False)
    maintainer_id = serializers.IntegerField(min_value=1, max_value=9223372036854775807, required=False)

    def validate(self, attrs):
        if len(attrs) == 1:
            raise serializers.ValidationError('请选择至少一个要修改的字段')
        return attrs


class TestCaseBulkUpdateView(APIView):
    """批量修改指定字段，使用与单条用例编辑相同的项目访问范围。"""

    permission_classes = [permissions.IsAuthenticated]
    parser_classes = [JSONParser]
    serializer_class = TestCaseBulkUpdateSerializer
    batch_size = 5000

    def post(self, request):
        serializer = self.serializer_class(data=request.data)
        serializer.is_valid(raise_exception=True)
        updates = dict(serializer.validated_data)
        ids = sorted(set(updates.pop('testcase_ids')))
        cases = TestCase.objects.filter(project__in=get_user_accessible_projects(request.user))
        maintainer_id = updates.pop('maintainer_id', None)
        updates['updated_at'] = timezone.now()
        if maintainer_id is not None:
            updates['author_id'] = maintainer_id

        # 每批写入同时校验用例访问权限及维护人所属项目，任意一条失败时回滚整批。
        with transaction.atomic():
            for start in range(0, len(ids), self.batch_size):
                chunk = ids[start:start + self.batch_size]
                selected = cases.filter(pk__in=chunk)
                editable = selected
                if maintainer_id is not None:
                    editable = editable.filter(project__in=get_user_accessible_projects(maintainer_id))
                if editable.update(**updates) == len(chunk):
                    continue
                if maintainer_id is not None and selected.count() == len(chunk):
                    raise serializers.ValidationError({'maintainer_id': '维护人必须是所有所选用例所属项目的成员'})
                raise NotFound('包含不存在或无权访问的用例')

        return Response({'updated': len(ids)})


class TestCaseBulkDeleteView(APIView):
    """批量删除测试用例。

    一次请求可删除多条用例，避免前端逐条发起 DELETE 请求。仅删除当前用户有权访问的项目下的用例，
    不存在或无权限的 id 会被跳过并在响应中返回数量，方便前端提示。
    """

    permission_classes = [permissions.IsAuthenticated]
    # 单次请求允许删除的最大条数，防止超大 id 列表造成长时间锁表
    max_batch_size = 5000

    def post(self, request):
        ids = request.data.get('testcase_ids', [])
        if not isinstance(ids, list) or not ids:
            return Response({'testcase_ids': '请选择至少一个用例'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            unique_ids = {int(case_id) for case_id in ids}
        except (TypeError, ValueError):
            return Response({'testcase_ids': '用例 ID 必须为整数'}, status=status.HTTP_400_BAD_REQUEST)

        if len(unique_ids) > self.max_batch_size:
            return Response(
                {'testcase_ids': f'单次最多删除 {self.max_batch_size} 条用例'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        deletable_ids = list(
            TestCase.objects.filter(
                pk__in=unique_ids,
                project__in=get_user_accessible_projects(request.user),
            ).values_list('pk', flat=True)
        )
        with transaction.atomic():
            if deletable_ids:
                TestCase.objects.filter(pk__in=deletable_ids).delete()

        return Response({
            'deleted': len(deletable_ids),
            'skipped': len(unique_ids) - len(deletable_ids),
        })


def module_depth(module):
    depth = 1
    while module.parent_id:
        depth += 1
        module = module.parent
    return depth


def is_module_descendant(candidate, module):
    parent_id = candidate.parent_id
    while parent_id:
        if parent_id == module.pk:
            return True
        parent_id = TestCaseModule.objects.filter(pk=parent_id).values_list('parent_id', flat=True).first()
    return False


def module_subtree_height(module):
    return 1 + max((module_subtree_height(child) for child in module.children.all()), default=0)

class TestCaseListCreateView(TestCaseFilterMixin, generics.ListCreateAPIView):
    queryset = TestCase.objects.all()
    permission_classes = [permissions.IsAuthenticated]
    pagination_class = TestCasePagination

    def get_serializer_class(self):
        if self.request.method == 'POST':
            return TestCaseCreateSerializer
        return TestCaseListSerializer

    def get_queryset(self):
        queryset = super().get_queryset().select_related(
            'author', 'assignee', 'project'
        ).prefetch_related(
            'versions', 'module', 'step_details'
        )
        module_param = self.request.query_params.get('module')
        if module_param == 'none':
            queryset = queryset.filter(module__isnull=True)
        elif module_param and module_param.isdigit():
            module_ids = [int(module_param)]
            if self.request.query_params.get('include_children') == 'true':
                descendant_ids = []
                frontier = list(TestCaseModule.objects.filter(parent_id=int(module_param)).values_list('id', flat=True))
                while frontier:
                    descendant_ids.extend(frontier)
                    frontier = list(TestCaseModule.objects.filter(parent_id__in=frontier).values_list('id', flat=True))
                module_ids.extend(descendant_ids)
            queryset = queryset.filter(module_id__in=module_ids)
        return queryset

    def list(self, request, *args, **kwargs):
        """Serialize the current page with its typed automation links in bulk."""
        queryset = self.filter_queryset(self.get_queryset())
        page = self.paginate_queryset(queryset)
        # 分页器已统计过总数，直接复用，避免对同一结果集重复 COUNT。
        total = self.paginator.page.paginator.count if page is not None else None
        automation_summary = get_automation_summary(queryset, total=total)
        cases = list(page if page is not None else queryset)
        links_by_case = get_automation_links_for_cases(cases, request.user)
        serializer = self.get_serializer(
            cases,
            many=True,
            context={**self.get_serializer_context(), 'automation_links_by_test_case': links_by_case},
        )
        if page is not None:
            response = self.get_paginated_response(serializer.data)
            response.data['automation_summary'] = automation_summary
            return response
        return Response({'results': serializer.data, 'automation_summary': automation_summary})
    
    def get_user_accessible_projects(self, user):
        """获取用户有权限访问的项目"""
        return get_user_accessible_projects(user)
    
    def perform_create(self, serializer):
        user = self.request.user
        project_id = self.request.data.get('project_id')
        
        # 获取用户有权限的项目
        accessible_projects = self.get_user_accessible_projects(user)
        
        if project_id:
            # 检查指定的项目是否存在且用户有权限
            try:
                project = accessible_projects.get(id=project_id)
            except Project.DoesNotExist:
                # 如果指定项目不存在或无权限，使用第一个可访问的项目
                project = accessible_projects.first()
                if not project:
                    # 如果用户没有任何项目，创建默认项目
                    project = Project.objects.create(
                        name="默认项目",
                        owner=user,
                        description='系统自动创建的默认项目'
                    )
        else:
            # 没有指定项目，使用第一个可访问的项目
            project = accessible_projects.first()
            if not project:
                # 如果用户没有任何项目，创建默认项目
                project = Project.objects.create(
                    name="默认项目",
                    owner=user,
                    description='系统自动创建的默认项目'
                )
        
        maintainer_id = serializer.validated_data.pop('maintainer_id', None)
        module_id = serializer.validated_data.pop('module_id', None)
        module = validate_module_for_project(module_id, project) if module_id else None
        maintainer = user
        if maintainer_id:
            from apps.projects.models import ProjectMember
            if maintainer_id != project.owner_id and not ProjectMember.objects.filter(project=project, user_id=maintainer_id).exists():
                raise serializers.ValidationError({'maintainer_id': '维护人必须是项目成员'})
            maintainer = User.objects.filter(id=maintainer_id).first()
            if not maintainer:
                raise serializers.ValidationError({'maintainer_id': '维护人不存在'})
        serializer.save(author=maintainer, project=project, module=module)


AUTOMATION_CASE_TYPES = {
    'ui_test_case': {
        'label': 'UI自动化用例',
        'detail_url': '/ui-automation/test-cases',
        'query_parameter': 'test_case_id',
    },
    'api_scenario_case': {
        'label': '接口测试场景用例',
        'detail_url': '/api-testing/automation',
        'query_parameter': 'scenario_case_id',
    },
}


def get_automation_target_queryset(case_type, user, workspace_project_id):
    """Return targets the user can access inside the formal case's project."""
    from django.db.models import Q

    if case_type == 'ui_test_case':
        from apps.ui_automation.models import TestCase as UiTestCase, UiProject

        projects = UiProject.objects.filter(
            Q(owner=user) | Q(members=user),
            workspace_project_id=workspace_project_id,
        ).distinct()
        return UiTestCase.objects.filter(project__in=projects).select_related('project')

    if case_type == 'api_scenario_case':
        from apps.api_testing.models import ApiProject, ScenarioCase

        projects = ApiProject.objects.filter(
            Q(owner=user) | Q(members=user),
            workspace_project_id=workspace_project_id,
        ).distinct()
        return ScenarioCase.objects.filter(project__in=projects).select_related('project')

    return None


def get_automation_target_folders(case_type, user, workspace_project_id):
    """Return folders belonging to linkable automation projects."""
    from django.db.models import Q

    if case_type == 'ui_test_case':
        from apps.ui_automation.models import TestCaseFolder, UiProject

        projects = UiProject.objects.filter(
            Q(owner=user) | Q(members=user),
            workspace_project_id=workspace_project_id,
        ).distinct()
        return TestCaseFolder.objects.filter(project__in=projects).select_related('project')

    if case_type == 'api_scenario_case':
        from apps.api_testing.models import ApiProject, ScenarioCaseFolder

        projects = ApiProject.objects.filter(
            Q(owner=user) | Q(members=user),
            workspace_project_id=workspace_project_id,
        ).distinct()
        return ScenarioCaseFolder.objects.filter(project__in=projects).select_related('project')

    return None


def get_automation_links_for_cases(cases, user):
    """Resolve target names for one page of formal test cases without per-row queries."""
    if not cases:
        return {}

    cases_by_id = {case.id: case for case in cases}
    links = list(
        TestCaseAutomationLink.objects.filter(test_case_id__in=cases_by_id)
        .order_by('id')
    )
    links_by_type = {}
    for link in links:
        links_by_type.setdefault(link.case_type, []).append(link)

    result = {case_id: [] for case_id in cases_by_id}
    for case_type, type_links in links_by_type.items():
        type_config = AUTOMATION_CASE_TYPES.get(case_type)
        if not type_config:
            continue
        targets = {}
        workspace_ids = {cases_by_id[link.test_case_id].project_id for link in type_links}
        for workspace_id in workspace_ids:
            workspace_links = [
                link for link in type_links
                if cases_by_id[link.test_case_id].project_id == workspace_id
            ]
            queryset = get_automation_target_queryset(case_type, user, workspace_id)
            if queryset is None:
                continue
            target_ids = {link.object_id for link in workspace_links}
            targets.update({(workspace_id, target.id): target for target in queryset.filter(id__in=target_ids)})

        for link in type_links:
            workspace_id = cases_by_id[link.test_case_id].project_id
            target = targets.get((workspace_id, link.object_id))
            target_exists = bool(target and target.project.workspace_project_id == workspace_id)
            detail_url = None
            target_name = ''
            if target_exists:
                detail_url = (
                    f"{type_config['detail_url']}?"
                    f"{type_config['query_parameter']}={target.id}"
                )
                target_name = target.name
            result[link.test_case_id].append({
                'id': link.id,
                'type': link.case_type,
                'type_label': type_config['label'],
                'object_id': link.object_id,
                'target_name': target_name,
                'target_exists': target_exists,
                'detail_url': detail_url,
            })
    return result


def get_automation_summary(queryset, total=None):
    """统计当前筛选结果中的自动化关联情况，分母排除不可自动化用例。

    total 为调用方已知的结果总数（如分页器的 count），传入后不再重复统计。
    """
    if total is None:
        total = queryset.count()
    automatable_total = queryset.filter(automatability=True).count()
    linked_counts = {
        case_type: TestCaseAutomationLink.objects.filter(
            test_case__in=queryset,
            case_type=case_type,
        ).values('test_case_id').distinct().count()
        for case_type in ('ui_test_case', 'api_scenario_case')
    }

    def rate(linked_count):
        return round(linked_count / automatable_total * 100, 1) if automatable_total else 0

    return {
        'total': total,
        'automatable_total': automatable_total,
        'ui_linked': linked_counts['ui_test_case'],
        'api_linked': linked_counts['api_scenario_case'],
        'ui_rate': rate(linked_counts['ui_test_case']),
        'api_rate': rate(linked_counts['api_scenario_case']),
    }


class TestCaseAutomationOptionsPagination(pagination.PageNumberPagination):
    page_size = 20
    page_size_query_param = 'page_size'
    max_page_size = 100


class TestCaseAutomationOptionsView(APIView):
    """List linkable UI or API automation cases for a formal test case."""

    permission_classes = [permissions.IsAuthenticated]
    pagination_class = TestCaseAutomationOptionsPagination

    def get(self, request, pk):
        test_case = TestCase.objects.filter(
            pk=pk,
            project__in=get_user_accessible_projects(request.user),
        ).select_related('project').first()
        if not test_case:
            return Response({'detail': '测试用例不存在或无权访问'}, status=status.HTTP_404_NOT_FOUND)

        case_type = request.query_params.get('type')
        if case_type not in AUTOMATION_CASE_TYPES:
            return Response({'type': '请选择有效的自动化用例类型'}, status=status.HTTP_400_BAD_REQUEST)

        queryset = get_automation_target_queryset(case_type, request.user, test_case.project_id)
        if queryset is None:
            return Response({'type': '不支持的自动化用例类型'}, status=status.HTTP_400_BAD_REQUEST)
        search = request.query_params.get('search', '').strip()
        if search:
            queryset = queryset.filter(name__icontains=search)
        queryset = queryset.order_by('name', 'id')

        paginator = self.pagination_class()
        page = paginator.paginate_queryset(queryset, request, view=self)
        results = [{
            'id': target.id,
            'name': target.name,
            'project_id': target.project_id,
            'project_name': target.project.name,
            'folder_id': target.folder_id,
            'updated_at': target.updated_at,
        } for target in page]
        response = paginator.get_paginated_response(results)
        folders = get_automation_target_folders(case_type, request.user, test_case.project_id)
        response.data['folders'] = [{
            'id': folder.id,
            'project_id': folder.project_id,
            'project_name': folder.project.name,
            'parent_id': folder.parent_id,
            'name': folder.name,
        } for folder in folders.order_by('project_id', 'name', 'id')]
        return response


class TestCaseAutomationLinkView(APIView):
    """Manage typed automation links for one formal test case."""

    permission_classes = [permissions.IsAuthenticated]

    def get_test_case(self, request, pk):
        return TestCase.objects.filter(
            pk=pk,
            project__in=get_user_accessible_projects(request.user),
        ).select_related('project').first()

    def get(self, request, pk):
        test_case = self.get_test_case(request, pk)
        if not test_case:
            return Response({'detail': '测试用例不存在或无权访问'}, status=status.HTTP_404_NOT_FOUND)
        links = get_automation_links_for_cases([test_case], request.user).get(test_case.id, [])
        return Response(links)

    def post(self, request, pk):
        test_case = self.get_test_case(request, pk)
        if not test_case:
            return Response({'detail': '测试用例不存在或无权访问'}, status=status.HTTP_404_NOT_FOUND)

        case_type = request.data.get('type')
        object_id = request.data.get('object_id')
        if case_type not in AUTOMATION_CASE_TYPES:
            return Response({'type': '请选择有效的自动化用例类型'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            object_id = int(object_id)
            if object_id <= 0:
                raise ValueError
        except (TypeError, ValueError):
            return Response({'object_id': '请选择有效的自动化用例'}, status=status.HTTP_400_BAD_REQUEST)

        target = get_automation_target_queryset(case_type, request.user, test_case.project_id).filter(
            pk=object_id
        ).first()
        if not target:
            return Response({'object_id': '目标用例不存在、项目不匹配或无权访问'}, status=status.HTTP_404_NOT_FOUND)

        from django.db import IntegrityError

        try:
            with transaction.atomic():
                link = TestCaseAutomationLink.objects.create(
                    test_case=test_case,
                    case_type=case_type,
                    object_id=target.id,
                    linked_by=request.user,
                )
        except IntegrityError:
            return Response({'detail': '该类型已关联用例，请先解除现有关联'}, status=status.HTTP_409_CONFLICT)

        links = get_automation_links_for_cases([test_case], request.user).get(test_case.id, [])
        created = next((item for item in links if item['id'] == link.id), None)
        return Response(created, status=status.HTTP_201_CREATED)

    def delete(self, request, pk, link_id):
        test_case = self.get_test_case(request, pk)
        if not test_case:
            return Response({'detail': '测试用例不存在或无权访问'}, status=status.HTTP_404_NOT_FOUND)
        link = TestCaseAutomationLink.objects.filter(id=link_id, test_case=test_case).first()
        if not link:
            return Response({'detail': '关联不存在'}, status=status.HTTP_404_NOT_FOUND)
        link.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

class TestCaseDetailView(generics.RetrieveUpdateDestroyAPIView):
    queryset = TestCase.objects.all()
    permission_classes = [permissions.IsAuthenticated]
    
    def get_serializer_class(self):
        if self.request.method in ['PUT', 'PATCH']:
            return TestCaseUpdateSerializer
        return TestCaseSerializer
    
    def get_queryset(self):
        user = self.request.user
        accessible_projects = get_user_accessible_projects(user)
        return TestCase.objects.filter(
            project__in=accessible_projects
        ).select_related(
            'author', 'assignee', 'project'
        ).prefetch_related(
            'versions', 'step_details', 'attachments', 'comments'
        )
    
    def get_user_accessible_projects(self, user):
        """获取用户有权限访问的项目"""
        return get_user_accessible_projects(user)
    
    def perform_update(self, serializer):
        user = self.request.user
        project_id = self.request.data.get('project_id')
        
        maintainer_id = serializer.validated_data.pop('maintainer_id', None)
        module_id = serializer.validated_data.pop('module_id', None)
        project = None
        if project_id:
            # 检查指定的项目是否存在且用户有权限
            accessible_projects = self.get_user_accessible_projects(user)
            try:
                project = accessible_projects.get(id=project_id)
            except Project.DoesNotExist:
                raise serializers.ValidationError({'project_id': '项目不存在或无权访问'})
        project = project or serializer.instance.project
        module = validate_module_for_project(module_id, project) if module_id is not None else serializer.instance.module
        if module and module.project_id != project.id:
            if project_id:
                module = None
            else:
                raise serializers.ValidationError({'module_id': '模块不属于当前项目'})
        save_kwargs = {}
        if project_id and project is not None:
            save_kwargs['project'] = project
            save_kwargs['module'] = module
        elif module_id is not None:
            save_kwargs['module'] = module
        if maintainer_id is not None:
            from apps.projects.models import ProjectMember
            if maintainer_id != project.owner_id and not ProjectMember.objects.filter(project=project, user_id=maintainer_id).exists():
                raise serializers.ValidationError({'maintainer_id': '维护人必须是项目成员'})
            maintainer = User.objects.filter(id=maintainer_id).first()
            if not maintainer:
                raise serializers.ValidationError({'maintainer_id': '维护人不存在'})
            save_kwargs['author'] = maintainer
        serializer.save(**save_kwargs)


class TestCaseNotesImageUploadView(APIView):
    """上传备注图片，备注正文只保存附件 URL，避免把图片 Base64 放进更新请求。"""

    permission_classes = [permissions.IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request, pk):
        testcase = TestCase.objects.filter(
            pk=pk,
            project__in=get_user_accessible_projects(request.user),
        ).first()
        if not testcase:
            return Response({'detail': '用例不存在或无权访问'}, status=status.HTTP_404_NOT_FOUND)

        upload = request.FILES.get('file')
        if not upload or upload.content_type not in {'image/png', 'image/jpeg', 'image/gif', 'image/webp'}:
            return Response({'detail': '只支持 PNG、JPEG、GIF 和 WebP 图片'}, status=status.HTTP_400_BAD_REQUEST)
        if upload.size > 10 * 1024 * 1024:
            return Response({'detail': '图片大小不能超过 10MB'}, status=status.HTTP_400_BAD_REQUEST)

        attachment = TestCaseAttachment.objects.create(
            testcase=testcase,
            name=upload.name,
            file=upload,
            uploaded_by=request.user,
        )
        return Response({'url': attachment.file.url}, status=status.HTTP_201_CREATED)


class TestCaseImportTemplateDownloadView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        template_stream = TestCaseImportTemplateService.build_template()
        return FileResponse(
            template_stream,
            as_attachment=True,
            filename='testcase_import_template.xlsx',
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )


class TestCaseImportRecordListCreateView(generics.ListCreateAPIView):
    permission_classes = [permissions.IsAuthenticated]
    pagination_class = TestCaseImportRecordPagination
    parser_classes = [MultiPartParser, FormParser]

    def get_serializer_class(self):
        return TestCaseImportRecordListSerializer

    def get_queryset(self):
        return TestCaseImportRecord.objects.filter(
            project__in=get_user_accessible_projects(self.request.user)
        ).select_related('project', 'created_by')

    def create(self, request, *args, **kwargs):
        project_id = request.data.get('project_id')
        import_file = request.FILES.get('file')

        if not project_id:
            return Response({'error': '请选择导入项目'}, status=status.HTTP_400_BAD_REQUEST)
        if not import_file:
            return Response({'error': '请上传 Excel 文件'}, status=status.HTTP_400_BAD_REQUEST)
        if not import_file.name.lower().endswith('.xlsx'):
            return Response({'error': '仅支持 .xlsx 格式文件'}, status=status.HTTP_400_BAD_REQUEST)

        accessible_projects = get_user_accessible_projects(request.user)
        try:
            project = accessible_projects.get(id=project_id)
        except Project.DoesNotExist:
            return Response({'error': '项目不存在或无权限访问'}, status=status.HTTP_403_FORBIDDEN)

        record = TestCaseImportRecord.objects.create(
            import_no=TestCaseExcelImportService.generate_import_no(),
            project=project,
            import_file=import_file,
            created_by=request.user,
            template_version=TEMPLATE_VERSION
        )

        from apps.core.task_queue import enqueue_task
        task_id = enqueue_task(import_testcases_from_excel, record.id)
        record.celery_task_id = task_id
        record.save(update_fields=['celery_task_id', 'updated_at'])

        serializer = self.get_serializer(record)
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class TestCaseImportRecordDetailView(generics.RetrieveAPIView):
    permission_classes = [permissions.IsAuthenticated]
    serializer_class = TestCaseImportRecordDetailSerializer
    queryset = TestCaseImportRecord.objects.select_related('project', 'created_by')

    def get_queryset(self):
        return super().get_queryset().filter(
            project__in=get_user_accessible_projects(self.request.user)
        )


class TestCaseImportFailureReportDownloadView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, pk):
        record = TestCaseImportRecord.objects.filter(
            pk=pk,
            project__in=get_user_accessible_projects(request.user)
        ).first()

        if not record:
            return Response({'error': '导入记录不存在'}, status=status.HTTP_404_NOT_FOUND)
        if not record.failure_report_file:
            return Response({'error': '当前记录没有失败明细文件'}, status=status.HTTP_404_NOT_FOUND)

        return FileResponse(
            record.failure_report_file.open('rb'),
            as_attachment=True,
            filename=record.failure_report_file.name.split('/')[-1],
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
