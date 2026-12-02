"""Request DTO normalization and environment-relative URL construction.

Normalizing what a request is and deciding which environment it points at are two
halves of one contract: the DTO validator rejects any path the URL builder would
refuse, and the URL builder normalizes path parameters through the DTO rules.
Keeping them together makes the dependency run one way instead of in a cycle.
"""

import base64
import binascii
from copy import deepcopy
import json
import math
import re
from urllib.parse import quote, unquote, urlsplit, urlunsplit

from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import URLValidator
from django.utils.translation import gettext_lazy as _
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError

from .models import ApiProject, Environment
from .scripting import DEFAULT_SCRIPT_LANGUAGE, STAGES, normalize_scripts


def _error(field, message, exception=ValidationError):
    """Raise a field-scoped validation error; callers choose the DRF exception."""
    raise exception({'errors': {field: [message]}})


REQUEST_FIELDS = (
    'method', 'url', 'request_type', 'headers', 'params', 'path_params',
    'body', 'auth', 'scripts', 'script_language', 'assertions', 'extractors', 'settings',
)
DEFAULT_SETTINGS = {
    'timeout': 30, 'connect_timeout': 5, 'verify_ssl': True, 'follow_redirects': True,
}
DEFAULT_REQUEST = {
    'method': 'GET', 'url': '', 'request_type': 'HTTP', 'headers': [], 'params': [],
    'path_params': [], 'body': {'type': 'none'}, 'auth': {'type': 'none'},
    'scripts': {stage: '' for stage in STAGES}, 'script_language': DEFAULT_SCRIPT_LANGUAGE,
    'assertions': [],
    'extractors': [], 'settings': DEFAULT_SETTINGS,
}
ENTRY_TYPES = {'string', 'text', 'number', 'integer', 'boolean', 'json'}

def _object(value, field, allowed):
    if not isinstance(value, dict):
        _error(field, _('必须是对象'))
    unknown = value.keys() - allowed
    if unknown:
        _error(field, _('不支持的字段: %(fields)s') % {'fields': ', '.join(sorted(map(str, unknown)))})


def _json_value(value, field):
    try:
        json.dumps(value, allow_nan=False)
    except (TypeError, ValueError, OverflowError):
        _error(field, _('必须是有效的JSON值'))


def normalize_file(value, field):
    """Files contain bytes, never a local file-system path or an arbitrary URL."""
    fields = {'filename', 'content_base64', 'content_type'}
    _object(value, field, fields)
    if value.keys() != fields or not all(isinstance(value[key], str) for key in fields):
        _error(field, _('文件必须包含filename、content_base64、content_type字符串'))
    filename = value['filename']
    if (not filename or filename in ('.', '..') or '/' in filename or '\\' in filename
            or ':' in filename or any(ord(char) < 32 or ord(char) == 127 for char in filename)):
        _error(field, _('filename必须是文件名，不能是本机路径'))
    if not value['content_type'] or any(ord(char) < 32 or ord(char) == 127 for char in value['content_type']):
        _error(field, _('content_type不能为空或包含控制字符'))
    try:
        base64.b64decode(value['content_base64'], validate=True)
    except (ValueError, binascii.Error):
        _error(field, _('content_base64必须是有效的Base64内容'))
    return deepcopy(value)


def normalize_entries(value, field, *, allow_files=False):
    """Keep order, duplicates and disabled rows; path keys are always unique.

    A blank path value is a legal draft; ``build_request_url`` rejects it on send.
    """
    if not isinstance(value, list):
        _error(field, _('必须使用有序条目列表，不接受字典'))
    result = []
    seen = set()
    for index, source in enumerate(value):
        location = f'{field}.{index}'
        _object(source, location, {'key', 'value', 'enabled', 'type', 'description'})
        entry = {'key': '', 'value': '', 'enabled': True, 'type': 'string', 'description': ''}
        entry.update(deepcopy(source))
        if not isinstance(entry['key'], str) or entry['enabled'] and not entry['key']:
            _error(location, _('启用条目的key必须是非空字符串'))
        if type(entry['enabled']) is not bool:
            _error(location, _('enabled必须是布尔值'))
        if not isinstance(entry['description'], str):
            _error(location, _('description必须是字符串'))
        allowed_types = ENTRY_TYPES | ({'file'} if allow_files else set())
        if not isinstance(entry['type'], str) or entry['type'] not in allowed_types:
            _error(location, _('不支持的条目类型'))
        data = entry['value']
        if entry['type'] == 'file':
            entry['value'] = normalize_file(data, location + '.value')
        elif entry['type'] in ('number', 'integer') and isinstance(data, bool):
            _error(location, _('布尔值不能用作数字'))
        elif entry['type'] != 'json' and isinstance(data, (dict, list)):
            _error(location, _('结构化条目值必须使用json类型'))
        _json_value(entry['value'], location + '.value')
        if field == 'path_params':
            if not entry['key'] or entry['key'] in seen:
                _error(location, _('路径参数key不能为空或重复，包括禁用条目'))
            seen.add(entry['key'])
            if isinstance(data, (dict, list)):
                _error(location, _('路径参数值必须是标量'))
        result.append(entry)
    return result


