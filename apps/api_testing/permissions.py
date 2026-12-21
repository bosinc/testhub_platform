"""接口测试的项目可见范围、关联资源校验和执行授权。"""

from contextlib import contextmanager

from django.contrib.auth import get_user_model
from django.core.exceptions import ObjectDoesNotExist
from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.utils.translation import gettext_lazy as _
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError

from .models import (
    ApiProject, ApiRequest, NotificationLog, ScenarioCase, ScenarioStep, ScheduledTask, TestSuiteItem,
)


def _deny_script_permission(message):
    raise PermissionDenied({'code': 'SCRIPT_PERMISSION_DENIED', 'detail': message})


def _require_active_user(user):
    if not user or not user.pk or not get_user_model().objects.filter(pk=user.pk, is_active=True).exists():
        _deny_script_permission('执行用户无效或已停用')


def accessible_projects(user, *, owner_only=False):
    """Return active projects visible to an owner or member without a M2M join."""
    if not user or not user.is_authenticated or not user.is_active:
        return ApiProject.objects.none()
    projects = ApiProject.objects.exclude(workspace_project__is_deleted=True)
    if owner_only:
        return projects.filter(owner_id=user.pk)
    memberships = ApiProject.members.through.objects.filter(
        apiproject_id=OuterRef('pk'), user_id=user.pk)
    return projects.filter(Q(owner_id=user.pk) | Exists(memberships))


def can_access_project(user, project_id):
    return accessible_projects(user).filter(pk=project_id).exists()


def accessible_requests(user, *, include_personal=True):
    """接口和历史记录共用项目范围，个人请求只对创建者开放。"""
    if not user or not user.is_authenticated or not user.is_active:
        return ApiRequest.objects.none()
    scope = Q(project_id__in=accessible_projects(user))
    if include_personal:
        scope |= Q(project__isnull=True, created_by=user)
    return ApiRequest.objects.filter(scope)


def accessible_scoped_resources(queryset, user):
    """环境和数据库连接允许读取全局项及可访问项目的局部项。"""
    return queryset.filter(Q(scope='GLOBAL') | Q(scope='LOCAL', project__in=accessible_projects(user)))


def require_superuser(user, message):
    if not user or not user.is_superuser:
        raise PermissionDenied(message)


def require_database_project_owner(user, project_id):
    """项目成员可使用连接，只有可访问项目的负责人可管理凭据。"""
    if not accessible_projects(user, owner_only=True).filter(pk=project_id).exists():
        raise PermissionDenied('只有项目负责人可以配置项目级数据库连接')


def project_access(user, project_id):
    _require_active_user(user)
    project = accessible_projects(user).filter(pk=project_id).first()
    if not project:
        _deny_script_permission('没有目标项目的访问权限')
    return project


def check_execution_environment(user, environment, project_id):
    """执行时重新核对项目和局部环境归属，并保留字段级错误。"""
    def reject(field, message, exception=ValidationError):
        raise exception({'errors': {field: [message]}})

    if environment.scope == 'LOCAL':
        if project_id is None:
            reject('project_id', _('局部环境必须指定当前项目'))
        if environment.project_id != project_id:
            reject('environment_id', _('环境不属于当前项目'), PermissionDenied)
    elif environment.scope != 'GLOBAL':
        reject('environment_id', _('环境作用域无效'))

    # Query projects again so cached foreign keys cannot bypass soft deletion
    # or membership changes between resolution and snapshot creation.
    project_ids = {pk for pk in (project_id, environment.project_id) if pk is not None}
    for pk in project_ids:
        try:
            project = ApiProject.all_objects.select_related('workspace_project').annotate(
                can_access=Exists(accessible_projects(user).filter(pk=OuterRef('pk'))),
            ).get(pk=pk)
        except ApiProject.DoesNotExist:
            reject('project_id', _('关联项目不存在'), NotFound)
        if project.is_deleted or (project.workspace_project_id and project.workspace_project.is_deleted):
            reject('project_id', _('不能访问已删除项目的环境'), PermissionDenied)
        if pk == project_id and not project.can_access:
            reject('environment_id', _('没有项目环境访问权限'), PermissionDenied)


