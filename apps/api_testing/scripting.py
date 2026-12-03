"""Script language registry, source contract and the authorized worker entry.

Three layers live together because every caller needs all of them: the language
registry (what can be executed), the source contract (what may be stored) and the
runtime entry (what is allowed to run). They used to be three modules with a
one-way import chain, which only ever forced callers to import all three.
"""

from copy import deepcopy
from dataclasses import dataclass
from functools import lru_cache
import hashlib
import os
import re
import time
from typing import Callable

from django.conf import settings
from rest_framework.exceptions import PermissionDenied, ValidationError

from .execution_results import Redactor
from .scenario_variables import VariableResolutionError
from .scripts.contract import MAX_CHANGES, ProtocolError, clone, encode, failure


DEFAULT_SCRIPT_LANGUAGE = 'python'


@dataclass(frozen=True)
class ScriptLanguage:
    label: str
    validate: Callable | None = None
    create_runtime: Callable | None = None
    probe: Callable | None = None


def _validate_python(source):
    # 保存时只检查模板周围的 Python 语法，变量助手在执行时求值。
    compile(re.sub(r'\$\{([^}]+)\}', '0', source), '<testhub:validation>', 'exec', optimize=0)


def _isolated_root():
    """Docker 镜像提供的隔离根；未配置时用当前解释器直接运行。"""
    return getattr(settings, 'SCRIPT_ISOLATED_ROOT', '').strip() or None


def _script_state_dir():
    """脚本并发槽位与执行状态统一存放在项目根目录的 scripts 下。"""
    return settings.BASE_DIR / 'scripts'


def _runtime_unavailable_reason():
    """Reasons visible before any process starts, so callers fail with context."""
    if _isolated_root():
        return None
    if os.name != 'posix':
        return '脚本运行需要 POSIX 环境'
    if os.geteuid() == 0:
        return '当前以 root 身份运行，请配置 SCRIPT_ISOLATED_ROOT 使用独立运行环境'
    return None


def _python_runtime():
    reason = _runtime_unavailable_reason()
    if reason:
        raise ValueError(reason)
    runtime = _cached_python_runtime(
        os.getpid(), _script_state_dir(), _isolated_root(),
        getattr(settings, 'SCRIPT_CONCURRENCY', 2),
        getattr(settings, 'SCRIPT_RSS_LIMIT_BYTES', 256 * 1024 * 1024),
        getattr(settings, 'SCRIPT_STAGE_TIMEOUT_SECONDS', 3),
        getattr(settings, 'SCRIPT_QUEUE_TIMEOUT_SECONDS', 2),
    )
    runtime.check_available()
    return runtime


@lru_cache(maxsize=1)
def _cached_python_runtime(_pid, state_dir, isolated_root, concurrency,
                           rss_limit, stage_timeout, queue_timeout):
    from .scripts.runtime import ScriptProcessRuntime

    # Cache by process and isolation root so a container worker is never reused
    # by a process running against the host interpreter.
    return ScriptProcessRuntime(
        state_dir,
        concurrency=concurrency,
        rss_limit=rss_limit,
        isolated_root=isolated_root,
        stage_timeout=stage_timeout,
        queue_timeout=queue_timeout,
    )


def _probe_python(runtime):
    normal = runtime.run('assert __debug__\nimport hashlib\nassert hashlib.sha256(b"x").hexdigest()')
    assertion = runtime.run('assert False, "health-check"')
    timeout = runtime.run('while True: pass', timeout=1)
    if (normal['status'], assertion['status'], (timeout.get('error') or {}).get('code')) != (
            'PASSED', 'FAILED', 'SCRIPT_TIMEOUT'):
        raise ValueError('Runtime health probe failed')
    return normal['runtime_version']


# Languages without an adapter are stored and shown in the editor as source only.
SCRIPT_LANGUAGES = {
    'python': ScriptLanguage('Python', _validate_python, _python_runtime, _probe_python),
    'javascript': ScriptLanguage('JavaScript'),
}


def is_executable_language(language):
    adapter = SCRIPT_LANGUAGES.get(language) if isinstance(language, str) else None
    return adapter is not None and adapter.create_runtime is not None


def language_capabilities():
    """Describe the runner from configuration only; a GET must not start a worker."""
    reason = _runtime_unavailable_reason()
    return {
        'default_language': DEFAULT_SCRIPT_LANGUAGE,
        'runtime_reason': reason,
        'languages': [
            {'id': language, 'label': adapter.label,
             'executable': is_executable_language(language) and reason is None}
            for language, adapter in SCRIPT_LANGUAGES.items()
        ],
    }


STAGES = ('pre_request', 'post_request')
SOURCE_LIMIT = 64 * 1024
LANGUAGE_ID = re.compile(r'[a-z][a-z0-9_-]{0,19}')


def script_error(code, message, field='scripts'):
    raise ValidationError({'code': code, 'errors': {field: [message]}})