def _body(value):
    _object(value, 'body', {'type', 'data'})
    kind = value.get('type', 'none')
    if not isinstance(kind, str) or kind not in (
            'none', 'json', 'raw', 'form-data', 'x-www-form-urlencoded', 'binary'):
        _error('body.type', _('不支持的请求体类型'))
    if kind == 'none':
        if 'data' in value:
            _error('body', _('none请求体不能包含data'))
        return {'type': 'none'}
    if kind in ('form-data', 'x-www-form-urlencoded'):
        data = normalize_entries(value.get('data', []), 'body.data', allow_files=kind == 'form-data')
    elif kind == 'binary':
        data = normalize_file(value.get('data'), 'body.data')
    elif kind == 'raw':
        data = value.get('data', '')
        if not isinstance(data, str):
            _error('body.data', _('raw请求体必须是字符串'))
    else:
        data = deepcopy(value.get('data', {}))
        _json_value(data, 'body.data')
    return {'type': kind, 'data': data}


def _auth(value):
    if not isinstance(value, dict):
        _error('auth', _('认证配置必须是对象'))
    kind = value.get('type', 'none')
    defaults = {
        'none': {}, 'basic': {'username': '', 'password': ''},
        'bearer': {'token': ''}, 'api_key': {'key': '', 'value': '', 'in': 'header'},
    }
    if not isinstance(kind, str) or kind not in defaults:
        _error('auth.type', _('不支持的认证类型'))
    _object(value, 'auth', {'type'} | defaults[kind].keys())
    result = {'type': kind, **defaults[kind], **deepcopy(value)}
    if not all(isinstance(item, str) for item in result.values()):
        _error('auth', _('认证字段必须是字符串'))
    if kind == 'api_key' and result['in'] not in ('header', 'query'):
        _error('auth.in', _('API Key只能放在header或query'))
    return result


def _settings(value):
    _object(value, 'settings', DEFAULT_SETTINGS.keys())
    settings = {**DEFAULT_SETTINGS, **deepcopy(value)}
    for field, maximum in (('timeout', 300), ('connect_timeout', 60)):
        number = settings[field]
        if (isinstance(number, bool) or not isinstance(number, (int, float))
                or not 0 < number <= maximum or not math.isfinite(number)):
            _error(f'settings.{field}', _('超时必须为大于0且不超过%(maximum)s秒的数字') % {'maximum': maximum})
    for field in ('verify_ssl', 'follow_redirects'):
        if type(settings[field]) is not bool:
            _error(f'settings.{field}', _('必须是布尔值'))
    return settings


def normalize_request(data, *, check_script_syntax=True):
    """Return a complete, detached DTO; old dict-based entries are rejected."""
    _object(data, 'request', set(REQUEST_FIELDS))
    request = deepcopy(DEFAULT_REQUEST)
    request.update(deepcopy(data))
    if request['method'] not in ('GET', 'POST', 'PUT', 'DELETE', 'PATCH', 'HEAD', 'OPTIONS'):
        _error('method', _('不支持的请求方法'))
    if request['request_type'] not in ('HTTP', 'WEBSOCKET'):
        _error('request_type', _('不支持的请求类型'))
    validate_request_path(request['url'], allow_variables=True)
    for field in ('headers', 'params', 'path_params'):
        request[field] = normalize_entries(request[field], field)
    request['body'] = _body(request['body'])
    request['auth'] = _auth(request['auth'])
    request.update(normalize_scripts({**request, 'script_language': data.get('script_language')},
                                     check_syntax=check_script_syntax))
    for field in ('assertions', 'extractors'):
        if not isinstance(request[field], list):
            _error(field, _('必须是规则对象列表'))
        for index, rule in enumerate(request[field]):
            if not isinstance(rule, dict):
                _error(f'{field}.{index}', _('规则必须是对象'))
            if 'enabled' in rule and type(rule['enabled']) is not bool:
                _error(f'{field}.{index}.enabled', _('必须是布尔值'))
            _json_value(rule, f'{field}.{index}')
    request['settings'] = _settings(request['settings'])
    return request