def accessible_scheduled_tasks(user, *, queryset=None, for_notification_management=False):
    """定时任务和通知日志按可访问项目及本人创建的个人请求过滤。"""
    if queryset is None:
        queryset = ScheduledTask.objects.all()
    projects = accessible_projects(user)
    if for_notification_management:
        # 独立通知设置仅供任务创建者或关联套件的项目成员管理。
        queryset = queryset.filter(Q(created_by=user) | Q(test_suite__project__in=projects))
    queryset = queryset.filter(
        Q(environment__isnull=True) | Q(environment__scope='GLOBAL')
        | Q(environment__project__in=projects)
    )
    # 批量校验 JSON 中的全部目标，只有所有目标均可访问时才返回任务及其日志。
    visible_ids = []
    for task_type, field, resources in (
        ('API_REQUEST', 'api_requests', accessible_requests(user)),
        ('SCENARIO_CASE', 'scenario_cases', ScenarioCase.objects.filter(project__in=projects)),
    ):
        tasks = list(queryset.filter(task_type=task_type).order_by().values_list('pk', field))
        target_ids = {pk for _, targets in tasks for pk in targets or []}
        visible_targets = set(resources.filter(pk__in=target_ids).values_list('pk', flat=True))
        visible_ids.extend(pk for pk, targets in tasks if targets and visible_targets.issuperset(targets))
    return queryset.filter(
        Q(task_type='TEST_SUITE', test_suite__project__in=projects) | Q(pk__in=visible_ids)
    )


def require_notification_task_management(user, task_id):
    candidates = ScheduledTask.objects.filter(pk=task_id)
    if not accessible_scheduled_tasks(user, queryset=candidates, for_notification_management=True).exists():
        raise PermissionDenied('没有该任务的通知配置管理权限')


def _scheduled_task_scope(instance, attrs):
    """返回任务要求可访问的项目及个人请求创建者。"""
    def value(field):
        return attrs[field] if field in attrs else getattr(instance, field, None)

    projects, owners = set(), set()
    task_type = value('task_type')
    if task_type == 'TEST_SUITE':
        if suite := value('test_suite'):
            projects.add(suite.project_id)
    elif task_type == 'SCENARIO_CASE':
        projects.update(ScenarioCase.objects.filter(pk__in=value('scenario_cases') or []).values_list(
            'project_id', flat=True,
        ))
    elif task_type == 'API_REQUEST':
        rows = ApiRequest.objects.filter(pk__in=value('api_requests') or []).values_list(
            'project_id', 'created_by_id',
        )
        for project_id, owner_id in rows:
            if project_id is None:
                owners.add(owner_id)
            else:
                projects.add(project_id)

    environment = value('environment')
    if environment and environment.scope == 'LOCAL':
        projects.add(environment.project_id)
    return projects, owners


def _can_access_task_scope(user, projects, owners):
    return owners <= {user.pk} and accessible_projects(user).filter(pk__in=projects).count() == len(projects)


def check_scheduled_task_configuration(user, instance, attrs):
    """校验新配置对操作者、自动执行者及已有日志的影响。"""
    projects, owners = _scheduled_task_scope(instance, attrs)
    if not _can_access_task_scope(user, projects, owners):
        raise PermissionDenied('没有任务目标或执行环境的访问权限')
    if instance is None:
        return

    old_projects, old_owners = _scheduled_task_scope(instance, {})
    if (projects, owners) == (old_projects, old_owners):
        return

    # 自动调度使用创建者身份，变更范围时需要保留创建者的执行权限。
    if not _can_access_task_scope(instance.created_by, projects, owners):
        raise ValidationError('任务创建者没有新目标或执行环境的访问权限')

    # 防止通过重新绑定目标或环境把以往的执行结果和通知共享到其他项目。
    if (old_projects - projects or old_owners - owners) and (
        instance.last_run_time
        or instance.execution_logs.exists()
        or NotificationLog.objects.filter(task=instance).exists()
    ):
        raise ValidationError('已有执行或通知记录的任务不能扩大原有数据的可见范围')


@contextmanager
def project_locks(*project_ids):
    """All ownership and script writers lock projects first, in ascending order.

    The project row serializes inserts as well as updates, avoiding phantom
    children when a collection subtree is inspected during an ownership move.
    """
    with transaction.atomic():
        list(ApiProject.objects.select_for_update().filter(
            pk__in=sorted({value for value in project_ids if value})).order_by('pk'))
        yield