def validate_source(source, language, *, check_syntax=True):
    # Keep portable language IDs even when this installation has no runtime for them.
    if not isinstance(language, str) or not LANGUAGE_ID.fullmatch(language):
        script_error('SCRIPT_LANGUAGE_UNSUPPORTED', '脚本语言标识必须以小写字母开头，最多 20 个字符，仅支持小写字母、数字、下划线和连字符')
    try:
        acceptable = isinstance(source, str) and len(source.encode('utf-8')) <= SOURCE_LIMIT
    except UnicodeError:
        acceptable = False
    if not acceptable:
        script_error('SCRIPT_CONTEXT_TOO_LARGE', '脚本必须是 UTF-8 文本且不超过 64 KiB')
    adapter = SCRIPT_LANGUAGES.get(language)
    validator = adapter.validate if adapter else None
    if check_syntax and source.strip() and validator:
        try:
            validator(source)
        except (SyntaxError, ValueError) as exc:
            script_error('SCRIPT_SYNTAX_ERROR', f'{exc}（行 {getattr(exc, "lineno", "?")}）')
    return source


def normalize_scripts(data, *, check_syntax=True):
    scripts = data.get('scripts', {})
    if not isinstance(scripts, dict) or set(scripts) - set(STAGES):
        script_error('INVALID_SCRIPT_VALUE', '不支持的脚本阶段')
    language = data.get('script_language')
    if language is None:
        if any(isinstance(value, str) and value.strip() for value in scripts.values()):
            script_error('SCRIPT_LANGUAGE_UNSUPPORTED', '非空脚本必须显式指定语言')
        language = DEFAULT_SCRIPT_LANGUAGE
    normalized = {stage: validate_source(scripts.get(stage, ''), language, check_syntax=check_syntax)
                  for stage in STAGES}
    return {'script_language': language, 'scripts': normalized}


class UnsupportedScriptLanguage(ValidationError):
    def __init__(self, language):
        adapter = SCRIPT_LANGUAGES.get(language) if isinstance(language, str) else None
        name = adapter.label if adapter else language
        super().__init__({
            'code': 'SCRIPT_LANGUAGE_UNSUPPORTED',
            'detail': f'当前不支持执行 {name} 脚本，请改写为受支持的语言或清空脚本',
        })


def require_executable_language(language):
    if not is_executable_language(language):
        raise UnsupportedScriptLanguage(language)


def scope_snapshot(scope):
    steps = {}
    ids = {key.rsplit('/', 1)[-1] for key in scope.outputs} | set(scope.step_reference_map)
    for step_id in ids:
        target = scope.step_reference_map.get(step_id, step_id)
        for path in scope._output_paths(target):
            if path in scope.outputs:
                steps[step_id] = deepcopy(scope.outputs[path])
                break
    return {'steps': steps, 'loop': deepcopy(scope.loop_stack[-1]) if scope.loop_stack else None}


def replay_journal(scope, changes, reserved_names=()):
    if not isinstance(changes, list) or len(changes) > MAX_CHANGES:
        raise ProtocolError('Invalid variable journal')
    copies = {'variables': clone(scope.variables), 'environment': clone(scope.environment)}
    written, unset = {}, set()
    for change in changes:
        if not isinstance(change, dict) or change.get('target') not in copies:
            raise ProtocolError('Invalid journal target')
        name, operation = change.get('name'), change.get('op')
        if not isinstance(name, str) or not name or name in {'base_url', *reserved_names}:
            raise ProtocolError('Invalid or reserved variable name')
        fields = {'target', 'name', 'op'} | ({'value'} if operation == 'set' else set())
        if operation not in ('set', 'unset') or set(change) != fields:
            raise ProtocolError('Invalid journal operation')
        target = copies[change['target']]
        if operation == 'set':
            target[name] = clone(change['value'])
        else:
            target.pop(name, None)
        if change['target'] == 'variables':
            if operation == 'set':
                written[name] = clone(change['value'])
                unset.discard(name)
            else:
                written.pop(name, None)
                unset.add(name)
    encode(copies)
    scope.variables.clear()
    scope.variables.update(copies['variables'])
    scope.environment.clear()
    scope.environment.update(copies['environment'])
    return {'variables': written, 'unset_variables': sorted(unset)}