def request_from_model(obj, overrides=None):
    """Project request model fields into the canonical request DTO."""
    data = {field: deepcopy(getattr(obj, field)) for field in REQUEST_FIELDS}
    if overrides is not None:
        _object(overrides, 'overrides', set(REQUEST_FIELDS))
        overrides = deepcopy(overrides)
        if isinstance(overrides.get('scripts'), dict):
            overrides['scripts'] = {**data['scripts'], **overrides['scripts']}
        data.update(overrides)
    return normalize_request(data)


PATH_PARAMETER_RE = re.compile(r'(?<!\{)\{([A-Za-z_][\w.-]*)\}(?!\})')
# Bare ``{{name}}`` reads from the scenario first and then the environment, the
# same as headers and bodies. Paths therefore accept both spellings.
VARIABLE_RE = re.compile(r'\{\{\s*[A-Za-z0-9_.\-\[\]]+\s*\}\}')
# A base-URL prefix may be written bare or namespaced, and one extra slash in
# front of it is tolerated.
BASE_URL_PREFIX_RE = re.compile(
    r'^(/)?\{\{\s*((?:(?:env|vars)\.)?[A-Za-z0-9_.\-\[\]]+)\s*\}\}')
BASE_URL_NAME_RE = re.compile(r'[A-Za-z_][A-Za-z0-9_-]{0,49}\Z')
BASE_URL_RESERVED_NAMES = frozenset({'base_url', 'env', 'vars', 'steps', 'loop'})
SCHEME_RE = re.compile(r'^[A-Za-z][A-Za-z0-9+.-]*:')
CONTROL_RE = re.compile(r'[\x00-\x20\x7f-\x9f]')


def _decoded_path(value, field):
    # Repeated decoding prevents nested percent-encoding from hiding traversal.
    if CONTROL_RE.search(value):
        _error(field, _('地址不能包含空白或控制字符'))
    while True:
        if '\\' in value or re.search(r'[\x00-\x1f\x7f-\x9f]', value):
            _error(field, _('地址不能包含反斜杠、空白或控制字符'))
        if '..' in value.split('/'):
            _error(field, _('地址不能包含上级路径段'))
        decoded = unquote(value)
        if decoded == value:
            return value
        value = decoded


def validate_base_url(base_url, *, require_base_url=True, error_key='base_url'):
    """Validate without resolving variables, trimming input or performing I/O."""
    if not isinstance(base_url, str):
        _error(error_key, _('前置URL必须是字符串'))
    if base_url == '' and not require_base_url:
        return base_url
    if not base_url:
        _error(error_key, _('执行前必须配置环境前置URL'))
    if any(marker in base_url for marker in ('?', '#', '{', '}')):
        _error(error_key, _('前置URL不能包含查询参数、片段或变量'))
    decoded = _decoded_path(base_url, error_key)
    try:
        parts = urlsplit(base_url)
        port = parts.port
        if (parts.scheme not in ('http', 'https') or not parts.hostname
                or parts.username is not None or parts.password is not None
                or parts.netloc.endswith(':') or (port is not None and not 1 <= port <= 65535)):
            raise ValueError
        URLValidator(schemes=['http', 'https'])(base_url)
    except (ValueError, DjangoValidationError):
        _error(error_key, _('前置URL必须是有效的HTTP/HTTPS地址且不能包含用户认证信息'))
    if '{' in decoded or '}' in decoded:
        _error(error_key, _('前置URL不能包含变量'))
    return base_url


def validate_extra_base_urls(entries, *, variables=None):
    """Validate the environment's named base URLs and return them unchanged.

    ``variables`` is the stored environment variable mapping, used to keep one
    name from meaning both an address and a plain value.
    """
    if entries in (None, ''):
        return []
    if not isinstance(entries, list):
        _error('extra_base_urls', _('其他前置URL必须是列表'))
    seen = set()
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            _error(f'extra_base_urls.{index}', _('其他前置URL必须是对象'))
        name, url = entry.get('name'), entry.get('url')
        if not isinstance(name, str) or not BASE_URL_NAME_RE.match(name):
            _error(f'extra_base_urls.{index}.name',
                   _('变量名必须以字母或下划线开头，只包含字母、数字、_ 或 -，且不超过50个字符'))
        if name in BASE_URL_RESERVED_NAMES:
            _error(f'extra_base_urls.{index}.name', _('变量名 %(name)s 是保留名称') % {'name': name})
        if name in seen:
            _error(f'extra_base_urls.{index}.name', _('变量名 %(name)s 重复') % {'name': name})
        if variables and name in variables:
            _error(f'extra_base_urls.{index}.name',
                   _('变量名 %(name)s 与环境变量同名') % {'name': name})
        seen.add(name)
        validate_base_url(url, error_key=f'extra_base_urls.{index}.url')
    return entries