@contextmanager
def locked_ownership_write(instance, attrs):
    """Lock projects before the resource row and refresh submitted relationships."""
    source_project_id = getattr(instance, 'project_id', None)
    collection = attrs.get('collection')
    collection_project_id = collection.project_id if collection else None
    project = attrs.get('project')
    with project_locks(source_project_id, collection_project_id, project.pk if project else None):
        if instance is not None:
            try:
                instance = type(instance).objects.select_for_update().get(pk=instance.pk)
            except ObjectDoesNotExist as exc:
                raise ValidationError({'project': '资源已删除，请刷新页面'}) from exc
            if instance.project_id != source_project_id:
                raise ValidationError({'project': '资源归属已变化，请重新提交'})

        # Submitted related objects may have been loaded before a concurrent move.
        for field in ('collection', 'parent', 'folder', 'environment'):
            related = attrs.get(field)
            if related is not None:
                try:
                    related.refresh_from_db()
                except ObjectDoesNotExist as exc:
                    raise ValidationError({field: '关联资源已删除，请重新提交'}) from exc
        if collection and collection.project_id != collection_project_id:
            raise ValidationError({'collection': '集合归属已变化，请重新提交'})
        yield instance


def execution_authorizer(user, project_id, *, resource=None):
    user_id = user.pk if user else None

    def authorize():
        current_user = get_user_model().objects.filter(pk=user_id, is_active=True).first()
        current_project = project_id
        if isinstance(resource, ApiRequest):
            current = ApiRequest.objects.select_related('collection').filter(pk=resource.pk).first()
            current_project = current.project_id if current else None
        elif isinstance(resource, ScenarioCase):
            current = ScenarioCase.objects.filter(pk=resource.pk).first()
            current_project = current.project_id if current else None
        if current_project != project_id:
            _deny_script_permission('执行资源归属已经变化')
        if current_project is None and isinstance(resource, ApiRequest):
            if not current_user or not current or current.created_by_id != current_user.pk:
                _deny_script_permission('没有接口请求的访问权限')
        else:
            project_access(current_user, current_project)
    return authorize


def check_request_ownership(user, instance, attrs):
    collection = attrs.get('collection', instance.collection if instance else None)
    source_project_id = getattr(instance, 'project_id', None)
    if source_project_id is not None:
        project_access(user, source_project_id)
    elif instance is not None or collection is None:
        _require_active_user(user)
        if instance is not None and instance.created_by_id != user.pk:
            _deny_script_permission('没有接口请求的访问权限')
    project = attrs.get('project')
    if collection and project and project.pk != collection.project_id:
        raise ValidationError({'project': '集合不属于所选项目'})
    target_project_id = project.pk if project else getattr(collection, 'project_id', source_project_id)
    if target_project_id != source_project_id:
        project_access(user, target_project_id)


def _collection_is_ancestor_of(ancestor, node):
    """Include the node itself when checking for circular parent links."""
    seen = set()
    while node is not None and node.pk not in seen:
        if node.pk == ancestor.pk:
            return True
        seen.add(node.pk)
        node = node.parent
    return False


def _check_project_move(user, instance, attrs):
    """校验目标项目，跨项目迁移时同时校验原项目。"""
    project_id = attrs['project'].pk if 'project' in attrs else instance.project_id
    project_access(user, project_id)
    moving = instance is not None and instance.project_id != project_id
    if moving:
        project_access(user, instance.project_id)
    return project_id, moving


def check_collection_ownership(user, instance, attrs):
    project_id, moving = _check_project_move(user, instance, attrs)
    parent = attrs.get('parent', instance.parent if instance else None)
    if parent and parent.project_id != project_id:
        raise ValidationError({'parent': '父集合必须属于目标项目'})
    if instance and parent and _collection_is_ancestor_of(instance, parent):
        raise ValidationError({'parent': ['不能把集合移动到自身或其子目录下']})
    # Moving a parent alone must not leave children in another project.
    if moving and (instance.children.exists() or instance.requests.exists()):
        raise ValidationError({'project': '含请求或子集合时请先迁移内容，不支持隐式迁移关联资源'})


def check_scenario_ownership(user, instance, attrs):
    project_id, moving = _check_project_move(user, instance, attrs)
    folder = attrs.get('folder', instance.folder if instance else None)
    environment = attrs.get('environment', instance.environment if instance else None)
    if folder and folder.project_id != project_id:
        raise ValidationError({'folder': '文件夹必须属于目标项目'})
    if environment and environment.scope == 'LOCAL' and environment.project_id != project_id:
        raise ValidationError({'environment': '环境必须属于目标项目'})
    if moving:
        from .scenario_service import load_definition
        nodes = load_definition(instance)
        if any(node.get('source_id') for node in nodes):
            raise ValidationError({'project': '请先解除步骤来源关联再修改项目'})
        if (ScenarioStep.objects.filter(source_type='scenario_case', source_id=str(instance.pk)).exists()
                or TestSuiteItem.objects.filter(scenario_case=instance).exists()):
            raise ValidationError({'project': '场景仍被其他场景或套件引用，不能单独迁移项目'})