class ScriptUnavailable(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def get_script_runtime(language):
    """Check availability without starting a user script or consuming a worker slot."""
    require_executable_language(language)
    try:
        return SCRIPT_LANGUAGES[language].create_runtime()
    except (OSError, ValueError, RuntimeError) as exc:
        # Surface the concrete cause (disabled mode, wrong platform, missing
        # isolated root) instead of a single opaque message.
        raise ScriptUnavailable('SCRIPT_RUNTIME_UNAVAILABLE', str(exc) or '脚本运行器不可用') from exc


def script_record(redactor, executed):
    """Describe the script text and inputs the worker really received.

    Mirrors the database step, which records the statement it actually ran
    rather than the template the user saved. Values are redacted because the
    record is readable by everyone who can read the execution.
    """
    return {
        'language': executed['language'],
        'code': redactor.display(executed['code']),
        'inputs': redactor.display(executed['inputs']),
        # 变量助手（``${...}``）在执行前解析，解析后的文本才是实际执行的脚本。
        'resolved': executed['resolved'],
    }


def run_script_step(config, *, scope, deadline, authorize_script, reserved_names=(),
                    cancel_check=None, metadata=None):
    """Use identical input and reserved-name handling for debug and saved steps."""
    language, source = config['language'], config['code']
    runtime, inputs = None, None
    if source.strip():
        try:
            runtime = get_script_runtime(language)
            inputs = scope.resolve_value(config.get('inputs', {}))
        except UnsupportedScriptLanguage as exc:
            return _unavailable(str(exc.detail['code']), str(exc.detail['detail']),
                                language, source, config, scope)
        except ScriptUnavailable as exc:
            return _unavailable(exc.code, str(exc), language, source, config, scope)
        except VariableResolutionError as exc:
            return _unavailable('INVALID_SCRIPT_VALUE', str(exc), language, source, config, scope)
    return run_script(language=language, source=source, stage='script', scope=scope, deadline=deadline,
                      authorize_script=authorize_script, inputs=inputs, reserved_names=reserved_names,
                      cancel_check=cancel_check, metadata=metadata, runtime=runtime)


def _unavailable(code, message, language, source, config, scope):
    """Fail before the runtime starts, but still say which script was attempted."""
    executed = {'language': language, 'code': source,
                'inputs': config.get('inputs') or {}, 'resolved': False}
    redactor = Redactor(scope.variables, scope.environment)
    return {**failure(code, message), 'stage': 'script',
            'executed_script': script_record(redactor, executed)}


def run_script(*, language, source, stage, scope, deadline, authorize_script,
               request_view=None, response_view=None, inputs=None, metadata=None,
               cancel_check=None, reserved_names=(), validate_mutations=None, runtime=None):
    redactor = Redactor(scope.variables, scope.environment, request_view)
    executed = {'language': language, 'code': source, 'inputs': inputs or {}, 'resolved': False}
    if not source.strip():
        return _recorded({'stage': stage, 'status': 'SKIPPED', 'logs': [], 'journal': [],
                          'request_mutations': []}, redactor, executed)
    if runtime is None:
        try:
            runtime = get_script_runtime(language)
        except UnsupportedScriptLanguage as exc:
            return _recorded({**failure(str(exc.detail['code']), str(exc.detail['detail'])),
                              'stage': stage}, redactor, executed)
        except ScriptUnavailable as exc:
            return _recorded({**failure(exc.code, str(exc)), 'stage': stage}, redactor, executed)
    try:
        execution_source = source
        if language == 'python' and '${' in source:
            from apps.core.variable_resolver import VariableResolver

            authorize_script()
            execution_source = VariableResolver().resolve(source)
            executed.update(code=execution_source, resolved=execution_source != source)
        result = runtime.run(
            execution_source, stage=stage, variables=scope.variables, environment=scope.environment,
            request=request_view, response=response_view, inputs=inputs,
            metadata=metadata, scope_snapshot=scope_snapshot(scope), reserved_names=reserved_names,
            deadline=deadline, cancel_check=cancel_check, authorize=authorize_script)
        if result.get('status') not in ('PASSED', 'FAILED', 'ERROR', 'CANCELLED'):
            raise ProtocolError('Invalid worker status')
        if not result.get('partial_result_lost'):
            if result.get('source_hash') != hashlib.sha256(execution_source.encode()).hexdigest():
                raise ProtocolError('Source hash mismatch')
            # 校验 worker 实际执行的文本，展示和审计仍对应用户保存的原始源码。
            result['source_hash'] = hashlib.sha256(source.encode()).hexdigest()
            if validate_mutations:
                validate_mutations(result.get('request_mutations', []))
            elif result.get('request_mutations'):
                raise ProtocolError('Request mutations not allowed in this stage')
            if cancel_check and cancel_check():
                result = failure('SCRIPT_CANCELLED', '执行已取消', status='CANCELLED')
            elif time.monotonic() >= deadline:
                result = failure('EXECUTION_TIMEOUT', '执行超过总时限')
            else:
                result['output'] = replay_journal(scope, result.get('journal'), reserved_names)
        redactor.journal(result.get('journal', []))
        result['stage'] = stage
        result['display'] = redactor.display({key: value for key, value in result.items() if key != 'request_mutations'})
    except PermissionDenied:
        result = failure('SCRIPT_PERMISSION_DENIED', '当前执行者或项目已失去脚本授权')
    except (ProtocolError, ValueError, TypeError, UnicodeError) as exc:
        result = failure('SCRIPT_PROTOCOL_ERROR', str(exc))
    except (OSError, RuntimeError) as exc:
        result = failure('SCRIPT_RUNTIME_UNAVAILABLE', str(exc))
    result['stage'] = stage
    return _recorded(result, redactor, executed)


def _recorded(result, redactor, executed):
    """Attach the executed script to the result, outside ``display``.

    ``display`` is what a step record stores as its output, so the code lives
    only in the record's request data instead of being duplicated there.
    """
    result['executed_script'] = script_record(redactor, executed)
    return result