def validate_request_path(path, *, allow_variables=False):
    """Accept relative draft paths; execution rejects unresolved variables."""
    if not isinstance(path, str):
        _error('url', _('请求路径必须是字符串'))
    if '?' in path or '#' in path:
        _error('url', _('请求路径不能包含查询参数或片段，请使用params'))
    checked = VARIABLE_RE.sub('variable', path) if allow_variables else path
    if '{{' in checked or '}}' in checked:
        _error('url', _('请求路径包含未解析或无效的变量'))
    decoded = _decoded_path(checked, 'url')
    if decoded != checked and ('{' in decoded or '}' in decoded):
        _error('url', _('请求路径不能包含编码后的占位符'))
    if decoded.startswith('//') or SCHEME_RE.match(decoded):
        _error('url', _('请求路径必须是相对路径；如需请求其他域名，请先在环境的“其他前置URL”中配置，再在路径开头引用'))
    without_params = PATH_PARAMETER_RE.sub('parameter', checked)
    if '{' in without_params or '}' in without_params:
        _error('url', _('请求路径包含无效的占位符'))
    return path


def resolve_request_base(url, *, default_base_url, base_urls=None):
    """Split a leading base-URL reference off a request path.

    Returns ``(base_url, path)``. A leading ``{{name}}`` (bare, ``env.`` or
    ``vars.``-namespaced, optionally preceded by one slash) selects that
    environment's named address; ``base_url`` always selects the default one.
    Any other leading placeholder, and every non-leading one, stays part of the
    path and keeps its ordinary variable meaning.
    """
    path = url if isinstance(url, str) else ''
    base_urls = base_urls or {}
    match = BASE_URL_PREFIX_RE.match(path)
    if match is None:
        return default_base_url, path
    name = match.group(2)
    bare = name.split('.', 1)[1] if name.startswith(('env.', 'vars.')) else name
    if bare == 'base_url':
        selected = default_base_url
    elif bare in base_urls:
        selected = base_urls[bare]
    else:
        return default_base_url, path
    return selected, path[match.end():]


def build_request_url(base_url, path, path_params=None, *, request_type='HTTP'):
    """Build a URL while retaining the environment's base path."""
    validate_base_url(base_url)
    validate_request_path(path)
    if request_type not in ('HTTP', 'WEBSOCKET'):
        _error('request_type', _('不支持的请求类型'))
    entries = normalize_entries([] if path_params is None else path_params, 'path_params')
    values = {entry['key']: entry['value'] for entry in entries if entry['enabled']}
    names = set(PATH_PARAMETER_RE.findall(path))
    missing = names - values.keys()
    if missing:
        _error('path_params', _('缺少启用的路径参数: %(names)s') % {'names': ', '.join(sorted(missing))})
    unused = values.keys() - names
    if unused:
        _error('path_params', _('存在未使用的启用路径参数: %(names)s') % {'names': ', '.join(sorted(unused))})
    # Drafts may store a blank value, but substituting one would silently
    # address the parent path (/users/{id} -> /users/).
    blank = sorted(key for key, value in values.items() if value is None or value == '')
    if blank:
        _error('path_params', _('启用路径参数必须提供非空值: %(names)s') % {'names': ', '.join(blank)})

    def substitute(match):
        value = str(values[match.group(1)])
        if '{{' in value or '}}' in value:
            _error('path_params', _('路径参数包含未解析的变量'))
        return quote(value, safe='')

    rendered = PATH_PARAMETER_RE.sub(substitute, path)
    # Parameter values such as '..' must not become navigation after encoding.
    decoded = _decoded_path(rendered, 'url')
    if '{{' in decoded or '}}' in decoded:
        _error('url', _('请求路径包含未解析的变量'))
    base = urlsplit(base_url)
    scheme = {'http': 'ws', 'https': 'wss'}[base.scheme] if request_type == 'WEBSOCKET' else base.scheme
    joined = base.path.rstrip('/') + '/' + rendered.lstrip('/')
    return urlunsplit((scheme, base.netloc, joined, '', ''))


def _variable_value(item):
    if isinstance(item, dict) and ('currentValue' in item or 'initialValue' in item):
        return item.get('currentValue') or item.get('initialValue', '')
    return item


