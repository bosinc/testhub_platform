"""Project access, ownership checks and execution-time identity refresh."""

from contextlib import contextmanager
import hashlib

from django.contrib.auth import get_user_model
from django.core.exceptions import ObjectDoesNotExist
from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from rest_framework.exceptions import PermissionDenied, ValidationError

from .models import ApiProject, ApiRequest, ScenarioCase, ScenarioStep, TestSuiteItem


def deny(message='没有脚本操作权限'):
    raise PermissionDenied({'code': 'SCRIPT_PERMISSION_DENIED', 'detail': message})


def _require_active_user(user):
    if not user or not user.pk or not get_user_model().objects.filter(pk=user.pk, is_active=True).exists():
        deny('执行用户无效或已停用')


def accessible_projects(user):
    """Return active projects visible to an owner or member without a M2M join."""
    if not user or not user.is_authenticated or not user.is_active:
        return ApiProject.objects.none()
    memberships = ApiProject.members.through.objects.filter(
        apiproject_id=OuterRef('pk'), user_id=user.pk)
    return ApiProject.objects.exclude(workspace_project__is_deleted=True).filter(
        Q(owner_id=user.pk) | Exists(memberships))


def accessible_requests(user):
    if not user or not user.is_authenticated or not user.is_active:
        return ApiRequest.objects.none()
    return ApiRequest.objects.filter(
        Q(pk__in=ApiRequest.objects.in_projects(accessible_projects(user)))
        | Q(project__isnull=True, created_by=user))


def project_access(user, project_id):
    _require_active_user(user)
    project = accessible_projects(user).filter(pk=project_id).first()
    if not project:
        deny('没有目标项目的访问权限')
    return project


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


def _resource_project_id(instance):
    return instance.project_id if instance else None


@contextmanager
def locked_ownership_write(instance, attrs):
    """Lock projects before the resource row and refresh submitted relationships."""
    source_project_id = _resource_project_id(instance)
    collection = attrs.get('collection')
    collection_project_id = collection.project_id if collection else None
    project = attrs.get('project')
    with project_locks(source_project_id, collection_project_id, project.pk if project else None):
        if instance is not None:
            try:
                instance = type(instance).objects.select_for_update().get(pk=instance.pk)
            except ObjectDoesNotExist as exc:
                raise ValidationError({'project': '资源已删除，请刷新页面'}) from exc
            if _resource_project_id(instance) != source_project_id:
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
            deny('执行资源归属已经变化')
        if current_project is None and isinstance(resource, ApiRequest):
            if not current_user or not current or current.created_by_id != current_user.pk:
                deny('没有接口请求的访问权限')
        else:
            project_access(current_user, current_project)
    return authorize


def audit_scripts(user, resource, dto):
    from .utils import log_operation
    if not any(source.strip() for source in dto['scripts'].values()):
        return
    # Record script changes without writing source code to the operation log.
    hashes = {key: hashlib.sha256(value.encode()).hexdigest() for key, value in dto['scripts'].items()}
    log_operation(operation_type='edit', resource_type='request', resource_id=resource.pk,
                  resource_name=resource.name, user=user,
                  description=f"脚本更新 language={dto['script_language']} hash={hashes}")


def check_request_ownership(user, instance, attrs):
    collection = attrs.get('collection', instance.collection if instance else None)
    source_project_id = _resource_project_id(instance)
    if source_project_id is not None:
        project_access(user, source_project_id)
    elif instance is not None or collection is None:
        _require_active_user(user)
        if instance is not None and instance.created_by_id != user.pk:
            deny('没有接口请求的访问权限')
    project = attrs.get('project')
    if collection and project and project.pk != collection.project_id:
        raise ValidationError({'project': '集合不属于所选项目'})
    if project and project.pk != source_project_id:
        project_access(user, project.pk)
    if collection is not None and collection.project_id != source_project_id:
        project_access(user, collection.project_id)


def collection_is_ancestor_of(ancestor, node):
    """Include the node itself when checking for circular parent links."""
    seen = set()
    while node is not None and node.pk not in seen:
        if node.pk == ancestor.pk:
            return True
        seen.add(node.pk)
        node = node.parent
    return False


def check_collection_ownership(user, instance, attrs):
    project = attrs.get('project', instance.project if instance else None)
    project_access(user, project.pk)
    moving = instance is not None and project.pk != instance.project_id
    if moving:
        project_access(user, instance.project_id)
    parent = attrs.get('parent', instance.parent if instance else None)
    if parent and parent.project_id != project.pk:
        raise ValidationError({'parent': '父集合必须属于目标项目'})
    if instance and parent and collection_is_ancestor_of(instance, parent):
        raise ValidationError({'parent': ['不能把集合移动到自身或其子目录下']})
    # Moving a parent alone must not leave children in another project.
    if moving and (instance.children.exists() or instance.requests.exists()):
        raise ValidationError({'project': '含请求或子集合时请先迁移内容，不支持隐式迁移关联资源'})


def check_scenario_ownership(user, instance, attrs):
    project = attrs.get('project', instance.project if instance else None)
    project_access(user, project.pk)
    moving = instance is not None and instance.project_id != project.pk
    if moving:
        project_access(user, instance.project_id)
    folder = attrs.get('folder', instance.folder if instance else None)
    environment = attrs.get('environment', instance.environment if instance else None)
    if folder and folder.project_id != project.pk:
        raise ValidationError({'folder': '文件夹必须属于目标项目'})
    if environment and environment.scope == 'LOCAL' and environment.project_id != project.pk:
        raise ValidationError({'environment': '环境必须属于目标项目'})
    if moving:
        from .scenario_service import load_definition
        nodes = load_definition(instance)
        if any(node.get('source_id') for node in nodes):
            raise ValidationError({'project': '请先解除步骤来源关联再修改项目'})
        if (ScenarioStep.objects.filter(source_type='scenario_case', source_id=str(instance.pk)).exists()
                or TestSuiteItem.objects.filter(scenario_case=instance).exists()):
            raise ValidationError({'project': '场景仍被其他场景或套件引用，不能单独迁移项目'})