def environment_variables(environment):
    """Return one value per stored variable name, in run order.

    The environment page stores each variable as ``{initialValue, currentValue}``;
    every reader (test connection, step debug, scenario run) must see the same
    value, so the rule lives here instead of in each entry point.
    """
    if environment is None:
        return {}
    return {name: _variable_value(item) for name, item in (environment.variables or {}).items()}


def environment_scope_variables(environment):
    """Variable mapping with the named base URLs and ``base_url`` merged in.

    Named addresses are readable wherever a variable is; this is what a snapshot
    hands to the executor. Without an environment the mapping is empty.
    """
    if environment is None:
        return {}
    variables = environment_variables(environment)
    entries = validate_extra_base_urls(
        getattr(environment, 'extra_base_urls', None), variables=environment.variables or {})
    for entry in entries:
        variables.setdefault(entry['name'], entry['url'])
    variables.setdefault('base_url', environment.base_url)
    return variables


class EnvironmentResolver:
    """No implicit active-environment lookup and no privileged-user bypass."""

    @staticmethod
    def _check_access(environment, *, user, project_id=None):
        if user is None or not user.is_authenticated:
            _error('environment_id', _('必须登录后才能访问环境'), PermissionDenied)
        if project_id is not None:
            project_id = EnvironmentResolver._identifier(project_id, 'project_id')
        if environment.scope == 'LOCAL':
            if project_id is None:
                _error('project_id', _('局部环境必须指定当前项目'))
            if environment.project_id != project_id:
                _error('environment_id', _('环境不属于当前项目'), PermissionDenied)
        elif environment.scope != 'GLOBAL':
            _error('environment_id', _('环境作用域无效'))

        # Query projects again so cached foreign keys cannot bypass soft deletion
        # or membership changes between resolution and snapshot creation.
        project_ids = {pk for pk in (project_id, environment.project_id) if pk is not None}
        for pk in project_ids:
            try:
                project = ApiProject.all_objects.select_related('workspace_project').get(pk=pk)
            except ApiProject.DoesNotExist:
                _error('project_id', _('关联项目不存在'), NotFound)
            if project.is_deleted or (project.workspace_project_id and project.workspace_project.is_deleted):
                _error('project_id', _('不能访问已删除项目的环境'), PermissionDenied)
            if (environment.scope == 'LOCAL' or pk == project_id) and (
                    project.owner_id != user.pk and not project.members.filter(pk=user.pk).exists()):
                _error('environment_id', _('没有项目环境访问权限'), PermissionDenied)

    @staticmethod
    def _identifier(value, field):
        if isinstance(value, bool) or not (
                isinstance(value, int) or isinstance(value, str) and re.fullmatch(r'[0-9]+', value)):
            _error(field, _('必须提供有效的正整数ID'))
        try:
            identifier = int(value)
        except (ValueError, OverflowError):
            _error(field, _('必须提供有效的正整数ID'))
        if not 1 <= identifier <= 9223372036854775807:
            _error(field, _('必须提供有效的正整数ID'))
        return identifier

    @staticmethod
    def resolve(environment_id, *, user, project_id=None, require_base_url=True):
        if environment_id is None or environment_id == '':
            _error('environment_id', _('必须明确选择环境'))
        identifier = EnvironmentResolver._identifier(environment_id, 'environment_id')
        try:
            environment = Environment.objects.get(pk=identifier)
        except Environment.DoesNotExist:
            _error('environment_id', _('环境不存在'), NotFound)
        EnvironmentResolver._check_access(environment, user=user, project_id=project_id)
        validate_base_url(environment.base_url, require_base_url=require_base_url)
        return environment

    @staticmethod
    def snapshot(environment, *, user, project_id=None, require_base_url=True):
        if not isinstance(environment, Environment) or environment.pk is None:
            _error('environment_id', _('必须提供已保存的环境'))
        EnvironmentResolver._check_access(environment, user=user, project_id=project_id)
        validate_base_url(environment.base_url, require_base_url=require_base_url)
        # The environment page stores each variable as {initialValue, currentValue};
        # a run reads one value per name, whichever entry point started it.
        entries = validate_extra_base_urls(
            getattr(environment, 'extra_base_urls', None), variables=environment.variables or {})
        base_urls = {entry['name']: entry['url'] for entry in entries}
        # Named addresses are readable wherever a variable is, so they are
        # merged here once instead of by each of the five entry points.
        variables = environment_scope_variables(environment)
        return deepcopy({'id': environment.pk, 'base_url': environment.base_url,
                         'base_urls': base_urls, 'variables': variables})
